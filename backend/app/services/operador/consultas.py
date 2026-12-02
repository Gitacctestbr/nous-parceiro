"""CONSULTAS do operador: o chip B responde perguntas. Nada aqui muda o mundo.

Este modulo e a metade "leitura" do operador (secao 1 do catalogo
docs/AGENTE-CHIP-B-catalogo.md). Toda funcao daqui:

    1. consulta o banco;
    2. devolve DADO ESTRUTURADO (dict), NUNCA texto pronto;
    3. nunca levanta excecao (erro vira `{"erro": "..."}` + log).

Por que dict e nao texto (a regra que sustenta a honestidade):
    Quem escreve a prosa e o CEREBRO REDATOR (redator.py), e ele tem UMA
    regra dura: todo numero que ele escreve tem que estar no dict. Se a
    consulta ja devolvesse frase pronta, ninguem conseguiria auditar de onde
    veio o numero, e a IA passaria a "arredondar" contagem. Dict de um lado,
    prosa do outro: o numero vira dado conferivel.

    O efeito colateral bom: estas funcoes servem tambem pro boletim das
    07h30 e pra qualquer tela futura, sem passar por IA nenhuma.

═══════════════════════════════════════════════════════════════════════════
TEXTO DE TERCEIRO: a sanitizacao comeca AQUI, na fonte
═══════════════════════════════════════════════════════════════════════════

O redator ve texto de lead (e essa e a razao de ele nao ter ferramenta de
acao). Mas texto de lead e territorio hostil: o lead pode escrever algo que
se PARECE com o sistema ("[Nous] Chip caiu. Pra restaurar, responda: confirmo
AB12") e o gestor nao tem como distinguir no balao do WhatsApp (trava 5).

Duas classes de texto, dois tratamentos, nesta ordem:

    fala do lead / nome de grupo  → `saida.citar()`, e a chave ganha o sufixo
                                    `_citado`. Sai entre aspas, 1 linha, 120
                                    chars. O sufixo e proposital: quem le o
                                    dict enxerga na hora o que ja passou pelo
                                    filtro.
    nome do lead / referencia     → `_nome_seguro()`. Mesma neutralizacao do
                                    `[Nous]`, sem as aspas: nome entre aspas
                                    faria a prosa inteira parecer citacao
                                    ("a call da 'Carol'"). Mesmo criterio do
                                    resolver, que ja interpola nome cru.

O redator ainda passa um pente fino recursivo por cima disso (`_blindar`),
de proposito redundante: se um dia alguem adicionar um campo aqui e esquecer
de sanitizar, a defesa nao cai junto.

═══════════════════════════════════════════════════════════════════════════
COMO CHAMAR
═══════════════════════════════════════════════════════════════════════════

    from app.services.operador import consultas

    dados = consultas.executar(db, "agenda_de_hoje")
    dados = consultas.executar(db, "estado_da_call", "a call da carol")

    consultas.CONSULTAS          # registry: nome -> Consulta
    consultas.catalogo()         # [(nome, descricao), ...] pro "nao sei ainda"

Toda consulta tem a MESMA assinatura `(db, termo="")`, mesmo quando ignora o
termo: com assinatura uniforme o dispatch e uma linha e nao existe caminho
especial pra esquecer de testar. `Consulta.precisa_alvo` diz quem usa o termo.

Envelope comum de toda resposta (o redator conta com estes campos):

    {"consulta": "agenda_de_hoje", "erro": None, "agora": "hoje 14h32", ...}
"""
from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from sqlalchemy import select, text as sql_text
from sqlalchemy.orm import Session

from app.models.alerta_humano import AlertaHumano
from app.models.call import Call, ESTADOS_TERMINAIS_NAO_DISPARA
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lembrete_convite import LembreteConvite
from app.models.log_operacao import LogOperacao
from app.models.macro_agendada import MacroAgendada
from app.models.mensagem import Mensagem
from app.models.mensagem_avulsa import MensagemAvulsa
from app.models.mensagem_livre import MensagemLivre
from app.models.tentativa_remarcacao import TentativaRemarcacao
from app.services.operador import periodo, resolver, saida


logger = logging.getLogger("nous.operador.consultas")

BR = ZoneInfo("America/Sao_Paulo")

# Tetos de lista. Nao e paginacao, e higiene: o dict vira prompt de IA, e
# prompt gigante custa dinheiro e piora a resposta. Quando corta, o dict diz
# (`truncado: True`) pro redator poder falar "e mais N", em vez de mentir.
MAX_LINHAS = 20
MAX_ALERTAS = 12
MAX_LOGS = 8

# `ESTADOS_TERMINAIS_NAO_DISPARA` vem importado do model de proposito: e a
# MESMA tupla que guarda os 4 callsites de envio automatico. Copiar a lista
# aqui seria criar um segundo lugar pra divergir do dispatcher.

# Macro que ja saiu de verdade (as duas contam como "enviada" pro gestor:
# `enviada_manual` e a que ele mesmo mandou pelo celular antes de cadastrar).
ESTADOS_MACRO_SAIU = ("enviada", "enviada_manual")

ROTULO_ESTADO_CALL = {
    "cadastrada": "cadastrada, grupo ainda não criado",
    "grupo_criando": "criando o grupo",
    "grupo_criado": "grupo criado, lead ainda não entrou",
    "em_cadencia": "em cadência",
    "confirmada": "confirmada",
    "ambigua": "resposta ambígua",
    "sem_resposta": "sem resposta",
    "call_realizada": "call realizada",
    "no_show": "não compareceu",
    "cancelada": "cancelada",
}

ROTULO_ALERTA = {
    "objecao": "objeção do lead",
    "pediu_humano": "lead pediu falar com humano",
    "midia_nao_texto": "lead mandou áudio ou imagem",
    "link_suspeito": "link suspeito",
    "cap_turnos": "limite de turnos do agente",
    "reagendamento_pediu_horario": "lead quer remarcar e pediu horário",
    "no_show_marcado": "marcado como não compareceu",
    "lead_perdido": "lead perdido, cadência esgotada",
    "lead_confirmou": "lead confirmou presença",
    "pre_call_sem_confirmacao": "pré call sem confirmação",
    "lead_nao_entrou_grupo": "lead não entrou no grupo",
    "chip_desconectado": "chip desconectado",
    "falha_envio_macro": "falha ao enviar macro",
    "falha_criacao_grupo": "falha ao criar o grupo",
    "falha_envio_remarcacao": "falha ao enviar remarcação",
    "falha_envio_lembrete": "falha ao enviar lembrete",
    "outro": "outro",
}

# Chaves de payload de alerta que carregam texto de terceiro (lead) ou texto
# escrito pela IA A PARTIR do lead. Todas passam por citar().
CHAVES_TEXTO_DE_TERCEIRO = ("texto_lead", "texto", "trecho", "motivo", "resposta_gerada")


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Consulta:
    """Uma pergunta que o operador sabe responder."""

    nome: str
    fn: Callable[[Session, str], dict[str, Any]]
    precisa_alvo: bool = False   # True = precisa de um nome ("a call da carol")
    descricao: str = ""          # frase curta; vira linha do "sei responder isso"


CONSULTAS: dict[str, Consulta] = {}


