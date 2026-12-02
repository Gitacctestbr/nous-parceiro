"""Sugestao de macros pra uma call: quais devem entrar e quando devem sair.

Desde 22/10/2026 as posicoes 1 a 6 seguem a REGRA PELA DISTANCIA
(`services/regra_cadencia.py`, fonte unica, espelhada no frontend): todas as
6 entram com horario, e a regra diz o motivo de cada uma que fica de fora.
O que segue abaixo (janela temporal + fase) so vale pras posicoes 7 a 15,
que a regra nao cobre.

Regra antiga (espelha CLAUDE.md, secao 'Cadencia de macros por janela temporal'):
  - 5+ dias  → cadencia completa (todas marcadas)
  - 2-4 dias → todas exceto fase 'aquecimento' (muito cedo agora)
  - 1 dia    → so 'vespera', 'dia_call', 'anti_no_show'
  - mesmo dia → so 'dia_call', 'anti_no_show'

Sobreposicao: macros cujo previsto_para ja passou nunca sao sugeridas
(o usuario pode marcar manualmente se quiser disparar tarde — mas a sugestao
padrao e desmarcar).

Calculo de previsto_para_estimado:
  - Se macro tem offset_horas_antes_call → previsto = call.data_hora - offset
  - Senao se tem janela_min/max → previsto = call.data_hora - meio_da_janela_dias
  - Senao → None (UI mostra "sem horario definido")

E "estimado" porque o scheduler pode refinar (ex: respeitar horario comercial,
agrupar com outras macros, etc) — mas serve pra UI mostrar a previsao.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.macro_catalogo import MacroCatalogo
from app.services import regra_cadencia


logger = logging.getLogger("nous.macro_planner")


JanelaTemporal = Literal["5+_dias", "2-4_dias", "1_dia", "mesmo_dia", "passado"]


@dataclass(frozen=True)
class MacroSugerida:
    """Snapshot de uma macro candidata, pronta pra UI."""

    macro_catalogo_id: uuid.UUID
    codigo: str
    titulo: str
    fase: str
    posicao: int
    template: str
    previsto_para_estimado: datetime | None
    sugerido_ativo: bool
    motivo_sugestao: str


def classificar_janela(data_call: datetime) -> JanelaTemporal:
    """Classifica em qual janela temporal a call esta (a partir de agora)."""
    agora = datetime.now(timezone.utc)
    if data_call <= agora:
        return "passado"
    delta = data_call - agora
    dias = delta.total_seconds() / 86400
    if dias >= 5:
        return "5+_dias"
    if dias >= 2:
        return "2-4_dias"
    if dias >= 1:
        return "1_dia"
    return "mesmo_dia"


def calcular_previsto_para(macro: MacroCatalogo, data_call: datetime) -> datetime | None:
    """Estima quando essa macro vai disparar pra essa call.

    Retorna None se a macro nao tem regra temporal (offset nem janela).
    """
    if macro.offset_horas_antes_call is not None:
        return data_call - timedelta(hours=int(macro.offset_horas_antes_call))
    if macro.janela_min_dias is not None and macro.janela_max_dias is not None:
        meio_dias = (macro.janela_min_dias + macro.janela_max_dias) / 2
        return data_call - timedelta(days=meio_dias)
    return None


def _deve_sugerir(macro: MacroCatalogo, previsto: datetime | None, janela: JanelaTemporal) -> tuple[bool, str]:
    """Aplica a regra de sugestao automatica. Retorna (sugerido_ativo, motivo).

    Estrategia em camadas:
    1. Se a call ja passou → nenhuma macro sugerida.
    2. Se a macro tem previsao temporal calculada (offset ou janela) e essa
       previsao ja passou → desmarcada.
    3. Caso contrario, usa a FASE como proxy do horario ideal:
         - aquecimento  → so faz sentido em 5+ dias
         - vespera      → faz sentido em 1+ dia (nao em mesmo_dia)
         - dia_call     → so faz sentido em 1 dia ou mesmo_dia
         - anti_no_show → so faz sentido em 1 dia ou mesmo_dia
         - pos_call     → nunca pre-call (deveria ser disparada apos)
    Essa heuristica vale tanto pra macros com horario definido quanto pra
    macros sem janela/offset (caso comum hoje).
    """
    agora = datetime.now(timezone.utc)

    if janela == "passado":
        return False, "call ja passou — nada a sugerir"

    # Se previsto_para passou, desmarca mesmo que a fase encaixe
    if previsto is not None and previsto <= agora:
        return False, f"horario previsto ja passou ({previsto.strftime('%d/%m %Hh%M')})"

    fase = macro.fase

    if fase == "pos_call":
        return False, "fase 'pos_call' so dispara apos a call"

    if janela == "5+_dias":
        # Cadencia completa — todas as fases pre-call entram
        return True, "cadencia completa (call em 5+ dias)"

    if janela == "2-4_dias":
        if fase == "aquecimento":
            return False, "fase 'aquecimento' — muito cedo, melhor 5+ dias antes"
        return True, "cadencia reduzida (call em 2-4 dias)"

    if janela == "1_dia":
        if fase in ("vespera", "dia_call", "anti_no_show"):
            return True, "cadencia enxuta (call em 1 dia)"
        return False, f"fase '{fase}' fora da janela de 1 dia"

    # mesmo_dia
    if fase in ("dia_call", "anti_no_show"):
        return True, "selecao do dia (call hoje)"
    return False, f"fase '{fase}' fora da janela do dia da call"


def horario_privado_dia_para_nova_call(
    db: Session, data_call: datetime, agora: datetime,
) -> datetime | None:
    """Horario do privado do dia de uma call NOVA, se ele vai sair de verdade
    (a M4 depende dele). Melhor esforco: qualquer falha = sem privado, e a M4
    segue a regra sem privado (encadeada na call de hoje, manha nos outros
    dias), que e o lado conservador."""
    try:
        from app.services.lembrete_privado.servico import horario_privado_dia_no_plano

        return horario_privado_dia_no_plano(db, data_call, agora)
    except Exception as e:
        logger.warning("macro_planner.privado_do_dia_indisponivel erro=%s", e)
        # Consulta que falhou no Postgres envenena a transacao: so leitura ate
        # aqui (o plano roda antes de qualquer escrita), entao o rollback e seguro.
        try:
            db.rollback()
        except Exception:
            pass
        return None


def plano_da_regra(
    db: Session,
    data_call: datetime,
    posicoes,
    *,
    agora: datetime | None = None,
    entrou_em: datetime | None = None,
    horario_privado_dia: datetime | None = None,
    consultar_privado: bool = True,
) -> dict[int, regra_cadencia.MacroPlanejada]:
    """Plano da regra pela distancia, por posicao (so as posicoes pedidas)."""
    agora = agora or datetime.now(timezone.utc)
    if horario_privado_dia is None and consultar_privado:
        horario_privado_dia = horario_privado_dia_para_nova_call(db, data_call, agora)
    return regra_cadencia.por_posicao(regra_cadencia.planejar(
        agora=agora, data_hora_call=data_call, posicoes=posicoes,
        entrou_em=entrou_em, horario_privado_dia=horario_privado_dia,
    ))


def sugerir_macros_para_call(
    db: Session, funil: str, data_call: datetime, *, agora: datetime | None = None,
) -> tuple[JanelaTemporal, list[MacroSugerida]]:
    """Lista todas as macros ativas do funil + sugestao automatica + previsao.

    Posicoes 1 a 6: regra pela distancia (horario, incluida ou nao, motivo).
    Posicoes 7 a 15: regra antiga (offset/janela do catalogo + fase).
    """
    janela = classificar_janela(data_call)
    macros = list(
        db.scalars(
            select(MacroCatalogo)
            .where(MacroCatalogo.funil == funil, MacroCatalogo.ativo.is_(True))
            .order_by(MacroCatalogo.posicao)
        ).all()
    )
    plano = plano_da_regra(db, data_call, [m.posicao for m in macros], agora=agora) if macros else {}
    sugeridas: list[MacroSugerida] = []
    for m in macros:
        pela_regra = plano.get(m.posicao)
        if pela_regra is not None and pela_regra.na_regra:
            previsto = pela_regra.previsto_para
            ativo, motivo = pela_regra.incluida, pela_regra.motivo
        else:
            previsto = calcular_previsto_para(m, data_call)
            ativo, motivo = _deve_sugerir(m, previsto, janela)
        sugeridas.append(
            MacroSugerida(
                macro_catalogo_id=m.id,
                codigo=m.codigo,
                titulo=m.titulo,
                fase=m.fase,
                posicao=m.posicao,
                template=m.template,
                previsto_para_estimado=previsto,
                sugerido_ativo=ativo,
                motivo_sugestao=motivo,
            )
        )
    return janela, sugeridas
