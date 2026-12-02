"""adiciona link_call em call (URL do Meet/Zoom da reuniao)

Revision ID: 003_call_link_call
Revises: 002_macros_por_funil
Create Date: 2026-05-18

Motivacao:
    Algumas macros (tipicamente anti_no_show das ultimas horas) precisam incluir
    o link da reuniao no texto enviado ao lead. O link e cadastrado uma vez por
    call (no formulario web) e injetado no template via placeholder {link_call}.

Regras de uso (validadas em camadas superiores, NAO no schema):
    - Coluna nullable: nem toda call precisa de link (calls antigas, presencial
      no futuro, etc).
    - Quando QUALQUER macro ativa do funil da call usar {link_call} no template,
      o cadastro da call DEVE bloquear se link_call for vazio. Validacao acontece
      no router POST /api/calls (a ser criado).
    - Renderizacao de macro_agendada: se template contem {link_call} e
      call.link_call e NULL, levantar erro alto e gravar alerta. NUNCA enviar
      mensagem com link em branco — risco de o lead receber "entra no link: "
      sem nada depois.

Reversao: downgrade dropa a coluna. Como o campo e nullable e adicionado, nao
ha risco de perda de dados em rollback (so perde os links cadastrados).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "003_call_link_call"
down_revision: Union[str, None] = "002_macros_por_funil"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "call",
        sa.Column("link_call", sa.String(500), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("call", "link_call")
