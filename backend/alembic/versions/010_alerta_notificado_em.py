"""alerta_humano.notificado_em — marca timestamp de envio do WhatsApp ao gestor (Fatia 6b.4)

Revision ID: 010_alerta_notificado_em
Revises: 009_mensagem_origem
Create Date: 2026-05-19

Motivacao:
    Ate aqui, alerta_humano so ficava no banco. gestor so via os alertas se
    olhasse o BD direto (sem UI ainda). Fatia 6b.4 plega envio via WhatsApp
    para ALERT_WHATSAPP_NUMBER. Precisamos de:

    1) idempotencia — se notificacao.notificar_alerta() rodar 2x na mesma
       linha, NAO mandar 2 vezes (chip em risco, lead vendo 2x);
    2) auditoria — saber quando foi enviado;
    3) retry — job futuro pode reprocessar alertas com notificado_em IS NULL
       (ex: chip estava offline na hora; quando voltar online, recupera).

    Indice parcial em notificado_em IS NULL: scan de alertas pendentes vira
    O(N pendentes), nao O(N todos).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "010_alerta_notificado_em"
down_revision: Union[str, None] = "009_mensagem_origem"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "alerta_humano",
        sa.Column("notificado_em", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_alerta_pendente_notificacao",
        "alerta_humano",
        ["created_at"],
        postgresql_where=sa.text("notificado_em IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_alerta_pendente_notificacao", table_name="alerta_humano")
    op.drop_column("alerta_humano", "notificado_em")
