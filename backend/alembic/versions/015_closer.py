"""Closer + FK call.closer_id (Sessao 2026-05-20)

Revision ID: 015_closer
Revises: 014_lembrete_convite_alertas
Create Date: 2026-05-20

Motivacao:
    Hoje so o lead entra no grupo de WhatsApp da call. gestor precisa
    cadastrar um CLOSER por call: outra pessoa que entra no grupo junto
    com o lead pra conduzir a conversa.

    Closer e uma entidade reutilizavel entre calls (gestor escolhe um
    closer existente ou cria um novo inline no /calls/nova). Tem nome +
    numero_whatsapp + arquivado_em (soft archive, nao deleta).

Schema:
    closer (
      id UUID PK,
      nome VARCHAR(120) NOT NULL,
      numero_whatsapp VARCHAR(20) NOT NULL UNIQUE,
      arquivado_em TIMESTAMPTZ NULL,
      created_at, updated_at,
    )

    call ADD COLUMN closer_id UUID NULL REFERENCES closer(id) ON DELETE RESTRICT
    (nullable no banco pra nao quebrar calls antigas; obrigatorio via
     validacao Pydantic no POST /api/calls — calls novas exigem closer)

Indices:
    - UNIQUE(numero_whatsapp) ja vem do constraint
    - ix_call_closer pra speedup do JOIN/filter
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "015_closer"
down_revision = "014_lembrete_convite_alertas"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "closer",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("nome", sa.String(120), nullable=False),
        sa.Column("numero_whatsapp", sa.String(20), nullable=False),
        sa.Column("arquivado_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("numero_whatsapp", name="uq_closer_numero_whatsapp"),
    )
    op.execute(
        'CREATE TRIGGER trg_closer_updated_at '
        'BEFORE UPDATE ON "closer" '
        'FOR EACH ROW EXECUTE FUNCTION set_updated_at();'
    )

    op.add_column(
        "call",
        sa.Column("closer_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_call_closer",
        "call",
        "closer",
        ["closer_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_call_closer", "call", ["closer_id"])


def downgrade() -> None:
    op.drop_index("ix_call_closer", table_name="call")
    op.drop_constraint("fk_call_closer", "call", type_="foreignkey")
    op.drop_column("call", "closer_id")
    op.execute('DROP TRIGGER IF EXISTS trg_closer_updated_at ON "closer"')
    op.drop_table("closer")
