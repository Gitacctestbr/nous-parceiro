"""Lembretes de convite ao lead apos addParticipant falhar (Fatia 6b.10).

Fluxo:
  1. entry_flow termina com metodo_entrada='link_individual' (lead recebeu link
     no privado mas ainda nao entrou no grupo).
  2. `criar_lembretes_para_call` agenda 3 lembretes: m5 (+5min), m30 (+30min),
     h24 (+24h). Mensagens fixas definidas com o gestor.
  3. `processar_ciclo_lembretes` (rodado no _job_dispatcher do main.py) envia
     pendentes vencidos pelo WhatsApp individual.
  4. Quando webhook detecta GROUP_PARTICIPANTS_UPDATE com o lead entrando no
     grupo, `cancelar_lembretes_por_entrada` cancela todos pendentes.
  5. Quando agente identifica "vou entrar depois", `pausar_lembretes` muda
     pendentes pra 'pausado' (pode ser retomado, mas por enquanto fica parado).
  6. Apos a h24 enviada sem inbound do lead, gera alerta `lead_nao_entrou_grupo`
     (via job de check, separado).

Defensiva. NUNCA levanta excecao — erros viram log + retorno bool.
"""
from __future__ import annotations

import logging
import random
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.alerta_humano import AlertaHumano
from app.models.call import Call, ESTADOS_TERMINAIS_NAO_DISPARA
from app.models.lead import Lead
from app.models.lembrete_convite import LembreteConvite
from app.models.mensagem import Mensagem
from app.services.agente.notificacao import notificar_alerta
from app.services.rate_limit import janela_cheia
from app.services.whatsapp import EvolutionClient, StatusInstancia


logger = logging.getLogger("nous.lembretes_convite")


CAP_POR_CICLO = 5
# Skip nao consome o CAP: o teto de visitas e o que impede o laco de girar a
# toa numa fila grande so de itens pulados.
TETO_VISITAS_POR_CICLO = 50
DELAY_MIN_S = 3
DELAY_MAX_S = 8
MAX_TENTATIVAS = 3


# Mensagens definidas pelo gestor — sem `:`, `-`, `_`, sem emojis.
# {nome} = primeiro nome do lead, capturado da mesma forma que entry_flow.
TEMPLATES: dict[str, str] = {
    "m5": "Assim que entrar no grupo, me confirmar aqui por favor.",
    "m30": "{nome}, o link está funcionando?",
    "h24": (
        "{nome}, tudo bem? Aconteceu algum problema relacionado ao grupo? "
        "Me avisa aqui que eu já ajusto imediatamente."
    ),
}

# Offsets a partir do momento em que o link foi enviado
OFFSETS: dict[str, timedelta] = {
    "m5": timedelta(minutes=5),
    "m30": timedelta(minutes=30),
    "h24": timedelta(hours=24),
}


def _primeiro_nome(nome_completo: str) -> str:
    return (nome_completo or "").strip().split(" ", 1)[0]


def _renderizar(template: str, lead: Lead) -> str:
    return template.replace("{nome}", _primeiro_nome(lead.nome)).strip()


# =====================================================================
# 1) Criar os 3 lembretes
# =====================================================================

def criar_lembretes_para_call(
    call_id: uuid.UUID,
    db: Session | None = None,
    base_envio: datetime | None = None,
) -> dict:
    """Cria os 3 lembretes (m5/m30/h24) com previsto_para baseado em `base_envio`.

    base_envio default = now() (momento do disparo do link individual).
    Idempotente: usa UniqueConstraint (call_id, tipo) — se ja existir, pula.
    Retorna dict com contadores.
    """
    own_db = db is None
    if own_db:
        db = SessionLocal()
    try:
        base = base_envio or datetime.now(timezone.utc)
        criados = 0
        ja_existiam = 0
        for tipo, offset in OFFSETS.items():
            existente = db.scalar(
                select(LembreteConvite).where(
                    LembreteConvite.call_id == call_id,
                    LembreteConvite.tipo == tipo,
                )
            )
            if existente is not None:
                ja_existiam += 1
                continue
            lembrete = LembreteConvite(
                call_id=call_id,
                tipo=tipo,
                previsto_para=base + offset,
                estado="pendente",
            )
            db.add(lembrete)
            criados += 1
        db.commit()
        logger.info(
            "lembretes_convite.criados call=%s criados=%d ja_existiam=%d",
            call_id, criados, ja_existiam,
        )
        return {"criados": criados, "ja_existiam": ja_existiam}
    finally:
        if own_db:
            db.close()


