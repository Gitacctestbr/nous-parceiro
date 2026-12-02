"""Mensagem livre: texto pra qualquer numero, com ou sem cadastro (Sessao 2026-07-27)

Revision ID: 023_mensagem_livre
Revises: 022_mensagem_avulsa
Create Date: 2026-07-27

Motivacao:
    A 022 deu ao gestor a mensagem com texto e horario DELE, mas presa a uma
    call (o destino vinha do lead ou do grupo). Na pratica ele quer o
    facilitador do dia a dia: digitar um numero qualquer pela skill mnemosine
    (do celular ou do desktop), escrever o texto e mandar agora ou marcar hora,
    mesmo que a pessoa nunca tenha entrado no funil. Sem isso, mandar pra um
    numero novo exigia inventar uma call de mentira so pra pendurar a mensagem,
    o que sujava as metricas do dashboard.

    Tabela ISOLADA pelo mesmo motivo da 022: nao encostar em mensagem_avulsa
    nem em macro_agendada, que rodam em producao. O dispatcher ganha um passo
    novo que reusa as guardas globais (chip online, rate-limit anti-ban, delay
    entre envios, backoff, alerta em falha definitiva).

Schema:
    mensagem_livre(
      id,
      numero_destino (E.164 so digitos, validado por CHECK e normalizado no
        servidor por services/numero_whatsapp.py),
      nome_referencia (opcional, so pra ficha e relatorio: quem e essa pessoa),
      texto,
      previsto_para ('agora' vira now no endpoint),
      estado ('pendente'|'enviada'|'falhou'|'cancelada'),
      enviado_em, tentativas_envio, erro_ultimo_envio,
      wa_message_id (prova do envio; nao ha FK pra `mensagem` porque
        mensagem.call_id e NOT NULL e aqui nao existe call),
      criado_por, created_at, updated_at
    )
    + indice parcial (estado='pendente', previsto_para) pro dispatcher.

Seguranca:
    CHECK no numero (10-15 digitos) e a ultima linha de defesa no banco; a
    validacao boa (DDD real, 9o digito, codigo de pais) vive no servidor, e a
    conferencia final e humana: a ficha da mnemosine mostra o numero formatado
    antes do "confirmo".

Downgrade:
    Feature nova, sem dado legado a preservar: dropa a tabela.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID


revision = "023_mensagem_livre"
down_revision = "022_mensagem_avulsa"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "mensagem_livre",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("numero_destino", sa.String(20), nullable=False),
        sa.Column("nome_referencia", sa.String(80), nullable=True),
        sa.Column("texto", sa.Text(), nullable=False),
        sa.Column("previsto_para", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("estado", sa.String(12), nullable=False, server_default="pendente"),
        sa.Column("enviado_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("tentativas_envio", sa.SmallInteger(), nullable=False, server_default="0"),
        sa.Column("erro_ultimo_envio", sa.Text(), nullable=True),
        sa.Column("wa_message_id", sa.String(120), nullable=True),
        sa.Column("criado_por", sa.String(40), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "estado IN ('pendente','enviada','falhou','cancelada')",
            name="ck_mensagem_livre_estado",
        ),
        sa.CheckConstraint("numero_destino ~ '^[0-9]{10,15}$'", name="ck_mensagem_livre_numero"),
    )
    # o dispatcher busca so as pendentes vencidas: indice enxuto pra isso
    op.create_index(
        "ix_mensagem_livre_pendente",
        "mensagem_livre",
        ["previsto_para"],
        postgresql_where=sa.text("estado = 'pendente'"),
    )
    # historico por numero (pos-voo da mnemosine: "o que ja mandei pra esse cara?")
    op.create_index("ix_mensagem_livre_numero", "mensagem_livre", ["numero_destino"])


def downgrade() -> None:
    op.drop_index("ix_mensagem_livre_numero", table_name="mensagem_livre")
    op.drop_index("ix_mensagem_livre_pendente", table_name="mensagem_livre")
    op.drop_table("mensagem_livre")
