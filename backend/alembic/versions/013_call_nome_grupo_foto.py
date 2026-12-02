"""Call ganha nome_grupo + foto_grupo_path (Fatia 6b.9)

Revision ID: 013_call_nome_grupo_foto
Revises: 012_drop_classificacao_claude
Create Date: 2026-05-19

Motivacao:
    gestor pediu controle por call do nome do grupo (antes era hardcoded
    '🔵 {nome_lead} - Consultoria') e da foto.

    `nome_grupo` aceita placeholder {nome_lead} — se vazio, services usam
    o template default em whatsapp.TEMPLATE_NOME_GRUPO.

    `foto_grupo_path` aponta pra arquivo local em /app/static/group_pics/.
    Se vazio, usa env var FOTO_GRUPO_DEFAULT_PATH (foto padrao do sistema).
    Em ultimo caso, grupo fica sem foto.

    Ambas opcionais (nullable) — calls existentes continuam funcionando.
"""
from alembic import op
import sqlalchemy as sa


revision = "013_call_nome_grupo_foto"
down_revision = "012_drop_classificacao_claude"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("call", sa.Column("nome_grupo", sa.String(200), nullable=True))
    op.add_column("call", sa.Column("foto_grupo_path", sa.String(400), nullable=True))


def downgrade() -> None:
    op.drop_column("call", "foto_grupo_path")
    op.drop_column("call", "nome_grupo")
