"""Banco sqlite em memoria pros testes que nao precisam de Postgres.

Importar SO depois de `exigir_pip(...)` (precisa de sqlalchemy). O DDL de teste
usa uma COPIA do metadata em que JSONB vira JSON e sem os CHECK com regex do
Postgres. O metadata de verdade nao e tocado.
"""
from __future__ import annotations

import importlib
import pkgutil

from sqlalchemy import JSON, CheckConstraint, MetaData, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.pool import StaticPool

import app.models as _models_pkg
from app.database import Base

# O create_all exige a Table alvo de cada FK no metadata: registra todos.
for _mi in pkgutil.iter_modules(_models_pkg.__path__):
    importlib.import_module(f"app.models.{_mi.name}")

TABELAS_BASE = (
    "lead", "closer", "call", "grupo_whatsapp", "mensagem", "alerta_humano",
    "log_operacao", "tentativa_remarcacao",
)


def _metadata_sqlite() -> MetaData:
    """Copia do metadata pro DDL de teste: JSONB vira JSON, sai o CHECK com
    regex do Postgres (`~`) e sai o default gen_random_uuid() (os ids sao
    sempre informados pelo codigo)."""
    md = MetaData()
    for tabela in Base.metadata.sorted_tables:
        copia = tabela.to_metadata(md)
        for coluna in copia.columns:
            if isinstance(coluna.type, JSONB):
                coluna.type = JSON()
            padrao = getattr(coluna.server_default, "arg", None)
            if padrao is not None and "gen_random_uuid" in str(padrao):
                coluna.server_default = None
        copia.constraints -= {
            c for c in copia.constraints
            if isinstance(c, CheckConstraint) and "~" in str(c.sqltext)
        }
    return md


def _com_dependencias(md: MetaData, nomes: set[str]) -> list:
    """As tabelas pedidas + as que elas referenciam por FK (transitivo)."""
    pendentes, escolhidas = list(nomes), set()
    while pendentes:
        nome = pendentes.pop()
        if nome in escolhidas:
            continue
        escolhidas.add(nome)
        for fk in md.tables[nome].foreign_keys:
            pendentes.append(fk.column.table.name)
    return [t for t in md.sorted_tables if t.name in escolhidas]


def novo_engine(todas_as_tabelas: bool = False):
    """sqlite em memoria compartilhado entre conexoes, com FK ligada.

    todas_as_tabelas=True tenta criar TODAS as tabelas do metadata (as que
    usam tipo so do Postgres, como JSONB, ficam de fora): serve pro teste
    sentinela rodar o ciclo do dispatcher com as tabelas da fila existindo.
    """
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _):  # noqa: ANN001
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    md = _metadata_sqlite()
    if todas_as_tabelas:
        for tabela in md.sorted_tables:
            try:
                tabela.create(engine)
            except Exception:
                pass  # tipo que nem a copia resolve fica de fora
    else:
        nomes = set(TABELAS_BASE)
        md.create_all(engine, tables=_com_dependencias(md, nomes))
    return engine