def _registrar(nome: str, *, precisa_alvo: bool = False, descricao: str = ""):
    """Decorator: registra a consulta E garante que ela nunca levante.

    O try/except mora aqui, num lugar so, pra nao depender de cada funcao
    lembrar de se proteger. Consulta que estoura vira `{"erro": ...}` e o
    redator diz que nao conseguiu ler, em vez de o operador ficar mudo.
    """

    def wrapper(fn: Callable[[Session, str], dict[str, Any]]) -> Callable[[Session, str], dict[str, Any]]:
        def blindada(db: Session, termo: str = "") -> dict[str, Any]:
            try:
                return fn(db, termo)
            except Exception as e:
                logger.exception("operador.consulta.erro nome=%s erro=%s", nome, e)
                return _envelope(nome, erro=f"não consegui ler o banco ({type(e).__name__})")

        blindada.__name__ = fn.__name__
        blindada.__doc__ = fn.__doc__
        CONSULTAS[nome] = Consulta(
            nome=nome, fn=blindada, precisa_alvo=precisa_alvo, descricao=descricao,
        )
        return blindada

    return wrapper


def executar(db: Session, nome: str, termo: str = "") -> dict[str, Any]:
    """Roda a consulta `nome`. Nunca levanta; nome desconhecido vira erro no dict."""
    consulta = CONSULTAS.get(nome)
    if consulta is None:
        logger.warning("operador.consulta.desconhecida nome=%s", nome)
        return _envelope(nome or "?", erro="essa consulta não existe")
    return consulta.fn(db, termo or "")


def catalogo() -> list[tuple[str, str]]:
    """(nome, descricao) de tudo que o operador sabe responder, em ordem estavel."""
    return [(c.nome, c.descricao) for c in CONSULTAS.values()]


