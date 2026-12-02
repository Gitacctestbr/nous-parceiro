"""Texto proprio dos lembretes no privado por call

Revision ID: 033_texto_proprio_lembrete
Revises: 032_texto_proprio_macro
Create Date: 2026-12-02

Motivacao:
    No cadastro da call o SDR passa a poder ajustar o texto dos dois lembretes
    no privado (vespera e dia). Mora na call, e nao em lembrete_privado, porque
    as linhas de lembrete sao refeitas quando a data muda e o ajuste se perderia.

O que muda:
    Duas colunas novas em call, nullable, sem default. NULL = texto padrao do
    sistema, que e o comportamento de sempre. Nenhuma linha existente muda.
    Campos automaticos aceitos no texto: {nome} e {hora}.

Ordem de deploy:
    ADD COLUMN nullable. Rodar com a fila vazia (regra da casa pra todo DDL).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "033_texto_proprio_lembrete"
down_revision: Union[str, None] = "032_texto_proprio_macro"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("call", sa.Column("lembrete_vespera_texto", sa.Text(), nullable=True))
    op.add_column("call", sa.Column("lembrete_dia_texto", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("call", "lembrete_dia_texto")
    op.drop_column("call", "lembrete_vespera_texto")
