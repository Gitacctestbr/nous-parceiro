"""Timestamps de transicao da call + origem de registro (Sessao 2026-07-11)

Revision ID: 021_call_metricas_retroativa
Revises: 020_macro_enviada_manual
Create Date: 2026-07-11

Motivacao:
    O painel de metricas (GET /api/metricas/resumo) precisa de trilha confiavel
    de QUANDO cada call virou realizada/no_show/cancelada. Ate aqui a call so
    tinha updated_at — sobrescrito por qualquer UPDATE (pausar envios, corrigir
    tipo), inutil como carimbo de transicao.

    Quatro colunas:
    - realizada_em / no_show_em / cancelada_em: carimbos preenchidos DAQUI PRA
      FRENTE nos pontos de transicao (marcar-realizada, marcar-nao-compareceu,
      job diario de no-show). Calls antigas ficam NULL — as metricas historicas
      saem da trilha existente (alerta_humano 'no_show_marcado',
      tentativa_remarcacao, tipo_comparecimento), entao NAO ha backfill aqui.
    - origem_registro: 'nous' (fluxo normal) ou 'retroativo' (call passada
      cadastrada so pra historico/metricas, sem grupo nem cadencia). Permite
      excluir retroativas de metricas de tempo (created_at > data_hora nelas)
      e blindar o agente conversacional contra calls que nunca tiveram fluxo.

    Indice novo em call.data_hora: o /api/metricas varre por periodo de
    data_hora, e a tabela nao tinha indice nenhum alem da PK (migration 001).

Schema:
    call ADD COLUMN realizada_em  TIMESTAMPTZ NULL
    call ADD COLUMN no_show_em    TIMESTAMPTZ NULL
    call ADD COLUMN cancelada_em  TIMESTAMPTZ NULL  (sem uso ate o fluxo de
        cancelamento existir — DELETE atual segue intocado; ver CLAUDE.md)
    call ADD COLUMN origem_registro VARCHAR(20) NOT NULL DEFAULT 'nous'
      CHECK (origem_registro IN ('nous','retroativo'))
    CREATE INDEX ix_call_data_hora ON call (data_hora)
"""
from alembic import op
import sqlalchemy as sa


revision = "021_call_metricas_retroativa"
down_revision = "020_macro_enviada_manual"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("call", sa.Column("realizada_em", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("call", sa.Column("no_show_em", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("call", sa.Column("cancelada_em", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column(
        "call",
        sa.Column(
            "origem_registro",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'nous'"),
        ),
    )
    op.create_check_constraint(
        "ck_call_origem_registro",
        "call",
        "origem_registro IN ('nous','retroativo')",
    )
    # if_not_exists: o banco de DEV ja tem esse indice criado na mao (deriva
    # conhecida — gargalo 10 da auditoria); em PROD ele provavelmente nao
    # existe. O guard cobre os dois sem quebrar em nenhum.
    op.create_index("ix_call_data_hora", "call", ["data_hora"], if_not_exists=True)


def downgrade() -> None:
    op.drop_index("ix_call_data_hora", table_name="call", if_exists=True)
    op.drop_constraint("ck_call_origem_registro", "call", type_="check")
    op.drop_column("call", "origem_registro")
    op.drop_column("call", "cancelada_em")
    op.drop_column("call", "no_show_em")
    op.drop_column("call", "realizada_em")