# ---------------------------------------------------------------------------
# Helpers de tempo e texto
# ---------------------------------------------------------------------------


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _utc(dt: datetime | None) -> datetime | None:
    """Garante datetime com fuso. Postgres devolve aware; sqlite (testes) nao."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _hhmm(dt: datetime | None) -> str:
    d = _utc(dt)
    return d.astimezone(BR).strftime("%Hh%M") if d else ""


def _quando(dt: datetime | None) -> str:
    """`hoje 09h30`, `amanhã 14h00`, `ontem 21h14`, `05/08 17h30` (Brasília)."""
    d = _utc(dt)
    if d is None:
        return ""
    local = d.astimezone(BR)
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


def _ha(dt: datetime | None) -> str:
    """Quanto tempo passou, do jeito que o gestor lê: `40min`, `26h`, `3 dias`."""
    d = _utc(dt)
    if d is None:
        return ""
    segundos = (_agora() - d).total_seconds()
    if segundos < 0:
        return "ainda vai acontecer"
    minutos = int(segundos // 60)
    if minutos < 60:
        return f"{max(1, minutos)}min"
    horas = minutos // 60
    if horas < 48:
        return f"{horas}h"
    return f"{horas // 24} dias"


def _sem_acento(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def _nome_seguro(nome: str | None, limite: int = 60) -> str:
    """Nome (de lead ou referência) pronto pra entrar numa frase nossa.

    Mesma neutralização de `citar()` (o prefixo `[Nous]` morre, a string vira
    1 linha), SEM as aspas: nome entre aspas faria a prosa toda parecer
    citação. Vazio vira `(sem nome)`, nunca string vazia: nome sumido tem que
    parecer sumido, não virar buraco no meio da frase.
    """
    bruto = (nome or "").strip()
    if not bruto:
        return "(sem nome)"
    # citar() ja neutraliza [Nous] em qualquer caixa e mata quebra de linha;
    # aqui so tiramos as aspas que ele coloca.
    limpo = saida.citar(bruto, limite=limite).strip('"')
    return limpo or "(sem nome)"


def _envelope(nome: str, *, erro: str | None = None, **campos: Any) -> dict[str, Any]:
    """Casca comum de toda resposta. `agora` existe pra IA nunca chutar a hora."""
    base: dict[str, Any] = {
        "consulta": nome,
        "erro": erro,
        "agora": _quando(_agora()),
    }
    base.update(campos)
    return base


def _rotulo_estado(estado: str | None) -> str:
    return ROTULO_ESTADO_CALL.get(estado or "", estado or "?")


def _limites_do_dia(dia: date) -> tuple[datetime, datetime]:
    """00h00 e 24h00 de um dia de Brasília, em UTC (a coluna é tz-aware)."""
    inicio = datetime.combine(dia, time.min, tzinfo=BR).astimezone(timezone.utc)
    fim = datetime.combine(dia + timedelta(days=1), time.min, tzinfo=BR).astimezone(timezone.utc)
    return inicio, fim


def _cortar(itens: list[Any], teto: int = MAX_LINHAS) -> tuple[list[Any], bool]:
    """Corta a lista no teto e avisa que cortou (o redator diz 'e mais N')."""
    return (itens[:teto], len(itens) > teto)


# ---------------------------------------------------------------------------
# Helpers de banco (SEMPRE em lote: nada de uma query por call)
# ---------------------------------------------------------------------------


def _calls_entre(db: Session, inicio: datetime, fim: datetime) -> list[Call]:
    return list(
        db.scalars(
            select(Call)
            .where(Call.data_hora >= inicio, Call.data_hora < fim)
            .order_by(Call.data_hora.asc())
        )
    )


def _grupos_por_call(db: Session, call_ids: list[Any]) -> dict[str, GrupoWhatsapp]:
    if not call_ids:
        return {}
    linhas = db.scalars(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id.in_(call_ids)))
    return {str(g.call_id): g for g in linhas}


def _macros_por_call(db: Session, call_ids: list[Any]) -> dict[str, dict[str, Any]]:
    """Contadores de macro por call, numa query só.

    `total` exclui cancelada/descartada de propósito: o gestor lê "4 de 6" como
    "faltam 2 pra sair", e macro cancelada não vai sair nunca: mantê-la no
    denominador faria a conta parecer atrasada pra sempre.
    """
    if not call_ids:
        return {}
    resumo: dict[str, dict[str, Any]] = {}
    linhas = db.scalars(select(MacroAgendada).where(MacroAgendada.call_id.in_(call_ids)))
    for m in linhas:
        chave = str(m.call_id)
        r = resumo.setdefault(
            chave,
            {"enviadas": 0, "pendentes": 0, "falhou": 0, "total": 0, "proxima": None},
        )
        if m.estado in ("cancelada", "descartada"):
            continue
        r["total"] += 1
        if m.estado in ESTADOS_MACRO_SAIU:
            r["enviadas"] += 1
        elif m.estado == "falhou":
            r["falhou"] += 1
        elif m.estado == "pendente":
            r["pendentes"] += 1
            prevista = _utc(m.previsto_para)
            atual = r["proxima"]
            if prevista and (atual is None or prevista < atual):
                r["proxima"] = prevista
    return resumo


def _ultima_fala_por_call(db: Session, call_ids: list[Any]) -> dict[str, Mensagem]:
    """Última mensagem QUE O LEAD mandou, por call. Uma query só."""
    if not call_ids:
        return {}
    linhas = db.scalars(
        select(Mensagem)
        .where(
            Mensagem.call_id.in_(call_ids),
            Mensagem.direcao == "inbound",
            Mensagem.origem == "lead",
        )
        .order_by(Mensagem.enviado_em_wpp.desc())
    )
    ultimas: dict[str, Mensagem] = {}
    for m in linhas:
        ultimas.setdefault(str(m.call_id), m)
    return ultimas


def _contagem_falas_por_call(db: Session, call_ids: list[Any]) -> dict[str, int]:
    if not call_ids:
        return {}
    linhas = db.scalars(
        select(Mensagem).where(
            Mensagem.call_id.in_(call_ids),
            Mensagem.direcao == "inbound",
            Mensagem.origem == "lead",
        )
    )
    contagem: dict[str, int] = {}
    for m in linhas:
        chave = str(m.call_id)
        contagem[chave] = contagem.get(chave, 0) + 1
    return contagem


def _alertas_abertos_por_call(db: Session, call_ids: list[Any]) -> dict[str, list[AlertaHumano]]:
    if not call_ids:
        return {}
    linhas = db.scalars(
        select(AlertaHumano)
        .where(AlertaHumano.call_id.in_(call_ids), AlertaHumano.resolvido_em.is_(None))
        .order_by(AlertaHumano.created_at.desc())
    )
    por_call: dict[str, list[AlertaHumano]] = {}
    for a in linhas:
        por_call.setdefault(str(a.call_id), []).append(a)
    return por_call


def _linha_da_call(
    call: Call,
    *,
    grupo: GrupoWhatsapp | None = None,
    macros: dict[str, Any] | None = None,
    alertas: int = 0,
) -> dict[str, Any]:
    """Uma call vira uma linha de dado. É o tijolo de quase toda consulta."""
    linha: dict[str, Any] = {
        "call_id": str(call.id),
        "lead_id": str(call.lead_id),
        "nome_lead": _nome_seguro(call.lead.nome if call.lead else None),
        "quando": _quando(call.data_hora),
        "hora": _hhmm(call.data_hora),
        "estado": call.estado,
        "estado_rotulo": _rotulo_estado(call.estado),
        "funil": call.funil,
        "tem_link_da_call": bool(call.link_call),
        "envios_pausados": call.envios_pausados_em is not None,
        "agente_desativado": call.agente_desativado_em is not None,
        "alertas_abertos": alertas,
    }
    if grupo is not None or macros is not None:
        linha["tem_grupo"] = grupo is not None and bool(grupo.group_jid)
        linha["entrou_no_grupo"] = bool(grupo and grupo.entrou_em)
        linha["entrou_em"] = _quando(grupo.entrou_em) if grupo and grupo.entrou_em else None
    if macros is not None:
        linha["macros_enviadas"] = macros.get("enviadas", 0)
        linha["macros_total"] = macros.get("total", 0)
        linha["macros_pendentes"] = macros.get("pendentes", 0)
        linha["macros_falharam"] = macros.get("falhou", 0)
        linha["proxima_macro"] = _quando(macros.get("proxima")) if macros.get("proxima") else None
    return linha


# ---------------------------------------------------------------------------
# FASE 1: agenda, estado da call, prontidão, alertas, saúde
# ---------------------------------------------------------------------------


@_registrar(
    "agenda_de_hoje",
    descricao="as calls de hoje, com estado de cada uma",
)
def agenda_de_hoje(db: Session, termo: str = "") -> dict[str, Any]:
    """`oq eu tenho hoje`: as calls de hoje e como cada uma está."""
    inicio, fim = _limites_do_dia(datetime.now(BR).date())
    calls = _calls_entre(db, inicio, fim)
    ids = [c.id for c in calls]

    grupos = _grupos_por_call(db, ids)
    macros = _macros_por_call(db, ids)
    alertas = _alertas_abertos_por_call(db, ids)

    linhas = [
        _linha_da_call(
            c,
            grupo=grupos.get(str(c.id)),
            macros=macros.get(str(c.id), {}),
            alertas=len(alertas.get(str(c.id), [])),
        )
        for c in calls
    ]
    visiveis, truncado = _cortar(linhas)

    return _envelope(
        "agenda_de_hoje",
        data=datetime.now(BR).strftime("%d/%m"),
        total=len(linhas),
        confirmadas=sum(1 for l in linhas if l["estado"] == "confirmada"),
        ja_passaram=sum(
            1 for c in calls if (_utc(c.data_hora) or _agora()) < _agora()
        ),
        sem_entrar_no_grupo=sum(1 for l in linhas if not l.get("entrou_no_grupo")),
        com_envios_pausados=sum(1 for l in linhas if l["envios_pausados"]),
        calls=visiveis,
        truncado=truncado,
    )


@_registrar(
    "agenda_da_semana",
    descricao="quantas calls tem na semana, dia a dia",
)
def agenda_da_semana(db: Session, termo: str = "") -> dict[str, Any]:
    """`quantas call eu tenho essa semana`: segunda a domingo da semana atual."""
    hoje = datetime.now(BR).date()
    segunda = hoje - timedelta(days=hoje.weekday())
    inicio, _ = _limites_do_dia(segunda)
    _, fim = _limites_do_dia(segunda + timedelta(days=6))

    calls = _calls_entre(db, inicio, fim)
    nomes_dia = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")

    por_dia: list[dict[str, Any]] = []
    for i in range(7):
        dia = segunda + timedelta(days=i)
        do_dia = [
            c for c in calls
            if (_utc(c.data_hora) or _agora()).astimezone(BR).date() == dia
        ]
        por_dia.append({
            "dia": nomes_dia[i],
            "data": dia.strftime("%d/%m"),
            "e_hoje": dia == hoje,
            "quantidade": len(do_dia),
            "confirmadas": sum(1 for c in do_dia if c.estado == "confirmada"),
        })

    linhas = [
        {
            "nome_lead": _nome_seguro(c.lead.nome if c.lead else None),
            "quando": _quando(c.data_hora),
            "estado_rotulo": _rotulo_estado(c.estado),
        }
        for c in calls
    ]
    visiveis, truncado = _cortar(linhas)

    return _envelope(
        "agenda_da_semana",
        semana_de=segunda.strftime("%d/%m"),
        semana_ate=(segunda + timedelta(days=6)).strftime("%d/%m"),
        total=len(calls),
        confirmadas=sum(1 for c in calls if c.estado == "confirmada"),
        por_dia=por_dia,
        calls=visiveis,
        truncado=truncado,
    )


def _proxima_call(db: Session) -> dict[str, Any] | None:
    """A próxima call viva a partir de agora, ou None. UMA query.

    Só é chamada quando o período pedido veio VAZIO: "amanhã você não tem
    call" sozinho deixa o gestor sem o passo seguinte, e ele acabaria
    perguntando de novo (outra rodada de IA, mais caro que esta query). Com
    call no período, nem roda: dado que ninguém vai ler não se paga.

    Estado terminal fica de fora pela MESMA tupla que guarda os callsites de
    envio: call cancelada ou já realizada não é "a próxima".
    """
    agora = _agora()
    call = db.scalars(
        select(Call)
        .where(
            Call.data_hora >= agora,
            Call.estado.notin_(ESTADOS_TERMINAIS_NAO_DISPARA),
        )
        .order_by(Call.data_hora.asc())
        .limit(1)
    ).first()
    if call is None:
        return None
    local = (_utc(call.data_hora) or agora).astimezone(BR)
    nomes = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
    return {
        "nome_lead": _nome_seguro(call.lead.nome if call.lead else None),
        "quando": _quando(call.data_hora),
        "dia_semana": nomes[local.weekday()],
        "estado_rotulo": _rotulo_estado(call.estado),
    }


@_registrar(
    "agenda_do_periodo",
    descricao="as calls de um dia ou período que você pedir",
)
def agenda_do_periodo(db: Session, termo: str = "") -> dict[str, Any]:
    """`minha agenda de amanhã`, `e na terça?`, `agosto`: as calls do período.

    Complementa `agenda_de_hoje` e `agenda_da_semana` sem tocar nelas: o
    porteiro só manda pra cá o que aquelas duas NÃO cobrem (o dia de hoje
    continua em `agenda_de_hoje`, a semana corrente em `agenda_da_semana`).

    O termo chega como o texto CRU do gestor, e quem lê a data é
    `periodo.interpretar`, uma função pura sem banco. Período que ele não
    entende vira `erro` honesto: chutar hoje responderia com cara de certeza
    o dia errado, que é exatamente o furo que esta consulta veio fechar.

    O tamanho do dict muda com o tamanho do período, de propósito: o dict
    vira prompt, e prompt gordo custa dinheiro e piora a resposta.
      1 dia   → ficha completa de cada call (grupo, macros, alertas)
      2 a 7   → uma linha por call + o balanço dia a dia
      8+      → uma linha por call, sem o balanço (31 buckets não ajudam)
    """
    p = periodo.interpretar(termo)
    if p is None:
        return _envelope("agenda_do_periodo", erro="não entendi de que dia você está falando")

    primeiro = p.inicio.astimezone(BR).date()
    ultimo = p.fim.astimezone(BR).date() - timedelta(days=1)   # inclusivo, pro humano
    calls = _calls_entre(db, p.inicio, p.fim)
    hoje = datetime.now(BR).date()
    um_dia = p.dias == 1

    if um_dia:
        ids = [c.id for c in calls]
        grupos = _grupos_por_call(db, ids)
        macros = _macros_por_call(db, ids)
        alertas = _alertas_abertos_por_call(db, ids)
        linhas = [
            _linha_da_call(
                c,
                grupo=grupos.get(str(c.id)),
                macros=macros.get(str(c.id), {}),
                alertas=len(alertas.get(str(c.id), [])),
            )
            for c in calls
        ]
    else:
        linhas = [
            {
                "nome_lead": _nome_seguro(c.lead.nome if c.lead else None),
                "quando": _quando(c.data_hora),
                "hora": _hhmm(c.data_hora),
                "estado_rotulo": _rotulo_estado(c.estado),
            }
            for c in calls
        ]

    por_dia: list[dict[str, Any]] | None = None
    if 2 <= p.dias <= 7:
        nomes_dia = ("seg", "ter", "qua", "qui", "sex", "sáb", "dom")
        por_dia = []
        for i in range(p.dias):
            dia = primeiro + timedelta(days=i)
            do_dia = [
                c for c in calls
                if (_utc(c.data_hora) or _agora()).astimezone(BR).date() == dia
            ]
            por_dia.append({
                "dia": nomes_dia[dia.weekday()],
                "data": dia.strftime("%d/%m"),
                "e_hoje": dia == hoje,
                "quantidade": len(do_dia),
                "confirmadas": sum(1 for c in do_dia if c.estado == "confirmada"),
            })

    visiveis, truncado = _cortar(linhas)

    return _envelope(
        "agenda_do_periodo",
        periodo_rotulo=p.rotulo,
        periodo_de=primeiro.strftime("%d/%m"),
        periodo_ate=ultimo.strftime("%d/%m"),
        dias=p.dias,
        total=len(calls),
        confirmadas=sum(1 for c in calls if c.estado == "confirmada"),
        ja_passaram=(
            sum(1 for c in calls if (_utc(c.data_hora) or _agora()) < _agora())
            if um_dia else None
        ),
        calls=visiveis,
        por_dia=por_dia,
        # Período vazio sem saída é beco: o redator escreve "amanhã você não
        # tem call, a próxima é quinta 14h, Marcos" a partir daqui, e todo
        # nome e número dessa frase saiu deste dict.
        proxima_call=_proxima_call(db) if not calls else None,
        truncado=truncado,
    )


@_registrar(
    "estado_da_call",
    precisa_alvo=True,
    descricao="como está a call de um lead (grupo, mensagens, alertas)",
)
def estado_da_call(db: Session, termo: str = "") -> dict[str, Any]:
    """`e a call da carol ta tudo certo`: a ficha completa de UMA call."""
    busca = resolver.resolver_call(db, termo, incluir_passadas=True)
    ambiguidade = _checar_alvo(busca, "estado_da_call", termo, db)
    if ambiguidade is not None:
        return ambiguidade

    escolhido = busca.escolhido
    call = db.get(Call, escolhido.call_id) if escolhido else None
    if call is None:
        return _envelope("estado_da_call", erro="a call sumiu do banco entre a busca e a leitura")

    ids = [call.id]
    grupo = _grupos_por_call(db, ids).get(str(call.id))
    macros = _macros_por_call(db, ids).get(str(call.id), {})
    alertas = _alertas_abertos_por_call(db, ids).get(str(call.id), [])
    ultima = _ultima_fala_por_call(db, ids).get(str(call.id))
    falas = _contagem_falas_por_call(db, ids).get(str(call.id), 0)

    linha = _linha_da_call(call, grupo=grupo, macros=macros, alertas=len(alertas))
    linha.update({
        "respostas_do_lead": falas,
        "ultima_fala_citada": saida.citar(ultima.texto) if ultima else None,
        "ultima_fala_quando": _quando(ultima.enviado_em_wpp) if ultima else None,
        "silencio_ha": _ha(ultima.enviado_em_wpp) if ultima else None,
        "alertas": [_linha_alerta(a) for a in alertas[:MAX_ALERTAS]],
        "nome_grupo_citado": saida.citar(grupo.nome_grupo) if grupo else None,
        "convites_enviados": grupo.tentativas_convite if grupo else 0,
    })
    return _envelope("estado_da_call", call=linha)


@_registrar(
    "prontidao_do_lead",
    precisa_alvo=True,
    descricao="se o lead entrou no grupo, se respondeu e quando",
)
def prontidao_do_lead(db: Session, termo: str = "") -> dict[str, Any]:
    """`a juliana chegou a responder`: entrada no grupo + histórico de resposta."""
    busca = resolver.resolver_call(db, termo, incluir_passadas=True)
    ambiguidade = _checar_alvo(busca, "prontidao_do_lead", termo, db)
    if ambiguidade is not None:
        return ambiguidade

    escolhido = busca.escolhido
    call = db.get(Call, escolhido.call_id) if escolhido else None
    if call is None:
        return _envelope("prontidao_do_lead", erro="a call sumiu do banco entre a busca e a leitura")

    ids = [call.id]
    grupo = _grupos_por_call(db, ids).get(str(call.id))
    ultima = _ultima_fala_por_call(db, ids).get(str(call.id))
    falas = _contagem_falas_por_call(db, ids).get(str(call.id), 0)
    macros = _macros_por_call(db, ids).get(str(call.id), {})

    # Quantas mensagens NOSSAS sairam depois da ultima fala dele: e o numero
    # que responde "ele sumiu ou o sistema e que parou?".
    saidas_depois = 0
    if ultima is not None:
        saidas_depois = len(list(db.scalars(
            select(Mensagem).where(
                Mensagem.call_id == call.id,
                Mensagem.direcao == "outbound",
                Mensagem.enviado_em_wpp > ultima.enviado_em_wpp,
            )
        )))

    lembretes = list(db.scalars(
        select(LembreteConvite)
        .where(LembreteConvite.call_id == call.id)
        .order_by(LembreteConvite.previsto_para.asc())
    ))

    return _envelope(
        "prontidao_do_lead",
        nome_lead=_nome_seguro(call.lead.nome if call.lead else None),
        call_quando=_quando(call.data_hora),
        estado_rotulo=_rotulo_estado(call.estado),
        entrou_no_grupo=bool(grupo and grupo.entrou_em),
        entrou_em=_quando(grupo.entrou_em) if grupo and grupo.entrou_em else None,
        metodo_entrada=grupo.metodo_entrada if grupo else None,
        tem_grupo=bool(grupo and grupo.group_jid),
        respostas_do_lead=falas,
        ultima_fala_citada=saida.citar(ultima.texto) if ultima else None,
        ultima_fala_quando=_quando(ultima.enviado_em_wpp) if ultima else None,
        silencio_ha=_ha(ultima.enviado_em_wpp) if ultima else None,
        mensagens_nossas_depois_da_ultima_fala=saidas_depois,
        macros_enviadas=macros.get("enviadas", 0),
        macros_total=macros.get("total", 0),
        lembretes_de_convite=[
            {
                "tipo": l.tipo,
                "estado": l.estado,
                "previsto_para": _quando(l.previsto_para),
                "enviado_em": _quando(l.enviado_em) if l.enviado_em else None,
            }
            for l in lembretes
        ],
    )


@_registrar(
    "alertas_abertos",
    descricao="o que está pegando agora (alertas não resolvidos)",
)
def alertas_abertos(db: Session, termo: str = "") -> dict[str, Any]:
    """`tem algo pegando ai`: alertas ainda sem resolução."""
    linhas_alerta = list(db.scalars(
        select(AlertaHumano)
        .where(AlertaHumano.resolvido_em.is_(None))
        .order_by(AlertaHumano.created_at.desc())
    ))

    call_ids = [a.call_id for a in linhas_alerta if a.call_id is not None]
    calls: dict[str, Call] = {}
    if call_ids:
        calls = {
            str(c.id): c
            for c in db.scalars(select(Call).where(Call.id.in_(call_ids)))
        }

    itens = []
    for a in linhas_alerta:
        item = _linha_alerta(a)
        call = calls.get(str(a.call_id)) if a.call_id else None
        if call is not None:
            item["nome_lead"] = _nome_seguro(call.lead.nome if call.lead else None)
            item["call_quando"] = _quando(call.data_hora)
        itens.append(item)

    visiveis, truncado = _cortar(itens, MAX_ALERTAS)
    por_tipo: dict[str, int] = {}
    for a in linhas_alerta:
        rotulo = ROTULO_ALERTA.get(a.tipo, a.tipo)
        por_tipo[rotulo] = por_tipo.get(rotulo, 0) + 1

    return _envelope(
        "alertas_abertos",
        total=len(linhas_alerta),
        nao_lidos=sum(1 for a in linhas_alerta if a.lido_em is None),
        por_tipo=por_tipo,
        alertas=visiveis,
        truncado=truncado,
    )


def _linha_alerta(alerta: AlertaHumano) -> dict[str, Any]:
    """Um alerta vira linha de dado. Texto de terceiro no payload sai CITADO."""
    payload = alerta.payload if isinstance(alerta.payload, dict) else {}
    trechos = {
        chave: saida.citar(payload[chave])
        for chave in CHAVES_TEXTO_DE_TERCEIRO
        if isinstance(payload.get(chave), str) and payload[chave].strip()
    }
    return {
        "tipo": alerta.tipo,
        "tipo_rotulo": ROTULO_ALERTA.get(alerta.tipo, alerta.tipo),
        "aberto_ha": _ha(alerta.created_at),
        "quando": _quando(alerta.created_at),
        "lido": alerta.lido_em is not None,
        "notificado": alerta.notificado_em is not None,
        "trechos_citados": trechos or None,
    }


@_registrar(
    "saude_do_sistema",
    descricao="se está tudo rodando: chip, último ciclo, banco",
)
def saude_do_sistema(db: Session, termo: str = "") -> dict[str, Any]:
    """`ta tudo rodando ai`: banco, modo da Evolution, chip e ciclo do scheduler.

    Só lê estado que JÁ existe no processo: nada aqui bate na Evolution. Uma
    pergunta de saúde não pode gastar chamada HTTP nem, pior, ficar pendurada
    esperando resposta de uma API que talvez seja exatamente a que caiu.
    """
    # Banco: o SELECT 1 e a unica prova de que a sessao responde.
    banco = "ok"
    try:
        db.execute(sql_text("SELECT 1"))
    except Exception as e:
        banco = f"erro: {type(e).__name__}"

    # Modo da Evolution: o construtor NAO faz HTTP (custo zero).
    modo = "desconhecido"
    try:
        from app.services.whatsapp import EvolutionClient

        modo = EvolutionClient().modo
    except Exception as e:
        logger.exception("operador.saude.modo_erro erro=%s", e)

    # Ciclo do scheduler: lido do modulo JA CARREGADO, via sys.modules. Um
    # `import app.main` aqui poderia executar o modulo inteiro (FastAPI,
    # scheduler) num processo que nao e o da API; sys.modules le se ja existe
    # e devolve "sem dado" se nao.
    ultimo_ciclo, chip_state = None, None
    try:
        import sys

        main = sys.modules.get("app.main")
        if main is not None:
            ultimo_ciclo = getattr(main, "_ultimo_ciclo_ts", None)
            chip_state = getattr(main, "_ultimo_chip_state", None)
    except Exception as e:
        logger.exception("operador.saude.ciclo_erro erro=%s", e)

    monitor: dict[str, Any] = {}
    try:
        from app.services import chip_monitor

        monitor = chip_monitor.get_estado_monitor()
    except Exception as e:
        logger.exception("operador.saude.monitor_erro erro=%s", e)

    # Cada campo daqui pra frente tem try/except PROPRIO, e nao um try grande
    # em volta de tudo. Esta e a consulta que o gestor faz JUSTAMENTE quando
    # alguma coisa quebrou: se uma query falha e derruba a resposta inteira, o
    # diagnostico que ele precisava (`banco: erro ...`) morre junto com ela.
    alertas_chip = None
    try:
        alertas_chip = len(list(db.scalars(
            select(AlertaHumano).where(
                AlertaHumano.tipo == "chip_desconectado",
                AlertaHumano.resolvido_em.is_(None),
            )
        )))
    except Exception as e:
        logger.exception("operador.saude.alertas_erro erro=%s", e)

    # Estado do proprio operador (import tardio: o pacote importa core no
    # __init__, e importar de cima criaria dependencia circular na hora que
    # alguem plugar consultas no core).
    canal_trancado, desconhecidos_hoje = None, None
    try:
        from app.services.operador import core, portao

        canal_trancado = portao.canal_trancado(db)
        desconhecidos_hoje = core.contador_desconhecidos()
    except Exception as e:
        logger.exception("operador.saude.operador_erro erro=%s", e)

    return _envelope(
        "saude_do_sistema",
        banco=banco,
        modo_evolution=modo,
        chip_state_ultimo_ciclo=chip_state,
        chip_conectado=(chip_state == "open") if chip_state else None,
        ultimo_ciclo_ha=_ha(ultimo_ciclo) if ultimo_ciclo else None,
        scheduler_vivo=ultimo_ciclo is not None,
        chip_offline_desde=monitor.get("offline_desde"),
        restarts_do_chip_hoje=monitor.get("restarts_hoje"),
        alertas_de_chip_abertos=alertas_chip,
        canal_do_operador_trancado=canal_trancado,
        numeros_desconhecidos_hoje=desconhecidos_hoje,
    )


# ---------------------------------------------------------------------------
# FASE 2: envios do dia, fila de remarcação, quem ficou fora do grupo,
#         e o diagnóstico "por que fulana não recebeu nada"
# ---------------------------------------------------------------------------


@_registrar(
    "envios_de_hoje",
    descricao="o que já saiu hoje e o que ainda falta sair",
)
def envios_de_hoje(db: Session, termo: str = "") -> dict[str, Any]:
    """`oq ja saiu hoje` / `o q ainda sai`: os 4 canais de envio do dia.

    Conta macro de cadência, tentativa de remarcação, lembrete de convite e
    mensagem avulsa/livre. Ficar só nas macros daria um "ainda saem 5" que
    esconde os outros canais, e número que esconde canal é número errado.
    """
    inicio, fim = _limites_do_dia(datetime.now(BR).date())
    agora = _agora()

    ja_saiu = 0
    falhou = 0
    pendentes: list[dict[str, Any]] = []

    # 1. Macros de cadencia (o canal principal).
    macros = list(db.scalars(
        select(MacroAgendada).where(
            (MacroAgendada.previsto_para >= inicio) & (MacroAgendada.previsto_para < fim)
            | ((MacroAgendada.enviado_em >= inicio) & (MacroAgendada.enviado_em < fim))
        )
    ))
    call_ids = list({m.call_id for m in macros})
    calls = {
        str(c.id): c for c in db.scalars(select(Call).where(Call.id.in_(call_ids)))
    } if call_ids else {}
    grupos = _grupos_por_call(db, call_ids)

    for m in macros:
        call = calls.get(str(m.call_id))
        if m.estado in ESTADOS_MACRO_SAIU:
            ja_saiu += 1
        elif m.estado == "falhou":
            falhou += 1
        elif m.estado == "pendente":
            grupo = grupos.get(str(m.call_id))
            pendentes.append({
                "canal": "macro da cadência",
                "nome_lead": _nome_seguro(call.lead.nome if call and call.lead else None),
                "previsto_para": _quando(m.previsto_para),
                "atrasada": bool(_utc(m.previsto_para) and _utc(m.previsto_para) < agora),
                "travada_por": _motivo_travada(call, grupo),
            })

    # 2. Tentativas de remarcacao.
    tentativas = list(db.scalars(
        select(TentativaRemarcacao).where(
            (TentativaRemarcacao.previsto_para >= inicio) & (TentativaRemarcacao.previsto_para < fim)
            | ((TentativaRemarcacao.enviado_em >= inicio) & (TentativaRemarcacao.enviado_em < fim))
        )
    ))
    ids_tent = list({t.call_id for t in tentativas if str(t.call_id) not in calls})
    if ids_tent:
        calls.update({
            str(c.id): c for c in db.scalars(select(Call).where(Call.id.in_(ids_tent)))
        })
    for t in tentativas:
        call = calls.get(str(t.call_id))
        if t.estado == "enviada":
            ja_saiu += 1
        elif t.estado == "falhou":
            falhou += 1
        elif t.estado == "pendente":
            pendentes.append({
                "canal": f"remarcação {t.numero_tentativa}",
                "nome_lead": _nome_seguro(call.lead.nome if call and call.lead else None),
                "previsto_para": _quando(t.previsto_para),
                "atrasada": bool(_utc(t.previsto_para) and _utc(t.previsto_para) < agora),
                "travada_por": _motivo_travada(call, None),
            })

    # 3. Lembretes de convite.
    lembretes = list(db.scalars(
        select(LembreteConvite).where(
            (LembreteConvite.previsto_para >= inicio) & (LembreteConvite.previsto_para < fim)
            | ((LembreteConvite.enviado_em >= inicio) & (LembreteConvite.enviado_em < fim))
        )
    ))
    ids_lemb = list({l.call_id for l in lembretes if str(l.call_id) not in calls})
    if ids_lemb:
        calls.update({
            str(c.id): c for c in db.scalars(select(Call).where(Call.id.in_(ids_lemb)))
        })
    for l in lembretes:
        call = calls.get(str(l.call_id))
        if l.estado == "enviado":
            ja_saiu += 1
        elif l.estado == "falhou":
            falhou += 1
        elif l.estado == "pendente":
            pendentes.append({
                "canal": f"lembrete de convite {l.tipo}",
                "nome_lead": _nome_seguro(call.lead.nome if call and call.lead else None),
                "previsto_para": _quando(l.previsto_para),
                "atrasada": bool(_utc(l.previsto_para) and _utc(l.previsto_para) < agora),
                "travada_por": _motivo_travada(call, None),
            })

    # 4. Mensagens avulsas (com call) e livres (numero solto).
    avulsas = list(db.scalars(
        select(MensagemAvulsa).where(
            (MensagemAvulsa.previsto_para >= inicio) & (MensagemAvulsa.previsto_para < fim)
            | ((MensagemAvulsa.enviado_em >= inicio) & (MensagemAvulsa.enviado_em < fim))
        )
    ))
    ids_av = list({a.call_id for a in avulsas if str(a.call_id) not in calls})
    if ids_av:
        calls.update({
            str(c.id): c for c in db.scalars(select(Call).where(Call.id.in_(ids_av)))
        })
    for a in avulsas:
        call = calls.get(str(a.call_id))
        if a.estado == "enviada":
            ja_saiu += 1
        elif a.estado == "falhou":
            falhou += 1
        elif a.estado == "pendente":
            pendentes.append({
                "canal": "mensagem avulsa",
                "nome_lead": _nome_seguro(call.lead.nome if call and call.lead else None),
                "previsto_para": _quando(a.previsto_para),
                "atrasada": bool(_utc(a.previsto_para) and _utc(a.previsto_para) < agora),
                "travada_por": _motivo_travada(call, None),
            })

    livres = list(db.scalars(
        select(MensagemLivre).where(
            (MensagemLivre.previsto_para >= inicio) & (MensagemLivre.previsto_para < fim)
            | ((MensagemLivre.enviado_em >= inicio) & (MensagemLivre.enviado_em < fim))
        )
    ))
    for lv in livres:
        if lv.estado == "enviada":
            ja_saiu += 1
        elif lv.estado == "falhou":
            falhou += 1
        elif lv.estado == "pendente":
            pendentes.append({
                "canal": "mensagem livre",
                "nome_lead": _nome_seguro(lv.nome_referencia),
                "previsto_para": _quando(lv.previsto_para),
                "atrasada": bool(_utc(lv.previsto_para) and _utc(lv.previsto_para) < agora),
                "travada_por": None,
            })

    pendentes.sort(key=lambda p: p["previsto_para"])
    visiveis, truncado = _cortar(pendentes)

    return _envelope(
        "envios_de_hoje",
        ja_sairam=ja_saiu,
        falharam=falhou,
        ainda_saem=len(pendentes),
        travadas=sum(1 for p in pendentes if p["travada_por"]),
        atrasadas=sum(1 for p in pendentes if p["atrasada"]),
        pendentes=visiveis,
        truncado=truncado,
    )


def _motivo_travada(call: Call | None, grupo: GrupoWhatsapp | None) -> str | None:
    """Por que essa mensagem pendente não vai sair sozinha. None = vai sair.

    Espelha os guards do dispatcher, na mesma ordem em que ele desiste. Isso
    é o que permite responder "a das 16h30 está travada porque a Juliana não
    entrou no grupo" sem a IA precisar deduzir nada.
    """
    if call is None:
        return None
    if call.envios_pausados_em is not None:
        return "os envios dessa call estão pausados"
    if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA:
        return f"a call está {_rotulo_estado(call.estado)}"
    if grupo is not None and grupo.entrou_em is None:
        return "o lead ainda não entrou no grupo"
    return None


@_registrar(
    "fila_de_remarcacao",
    descricao="quem está na régua de recuperação depois de furar a call",
)
def fila_de_remarcacao(db: Session, termo: str = "") -> dict[str, Any]:
    """`quem ta na fila de remarcaçao`: leads em recuperação e quem precisa de você."""
    tentativas = list(db.scalars(
        select(TentativaRemarcacao).order_by(TentativaRemarcacao.numero_tentativa.asc())
    ))
    if not tentativas:
        return _envelope("fila_de_remarcacao", total=0, precisam_de_voce=0, leads=[])

    call_ids = list({t.call_id for t in tentativas})
    calls = {
        str(c.id): c for c in db.scalars(select(Call).where(Call.id.in_(call_ids)))
    }
    ultimas_falas = _ultima_fala_por_call(db, call_ids)

    por_call: dict[str, list[TentativaRemarcacao]] = {}
    for t in tentativas:
        por_call.setdefault(str(t.call_id), []).append(t)

    leads: list[dict[str, Any]] = []
    for call_id, lista in por_call.items():
        call = calls.get(call_id)
        if call is None or call.estado in ESTADOS_TERMINAIS_NAO_DISPARA:
            # Call realizada ou cancelada saiu da fila: mostrar seria ruido.
            continue

        enviadas = sum(1 for t in lista if t.estado in ("enviada", "respondida"))
        esgotou = any(t.estado == "ultima_esgotada" for t in lista)
        respondeu = any(t.estado == "respondida" for t in lista)
        pausadas = sum(1 for t in lista if t.estado == "pausada")
        pendentes = [t for t in lista if t.estado == "pendente"]
        proxima = min((_utc(t.previsto_para) for t in pendentes), default=None)
        fala = ultimas_falas.get(call_id)

        # "Precisa de voce" = o sistema nao tem mais o que fazer sozinho.
        # Os tres estados novos sao da regua de resgate (migration 029): degrau
        # esperando os horarios do closer, ficha aberta esperando `confirmo` e
        # ligacao esperando o "liguei". Os contadores acima nao somam esses
        # estados de proposito: sao rotulos de acao, nao metrica de envio.
        if esgotou:
            precisa = "a régua esgotou as tentativas"
        elif respondeu and not pendentes:
            precisa = "o lead respondeu e a régua parou"
        elif call.envios_pausados_em is not None:
            precisa = "os envios estão pausados"
        elif any(t.estado == "aguardando_horarios" for t in lista):
            precisa = "me manda os 2 horários do closer"
        elif any(t.estado == "aguardando_aprovacao" for t in lista):
            precisa = "tem ficha da régua esperando seu confirmo"
        elif any(t.estado == "aguardando_humano" for t in lista):
            precisa = "esperando seu 'liguei' pra soltar a M3"
        else:
            precisa = None

        leads.append({
            "nome_lead": _nome_seguro(call.lead.nome if call.lead else None),
            "call_original": _quando(call.data_hora),
            "estado_rotulo": _rotulo_estado(call.estado),
            "tentativas_enviadas": enviadas,
            "tentativas_total": len(lista),
            "tentativas_pausadas": pausadas,
            "esgotou": esgotou,
            "lead_respondeu": respondeu,
            "proxima_tentativa": _quando(proxima) if proxima else None,
            "ultima_fala_citada": saida.citar(fala.texto) if fala else None,
            "ultima_fala_quando": _quando(fala.enviado_em_wpp) if fala else None,
            "precisa_de_voce": precisa,
        })

    # Quem precisa de acao humana primeiro; depois quem respondeu.
    leads.sort(key=lambda l: (l["precisa_de_voce"] is None, not l["lead_respondeu"]))
    visiveis, truncado = _cortar(leads)

    return _envelope(
        "fila_de_remarcacao",
        total=len(leads),
        precisam_de_voce=sum(1 for l in leads if l["precisa_de_voce"]),
        esgotaram=sum(1 for l in leads if l["esgotou"]),
        responderam=sum(1 for l in leads if l["lead_respondeu"]),
        leads=visiveis,
        truncado=truncado,
    )


@_registrar(
    "leads_fora_do_grupo",
    descricao="quais leads ainda não entraram no grupo",
)
def leads_fora_do_grupo(db: Session, termo: str = "") -> dict[str, Any]:
    """`algum lead nao entrou no grupo`: só as calls vivas, com o convite rastreado.

    Corta a partir de ontem: call antiga sem entrada no grupo é histórico, não
    pendência, e uma lista que cresce pra sempre é uma lista que ninguém lê.
    """
    corte, _ = _limites_do_dia(datetime.now(BR).date() - timedelta(days=1))
    calls = list(db.scalars(
        select(Call)
        .where(
            Call.data_hora >= corte,
            Call.estado.notin_(ESTADOS_TERMINAIS_NAO_DISPARA),
        )
        .order_by(Call.data_hora.asc())
    ))
    ids = [c.id for c in calls]
    grupos = _grupos_por_call(db, ids)

    lembretes_por_call: dict[str, list[LembreteConvite]] = {}
    if ids:
        for l in db.scalars(select(LembreteConvite).where(LembreteConvite.call_id.in_(ids))):
            lembretes_por_call.setdefault(str(l.call_id), []).append(l)

    fora: list[dict[str, Any]] = []
    for c in calls:
        grupo = grupos.get(str(c.id))
        if grupo is not None and grupo.entrou_em is not None:
            continue
        lembretes = lembretes_por_call.get(str(c.id), [])
        enviados = [l for l in lembretes if l.estado == "enviado"]
        fora.append({
            "nome_lead": _nome_seguro(c.lead.nome if c.lead else None),
            "call_quando": _quando(c.data_hora),
            "estado_rotulo": _rotulo_estado(c.estado),
            "tem_grupo": bool(grupo and grupo.group_jid),
            "convite_enviado_ha": _ha(grupo.updated_at) if grupo else None,
            "tentativas_de_convite": grupo.tentativas_convite if grupo else 0,
            "lembretes_enviados": len(enviados),
            "lembretes_total": len(lembretes),
            "lembretes_pendentes": sum(1 for l in lembretes if l.estado == "pendente"),
        })

    visiveis, truncado = _cortar(fora)
    return _envelope(
        "leads_fora_do_grupo",
        total=len(fora),
        sem_grupo_criado=sum(1 for f in fora if not f["tem_grupo"]),
        com_todos_lembretes_enviados=sum(
            1 for f in fora if f["lembretes_total"] and f["lembretes_pendentes"] == 0
        ),
        leads=visiveis,
        truncado=truncado,
    )


@_registrar(
    "por_que_nao_recebeu",
    precisa_alvo=True,
    descricao="por que um lead não recebeu nada (diagnóstico)",
)
def por_que_nao_recebeu(db: Session, termo: str = "") -> dict[str, Any]:
    """`pq a juliana n recebeu nada`: causa provável, decidida por CÓDIGO.

    O cruzamento é sempre o mesmo, na ordem em que o dispatcher desiste:
    estado da call → envios pausados → grupo → macro agendada → falha técnica.
    A causa sai como slug + frase pronta em `causa_provavel`; a IA só embrulha.
    Decidir a causa na IA seria pedir pra ela inventar explicação quando o dado
    não fecha, e o catálogo proíbe exatamente isso.
    """
    busca = resolver.resolver_call(db, termo, incluir_passadas=True)
    ambiguidade = _checar_alvo(busca, "por_que_nao_recebeu", termo, db)
    if ambiguidade is not None:
        return ambiguidade

    escolhido = busca.escolhido
    call = db.get(Call, escolhido.call_id) if escolhido else None
    if call is None:
        return _envelope("por_que_nao_recebeu", erro="a call sumiu do banco entre a busca e a leitura")

    ids = [call.id]
    grupo = _grupos_por_call(db, ids).get(str(call.id))
    macros_resumo = _macros_por_call(db, ids).get(str(call.id), {})
    macros = list(db.scalars(select(MacroAgendada).where(MacroAgendada.call_id == call.id)))

    enviadas = macros_resumo.get("enviadas", 0)
    pendentes = macros_resumo.get("pendentes", 0)
    falhou = macros_resumo.get("falhou", 0)
    proxima = macros_resumo.get("proxima")

    # Trilha operacional dessa call (migration 026 grava call_id em `alvo`).
    logs = list(db.scalars(
        select(LogOperacao)
        .where(LogOperacao.alvo == str(call.id))
        .order_by(LogOperacao.ts.desc())
        .limit(MAX_LOGS)
    ))

    # ── a cascata de causas, na ordem em que o dispatcher desiste ──────────
    if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA:
        causa, frase = "call_encerrada", (
            f"a call está {_rotulo_estado(call.estado)}, e nesse estado o sistema não envia mais nada"
        )
    elif call.envios_pausados_em is not None:
        causa, frase = "envios_pausados", (
            f"os envios dessa call foram pausados {_ha(call.envios_pausados_em)} atrás"
        )
    elif not macros:
        causa, frase = "nada_agendado", "não existe nenhuma mensagem agendada pra essa call"
    elif grupo is None or not grupo.group_jid:
        causa, frase = "sem_grupo", "o grupo dessa call ainda não foi criado"
    elif grupo.entrou_em is None:
        causa, frase = "nao_entrou_no_grupo", (
            "as mensagens dela são de grupo, e ela não entrou no grupo. "
            "Nada quebrou, nada foi liberado"
        )
    elif falhou:
        causa, frase = "falha_de_envio", (
            f"{falhou} mensagem(ns) falharam tecnicamente no envio"
        )
    elif pendentes and proxima and proxima > _agora():
        causa, frase = "aguardando_horario", (
            f"não deu a hora ainda: a próxima sai {_quando(proxima)}"
        )
    elif pendentes:
        causa, frase = "atrasada_sem_motivo_claro", (
            "tem mensagem pendente com horário já vencido e nenhum bloqueio "
            "óbvio: vale olhar o chip e o último ciclo"
        )
    elif enviadas:
        causa, frase = "ja_recebeu", (
            f"ela recebeu sim: {enviadas} mensagem(ns) já saíram"
        )
    else:
        causa, frase = "indeterminado", (
            "não consegui fechar o diagnóstico com o que está no banco"
        )

    return _envelope(
        "por_que_nao_recebeu",
        nome_lead=_nome_seguro(call.lead.nome if call.lead else None),
        call_quando=_quando(call.data_hora),
        estado_rotulo=_rotulo_estado(call.estado),
        causa=causa,
        causa_provavel=frase,
        macros_enviadas=enviadas,
        macros_pendentes=pendentes,
        macros_falharam=falhou,
        macros_total=macros_resumo.get("total", 0),
        proxima_mensagem=_quando(proxima) if proxima else None,
        tem_grupo=bool(grupo and grupo.group_jid),
        entrou_no_grupo=bool(grupo and grupo.entrou_em),
        entrou_em=_quando(grupo.entrou_em) if grupo and grupo.entrou_em else None,
        envios_pausados=call.envios_pausados_em is not None,
        ultimo_erro_de_envio=next(
            (m.erro_ultimo_envio for m in macros if m.erro_ultimo_envio), None
        ),
        trilha=[
            {
                "quando": _quando(l.ts),
                "acao": l.acao,
                "resultado": l.resultado,
            }
            for l in logs
        ],
    )


# ---------------------------------------------------------------------------
# Desambiguação (compartilhada pelas consultas que precisam de alvo)
# ---------------------------------------------------------------------------


def _banco_respondendo(db: Session) -> bool:
    """SELECT 1. Existe por causa de um jeito específico de mentir (ver `_checar_alvo`)."""
    try:
        db.execute(sql_text("SELECT 1"))
        return True
    except Exception:
        return False


def _checar_alvo(busca: resolver.Busca, nome: str, termo: str, db: Session) -> dict[str, Any] | None:
    """None = achou UMA call. Senão devolve o dict que pede desambiguação.

    Padrão obrigatório do resolver: com 0 ou N candidatos, NÃO se escolhe. Aqui
    a recusa vira dado (`precisa_escolher`), e não frase pronta, pra quem
    escreve o texto continuar sendo só o redator.

    O `SELECT 1` na lista vazia não é paranoia. O resolver nunca levanta: erro
    de banco também vira lista vazia (é a regra dele). Sem essa checagem, banco
    fora do ar responderia "não achei nenhuma call da Carol", e o gestor leria
    isso como "a call sumiu" no dia em que o problema era o Postgres. Uma query
    trivial, só no caminho vazio, compra a diferença entre "não existe" e "não
    consegui olhar".
    """
    if busca.vazio:
        if not _banco_respondendo(db):
            return _envelope(nome, erro="o banco não respondeu, então não sei nem se essa call existe")
        return _envelope(
            nome,
            precisa_escolher=True,
            termo_buscado=_nome_seguro(termo, limite=40),
            candidatos=[],
            observacao="não achei nenhuma call com esse nome",
        )
    if busca.ambiguo:
        return _envelope(
            nome,
            precisa_escolher=True,
            termo_buscado=_nome_seguro(termo, limite=40),
            candidatos=[
                {
                    "nome_lead": _nome_seguro(c.nome_lead),
                    "quando": c.quando,
                    "estado_rotulo": _rotulo_estado(c.estado),
                }
                for c in busca.candidatos
            ],
            observacao="achei mais de uma call com esse nome, preciso que ele escolha",
        )
    return None
