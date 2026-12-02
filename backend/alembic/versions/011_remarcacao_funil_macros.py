"""Funil remarcacao + seed das 6 macros de cadencia pos no-show (Fatia 6b.3.a)

Revision ID: 011_remarcacao_funil_macros
Revises: 010_alerta_notificado_em
Create Date: 2026-05-19

Motivacao:
    gestor definiu a cadencia oficial de reagendamento (link Notion compartilhado
    em 2026-05-19). Sao 7 dias de tentativas, com 2 ligacoes + 1 mensagem por dia.

    O Nous so opera por texto, entao das 7 mensagens originais (D1..D7), descartamos
    a D2 (figurinha de reengajamento) por nao termos suporte a midia. Resultado.
    6 mensagens, uma por dia.

    Tratamento como FUNIL adicional:
    Reusamos toda a infra de macro_catalogo (CRUD em /api/macros, edicao via UI).
    gestor pode adicionar/remover/editar mensagens da remarcacao igual edita
    qualquer outro funil. Isso ja foi alinhado em conversa.

    Constraints alteradas:
    - macro_catalogo.funil aceita 'remarcacao' (eram 6 valores, vira 7)
    - macro_catalogo.fase aceita 'remarcacao' (eram 5 valores, vira 6)
    - tentativa_remarcacao.estado aceita 'pausada' (eram 5, vira 6)
      Razao da 'pausada'. Quando lead responde no meio da cadencia, as tentativas
      pendentes futuras viram 'pausada' (nao 'cancelada' — pode retomar se ele
      sumir de novo por 48h).

    Seed das 6 macros com posicao 1..6, fase=remarcacao, funil=remarcacao.
    Placeholders padrao do projeto. {nome_lead}.
    NAO usa {data_call}/{hora_call} porque a call original ja passou e a nova
    data ainda nao foi acordada.

    NOTA. tabela funil_config tem CHECK (funil IN {FUNIS}) que tambem precisa
    aceitar 'remarcacao' por causa do schema. Adicionamos seed com template NULL
    (remarcacao nao usa convite de grupo — call ja tem grupo).

    NOTA-2. call.funil tem CHECK proprio que NAO precisamos mexer. Uma Call
    nunca tem funil='remarcacao' — ela tem o funil original e a remarcacao e
    um estado/cadencia em cima.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "011_remarcacao_funil_macros"
down_revision: Union[str, None] = "010_alerta_notificado_em"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


FUNIS_NOVO = (
    "outbound", "social_selling", "recomendacao", "indicacao",
    "mkt", "outro", "remarcacao",
)
FUNIS_ANTIGO = (
    "outbound", "social_selling", "recomendacao", "indicacao", "mkt", "outro",
)
FASES_NOVO = ("aquecimento", "vespera", "dia_call", "anti_no_show", "pos_call", "remarcacao")
FASES_ANTIGO = ("aquecimento", "vespera", "dia_call", "anti_no_show", "pos_call")
TENTATIVA_ESTADOS_NOVO = (
    "pendente", "enviada", "respondida", "cancelada", "ultima_esgotada", "pausada",
)
TENTATIVA_ESTADOS_ANTIGO = (
    "pendente", "enviada", "respondida", "cancelada", "ultima_esgotada",
)


# Textos de EXEMPLO da cadencia de remarcacao (quando o lead nao comparece).
# Sao so um ponto de partida: troque pelos seus antes de usar com lead real.
MACROS = [
    {
        "codigo": "rem_d1_reativacao",
        "titulo": "D1. Primeira mensagem",
        "posicao": 1,
        "template": (
            "{nome_lead}, tínhamos a nossa reunião marcada hoje e ficamos te "
            "aguardando no horário combinado.\n\nAconteceu algum imprevisto?"
        ),
    },
    {
        "codigo": "rem_d2_valor",
        "titulo": "D2. Segunda mensagem",
        "posicao": 2,
        "template": "{nome_lead}, conseguiu ver minha mensagem? Posso te ajudar a remarcar.",
    },
    {
        "codigo": "rem_d3_autoridade",
        "titulo": "D3. Terceira mensagem",
        "posicao": 3,
        "template": "{nome_lead}, ainda faz sentido a gente conversar?",
    },
    {
        "codigo": "rem_d4_pressao",
        "titulo": "D4. Quarta mensagem",
        "posicao": 4,
        "template": "Tentei falar com você hoje. Qual o melhor horário pra te chamar?",
    },
    {
        "codigo": "rem_d5_urgencia",
        "titulo": "D5. Quinta mensagem",
        "posicao": 5,
        "template": (
            "Tenho alguns horários livres esta semana pra remarcar. Se quiser, "
            "me responde aqui que eu vejo um encaixe."
        ),
    },
    {
        "codigo": "rem_d6_encerramento",
        "titulo": "D6. Encerramento",
        "posicao": 6,
        "template": (
            "{nome_lead}, como não tive retorno, vou encerrar o atendimento por "
            "aqui. Se quiser retomar, é só me responder."
        ),
    },
]


def upgrade() -> None:
    # ---- macro_catalogo.funil aceita 'remarcacao' ----
    op.drop_constraint("ck_macro_catalogo_funil", "macro_catalogo", type_="check")
    op.create_check_constraint(
        "ck_macro_catalogo_funil", "macro_catalogo",
        f"funil IN {FUNIS_NOVO}",
    )

    # ---- macro_catalogo.fase aceita 'remarcacao' ----
    op.drop_constraint("ck_macro_fase", "macro_catalogo", type_="check")
    op.create_check_constraint(
        "ck_macro_fase", "macro_catalogo",
        f"fase IN {FASES_NOVO}",
    )

    # ---- funil_config.funil aceita 'remarcacao' (mesma constraint na outra tabela) ----
    op.drop_constraint("ck_funil_config_funil", "funil_config", type_="check")
    op.create_check_constraint(
        "ck_funil_config_funil", "funil_config",
        f"funil IN {FUNIS_NOVO}",
    )
    # Seed em funil_config — remarcacao nao usa mensagem_convite_template (NULL)
    op.execute(
        "INSERT INTO funil_config (funil, mensagem_convite_template) "
        "VALUES ('remarcacao', NULL) "
        "ON CONFLICT (funil) DO NOTHING"
    )

    # ---- tentativa_remarcacao.estado aceita 'pausada' ----
    op.drop_constraint("ck_tentativa_estado", "tentativa_remarcacao", type_="check")
    op.create_check_constraint(
        "ck_tentativa_estado", "tentativa_remarcacao",
        f"estado IN {TENTATIVA_ESTADOS_NOVO}",
    )

    # ---- Seed das 6 macros ----
    for m in MACROS:
        op.execute(
            sa.text(
                "INSERT INTO macro_catalogo "
                "(codigo, titulo, template, fase, funil, posicao, ativo, versao) "
                "VALUES (:codigo, :titulo, :template, 'remarcacao', 'remarcacao', "
                ":posicao, TRUE, 1) "
                "ON CONFLICT (codigo) DO NOTHING"
            ).bindparams(
                codigo=m["codigo"], titulo=m["titulo"],
                template=m["template"], posicao=m["posicao"],
            )
        )


def downgrade() -> None:
    # Remove macros seed
    op.execute(
        "DELETE FROM macro_catalogo WHERE codigo IN ("
        + ", ".join(f"'{m['codigo']}'" for m in MACROS) + ")"
    )

    # Remove seed do funil_config
    op.execute("DELETE FROM funil_config WHERE funil = 'remarcacao'")

    # Restaura CHECKs antigos
    op.drop_constraint("ck_tentativa_estado", "tentativa_remarcacao", type_="check")
    op.create_check_constraint(
        "ck_tentativa_estado", "tentativa_remarcacao",
        f"estado IN {TENTATIVA_ESTADOS_ANTIGO}",
    )
    op.drop_constraint("ck_funil_config_funil", "funil_config", type_="check")
    op.create_check_constraint(
        "ck_funil_config_funil", "funil_config",
        f"funil IN {FUNIS_ANTIGO}",
    )
    op.drop_constraint("ck_macro_fase", "macro_catalogo", type_="check")
    op.create_check_constraint(
        "ck_macro_fase", "macro_catalogo",
        f"fase IN {FASES_ANTIGO}",
    )
    op.drop_constraint("ck_macro_catalogo_funil", "macro_catalogo", type_="check")
    op.create_check_constraint(
        "ck_macro_catalogo_funil", "macro_catalogo",
        f"funil IN {FUNIS_ANTIGO}",
    )
