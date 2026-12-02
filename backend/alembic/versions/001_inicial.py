"""schema inicial: lead, call, grupo_whatsapp, macro_catalogo, macro_agendada, mensagem, classificacao_claude, alerta

Revision ID: 001_inicial
Revises:
Create Date: 2026-05-18

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "001_inicial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TRIGGER_FN_SQL = """
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
"""

TABLES_WITH_UPDATED_AT = [
    "lead",
    "call",
    "grupo_whatsapp",
    "macro_catalogo",
    "macro_agendada",
]


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS "pgcrypto"')
    op.execute(TRIGGER_FN_SQL)

    op.create_table(
        "lead",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("nome", sa.String(120), nullable=False),
        sa.Column("numero_whatsapp", sa.String(20), nullable=False),
        sa.Column("arquivado_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("observacao", sa.Text(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("numero_whatsapp", name="uq_lead_numero_whatsapp"),
    )

    op.create_table(
        "call",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("lead_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("data_hora", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("funil", sa.String(30), nullable=False),
        sa.Column("funil_texto_livre", sa.String(200), nullable=True),
        sa.Column("contexto", sa.Text(), nullable=False),
        sa.Column("estado", sa.String(30), nullable=False, server_default=sa.text("'cadastrada'")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["lead_id"], ["lead.id"], ondelete="RESTRICT", name="fk_call_lead"),
        sa.CheckConstraint(
            "funil IN ('outbound','social_selling','recomendacao','indicacao','mkt','outro')",
            name="ck_call_funil",
        ),
        sa.CheckConstraint(
            "estado IN ('cadastrada','grupo_criando','grupo_criado','em_cadencia','confirmada','ambigua','sem_resposta','call_realizada','no_show','cancelada')",
            name="ck_call_estado",
        ),
        sa.CheckConstraint(
            "(funil NOT IN ('mkt','outro')) OR (funil_texto_livre IS NOT NULL)",
            name="ck_call_funil_texto_livre",
        ),
    )
    op.create_index("ix_call_data_hora", "call", ["data_hora"])
    op.create_index("ix_call_estado_data_hora", "call", ["estado", "data_hora"])
    op.create_index("ix_call_lead_id", "call", ["lead_id"])

    op.create_table(
        "grupo_whatsapp",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("call_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("group_jid", sa.String(80), nullable=True),
        sa.Column("nome_grupo", sa.String(120), nullable=False),
        sa.Column("metodo_entrada", sa.String(20), nullable=True),
        sa.Column("tentativas_convite", sa.SmallInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("entrou_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("criado_em_wpp", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["call_id"], ["call.id"], ondelete="RESTRICT", name="fk_grupo_call"),
        sa.UniqueConstraint("call_id", name="uq_grupo_call_id"),
        sa.CheckConstraint(
            "metodo_entrada IS NULL OR metodo_entrada IN ('add_direto','link_individual','nao_entrou')",
            name="ck_grupo_metodo_entrada",
        ),
    )
    op.create_index("ix_grupo_group_jid", "grupo_whatsapp", ["group_jid"])

    op.create_table(
        "macro_catalogo",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("codigo", sa.String(40), nullable=False),
        sa.Column("titulo", sa.String(120), nullable=False),
        sa.Column("template", sa.Text(), nullable=False),
        sa.Column("fase", sa.String(30), nullable=False),
        sa.Column("prioridade", sa.String(2), nullable=False),
        sa.Column("janela_min_dias", sa.SmallInteger(), nullable=True),
        sa.Column("janela_max_dias", sa.SmallInteger(), nullable=True),
        sa.Column("offset_horas_antes_call", sa.Integer(), nullable=True),
        sa.Column("ativo", sa.Boolean(), nullable=False, server_default=sa.text("TRUE")),
        sa.Column("versao", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("codigo", name="uq_macro_codigo"),
        sa.CheckConstraint(
            "fase IN ('aquecimento','vespera','dia_call','anti_no_show','pos_call')",
            name="ck_macro_fase",
        ),
        sa.CheckConstraint(
            "prioridade IN ('P1','P2','P3')",
            name="ck_macro_prioridade",
        ),
    )

    op.create_table(
        "macro_agendada",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("call_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("macro_catalogo_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("macro_catalogo_versao", sa.Integer(), nullable=False),
        sa.Column("prioridade_snapshot", sa.String(2), nullable=False),
        sa.Column("texto_renderizado", sa.Text(), nullable=False),
        sa.Column("previsto_para", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("enviado_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("estado", sa.String(20), nullable=False, server_default=sa.text("'pendente'")),
        sa.Column("motivo_descarte", sa.Text(), nullable=True),
        sa.Column("tentativas_envio", sa.SmallInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("erro_ultimo_envio", sa.Text(), nullable=True),
        sa.Column("mensagem_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["call_id"], ["call.id"], ondelete="RESTRICT", name="fk_macro_agendada_call"),
        sa.ForeignKeyConstraint(["macro_catalogo_id"], ["macro_catalogo.id"], ondelete="RESTRICT", name="fk_macro_agendada_catalogo"),
        sa.CheckConstraint(
            "prioridade_snapshot IN ('P1','P2','P3')",
            name="ck_macro_agendada_prioridade",
        ),
        sa.CheckConstraint(
            "estado IN ('pendente','enviada','falhou','descartada','cancelada')",
            name="ck_macro_agendada_estado",
        ),
    )
    op.create_index("ix_macro_agendada_estado_previsto", "macro_agendada", ["estado", "previsto_para"])
    op.create_index("ix_macro_agendada_call_id", "macro_agendada", ["call_id"])

    op.create_table(
        "mensagem",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("call_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("direcao", sa.String(10), nullable=False),
        sa.Column("canal", sa.String(15), nullable=False),
        sa.Column("wa_message_id", sa.String(120), nullable=True),
        sa.Column("remetente_jid", sa.String(80), nullable=False),
        sa.Column("texto", sa.Text(), nullable=True),
        sa.Column("tipo_midia", sa.String(15), nullable=False, server_default=sa.text("'texto'")),
        sa.Column("enviado_em_wpp", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("recebido_em_nous", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("payload_bruto", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["call_id"], ["call.id"], ondelete="RESTRICT", name="fk_mensagem_call"),
        sa.UniqueConstraint("wa_message_id", name="uq_mensagem_wa_id"),
        sa.CheckConstraint("direcao IN ('inbound','outbound')", name="ck_mensagem_direcao"),
        sa.CheckConstraint("canal IN ('grupo','individual')", name="ck_mensagem_canal"),
        sa.CheckConstraint(
            "tipo_midia IN ('texto','audio','imagem','video','documento','outro')",
            name="ck_mensagem_tipo_midia",
        ),
    )
    op.create_index("ix_mensagem_call_direcao_enviado", "mensagem", ["call_id", "direcao", "enviado_em_wpp"])

    op.create_foreign_key(
        "fk_macro_agendada_mensagem",
        "macro_agendada", "mensagem",
        ["mensagem_id"], ["id"],
        ondelete="RESTRICT",
    )

    op.create_table(
        "classificacao_claude",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("mensagem_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("call_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("veredito", sa.String(20), nullable=False),
        sa.Column("confianca", sa.Numeric(3, 2), nullable=True),
        sa.Column("raciocinio", sa.Text(), nullable=False),
        sa.Column("modelo", sa.String(40), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("custo_usd", sa.Numeric(10, 6), nullable=True),
        sa.Column("gerou_alerta", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["mensagem_id"], ["mensagem.id"], ondelete="RESTRICT", name="fk_class_mensagem"),
        sa.ForeignKeyConstraint(["call_id"], ["call.id"], ondelete="RESTRICT", name="fk_class_call"),
        sa.UniqueConstraint("mensagem_id", name="uq_class_mensagem"),
        sa.CheckConstraint(
            "veredito IN ('confirmado','ambiguo','nao_confirmado')",
            name="ck_class_veredito",
        ),
    )

    op.create_table(
        "alerta",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("call_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("tipo", sa.String(40), nullable=False),
        sa.Column("severidade", sa.String(10), nullable=False),
        sa.Column("titulo", sa.String(200), nullable=False),
        sa.Column("mensagem", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=True),
        sa.Column("entregue_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("lido_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("tentativas_entrega", sa.SmallInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(["call_id"], ["call.id"], ondelete="RESTRICT", name="fk_alerta_call"),
        sa.CheckConstraint(
            "tipo IN ('lead_nao_entrou_grupo','resposta_ambigua','sem_resposta_anti_no_show','chip_desconectado','recovery_impactou_lead','falha_envio_macro','outro')",
            name="ck_alerta_tipo",
        ),
        sa.CheckConstraint(
            "severidade IN ('info','warn','critico')",
            name="ck_alerta_severidade",
        ),
    )
    op.create_index("ix_alerta_entregue_created", "alerta", ["entregue_em", "created_at"])

    for table in TABLES_WITH_UPDATED_AT:
        op.execute(
            f'CREATE TRIGGER trg_{table}_updated_at '
            f'BEFORE UPDATE ON "{table}" '
            f'FOR EACH ROW EXECUTE FUNCTION set_updated_at();'
        )


def downgrade() -> None:
    for table in TABLES_WITH_UPDATED_AT:
        op.execute(f'DROP TRIGGER IF EXISTS trg_{table}_updated_at ON "{table}"')

    op.drop_table("alerta")
    op.drop_table("classificacao_claude")
    op.drop_constraint("fk_macro_agendada_mensagem", "macro_agendada", type_="foreignkey")
    op.drop_table("mensagem")
    op.drop_table("macro_agendada")
    op.drop_table("macro_catalogo")
    op.drop_table("grupo_whatsapp")
    op.drop_table("call")
    op.drop_table("lead")

    op.execute("DROP FUNCTION IF EXISTS set_updated_at()")