# =====================================================================
# 2) Cancelar / Pausar (chamados por outros services)
# =====================================================================

def cancelar_lembretes_por_entrada(call_id: uuid.UUID, db: Session) -> int:
    """Lead entrou no grupo → cancela tudo pendente OU pausado.

    Retorna quantos foram cancelados.
    """
    rows = list(
        db.scalars(
            select(LembreteConvite).where(
                LembreteConvite.call_id == call_id,
                LembreteConvite.estado.in_(("pendente", "pausado")),
            )
        )
    )
    for r in rows:
        r.estado = "cancelado"
    if rows:
        db.commit()
        logger.info(
            "lembretes_convite.cancelado_por_entrada call=%s qtd=%d",
            call_id, len(rows),
        )
    return len(rows)


def pausar_lembretes(call_id: uuid.UUID, db: Session, motivo: str = "") -> int:
    """Agente identificou 'vou entrar depois' → pausa pendentes.

    NAO mexe em 'enviado' nem 'cancelado'. Apenas pendentes pra pausado.
    Retorna quantos foram pausados.
    """
    rows = list(
        db.scalars(
            select(LembreteConvite).where(
                LembreteConvite.call_id == call_id,
                LembreteConvite.estado == "pendente",
            )
        )
    )
    for r in rows:
        r.estado = "pausado"
        if motivo:
            r.erro_ultimo_envio = f"pausado: {motivo}"
    if rows:
        db.commit()
        logger.info(
            "lembretes_convite.pausados call=%s qtd=%d motivo=%s",
            call_id, len(rows), motivo,
        )
    return len(rows)


# =====================================================================
# 3) Dispatcher dos lembretes vencidos
# =====================================================================

ResultadoIndividual = Literal["enviado", "falhou", "skip", "skip_call_encerrada"]


@dataclass
class ResultadoCicloLembretes:
    processados: int = 0
    enviados: int = 0
    falharam: int = 0
    skipados: int = 0
    chip_offline: bool = False
    detalhes: list[dict] = field(default_factory=list)


def processar_ciclo_lembretes(
    db: Session | None = None,
    client: EvolutionClient | None = None,
    status: StatusInstancia | None = None,
) -> ResultadoCicloLembretes:
    """Processa 1 ciclo. Mesmo padrao do dispatcher de macros."""
    own_db = db is None
    if own_db:
        db = SessionLocal()
    client = client or EvolutionClient()
    try:
        return _executar_ciclo(db, client, status)
    except Exception as e:
        logger.exception("lembretes_convite.ciclo.erro_inesperado erro=%s", e)
        return ResultadoCicloLembretes(detalhes=[{"erro_geral": str(e)}])
    finally:
        if own_db:
            db.close()


