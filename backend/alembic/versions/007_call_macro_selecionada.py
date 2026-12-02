"""cria call_macro_selecionada — escolha humana de quais macros entram em cada call

Revision ID: 007_call_macro_selecionada
Revises: 006_grupo_link_convite
Create Date: 2026-05-19

Motivacao:
    CLAUDE.md especifica que a cadencia varia conforme tempo ate a call:
      - 5+ dias  → cadencia completa
      - 2-4 dias → gestor escolhe
      - 1 dia    → gestor seleciona
      - hoje     → selecao manual obrigatoria

    Ate agora, o sistema nao tinha onde guardar a escolha humana — a UI de cadastro
    de call so registrava call+funil. Resultado: o scheduler (proxima fatia) nao
    saberia quais macros disparar, e dispararia "todas as ativas do funil" — o
    que viola o spec.

    Separamos selecao (humana, mutavel) de agendamento tecnico (sistema, congelado
    em macro_agendada). Quando o scheduler rodar, le call_macro_selecionada e gera
    as macro_agendada correspondentes.

    Regra de "deleta linha = desmarca":
    Sem `ativo:bool` — presenca da linha = macro vai entrar. Desmarcar = DELETE.
    Isso so e seguro enquanto a call ainda nao gerou macro_agendada. Quando o
    scheduler comecar, vamos congelar a selecao (regra futura).

    posicao_snapshot:
    Cong a posicao do catalogo no momento da selecao. Se gestor reordena macros
    do funil depois, a ordem desta call nao muda — historico estavel.

    previsto_para_estimado:
    Calculado na criacao com base em offset_horas_antes_call ou janela_min/max_dias.
    Estimativa pra UI ("essa macro vai sair dia X as Y"). O scheduler refina depois.
    nullable porque algumas macros podem nao ter regra temporal definida ainda.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "007_call_macro_selecionada"
down_revision: Union[str, None] = "006_grupo_link_convite"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "call_macro_selecionada",
        sa.Column(
            "id", sa.dialects.postgresql.UUID(as_uuid=True),
            primary_key=True, server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "call_id", sa.dialects.postgresql.UUID(as_uuid=True),
            sa.ForeignKey("call.id", ondelete="RESTRICT", name="fk_cms_call"),
            nullable=False,
        ),
        sa.Column(
            "macro_catalogo_id", sa.dialects.postgresql.UUID(as_uuid=True),
            sa.ForeignKey("macro_catalogo.id", ondelete="RESTRICT", name="fk_cms_macro"),
            nullable=False,
        ),
        sa.Column("posicao_snapshot", sa.SmallInteger(), nullable=False),
        sa.Column("previsto_para_estimado", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True),
            nullable=False, server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True),
            nullable=False, server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("call_id", "macro_catalogo_id", name="uq_cms_call_macro"),
        sa.CheckConstraint(
            "posicao_snapshot BETWEEN 1 AND 15", name="ck_cms_posicao_snapshot",
        ),
    )
    op.create_index(
        "ix_cms_call_posicao",
        "call_macro_selecionada",
        ["call_id", "posicao_snapshot"],
    )
    op.execute(
        "CREATE TRIGGER trg_cms_updated_at "
        "BEFORE UPDATE ON call_macro_selecionada "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at();"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_cms_updated_at ON call_macro_selecionada")
    op.drop_index("ix_cms_call_posicao", table_name="call_macro_selecionada")
    op.drop_table("call_macro_selecionada")
