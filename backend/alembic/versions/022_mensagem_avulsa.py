"""Mensagem avulsa: texto e horario definidos pelo gestor (Sessao 2026-07-13)

Revision ID: 022_mensagem_avulsa
Revises: 021_call_metricas_retroativa
Create Date: 2026-07-13

Motivacao:
    A macro do catalogo tem texto FIXO e horario RELATIVO a call. O gestor
    quer, pela skill mnemosine (controle remoto no Claude Code), mandar UMA
    mensagem com o texto DELE, no horario que ELE define, no grupo da call ou
    no individual do lead, sempre com confirmacao humana.

    Tabela ISOLADA de proposito: nao mexe em macro_agendada (nucleo do disparo
    de macros, risco de regressao). O dispatcher ganha um passo novo que espelha
    o de macros e reusa as mesmas guardas (rate-limit global, gate de entrada no
    grupo, botao de panico, log de Mensagem, alerta em falha definitiva).

Schema:
    mensagem_avulsa(
      id, call_id -> call (RESTRICT),
      canal ('grupo'|'individual'),
      texto,
      previsto_para (quando disparar; 'agora' vira now no endpoint),
      estado ('pendente'|'enviada'|'falhou'|'cancelada'),
      enviado_em, tentativas_envio, erro_ultimo_envio,
      mensagem_id -> mensagem (RESTRICT, preenchido no envio),
      criado_por, created_at, updated_at
    )
    + indice parcial (estado='pendente', previsto_para) pro dispatcher.

Downgrade:
    Historico e sagrado: nao ha o que preservar em outra tabela, entao o
    downgrade dropa a tabela inteira (feature nova, sem dado legado a manter).
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "022_mensagem_avulsa"
down_revision = "021_call_metricas_retroativa"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mensagem_avulsa",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("call_id", UUID(as_uuid=True),
                  sa.ForeignKey("call.id", ondelete="RESTRICT", name="fk_mensagem_avulsa_call"),
                  nullable=False),
        sa.Column("canal", sa.String(12), nullable=False),
        sa.Column("texto", sa.Text(), nullable=False),
        sa.Column("previsto_para", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("estado", sa.String(12), nullable=False, server_default="pendente"),
        sa.Column("enviado_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("tentativas_envio", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("erro_ultimo_envio", sa.Text(), nullable=True),
        sa.Column("mensagem_id", UUID(as_uuid=True),
                  sa.ForeignKey("mensagem.id", ondelete="RESTRICT", name="fk_mensagem_avulsa_mensagem"),
                  nullable=True),
        sa.Column("criado_por", sa.String(40), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("canal IN ('grupo','individual')", name="ck_mensagem_avulsa_canal"),
        sa.CheckConstraint(
            "estado IN ('pendente','enviada','falhou','cancelada')",
            name="ck_mensagem_avulsa_estado",
        ),
    )
    # o dispatcher busca so as pendentes vencidas: indice enxuto pra isso
    op.create_index(
        "ix_mensagem_avulsa_pendente",
        "mensagem_avulsa",
        ["previsto_para"],
        postgresql_where=sa.text("estado = 'pendente'"),
    )


def downgrade() -> None:
    op.drop_index("ix_mensagem_avulsa_pendente", table_name="mensagem_avulsa")
    op.drop_table("mensagem_avulsa")
