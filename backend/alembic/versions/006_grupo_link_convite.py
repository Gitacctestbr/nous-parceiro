"""adiciona grupo_whatsapp.link_convite_grupo — cache do link de convite quando addParticipant falha

Revision ID: 006_grupo_link_convite
Revises: 005_funil_config
Create Date: 2026-05-19

Motivacao:
    Quando o lead nao pode ser adicionado direto no grupo, o Nous pega o link
    de convite (`/group/inviteCode/{instance}`) e manda no chat individual.
    Cachear o link na grupo_whatsapp evita chamar a Evolution toda vez que
    quisermos reenviar (e tambem reduz risco de rate limit no chip).

Reversao: downgrade dropa a coluna. Nullable, sem dependencia.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "006_grupo_link_convite"
down_revision: Union[str, None] = "005_funil_config"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "grupo_whatsapp",
        sa.Column("link_convite_grupo", sa.String(500), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("grupo_whatsapp", "link_convite_grupo")
