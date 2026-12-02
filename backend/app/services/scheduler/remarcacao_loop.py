"""Loop de manutencao da cadencia de remarcacao (Fatias 6b.3.d + 6b.3.e).

Responsabilidades, todas idempotentes:

1) PAUSA quando o lead responde (chamada do agente/core ao receber inbound).
   `pausar_cadencia_por_inbound(call_id, db)`:
   - Marca a tentativa 'enviada' mais recente como 'respondida'
   - Marca todas as 'pendente' como 'pausada'
   - Roda silenciosa se a call nao tem tentativa_remarcacao.

2) RETOMA apos 48h de silencio (rodado no ciclo do dispatcher).
   `processar_loop(db)`:
   - Pra cada call que tem tentativa pausada:
     * mede `agora - ultima_inbound_lead`
     * se >= 48h, retoma a 1a pausada (menor numero_tentativa) marcando
       'pendente' com previsto_para = agora+1min
     * caso especial: se a 1a pausada eh a 6a (numero_tentativa=6), o
       caminho de retoma viraria a ultima — em vez disso, marca direto
       'ultima_esgotada' e dispara alerta `lead_perdido`.

3) LEAD PERDIDO direto (6b.3.e): 6a 'enviada' ha >= 48h SEM inbound
   posterior do lead → vira 'ultima_esgotada' + alerta `lead_perdido`.
   Coberto por `processar_loop` no mesmo passe.

Cobertura combinada das 2 trilhas pra lead_perdido:
  a) lead nunca respondeu          → 6a 'enviada' + 48h → trilha (3)
  b) lead respondeu antes da 6a    → 6a vira 'pausada' → trilha (2)

Defensiva. NUNCA levanta excecao. Erros viram log + dataclass.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.alerta_humano import AlertaHumano
from app.models.mensagem import Mensagem
from app.models.tentativa_remarcacao import TentativaRemarcacao
from app.services.agente.notificacao import notificar_alerta


logger = logging.getLogger("nous.scheduler.remarcacao_loop")


SILENCIO_HORAS = 48  # janela pra considerar lead silente e retomar/perder
ULTIMA_TENTATIVA_NUMERO = 6  # 6 macros no funil — a 6a fecha a cadencia


@dataclass
class ResultadoLoop:
    calls_avaliadas: int = 0
    retomadas: int = 0
    leads_perdidos: int = 0
    pulou_sem_silencio: int = 0  # call tinha pausada mas inbound recente (<48h)
    erros: int = 0
    detalhes: list[str] = field(default_factory=list)


def _agora_utc() -> datetime:
    return datetime.now(timezone.utc)


def _notificar_seguro(alerta_id, db: Session) -> None:
    """Notifica sem propagar — segue o padrao de agente/core._notificar_seguro."""
    try:
        r = notificar_alerta(alerta_id, db=db)
        if r.status not in ("enviado", "ja_notificado"):
            logger.warning(
                "remarcacao_loop.notificacao_falhou alerta=%s status=%s detalhe=%s",
                alerta_id, r.status, r.detalhe,
            )
    except Exception as e:
        logger.exception(
            "remarcacao_loop.notificacao_excecao alerta=%s erro=%s",
            alerta_id, e,
        )


# =====================================================================
# 1) PAUSA quando lead responde — chamado pelo agente/core
# =====================================================================

def pausar_cadencia_por_inbound(call_id, db: Session) -> dict:
    """Pausa a cadencia de remarcacao desta call apos uma inbound do lead.

    - 'enviada' mais recente -> 'respondida'
    - todas as 'pendente'    -> 'pausada'

    Idempotente: se nao havia tentativas no estado-fonte, no-op.
    NUNCA levanta excecao — falha vira log + retorno {'erro': ...}.

    Retorna dict com contadores pra log/teste.
    """
    try:
        # Isolamento entre as duas cadencias (contrato T2 item 3): degrau da
        # regua de resgate (tipo_degrau preenchido, migration 029) NUNCA passa
        # por aqui. Quem pausa/cancela degrau e o kill switch da propria regua
        # (regua_resgate.cancelar_regua_por_inbound); se este loop marcasse um
        # degrau como 'pausada', a regua o perderia de vista pra sempre (o
        # estado nao esta em ESTADOS_DEGRAU_NAO_TERMINAIS) e a retoma de 48h
        # o devolveria a 'pendente' de um lead que ja respondeu.
        # 1) tentativa enviada mais recente desta call -> respondida
        enviada = db.scalar(
            select(TentativaRemarcacao)
            .where(
                TentativaRemarcacao.call_id == call_id,
                TentativaRemarcacao.estado == "enviada",
                TentativaRemarcacao.tipo_degrau.is_(None),
            )
            .order_by(TentativaRemarcacao.enviado_em.desc().nulls_last())
            .limit(1)
        )
        respondidas = 0
        if enviada is not None:
            enviada.estado = "respondida"
            respondidas = 1

        # 2) todas pendentes -> pausada
        pendentes: Iterable[TentativaRemarcacao] = db.scalars(
            select(TentativaRemarcacao)
            .where(
                TentativaRemarcacao.call_id == call_id,
                TentativaRemarcacao.estado == "pendente",
                TentativaRemarcacao.tipo_degrau.is_(None),
            )
        )
        pausadas = 0
        for t in pendentes:
            t.estado = "pausada"
            pausadas += 1

        if respondidas == 0 and pausadas == 0:
            # nada a fazer — call sem cadencia ou ja totalmente processada
            return {"respondidas": 0, "pausadas": 0, "skipped": True}

        db.commit()
        logger.info(
            "remarcacao_loop.pausou call=%s respondidas=%d pausadas=%d",
            call_id, respondidas, pausadas,
        )
        return {"respondidas": respondidas, "pausadas": pausadas, "skipped": False}

    except Exception as e:
        logger.exception("remarcacao_loop.pausar_excecao call=%s erro=%s", call_id, e)
        try:
            db.rollback()
        except Exception:
            pass
        return {"respondidas": 0, "pausadas": 0, "erro": f"{type(e).__name__}: {e}"}


def pausar_cadencia_do_lead(lead_id, call_id_inbound, db: Session) -> dict:
    """Pausa a cadencia de TODA call do lead com cobranca armada (QA 05/11/2026).

    O inbound individual e atribuido a UMA call (a futura mais proxima), mas a
    regua de remarcacao pode estar viva em OUTRA call do mesmo lead (a que
    furou). Pausar so a call do inbound deixava a antiga cobrando quem ja
    tinha respondido e ja tinha call nova marcada.
    """
    from app.models.call import Call

    resultado = {"calls": 0, "pausadas": 0, "respondidas": 0}
    try:
        ids = list(db.scalars(
            select(TentativaRemarcacao.call_id)
            .join(Call, Call.id == TentativaRemarcacao.call_id)
            .where(
                Call.lead_id == lead_id,
                TentativaRemarcacao.estado.in_(("pendente", "enviada")),
                TentativaRemarcacao.tipo_degrau.is_(None),
            )
            .distinct()
        ).all())
    except Exception as e:
        logger.exception("remarcacao_loop.pausar_lead_excecao lead=%s erro=%s", lead_id, e)
        try:
            db.rollback()
        except Exception:
            pass
        return resultado
    alvo = set(ids) | {call_id_inbound}
    for cid in alvo:
        r = pausar_cadencia_por_inbound(cid, db)
        if not r.get("skipped") and not r.get("erro"):
            resultado["calls"] += 1
            resultado["pausadas"] += r.get("pausadas", 0)
            resultado["respondidas"] += r.get("respondidas", 0)
    return resultado


# =====================================================================
# 2) + 3) Loop de retoma + lead_perdido
# =====================================================================

def processar_loop(db: Session | None = None) -> ResultadoLoop:
    """Roda 1 passada do loop. Sempre retorna ResultadoLoop."""
    own_db = db is None
    if own_db:
        db = SessionLocal()
    resultado = ResultadoLoop()
    try:
        agora = _agora_utc()
        janela_corte = agora - timedelta(hours=SILENCIO_HORAS)

        _processar_retomas(db, agora, janela_corte, resultado)
        _processar_lead_perdido_direto(db, janela_corte, resultado)

        if (
            resultado.retomadas
            or resultado.leads_perdidos
            or resultado.pulou_sem_silencio
            or resultado.calls_avaliadas
        ):
            logger.info(
                "remarcacao_loop.fim avaliadas=%d retomadas=%d leads_perdidos=%d sem_silencio=%d erros=%d",
                resultado.calls_avaliadas, resultado.retomadas,
                resultado.leads_perdidos, resultado.pulou_sem_silencio,
                resultado.erros,
            )
        return resultado
    except Exception as e:
        logger.exception("remarcacao_loop.erro_top_level erro=%s", e)
        resultado.erros += 1
        resultado.detalhes.append(f"erro top-level: {type(e).__name__}: {e}")
        try:
            db.rollback()
        except Exception:
            pass
        return resultado
    finally:
        if own_db:
            db.close()


def _processar_retomas(
    db: Session,
    agora: datetime,
    janela_corte: datetime,
    resultado: ResultadoLoop,
) -> None:
    """Calls com tentativa pausada + ultima inbound do lead ha >=48h.

    Retomadas: marca a 1a pausada (menor numero_tentativa) como 'pendente'.
    Caso especial: se a 1a pausada eh a ultima da cadencia, vira ultima_esgotada
    + alerta lead_perdido.
    """
    # IDs unicos de call com pelo menos 1 tentativa pausada. Filtro
    # tipo_degrau IS NULL (contrato T2 item 3): degrau da regua de resgate
    # nao entra na retoma de 48h; retomar um degrau seria reabrir ficha de
    # um lead que a regua ja tratou por outro caminho.
    call_ids = db.scalars(
        select(TentativaRemarcacao.call_id)
        .where(
            TentativaRemarcacao.estado == "pausada",
            TentativaRemarcacao.tipo_degrau.is_(None),
        )
        .distinct()
    ).all()

    for call_id in call_ids:
        try:
            resultado.calls_avaliadas += 1
            # Ultima fala do LEAD em qualquer call dele (QA 05/11/2026): o
            # inbound que pausou esta regua pode ter sido gravado na call
            # nova do mesmo lead.
            from app.models.call import Call

            lead_id = db.scalar(select(Call.lead_id).where(Call.id == call_id))
            ultima_inbound = db.scalar(
                select(Mensagem.enviado_em_wpp)
                .join(Call, Call.id == Mensagem.call_id)
                .where(
                    Call.lead_id == lead_id,
                    Mensagem.origem == "lead",
                    Mensagem.direcao == "inbound",
                )
                .order_by(Mensagem.enviado_em_wpp.desc())
                .limit(1)
            )
            if ultima_inbound is None:
                # estranho: tinha pausada mas nenhuma inbound. Loga e ignora.
                logger.warning(
                    "remarcacao_loop.pausada_sem_inbound call=%s — pulando",
                    call_id,
                )
                resultado.pulou_sem_silencio += 1
                continue
            if ultima_inbound > janela_corte:
                # lead falou recentemente — segue pausado
                resultado.pulou_sem_silencio += 1
                continue

            primeira = db.scalar(
                select(TentativaRemarcacao)
                .where(
                    TentativaRemarcacao.call_id == call_id,
                    TentativaRemarcacao.estado == "pausada",
                    TentativaRemarcacao.tipo_degrau.is_(None),
                )
                .order_by(TentativaRemarcacao.numero_tentativa.asc())
                .limit(1)
            )
            if primeira is None:
                # condicao de corrida: outra rodada ja resolveu
                continue

            if primeira.numero_tentativa >= ULTIMA_TENTATIVA_NUMERO:
                # Caso especial — pausada na ultima vira lead_perdido em vez de retomar
                primeira.estado = "ultima_esgotada"
                alerta = _criar_alerta_lead_perdido(
                    db, call_id, primeira,
                    fonte="loop_pausada_na_ultima",
                )
                db.commit()
                db.refresh(alerta)
                _notificar_seguro(alerta.id, db)
                resultado.leads_perdidos += 1
                resultado.detalhes.append(
                    f"call {call_id} pausada na {primeira.numero_tentativa}a → lead_perdido"
                )
                continue

            # Retoma normal
            primeira.estado = "pendente"
            primeira.previsto_para = agora + timedelta(minutes=1)
            db.commit()
            resultado.retomadas += 1
            resultado.detalhes.append(
                f"call {call_id} retomou tentativa {primeira.numero_tentativa}"
            )
        except Exception as e:
            resultado.erros += 1
            logger.exception(
                "remarcacao_loop.retoma_erro call=%s erro=%s", call_id, e,
            )
            try:
                db.rollback()
            except Exception:
                pass


def _processar_lead_perdido_direto(
    db: Session,
    janela_corte: datetime,
    resultado: ResultadoLoop,
) -> None:
    """6a 'enviada' ha >=48h SEM inbound posterior do lead → lead_perdido.

    Cobre o caso em que o lead nunca respondeu — a cadencia completou as
    6 sem nenhuma inbound, e ainda passaram 48h da ultima.
    """
    # tipo_degrau IS NULL (contrato T2 item 3): a regua de resgate tem o
    # proprio encerramento (M4 + porta aberta); um degrau dela jamais pode
    # virar 'ultima_esgotada' por esta trilha da cadencia antiga.
    candidatas = db.scalars(
        select(TentativaRemarcacao).where(
            TentativaRemarcacao.numero_tentativa == ULTIMA_TENTATIVA_NUMERO,
            TentativaRemarcacao.estado == "enviada",
            TentativaRemarcacao.enviado_em <= janela_corte,
            TentativaRemarcacao.tipo_degrau.is_(None),
        )
    ).all()

    for sexta in candidatas:
        try:
            teve_inbound = db.scalar(
                select(Mensagem.id)
                .where(
                    Mensagem.call_id == sexta.call_id,
                    Mensagem.origem == "lead",
                    Mensagem.direcao == "inbound",
                    Mensagem.enviado_em_wpp > sexta.enviado_em,
                )
                .limit(1)
            )
            if teve_inbound is not None:
                # lead respondeu apos o envio — outra trilha (pausa) cuida
                continue

            # Idempotencia: se ja existe alerta lead_perdido pra essa tentativa,
            # nao cria de novo. Marca-mos pela referencia da tentativa no payload.
            ja_alertou = db.scalar(
                select(AlertaHumano.id).where(
                    AlertaHumano.call_id == sexta.call_id,
                    AlertaHumano.tipo == "lead_perdido",
                ).limit(1)
            )
            sexta.estado = "ultima_esgotada"
            if ja_alertou is not None:
                db.commit()
                continue

            alerta = _criar_alerta_lead_perdido(
                db, sexta.call_id, sexta,
                fonte="loop_sexta_sem_resposta",
            )
            db.commit()
            db.refresh(alerta)
            _notificar_seguro(alerta.id, db)
            resultado.leads_perdidos += 1
            resultado.detalhes.append(
                f"call {sexta.call_id} 6a enviada sem inbound em {SILENCIO_HORAS}h → lead_perdido"
            )
        except Exception as e:
            resultado.erros += 1
            logger.exception(
                "remarcacao_loop.lead_perdido_erro tentativa=%s erro=%s",
                sexta.id, e,
            )
            try:
                db.rollback()
            except Exception:
                pass


def _criar_alerta_lead_perdido(
    db: Session,
    call_id,
    tentativa: TentativaRemarcacao,
    fonte: str,
) -> AlertaHumano:
    """Cria o alerta lead_perdido. NAO commita — caller decide quando."""
    alerta = AlertaHumano(
        call_id=call_id,
        tipo="lead_perdido",
        payload={
            "motivo": (
                f"Cadencia de remarcacao esgotada apos {SILENCIO_HORAS}h sem resposta. "
                f"Tentativa final {tentativa.numero_tentativa} ({tentativa.estado})."
            ),
            "fonte": fonte,
            "tentativa_id": str(tentativa.id),
            "numero_tentativa": tentativa.numero_tentativa,
        },
    )
    db.add(alerta)
    db.flush()
    return alerta
