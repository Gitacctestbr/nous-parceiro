"""Painel consolidado de status pra UI de detalhe de call.

Responde 3 perguntas:
1. Quantas mensagens ainda vao sair? Quando a proxima?
2. O agente Claude vai responder se a lead mandar mensagem?
3. Vai entrar em vigor o plano automatico de reagendamento (no_show)?

Centralizado aqui pra a UI nao ter que recalcular a logica em JS — o backend
ja entrega as 3 frases resumidas prontas pra renderizar.
"""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func as sa_func
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.call import Call, ESTADOS_TERMINAIS_NAO_DISPARA
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.macro_agendada import MacroAgendada
from app.models.tentativa_remarcacao import TentativaRemarcacao


BR = ZoneInfo("America/Sao_Paulo")
HORA_CRON_BR = 8
MINUTO_CRON_BR = 55

ESTADOS_PRE_CALL = (
    "cadastrada",
    "grupo_criado",
    "em_cadencia",
    "confirmada",
    "ambigua",
    "sem_resposta",
)
ESTADOS_TERMINAIS = ESTADOS_TERMINAIS_NAO_DISPARA


@dataclass(frozen=True)
class _Mensagens:
    pendentes: int
    proxima_em: datetime | None
    proxima_titulo: str | None
    aguardando_entrada_grupo: bool
    pausada: bool
    resumo: str


@dataclass(frozen=True)
class _Agente:
    estado: Literal[
        "ativo",
        "desativado_por_call",
        "desativado_global",
        "shadow_mode",
        "envios_pausados",
    ]
    resumo: str


@dataclass(frozen=True)
class _Reagendamento:
    estado: Literal["ativo", "inativo", "em_andamento"]
    resumo: str
    quando_pode_disparar: datetime | None
    tentativas_total: int
    tentativas_enviadas: int


@dataclass(frozen=True)
class StatusEnvios:
    mensagens: _Mensagens
    agente: _Agente
    reagendamento: _Reagendamento


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in {"1", "true", "yes", "on", "sim"}


def _fmt_hora_br(dt: datetime) -> str:
    """Formata um datetime UTC ou local para 'hoje às 14h30' / 'amanhã às 09h' / '22/05 às 15h00'."""
    local = dt.astimezone(BR)
    hoje = datetime.now(BR).date()
    delta_dias = (local.date() - hoje).days
    hora = local.strftime("%Hh%M") if local.minute else local.strftime("%Hh")
    if delta_dias == 0:
        return f"hoje às {hora}"
    if delta_dias == 1:
        return f"amanhã às {hora}"
    if delta_dias == -1:
        return f"ontem às {hora}"
    if -7 < delta_dias < 0:
        return f"{abs(delta_dias)} dias atrás"
    return f"{local.strftime('%d/%m')} às {hora}"


def _fmt_primeira_tentativa(call: Call) -> str:
    """Quando a lead receberia a 1a mensagem de remarcacao se hoje virasse no_show.

    Cron detecta as 08:55 BR, cria as 6 tentativas e a 1a tem previsto_para = hoje 09h BR
    (se 09h ainda nao passou) ou agora+1min (se ja passou). Pra UI, usamos 09h
    sempre — bate com a expectativa pratica do gestor.
    """
    quando = _quando_dispara_cadencia(call)  # 08:55 BR de algum dia futuro
    # 1a tentativa = mesmo dia, 09h BR
    local = quando.astimezone(BR)
    primeira = datetime.combine(local.date(), time(9, 0), tzinfo=BR)
    return _fmt_hora_br(primeira)


def _proximo_cron_no_shows() -> datetime:
    """Proxima execucao do _job_detectar_no_shows (08:55 BR diario)."""
    agora_br = datetime.now(BR)
    hoje_horario = datetime.combine(
        agora_br.date(), time(HORA_CRON_BR, MINUTO_CRON_BR), tzinfo=BR
    )
    if agora_br < hoje_horario:
        return hoje_horario
    return hoje_horario + timedelta(days=1)


def _quando_dispara_cadencia(call: Call) -> datetime:
    """Quando o cron de no_show vai DETECTAR essa call e criar a cadencia.

    Criterio do detector: `data_hora < inicio_de_hoje_br()` (00h00 BR).
    Entao a primeira oportunidade do cron pegar essa call e a 1a execucao
    depois que `data_hora` vira "ontem ou antes" em horario de Brasilia.
    """
    data_hora_br = call.data_hora.astimezone(BR)
    primeiro_dia_apos = (data_hora_br.date() + timedelta(days=1))
    cron_apos_call = datetime.combine(
        primeiro_dia_apos, time(HORA_CRON_BR, MINUTO_CRON_BR), tzinfo=BR
    )
    proxima_real = _proximo_cron_no_shows()
    # O cron mais cedo possivel: o maior entre (proximo cron real) e (cron pos-call)
    return max(cron_apos_call, proxima_real)


