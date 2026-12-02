"""Metricas comerciais agregadas (painel /dashboard).

GET /api/metricas/resumo?de=&ate= devolve os KPIs do periodo num payload
unico. 100% read-only — nenhum lock, nenhuma escrita, nenhum job.

Regras de contagem (decididas na sessao 2026-07-11):
- O periodo filtra SEMPRE por call.data_hora (quando a reuniao aconteceu/vai
  acontecer), nunca por created_at nem pela data da transicao.
- "decididas" = calls do periodo com desfecho registrado (call_realizada ou
  no_show). Taxas de show/no-show dividem por decididas — call futura ou
  esquecida sem marcacao nao polui a taxa.
- No-show BRUTO usa a trilha completa em OR: uma call recuperada vira
  estado='call_realizada' + tipo_comparecimento='remarcacao', entao contar so
  por estado subconta. A trilha cobre o historico (tentativa_remarcacao,
  alerta 'no_show_marcado') e o futuro (no_show_em, migration 021).
- Volume da operacao: dezenas de calls/mes. Uma query com EXISTS
  correlacionado + agregacao em Python e simples e mais que suficiente.
"""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.alerta_humano import AlertaHumano
from app.models.call import Call
from app.models.closer import Closer
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.tentativa_remarcacao import TentativaRemarcacao
from app.services.scheduler.remarcacao import ESTADOS_PRE_CALL


router = APIRouter(prefix="/api/metricas", tags=["metricas"])


def _taxa(numerador: int, denominador: int) -> float | None:
    """Taxa 0-1 com denominador zero virando None (a UI mostra '—', nunca NaN)."""
    if not denominador:
        return None
    return round(numerador / denominador, 4)


