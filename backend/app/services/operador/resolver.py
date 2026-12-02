"""Achar a call (ou o lead) a partir de como o gestor fala: "a call da carol".

Por que existe:
    Todo verbo do operador precisa da mesma coisa: transformar um pedaco de
    nome em UMA call. Se cada acao resolver do seu jeito, uma vai achar a call
    errada e marcar no show do lead errado, que manda 6 mensagens de cobranca
    pra quem compareceu. Resolver mora num lugar so.

Como ele decide (nesta ordem):
    1. Normaliza: sem acento, minusculo, sem as palavras de cola do jeito que
       o gestor escreve ("a call da carol" → "carol").
    2. Casa contra o nome do lead: prefixo de qualquer palavra do nome, ou
       o termo inteiro contido no nome ("carol" acha "Ana Carolina Prado").
    3. Ordena por PROXIMIDADE COMERCIAL, nao por data crua: call de hoje ou
       futura primeiro (a mais proxima na frente), depois as passadas (a mais
       recente na frente). Quem pergunta "a call da carol" quase sempre fala
       da que vai acontecer, e nunca da de tres meses atras.

Regra de honestidade (catalogo): 0, 1 ou N. Com N, NAO escolhe: devolve a
lista pro caller pedir desambiguacao. Chutar aqui e o caminho curto pro erro
irreversivel.

NUNCA levanta: erro de banco vira lista vazia + log.
"""
from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.call import Call
from app.models.lead import Lead


logger = logging.getLogger("nous.operador.resolver")

BR = ZoneInfo("America/Sao_Paulo")

# Teto de candidatos devolvidos: lista de desambiguacao com 12 linhas no
# WhatsApp nao ajuda ninguem.
MAX_CANDIDATOS = 5

# Palavras de cola que o gestor escreve junto do nome. Removidas do termo
# antes de comparar. So particulas: nada aqui pode ser nome de gente.
COLA = {
    "a", "o", "as", "os", "da", "do", "das", "dos", "de", "d",
    "call", "calls", "reuniao", "reuniao?", "meeting", "lead",
    "com", "pra", "para", "no", "na", "em", "e",
}

# Quanto tempo depois do horario a call ainda conta como "de agora": a
# pergunta pos call e feita 10 min depois, e o gestor responde quando pode.
JANELA_RECEM_PASSADA = timedelta(hours=6)


@dataclass(frozen=True)
class Candidato:
    """Uma call que casou com o termo. Campos prontos pra virar linha de texto."""

    call_id: str
    lead_id: str
    nome_lead: str
    data_hora: datetime
    estado: str

    @property
    def quando(self) -> str:
        """`hoje 09h30`, `amanhã 14h00`, `qua 05/08 17h30` (fuso de Brasília)."""
        local = self.data_hora.astimezone(BR)
        hoje = datetime.now(BR).date()
        dia = local.date()
        hora = local.strftime("%Hh%M")
        if dia == hoje:
            return f"hoje {hora}"
        if dia == hoje + timedelta(days=1):
            return f"amanhã {hora}"
        if dia == hoje - timedelta(days=1):
            return f"ontem {hora}"
        return f"{local.strftime('%d/%m')} {hora}"


@dataclass
class Busca:
    """Resultado da resolucao. Sempre devolvido, nunca excecao."""

    termo: str
    candidatos: list[Candidato]

    @property
    def vazio(self) -> bool:
        return not self.candidatos

    @property
    def unico(self) -> bool:
        return len(self.candidatos) == 1

    @property
    def ambiguo(self) -> bool:
        return len(self.candidatos) > 1

    @property
    def escolhido(self) -> Candidato | None:
        return self.candidatos[0] if self.unico else None


