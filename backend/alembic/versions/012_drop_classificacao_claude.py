"""Drop tabela classificacao_claude (Fatia 6b.6 — limpeza arquitetural)

Revision ID: 012_drop_classificacao_claude
Revises: 011_remarcacao_funil_macros
Create Date: 2026-05-19

Motivacao:
    A tabela `classificacao_claude` foi criada na migration 001 pra suportar a
    Fatia 6a (classifier puro do veredito). Essa fatia foi PULADA e substituida
    pela Fatia 6b (agente conversacional autonomo), que grava os metadados
    estruturados (veredito, modelo, tokens, raciocinio) direto em
    `Mensagem.payload_bruto` quando origem='agente'.

    Resultado. A tabela esta vazia, sem model SQLAlchemy, sem nenhum service
    escrevendo nela. Manter so confunde quem ler o schema.

    Como esta vazia, drop e seguro. As FKs em mensagem/call eram ON DELETE
    RESTRICT, entao mesmo se houvesse linhas residuais, o drop nao tocaria as
    tabelas pai.

Reversibilidade:
    O downgrade recria a tabela com o schema original da 001. Como ela nunca
    teve dado, e seguro reverter sem perder informacao historica.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "012_drop_classificacao_claude"
down_revision = "011_remarcacao_funil_macros"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("classificacao_claude")


def downgrade() -> None:
    op.create_table(
        "classificacao_claude",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("mensagem_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("call_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("veredito", sa.String(20), nullable=False),
        sa.Column("confianca", sa.Numeric(3, 2), nullable=True),
        sa.Column("raciocinio", sa.Text(), nullable=False),
        sa.Column("modelo", sa.String(40), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("custo_usd", sa.Numeric(10, 6), nullable=True),
        sa.Column("gerou_alerta", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["mensagem_id"], ["mensagem.id"], ondelete="RESTRICT", name="fk_class_mensagem"),
        sa.ForeignKeyConstraint(["call_id"], ["call.id"], ondelete="RESTRICT", name="fk_class_call"),
        sa.UniqueConstraint("mensagem_id", name="uq_class_mensagem"),
        sa.CheckConstraint(
            "veredito IN ('confirmado','ambiguo','nao_confirmado')",
            name="ck_class_veredito",
        ),
    )
