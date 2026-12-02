from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.funil_config import FunilConfig
from app.schemas.funil_config import FunilConfigCreate, FunilConfigOut, FunilConfigUpdate
from app.services import funis as servico


router = APIRouter(prefix="/api/funis-config", tags=["funis-config"])


def _to_out(c: FunilConfig) -> dict:
    msg = (c.mensagem_convite_template or "").strip()
    return {
        "funil": c.funil,
        "nome": c.nome,
        "mensagem_convite_template": c.mensagem_convite_template,
        "configurado": bool(msg),
        "created_at": c.created_at,
        "updated_at": c.updated_at,
    }


def _de_origem(db: Session, funil: str) -> FunilConfig:
    row = servico.funil_de_origem(db, funil)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Funil nao encontrado: {funil}")
    return row


@router.get("", response_model=list[FunilConfigOut])
def listar(db: Session = Depends(get_db)):
    # So os funis de ORIGEM do lead. Os internos ('remarcacao', 'resgate') nao
    # tem convite e nao aparecem nas telas.
    return [_to_out(r) for r in servico.listar_de_origem(db)]


@router.post("", response_model=FunilConfigOut, status_code=status.HTTP_201_CREATED)
def criar(payload: FunilConfigCreate, db: Session = Depends(get_db)):
    try:
        row = servico.criar(db, payload.nome, payload.mensagem_convite_template)
    except servico.FunilInvalido as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return _to_out(row)


@router.get("/{funil}", response_model=FunilConfigOut)
def detalhar(funil: str, db: Session = Depends(get_db)):
    return _to_out(_de_origem(db, funil))


@router.put("/{funil}", response_model=FunilConfigOut)
def atualizar(funil: str, payload: FunilConfigUpdate, db: Session = Depends(get_db)):
    row = _de_origem(db, funil)
    msg = payload.mensagem_convite_template
    if msg is not None and not msg.strip():
        msg = None  # tratar string vazia como "limpar config"
    row.mensagem_convite_template = msg
    db.commit()
    db.refresh(row)
    return _to_out(row)