@router.get("/resumo")
def resumo(
    de: datetime | None = Query(
        default=None, description="Inicio do periodo (ISO-8601 com timezone), inclusivo."
    ),
    ate: datetime | None = Query(
        default=None, description="Fim do periodo (ISO-8601 com timezone), exclusivo."
    ),
    db: Session = Depends(get_db),
) -> dict:
    """KPIs comerciais do periodo [de, ate) por call.data_hora.

    Sem de/ate: considera tudo. Payload unico com os 10 KPIs + breakdowns
    por funil e por closer + secundarios.
    """
    agora = datetime.now(timezone.utc)

    # Flags de trilha por call, resolvidas no banco (EXISTS correlacionado)
    tem_tentativa = (
        select(TentativaRemarcacao.id)
        .where(TentativaRemarcacao.call_id == Call.id)
        .exists()
        .label("tem_tentativa")
    )
    tem_alerta_no_show = (
        select(AlertaHumano.id)
        .where(AlertaHumano.call_id == Call.id, AlertaHumano.tipo == "no_show_marcado")
        .exists()
        .label("tem_alerta_no_show")
    )

    stmt = (
        select(
            Call.id,
            Call.estado,
            Call.tipo_comparecimento,
            Call.data_hora,
            Call.created_at,
            Call.origem_registro,
            Call.no_show_em,
            Call.funil,
            Call.funil_texto_livre,
            Closer.nome.label("closer_nome"),
            GrupoWhatsapp.id.label("grupo_id"),
            GrupoWhatsapp.entrou_em.label("grupo_entrou_em"),
            tem_tentativa,
            tem_alerta_no_show,
        )
        .join(Closer, Closer.id == Call.closer_id, isouter=True)
        .join(GrupoWhatsapp, GrupoWhatsapp.call_id == Call.id, isouter=True)
    )
    if de is not None:
        stmt = stmt.where(Call.data_hora >= de)
    if ate is not None:
        stmt = stmt.where(Call.data_hora < ate)

    rows = db.execute(stmt).all()

    # ---- classificacao por call ----
    def foi_no_show(r) -> bool:
        """Trilha completa em OR — cobre historico pre-021 e futuro.

        Call REALIZADA decide pela marcacao manual do gestor, nao pela trilha.
        O job das 09h vira no_show toda call passada sem o clique "entrou na
        call"; quando o gestor marca depois (comum: 12-90h depois), a call
        fica com no_show_em + tentativas + alerta mesmo tendo acontecido na
        1a data. Ate 05/10/2026 a trilha vencia e 17 calls 'primeira' contavam
        como no-show (no-show de 33 em vez de 16; show + no-show somava 148%).
        """
        # tipo NULL (realizada antes da migration 018) cai na trilha, como antes.
        if r.estado == "call_realizada" and r.tipo_comparecimento is not None:
            return r.tipo_comparecimento == "remarcacao"
        return bool(
            r.estado == "no_show"
            or r.no_show_em is not None
            or r.tem_tentativa
            or r.tem_alerta_no_show
        )

    agendadas = len(rows)
    realizadas = [r for r in rows if r.estado == "call_realizada"]
    no_shows = [r for r in rows if foi_no_show(r)]
    # Decididas = calls com desfecho conhecido, COERENTE com a trilha de
    # no-show (senao a taxa estoura 1.0 quando a trilha acha no-show em call
    # cujo estado atual nao e terminal). Recuperada conta nos dois lados:
    # e uma call realizada QUE teve no-show no caminho — honesto.
    decididas = [r for r in rows if r.estado == "call_realizada" or foi_no_show(r)]
    recuperadas = [
        r for r in rows
        if r.estado == "call_realizada" and r.tipo_comparecimento == "remarcacao"
    ]
    # Compareceu na 1a data = realizada sem ser recuperacao. Com no-show forma
    # uma particao exata das decididas (as duas taxas somam 100%).
    realizadas_primeira = [r for r in realizadas if not foi_no_show(r)]
    canceladas = [r for r in rows if r.estado == "cancelada"]

    # Entrada no grupo: so faz sentido pra calls do fluxo normal que TEM grupo
    com_grupo = [r for r in rows if r.origem_registro == "nous" and r.grupo_id is not None]
    entraram = [r for r in com_grupo if r.grupo_entrou_em is not None]

    # Tempo medio criacao → call (horas). Retroativas FORA: created_at delas e
    # posterior a data_hora e destruiria a media.
    deltas_h = [
        (r.data_hora - r.created_at).total_seconds() / 3600
        for r in rows
        if r.origem_registro == "nous" and r.data_hora > r.created_at
    ]
    tempo_medio_h = round(sum(deltas_h) / len(deltas_h), 1) if deltas_h else None

    # ---- breakdowns ----
    def _acumular(bucket: dict, r) -> None:
        bucket["agendadas"] += 1
        bucket["realizadas"] += int(r.estado == "call_realizada")
        bucket["no_shows"] += int(foi_no_show(r))
        # mesma definicao de "decidida" do topo — mantém as taxas <= 1
        bucket["decididas"] += int(r.estado == "call_realizada" or foi_no_show(r))

    # Bucket SEMPRE pelo funil canonico. Ate 06/08/2026 a chave usava o texto
    # livre de mkt/outro, entao cada anotacao de campanha ("anuncio", "agosto",
    # um "n" de typo) virava um funil fantasma no dashboard. O texto livre e
    # DETALHE da call, nunca categoria (bug reportado pelo gestor em 07/08).
    FUNIL_LABEL = {
        "outbound": "Outbound",
        "social_selling": "Social Selling",
        "recomendacao": "Recomendação",
        "indicacao": "Indicação",
        "mkt": "MKT",
        "outro": "Outro",
    }
    from app.services.funis import nomes as _nomes_funis
    nomes_funis = _nomes_funis(db)
    por_funil: dict[str, dict] = {}
    for r in rows:
        chave = FUNIL_LABEL.get(r.funil) or nomes_funis.get(r.funil, r.funil)
        b = por_funil.setdefault(
            chave, {"funil": chave, "agendadas": 0, "realizadas": 0, "no_shows": 0, "decididas": 0},
        )
        _acumular(b, r)

    por_closer: dict[str, dict] = {}
    for r in rows:
        nome = r.closer_nome or "Sem closer"
        b = por_closer.setdefault(
            nome, {"closer": nome, "agendadas": 0, "realizadas": 0, "no_shows": 0, "decididas": 0},
        )
        _acumular(b, r)
    for b in por_closer.values():
        b["show_rate"] = _taxa(b["realizadas"], b["decididas"])
    for b in por_funil.values():
        b["show_rate"] = _taxa(b["realizadas"], b["decididas"])

    # ---- serie semanal (segunda 00h de Brasilia) pro grafico de tendencia ----
    BRT = timezone(timedelta(hours=-3))
    por_semana: dict[str, dict] = {}
    for r in rows:
        local = r.data_hora.astimezone(BRT)
        inicio = (local - timedelta(days=local.weekday())).date().isoformat()
        b = por_semana.setdefault(
            inicio,
            {"semana": inicio, "agendadas": 0, "realizadas": 0, "no_shows": 0, "decididas": 0},
        )
        _acumular(b, r)
    # Semana sem call vira ponto zerado (senao o grafico "cola" semanas
    # distantes e esconde os buracos de agenda).
    serie_semanal: list[dict] = []
    if por_semana:
        cursor = datetime.fromisoformat(min(por_semana)).date()
        fim = datetime.fromisoformat(max(por_semana)).date()
        while cursor <= fim:
            k = cursor.isoformat()
            serie_semanal.append(por_semana.get(
                k, {"semana": k, "agendadas": 0, "realizadas": 0, "no_shows": 0, "decididas": 0},
            ))
            cursor += timedelta(days=7)

    # ---- calls futuras (proximos 7 dias) — ignora o seletor de periodo ----
    futuras_7d = db.scalar(
        select(func.count())
        .select_from(Call)
        .where(
            Call.data_hora >= agora,
            Call.data_hora < agora + timedelta(days=7),
            Call.estado.in_(ESTADOS_PRE_CALL),
        )
    ) or 0

    return {
        "periodo": {
            "de": de.isoformat() if de else None,
            "ate": ate.isoformat() if ate else None,
        },
        # os 10 KPIs
        "agendadas": agendadas,
        "realizadas": len(realizadas),
        "show_rate": _taxa(len(realizadas), len(decididas)),
        "realizadas_primeira": len(realizadas_primeira),
        "show_rate_primeira": _taxa(len(realizadas_primeira), len(decididas)),
        "no_shows": len(no_shows),
        "taxa_no_show": _taxa(len(no_shows), len(decididas)),
        "recuperadas": len(recuperadas),
        "taxa_recuperacao": _taxa(len(recuperadas), len(no_shows)),
        # taxa_confirmacao_pre_call REMOVIDA em 05/10/2026 (decisao do gestor):
        # o alerta lead_confirmou existia em 2 de 46 calls e o numero enganava.
        # O desfecho e medido so pela marcacao manual (primeira/remarcacao/no-show).
        "taxa_entrada_grupo": _taxa(len(entraram), len(com_grupo)),
        "futuras_7d": futuras_7d,
        "por_funil": sorted(por_funil.values(), key=lambda b: -b["agendadas"]),
        "por_closer": sorted(por_closer.values(), key=lambda b: -b["agendadas"]),
        # secundarios
        "canceladas": len(canceladas),
        "decididas": len(decididas),
        "tempo_medio_criacao_call_horas": tempo_medio_h,
        "serie_semanal": serie_semanal,
        "gerado_em": agora.isoformat(),
    }
