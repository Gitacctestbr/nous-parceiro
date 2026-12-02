"""Redistribuicao automatica de macros quando o lead entra no grupo.

Regra de negocio (gestor, 2026-05-20):
  A entrada do lead no grupo e o UNICO trigger que desencadeia as macros.
  Quando o lead entra, este service recalcula `previsto_para` de cada
  macro_agendada pendente baseado no tempo restante ate a call.

  Os horarios configurados na UI sao referencia/contencao — sao respeitados
  no modo normal (folga grande), mas o backend sobrepoe quando o lead entra
  atrasado e a programacao original nao cabe mais.

Tabela de modos (tempo_disp = data_hora_call - agora):

  | tempo_disp     | modo      | intervalo | offset_link | intermediarias? |
  |---------------|-----------|-----------|-------------|-----------------|
  | >= 30min      | normal    | 15min     | call -10min | mantem          |
  | 10 a 30min    | apertado  | 5min      | call -10min | CANCELA todas   |
  | < 10min       | crunch    | 1min      | call -5min  | CANCELA todas   |
  | <= 0          | passada   | -         | -           | CANCELA tudo    |

Identificacao de papeis (por posicao no catalogo):
  - posicao=1            → boas-vindas (sai imediato)
  - posicao=2            → prova social (geralmente)
  - max(posicao da call) → "ultima" (presume link da call, ancora em call-X)
  - demais               → intermediarias (cortaveis em modo apertado/crunch)

Quando uma macro nao cabe (slot conflita com a ultima ou passa de data_hora_call):
  → estado=cancelada, motivo_descarte preenchido. Historico sagrado.

Regra pela distancia (22/10/2026, `services/regra_cadencia.py`): no modo
normal, as posicoes 2, 3 e 4 seguem a regra calculada com a entrada AGORA
(call hoje: M2 = entrada + 15min, M3 = M2 + 1h; call amanha: M2 = entrada +
1h, M3 = 19h; call em 2+ dias: antevespera 11h e vespera 16h ficam, nunca sao
puxadas pra entrada + 15min). Call hoje sem o privado do dia: a M4 vai 15min
depois da ultima macro anterior que ficou (M3, ou M2, ou M1), como em
producao. O horario da regra so empurra pra FRENTE: um horario guardado mais
tarde (o gestor editou) continua. Posicao que a regra deixa de fora (nao
cabe antes da M5, privado do dia ja cobre a M4, horario passou com o privado
do dia saindo) e cancelada com o motivo. Horario que passou SEM o privado do
dia nao e cancelado: segue a redistribuicao de sempre (rede de seguranca).
Apertado e crunch nao mudam.

Idempotencia: chamar 2x produz o mesmo resultado (so afeta macros pendentes).
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.call import Call
from app.models.macro_agendada import MacroAgendada
from app.models.macro_catalogo import MacroCatalogo
from app.services.regra_cadencia import POSICOES_NA_CALL


logger = logging.getLogger("nous.redistribuicao")


# Constantes da regra. Trocar aqui = trocar comportamento global.
INTERVALO_NORMAL = timedelta(minutes=15)
INTERVALO_APERTADO = timedelta(minutes=5)
INTERVALO_CRUNCH = timedelta(minutes=1)

# Em modo normal, a ultima macro (link da call) sai 30min antes (regra gestor 02/06).
# Apertado mantem 10min; crunch 5min (compressao de emergencia quando o lead entra colado).
OFFSET_LINK_NORMAL = timedelta(minutes=30)
OFFSET_LINK_APERTADO = timedelta(minutes=10)
OFFSET_LINK_CRUNCH = timedelta(minutes=5)

THRESHOLD_APERTADO = timedelta(minutes=30)
THRESHOLD_CRUNCH = timedelta(minutes=10)


@dataclass
class ResultadoRedistribuicao:
    modo: str
    tempo_disp_min: int
    reagendadas: int
    canceladas: int
    detalhes: list[dict]


def redistribuir_apos_entrada(call_id: uuid.UUID, db: Session) -> ResultadoRedistribuicao:
    """Recalcula previsto_para de todas as macro_agendada pendentes da call.

    Chamado a partir de group_membership.marcar_entrada — qualquer dos 3 caminhos
    de deteccao (webhook, mensagem inbound, polling) acaba aqui.

    Nao levanta excecao; falhas viram log + ResultadoRedistribuicao com detalhes.
    """
    try:
        return _executar(call_id, db)
    except Exception as e:
        logger.exception("redistribuicao.erro call=%s erro=%s", call_id, e)
        return ResultadoRedistribuicao(
            modo="erro", tempo_disp_min=0,
            reagendadas=0, canceladas=0,
            detalhes=[{"erro": str(e)}],
        )


def _executar(call_id: uuid.UUID, db: Session) -> ResultadoRedistribuicao:
    call = db.get(Call, call_id)
    if not call:
        return ResultadoRedistribuicao("call_nao_existe", 0, 0, 0, [])

    macros = list(
        db.scalars(
            select(MacroAgendada)
            .join(MacroCatalogo, MacroCatalogo.id == MacroAgendada.macro_catalogo_id)
            .where(
                MacroAgendada.call_id == call_id,
                MacroAgendada.estado == "pendente",
            )
            .order_by(MacroCatalogo.posicao)
        )
    )
    if not macros:
        return ResultadoRedistribuicao("sem_macros_pendentes", 0, 0, 0, [])

    agora = datetime.now(timezone.utc)
    tempo_disp = call.data_hora - agora
    tempo_disp_min = int(tempo_disp.total_seconds() // 60)

    detalhes: list[dict] = []
    canceladas = 0
    reagendadas = 0

    # Caso 0: call ja passou
    if tempo_disp <= timedelta(0):
        for m in macros:
            m.estado = "cancelada"
            m.motivo_descarte = f"call_ja_iniciou_em_{abs(tempo_disp_min)}min"
            canceladas += 1
            detalhes.append({
                "posicao": m.macro.posicao if m.macro else None,
                "titulo": m.macro.titulo if m.macro else "?",
                "acao": "cancelada_call_passada",
            })
        db.commit()
        logger.warning(
            "redistribuicao.call_passada call=%s atraso_min=%d canceladas=%d",
            call_id, abs(tempo_disp_min), canceladas,
        )
        return ResultadoRedistribuicao(
            "call_passada", tempo_disp_min, 0, canceladas, detalhes,
        )

    # Presas na hora da call (M7 10min antes, M8 na hora, 29/10/2026): ficam
    # fora do encadeamento abaixo, que trata a ULTIMA posicao como o link. Sem
    # este corte a M8 viraria a "ultima" e iria pra call - 30min, e a M6 (link)
    # e a M7 seriam cortadas como intermediarias. Elas sao agendadas no fim.
    presas = [m for m in macros if m.macro and m.macro.posicao in POSICOES_NA_CALL]
    macros = [m for m in macros if m not in presas]

    # Identifica posicao maxima entre pendentes — esta sera a "ultima" (link da call)
    posicao_max = max((m.macro.posicao for m in macros if m.macro), default=0)

    # Determina modo + parametros
    if tempo_disp < THRESHOLD_CRUNCH:
        modo, intervalo, offset_link = "crunch", INTERVALO_CRUNCH, OFFSET_LINK_CRUNCH
    elif tempo_disp < THRESHOLD_APERTADO:
        modo, intervalo, offset_link = "apertado", INTERVALO_APERTADO, OFFSET_LINK_APERTADO
    else:
        modo, intervalo, offset_link = "normal", INTERVALO_NORMAL, OFFSET_LINK_NORMAL

    # Mapeia macros por posicao pra acesso direto
    por_posicao = {m.macro.posicao: m for m in macros if m.macro}
    boas_vindas = por_posicao.get(1)
    prova_social = por_posicao.get(2)
    ultima_macro = por_posicao.get(posicao_max) if posicao_max > 1 else None

    def _cancela(m, motivo, acao):
        nonlocal canceladas
        m.estado = "cancelada"
        m.motivo_descarte = motivo
        canceladas += 1
        detalhes.append({
            "posicao": m.macro.posicao if m.macro else None,
            "titulo": m.macro.titulo if m.macro else "?",
            "acao": acao,
        })

    # Regra pela distancia nas posicoes 2 a 4 (so no modo normal; ver docstring)
    if modo == "normal":
        _aplicar_regra_pela_distancia(
            db, call, agora, macros, boas_vindas, ultima_macro, _cancela,
        )

    def _agenda(m, slot):
        nonlocal reagendadas
        m.previsto_para = slot
        reagendadas += 1
        detalhes.append({
            "posicao": m.macro.posicao if m.macro else None,
            "titulo": m.macro.titulo if m.macro else "?",
            "acao": "reagendada",
            "previsto_para": slot.isoformat(),
        })

    # MODO CRUNCH (< 10min) — regra especial do gestor:
    # boas-vindas + prova social praticamente juntos (1min gap),
    # ultima em call - 5min (ou max(slot_anterior + 1min, call - 5min)).
    # Demais: canceladas.
    if modo == "crunch":
        # Cancela todas intermediarias (nem boas-vindas, nem prova social, nem ultima)
        for m in macros:
            if m is boas_vindas or m is prova_social or m is ultima_macro:
                continue
            _cancela(m, f"tempo_insuficiente_crunch_{tempo_disp_min}min", "cancelada_intermediaria_crunch")

        # Margem minima antes do horario da call (evita disparar EM cima do inicio).
        margem_call_crunch = INTERVALO_CRUNCH  # 1min

        # A ULTIMA (link da call) e a macro SAGRADA — agenda PRIMEIRO; boas-vindas
        # e prova social so entram se sobrar espaco antes dela. A versao antiga
        # agendava na ordem posicao 1 → 2 → ultima, e com o lead entrando 2-3min
        # antes da call a prova social ocupava o ultimo slot e o LINK era
        # cancelado — lead recebia propaganda e ficava sem a porta da reuniao
        # (auditoria 2026-07-08).
        slot_ultima = None
        if ultima_macro is not None:
            slot_ultima = max(call.data_hora - OFFSET_LINK_CRUNCH, agora)
            if slot_ultima >= call.data_hora - margem_call_crunch:
                # Nem o slot ideal cabe: manda JA — link em cima da hora ainda
                # vale infinitamente mais que link nenhum.
                slot_ultima = agora
            _agenda(ultima_macro, slot_ultima)

        slot_anterior = None
        if boas_vindas is not None and boas_vindas is not ultima_macro:
            cabe_antes_da_ultima = slot_ultima is None or agora + INTERVALO_CRUNCH <= slot_ultima
            if cabe_antes_da_ultima and agora < call.data_hora - margem_call_crunch:
                _agenda(boas_vindas, agora)
                slot_anterior = agora
            else:
                _cancela(boas_vindas, f"sem_espaco_antes_do_link_crunch_{tempo_disp_min}min", "cancelada_bv_sem_espaco")

        if prova_social is not None and prova_social is not boas_vindas and prova_social is not ultima_macro:
            slot_ps = (slot_anterior + INTERVALO_CRUNCH) if slot_anterior else agora
            cabe_antes_da_ultima = slot_ultima is None or slot_ps + INTERVALO_CRUNCH <= slot_ultima
            if cabe_antes_da_ultima and slot_ps < call.data_hora - margem_call_crunch:
                _agenda(prova_social, slot_ps)
            else:
                _cancela(prova_social, f"colado_na_call_crunch_{tempo_disp_min}min", "cancelada_ps_sem_espaco")

    else:
        # MODO NORMAL / APERTADO — em 2 passos:
        # 1) Decide capacidade do meio e corta excedentes priorizando vespera
        #    primeiro, depois dia_call do meio. Boas-vindas e ultima sao sagradas.
        # 2) Chain sequencial das sobreviventes em ordem de posicao.

        # Reservas fixas
        slot_bv = agora
        slot_ultima_alvo = call.data_hora - offset_link if ultima_macro is not None else None

        # Janela disponivel para as intermediarias
        janela_inicio = slot_bv + intervalo
        janela_fim = (
            slot_ultima_alvo - intervalo if slot_ultima_alvo is not None
            else call.data_hora - intervalo
        )
        if janela_fim <= janela_inicio:
            capacidade_meio = 0
        else:
            capacidade_meio = int(
                (janela_fim - janela_inicio).total_seconds() // intervalo.total_seconds()
            ) + 1
        # Apertado: forca capacidade = 1 (so prova social cabe; demais cortam)
        if modo == "apertado":
            capacidade_meio = min(capacidade_meio, 1)

        # Macros do meio = todas exceto boas-vindas e ultima
        intermediarias = [
            m for m in macros
            if m is not boas_vindas and m is not ultima_macro and m.estado == "pendente"
        ]
        # Prioridade de CORTE (cortar primeiro = numero menor):
        # 0 = vespera, 1 = dia_call (do meio), 2 = aquecimento/outras (cortar por ultimo)
        def _prio_corte(m):
            fase = (m.macro.fase if m.macro else "") or ""
            if fase == "vespera":
                return 0
            if fase == "dia_call":
                return 1
            return 2
        # Ordena por prioridade de corte (corta primeiro), depois por posicao desc (do final pro inicio dentro da prioridade)
        intermediarias_ordenado_corte = sorted(
            intermediarias,
            key=lambda m: (_prio_corte(m), -(m.macro.posicao if m.macro else 0)),
        )
        excesso = max(0, len(intermediarias) - capacidade_meio)
        cortadas = set()
        for m in intermediarias_ordenado_corte[:excesso]:
            motivo = (
                f"tempo_insuficiente_apertado_{tempo_disp_min}min" if modo == "apertado"
                else f"cortada_pra_caber_{modo}_{tempo_disp_min}min"
            )
            acao = (
                "cancelada_intermediaria_apertado" if modo == "apertado"
                else "cortada_pra_caber"
            )
            _cancela(m, motivo, acao)
            cortadas.add(m.id)

        # Sobreviventes: agenda em ordem de posicao
        sobreviventes_meio = [m for m in intermediarias if m.id not in cortadas]
        sobreviventes_meio.sort(key=lambda m: (m.macro.posicao if m.macro else 0))

        # Agenda boas-vindas
        if boas_vindas is not None:
            _agenda(boas_vindas, slot_bv)

        # Chain das intermediarias
        slot_anterior = slot_bv
        for m in sobreviventes_meio:
            slot_minimo = slot_anterior + intervalo
            if (
                modo == "normal"
                and m.previsto_para
                and m.previsto_para > slot_minimo
                and (slot_ultima_alvo is None or m.previsto_para < slot_ultima_alvo)
            ):
                novo_slot = m.previsto_para
            else:
                novo_slot = slot_minimo
            # Limite: nao invade reserva da ultima
            if slot_ultima_alvo is not None and novo_slot >= slot_ultima_alvo:
                _cancela(m, f"sem_espaco_meio_{modo}_{tempo_disp_min}min", "cancelada_sem_espaco_meio")
                continue
            if novo_slot >= call.data_hora:
                _cancela(m, f"depois_da_call_{modo}_{tempo_disp_min}min", "cancelada_depois_da_call")
                continue
            _agenda(m, novo_slot)
            slot_anterior = novo_slot

        # Agenda ultima (sagrada: sempre tenta antes de cancelar)
        if ultima_macro is not None:
            travado = slot_ultima_alvo
            if travado <= slot_anterior:
                travado = slot_anterior + intervalo
            if travado >= call.data_hora:
                _cancela(ultima_macro, f"colado_na_call_{modo}_{tempo_disp_min}min", "cancelada_ultima_sem_espaco")
            else:
                _agenda(ultima_macro, travado)

    # Presas na hora da call: horario fixo pela distancia. A M7 que ja passou, ou
    # que cairia junto/antes do link (modo apertado ou crunch), sai da fila. A M8
    # e a propria hora da call, entao com a call no futuro ela sempre fica.
    slot_link = (
        ultima_macro.previsto_para
        if ultima_macro is not None and ultima_macro.estado == "pendente" else None
    )
    for m in sorted(presas, key=lambda m: m.macro.posicao):
        alvo = call.data_hora - POSICOES_NA_CALL[m.macro.posicao]
        if alvo <= agora:
            _cancela(m, f"passou_presa_na_call_{tempo_disp_min}min", "cancelada_presa_passou")
        elif slot_link is not None and alvo <= slot_link and alvo < call.data_hora:
            _cancela(m, f"colada_no_link_{modo}_{tempo_disp_min}min", "cancelada_presa_colada_no_link")
        else:
            _agenda(m, alvo)

    db.commit()
    logger.info(
        "redistribuicao.ok call=%s modo=%s tempo_disp_min=%d reagendadas=%d canceladas=%d",
        call_id, modo, tempo_disp_min, reagendadas, canceladas,
    )
    return ResultadoRedistribuicao(
        modo=modo,
        tempo_disp_min=tempo_disp_min,
        reagendadas=reagendadas,
        canceladas=canceladas,
        detalhes=detalhes,
    )


def _horario_privado_dia(db: Session, call: Call) -> datetime | None:
    """Melhor esforco: sem o privado do dia, a M4 fica na regra antiga."""
    try:
        from app.services.lembrete_privado.servico import horario_privado_dia_da_call

        return horario_privado_dia_da_call(db, call)
    except Exception as e:
        logger.warning("redistribuicao.privado_do_dia_indisponivel call=%s erro=%s", call.id, e)
        return None


def _aplicar_regra_pela_distancia(db, call, agora, macros, boas_vindas, ultima_macro, cancelar) -> None:
    """Posicoes 2, 3 e 4 pendentes (fora boas-vindas e ultima) pela regra com a
    entrada AGORA. A regra so empurra pra frente; o que ela exclui e cancelado,
    com UMA excecao: horario que ja passou sem o privado do dia saindo.

    A M4 de call hoje sem o privado do dia (lead que entra 11h10 numa call das
    15h, todo o periodo de modo teste) a regra ja inclui, 15min depois da
    ultima macro anterior, como producao (b05b29f) fazia ao encadear depois da
    entrada. Com o privado do dia saindo, ele leva o "tudo pronto" e a M4 que
    passou cai. A excecao fica como rede de seguranca: se um dia a regra
    devolver "passou" sem o privado, a macro segue pra redistribuicao de
    sempre encadear, em vez de sumir sem nada no lugar.
    """
    from app.services import regra_cadencia

    alvo = [
        m for m in macros
        if m.macro and m.macro.posicao in (2, 3, 4)
        and m is not boas_vindas and m is not ultima_macro and m.estado == "pendente"
    ]
    if not alvo:
        return
    privado_dia = _horario_privado_dia(db, call)
    plano = regra_cadencia.por_posicao(regra_cadencia.planejar(
        agora=agora,
        data_hora_call=regra_cadencia.como_utc(call.data_hora),
        posicoes=[m.macro.posicao for m in macros if m.macro],
        entrou_em=agora,
        horario_privado_dia=privado_dia,
    ))
    for m in alvo:
        pela_regra = plano.get(m.macro.posicao)
        if pela_regra is None or not pela_regra.na_regra:
            continue
        if not pela_regra.incluida:
            if pela_regra.motivo == regra_cadencia.PASSOU and privado_dia is None:
                continue  # a redistribuicao de sempre reagenda (ver docstring)
            cancelar(m, f"regra_distancia_{_slug(pela_regra.motivo)}", "cancelada_pela_regra")
            continue
        guardado = m.previsto_para
        if guardado is not None and guardado.tzinfo is None:
            guardado = guardado.replace(tzinfo=timezone.utc)
        if guardado is None or pela_regra.previsto_para > guardado:
            m.previsto_para = pela_regra.previsto_para


def _slug(texto: str) -> str:
    """Motivo da regra em formato de motivo_descarte (curto, sem acento)."""
    import unicodedata

    base = unicodedata.normalize("NFD", texto or "").encode("ascii", "ignore").decode()
    palavras = "".join(c if c.isalnum() else " " for c in base.lower()).split()
    return "_".join(palavras)[:60]
