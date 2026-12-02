"""mensagem.origem — distingue quem produziu cada mensagem (Fatia 6b.2.a)

Revision ID: 009_mensagem_origem
Revises: 008_agente_remarcacao_alerta
Create Date: 2026-05-19

Motivacao:
    Ate aqui mensagem so tinha direcao (inbound/outbound). Pra Fatia 6b precisamos
    diferenciar QUEM produziu cada outbound:

    - lead    : inbound do lead (canal e a fonte; mas nomeamos pra simetria)
    - macro   : dispatcher de macro_agendada
    - sistema : automatismos que nao sao macro (ex: link de convite do entry_flow)
    - agente  : agente conversacional autonomo (Fatia 6b)
    - manual  : humano disparou direto via UI (previsto, ainda nao existe)

    Necessario porque o cap de turnos do agente (max 6 mensagens sem confirmacao)
    precisa contar SO origem='agente' — sem isso, mensagens de macro contam
    indevidamente e o cap dispara cedo.

    Backfill por payload_bruto:
      - direcao='inbound'                                                → 'lead'
      - direcao='outbound' AND payload_bruto->>'tipo' = 'convite_grupo'  → 'sistema'
      - resto outbound                                                    → 'macro'
    (Hoje so existem essas duas origens em outbound, entao o backfill e exato.)

    NOT NULL + DEFAULT 'macro' como server_default temporario pro ALTER TABLE
    nao quebrar linhas pre-existentes durante a migracao. Codigo passa a setar
    origem explicito em todos os call sites a partir desta fatia.

    Index parcial em (call_id, created_at DESC) WHERE origem='agente':
    consulta principal do cap de turnos sera "ultimas N mensagens do agente nesta
    call" — index pequeno (so as do agente) e ordenado direto serve a query.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "009_mensagem_origem"
down_revision: Union[str, None] = "008_agente_remarcacao_alerta"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ORIGENS = ("lead", "macro", "sistema", "agente", "manual")


def upgrade() -> None:
    op.add_column(
        "mensagem",
        sa.Column(
            "origem", sa.String(15),
            nullable=False, server_default="macro",
        ),
    )

    # Backfill exato com base no payload_bruto
    op.execute(
        "UPDATE mensagem SET origem = 'lead' WHERE direcao = 'inbound'"
    )
    op.execute(
        "UPDATE mensagem SET origem = 'sistema' "
        "WHERE direcao = 'outbound' "
        "  AND payload_bruto->>'tipo' = 'convite_grupo'"
    )
    # outras outbound permanecem 'macro' (server_default ja garantiu)

    op.create_check_constraint(
        "ck_mensagem_origem",
        "mensagem",
        f"origem IN {ORIGENS}",
    )
    op.create_index(
        "ix_mensagem_agente_recent",
        "mensagem",
        ["call_id", sa.text("created_at DESC")],
        postgresql_where=sa.text("origem = 'agente'"),
    )


def downgrade() -> None:
    op.drop_index("ix_mensagem_agente_recent", table_name="mensagem")
    op.drop_constraint("ck_mensagem_origem", "mensagem", type_="check")
    op.drop_column("mensagem", "origem")
