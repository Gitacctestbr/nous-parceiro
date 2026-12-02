"""Cadastro de funis (migration 034). Fonte unica de "esse funil existe?" e do
nome que aparece pro usuario e no campo {funil} das mensagens."""
from __future__ import annotations

import re
import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from app.models.funil_config import FunilConfig

# Ordem de exibicao dos funis de fabrica. Funil criado depois entra no fim.
ORDEM_BASE = ("outbound", "social_selling", "recomendacao", "indicacao", "mkt", "outro")


class FunilInvalido(Exception):
    pass


def funil_de_origem(db: Session, funil: str) -> FunilConfig | None:
    """O funil, se existe e pode ser escolhido numa call (nao e interno)."""
    row = db.get(FunilConfig, funil)
    if row is None or row.interno:
        return None
    return row


def listar_de_origem(db: Session) -> list[FunilConfig]:
    rows = db.scalars(select(FunilConfig).where(FunilConfig.interno.is_(False))).all()

    def chave(r: FunilConfig):
        base = ORDEM_BASE.index(r.funil) if r.funil in ORDEM_BASE else len(ORDEM_BASE)
        return (base, r.created_at, r.funil)

    return sorted(rows, key=chave)


def nomes(db: Session) -> dict[str, str]:
    return {f: n for f, n in db.execute(select(FunilConfig.funil, FunilConfig.nome)).all()}


def nome_do_funil(obj, funil: str, padrao: dict[str, str]) -> str:
    """Nome pra mostrar. Funil de fabrica sai do dicionario (sem ir ao banco);
    funil criado pela tela e buscado pela sessao do proprio objeto."""
    if funil in padrao:
        return padrao[funil]
    db = object_session(obj) if obj is not None else None
    if db is not None:
        row = db.get(FunilConfig, funil)
        if row is not None and row.nome:
            return row.nome
    return funil


def _slug(nome: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", sem_acento.lower()).strip("_")[:30].strip("_")


def criar(db: Session, nome: str, mensagem_convite_template: str | None) -> FunilConfig:
    nome = " ".join((nome or "").split())
    if not nome:
        raise FunilInvalido("Dê um nome pro funil.")
    slug = _slug(nome)
    if not slug:
        raise FunilInvalido("O nome do funil precisa ter letras ou números.")
    existentes = db.execute(select(FunilConfig.funil, FunilConfig.nome)).all()
    if any(f == slug or (n or "").strip().lower() == nome.lower() for f, n in existentes):
        raise FunilInvalido(f"Já existe um funil chamado {nome}.")
    msg = (mensagem_convite_template or "").strip() or None
    row = FunilConfig(funil=slug, nome=nome, mensagem_convite_template=msg, interno=False)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row
