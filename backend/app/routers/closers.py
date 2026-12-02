import os
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.closer import Closer
from app.schemas.closer import CloserCreate, CloserOut


router = APIRouter(prefix="/api/closers", tags=["closers"])


def _numero_do_chip() -> str:
    """Numero da instancia Evolution (chip do Nous), so digitos.

    O closer NUNCA pode ser o proprio chip — senao mandaria mensagem pra si mesmo
    e poderia gerar loop. Validacao usa o env var EVOLUTION_INSTANCE_NUMBER
    (ou EVOLUTION_INSTANCE_NAME como fallback se o nome contiver o numero).
    """
    raw = os.getenv("EVOLUTION_INSTANCE_NUMBER") or os.getenv("EVOLUTION_INSTANCE_NAME") or ""
    return "".join(c for c in raw if c.isdigit())


@router.get("", response_model=list[CloserOut])
def listar(
    db: Session = Depends(get_db),
    busca: str = Query(default="", description="Trecho do nome ou digitos do numero"),
    incluir_arquivados: bool = Query(default=False),
    limite: int = Query(default=20, ge=1, le=100),
):
    """Lista closers ativos pra autocomplete no /calls/nova."""
    stmt = select(Closer)
    if not incluir_arquivados:
        stmt = stmt.where(Closer.arquivado_em.is_(None))

    termo = (busca or "").strip()
    if termo:
        digitos = "".join(c for c in termo if c.isdigit())
        condicoes = [Closer.nome.ilike(f"%{termo}%")]
        if digitos:
            condicoes.append(Closer.numero_whatsapp.ilike(f"%{digitos}%"))
        stmt = stmt.where(or_(*condicoes))

    stmt = stmt.order_by(Closer.nome).limit(limite)
    return list(db.scalars(stmt).all())


@router.post("", response_model=CloserOut, status_code=status.HTTP_201_CREATED)
def criar(payload: CloserCreate, db: Session = Depends(get_db)):
    # Bloqueia closer == chip do Nous
    numero_chip = _numero_do_chip()
    if numero_chip and payload.numero_whatsapp == numero_chip:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "O numero do closer nao pode ser igual ao chip do Nous "
                "(senao o chip mandaria mensagem pra si mesmo)."
            ),
        )

    existente = db.scalar(
        select(Closer).where(Closer.numero_whatsapp == payload.numero_whatsapp)
    )
    if existente:
        if existente.arquivado_em is not None:
            # Desarquiva e atualiza nome
            existente.arquivado_em = None
            existente.nome = payload.nome.strip()
            db.commit()
            db.refresh(existente)
            return existente
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ja existe closer ativo com este numero (id={existente.id}, nome={existente.nome!r})",
        )

    closer = Closer(
        nome=payload.nome.strip(),
        numero_whatsapp=payload.numero_whatsapp,
    )
    db.add(closer)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(
            status_code=409, detail=f"Conflito ao salvar closer: {e.orig}"
        ) from e
    db.refresh(closer)
    return closer


@router.patch("/{closer_id}/arquivar", response_model=CloserOut)
def arquivar(closer_id: uuid.UUID, db: Session = Depends(get_db)):
    closer = db.get(Closer, closer_id)
    if not closer:
        raise HTTPException(status_code=404, detail="Closer nao encontrado")
    if closer.arquivado_em is None:
        closer.arquivado_em = datetime.now(timezone.utc)
        db.commit()
        db.refresh(closer)
    return closer