def _executar_ciclo(
    db: Session, client: EvolutionClient, status: StatusInstancia | None = None,
) -> ResultadoCicloLembretes:
    resultado = ResultadoCicloLembretes()
    status = status or client.get_instance_state()
    if not status.conectado:
        resultado.chip_offline = True
        logger.warning(
            "lembretes_convite.chip_offline state=%s erro=%s",
            status.state, status.erro,
        )
        return resultado

    # Lembrete skipado (call pausada, call encerrada) continua 'pendente' com o
    # mesmo previsto_para: o skip-set exclui os ja vistos no ciclo, e skip nao
    # consome o CAP nem dorme (mesma regra dos lacos do dispatcher). Senao 5+
    # deles na cabeca da fila travavam todos os outros.
    dormir = False
    ja_vistos: set = set()
    while (
        resultado.enviados + resultado.falharam < CAP_POR_CICLO
        and len(ja_vistos) < TETO_VISITAS_POR_CICLO
    ):
        if janela_cheia():
            break
        agora = datetime.now(timezone.utc)
        query = (
            select(LembreteConvite)
            .where(
                LembreteConvite.estado == "pendente",
                LembreteConvite.previsto_para <= agora,
            )
            .order_by(LembreteConvite.previsto_para.asc())
            .limit(1)
        )
        if ja_vistos:
            query = query.where(LembreteConvite.id.not_in(ja_vistos))
        # Anti-banimento: delay entre envios reais (nunca apos skip), e so se
        # a espiada sem lock mostrar que ha proximo.
        if dormir:
            ha_proximo = db.scalar(query) is not None
            db.rollback()
            if not ha_proximo:
                break
            time.sleep(random.uniform(DELAY_MIN_S, DELAY_MAX_S))
        lembrete = db.scalar(query.with_for_update(of=LembreteConvite, skip_locked=True))
        if lembrete is None:
            db.rollback()
            break
        ja_vistos.add(lembrete.id)
        resultado.processados += 1
        outcome = _processar_um(db, client, lembrete)
        dormir = outcome in ("enviado", "falhou")
        resultado.detalhes.append({
            "lembrete_id": str(lembrete.id),
            "tipo": lembrete.tipo,
            "call_id": str(lembrete.call_id),
            "acao": outcome,
        })
        if outcome == "enviado":
            resultado.enviados += 1
            # Chip offline por horas faz m5/m30/h24 vencerem juntos — apos
            # enviar 1 da call, re-espaca os demais vencidos (+30min cada) pra
            # nao metralhar o lead com 3 lembretes em 15 segundos.
            _reespacar_lembretes_da_call(db, lembrete.call_id, lembrete.id)
        elif outcome == "falhou":
            resultado.falharam += 1
            if lembrete.erro_ultimo_envio and (
                "rate limit" in lembrete.erro_ultimo_envio
                or "429" in lembrete.erro_ultimo_envio
            ):
                logger.warning("lembretes_convite.ciclo_abortado_rate_limit")
                break
        else:
            resultado.skipados += 1

    if len(ja_vistos) >= TETO_VISITAS_POR_CICLO:
        # 50+ lembretes pulados na frente: real pode ter ficado pra tras.
        logger.warning(
            "lembretes_convite.teto_visitas laco=lembretes visitas=%d enviados=%d",
            len(ja_vistos), resultado.enviados,
        )
    if resultado.processados:
        logger.info(
            "lembretes_convite.ciclo_fim processados=%d enviados=%d falharam=%d",
            resultado.processados, resultado.enviados, resultado.falharam,
        )
    return resultado


def _reespacar_lembretes_da_call(db: Session, call_id: uuid.UUID, exceto_id: uuid.UUID) -> int:
    """Re-espaca lembretes pendentes VENCIDOS da mesma call (+30min cada)."""
    agora = datetime.now(timezone.utc)
    atrasados = list(
        db.scalars(
            select(LembreteConvite)
            .where(
                LembreteConvite.call_id == call_id,
                LembreteConvite.estado == "pendente",
                LembreteConvite.previsto_para <= agora,
                LembreteConvite.id != exceto_id,
            )
            .order_by(LembreteConvite.previsto_para.asc())
        )
    )
    for i, l in enumerate(atrasados, start=1):
        l.previsto_para = agora + timedelta(minutes=30 * i)
    if atrasados:
        db.commit()
        logger.info(
            "lembretes_convite.reespacados call=%s qtd=%d", call_id, len(atrasados),
        )
    return len(atrasados)


