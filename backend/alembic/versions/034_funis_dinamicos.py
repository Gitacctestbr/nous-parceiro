"""Funis deixam de ser lista fixa: da pra criar funil novo pela tela

Revision ID: 034_funis_dinamicos
Revises: 033_texto_proprio_lembrete
Create Date: 2026-12-02

Motivacao:
    Pedido do gestor em 02/12/2026: a tela de Funis some e tudo passa a ser
    configurado em Macros, com o botao "Criar Funil e Macro". Ate aqui os funis
    eram uma lista travada por CHECK em tres tabelas (call, macro_catalogo e
    funil_config), entao criar funil exigia migration.

O que muda:
    - funil_config vira o cadastro de funis: ganha `nome` (o que aparece na
      tela) e `interno` (TRUE pra 'remarcacao' e 'resgate', que nao sao origem
      de lead e nao aparecem nas telas).
    - Saem os CHECK de lista fixa (ck_call_funil, ck_macro_catalogo_funil,
      ck_funil_config_funil). No lugar entram chaves estrangeiras RESTRICT de
      call.funil e macro_catalogo.funil pra funil_config.funil: continua
      impossivel gravar funil que nao existe.
    - ck_funil_config_slug garante o formato do identificador.
    Nenhuma call, macro ou convite existente muda de valor.

Ordem de deploy:
    DDL com AccessExclusiveLock em call e macro_catalogo: rodar com a fila de
    macros VAZIA (regra da casa). Downgrade funciona mesmo
    com funil novo criado: os CHECK antigos voltam como NOT VALID.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "034_funis_dinamicos"
down_revision: Union[str, None] = "033_texto_proprio_lembrete"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NOMES = {
    "outbound": "Outbound",
    "social_selling": "Social Selling",
    "recomendacao": "Recomendação",
    "indicacao": "Indicação",
    "mkt": "MKT",
    "outro": "Outro",
    "remarcacao": "Remarcação",
    "resgate": "Resgate",
}
FUNIS_CALL = ("outbound", "social_selling", "recomendacao", "indicacao", "mkt", "outro")
FUNIS_MACRO = FUNIS_CALL + ("remarcacao", "resgate")


def upgrade() -> None:
    op.add_column("funil_config", sa.Column("nome", sa.String(60), nullable=True))
    op.add_column(
        "funil_config",
        sa.Column("interno", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.drop_constraint("ck_funil_config_funil", "funil_config", type_="check")
    # 'remarcacao' tem macros desde a 011: precisa existir aqui pra chave estrangeira.
    op.execute(
        "INSERT INTO funil_config (funil, mensagem_convite_template) "
        "VALUES ('remarcacao', NULL) ON CONFLICT (funil) DO NOTHING"
    )
    for slug, nome in NOMES.items():
        op.execute(
            sa.text("UPDATE funil_config SET nome = :n WHERE funil = :f").bindparams(n=nome, f=slug)
        )
    op.execute("UPDATE funil_config SET nome = funil WHERE nome IS NULL")
    op.execute("UPDATE funil_config SET interno = TRUE WHERE funil IN ('remarcacao', 'resgate')")
    op.alter_column("funil_config", "nome", nullable=False)
    op.create_check_constraint(
        "ck_funil_config_slug", "funil_config", "funil ~ '^[a-z0-9_]{1,30}$'"
    )

    op.drop_constraint("ck_macro_catalogo_funil", "macro_catalogo", type_="check")
    op.drop_constraint("ck_call_funil", "call", type_="check")
    op.create_foreign_key(
        "fk_macro_catalogo_funil", "macro_catalogo", "funil_config",
        ["funil"], ["funil"], ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_call_funil", "call", "funil_config",
        ["funil"], ["funil"], ondelete="RESTRICT",
    )


def _check_sem_validar(nome: str, tabela: str, lista: tuple) -> None:
    # NOT VALID: vale pra linha nova, nao barra a volta se ja existir funil
    # criado pela tela (senao o downgrade travaria justo na hora do aperto).
    op.execute(
        f'ALTER TABLE "{tabela}" ADD CONSTRAINT {nome} CHECK (funil IN {lista}) NOT VALID'
    )


def downgrade() -> None:
    op.drop_constraint("fk_call_funil", "call", type_="foreignkey")
    op.drop_constraint("fk_macro_catalogo_funil", "macro_catalogo", type_="foreignkey")
    _check_sem_validar("ck_call_funil", "call", FUNIS_CALL)
    _check_sem_validar("ck_macro_catalogo_funil", "macro_catalogo", FUNIS_MACRO)
    op.drop_constraint("ck_funil_config_slug", "funil_config", type_="check")
    _check_sem_validar("ck_funil_config_funil", "funil_config", FUNIS_MACRO)
    op.drop_column("funil_config", "interno")
    op.drop_column("funil_config", "nome")
