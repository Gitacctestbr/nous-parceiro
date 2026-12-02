"""Macro ja enviada manualmente pelo gestor (Sessao 2026-07-11)

Revision ID: 020_macro_enviada_manual
Revises: 019_alerta_chip_desconectado
Create Date: 2026-07-11

Motivacao:
    Cenario real: o gestor cria o grupo na mao, o lead entra, e ele mesmo
    manda as primeiras macros pelo celular ANTES de cadastrar a call no Nous.
    Ao cadastrar, essas macros nao podem ser reenviadas — mas tambem nao podem
    sumir da historia da call (timeline e metricas ficariam mentirosas).

    Duas pecas:
    1. call_macro_selecionada.ja_enviada_manual: o gestor marca no cadastro
       quais macros ele ja mandou. Boolean NOT NULL default false — nenhuma
       linha existente muda de comportamento.
    2. macro_agendada.estado ganha o valor 'enviada_manual': o generator cria
       a linha ja nesse estado, como REGISTRO historico. O estado e invisivel
       pra toda a maquinaria de envio (dispatcher, redistribuicao, reset do
       generator, conversao pra no_show e timeout de entrada filtram todos por
       estado='pendente') — nunca transiciona, nunca dispara.

Schema:
    call_macro_selecionada ADD COLUMN ja_enviada_manual BOOLEAN NOT NULL DEFAULT false
    ck_macro_agendada_estado recriado com 'enviada_manual' no conjunto
    (molde da migration 002; CHECK novo e superset — codigo antigo continua valido)

Downgrade:
    Linhas 'enviada_manual' viram 'cancelada' com nota no motivo_descarte
    (nunca DELETE — historico e sagrado), CHECK antigo recriado, coluna dropada.
"""
from alembic import op
import sqlalchemy as sa


revision = "020_macro_enviada_manual"
down_revision = "019_alerta_chip_desconectado"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "call_macro_selecionada",
        sa.Column(
            "ja_enviada_manual",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )

    op.drop_constraint("ck_macro_agendada_estado", "macro_agendada", type_="check")
    op.create_check_constraint(
        "ck_macro_agendada_estado",
        "macro_agendada",
        "estado IN ('pendente','enviada','falhou','descartada','cancelada',"
        "'aguardando_decisao_humana','enviada_manual')",
    )


def downgrade() -> None:
    # Historico e sagrado: nada de DELETE. Rebaixa pra 'cancelada' com nota.
    op.execute(
        "UPDATE macro_agendada SET estado='cancelada', "
        "motivo_descarte=COALESCE(motivo_descarte,'') || ' [era enviada_manual]' "
        "WHERE estado='enviada_manual'"
    )
    op.drop_constraint("ck_macro_agendada_estado", "macro_agendada", type_="check")
    op.create_check_constraint(
        "ck_macro_agendada_estado",
        "macro_agendada",
        "estado IN ('pendente','enviada','falhou','descartada','cancelada',"
        "'aguardando_decisao_humana')",
    )
    op.drop_column("call_macro_selecionada", "ja_enviada_manual")
