"""Edicao de call agendada: ancora de horario, soft-unselect e trilha (Sessao 2026-07-31)

Revision ID: 024_edicao_call
Revises: 023_mensagem_livre
Create Date: 2026-07-31

Motivacao:
    O gestor cadastrou uma call com a data errada e macros sairam na hora
    errada. Nao havia como corrigir: o Nous nunca teve PATCH de call. Editar
    era impossivel por um motivo estrutural, nao por falta de botao.

    A call vive em 3 camadas e so a primeira parecia editavel:
      1. `call`: os campos que o humano preencheu.
      2. `call_macro_selecionada`: a escolha de quais macros entram e quando.
      3. `macro_agendada`: a fila real que o dispatcher le, com o texto JA
         renderizado e um `previsto_para` ABSOLUTO.
    Mudar a camada 1 nao propaga nada. As pendentes ficam com texto velho e
    horario velho, e o dispatcher dispara do jeito errado, em silencio.

    Esta migration prepara o terreno pra edicao segura. Tudo aditivo, zero DROP
    de dado, `downgrade()` completo.

Schema:
    (a) A ANCORA, em call_macro_selecionada:
        ancora VARCHAR(10) NOT NULL DEFAULT 'relativa'
          CHECK (ancora IN ('relativa','absoluta'))
        offset_minutos INTEGER NULL
        desmarcada_em  TIMESTAMPTZ NULL

        Hoje o offset relativo ("3h antes da call") e calculado no
        macro_planner e JOGADO FORA: sobra so o timestamp absoluto. Por isso
        adiar a call nao move mensagem nenhuma. Guardando o offset, mudar
        data_hora reprograma a cadencia sozinho E preserva o ajuste manual do
        gestor (se ele moveu a macro pra 3h antes, adiar mantem 3h antes, em
        vez de voltar ao default do catalogo).

        `ancora='absoluta'` e a escapatoria: horario de relogio que ele travou
        e que nao deve andar sozinho quando a call muda.

        `desmarcada_em` e o soft-unselect. Hoje desmarcar uma macro seria DELETE
        da linha, o que apagaria a escolha da historia da call; pior, o DELETE
        nao apaga a macro_agendada pendente correspondente, entao a mensagem
        sairia mesmo assim.

        BACKFILL: derivacao aritmetica do que ja esta no banco, por construcao
        reproduz o estado atual. Nada le essas colunas ate o codigo da edicao.

    (b) SANEAMENTO + invariante de unicidade:
        No maximo UMA macro_agendada pendente por (call_id, macro_catalogo_id).
        Duplicatas historicas (se houver) sao CANCELADAS, nunca apagadas, com
        motivo rastreavel. Depois, indice unico parcial garante no BANCO o que
        antes dependia de disciplina de codigo.

    (c) TRILHA DE EDICAO, tabela call_edicao:
        Quem mudou o que, quando, e qual plano foi aplicado. Sem isso, reescrever
        o passado de uma call seria invisivel: hoje nao existe nenhum registro de
        "campo X foi de A pra B". JSONB (padrao da casa, ver alerta_humano.payload)
        em vez de tabela filha normalizada: o Nous e mono-usuario e o volume e de
        dezenas de linhas por mes.

    ATENCAO: call_edicao tem FK RESTRICT pra call, entao PRECISA entrar na
    cascata manual do DELETE /api/calls/{id} (routers/calls.py::excluir), senao
    apagar uma call editada quebra com ForeignKeyViolation.
"""
from alembic import op
import sqlalchemy as sa


