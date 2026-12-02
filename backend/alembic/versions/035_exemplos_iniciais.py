"""Macros e convites de exemplo pra instalacao nova

Revision ID: 035_exemplos_iniciais
Revises: 034_funis_dinamicos
Create Date: 2026-12-02

Motivacao:
    Uma instalacao nova nascia com os funis vazios: sem convite (o que bloqueia
    o cadastro de call) e sem nenhuma macro. Esta revisao deixa um ponto de
    partida em cada funil: a mensagem de convite e 8 macros de exemplo.

O que muda:
    So preenche o que esta VAZIO. Funil que ja tem convite ou ja tem macro
    ativa nao e tocado. Os textos sao exemplos genericos: troque pelos seus na
    tela de Macros antes de usar com lead real. Onde aparece
    "[insira aqui o link ...]" e pra colar o seu proprio link.

Ordem de deploy:
    So INSERT e UPDATE de linha vazia. Rodar com a fila vazia (regra da casa).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "035_exemplos_iniciais"
down_revision: Union[str, None] = "034_funis_dinamicos"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FUNIS = ("outbound", "social_selling", "recomendacao", "indicacao", "mkt", "outro")
TEXTO_LIVRE = {"mkt": "Tráfego pago", "outro": "Outro"}

CONVITE = (
    "Olá {nome}, tudo bem? Criei um grupo pra gente alinhar tudo antes da nossa "
    "reunião de {data_call} às {hora_call}. Entra por este link: {link_convite}\n\n"
    "Qualquer dúvida, estou à disposição."
)

# (posicao, titulo, fase, texto). As posicoes 1 a 8 seguem a regra de horarios
# do sistema (services/regra_cadencia.py): 1 na entrada do grupo, 2 e 3 no
# aquecimento e na vespera, 4 a 8 no dia da call.
MACROS = [
    (1, "Macro 1 - Boas-vindas no grupo", "aquecimento",
     "🌟 *Bem-vindo ao grupo da sua reunião!* 🌟\n\n"
     "Este grupo é o nosso ponto de contato pra tudo sobre a reunião. Aqui você "
     "vai encontrar:\n\n"
     "- *Lembretes importantes* sobre data e horário.\n"
     "- *Materiais* pra você chegar preparado.\n"
     "- *Suporte* pra qualquer dúvida.\n\n"
     "Sua reunião está agendada para o *dia {data_call}* às *{hora_call}*.\n\n"
     "Acompanhe nosso trabalho: [insira aqui o link do seu Instagram ou site]"),
    (2, "Macro 2 - Prova social", "aquecimento",
     "Olá {nome_lead}, tudo bem? 😊\n\n"
     "Pra você ter uma ideia do que dá pra alcançar, separei alguns resultados "
     "de clientes que passaram pelo nosso trabalho:\n\n"
     "[insira aqui o link do seu material de casos e resultados]"),
    (3, "Macro 3 - Material pré-reunião", "vespera",
     "Olá {nome_lead}, tudo bem? 🌟\n\n"
     "Passando pra lembrar que a nossa reunião é no *dia {data_call}* às "
     "*{hora_call}*.\n\n"
     "Pra você aproveitar ao máximo, este material explica como vai funcionar e "
     "o que vale ter em mãos:\n\n"
     "[insira aqui o link do seu material de pré-vendas]"),
    (4, "Macro 4 - Dia da reunião", "dia_call",
     "Bom dia, {nome_lead}, tudo bem? 🌞\n\n"
     "Hoje é o dia da sua reunião, estamos te aguardando às *{hora_call}*.\n\n"
     "Já deixamos tudo preparado com base no que você nos contou. Como está a "
     "expectativa?"),
    (5, "Macro 5 - 1h antes", "dia_call",
     "Olá {nome_lead}! Falta só 1 hora pra nossa reunião ⏳\n\n"
     "Separei algumas boas práticas pra você aproveitar melhor o nosso tempo:\n\n"
     "[insira aqui o link do seu material de boas práticas]\n\n"
     "Em breve mando o link da reunião por aqui."),
    (6, "Macro 6 - 30min antes", "dia_call",
     "{nome_lead}, aqui está o link da nossa reunião de hoje às *{hora_call}* 👇\n\n"
     "{link_call}\n\n"
     "Qualquer dificuldade pra entrar, me chama aqui 👍"),
    (7, "Macro 7 - 10min antes", "dia_call",
     "{nome_lead}, faltam só 10 minutinhos pra nossa reunião! ⏰\n\n"
     "Já separa um lugar tranquilo, com fone e boa conexão. Daqui a pouco mando "
     "o link de novo por aqui 👍"),
    (8, "Macro 8 - Link na hora", "dia_call",
     "Chegou a hora, {nome_lead}! 🚀\n\n"
     "A sala já está aberta, é só clicar no link 👇\n\n"
     "{link_call}\n\n"
     "Qualquer dificuldade pra entrar, me chama aqui!"),
]


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE funil_config SET mensagem_convite_template = :t "
            "WHERE funil = ANY(:funis) "
            "AND (mensagem_convite_template IS NULL OR btrim(mensagem_convite_template) = '')"
        ),
        {"t": CONVITE, "funis": list(FUNIS)},
    )
    for funil in FUNIS:
        tem = conn.execute(
            sa.text("SELECT 1 FROM macro_catalogo WHERE funil = :f AND ativo LIMIT 1"),
            {"f": funil},
        ).first()
        if tem:
            continue
        for posicao, titulo, fase, texto in MACROS:
            conn.execute(
                sa.text(
                    "INSERT INTO macro_catalogo "
                    "(codigo, titulo, template, fase, funil, funil_texto_livre, posicao, ativo, versao) "
                    "VALUES (:codigo, :titulo, :template, :fase, :funil, :livre, :posicao, TRUE, 1) "
                    "ON CONFLICT (codigo) DO NOTHING"
                ),
                {
                    "codigo": f"ex-{funil}-{posicao}"[:40], "titulo": titulo,
                    "template": texto, "fase": fase, "funil": funil,
                    "livre": TEXTO_LIVRE.get(funil), "posicao": posicao,
                },
            )


def downgrade() -> None:
    # So sai macro de exemplo que ninguem usou (historico e sagrado).
    op.execute(
        "DELETE FROM macro_catalogo m WHERE m.codigo LIKE 'ex-%' "
        "AND NOT EXISTS (SELECT 1 FROM call_macro_selecionada s WHERE s.macro_catalogo_id = m.id) "
        "AND NOT EXISTS (SELECT 1 FROM macro_agendada a WHERE a.macro_catalogo_id = m.id)"
    )
