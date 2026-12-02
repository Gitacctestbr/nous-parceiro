"""Lembrete de convite + novos tipos de alerta (Fatia 6b.10)

Revision ID: 014_lembrete_convite_alertas
Revises: 013_call_nome_grupo_foto
Create Date: 2026-05-20

Motivacao:
    Quando addParticipant falha e o sistema cai pro fallback de link no privado,
    o lead pode demorar a entrar (ou nao entrar). gestor definiu cadencia:

      - 5min sem entrar  -> "Assim que entrar no grupo, me confirmar aqui por favor!"
      - 30min sem entrar -> "{nome}, o link esta funcionando?"
      - 24h sem entrar   -> "{nome}, tudo bem? Aconteceu algum problema relacionado ao grupo? Me avisa aqui que eu ja ajusto imediatamente."

    Lead entrou no grupo (webhook GROUP_PARTICIPANTS_UPDATE) -> cancela pendentes.
    Lead respondeu "vou entrar depois" -> pausa pendentes (decisao do agente).
    24h esgotada sem resposta -> alerta humano `lead_nao_entrou_grupo`.

    Tipos novos de alerta_humano:
      - lead_confirmou           : agente Claude marcou veredito=confirmado
      - pre_call_sem_confirmacao : 1h antes da call e estado != confirmada
      - lead_nao_entrou_grupo    : 24h apos link sem o lead entrar

Schema:
    lembrete_convite (
      id UUID PK,
      call_id UUID FK call ON DELETE RESTRICT,
      tipo VARCHAR(10) -- 'm5', 'm30', 'h24'
      previsto_para TIMESTAMPTZ NOT NULL,
      enviado_em TIMESTAMPTZ NULL,
      estado VARCHAR(20) -- pendente, enviado, cancelado, pausado, falhou
      mensagem_id UUID FK mensagem NULL,
      erro_ultimo_envio TEXT NULL,
      tentativas_envio SMALLINT DEFAULT 0,
      created_at, updated_at,
      UNIQUE (call_id, tipo),
      CHECK tipo IN ('m5','m30','h24'),
      CHECK estado IN (...)
    )
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "014_lembrete_convite_alertas"
down_revision = "013_call_nome_grupo_foto"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nova tabela
    op.create_table(
        "lembrete_convite",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("call_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tipo", sa.String(10), nullable=False),
        sa.Column("previsto_para", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("enviado_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("estado", sa.String(20), nullable=False, server_default="pendente"),
        sa.Column("mensagem_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("erro_ultimo_envio", sa.Text(), nullable=True),
        sa.Column("tentativas_envio", sa.SmallInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(
            ["call_id"], ["call.id"], ondelete="RESTRICT", name="fk_lembrete_convite_call",
        ),
        sa.ForeignKeyConstraint(
            ["mensagem_id"], ["mensagem.id"], ondelete="RESTRICT",
            name="fk_lembrete_convite_mensagem",
        ),
        sa.UniqueConstraint("call_id", "tipo", name="uq_lembrete_convite_call_tipo"),
        sa.CheckConstraint(
            "tipo IN ('m5','m30','h24')", name="ck_lembrete_convite_tipo",
        ),
        sa.CheckConstraint(
            "estado IN ('pendente','enviado','cancelado','pausado','falhou')",
            name="ck_lembrete_convite_estado",
        ),
    )
    op.create_index(
        "ix_lembrete_pendente_previsto",
        "lembrete_convite",
        ["previsto_para"],
        postgresql_where=sa.text("estado = 'pendente'"),
    )

    # Trigger pra updated_at (usa funcao set_updated_at criada na 001)
    op.execute(
        'CREATE TRIGGER trg_lembrete_convite_updated_at '
        'BEFORE UPDATE ON "lembrete_convite" '
        'FOR EACH ROW EXECUTE FUNCTION set_updated_at();'
    )

    # Expande tipos de alerta_humano (mantem os existentes + adiciona 3)
    op.drop_constraint("ck_alerta_tipo", "alerta_humano", type_="check")
    op.create_check_constraint(
        "ck_alerta_tipo",
        "alerta_humano",
        "tipo IN ("
        "'objecao','pediu_humano','midia_nao_texto','link_suspeito',"
        "'cap_turnos','reagendamento_pediu_horario','no_show_marcado',"
        "'lead_perdido','outro',"
        "'lead_confirmou','pre_call_sem_confirmacao','lead_nao_entrou_grupo'"
        ")",
    )


def downgrade() -> None:
    op.drop_constraint("ck_alerta_tipo", "alerta_humano", type_="check")
    op.create_check_constraint(
        "ck_alerta_tipo",
        "alerta_humano",
        "tipo IN ("
        "'objecao','pediu_humano','midia_nao_texto','link_suspeito',"
        "'cap_turnos','reagendamento_pediu_horario','no_show_marcado',"
        "'lead_perdido','outro'"
        ")",
    )
    op.execute('DROP TRIGGER IF EXISTS trg_lembrete_convite_updated_at ON "lembrete_convite"')
    op.drop_index("ix_lembrete_pendente_previsto", table_name="lembrete_convite")
    op.drop_table("lembrete_convite")
