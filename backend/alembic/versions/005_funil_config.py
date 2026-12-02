"""cria funil_config — configuracao por funil (mensagem de convite e outros campos futuros)

Revision ID: 005_funil_config
Revises: 004_call_erro_grupo
Create Date: 2026-05-19

Motivacao:
    Cada funil precisa de uma mensagem propria pro fallback de adicao no grupo
    (quando addParticipant falha, manda link de convite no individual do lead).
    Tom varia muito entre Outbound, Social Selling, MKT, etc — gestor decidiu
    centralizar essa config aqui pra editar pela UI sem mexer em codigo.

    Tabela ja prepara espaco pra outros campos futuros por funil (texto livre
    padrao, foto padrao do grupo, etc) — por enquanto so mensagem_convite_template.

    Seed: insere as 6 chaves dos funis com template vazio. O servidor valida
    'NOT NULL' do template no PUT, entao chaves seeded permanecem 'sem config'
    ate o usuario editar via UI (chequeio NULL no codigo).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "005_funil_config"
down_revision: Union[str, None] = "004_call_erro_grupo"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


FUNIS = ("outbound", "social_selling", "recomendacao", "indicacao", "mkt", "outro")


def upgrade() -> None:
    op.create_table(
        "funil_config",
        sa.Column("funil", sa.String(30), primary_key=True),
        sa.Column("mensagem_convite_template", sa.Text(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            f"funil IN {FUNIS}",
            name="ck_funil_config_funil",
        ),
    )
    op.execute(
        "CREATE TRIGGER trg_funil_config_updated_at "
        "BEFORE UPDATE ON funil_config "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at();"
    )

    # Seed: insere as 6 chaves com template NULL (sera preenchido via UI)
    op.execute(
        "INSERT INTO funil_config (funil, mensagem_convite_template) VALUES "
        "('outbound', NULL), ('social_selling', NULL), ('recomendacao', NULL), "
        "('indicacao', NULL), ('mkt', NULL), ('outro', NULL)"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_funil_config_updated_at ON funil_config")
    op.drop_table("funil_config")
