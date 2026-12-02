import re
import secrets
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.funil_config import FunilConfig
from app.models.macro_catalogo import MacroCatalogo
from app.schemas.macro import (
    Fase,
    Funil,
    MacroCreate,
    MacroOut,
    MacroUpdate,
    ReordenarRequest,
)


router = APIRouter(prefix="/api/macros", tags=["macros"])

LIMITE_POR_FUNIL = 15


def _slug(texto: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", texto.lower()).strip("-")
    return slug[:32] or "macro"


def _gerar_codigo_unico(db: Session, titulo: str) -> str:
    base = _slug(titulo)
    candidato = base
    while db.scalar(select(MacroCatalogo).where(MacroCatalogo.codigo == candidato)):
        candidato = f"{base}-{secrets.token_hex(2)}"
    return candidato


def _contar_ativas_no_funil(db: Session, funil: str) -> int:
    return db.scalar(
        select(func.count())
        .select_from(MacroCatalogo)
        .where(MacroCatalogo.funil == funil, MacroCatalogo.ativo.is_(True))
    ) or 0


def _proxima_posicao_livre(db: Session, funil: str) -> int:
    ocupadas = set(
        db.scalars(
            select(MacroCatalogo.posicao).where(
                MacroCatalogo.funil == funil, MacroCatalogo.ativo.is_(True)
            )
        ).all()
    )
    for p in range(1, LIMITE_POR_FUNIL + 1):
        if p not in ocupadas:
            return p
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"Funil '{funil}' ja tem {LIMITE_POR_FUNIL} macros ativas. Arquive uma antes de criar outra.",
    )


@router.get("", response_model=list[MacroOut])
def listar(
    db: Session = Depends(get_db),
    funil: Funil | None = Query(default=None),
    fase: Fase | None = Query(default=None),
    ativo: bool | None = Query(default=None),
):
    stmt = select(MacroCatalogo)
    if funil is not None:
        stmt = stmt.where(MacroCatalogo.funil == funil)
    if fase is not None:
        stmt = stmt.where(MacroCatalogo.fase == fase)
    if ativo is not None:
        stmt = stmt.where(MacroCatalogo.ativo.is_(ativo))
    stmt = stmt.order_by(MacroCatalogo.funil, MacroCatalogo.posicao)
    return list(db.scalars(stmt).all())


@router.get("/{macro_id}", response_model=MacroOut)
def detalhar(macro_id: uuid.UUID, db: Session = Depends(get_db)):
    macro = db.get(MacroCatalogo, macro_id)
    if not macro:
        raise HTTPException(status_code=404, detail="Macro nao encontrada")
    return macro


@router.post("", response_model=MacroOut, status_code=status.HTTP_201_CREATED)
def criar(payload: MacroCreate, db: Session = Depends(get_db)):
    if db.get(FunilConfig, payload.funil) is None:
        raise HTTPException(status_code=422, detail=f"Funil nao existe: {payload.funil}")
    if _contar_ativas_no_funil(db, payload.funil) >= LIMITE_POR_FUNIL:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Funil '{payload.funil}' ja tem {LIMITE_POR_FUNIL} macros ativas. Arquive uma antes.",
        )

    posicao = _proxima_posicao_livre(db, payload.funil)
    codigo = _gerar_codigo_unico(db, payload.titulo)

    macro = MacroCatalogo(
        codigo=codigo,
        titulo=payload.titulo,
        template=payload.template,
        funil=payload.funil,
        funil_texto_livre=payload.funil_texto_livre,
        fase=payload.fase,
        posicao=posicao,
        janela_min_dias=payload.janela_min_dias,
        janela_max_dias=payload.janela_max_dias,
        offset_horas_antes_call=payload.offset_horas_antes_call,
    )
    db.add(macro)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"Conflito ao salvar: {e.orig}") from e
    db.refresh(macro)
    return macro


