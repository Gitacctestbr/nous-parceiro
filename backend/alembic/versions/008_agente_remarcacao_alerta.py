"""cria tentativa_remarcacao e alerta_humano — fundacao do agente conversacional autonomo (Fatia 6b.1)

Revision ID: 008_agente_remarcacao_alerta
Revises: 007_call_macro_selecionada
Create Date: 2026-05-19

Motivacao:
    Fatia 6b introduz o agente conversacional autonomo (Claude Haiku 4.5 + prompt cache)
    que responde inbound do lead se passando por humano "gestor". Duas necessidades
    novas no banco que NAO derivam de tabelas existentes:

    1) tentativa_remarcacao — cadencia de 10 tentativas pos-no-show:
       Quando o job da manha (~09h Brasilia) detecta uma call < ontem 23h59 ainda em
       (confirmada, agendada), muda call.estado pra 'no_show' e cria 10 linhas aqui
       com previsto_para crescente: dia+1 manha, dia+1 tarde, dia+3, +5, +7, +10,
       +14, +21, +30, +30 (10a = ultima_esgotada → marca lead como perdido + alerta).

       Estados:
         - pendente: ainda nao disparou
         - enviada: dispatcher enviou (texto + mensagem registrada)
         - respondida: lead respondeu antes do dispatcher mandar a proxima → cancela
                       as pendentes maiores que a respondida e o agente assume a
                       conversa normal (cap de 6 turnos vale)
         - cancelada: humano cancelou ou call foi reagendada/realizada antes
         - ultima_esgotada: 10a tentativa enviada sem resposta → lead_perdido

       NAO inclui texto_renderizado aqui — o agente decide o texto no momento do
       disparo (varia conforme historico da conversa). Apenas o vinculo com mensagem
       enviada fica registrado via mensagem_id.

    2) alerta_humano — escalonamento e eventos que pedem olho do gestor:
       Cada vez que o agente escala (objecao, pediu humano, midia, link suspeito,
       cap atingido, pediu horario pra reagendar), grava aqui + dispara WhatsApp pro
       gestor via ALERT_WHATSAPP_NUMBER. Tambem usado pelo job de no-show e por
       lead_perdido.

       Tipo enumerado via CHECK constraint (mais barato que enum nativo + facil de
       evoluir via nova migration).

       payload JSONB guarda contexto livre: trecho da mensagem do lead, motivo,
       turno atual, etc. Nao indexado por agora — UI vai filtrar por tipo + estado.

       lido_em e resolvido_em separados: ler != resolver. gestor pode ver o alerta
       no celular (lido_em) mas so resolve quando responde no grupo (resolvido_em).

    Sobre estados em call.estado:
       CLAUDE.md menciona 'realizada' e 'nao_compareceu' como se fossem novos.
       Na verdade ja existem como 'call_realizada' e 'no_show' (migration 001).
       MANTEMOS os nomes existentes — zero rename, zero risco. O codigo da 6b vai
       usar esses nomes; o CLAUDE.md sera corrigido no fim desta fatia.

    Sem FK pra lead diretamente: tudo passa por call_id (call ja tem FK lead).
    ON DELETE RESTRICT em todas as FKs — historico sagrado.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "008_agente_remarcacao_alerta"
down_revision: Union[str, None] = "007_call_macro_selecionada"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TENTATIVA_ESTADOS = (
    "pendente",
    "enviada",
    "respondida",
    "cancelada",
    "ultima_esgotada",
)

ALERTA_TIPOS = (
    "objecao",
    "pediu_humano",
    "midia_nao_texto",
    "link_suspeito",
    "cap_turnos",
    "reagendamento_pediu_horario",
    "no_show_marcado",
    "lead_perdido",
    "outro",
)


def upgrade() -> None:
    # ---------- tentativa_remarcacao ----------
    op.create_table(
        "tentativa_remarcacao",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True),
            primary_key=True, server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "call_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("call.id", ondelete="RESTRICT", name="fk_tentativa_call"),
            nullable=False,
        ),
        sa.Column("numero_tentativa", sa.SmallInteger(), nullable=False),
        sa.Column("previsto_para", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("enviado_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("estado", sa.String(20), nullable=False, server_default="pendente"),
        sa.Column(
            "mensagem_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("mensagem.id", ondelete="RESTRICT", name="fk_tentativa_mensagem"),
            nullable=True,
        ),
        sa.Column("erro_ultimo_envio", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True),
            nullable=False, server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True),
            nullable=False, server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("call_id", "numero_tentativa", name="uq_tentativa_call_numero"),
        sa.CheckConstraint(
            "numero_tentativa BETWEEN 1 AND 10",
            name="ck_tentativa_numero",
        ),
        sa.CheckConstraint(
            f"estado IN {TENTATIVA_ESTADOS}",
            name="ck_tentativa_estado",
        ),
    )
    op.create_index(
        "ix_tentativa_estado_previsto",
        "tentativa_remarcacao",
        ["estado", "previsto_para"],
    )
    op.create_index(
        "ix_tentativa_call",
        "tentativa_remarcacao",
        ["call_id"],
    )
    op.execute(
        "CREATE TRIGGER trg_tentativa_updated_at "
        "BEFORE UPDATE ON tentativa_remarcacao "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at();"
    )

    # ---------- alerta_humano ----------
    op.create_table(
        "alerta_humano",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True),
            primary_key=True, server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "call_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("call.id", ondelete="RESTRICT", name="fk_alerta_call"),
            nullable=True,
        ),
        sa.Column("tipo", sa.String(40), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=True),
        sa.Column(
            "mensagem_disparo_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("mensagem.id", ondelete="RESTRICT", name="fk_alerta_mensagem"),
            nullable=True,
        ),
        sa.Column("lido_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("resolvido_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True),
            nullable=False, server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True),
            nullable=False, server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            f"tipo IN {ALERTA_TIPOS}",
            name="ck_alerta_tipo",
        ),
    )
    op.create_index(
        "ix_alerta_aberto",
        "alerta_humano",
        ["created_at"],
        postgresql_where=sa.text("resolvido_em IS NULL"),
    )
    op.create_index(
        "ix_alerta_call",
        "alerta_humano",
        ["call_id"],
    )
    op.execute(
        "CREATE TRIGGER trg_alerta_updated_at "
        "BEFORE UPDATE ON alerta_humano "
        "FOR EACH ROW EXECUTE FUNCTION set_updated_at();"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_alerta_updated_at ON alerta_humano")
    op.drop_index("ix_alerta_call", table_name="alerta_humano")
    op.drop_index("ix_alerta_aberto", table_name="alerta_humano")
    op.drop_table("alerta_humano")

    op.execute("DROP TRIGGER IF EXISTS trg_tentativa_updated_at ON tentativa_remarcacao")
    op.drop_index("ix_tentativa_call", table_name="tentativa_remarcacao")
    op.drop_index("ix_tentativa_estado_previsto", table_name="tentativa_remarcacao")
    op.drop_table("tentativa_remarcacao")
