"""Check 1h antes da call: se nao confirmada, alerta gestor (Fatia 6b.11).

Roda a cada 5min via APScheduler. Pega calls com:
  - data_hora entre now+55min e now+65min (janela tolerante)
  - estado NAO em (confirmada, call_realizada, no_show, cancelada)
  - sem alerta `pre_call_sem_confirmacao` ja criado

Cria alerta crítico + notifica WhatsApp pessoal. gestor decide se liga
manualmente. O fluxo automático de confirmação (cadência de macros existentes)
continua rodando em paralelo.

Defensiva. NUNCA levanta excecao.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.alerta_humano import AlertaHumano
from app.models.call import Call
from app.services.agente.notificacao import notificar_alerta


logger = logging.getLogger("nous.pre_call_check")


# Janela tolerante: capturar calls que estao entre 55 e 65 min no futuro.
# Como o job roda a cada 5min, garante cobertura sem duplicar (idempotencia
# por alerta_humano existente).
JANELA_MIN_ANTES = 55
JANELA_MAX_ANTES = 65

ESTADOS_PRECISAM_ALERTA = (
    "cadastrada",
    "grupo_criando",
    "grupo_criado",
    "em_cadencia",
    "ambigua",
    "sem_resposta",
)


@dataclass
class ResultadoCheck:
    candidatas: int = 0
    alertas_criados: int = 0
    ja_alertadas: int = 0
    erros: int = 0
    detalhes: list[str] = field(default_factory=list)


def verificar_calls_sem_confirmacao(db: Session | None = None) -> ResultadoCheck:
    own_db = db is None
    if own_db:
        db = SessionLocal()
    resultado = ResultadoCheck()
    try:
        agora = datetime.now(timezone.utc)
        inicio = agora + timedelta(minutes=JANELA_MIN_ANTES)
        fim = agora + timedelta(minutes=JANELA_MAX_ANTES)

        candidatas = list(
            db.scalars(
                select(Call).where(
                    Call.data_hora >= inicio,
                    Call.data_hora <= fim,
                    Call.estado.in_(ESTADOS_PRECISAM_ALERTA),
                )
            )
        )
        resultado.candidatas = len(candidatas)

        for call in candidatas:
            try:
                # Idempotencia por (call_id, tipo, HORARIO DA CALL) — fix
                # 2026-07-31. Antes olhava so (call_id, tipo) pra sempre:
                # remarcar a call fazia o alerta da 1h antes do horario NOVO
                # nunca nascer, porque o alerta do horario antigo servia de
                # trinco eterno. Filtrar por `resolvido_em IS NULL` resolveria
                # isso mas criaria outro bug: o gestor clicar em "resolver" no
                # alerta faria ele renascer no ciclo seguinte, notificando o
                # WhatsApp dele de novo. O horario gravado no payload distingue
                # os dois casos com precisao: alerta do horario velho nao
                # bloqueia o novo, e resolver o alerta do horario atual nao o
                # ressuscita.
                alvo = call.data_hora.isoformat()
                anteriores = list(db.scalars(
                    select(AlertaHumano).where(
                        AlertaHumano.call_id == call.id,
                        AlertaHumano.tipo == "pre_call_sem_confirmacao",
                    )
                ).all())
                ja = next(
                    (a for a in anteriores if (a.payload or {}).get("data_hora") == alvo),
                    None,
                )
                if ja is not None:
                    resultado.ja_alertadas += 1
                    continue

                lead_nome = call.lead.nome if call.lead else "(sem lead)"
                alerta = AlertaHumano(
                    call_id=call.id,
                    tipo="pre_call_sem_confirmacao",
                    payload={
                        "motivo": (
                            f"Call com {lead_nome} em ~1h e ainda nao foi confirmada. "
                            f"Estado atual. {call.estado}. Sugerido ligar manualmente."
                        ),
                        "fonte": "pre_call_check",
                        "lead_nome": lead_nome,
                        "data_hora": call.data_hora.isoformat(),
                        "estado_no_disparo": call.estado,
                    },
                )
                db.add(alerta)
                db.commit()
                db.refresh(alerta)
                try:
                    notificar_alerta(alerta.id, db=db)
                except Exception as e:
                    logger.exception(
                        "pre_call_check.notificacao_excecao alerta=%s erro=%s",
                        alerta.id, e,
                    )
                resultado.alertas_criados += 1
                resultado.detalhes.append(
                    f"call {call.id} ({lead_nome}) → alerta {alerta.id}"
                )
            except Exception as e:
                resultado.erros += 1
                logger.exception(
                    "pre_call_check.por_call_erro call=%s erro=%s", call.id, e,
                )
                try:
                    db.rollback()
                except Exception:
                    pass

        if resultado.candidatas:
            logger.info(
                "pre_call_check.fim candidatas=%d alertas=%d ja=%d erros=%d",
                resultado.candidatas, resultado.alertas_criados,
                resultado.ja_alertadas, resultado.erros,
            )
        return resultado
    except Exception as e:
        logger.exception("pre_call_check.erro_top_level erro=%s", e)
        resultado.erros += 1
        resultado.detalhes.append(f"erro top-level: {type(e).__name__}: {e}")
        return resultado
    finally:
        if own_db:
            db.close()