def _processar_um(
    db: Session, client: EvolutionClient, lembrete: LembreteConvite,
) -> ResultadoIndividual:
    call = db.get(Call, lembrete.call_id)
    if not call:
        lembrete.estado = "falhou"
        lembrete.erro_ultimo_envio = "call associada nao existe"
        db.commit()
        return "falhou"

    # Obsolescencia (fix incidente 2026-07-06): lembrete de "entra no grupo"
    # nao faz sentido depois que a call passou ou virou no_show — cancela em
    # vez de enviar (a linha fica, historico e sagrado).
    agora = datetime.now(timezone.utc)
    call_ja_era = call.estado == "no_show" or (
        call.data_hora is not None and agora > call.data_hora + timedelta(minutes=15)
    )
    if call_ja_era:
        lembrete.estado = "cancelado"
        lembrete.erro_ultimo_envio = (
            f"cancelado: call ja passou/no_show (estado={call.estado}) quando o lembrete venceu"
        )
        db.commit()
        logger.warning(
            "lembretes_convite.cancelado_obsoleto lembrete=%s call=%s estado=%s",
            lembrete.id, call.id, call.estado,
        )
        return "skip"

    # Botao panico do gestor: call pausada -> lembrete fica pendente pro proximo ciclo
    if call.envios_pausados_em is not None:
        db.rollback()
        logger.info(
            "lembretes_convite.skip_pausada lembrete=%s call=%s desde=%s",
            lembrete.id, call.id, call.envios_pausados_em,
        )
        return "skip"

    # Call em estado terminal -> nao manda mais lembrete de entrada.
    # Lembrete pendente fica pendente (sem mudar estado, sem cancelar).
    if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA:
        db.rollback()
        logger.info(
            "lembretes_convite.skip_call_encerrada lembrete=%s call=%s estado=%s",
            lembrete.id, call.id, call.estado,
        )
        return "skip_call_encerrada"

    lead = db.get(Lead, call.lead_id)
    if not lead:
        lembrete.estado = "falhou"
        lembrete.erro_ultimo_envio = "lead associado nao existe"
        db.commit()
        return "falhou"

    template = TEMPLATES.get(lembrete.tipo)
    if not template:
        lembrete.estado = "falhou"
        lembrete.erro_ultimo_envio = f"tipo invalido: {lembrete.tipo}"
        db.commit()
        return "falhou"

    texto = _renderizar(template, lead)
    envio = client.send_text(lead.numero_whatsapp, texto)
    if envio.erro:
        lembrete.tentativas_envio = (lembrete.tentativas_envio or 0) + 1
        lembrete.erro_ultimo_envio = envio.erro
        if lembrete.tentativas_envio >= MAX_TENTATIVAS:
            lembrete.estado = "falhou"
            logger.error(
                "lembretes_convite.falhou_definitivo lembrete=%s tipo=%s erro=%s",
                lembrete.id, lembrete.tipo, envio.erro,
            )
            # Falha silenciosa e PROIBIDA (migration 025): o esgotamento das 3
            # tentativas ficava SO no log e o lead nunca recebia o lembrete sem
            # ninguem saber. Agora vira alerta humano + notificacao.
            alerta = AlertaHumano(
                call_id=call.id,
                tipo="falha_envio_lembrete",
                payload={
                    "motivo": (
                        f"Lembrete de convite {lembrete.tipo} falhou "
                        f"{lembrete.tentativas_envio}x e NAO sera mais tentado. "
                        f"Ultimo erro: {envio.erro}"
                    ),
                    "lembrete_id": str(lembrete.id),
                    "lembrete_tipo": lembrete.tipo,
                    "fonte": "lembretes_convite",
                },
            )
            db.add(alerta)
            # Commit ANTES da notificacao: o alerta persiste mesmo se a
            # notificacao falhar, e renotificar_pendentes reenvia depois.
            db.commit()
            db.refresh(alerta)
            try:
                notificar_alerta(alerta.id, db=db)
            except Exception as e:  # notificacao nunca derruba o ciclo
                logger.exception(
                    "lembretes_convite.notificacao_excecao alerta=%s erro=%s",
                    alerta.id, e,
                )
        else:
            # Backoff: espalha as tentativas por ciclos diferentes em vez de
            # queimar as 3 em ~10s no mesmo ciclo (blip transiente matava o lembrete)
            lembrete.previsto_para = datetime.now(timezone.utc) + timedelta(
                minutes=2 * lembrete.tentativas_envio
            )
            logger.warning(
                "lembretes_convite.tentativa_falhou lembrete=%s tentativa=%d erro=%s",
                lembrete.id, lembrete.tentativas_envio, envio.erro,
            )
            db.commit()
        return "falhou"

    chip_jid = (client.instance_name or "nous") + "@s.whatsapp.net"
    msg = Mensagem(
        call_id=call.id,
        direcao="outbound",
        canal="individual",
        wa_message_id=envio.wa_message_id,
        remetente_jid=chip_jid,
        texto=texto,
        tipo_midia="texto",
        origem="sistema",
        enviado_em_wpp=datetime.now(timezone.utc),
        payload_bruto={
            "tipo": "lembrete_convite",
            "lembrete_tipo": lembrete.tipo,
            "lembrete_id": str(lembrete.id),
            "mock": envio.mock,
        },
    )
    db.add(msg)
    db.flush()
    lembrete.estado = "enviado"
    lembrete.enviado_em = datetime.now(timezone.utc)
    lembrete.mensagem_id = msg.id
    lembrete.erro_ultimo_envio = None
    db.commit()
    logger.info(
        "lembretes_convite.enviado call=%s tipo=%s",
        lembrete.call_id, lembrete.tipo,
    )
    return "enviado"