def calcular_status(call_id: uuid.UUID, db: Session) -> StatusEnvios:
    call = db.get(Call, call_id)
    if call is None:
        raise ValueError(f"call {call_id} nao encontrada")

    pausada = call.envios_pausados_em is not None
    agente_off_por_call = call.agente_desativado_em is not None
    autopilot_global = _truthy(os.getenv("AGENTE_AUTOPILOT_ATIVO"))
    shadow_global = _truthy(os.getenv("AGENTE_SHADOW_MODE") or "true")

    # ------- Mensagens -------
    pendentes = db.scalar(
        select(sa_func.count(MacroAgendada.id)).where(
            MacroAgendada.call_id == call.id,
            MacroAgendada.estado == "pendente",
        )
    ) or 0

    proxima: MacroAgendada | None = db.scalar(
        select(MacroAgendada)
        .where(
            MacroAgendada.call_id == call.id,
            MacroAgendada.estado == "pendente",
        )
        .order_by(MacroAgendada.previsto_para.asc())
        .limit(1)
    )
    grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call.id))
    aguardando_entrada = bool(
        proxima and grupo and grupo.entrou_em is None
    )

    plural = "s" if pendentes != 1 else ""
    if pausada and pendentes:
        resumo_msgs = f"{pendentes} mensagem{plural} pendente{plural} congelada{plural} (envios pausados)"
    elif pendentes == 0:
        resumo_msgs = "Nenhuma mensagem programada — nada vai sair daqui pra frente"
    elif aguardando_entrada and proxima:
        resumo_msgs = (
            f"{pendentes} mensagem{plural} pendente{plural} no grupo · "
            "esperando lead entrar"
        )
    else:
        quando = _fmt_hora_br(proxima.previsto_para) if proxima else "—"
        titulo = (proxima.macro.titulo if proxima and proxima.macro else "?")
        resumo_msgs = (
            f"{pendentes} mensagem{plural} pendente{plural} · próxima {quando} ({titulo})"
        )

    mensagens = _Mensagens(
        pendentes=pendentes,
        proxima_em=proxima.previsto_para if proxima else None,
        proxima_titulo=(proxima.macro.titulo if proxima and proxima.macro else None),
        aguardando_entrada_grupo=aguardando_entrada,
        pausada=pausada,
        resumo=resumo_msgs,
    )

    # ------- Agente Claude -------
    if pausada:
        ag = _Agente(
            estado="envios_pausados",
            resumo="Agente em silêncio total (envios pausados)",
        )
    elif agente_off_por_call:
        ag = _Agente(
            estado="desativado_por_call",
            resumo=(
                "Claude DESLIGADO nesta call · se a lead mandar mensagem, "
                "você recebe alerta pra atender manual"
            ),
        )
    elif not autopilot_global:
        ag = _Agente(
            estado="desativado_global",
            resumo=(
                "Autopilot global OFF · Claude não responde inbound "
                "(triggers de objeção/mídia ainda escalam pra você)"
            ),
        )
    elif shadow_global:
        ag = _Agente(
            estado="shadow_mode",
            resumo="Shadow mode ON · Claude gera resposta mas NÃO envia (modo segurança)",
        )
    else:
        ag = _Agente(
            estado="ativo",
            resumo="Claude ATIVO · responderá automaticamente se a lead mandar mensagem",
        )

    # ------- Reagendamento -------
    tentativas = list(
        db.scalars(
            select(TentativaRemarcacao).where(TentativaRemarcacao.call_id == call.id)
        ).all()
    )
    tentativas_total = len(tentativas)
    tentativas_enviadas = sum(1 for t in tentativas if t.estado == "enviada")
    tentativas_pendentes = [t for t in tentativas if t.estado == "pendente"]

    if pausada:
        reag = _Reagendamento(
            estado="inativo",
            resumo="Reagendamento congelado (envios pausados)",
            quando_pode_disparar=None,
            tentativas_total=tentativas_total,
            tentativas_enviadas=tentativas_enviadas,
        )
    elif call.estado in ESTADOS_TERMINAIS:
        nome = "realizada" if call.estado == "call_realizada" else "cancelada"
        reag = _Reagendamento(
            estado="inativo",
            resumo=f"Não vai reagendar · call {nome}",
            quando_pode_disparar=None,
            tentativas_total=tentativas_total,
            tentativas_enviadas=tentativas_enviadas,
        )
    elif tentativas_total > 0:
        if tentativas_pendentes:
            prox = min(
                tentativas_pendentes,
                key=lambda t: t.previsto_para or datetime.max.replace(tzinfo=timezone.utc),
            )
            quando = _fmt_hora_br(prox.previsto_para) if prox.previsto_para else "?"
            plural_t = "s" if tentativas_enviadas != 1 else ""
            reag = _Reagendamento(
                estado="em_andamento",
                resumo=(
                    f"Reagendamento EM ANDAMENTO · {tentativas_enviadas}/{tentativas_total} "
                    f"enviada{plural_t} · próxima {quando}"
                ),
                quando_pode_disparar=prox.previsto_para,
                tentativas_total=tentativas_total,
                tentativas_enviadas=tentativas_enviadas,
            )
        else:
            reag = _Reagendamento(
                estado="inativo",
                resumo=f"Cadência encerrada · {tentativas_enviadas}/{tentativas_total} tentativas",
                quando_pode_disparar=None,
                tentativas_total=tentativas_total,
                tentativas_enviadas=tentativas_enviadas,
            )
    elif call.estado in ESTADOS_PRE_CALL:
        reag = _Reagendamento(
            estado="ativo",
            resumo=(
                f"Reagendamento ATIVO · se a lead não comparecer, "
                f"1ª tentativa sai {_fmt_primeira_tentativa(call)} (são 6 em 6 dias)"
            ),
            quando_pode_disparar=_quando_dispara_cadencia(call),
            tentativas_total=0,
            tentativas_enviadas=0,
        )
    elif call.estado == "no_show":
        reag = _Reagendamento(
            estado="ativo",
            resumo="Reagendamento pendente · cron 08:55 BR vai criar a cadência",
            quando_pode_disparar=_proximo_cron_no_shows(),
            tentativas_total=0,
            tentativas_enviadas=0,
        )
    else:
        reag = _Reagendamento(
            estado="inativo",
            resumo=f"Reagendamento não aplicável (estado {call.estado})",
            quando_pode_disparar=None,
            tentativas_total=tentativas_total,
            tentativas_enviadas=tentativas_enviadas,
        )

    return StatusEnvios(mensagens=mensagens, agente=ag, reagendamento=reag)
