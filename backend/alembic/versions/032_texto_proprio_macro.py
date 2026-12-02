"""Texto proprio de uma macro por call (call_macro_selecionada.template_personalizado)

Revision ID: 032_texto_proprio_macro
Revises: 031_lembrete_privado
Create Date: 2026-12-02

Motivacao:
    No cadastro da call o SDR passa a poder ajustar o texto da mensagem de
    vespera (e so dela, por enquanto) sem mexer no catalogo do funil. O texto
    ajustado vale so pra aquela call. Ele precisa morar na selecao, e nao na
    macro_agendada, porque a fila so nasce quando o grupo e criado.

O que muda:
    Coluna nova, nullable, sem default. NULL = usa o texto do catalogo, que e
    o comportamento de sempre. Nenhuma linha existente muda.

Ordem de deploy:
    ADD COLUMN nullable e instantaneo no Postgres. Rodar com a fila de macros
    vazia mesmo assim (regra da casa pra todo DDL).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "032_texto_proprio_macro"
down_revision: Union[str, None] = "031_lembrete_privado"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "call_macro_selecionada",
        sa.Column("template_personalizado", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("call_macro_selecionada", "template_personalizado")
