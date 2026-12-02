"""Traducao de MAQUINA pra GENTE nas mensagens que vao pro celular do gestor.

Por que este modulo existe (12/08/2026)
───────────────────────────────────────
O gestor mandou print de duas mensagens e perguntou "todos esses textos
servem pra que???". As duas estavam certas tecnicamente e ilegiveis pra ele:

    "Duraram 43670 min."
    "Motivo. call 4dcbe4f2-c6b4-4569-8a6d-76fc337dfb1a estava em estado
     pre-call e data_hora ja passou."

Ninguem fala "43670 min" (sao 30 dias) e ninguem le UUID no WhatsApp. Nome de
coluna do banco (`data_hora`) e nome de estado interno (`no_show`) sao a mesma
doenca: vazamento de vocabulario de dentro do sistema pra fora dele.

O dono do Nous e leigo em codigo e le tudo no celular. Texto que ele nao
entende e DEFEITO, nao detalhe: cada mensagem incompreensivel ensina o dedo a
ignorar o canal, e o dia em que ele ignorar o canal e o dia em que ele vai
perder o aviso de chip caido as 03h.

Por que num modulo separado, e nao dentro de cada emissor
────────────────────────────────────────────────────────
Duas portas diferentes escrevem no mesmo WhatsApp dele:

    operador/saida.responder()          (chip B, iniciativas do operador)
    agente/notificacao.notificar_alerta (cascata out-of-band dos alertas)

A faxina de vocabulario tem que valer nas duas, senao o jargao volta pela
porta que ninguem lembrou de limpar. Aqui e o unico lugar; as duas importam.

Tudo aqui e funcao PURA de texto: sem banco, sem rede, sem estado. E por isso
que da pra testar cada regra sozinha (tests/test_texto_humano.py).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


BR = ZoneInfo("America/Sao_Paulo")


# ---------------------------------------------------------------------------
# Quando
# ---------------------------------------------------------------------------


def quando_br(dt: datetime | None) -> str:
    """`hoje 15h00`, `ontem 15h00` ou `04/08 09h30`: o jeito que ele le.

    Sempre no fuso de Brasilia. O banco guarda tudo em UTC, e imprimir o
    carimbo cru mostrava 18h00 pra call das 15h00: numero que nao bate com a
    agenda dele custa mais confianca do que informa. Carimbo sem fuso e
    assumido UTC (linha antiga de banco).
    """
    if dt is None:
        return "sem horário"
    try:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local = dt.astimezone(BR)
        dias = (local.date() - datetime.now(BR).date()).days
    except Exception:  # data invalida nunca vira excecao numa mensagem
        return "sem horário"
    if dias == 0:
        prefixo = "hoje"
    elif dias == -1:
        prefixo = "ontem"
    elif dias == 1:
        prefixo = "amanhã"
    else:
        prefixo = local.strftime("%d/%m")
    return f"{prefixo} {local.strftime('%Hh%M')}"


# ---------------------------------------------------------------------------
# Duracao
# ---------------------------------------------------------------------------

MINUTOS_POR_HORA = 60
MINUTOS_POR_DIA = 24 * MINUTOS_POR_HORA


def duracao(minutos: int | float | None) -> str:
    """Minutos viram a forma que uma pessoa fala: `40 min`, `1h30`, `30 dias`.

    A regra de corte e a mesma que a gente usa na fala: ate uma hora conta em
    minuto, ate um dia conta em hora, dai pra frente conta em dia. Precisao que
    ninguem usa vira ruido (`43670 min` nao ajuda ninguem a decidir nada).

    Valor invalido ou negativo vira "menos de 1 min" de proposito: relogio
    torto NUNCA pode virar excecao dentro de um job de scheduler.
    """
    try:
        total = int(minutos or 0)
    except (TypeError, ValueError):
        total = 0
    if total < 1:
        return "menos de 1 min"
    if total < MINUTOS_POR_HORA:
        return f"{total} min"
    if total < MINUTOS_POR_DIA:
        horas, resto = divmod(total, MINUTOS_POR_HORA)
        return f"{horas}h" if resto == 0 else f"{horas}h{resto:02d}"
    dias = total // MINUTOS_POR_DIA
    return "1 dia" if dias == 1 else f"{dias} dias"


# ---------------------------------------------------------------------------
# Jargao: id, nome de coluna e nome de estado interno
# ---------------------------------------------------------------------------

# UUID em qualquer caixa. E o vazamento mais comum: quase todo motivo de alerta
# nasce de um log, e log carrega id porque log e lido por programador.
_RE_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)

# "call <uuid>", "lead <uuid>": o rotulo fica, o id some. Sem isto a frase
# ficaria mancando ("call  estava em estado...").
_RE_ROTULO_COM_UUID = re.compile(
    r"\b(call|lead|grupo|macro|alerta|tentativa|degrau|mensagem|ficha)\s+" + _RE_UUID.pattern,
    re.IGNORECASE,
)

# Vocabulario interno → portugues de gente. Ordem importa: o que e mais
# especifico entra antes (senao `no_show` viraria "nao compareceu" dentro de
# "estado no_show" e a frase perderia o sentido).
_TRADUCOES: tuple[tuple[str, str], ...] = (
    ("em estado pré-call", "ainda esperando acontecer"),
    ("em estado pre-call", "ainda esperando acontecer"),
    ("estado pré-call", "ainda esperando acontecer"),
    ("estado pre-call", "ainda esperando acontecer"),
    ("pré-call", "antes da call"),
    ("pre-call", "antes da call"),
    ("em estado no_show", "marcada como não compareceu"),
    ("estado no_show", "marcada como não compareceu"),
    ("no_show_marcado", "marcada como não compareceu"),
    ("no_show", "não compareceu"),
    ("call_realizada", "call realizada"),
    ("em_cadencia", "em cadência"),
    ("sem_resposta", "sem resposta do lead"),
    ("data_hora", "horário da call"),
    ("previsto_para", "horário previsto"),
    ("enviado_em_wpp", "horário do envio"),
    ("envios_pausados_em", "envios pausados"),
    ("agente_desativado_em", "agente desligado"),
    ("tentativa_remarcacao", "mensagem de remarcação"),
    ("macro_agendada", "mensagem programada"),
    ("grupo_whatsapp", "grupo do WhatsApp"),
    ("alerta_humano", "alerta"),
    ("resolvido_em", "data em que foi resolvido"),
    ("created_at", "data de criação"),
    ("updated_at", "data da última mudança"),
)

# Rede de seguranca: qualquer `nome_de_coluna` que ninguem traduziu ainda pelo
# menos deixa de parecer codigo. Vale so pra minusculas com underscore no meio,
# que e a forma de nome de coluna/estado deste projeto (env var e MAIUSCULA e
# fica intacta de proposito: `ALERT_WHATSAPP_NUMBER` num erro e informacao).
_RE_SNAKE_CASE = re.compile(r"\b[a-zà-ú]+(?:_[a-zà-ú0-9]+)+\b")


def sem_jargao(texto: str | None) -> str:
    """Tira id, nome de coluna e nome de estado interno de um texto qualquer.

    Usado no ULTIMO metro antes do WhatsApp, nunca na gravacao: o motivo salvo
    no banco continua tecnico (ele e prova de auditoria e o frontend mostra a
    lista completa). Quem muda de vocabulario e a MENSAGEM, nao o registro.

    Nunca levanta: entrada estranha volta como string vazia.
    """
    if texto is None:
        return ""
    try:
        limpo = str(texto)
    except Exception:  # objeto exotico num payload JSON: nao vale uma excecao
        return ""

    limpo = _RE_ROTULO_COM_UUID.sub(lambda m: m.group(1), limpo)
    limpo = _RE_UUID.sub("", limpo)
    for termo, humano in _TRADUCOES:
        limpo = re.sub(re.escape(termo), humano, limpo, flags=re.IGNORECASE)
    limpo = _RE_SNAKE_CASE.sub(lambda m: m.group(0).replace("_", " "), limpo)

    # A remocao deixa buraco: espaco duplo e espaco antes da pontuacao.
    limpo = re.sub(r"\s+", " ", limpo)
    limpo = re.sub(r"\s+([.,;:!?])", r"\1", limpo)
    return limpo.strip()