@router.put("/{macro_id}", response_model=MacroOut)
def editar(macro_id: uuid.UUID, payload: MacroUpdate, db: Session = Depends(get_db)):
    macro = db.get(MacroCatalogo, macro_id)
    if not macro:
        raise HTTPException(status_code=404, detail="Macro nao encontrada")

    if payload.funil != macro.funil:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Trocar funil de uma macro existente nao e permitido. Arquive e crie outra.",
        )

    template_mudou = payload.template != macro.template
    macro.titulo = payload.titulo
    macro.template = payload.template
    macro.funil_texto_livre = payload.funil_texto_livre
    macro.fase = payload.fase
    macro.janela_min_dias = payload.janela_min_dias
    macro.janela_max_dias = payload.janela_max_dias
    macro.offset_horas_antes_call = payload.offset_horas_antes_call
    if template_mudou:
        macro.versao = macro.versao + 1

    db.commit()
    db.refresh(macro)
    return macro


@router.patch("/{macro_id}/arquivar", response_model=MacroOut)
def arquivar(macro_id: uuid.UUID, db: Session = Depends(get_db)):
    macro = db.get(MacroCatalogo, macro_id)
    if not macro:
        raise HTTPException(status_code=404, detail="Macro nao encontrada")
    if not macro.ativo:
        raise HTTPException(status_code=400, detail="Macro ja esta arquivada")
    macro.ativo = False
    db.commit()
    db.refresh(macro)
    return macro


@router.patch("/{macro_id}/reativar", response_model=MacroOut)
def reativar(macro_id: uuid.UUID, db: Session = Depends(get_db)):
    macro = db.get(MacroCatalogo, macro_id)
    if not macro:
        raise HTTPException(status_code=404, detail="Macro nao encontrada")
    if macro.ativo:
        raise HTTPException(status_code=400, detail="Macro ja esta ativa")

    if _contar_ativas_no_funil(db, macro.funil) >= LIMITE_POR_FUNIL:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Funil '{macro.funil}' ja esta cheio ({LIMITE_POR_FUNIL} ativas). Arquive outra antes.",
        )

    ocupadas = set(
        db.scalars(
            select(MacroCatalogo.posicao).where(
                MacroCatalogo.funil == macro.funil, MacroCatalogo.ativo.is_(True)
            )
        ).all()
    )
    if macro.posicao in ocupadas:
        for p in range(1, LIMITE_POR_FUNIL + 1):
            if p not in ocupadas:
                macro.posicao = p
                break
    macro.ativo = True
    db.commit()
    db.refresh(macro)
    return macro


@router.patch("/reordenar", response_model=list[MacroOut])
def reordenar(payload: ReordenarRequest, db: Session = Depends(get_db)):
    ids = [item.id for item in payload.itens]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail="IDs duplicados no payload")

    posicoes = [item.posicao for item in payload.itens]
    if len(set(posicoes)) != len(posicoes):
        raise HTTPException(status_code=400, detail="Posicoes duplicadas no payload")

    macros = db.scalars(
        select(MacroCatalogo).where(
            MacroCatalogo.id.in_(ids),
            MacroCatalogo.funil == payload.funil,
            MacroCatalogo.ativo.is_(True),
        )
    ).all()
    if len(macros) != len(ids):
        raise HTTPException(
            status_code=400,
            detail="Alguma macro nao foi encontrada, nao pertence a esse funil ou esta arquivada",
        )

    posicao_por_id = {item.id: item.posicao for item in payload.itens}

    db.execute(
        update(MacroCatalogo)
        .where(MacroCatalogo.id.in_(ids))
        .values(posicao=MacroCatalogo.posicao + 100)
    )
    db.flush()

    for macro in macros:
        macro.posicao = posicao_por_id[macro.id]
    db.commit()

    return list(
        db.scalars(
            select(MacroCatalogo)
            .where(MacroCatalogo.funil == payload.funil, MacroCatalogo.ativo.is_(True))
            .order_by(MacroCatalogo.posicao)
        ).all()
    )
