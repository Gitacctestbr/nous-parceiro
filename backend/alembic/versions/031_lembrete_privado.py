"""Lembretes no privado do lead (lembrete_privado + lembrete_privado_freio)

Revision ID: 031_lembrete_privado
Revises: 029_regua_resgate
Create Date: 2026-10-22

Motivacao (decisoes do gestor de 22/10/2026):
    O lead recebe dois lembretes no PRIVADO, pelo chip do Nous, com o tom de
    "esta tudo pronto": na vespera (8h, 10h no fim de semana) e no dia da call
    (8h, ou 7h30 com call antes das 10h). A vespera so existe com a call
    marcada 2 ou mais dias antes. Nunca no grupo, nunca perguntando se o lead
    pode. Travas: so manda com o lead ja dentro do grupo, um por vez, pausa,
    teto por dia, freio automatico ao primeiro sinal de restricao, modo teste
    ligado por padrao.

Por que tabelas novas (e nao macro_agendada ou mensagem_avulsa):
    macro_agendada e do GRUPO (redistribuicao, posicao no funil, o gate de
    entrada do dispatcher de macros). mensagem_avulsa e texto e horario do
    gestor. Lembrete no privado tem regra propria (vespera e dia), freio
    proprio e ciclo de vida proprio. Misturar seria arriscar o que roda.

O que nasce:
    1. lembrete_privado: no maximo 1 por (call, tipo). Estado explicito
       (pendente, aguardando_entrada, enviando, enviado, simulado, pulado,
       cancelado, falhou), nunca soft delete. 'enviando' = reivindicado: o
       dispatcher marca e COMMITA antes de chamar o WhatsApp (ciclo sobreposto
       nao pega a mesma linha; processo que cai no meio deixa 'enviando' e a
       vassoura vira 'falhou', sem reenviar). enviado_em so em enviado e
       simulado (CHECK). call_id e mensagem_id com FK RESTRICT (historico e
       sagrado). Indice (estado, previsto_para) pra fila.
    2. lembrete_privado_freio: UMA linha (CHECK id = 1), nasce desligada.
       Liga sozinho no primeiro erro com cara de restricao do WhatsApp e so
       solta a mao.

A tabela mensagem NAO muda: o envio grava a saida com canal 'individual' e
origem 'sistema' (valores que ja existem no CHECK) e payload_bruto.tipo =
'lembrete_privado'.

Ordem de deploy:
    Tabelas novas, sem ALTER em tabela existente. As FKs pra call e pra
    mensagem pegam lock curto nessas duas tabelas no CREATE TABLE: vale o rito
    do projeto (fila de macros vazia). Upgrade e downgrade com lock_timeout de
    5 s (SET LOCAL, so Postgres), igual a 030. Codigo velho no ar nao enxerga
    estas tabelas.

Downgrade:
    Dropa SO as 2 tabelas novas. Nao toca em nenhuma tabela existente. Se ja
    houver lembrete enviado, o historico deles se perde junto (a saida
    continua gravada em `mensagem`).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "031_lembrete_privado"
down_revision: Union[str, None] = "029_regua_resgate"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TIPOS = ("vespera", "dia")
ESTADOS = (
    "pendente", "aguardando_entrada", "enviando", "enviado", "simulado",
    "pulado", "cancelado", "falhou",
)

# Mesmo teto de espera por trava da 030 (so Postgres): DDL com FK pra call e
# mensagem nao pode enfileirar o webhook atras dela.
LOCK_TIMEOUT = "5s"


def _teto_de_trava() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")


def upgrade() -> None:
    _teto_de_trava()
    op.create_table(
        "lembrete_privado",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "call_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("call.id", ondelete="RESTRICT", name="fk_lembrete_privado_call"),
            nullable=False,
        ),
        sa.Column("tipo", sa.String(10), nullable=False),
        sa.Column("previsto_para", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("estado", sa.String(20), nullable=False, server_default="pendente"),
        sa.Column("tentativas", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("motivo", sa.Text(), nullable=True),
        sa.Column("texto_enviado", sa.Text(), nullable=True),
        sa.Column("wa_message_id", sa.String(120), nullable=True),
        sa.Column(
            "mensagem_id", postgresql.UUID(as_uuid=True),
            sa.ForeignKey("mensagem.id", ondelete="RESTRICT", name="fk_lembrete_privado_mensagem"),
            nullable=True,
        ),
        sa.Column(
            "criado_em", sa.TIMESTAMP(timezone=True),
            nullable=False, server_default=sa.func.now(),
        ),
        sa.Column("enviado_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "atualizado_em", sa.TIMESTAMP(timezone=True),
            nullable=False, server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("call_id", "tipo", name="uq_lembrete_privado_call_tipo"),
        sa.CheckConstraint(f"tipo IN {TIPOS}", name="ck_lembrete_privado_tipo"),
        sa.CheckConstraint(f"estado IN {ESTADOS}", name="ck_lembrete_privado_estado"),
        sa.CheckConstraint("tentativas >= 0", name="ck_lembrete_privado_tentativas"),
        sa.CheckConstraint(
            "(estado IN ('enviado', 'simulado')) = (enviado_em IS NOT NULL)",
            name="ck_lembrete_privado_enviado_em",
        ),
        sa.CheckConstraint(
            "estado NOT IN ('pendente', 'aguardando_entrada') OR previsto_para IS NOT NULL",
            name="ck_lembrete_privado_previsto",
        ),
    )
    op.create_index(
        "ix_lembrete_privado_fila", "lembrete_privado", ["estado", "previsto_para"],
    )

    op.create_table(
        "lembrete_privado_freio",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("ligado", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("desde", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("motivo", sa.Text(), nullable=True),
        sa.Column("solto_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "atualizado_em", sa.TIMESTAMP(timezone=True),
            nullable=False, server_default=sa.func.now(),
        ),
        sa.CheckConstraint("id = 1", name="ck_lembrete_privado_freio_unico"),
        sa.CheckConstraint(
            "ligado = (desde IS NOT NULL)", name="ck_lembrete_privado_freio_desde",
        ),
    )
    # A linha unica nasce desligada (o codigo tambem se vira sem ela).
    op.execute("INSERT INTO lembrete_privado_freio (id, ligado) VALUES (1, false)")


def downgrade() -> None:
    # So as 2 tabelas desta migration. DROP TABLE leva o indice da fila junto.
    _teto_de_trava()
    op.drop_table("lembrete_privado_freio")
    op.drop_table("lembrete_privado")