def _sem_acento(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def normalizar(texto: str) -> str:
    """Minusculo, sem acento, sem pontuacao, espaco unico."""
    limpo = _sem_acento(texto or "").lower()
    limpo = "".join(c if (c.isalnum() or c.isspace()) else " " for c in limpo)
    return " ".join(limpo.split())


def limpar_termo(texto: str) -> str:
    """Tira as palavras de cola: "a call da carol" vira "carol"."""
    palavras = [p for p in normalizar(texto).split(" ") if p and p not in COLA]
    return " ".join(palavras)


def _casa(nome_lead: str, termo: str) -> bool:
    """O termo aponta pra esse lead?

    Casa por prefixo de palavra ("carol" → "Carolina") ou por conter o termo
    inteiro. Nao usa distancia de edicao de proposito: "marcelo" nao pode
    casar com "marcela" so porque falta uma letra.
    """
    alvo = normalizar(nome_lead)
    if not alvo or not termo:
        return False
    if termo in alvo:
        return True
    partes_alvo = alvo.split(" ")
    for parte_termo in termo.split(" "):
        if len(parte_termo) < 2:
            continue
        if any(p.startswith(parte_termo) for p in partes_alvo):
            return True
    return False


def resolver_leads(db: Session, texto: str) -> list[Lead]:
    """Leads (nao arquivados) cujo nome casa com o termo. Nunca levanta."""
    termo = limpar_termo(texto)
    if not termo:
        return []
    try:
        leads = list(db.scalars(select(Lead).where(Lead.arquivado_em.is_(None))))
    except Exception as e:
        logger.exception("operador.resolver.lead_erro termo=%r erro=%s", termo, e)
        return []
    return [l for l in leads if _casa(l.nome, termo)]


def resolver_call(db: Session, texto: str, *, incluir_passadas: bool = True) -> Busca:
    """Acha a(s) call(s) que o termo aponta. Ver ordenacao na docstring do modulo.

    `incluir_passadas=False` limita a hoje e futuro (util pra acao que so faz
    sentido em call viva, tipo pausar envios).
    """
    termo = limpar_termo(texto)
    if not termo:
        return Busca(termo=termo, candidatos=[])

    leads = resolver_leads(db, texto)
    if not leads:
        return Busca(termo=termo, candidatos=[])

    agora = datetime.now(timezone.utc)
    corte_passado = agora - JANELA_RECEM_PASSADA
    por_lead = {l.id: l for l in leads}

    try:
        calls = list(
            db.scalars(
                select(Call)
                .where(Call.lead_id.in_(list(por_lead.keys())))
                .order_by(Call.data_hora.asc())
            )
        )
    except Exception as e:
        logger.exception("operador.resolver.call_erro termo=%r erro=%s", termo, e)
        return Busca(termo=termo, candidatos=[])

    futuras: list[Candidato] = []
    passadas: list[Candidato] = []
    for c in calls:
        quando = c.data_hora if c.data_hora.tzinfo else c.data_hora.replace(tzinfo=timezone.utc)
        lead = por_lead.get(c.lead_id)
        cand = Candidato(
            call_id=str(c.id),
            lead_id=str(c.lead_id),
            nome_lead=(lead.nome if lead else "?"),
            data_hora=quando,
            estado=c.estado,
        )
        # "Recem passada" conta como de agora: a pergunta pos call sai 10 min
        # depois do horario, e ela e o caso de uso numero 1 do operador.
        if quando >= corte_passado:
            futuras.append(cand)
        elif incluir_passadas:
            passadas.append(cand)

    futuras.sort(key=lambda c: c.data_hora)          # a mais proxima primeiro
    passadas.sort(key=lambda c: c.data_hora, reverse=True)  # a mais recente primeiro
    return Busca(termo=termo, candidatos=(futuras + passadas)[:MAX_CANDIDATOS])


def texto_desambiguacao(busca: Busca) -> str:
    """Frase pronta pro WhatsApp quando deu 0 ou N. Nunca escolhe por conta."""
    if busca.vazio:
        return (
            f"Não achei nenhuma call de {busca.termo or 'quem você falou'}. "
            "Confere o nome como está cadastrado?"
        )
    linhas = "\n".join(
        f"{i + 1}. {c.nome_lead} · {c.quando} · {c.estado}"
        for i, c in enumerate(busca.candidatos)
    )
    return (
        f"Achei {len(busca.candidatos)} calls com esse nome. Qual delas?\n{linhas}\n"
        "Responda com o nome completo do lead."
    )
