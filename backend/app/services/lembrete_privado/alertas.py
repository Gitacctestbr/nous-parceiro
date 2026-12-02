"""Alertas e frases de erro dos lembretes no privado.

Falha silenciosa e proibida (regra do Nous): quando o lembrete nao sai por
algo que pede olho humano, nasce um AlertaHumano e o gestor e avisado pelo
caminho de sempre (`notificar_alerta`, com retry pelo `renotificar_pendentes`).

Tipos reusados, sem mexer no CHECK de alerta_humano: falha de envio vira
`falha_envio_lembrete` (tipo que ja existe) e freio, lead fora do grupo e
passo quebrado viram `outro`. O payload diz a fonte ("lembrete_privado").

Frases sem dois-pontos e sem travessao (regra do gestor). Copia propria (e
nao import) das frases da cadencia ANTI-NOSHOW: as duas features ficam
isoladas uma da outra, e aqui o conselho e conferir o PRIVADO do lead.
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.alerta_humano import AlertaHumano
from app.services.whatsapp import ERRO_CHIP_SEM_CONEXAO, ERRO_DEGRADADO

logger = logging.getLogger("nous.lembrete_privado.alertas")

FONTE = "lembrete_privado"
ERRO_SEM_CONFIRMACAO = (
    "O envio ficou sem confirmação do WhatsApp. O lembrete pode ter saído, confira no "
    "privado do lead"
)
FALHA_PASSO_INTERVALO_S = 3600.0

_ultima_falha_passo: float | None = None

# Erro de rede da fase de CONEXAO: o pedido nem chegou na Evolution, a mensagem
# com certeza nao saiu e da pra tentar de novo. Qualquer outro erro de rede e
# AMBIGUO (pode ter saido).
ERROS_DE_CONEXAO = (
    "connection refused",
    "all connection attempts failed",
    "name or service not known",
    "temporary failure in name resolution",
    "nodename nor servname provided",
    "no route to host",
    "network is unreachable",
)

# Sinais de restricao do WhatsApp (ligam o freio de TODOS os privados). 403 e
# 429 entram pelo CODIGO HTTP (regra do 4xx abaixo), nunca como pedaco do
# texto: o corpo de um 400 pode ecoar o numero do lead, e "5511...403..." nao
# e restricao (revisao de 22/10/2026).
SINAIS_DE_RESTRICAO = (
    "forbidden",
    "blocked",
    "not-authorized",
    "not authorized",
    "rate-overlimit",
    "rate limit",
    "restricted",
)
# 4xx que e erro de validacao do pedido (numero sem WhatsApp, corpo torto):
# nao e restricao do chip, nao liga o freio.
CODIGOS_DE_VALIDACAO = (400, 422)


def _codigo_http(bruto: str) -> int | None:
    achado = re.match(r"http (\d{3})", bruto)
    return int(achado.group(1)) if achado else None


def eh_restricao(bruto: str | None) -> bool:
    """Erro com cara de restricao do WhatsApp: 403, forbidden, blocked,
    not-authorized, rate-overlimit, restricted, ou 4xx que nao seja validacao."""
    b = (bruto or "").strip().lower()
    if not b:
        return False
    if any(sinal in b for sinal in SINAIS_DE_RESTRICAO):
        return True
    codigo = _codigo_http(b)
    return codigo is not None and 400 <= codigo < 500 and codigo not in CODIGOS_DE_VALIDACAO


def erro_ambiguo(bruto: str | None) -> bool:
    """Erro em que o lembrete PODE ter saido. Nunca se tenta de novo."""
    b = (bruto or "").strip().lower()
    if b.startswith("timeout") or "nao e json" in b:
        return True
    if b.startswith("erro de rede"):
        return not any(frase in b for frase in ERROS_DE_CONEXAO)
    codigo = _codigo_http(b)
    return codigo is not None and codigo >= 500


def erro_legivel(bruto: str | None) -> str:
    """Erro cru da Evolution em frase que o gestor entende."""
    b = (bruto or "").strip().lower()
    if not b:
        return "O WhatsApp não confirmou o envio"
    if b.startswith("timeout"):
        return (
            "O WhatsApp não respondeu a tempo. O lembrete pode ter saído, confira no "
            "privado do lead"
        )
    if "nao e json" in b:
        return (
            "O WhatsApp respondeu de um jeito inesperado. O lembrete pode ter saído, "
            "confira no privado do lead"
        )
    if "rate limit" in b or "rate-overlimit" in b or _codigo_http(b) == 429:
        return "O WhatsApp pediu pra ir mais devagar (limite de mensagens)"
    if b == ERRO_CHIP_SEM_CONEXAO.lower() or "sem conexao" in b:
        return "O chip do WhatsApp estava desconectado na hora do envio"
    if ERRO_DEGRADADO in b:
        return "O Nous está sem a credencial do WhatsApp, então nada saiu"
    if b.startswith("erro de rede"):
        if erro_ambiguo(b):
            return (
                "A conexão com o WhatsApp caiu no meio do envio. O lembrete pode ter saído, "
                "confira no privado do lead"
            )
        return "O Nous não conseguiu falar com o WhatsApp (falha de rede)"
    codigo = _codigo_http(b)
    if codigo is not None and codigo >= 500:
        return (
            f"O WhatsApp do Nous deu erro (código {codigo}). O lembrete pode ter saído, "
            "confira no privado do lead"
        )
    if codigo is not None:
        return f"O WhatsApp recusou o lembrete (código {codigo})"
    if any(sinal in b for sinal in SINAIS_DE_RESTRICAO):
        return "O WhatsApp recusou o lembrete com sinal de restrição"
    return "O envio pelo WhatsApp falhou"


def criar(
    db: Session,
    *,
    agora: datetime,
    tipo: str,
    motivo: str,
    call_id: uuid.UUID | None = None,
    extra: dict[str, Any] | None = None,
) -> AlertaHumano:
    """Adiciona o alerta na sessao (quem chama commita e depois `notificar`)."""
    payload = {"motivo": motivo, "fonte": FONTE}
    payload.update(extra or {})
    alerta = AlertaHumano(
        id=uuid.uuid4(), call_id=call_id, tipo=tipo, payload=payload,
        created_at=agora, updated_at=agora,
    )
    db.add(alerta)
    return alerta


def notificar(db: Session, alerta_id: uuid.UUID) -> None:
    """Manda o alerta pro WhatsApp do gestor. Nunca derruba o ciclo."""
    try:
        from app.services.agente.notificacao import notificar_alerta

        notificar_alerta(alerta_id, db=db)
    except Exception as e:  # notificacao nunca derruba o ciclo
        logger.exception("lembrete_privado.notificacao_excecao alerta=%s erro=%s", alerta_id, e)


def registrar_falha_do_passo(erro: BaseException) -> None:
    """O passo dos lembretes quebrou no _job_dispatcher: avisa (1 por hora).
    Sessao propria e curta. NUNCA levanta."""
    global _ultima_falha_passo
    try:
        agora_m = time.monotonic()
        if _ultima_falha_passo is not None and agora_m - _ultima_falha_passo < FALHA_PASSO_INTERVALO_S:
            return
        _ultima_falha_passo = agora_m
        db = SessionLocal()
        try:
            alerta = criar(
                db, agora=datetime.now(timezone.utc), tipo="outro",
                motivo=(
                    "Os lembretes no privado deram erro no ciclo do Nous e podem ter deixado "
                    f"de sair. Precisa de olho técnico ({type(erro).__name__})"
                ),
                extra={"evento": "passo_quebrado"},
            )
            db.commit()
            notificar(db, alerta.id)
        finally:
            db.close()
    except Exception as e:  # nunca derruba o ciclo
        logger.exception("lembrete_privado.alerta_passo_falhou erro=%s", e)


def limpar_memoria() -> None:
    """So pra testes."""
    global _ultima_falha_passo
    _ultima_falha_passo = None
