"""Endpoints da UI de alertas (Fatia 6b.5).

Lista alertas, marca como lido e marca como resolvido. Sem criar/deletar —
alertas sao criados pelos services (agente, dispatcher, detector de no_show)
e ficam pra sempre (historico e sagrado).
"""
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.alerta_humano import AlertaHumano
from app.models.call import Call


router = APIRouter(prefix="/api/alertas", tags=["alertas"])


def _serializar(
    a: AlertaHumano,
    lead_nome: str | None,
    lead_numero: str | None,
) -> dict:
    return {
        "id": str(a.id),
        "call_id": str(a.call_id) if a.call_id else None,
        "lead_nome": lead_nome,
        "lead_numero": lead_numero,
        "tipo": a.tipo,
        "payload": a.payload,
        "mensagem_disparo_id": str(a.mensagem_disparo_id) if a.mensagem_disparo_id else None,
        "lido_em": a.lido_em.isoformat() if a.lido_em else None,
        "resolvido_em": a.resolvido_em.isoformat() if a.resolvido_em else None,
        "notificado_em": a.notificado_em.isoformat() if a.notificado_em else None,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


def _carregar_dados_de_leads(
    db: Session, alertas: list[AlertaHumano],
) -> dict[uuid.UUID, tuple[str, str]]:
    """Mapeia call_id → (lead.nome, lead.numero_whatsapp). Call.lead e lazy=joined."""
    call_ids = {a.call_id for a in alertas if a.call_id is not None}
    if not call_ids:
        return {}
    calls = list(db.scalars(select(Call).where(Call.id.in_(call_ids))).all())
    return {c.id: (c.lead.nome, c.lead.numero_whatsapp) for c in calls if c.lead}


@router.get("")
def listar(
    db: Session = Depends(get_db),
    resolvido: bool | None = Query(
        default=None,
        description="true=so resolvidos; false=so abertos; null=todos",
    ),
    lido: bool | None = Query(default=None),
    tipo: str | None = Query(default=None),
    call_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict]:
    stmt = select(AlertaHumano)
    if resolvido is True:
        stmt = stmt.where(AlertaHumano.resolvido_em.is_not(None))
    elif resolvido is False:
        stmt = stmt.where(AlertaHumano.resolvido_em.is_(None))
    if lido is True:
        stmt = stmt.where(AlertaHumano.lido_em.is_not(None))
    elif lido is False:
        stmt = stmt.where(AlertaHumano.lido_em.is_(None))
    if tipo:
        stmt = stmt.where(AlertaHumano.tipo == tipo)
    if call_id:
        stmt = stmt.where(AlertaHumano.call_id == call_id)

    stmt = stmt.order_by(AlertaHumano.created_at.desc()).limit(limit)
    alertas = list(db.scalars(stmt).all())

    dados = _carregar_dados_de_leads(db, alertas)
    return [
        _serializar(
            a,
            lead_nome=dados.get(a.call_id, (None, None))[0] if a.call_id else None,
            lead_numero=dados.get(a.call_id, (None, None))[1] if a.call_id else None,
        )
        for a in alertas
    ]


def _buscar_um(db: Session, alerta_id: uuid.UUID) -> AlertaHumano:
    a = db.get(AlertaHumano, alerta_id)
    if not a:
        raise HTTPException(status_code=404, detail="Alerta nao encontrado")
    return a


def _dados_lead_de(db: Session, call_id) -> tuple[str | None, str | None]:
    if not call_id:
        return (None, None)
    call = db.get(Call, call_id)
    if call and call.lead:
        return (call.lead.nome, call.lead.numero_whatsapp)
    return (None, None)


@router.patch("/{alerta_id}/marcar-lido")
def marcar_lido(alerta_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    a = _buscar_um(db, alerta_id)
    if a.lido_em is None:
        a.lido_em = datetime.now(timezone.utc)
        db.commit()
        db.refresh(a)
    nome, numero = _dados_lead_de(db, a.call_id)
    return _serializar(a, nome, numero)


@router.patch("/{alerta_id}/resolver")
def resolver(alerta_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    a = _buscar_um(db, alerta_id)
    agora = datetime.now(timezone.utc)
    if a.resolvido_em is None:
        a.resolvido_em = agora
    if a.lido_em is None:
        a.lido_em = agora  # resolver implica lido
    db.commit()
    db.refresh(a)
    nome, numero = _dados_lead_de(db, a.call_id)
    return _serializar(a, nome, numero)


@router.patch("/{alerta_id}/reabrir")
def reabrir(alerta_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    """Cancela 'resolvido' — util quando marcou por engano."""
    a = _buscar_um(db, alerta_id)
    if a.resolvido_em is not None:
        a.resolvido_em = None
        db.commit()
        db.refresh(a)
    nome, numero = _dados_lead_de(db, a.call_id)
    return _serializar(a, nome, numero)
