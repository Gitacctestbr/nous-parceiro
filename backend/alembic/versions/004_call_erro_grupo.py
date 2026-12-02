"""adiciona call.erro_criacao_grupo — mensagem de erro da ultima tentativa falha de criar grupo no Whatsapp

Revision ID: 004_call_erro_grupo
Revises: 003_call_link_call
Create Date: 2026-05-19

Motivacao:
    A criacao do grupo no WhatsApp acontece em background apos POST /api/calls.
    Se falhar, queremos que o frontend mostre o erro especifico (rate limit?
    chip offline? auth?) com botao "tentar de novo". Como o estado da call
    volta pra 'cadastrada' em caso de falha, sem essa coluna nao tem como
    diferenciar "nunca tentou" de "tentou e falhou".

    Quando o grupo for criado com sucesso (retry ou primeira vez), limpar a
    coluna pra null.

Reversao: downgrade dropa a coluna. Como e nullable e nao tem dependencia, e seguro.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "004_call_erro_grupo"
down_revision: Union[str, None] = "003_call_link_call"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "call",
        sa.Column("erro_criacao_grupo", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("call", "erro_criacao_grupo")
