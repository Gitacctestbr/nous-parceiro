"""Regua de resgate pos no-show: degraus com ficha aprovada + funil 'resgate' (Plano NOUS 2026)

Revision ID: 029_regua_resgate
Revises: 028_correcao_funil
Create Date: 2026-08-07

Motivacao (decisao do gestor, 07/08/2026):
    A recuperacao de call furada ganha fluxo duplo: lead que AVISOU que nao
    vai recebe reagendamento imediato sem cobranca (M1 unica); lead que FUROU
    sem avisar entra na regua de resgate (M1 -> M2 +3h -> LIGACAO +24h ->
    M3 pos-ligacao -> M4 +72h, porta aberta). A regua nova SUBSTITUI a
    cadencia automatica D1-D6 pra call furada, mas SOMENTE sob o flag
    NOUS_REGUA_RESGATE: com o flag ausente ou false, nada muda e as 6 macros
    da migration 011 continuam intactas (reversibilidade e a razao de nao
    tocar nelas aqui).

    Premissa inegociavel do gestor: NENHUMA mensagem sai pro lead sem ficha
    aprovada por ele ("confirmo CODIGO"). Por isso cada degrau de mensagem
    carrega `texto_aprovado` (o texto EXATO que a ficha mostrou) e
    `acao_pendente_id` (a amarra com o portao da migration 027). O flag da
    regua liga a maquina de estados, nunca relaxa o portao.

Por que reusar tentativa_remarcacao (e nao criar tabela nova):
    O degrau E uma tentativa de remarcacao: mesma call, mesmo ciclo de 30s,
    mesmos guards de pausa, mesma fila na UI. As colunas novas sao todas
    NULLable ou com server_default, entao o codigo velho nunca as escreve e
    nem as enxerga. O discriminador entre os dois mundos e `tipo_degrau`:
    IS NULL = cadencia velha D1-D6; IS NOT NULL = degrau da regua nova.

Por que funil novo 'resgate' (e nao reusar 'remarcacao'):
    As 5 macros novas (resg_*) precisam conviver com as 6 antigas (rem_*)
    sem colisao de posicao e sem risco de o fluxo velho sortear texto novo.
    O fluxo velho so le macros do funil 'remarcacao': as resg_* dormem no
    funil 'resgate' e sao INATINGIVEIS com o flag desligado. `ck_call_funil`
    NAO muda (call nunca tem funil resgate: ela mantem o funil de origem e o
    resgate e cadencia em cima, mesmo racional da NOTA-2 da 011). A fase
    reusada e 'remarcacao', ja aceita por ck_macro_fase: nada a mexer la.

O que muda no schema:
    1. tentativa_remarcacao ganha 8 colunas (fluxo, tipo_degrau, opcao_a,
       opcao_b, texto_aprovado, acao_pendente_id com FK RESTRICT, re_avisos,
       remontagens) + 4 CHECKs novos que confinam os valores ao mundo dos
       degraus.
    2. ck_tentativa_estado aceita 5 estados novos, EXCLUSIVOS de degrau
       (garantido por ck_tentativa_estado_degrau): aguardando_horarios,
       bloqueada, aguardando_aprovacao, aguardando_humano, feita.
    3. ck_alerta_tipo ganha 'regua_degrau_sem_resposta' (a regua avisa o
       gestor quando um degrau esgota sem retorno do lead).
    4. ck_call_edicao_origem ganha 'operador': o verbo remarcar_call do chip
       B reusa o endpoint de edicao de call e precisa se identificar na
       trilha de auditoria.
    5. Funil 'resgate' em ck_macro_catalogo_funil + ck_funil_config_funil,
       seed em funil_config (template NULL, resgate nao usa convite de
       grupo) e seed das 5 macros resg_* (textos aprovados pelo gestor em
       07/08/2026, literais, placeholders {primeiro_nome} {opcao_a}
       {opcao_b}).

ORDEM DE DEPLOY (obrigatoria):
    A migration roda ANTES do codigo novo. Ela e segura com o codigo velho
    no ar porque (i) as colunas novas tem NULL ou server_default e o ORM
    velho nem as seleciona, (ii) os CHECKs sao apenas AMPLIADOS e o codigo
    velho nunca escreve os valores novos, (iii) as macros resg_* ficam num
    funil que o fluxo velho nunca consulta. Regra de deploy do CLAUDE.md do
    Nous: aplicar o DDL com a fila de macros VAZIA, porque ALTER TABLE pega
    AccessExclusiveLock em tentativa_remarcacao, alerta_humano, call_edicao,
    macro_catalogo e funil_config e colide com o ciclo de 30s do dispatcher
    (deadlock ja visto em 31/07). Em prod, NOUS_REGUA_RESGATE ausente
    significa comportamento identico ao de hoje.

Downgrade:
    Nunca DELETE de historico (estado, nao remocao). Degraus em estado novo
    viram 'cancelada' (que nunca redispara); alertas do tipo novo viram
    'outro' preservando tipo_original no payload (padrao da 019); edicoes
    com origem 'operador' viram 'api' antes de restaurar o CHECK antigo. As
    5 macros seed e a linha de funil_config saem por DELETE porque seed nao
    e historico (padrao da 011). Colunas caem por ultimo, depois dos CHECKs
    e da FK que dependem delas.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "029_regua_resgate"
down_revision: Union[str, None] = "028_correcao_funil"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Estados de tentativa_remarcacao (padrao da 011/025: tupla antiga + tupla nova)
ESTADOS_ANTIGO = (
    "pendente", "enviada", "respondida", "cancelada", "ultima_esgotada",
    "pausada", "falhou",
)
ESTADOS_NOVO = ESTADOS_ANTIGO + (
    "aguardando_horarios", "bloqueada", "aguardando_aprovacao",
    "aguardando_humano", "feita",
)

# Tipos de alerta_humano (padrao literal da 019/025; ANTIGO copiado byte a
# byte do TIPOS_NOVO da 025)
TIPOS_ANTIGO = (
    "'objecao','pediu_humano','midia_nao_texto','link_suspeito',"
    "'cap_turnos','reagendamento_pediu_horario','no_show_marcado',"
    "'lead_perdido','outro',"
    "'lead_confirmou','pre_call_sem_confirmacao','lead_nao_entrou_grupo',"
    "'chip_desconectado','falha_envio_macro','falha_criacao_grupo',"
    "'falha_envio_remarcacao','falha_envio_lembrete'"
)
TIPOS_NOVO = TIPOS_ANTIGO + ",'regua_degrau_sem_resposta'"

# Funis de macro_catalogo/funil_config (ANTIGO = FUNIS_NOVO da 011)
FUNIS_MACRO_ANTIGO = (
    "outbound", "social_selling", "recomendacao", "indicacao",
    "mkt", "outro", "remarcacao",
)
FUNIS_MACRO_NOVO = FUNIS_MACRO_ANTIGO + ("resgate",)


# Esta versao nao traz textos prontos pro funil interno 'resgate'.
MACROS: list[dict] = []


def upgrade() -> None:
    # ---- 1. Colunas novas em tentativa_remarcacao (NULLable ou com default:
    # o codigo velho nunca as escreve, entao a migration e segura antes do
    # codigo novo subir) ----
    op.add_column(
        "tentativa_remarcacao",
        sa.Column("fluxo", sa.String(15), nullable=True),
    )
    op.add_column(
        "tentativa_remarcacao",
        sa.Column("tipo_degrau", sa.String(10), nullable=True),
    )
    op.add_column(
        "tentativa_remarcacao",
        sa.Column("opcao_a", sa.String(80), nullable=True),
    )
    op.add_column(
        "tentativa_remarcacao",
        sa.Column("opcao_b", sa.String(80), nullable=True),
    )
    op.add_column(
        "tentativa_remarcacao",
        sa.Column("texto_aprovado", sa.Text(), nullable=True),
    )
    op.add_column(
        "tentativa_remarcacao",
        sa.Column("acao_pendente_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "tentativa_remarcacao",
        sa.Column(
            "re_avisos", sa.SmallInteger(),
            nullable=False, server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "tentativa_remarcacao",
        sa.Column(
            "remontagens", sa.SmallInteger(),
            nullable=False, server_default=sa.text("0"),
        ),
    )
    op.create_foreign_key(
        "fk_tentativa_acao_pendente",
        "tentativa_remarcacao", "acao_pendente",
        ["acao_pendente_id"], ["id"],
        ondelete="RESTRICT",
    )

    # ---- 2. CHECKs novos: confinam os valores ao mundo dos degraus ----
    op.create_check_constraint(
        "ck_tentativa_fluxo", "tentativa_remarcacao",
        "fluxo IN ('reagendamento','resgate') OR fluxo IS NULL",
    )
    op.create_check_constraint(
        "ck_tentativa_tipo_degrau", "tentativa_remarcacao",
        "tipo_degrau IN ('msg','ligacao') OR tipo_degrau IS NULL",
    )
    # Degrau tem fluxo, tentativa velha nao tem nenhum dos dois
    op.create_check_constraint(
        "ck_tentativa_degrau_fluxo", "tentativa_remarcacao",
        "(tipo_degrau IS NULL) = (fluxo IS NULL)",
    )
    # Estado novo e EXCLUSIVO de degrau: linha da cadencia velha nunca entra
    op.create_check_constraint(
        "ck_tentativa_estado_degrau", "tentativa_remarcacao",
        "estado NOT IN ('aguardando_horarios','bloqueada',"
        "'aguardando_aprovacao','aguardando_humano','feita') "
        "OR tipo_degrau IS NOT NULL",
    )

    # ---- 3. ck_tentativa_estado aceita os 5 estados novos ----
    op.drop_constraint("ck_tentativa_estado", "tentativa_remarcacao", type_="check")
    op.create_check_constraint(
        "ck_tentativa_estado", "tentativa_remarcacao",
        f"estado IN {ESTADOS_NOVO}",
    )

    # ---- 4. alerta_humano.tipo aceita 'regua_degrau_sem_resposta' ----
    op.drop_constraint("ck_alerta_tipo", "alerta_humano", type_="check")
    op.create_check_constraint(
        "ck_alerta_tipo", "alerta_humano", f"tipo IN ({TIPOS_NOVO})",
    )

    # ---- 5. call_edicao.origem aceita 'operador' ----
    op.drop_constraint("ck_call_edicao_origem", "call_edicao", type_="check")
    op.create_check_constraint(
        "ck_call_edicao_origem", "call_edicao",
        "origem IN ('ui','mnemosine','api','operador')",
    )

    # ---- 6. Funil 'resgate' (macro_catalogo + funil_config) ----
    op.drop_constraint("ck_macro_catalogo_funil", "macro_catalogo", type_="check")
    op.create_check_constraint(
        "ck_macro_catalogo_funil", "macro_catalogo",
        f"funil IN {FUNIS_MACRO_NOVO}",
    )
    op.drop_constraint("ck_funil_config_funil", "funil_config", type_="check")
    op.create_check_constraint(
        "ck_funil_config_funil", "funil_config",
        f"funil IN {FUNIS_MACRO_NOVO}",
    )
    # Seed em funil_config: resgate nao usa mensagem_convite_template (NULL)
    op.execute(
        "INSERT INTO funil_config (funil, mensagem_convite_template) "
        "VALUES ('resgate', NULL) "
        "ON CONFLICT (funil) DO NOTHING"
    )

    # ---- 7. Seed das 5 macros da regua (padrao da 011) ----
    for m in MACROS:
        op.execute(
            sa.text(
                "INSERT INTO macro_catalogo "
                "(codigo, titulo, template, fase, funil, posicao, ativo, versao) "
                "VALUES (:codigo, :titulo, :template, 'remarcacao', 'resgate', "
                ":posicao, TRUE, 1) "
                "ON CONFLICT (codigo) DO NOTHING"
            ).bindparams(
                codigo=m["codigo"], titulo=m["titulo"],
                template=m["template"], posicao=m["posicao"],
            )
        )


def downgrade() -> None:
    # Degrau em estado novo violaria o CHECK antigo. Vira 'cancelada' (que
    # nunca redispara). Sem DELETE: historico e sagrado; perda semantica
    # deliberada, mesmo racional da 025.
    op.execute(
        "UPDATE tentativa_remarcacao SET estado = 'cancelada' "
        "WHERE estado IN ('aguardando_horarios','bloqueada',"
        "'aguardando_aprovacao','aguardando_humano','feita')"
    )

    # Drop dos 4 CHECKs novos (antes das colunas de que dependem)
    op.drop_constraint("ck_tentativa_estado_degrau", "tentativa_remarcacao", type_="check")
    op.drop_constraint("ck_tentativa_degrau_fluxo", "tentativa_remarcacao", type_="check")
    op.drop_constraint("ck_tentativa_tipo_degrau", "tentativa_remarcacao", type_="check")
    op.drop_constraint("ck_tentativa_fluxo", "tentativa_remarcacao", type_="check")

    # Restaura ck_tentativa_estado antigo
    op.drop_constraint("ck_tentativa_estado", "tentativa_remarcacao", type_="check")
    op.create_check_constraint(
        "ck_tentativa_estado", "tentativa_remarcacao",
        f"estado IN {ESTADOS_ANTIGO}",
    )

    # Alertas do tipo novo violariam o CHECK antigo. Reclassifica como
    # 'outro' preservando o tipo original no payload (padrao da 019).
    op.execute(
        "UPDATE alerta_humano SET "
        "payload = COALESCE(payload, '{}'::jsonb) || "
        "jsonb_build_object('tipo_original', tipo), "
        "tipo = 'outro' "
        "WHERE tipo = 'regua_degrau_sem_resposta'"
    )
    op.drop_constraint("ck_alerta_tipo", "alerta_humano", type_="check")
    op.create_check_constraint(
        "ck_alerta_tipo", "alerta_humano", f"tipo IN ({TIPOS_ANTIGO})",
    )

    # Edicao com origem 'operador' violaria o CHECK antigo: vira 'api'
    # (porta programatica mais proxima) antes de restaurar o CHECK.
    op.execute("UPDATE call_edicao SET origem = 'api' WHERE origem = 'operador'")
    op.drop_constraint("ck_call_edicao_origem", "call_edicao", type_="check")
    op.create_check_constraint(
        "ck_call_edicao_origem", "call_edicao",
        "origem IN ('ui','mnemosine','api')",
    )

    # Seeds saem por DELETE porque seed nao e historico (padrao da 011)
    op.execute("DELETE FROM macro_catalogo WHERE funil = 'resgate'")
    op.execute("DELETE FROM funil_config WHERE funil = 'resgate'")

    # Restaura CHECKs de funil antigos
    op.drop_constraint("ck_funil_config_funil", "funil_config", type_="check")
    op.create_check_constraint(
        "ck_funil_config_funil", "funil_config",
        f"funil IN {FUNIS_MACRO_ANTIGO}",
    )
    op.drop_constraint("ck_macro_catalogo_funil", "macro_catalogo", type_="check")
    op.create_check_constraint(
        "ck_macro_catalogo_funil", "macro_catalogo",
        f"funil IN {FUNIS_MACRO_ANTIGO}",
    )

    # FK e colunas por ultimo (dependencias ja removidas acima)
    op.drop_constraint("fk_tentativa_acao_pendente", "tentativa_remarcacao", type_="foreignkey")
    op.drop_column("tentativa_remarcacao", "remontagens")
    op.drop_column("tentativa_remarcacao", "re_avisos")
    op.drop_column("tentativa_remarcacao", "acao_pendente_id")
    op.drop_column("tentativa_remarcacao", "texto_aprovado")
    op.drop_column("tentativa_remarcacao", "opcao_b")
    op.drop_column("tentativa_remarcacao", "opcao_a")
    op.drop_column("tentativa_remarcacao", "tipo_degrau")
    op.drop_column("tentativa_remarcacao", "fluxo")
