"""Origem do grupo: criado pelo Nous x adotado de um grupo ja existente (Sessao 2026-05-27)

Revision ID: 017_grupo_origem
Revises: 016_call_pausar_agente
Create Date: 2026-05-27

Motivacao:
    O chip nous-prod entrou em restricao do WhatsApp (forbidden/locked) e parou
    de conseguir CRIAR grupo de forma confiavel. Decisao do gestor (2026-05-27):
    permitir que ele crie o grupo na mao e cole o link de convite no Nous, que
    entao "adota" esse grupo e passa a gerenciar as macros com as MESMAS regras
    (gate de entrada, polling de 30s, redistribuicao, timeout 24h).

    Pra distinguir os dois caminhos na UI e na auditoria, sem mexer em nada que
    ja funciona, adiciona-se uma coluna de procedencia.

Schema:
    grupo_whatsapp ADD COLUMN origem VARCHAR(20) NOT NULL DEFAULT 'criado_nous'
      CHECK origem IN ('criado_nous','adotado')

    Linhas existentes recebem 'criado_nous' pelo server_default — todas foram
    de fato criadas pelo proprio Nous. Sem indice: leitura sempre por call_id.
"""
from alembic import op
import sqlalchemy as sa


revision = "017_grupo_origem"
down_revision = "016_call_pausar_agente"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "grupo_whatsapp",
        sa.Column(
            "origem",
            sa.String(length=20),
            nullable=False,
            server_default="criado_nous",
        ),
    )
    op.create_check_constraint(
        "ck_grupo_origem",
        "grupo_whatsapp",
        "origem IN ('criado_nous','adotado')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_grupo_origem", "grupo_whatsapp", type_="check")
    op.drop_column("grupo_whatsapp", "origem")
