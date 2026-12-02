"""Log operacional persistente: trilha fina do que o backend fez (Plano NOUS 2026)

Revision ID: 026_log_operacao
Revises: 025_retry_remarcacao_lembretes
Create Date: 2026-08-06

Motivacao:
    (a) Incidente 27/05: o chip ficou restrito pelo WhatsApp e ninguem conseguiu
        reconstruir o passo a passo do que o sistema tinha feito antes (quantos
        grupos criou, quais chamadas falharam, com que erro exato). O logger de
        texto do container gira e some; os erros forbidden/locked da Evolution
        chegavam reduzidos a uma string generica dentro de call.erro_criacao_grupo.
    (b) Decisao do gestor 06/08 (auditoria do Plano NOUS 2026): logging granular
        vira funcao principal do backend, SEM estourar disco. Regras: retencao de
        45 dias (env LOG_OPERACAO_RETENCAO_DIAS, delete diario em lotes) e campo
        `detalhe` sempre curto (o service trunca payload grande antes do INSERT,
        nunca corpo inteiro de resposta).

O que a tabela registra (service app/services/log_operacao.py):
    - categoria='evolution_api': cada chamada HTTP real do EvolutionClient, com
      acao (send_text, create_group, connect_state, ...), alvo (numero, group_jid
      ou instancia), resultado ok/erro, latencia_ms e, em erro HTTP, o status +
      corpo truncado a 200 chars. E aqui que restricao de chip fica legivel.
    - categoria='grupo': desfechos de negocio de criar/adotar grupo (ok/erro/skip
      com motivo: idempotente, gate, teto diario, falha da Evolution).
    - categoria='sistema': manutencao (ex: a propria limpeza de retencao).
    - 'scheduler' e 'alerta' reservadas pra instrumentacao futura dos ciclos.

SEM nenhuma FK, de proposito:
    Log operacional NUNCA pode bloquear operacao de negocio nem falhar por
    referencia (a regra ON DELETE RESTRICT do projeto vale pra FKs, que aqui
    deliberadamente nao existem). O `alvo` e string livre: numero, group_jid,
    call_id ou nome de instancia, conforme a acao. Quem cruza com as tabelas
    de negocio e a consulta, nao o schema.

Indices:
    - ix_log_operacao_ts: sustenta o DELETE de retencao (ts < corte).
    - ix_log_operacao_categoria_ts: consulta tipica ("o que a evolution_api
      fez ontem").

Deploy:
    DDL cria tabela NOVA apenas (sem lock em tabela quente), mas vale a regra
    da casa por prudencia: aplicar com a fila de envios vazia. A migration roda
    ANTES do codigo novo; se o codigo novo subir primeiro, os registros falham
    em logger.warning ate a tabela existir (sem derrubar nada).

Downgrade:
    Dropa indices e tabela. Log operacional com retencao de 45 dias e efemero
    por design, nao e historico de negocio (mesma logica da 022 pra feature
    nova): nao ha o que preservar em outra tabela.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "026_log_operacao"
down_revision = "025_retry_remarcacao_lembretes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "log_operacao",
        # BigInteger + autoincrement vira BIGSERIAL no Postgres: volume alto
        # (o connect_state sozinho gera ~2880 linhas/dia no ciclo de 30s).
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("ts", sa.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("categoria", sa.String(30), nullable=False),
        sa.Column("acao", sa.String(60), nullable=False),
        sa.Column("alvo", sa.String(120), nullable=True),
        sa.Column("resultado", sa.String(20), nullable=False),
        sa.Column("latencia_ms", sa.Integer(), nullable=True),
        sa.Column("detalhe", postgresql.JSONB, nullable=True),
        sa.CheckConstraint(
            "categoria IN ('evolution_api','scheduler','grupo','alerta','sistema')",
            name="ck_log_operacao_categoria",
        ),
        sa.CheckConstraint(
            "resultado IN ('ok','erro','skip')",
            name="ck_log_operacao_resultado",
        ),
    )
    # sustenta o delete de retencao (ts < corte, em lotes)
    op.create_index("ix_log_operacao_ts", "log_operacao", ["ts"])
    # consulta tipica: "o que a evolution_api fez ontem"
    op.create_index("ix_log_operacao_categoria_ts", "log_operacao", ["categoria", "ts"])


def downgrade() -> None:
    op.drop_index("ix_log_operacao_categoria_ts", table_name="log_operacao")
    op.drop_index("ix_log_operacao_ts", table_name="log_operacao")
    op.drop_table("log_operacao")
