"""Tipo de comparecimento da call: compareceu de primeira x era remarcacao (Sessao 2026-06-08)

Revision ID: 018_call_tipo_comparecimento
Revises: 017_grupo_origem
Create Date: 2026-06-08

Motivacao:
    A marcacao de presenca na call era um unico botao ("Lead entrou na call")
    que apenas virava call.estado='call_realizada'. O gestor precisa distinguir,
    no momento em que confirma manualmente a presenca, se o lead:
      - compareceu de primeira (na call originalmente agendada), ou
      - compareceu numa remarcacao (a call ja tinha virado no_show e foi
        recuperada pela cadencia de reagendamento).

    Essa distincao e so de REGISTRO/metrica — nao muda nenhum disparo. A presenca
    continua 100% manual (nunca automatica). Coluna nullable: calls antigas
    (ja realizadas antes desta sessao) ficam com NULL, sem reescrever historico.

Schema:
    call ADD COLUMN tipo_comparecimento VARCHAR(20) NULL
      CHECK (tipo_comparecimento IS NULL OR tipo_comparecimento IN ('primeira','remarcacao'))

    Sem indice: leitura sempre por call_id / na propria linha da call.
"""
from alembic import op
import sqlalchemy as sa


revision = "018_call_tipo_comparecimento"
down_revision = "017_grupo_origem"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "call",
        sa.Column("tipo_comparecimento", sa.String(length=20), nullable=True),
    )
    op.create_check_constraint(
        "ck_call_tipo_comparecimento",
        "call",
        "tipo_comparecimento IS NULL OR tipo_comparecimento IN ('primeira','remarcacao')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_call_tipo_comparecimento", "call", type_="check")
    op.drop_column("call", "tipo_comparecimento")
