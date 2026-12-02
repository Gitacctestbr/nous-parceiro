"""Regra dos lembretes no privado (puro: nada de banco, nada de relogio escondido).

Base = data em que a call foi marcada (BRT) e data da call (BRT):
    Vespera  so com a call 2 ou mais dias depois da data em que foi marcada.
             8h, ou 10h se a vespera cair em sabado ou domingo.
    Dia      sempre. 8h, ou 7h30 com call antes das 10h. Nunca depois de
             call - 1h15 e nunca antes de 7h (se as duas travas nao cabem
             juntas, a call e cedo demais e o do dia nao sai). Se ao marcar o
             horario ja passou, nasce 'pulado' ("marcada no mesmo dia").

Prazo de atraso tolerado no envio: vespera ate 20h do mesmo dia, dia ate o
que vier primeiro entre call - 1h e 12h do dia da call (o texto abre com
"Bom dia", nunca sai a tarde). Janela de envio 7h a 21h30.

Textos aprovados pelo gestor (constantes, sem dois-pontos e sem travessao).
`{nome}` = lead.nome e `{hora}` = "15h" ou "15h30".
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from app.services.regra_cadencia import BR, no_dia

TIPOS = ("vespera", "dia")

TEXTO_VESPERA = (
    "Olá, {nome}! Tudo bem?? Só passando pra avisar que o seu diagnóstico comercial "
    "com o nosso especialista é amanhã às {hora}. É só uma mensagem pra relembrar e informar que o "
    "nosso especialista já está com tudo pronto e personalizado pra fazer essa reunião contigo."
)
TEXTO_DIA = (
    "Bom dia, {nome}! Passando pra avisar que já está tudo pronto pro seu diagnóstico "
    "comercial com o nosso especialista hoje às {hora}. Ele preparou tudo de forma personalizada pra "
    "sua realidade e já está te esperando no horário."
)

JANELA_ENVIO = (time(7, 0), time(21, 30))
PRAZO_VESPERA = time(20, 0)
PRAZO_DIA_ANTES_DA_CALL = timedelta(hours=1)
PRAZO_DIA_BOM_DIA = time(12, 0)  # o texto do dia abre com "Bom dia"
TETO_DIA_ANTES_DA_CALL = timedelta(hours=1, minutes=15)
PISO_DIA = time(7, 0)

M_VESPERA = "véspera às 8h"
M_VESPERA_FDS = "véspera às 10h (fim de semana)"
M_DIA = "dia da call às 8h"
M_DIA_CEDO = "dia da call às 7h30 (call antes das 10h)"
M_DIA_TETO = "dia da call, 1h15 antes da call"
M_SEM_VESPERA_AMANHA = "marcada na véspera, só sai o do dia"
M_SEM_VESPERA_HOJE = "marcada no mesmo dia, sem véspera"
M_MESMO_DIA = "marcada no mesmo dia"
M_PASSOU = "o horário já passou"
M_CEDO_DEMAIS = "a call é cedo demais pro privado do dia (precisa sair entre 7h e 1h15 antes da call)"
M_CALL_PASSOU = "a call já passou"


@dataclass(frozen=True)
class LembretePlanejado:
    tipo: str
    previsto_para: datetime | None
    estado: str  # pendente | pulado
    motivo: str


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("horario sem fuso")
    return dt.astimezone(timezone.utc)


def formatar_hora(dt: datetime) -> str:
    """15h ou 15h30, no fuso de Brasilia, sem dois-pontos."""
    local = _utc(dt).astimezone(BR)
    return f"{local.hour}h" if local.minute == 0 else f"{local.hour}h{local.minute:02d}"


def modelo_padrao(tipo: str) -> str:
    return TEXTO_VESPERA if tipo == "vespera" else TEXTO_DIA


def renderizar(tipo: str, nome: str, data_hora_call: datetime, modelo: str | None = None) -> str:
    """`modelo` = texto proprio da call (migration 033). Vazio = texto padrao.

    replace e nao format: texto escrito por gente pode ter chave solta, e
    format levantaria KeyError na hora do envio."""
    base = (modelo or "").strip() or modelo_padrao(tipo)
    return (
        base.replace("{nome}", (nome or "").strip())
        .replace("{hora}", formatar_hora(data_hora_call))
    )


def modelo_da_call(call, tipo: str) -> str | None:
    campo = "lembrete_vespera_texto" if tipo == "vespera" else "lembrete_dia_texto"
    return getattr(call, campo, None)


def planejar(
    *, criado_em: datetime, data_hora_call: datetime, agora: datetime,
) -> list[LembretePlanejado]:
    """Os dois lembretes de uma call (vespera primeiro), pendente ou pulado.

    `criado_em` = quando a call foi marcada (base da regra da vespera).
    `agora` so decide se um horario ja passou (criar = agora; backfill e
    edicao usam o relogio de agora com a base antiga).
    """
    call = _utc(data_hora_call)
    agora = _utc(agora)
    if call <= agora:
        return [LembretePlanejado(t, None, "pulado", M_CALL_PASSOU) for t in TIPOS]
    dia_call = call.astimezone(BR).date()
    distancia = (dia_call - _utc(criado_em).astimezone(BR).date()).days

    if distancia >= 2:
        vespera = dia_call - timedelta(days=1)
        fim_de_semana = vespera.weekday() >= 5
        horario = no_dia(vespera, 10 if fim_de_semana else 8, 0)
        if horario < agora:
            lembrete_vespera = LembretePlanejado("vespera", None, "pulado", M_PASSOU)
        else:
            lembrete_vespera = LembretePlanejado(
                "vespera", horario, "pendente", M_VESPERA_FDS if fim_de_semana else M_VESPERA,
            )
    elif distancia == 1:
        lembrete_vespera = LembretePlanejado("vespera", None, "pulado", M_SEM_VESPERA_AMANHA)
    else:
        lembrete_vespera = LembretePlanejado("vespera", None, "pulado", M_SEM_VESPERA_HOJE)

    local = call.astimezone(BR)
    cedo = local.hour < 10
    alvo = no_dia(dia_call, 7, 30) if cedo else no_dia(dia_call, 8, 0)
    teto = call - TETO_DIA_ANTES_DA_CALL
    piso = no_dia(dia_call, PISO_DIA.hour, PISO_DIA.minute)
    if teto < piso:
        lembrete_dia = LembretePlanejado("dia", None, "pulado", M_CEDO_DEMAIS)
    else:
        horario = min(alvo, teto)
        if horario < agora:
            motivo = M_MESMO_DIA if distancia <= 0 else M_PASSOU
            lembrete_dia = LembretePlanejado("dia", None, "pulado", motivo)
        else:
            motivo = M_DIA_TETO if horario == teto and teto < alvo else (M_DIA_CEDO if cedo else M_DIA)
            lembrete_dia = LembretePlanejado("dia", horario, "pendente", motivo)
    return [lembrete_vespera, lembrete_dia]


def prazo(tipo: str, previsto_para: datetime, data_hora_call: datetime) -> datetime:
    """Ate quando um lembrete atrasado ainda pode sair."""
    if tipo == "vespera":
        dia = _utc(previsto_para).astimezone(BR).date()
        return no_dia(dia, PRAZO_VESPERA.hour, PRAZO_VESPERA.minute)
    call = _utc(data_hora_call)
    meio_dia = no_dia(call.astimezone(BR).date(), PRAZO_DIA_BOM_DIA.hour, PRAZO_DIA_BOM_DIA.minute)
    return min(call - PRAZO_DIA_ANTES_DA_CALL, meio_dia)


def dentro_da_janela(agora: datetime) -> bool:
    local = _utc(agora).astimezone(BR).time()
    return JANELA_ENVIO[0] <= local <= JANELA_ENVIO[1]
