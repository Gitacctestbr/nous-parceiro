"""Pausar envios + desligar agente por call (Sessao 2026-05-20)

Revision ID: 016_call_pausar_agente
Revises: 015_closer
Create Date: 2026-05-20

Motivacao:
    Bug critico 2026-05-20. Call agendada 00:30 + lead respondeu inbound
    9h30min depois -> agente Claude respondeu como se a call fosse futura,
    perguntando se ela "vai estar na nossa call de hoje as 00h30".

    Solucao em 2 botoes na UI (decisao gestor):
    - Pausar TUDO (envios_pausados_em): dispatcher de macros, dispatcher
      de remarcacao, lembretes e agente conversacional checam esse campo
      antes de enviar e pulam. Reversivel via /retomar.
    - Desligar so o Claude (agente_desativado_em): macros/lembretes/remarcacao
      continuam. Agente nao chama Claude — registra inbound + alerta humano
      pra atender manual. Triggers deterministicos (objecao/midia/pediu humano)
      continuam ativos pra nao perder casos criticos.

Schema:
    call ADD COLUMN envios_pausados_em TIMESTAMPTZ NULL
    call ADD COLUMN agente_desativado_em TIMESTAMPTZ NULL

Sem indice — leitura sempre via PK call_id. Filtragem no callsite e na app.
"""
from alembic import op
import sqlalchemy as sa


revision = "016_call_pausar_agente"
down_revision = "015_closer"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "call",
        sa.Column("envios_pausados_em", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column(
        "call",
        sa.Column("agente_desativado_em", sa.TIMESTAMP(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("call", "agente_desativado_em")
    op.drop_column("call", "envios_pausados_em")