# =====================================================================
# 4) Check pos-24h: cria alerta lead_nao_entrou_grupo
# =====================================================================

def detectar_lead_nao_entrou_grupo(db: Session | None = None) -> dict:
    """Pega calls cujo lembrete h24 foi enviado ha >=24h sem o lead entrar no
    grupo (grupo.metodo_entrada != add_direto). Cria alerta lead_nao_entrou_grupo
    + notifica WhatsApp pessoal.

    Idempotente: se ja existe alerta desse tipo pra essa call, pula.
    """
    from app.models.grupo_whatsapp import GrupoWhatsapp

    own_db = db is None
    if own_db:
        db = SessionLocal()
    try:
        agora = datetime.now(timezone.utc)
        janela = agora - timedelta(hours=24)

        candidatas = list(
            db.scalars(
                select(LembreteConvite).where(
                    LembreteConvite.tipo == "h24",
                    LembreteConvite.estado == "enviado",
                    LembreteConvite.enviado_em <= janela,
                )
            )
        )
        criados = 0
        for h24 in candidatas:
            # Ja tem alerta? skip
            ja = db.scalar(
                select(AlertaHumano.id).where(
                    AlertaHumano.call_id == h24.call_id,
                    AlertaHumano.tipo == "lead_nao_entrou_grupo",
                ).limit(1)
            )
            if ja is not None:
                continue
            # Lead entrou? skip
            grupo = db.scalar(
                select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == h24.call_id)
            )
            if grupo and grupo.metodo_entrada == "add_direto":
                continue
            if grupo and grupo.entrou_em is not None:
                continue

            alerta = AlertaHumano(
                call_id=h24.call_id,
                tipo="lead_nao_entrou_grupo",
                payload={
                    "motivo": (
                        "Lead recebeu link no privado e nao entrou no grupo apos 24h."
                    ),
                    "fonte": "detectar_lead_nao_entrou_grupo",
                    "h24_lembrete_id": str(h24.id),
                    "h24_enviado_em": h24.enviado_em.isoformat() if h24.enviado_em else None,
                },
            )
            db.add(alerta)
            db.commit()
            db.refresh(alerta)
            try:
                notificar_alerta(alerta.id, db=db)
            except Exception as e:
                logger.exception("lembretes_convite.notificacao_excecao alerta=%s erro=%s", alerta.id, e)
            criados += 1
        if criados:
            logger.info("lembretes_convite.lead_nao_entrou criados=%d", criados)
        return {"alertas_criados": criados, "candidatas": len(candidatas)}
    except Exception as e:
        logger.exception("lembretes_convite.detectar.erro_top erro=%s", e)
        return {"alertas_criados": 0, "erro": str(e)}
    finally:
        if own_db:
            db.close()
