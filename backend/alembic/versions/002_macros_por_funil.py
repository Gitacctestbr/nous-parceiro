"""macros pertencem a 1 funil; remove prioridade P1/P2/P3; recovery vira decisao humana

Revision ID: 002_macros_por_funil
Revises: 001_inicial
Create Date: 2026-05-18

ATENCAO: esta migration e DESTRUTIVA (DROP de colunas). O upgrade() so e seguro
porque o banco esta vazio neste momento (validado por guard antes de mexer).
Em ambiente com dados, este script PRECISA ser reescrito com plano de migracao
de dados pra preencher 'funil' e 'posicao' antes do NOT NULL.

O downgrade() repoe 'prioridade' como NULL temporariamente — registros gravados
sob 002 nao terao valor pra prioridade e precisariam ser preenchidos antes de
voltar a 001 produtivamente.

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "002_macros_por_funil"
down_revision: Union[str, None] = "001_inicial"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        DECLARE
            n_catalogo INT;
            n_agendada INT;
        BEGIN
            SELECT count(*) INTO n_catalogo FROM macro_catalogo;
            SELECT count(*) INTO n_agendada FROM macro_agendada;
            IF n_catalogo > 0 OR n_agendada > 0 THEN
                RAISE EXCEPTION 'Migration 002 e destrutiva. Aborte: macro_catalogo=% linhas, macro_agendada=% linhas. Banco precisa estar vazio.', n_catalogo, n_agendada;
            END IF;
        END $$;
        """
    )

    op.drop_constraint("ck_macro_prioridade", "macro_catalogo", type_="check")
    op.drop_column("macro_catalogo", "prioridade")

    op.add_column(
        "macro_catalogo",
        sa.Column("funil", sa.String(30), nullable=False),
    )
    op.add_column(
        "macro_catalogo",
        sa.Column("funil_texto_livre", sa.String(200), nullable=True),
    )
    op.add_column(
        "macro_catalogo",
        sa.Column("posicao", sa.SmallInteger(), nullable=False),
    )

    op.create_check_constraint(
        "ck_macro_catalogo_funil",
        "macro_catalogo",
        "funil IN ('outbound','social_selling','recomendacao','indicacao','mkt','outro')",
    )
    op.create_check_constraint(
        "ck_macro_catalogo_funil_texto_livre",
        "macro_catalogo",
        "(funil NOT IN ('mkt','outro')) OR (funil_texto_livre IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_macro_catalogo_posicao",
        "macro_catalogo",
        "posicao BETWEEN 1 AND 15",
    )

    op.execute(
        "CREATE UNIQUE INDEX uq_macro_funil_posicao_ativa "
        "ON macro_catalogo (funil, posicao) WHERE ativo = TRUE"
    )
    op.create_index(
        "ix_macro_catalogo_funil_ativo",
        "macro_catalogo",
        ["funil", "ativo"],
    )

    op.drop_constraint("ck_macro_agendada_prioridade", "macro_agendada", type_="check")
    op.drop_column("macro_agendada", "prioridade_snapshot")

    op.add_column(
        "macro_agendada",
        sa.Column("decisao_humana_pedida_em", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.add_column(
        "macro_agendada",
        sa.Column("decisao_humana_resolvida_em", sa.TIMESTAMP(timezone=True), nullable=True),
    )

    op.drop_constraint("ck_macro_agendada_estado", "macro_agendada", type_="check")
    op.create_check_constraint(
        "ck_macro_agendada_estado",
        "macro_agendada",
        "estado IN ('pendente','enviada','falhou','descartada','cancelada','aguardando_decisao_humana')",
    )

    op.drop_constraint("ck_alerta_tipo", "alerta", type_="check")
    op.create_check_constraint(
        "ck_alerta_tipo",
        "alerta",
        "tipo IN ('lead_nao_entrou_grupo','resposta_ambigua','sem_resposta_anti_no_show',"
        "'chip_desconectado','recovery_impactou_lead','recovery_decisao_humana_pendente',"
        "'falha_envio_macro','outro')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_alerta_tipo", "alerta", type_="check")
    op.create_check_constraint(
        "ck_alerta_tipo",
        "alerta",
        "tipo IN ('lead_nao_entrou_grupo','resposta_ambigua','sem_resposta_anti_no_show',"
        "'chip_desconectado','recovery_impactou_lead','falha_envio_macro','outro')",
    )

    op.drop_constraint("ck_macro_agendada_estado", "macro_agendada", type_="check")
    op.create_check_constraint(
        "ck_macro_agendada_estado",
        "macro_agendada",
        "estado IN ('pendente','enviada','falhou','descartada','cancelada')",
    )

    op.drop_column("macro_agendada", "decisao_humana_resolvida_em")
    op.drop_column("macro_agendada", "decisao_humana_pedida_em")

    op.add_column(
        "macro_agendada",
        sa.Column("prioridade_snapshot", sa.String(2), nullable=True),
    )
    op.create_check_constraint(
        "ck_macro_agendada_prioridade",
        "macro_agendada",
        "prioridade_snapshot IN ('P1','P2','P3')",
    )

    op.drop_index("ix_macro_catalogo_funil_ativo", table_name="macro_catalogo")
    op.execute("DROP INDEX IF EXISTS uq_macro_funil_posicao_ativa")

    op.drop_constraint("ck_macro_catalogo_posicao", "macro_catalogo", type_="check")
    op.drop_constraint("ck_macro_catalogo_funil_texto_livre", "macro_catalogo", type_="check")
    op.drop_constraint("ck_macro_catalogo_funil", "macro_catalogo", type_="check")

    op.drop_column("macro_catalogo", "posicao")
    op.drop_column("macro_catalogo", "funil_texto_livre")
    op.drop_column("macro_catalogo", "funil")

    op.add_column(
        "macro_catalogo",
        sa.Column("prioridade", sa.String(2), nullable=True),
    )
    op.create_check_constraint(
        "ck_macro_prioridade",
        "macro_catalogo",
        "prioridade IN ('P1','P2','P3')",
    )
