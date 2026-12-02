"""Marco de versao sem efeito.

Na instalacao de origem esta revisao corrigia um dado pontual. Numa instalacao
nova nao ha o que corrigir: ela existe so pra manter a sequencia de versoes.
"""

# revision identifiers, used by Alembic.
revision = "028_correcao_funil"
down_revision = "027_operador_acao_pendente"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
