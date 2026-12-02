"""Regra das macros da cadencia pela DISTANCIA ate a call (desenho de 22/10/2026).

Por que este arquivo existe:
    Ate aqui so as posicoes 1, 4, 5 e 6 tinham horario automatico, e a regra
    morava SO no frontend (`lib/cadencia.ts`). As posicoes 2 e 3 dependiam do
    humano e, pela API, macro sem horario era pulada em silencio. A regra nova
    (decisao do gestor) da horario pra todas as 6, pela distancia em DIAS DE
    CALENDARIO entre hoje e a call, e passa a ter UMA fonte no backend. O
    frontend espelha esta conta e um teste de paridade le a MESMA tabela de
    casos (`tests/fixtures/regra_cadencia_casos.json`).

Funcoes puras: nada de banco, nada de relogio escondido. Quem chama passa
`agora`, a data da call, a entrada do lead (ou None) e o horario do privado do
dia (ou None, quando o privado nao vai sair). Fuso America/Sao_Paulo.

A regra (d = dias de calendario entre a data da call e a data de hoje, BRT):
    Sempre   M1 na entrada do lead. M5 = call - 1h. M6 = call - 30min.
             M7 = call - 10min. M8 = na hora da call (o link de novo).
    d == 0   M2 = entrada + 15min. M3 = M2 + 1h.
    d == 1   M2 = entrada + 1h. M3 = hoje 19h (se M2 >= 19h, M3 = M2 + 1h).
    d >= 2   M2 = antevespera 11h. M3 = vespera 16h. Se a antevespera e hoje
             e 11h ja passou (ou o lead ainda nao entrou), M2 = entrada + 1h.
    M4       privado do dia + 2h, no maximo M5 - 30min. Sobrou menos de 30min
             depois do privado, a M4 fica de fora ("o privado do dia ja leva o
             tudo pronto"). Sem privado e call hoje (d == 0), a M4 entra
             encadeada 15min depois da ultima macro anterior incluida (M3, ou
             M2, ou M1) e depende da entrada, como em producao (b05b29f), onde a
             redistribuicao a encaixava depois da entrada do lead. Sem privado
             e call em outro dia, regra antiga (7h30 com call ate 10h, senao
             8h30).
    Janela   7h30 a 21h pras posicoes 2, 3 e 4. Horario fora vai pro proximo
             horario valido, mantendo a ordem, 15min entre vizinhas e sempre
             15min antes da proxima ancora (M5, ou M6 se a M5 ficou de fora).
             Nao coube, corta na ordem M3, M2, M4 (um corte por vez, o
             primeiro que resolve).
    Passado  M2, M3, M4, M5 e M7 com horario que ja passou ficam de fora. A M6
             (link da call) nunca fica de fora com a call no futuro: se o
             horario dela ja passou, sai assim que possivel (a redistribuicao
             da entrada ajusta). A M8 e a propria hora da call, entao com a
             call no futuro ela sempre entra.

Antes da entrada, o que depende dela e ESTIMATIVA "se entrar agora"
(`depende_da_entrada`); a redistribuicao da entrada aplica a regra de verdade.

Textos (`motivo`) aparecem na tela do gestor: sem dois-pontos, sem travessao.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


BR = ZoneInfo("America/Sao_Paulo")

POSICOES_DA_REGRA = (1, 2, 3, 4, 5, 6, 7, 8)
# Posicoes presas na hora da call (29/10/2026, pedido do gestor): distancia
# fixa ate a call, sempre DEPOIS do link (M6). A redistribuicao da entrada nao
# encadeia estas, elas ficam onde a regra mandou.
POSICOES_NA_CALL = {7: timedelta(minutes=10), 8: timedelta(0)}
# Ordem de corte quando nao cabe (vespera primeiro, como a redistribuicao ja faz)
ORDEM_DE_CORTE = (3, 2, 4)

JANELA_GRUPO = (time(7, 30), time(21, 0))
INTERVALO_VIZINHAS = timedelta(minutes=15)

M1 = "sai assim que o lead entrar no grupo"
M2_HOJE = "15min depois da entrada do lead (call hoje)"
M2_AMANHA = "1h depois da entrada do lead (call amanhã)"
M2_ANTEVESPERA = "antevéspera às 11h"
M2_ANTEVESPERA_HOJE = "1h depois da entrada do lead (a antevéspera é hoje)"
M3_HOJE = "1h depois da macro 2 (call hoje)"
M3_AMANHA_19H = "hoje às 19h (call amanhã)"
M3_AMANHA_DEPOIS_M2 = "1h depois da macro 2 (call amanhã)"
M3_VESPERA = "véspera às 16h"
M4_PRIVADO = "2h depois do privado do dia"
M4_PRIVADO_TETO = "30min antes da macro 5 (o privado do dia sai cedo)"
M4_PRIVADO_COBRE = "o privado do dia já leva o tudo pronto"
M4_MANHA = "manhã do dia da call (7h30 com call até 10h, senão 8h30)"
M4_HOJE = "15min depois da macro {anterior} (call hoje)"
M4_HOJE_ENTRADA = "15min depois da entrada do lead (call hoje)"
M5 = "1h antes da call"
M6 = "30min antes da call"
M6_JA = "sai assim que possível (a call está muito perto)"
M7 = "10min antes da call"
M8 = "na hora da call, com o link"
PASSOU = "o horário já passou"
CALL_PASSOU = "a call já passou"
NAO_COUBE = "não coube antes da {ancora}"
FORA_DA_REGRA = "posição fora da regra automática, vale o horário do catálogo"
AJUSTE_JANELA = " (fora da janela do grupo, 7h30 às 21h, foi pro próximo horário)"
AJUSTE_ORDEM = " (15min depois da anterior)"


@dataclass(frozen=True)
class MacroPlanejada:
    """O que a regra decidiu pra uma posicao do funil.

    `na_regra=False` = posicao fora de 1..8: a regra nao opina e quem chama
    usa o horario do catalogo (offset/janela), como sempre foi.
    """

    posicao: int
    previsto_para: datetime | None
    incluida: bool
    depende_da_entrada: bool
    motivo: str
    na_regra: bool = True


@dataclass(frozen=True)
class _Bruto:
    """Horario nominal antes do encaixe. `depois_da_m2` = horario relativo a
    M2 ja encaixada (M3 de hoje e de amanha depois das 19h).
    `depois_da_anterior` = 15min depois da ultima macro anterior que ficou no
    encaixe (M4 de call hoje sem privado do dia)."""

    horario: datetime | None
    motivo: str
    depende: bool
    depois_da_m2: timedelta | None = None
    depois_da_anterior: bool = False


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("horario sem fuso")
    return dt.astimezone(timezone.utc)


def como_utc(dt: datetime | None) -> datetime | None:
    """Horario LIDO DO BANCO: o banco grava em UTC; o sqlite dos testes devolve
    sem fuso. Pra entrada de usuario use as funcoes acima (sem fuso = erro)."""
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _minuto(dt: datetime) -> datetime:
    """Trunca no minuto: os horarios do plano sao sempre de minuto cheio."""
    return _utc(dt).replace(second=0, microsecond=0)


def no_dia(dia: date, hora: int, minuto: int) -> datetime:
    """Horario de relogio de Brasilia num dia, em UTC."""
    return datetime.combine(dia, time(hora, minuto), tzinfo=BR).astimezone(timezone.utc)


def dias_ate_a_call(agora: datetime, data_hora_call: datetime) -> int:
    """d da regra: dias de calendario (BRT) entre hoje e a data da call."""
    return (_utc(data_hora_call).astimezone(BR).date() - _utc(agora).astimezone(BR).date()).days


def ajustar_janela(horario: datetime) -> datetime:
    """Antes das 7h30 vai pras 7h30 do mesmo dia; depois das 21h, pras 7h30
    do dia seguinte. Dentro da janela, nao mexe."""
    local = horario.astimezone(BR)
    inicio = datetime.combine(local.date(), JANELA_GRUPO[0], tzinfo=BR)
    fim = datetime.combine(local.date(), JANELA_GRUPO[1], tzinfo=BR)
    if local < inicio:
        return inicio.astimezone(timezone.utc)
    if local > fim:
        return no_dia(local.date() + timedelta(days=1), JANELA_GRUPO[0].hour, JANELA_GRUPO[0].minute)
    return horario


def _brutos_m2_m3(
    d: int, agora: datetime, entrada: datetime, depende: bool, entrou: bool, dia_call: date,
) -> tuple[_Bruto, _Bruto]:
    hoje = agora.astimezone(BR).date()
    if d <= 0:
        m2 = _Bruto(entrada + timedelta(minutes=15), M2_HOJE, depende)
        m3 = _Bruto(None, M3_HOJE, depende, depois_da_m2=timedelta(hours=1))
        return m2, m3
    if d == 1:
        m2 = _Bruto(entrada + timedelta(hours=1), M2_AMANHA, depende)
        dezenove = no_dia(hoje, 19, 0)
        if m2.horario >= dezenove:
            m3 = _Bruto(None, M3_AMANHA_DEPOIS_M2, depende, depois_da_m2=timedelta(hours=1))
        else:
            m3 = _Bruto(dezenove, M3_AMANHA_19H, depende)
        return m2, m3
    antevespera = dia_call - timedelta(days=2)
    onze = no_dia(antevespera, 11, 0)
    if antevespera == hoje and (agora >= onze or not entrou):
        m2 = _Bruto(entrada + timedelta(hours=1), M2_ANTEVESPERA_HOJE, depende)
    else:
        m2 = _Bruto(onze, M2_ANTEVESPERA, False)
    m3 = _Bruto(no_dia(dia_call - timedelta(days=1), 16, 0), M3_VESPERA, False)
    return m2, m3


def _bruto_m4(
    d: int, data_call: datetime, dia_call: date, m5: datetime,
    horario_privado_dia: datetime | None, depende: bool,
) -> _Bruto:
    if horario_privado_dia is not None:
        privado = _minuto(horario_privado_dia)
        alvo = min(privado + timedelta(hours=2), m5 - timedelta(minutes=30))
        if alvo - privado < timedelta(minutes=30):
            return _Bruto(None, M4_PRIVADO_COBRE, False)
        motivo = M4_PRIVADO if alvo == privado + timedelta(hours=2) else M4_PRIVADO_TETO
        return _Bruto(alvo, motivo, False)
    if d <= 0:
        # Call hoje sem o privado do dia: a manha (7h30/8h30) quase sempre ja
        # passou. A M4 segue a ultima macro anterior (horario no encaixe).
        return _Bruto(None, M4_HOJE_ENTRADA, depende, depois_da_anterior=True)
    local = data_call.astimezone(BR)
    hora, minuto = (7, 30) if local.hour * 60 + local.minute <= 600 else (8, 30)
    return _Bruto(no_dia(dia_call, hora, minuto), M4_MANHA, False)


def planejar(
    *,
    agora: datetime,
    data_hora_call: datetime,
    posicoes,
    entrou_em: datetime | None = None,
    horario_privado_dia: datetime | None = None,
) -> list[MacroPlanejada]:
    """Plano das macros do funil (uma linha por posicao pedida, em ordem).

    `posicoes`: posicoes das macros ativas do funil. `entrou_em` None = o lead
    ainda nao entrou (o que depende da entrada vira estimativa "se entrar
    agora"). `horario_privado_dia` None = o privado do dia nao vai sair.
    """
    agora = _minuto(agora)
    call = _utc(data_hora_call)
    pedidas = sorted({int(p) for p in posicoes})
    fora = {
        p: MacroPlanejada(p, None, True, False, FORA_DA_REGRA, na_regra=False)
        for p in pedidas if p not in POSICOES_DA_REGRA
    }
    pos = [p for p in pedidas if p in POSICOES_DA_REGRA]
    if call <= agora:
        res = {p: MacroPlanejada(p, None, False, False, CALL_PASSOU) for p in pos}
        return [res.get(p) or fora[p] for p in pedidas]

    entrada = _minuto(entrou_em) if entrou_em is not None else agora
    depende = entrou_em is None
    dia_call = call.astimezone(BR).date()
    d = dias_ate_a_call(agora, call)
    m5 = call - timedelta(hours=1)
    m6 = call - timedelta(minutes=30)

    m2, m3 = _brutos_m2_m3(d, agora, entrada, depende, entrou_em is not None, dia_call)
    brutos = {2: m2, 3: m3, 4: _bruto_m4(d, call, dia_call, m5, horario_privado_dia, depende)}

    res: dict[int, MacroPlanejada] = {}
    if 1 in pos:
        res[1] = MacroPlanejada(1, entrada, True, depende, M1)
    if 5 in pos:
        res[5] = (
            MacroPlanejada(5, m5, True, False, M5) if m5 >= agora
            else MacroPlanejada(5, None, False, False, PASSOU)
        )
    if 6 in pos:
        res[6] = (
            MacroPlanejada(6, m6, True, False, M6) if m6 >= agora
            else MacroPlanejada(6, agora, True, False, M6_JA)
        )
    if 7 in pos:
        m7 = call - POSICOES_NA_CALL[7]
        res[7] = (
            MacroPlanejada(7, m7, True, False, M7) if m7 >= agora
            else MacroPlanejada(7, None, False, False, PASSOU)
        )
    if 8 in pos:
        res[8] = MacroPlanejada(8, call - POSICOES_NA_CALL[8], True, False, M8)

    # Posicoes 2, 3 e 4: primeiro o que a regra ja exclui (sem horario ou passado)
    candidatas: list[int] = []
    for p in (2, 3, 4):
        if p not in pos:
            continue
        b = brutos[p]
        if b.horario is None and b.depois_da_m2 is None and not b.depois_da_anterior:
            res[p] = MacroPlanejada(p, None, False, False, b.motivo)
        elif b.horario is not None and b.horario < agora:
            res[p] = MacroPlanejada(p, None, False, False, PASSOU)
        else:
            candidatas.append(p)

    # Ancora: as posicoes 2 a 4 precisam caber 15min antes dela
    if 5 in pos and res[5].incluida:
        ancora_nome, ancora = "macro 5", m5
    elif 6 in pos:
        ancora_nome, ancora = "macro 6", res[6].previsto_para
    else:
        ancora_nome, ancora = "call", call
    limite = ancora - INTERVALO_VIZINHAS
    anterior_inicial = entrada if 1 in pos else None
    m2_na_janela = ajustar_janela(m2.horario)

    def _encaixar(lista: list[int]) -> tuple[dict[int, tuple[datetime, str]], bool]:
        """Horario e motivo de cada posicao da lista, em ordem, e se tudo cabe."""
        saida: dict[int, tuple[datetime, str]] = {}
        anterior = anterior_inicial
        anterior_pos = 1 if anterior_inicial is not None else None
        for p in lista:
            b = brutos[p]
            motivo = b.motivo
            if b.depois_da_m2 is not None:
                base_m2 = saida[2][0] if 2 in saida else m2_na_janela
                nominal = base_m2 + b.depois_da_m2
            elif b.depois_da_anterior:
                nominal = (anterior if anterior is not None else entrada) + INTERVALO_VIZINHAS
                if anterior_pos is not None:
                    motivo = M4_HOJE.format(anterior=anterior_pos)
            else:
                nominal = b.horario
            horario, ajuste = nominal, ""
            if anterior is not None and horario < anterior + INTERVALO_VIZINHAS:
                horario, ajuste = anterior + INTERVALO_VIZINHAS, AJUSTE_ORDEM
            na_janela = ajustar_janela(horario)
            if na_janela != horario:
                horario, ajuste = na_janela, AJUSTE_JANELA
            saida[p] = (horario, motivo + ajuste)
            anterior, anterior_pos = horario, p
        return saida, all(h <= limite for h, _ in saida.values())

    cortadas: list[int] = []
    encaixe, cabe = _encaixar(candidatas)
    while not cabe:
        escolhida = None
        for p in ORDEM_DE_CORTE:
            if p in candidatas and _encaixar([q for q in candidatas if q != p])[1]:
                escolhida = p
                break
        if escolhida is None:
            escolhida = next(p for p in ORDEM_DE_CORTE if p in candidatas)
        candidatas = [q for q in candidatas if q != escolhida]
        cortadas.append(escolhida)
        encaixe, cabe = _encaixar(candidatas)

    for p in cortadas:
        res[p] = MacroPlanejada(p, None, False, False, NAO_COUBE.format(ancora=ancora_nome))
    for p, (horario, motivo) in encaixe.items():
        res[p] = MacroPlanejada(p, horario, True, brutos[p].depende, motivo)

    return [res.get(p) or fora[p] for p in pedidas]


def por_posicao(plano: list[MacroPlanejada]) -> dict[int, MacroPlanejada]:
    return {m.posicao: m for m in plano}