revision = "024_edicao_call"
down_revision = "023_mensagem_livre"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── (a) ancora de horario + soft-unselect ────────────────────────────
    op.add_column(
        "call_macro_selecionada",
        sa.Column(
            "ancora",
            sa.String(length=10),
            nullable=False,
            server_default=sa.text("'relativa'"),
        ),
    )
    op.create_check_constraint(
        "ck_cms_ancora",
        "call_macro_selecionada",
        "ancora IN ('relativa','absoluta')",
    )
    op.add_column(
        "call_macro_selecionada",
        sa.Column("offset_minutos", sa.Integer(), nullable=True),
    )
    op.add_column(
        "call_macro_selecionada",
        sa.Column("desmarcada_em", sa.TIMESTAMP(timezone=True), nullable=True),
    )

    # Backfill: offset = quantos minutos ANTES da call a macro estava marcada.
    # Positivo = antes. Reproduz exatamente o estado atual, sem inventar nada.
    op.execute(
        """
        UPDATE call_macro_selecionada cms
           SET offset_minutos = ROUND(
                   EXTRACT(EPOCH FROM (c.data_hora - cms.previsto_para_estimado)) / 60
               )::int
          FROM call c
         WHERE c.id = cms.call_id
           AND cms.previsto_para_estimado IS NOT NULL
        """
    )

    # ── (b) saneamento + invariante de unicidade ─────────────────────────
    # Nunca DELETE: a duplicata mais nova vira 'cancelada' com motivo legivel.
    op.execute(
        """
        WITH extras AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY call_id, macro_catalogo_id ORDER BY created_at
                   ) AS rn
              FROM macro_agendada
             WHERE estado = 'pendente'
        )
        UPDATE macro_agendada
           SET estado = 'cancelada',
               motivo_descarte = 'saneamento_024: pendente duplicada da mesma macro'
         WHERE id IN (SELECT id FROM extras WHERE rn > 1)
        """
    )
    op.create_index(
        "uq_macro_agendada_pendente",
        "macro_agendada",
        ["call_id", "macro_catalogo_id"],
        unique=True,
        postgresql_where=sa.text("estado = 'pendente'"),
    )

    # ── (c) trilha de edicao ─────────────────────────────────────────────
    op.create_table(
        "call_edicao",
        sa.Column(
            "id", sa.dialects.postgresql.UUID(as_uuid=True),
            primary_key=True, server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "call_id", sa.dialects.postgresql.UUID(as_uuid=True),
            sa.ForeignKey("call.id", ondelete="RESTRICT", name="fk_call_edicao_call"),
            nullable=False,
        ),
        sa.Column(
            "origem", sa.String(length=20), nullable=False,
            server_default=sa.text("'ui'"),
        ),
        sa.Column("motivo", sa.Text(), nullable=True),
        sa.Column("resumo", sa.Text(), nullable=False),
        sa.Column(
            "campos", sa.dialects.postgresql.JSONB(), nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "plano", sa.dialects.postgresql.JSONB(), nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(), nullable=False,
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True),
            server_default=sa.func.now(), nullable=False,
        ),
        sa.CheckConstraint(
            "origem IN ('ui','mnemosine','api')", name="ck_call_edicao_origem",
        ),
    )
    op.create_index("ix_call_edicao_call_id", "call_edicao", ["call_id"])
    # Reusa set_updated_at() criada na migration 001.
    op.execute(
        """
        CREATE TRIGGER trg_call_edicao_updated_at
        BEFORE UPDATE ON call_edicao
        FOR EACH ROW EXECUTE FUNCTION set_updated_at()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_call_edicao_updated_at ON call_edicao")
    op.drop_index("ix_call_edicao_call_id", table_name="call_edicao")
    op.drop_table("call_edicao")

    op.drop_index("uq_macro_agendada_pendente", table_name="macro_agendada")
    # O saneamento NAO e revertido de proposito: ressuscitar uma pendente
    # duplicada significaria mandar a mesma mensagem duas vezes no grupo.

    # Macro desmarcada na edicao volta a valer como selecionada no schema
    # antigo (que nao conhece desmarcada_em); a macro_agendada correspondente
    # continua cancelada, entao nada dispara sozinho por causa disso.
    op.drop_column("call_macro_selecionada", "desmarcada_em")
    op.drop_column("call_macro_selecionada", "offset_minutos")
    op.drop_constraint("ck_cms_ancora", "call_macro_selecionada", type_="check")
    op.drop_column("call_macro_selecionada", "ancora")
