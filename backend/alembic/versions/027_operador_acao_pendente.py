"""Portao do operador: ficha de acao pendente + estado do canal do chip B

Revision ID: 027_operador_acao_pendente
Revises: 026_log_operacao
Create Date: 2026-08-06

Motivacao (decisao do gestor 06/08, catalogo docs/AGENTE-CHIP-B-catalogo.md):
    O chip B deixa de so cutucar e passa a EXECUTAR coisa. Executar coisa por
    WhatsApp, num sistema que manda mensagem pra lead em fechamento, so e
    aceitavel com um portao no meio: nada acontece por interpretacao, so por
    um `confirmo CODIGO` literal.

    Duas tabelas nascem aqui porque sao a mesma peca:

    (a) `acao_pendente`: a FICHA. Toda acao nasce PARADA nesta tabela, com o
        texto exato que o gestor leu e um codigo de 4 letras gerado pelo
        SERVIDOR (nunca pela IA, trava 2 do catalogo). Silencio nunca executa.
        Guardar o `ficha_texto` byte a byte e o que permite auditar depois se
        a ficha dizia uma coisa e o sistema fez outra.

    (b) `operador_canal`: linha unica (id=1) com a palavra de panico
        `trancar nous` (trava 12). Precisa ser LINHA DE BANCO, e nao flag em
        memoria: restart do container nao pode levantar sozinho um panico que
        o gestor baixou.

Por que os estados sao 5 e nao 2:
    `expirada` (trava 6, a ficha morre em 15 min, ou 5 quando dispara mensagem
    pro lead) e `invalidada` (trava 7, o mundo mudou entre a ficha e o confirmo)
    contam historias diferentes de `cancelada` (trava 9, o gestor desistiu).
    Colapsar os tres perderia exatamente a informacao que faz o postmortem.

SEM nenhuma FK, de proposito (mesma decisao da 026):
    O portao abre ficha pra coisa que nao e linha de tabela: reiniciar o chip,
    por exemplo. `alvo_tipo` + `alvo_id` (string) cobrem call, lead, chip e
    sistema. Quem cruza com as tabelas de negocio e a consulta, nao o schema.
    Consequencia boa: `DELETE /api/calls/{id}` nao precisa de cascata nova.

Indices:
    - ux_acao_pendente_codigo_viva: UNICO PARCIAL em `codigo` WHERE
      estado='pendente'. E a garantia dura de "codigo unico entre as VIVAS":
      duas fichas abertas nunca compartilham codigo, mas o codigo pode ser
      reciclado depois que a ficha morre (o alfabeto e pequeno de proposito,
      4 consoantes = 160 mil combinacoes, e a leitura no celular vem antes).
    - ix_acao_pendente_estado_expira: sustenta o job que marca as vencidas e a
      listagem "quais fichas estao abertas agora".

Deploy:
    Cria tabelas NOVAS apenas, sem lock em tabela quente. Vale mesmo assim a
    regra da casa: aplicar com a fila de macros vazia. A migration roda ANTES
    do codigo novo; enquanto ela nao rodar, o operador nasce desligado
    (OPERADOR_ATIVO=false), entao nada quebra.

Downgrade:
    Dropa as duas tabelas. Ficha de acao e efemera por design (vive 15 min);
    o registro durador do que foi executado e o log_operacao (026) e o proprio
    efeito no negocio (call marcada, mensagem enviada). Nao ha historico de
    negocio a preservar aqui.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "027_operador_acao_pendente"
down_revision = "026_log_operacao"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── (a) a ficha ───────────────────────────────────────────────────────
    op.create_table(
        "acao_pendente",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        # 4 letras MAIUSCULAS. So consoantes (ver portao.gerar_codigo): nao
        # forma palavra por acidente e nao confunde I com 1 nem O com 0 na
        # tela do celular, que e onde o codigo e lido e redigitado.
        sa.Column("codigo", sa.String(4), nullable=False),
        sa.Column("verbo", sa.String(40), nullable=False),
        sa.Column("alvo_tipo", sa.String(20), nullable=False),
        sa.Column("alvo_id", sa.String(64), nullable=True),
        # O texto EXATO que saiu no WhatsApp, sem reconstrucao posterior.
        sa.Column("ficha_texto", sa.Text(), nullable=False),
        # Tudo que o verbo precisa pra revalidar e executar depois (nome do
        # lead, horario da call no momento da ficha, contadores). Fotografia
        # do mundo NA HORA DA FICHA: e comparando com o mundo do `confirmo`
        # que a trava 7 descobre que algo mudou no meio.
        sa.Column("payload", postgresql.JSONB, nullable=True),
        sa.Column("criada_em", sa.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.Column("expira_em", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("estado", sa.String(12), nullable=False,
                  server_default=sa.text("'pendente'")),
        sa.Column("confirmada_em", sa.TIMESTAMP(timezone=True), nullable=True),
        # Desfecho: ok/erro + resumo + dados do verbo. Tambem guarda o motivo
        # quando a ficha morre invalidada (trava 7).
        sa.Column("resultado", postgresql.JSONB, nullable=True),
        sa.CheckConstraint(
            "estado IN ('pendente','confirmada','cancelada','expirada','invalidada')",
            name="ck_acao_pendente_estado",
        ),
        sa.CheckConstraint(
            "alvo_tipo IN ('call','lead','chip','sistema')",
            name="ck_acao_pendente_alvo_tipo",
        ),
        # Formato do codigo garantido pelo BANCO, nao so pelo Python: e uma
        # trava de seguranca, nao uma convencao de estilo.
        sa.CheckConstraint("codigo ~ '^[A-Z]{4}$'", name="ck_acao_pendente_codigo_formato"),
    )
    op.execute(
        """
        CREATE UNIQUE INDEX ux_acao_pendente_codigo_viva
            ON acao_pendente (codigo)
         WHERE estado = 'pendente'
        """
    )
    op.create_index(
        "ix_acao_pendente_estado_expira", "acao_pendente", ["estado", "expira_em"],
    )

    # ── (b) estado do canal (palavra de panico) ───────────────────────────
    op.create_table(
        "operador_canal",
        sa.Column("id", sa.SmallInteger(), primary_key=True, autoincrement=False),
        sa.Column("trancado_em", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("trancado_motivo", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
        sa.CheckConstraint("id = 1", name="ck_operador_canal_linha_unica"),
    )
    # Seed da linha unica DESTRANCADA. Seedar aqui (e nao no primeiro uso)
    # deixa o destravamento por SQL trivial pro gestor:
    #   UPDATE operador_canal SET trancado_em = NULL WHERE id = 1;
    op.execute("INSERT INTO operador_canal (id, trancado_em) VALUES (1, NULL)")


def downgrade() -> None:
    op.drop_table("operador_canal")
    op.drop_index("ix_acao_pendente_estado_expira", table_name="acao_pendente")
    op.execute("DROP INDEX IF EXISTS ux_acao_pendente_codigo_viva")
    op.drop_table("acao_pendente")
