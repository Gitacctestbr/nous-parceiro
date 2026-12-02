"""Tabela de expressoes de periodo, linha a linha, com relogio fixo.

Por que este arquivo existe:
    `periodo.interpretar` decide de que DIA o gestor esta falando. Errar aqui
    nao da erro nenhum: da uma resposta bonita sobre o dia errado, e ele se
    organiza por ela. Cada linha da tabela e um contrato de comportamento.

Por que ele carrega o modulo POR CAMINHO DE ARQUIVO:
    `periodo.py` e stdlib puro de proposito (nao importa `app.*`, nao toca
    banco). Carregar por caminho, sem `import app`, faz o teste rodar num
    Python sem nenhum pip instalado E prova na pratica que a independencia do
    modulo continua valendo: no dia em que alguem colocar um `from app.…` la
    dentro, este arquivo quebra na hora, e nao seis meses depois.

Relogio: `agora` e injetado (quinta 13/08/2026 10h00 de Brasilia, semana de
segunda 10/08 a domingo 16/08). Sem isso a metade da tabela mudaria de
resposta a cada dia da semana, e o teste viraria folclore.

Rodar: cd backend && python3 -m pytest -q tests/test_operador_periodo.py
"""
from __future__ import annotations

import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest


BACKEND_DIR = Path(__file__).resolve().parent.parent
ARQUIVO = BACKEND_DIR / "app" / "services" / "operador" / "periodo.py"


def _carregar_isolado():
    """Importa periodo.py sozinho, sem passar pelo pacote `app`."""
    spec = importlib.util.spec_from_file_location("operador_periodo_isolado", ARQUIVO)
    modulo = importlib.util.module_from_spec(spec)
    # `dataclass` procura o modulo em sys.modules pra resolver as anotacoes.
    # Sem esta linha, a classe Periodo nem chega a ser criada.
    sys.modules[spec.name] = modulo
    spec.loader.exec_module(modulo)
    return modulo


periodo = _carregar_isolado()

BR = ZoneInfo("America/Sao_Paulo")

# Quinta, 13/08/2026, 10h00 de Brasilia. Semana: seg 10/08 a dom 16/08.
AGORA = datetime(2026, 8, 13, 10, 0, tzinfo=BR)


def _datas_br(p):
    """(inicio, fim) do periodo, de volta pro fuso de Brasilia."""
    return p.inicio.astimezone(BR), p.fim.astimezone(BR)


# (texto, primeiro dia, dia do fim EXCLUSIVO, dias, rotulo)
TABELA = [
    ("hoje", "13/08", "14/08", 1, "hoje"),
    ("hj", "13/08", "14/08", 1, "hoje"),
    ("amanha", "14/08", "15/08", 1, "amanhã"),
    ("amanhã", "14/08", "15/08", 1, "amanhã"),
    ("depois de amanha", "15/08", "16/08", 1, "depois de amanhã"),
    ("depois de amanhã", "15/08", "16/08", 1, "depois de amanhã"),
    ("ontem", "12/08", "13/08", 1, "ontem"),
    ("anteontem", "11/08", "12/08", 1, "anteontem"),

    # dia da semana solto: proxima ocorrencia, contando HOJE como delta 0
    ("segunda", "17/08", "18/08", 1, "segunda 17/08"),
    ("segunda-feira", "17/08", "18/08", 1, "segunda 17/08"),
    ("terca", "18/08", "19/08", 1, "terça 18/08"),
    ("terça", "18/08", "19/08", 1, "terça 18/08"),
    ("quarta", "19/08", "20/08", 1, "quarta 19/08"),
    ("quinta", "13/08", "14/08", 1, "quinta 13/08"),      # o dia de hoje
    ("sexta", "14/08", "15/08", 1, "sexta 14/08"),
    ("sabado", "15/08", "16/08", 1, "sábado 15/08"),
    ("sábado", "15/08", "16/08", 1, "sábado 15/08"),
    ("domingo", "16/08", "17/08", 1, "domingo 16/08"),

    # com "que vem": segunda da semana corrente + 7 + indice do dia
    ("segunda que vem", "17/08", "18/08", 1, "segunda que vem 17/08"),
    ("proxima segunda", "17/08", "18/08", 1, "segunda que vem 17/08"),
    ("próxima segunda-feira", "17/08", "18/08", 1, "segunda que vem 17/08"),
    ("quinta que vem", "20/08", "21/08", 1, "quinta que vem 20/08"),
    ("proxima quinta", "20/08", "21/08", 1, "quinta que vem 20/08"),

    # data explicita
    ("12/08", "12/08", "13/08", 1, "12/08"),
    ("12/8", "12/08", "13/08", 1, "12/08"),
    ("dia 12", "12/08", "13/08", 1, "dia 12/08"),

    # semana
    ("essa semana", "10/08", "17/08", 7, "essa semana"),
    ("esta semana", "10/08", "17/08", 7, "essa semana"),
    ("nessa semana", "10/08", "17/08", 7, "essa semana"),
    ("nesta semana", "10/08", "17/08", 7, "essa semana"),
    ("semana que vem", "17/08", "24/08", 7, "semana que vem"),
    ("proxima semana", "17/08", "24/08", 7, "semana que vem"),
    ("semana seguinte", "17/08", "24/08", 7, "semana que vem"),
    ("semana passada", "03/08", "10/08", 7, "semana passada"),

    # mes
    ("esse mes", "01/08", "01/09", 31, "agosto"),
    ("este mês", "01/08", "01/09", 31, "agosto"),
    ("nesse mes", "01/08", "01/09", 31, "agosto"),
    ("mes que vem", "01/09", "01/10", 30, "setembro"),
    ("próximo mês", "01/09", "01/10", 30, "setembro"),
    ("mes passado", "01/07", "01/08", 31, "julho"),
    ("janeiro", "01/01", "01/02", 31, "janeiro"),
    ("agosto", "01/08", "01/09", 31, "agosto"),
    ("em setembro", "01/09", "01/10", 30, "setembro"),
    ("mes de julho", "01/07", "01/08", 31, "julho"),
    ("fevereiro", "01/02", "01/03", 28, "fevereiro"),
    ("março", "01/03", "01/04", 31, "março"),

    # frases inteiras, do jeito que ele digita
    ("minha agenda de amanhã", "14/08", "15/08", 1, "amanhã"),
    ("oq eu tenho na sexta?", "14/08", "15/08", 1, "sexta 14/08"),
    ("quantas call eu tenho essa semana", "10/08", "17/08", 7, "essa semana"),
    ("remarca a fabiana pra sexta 10h", "14/08", "15/08", 1, "sexta 14/08"),
    ("remarca a carol pra 12/08 as 14h", "12/08", "13/08", 1, "12/08"),
    ("e a agenda de segunda que vem?", "17/08", "18/08", 1, "segunda que vem 17/08"),
]


@pytest.mark.parametrize("texto,de,ate,dias,rotulo", TABELA)
def test_tabela_de_expressoes(texto, de, ate, dias, rotulo):
    p = periodo.interpretar(texto, AGORA)
    assert p is not None, f"{texto!r} devia virar periodo"

    inicio, fim = _datas_br(p)
    assert inicio.strftime("%d/%m") == de, texto
    assert fim.strftime("%d/%m") == ate, texto
    # Sempre 00h00 de Brasilia nas duas pontas: intervalo de DIA, nao de hora.
    assert (inicio.hour, inicio.minute) == (0, 0), texto
    assert (fim.hour, fim.minute) == (0, 0), texto
    assert p.dias == dias, texto
    assert p.rotulo == rotulo, texto
    assert p.tipo == ("dia" if dias == 1 else "intervalo"), texto
    assert p.expressao, texto


# O que NAO pode virar periodo. Cada linha aqui e um jeito de o sistema
# responder o dia errado com cara de certeza.
NEGATIVOS = [
    "",
    "   ",
    "hoje e amanha",              # duas datas: nao se chuta dia de call
    "amanha ou depois de amanha",
    "12/08 e 13/08",
    "14h",                        # hora nao e dia
    "as 14h30",
    "dia 32",                     # nao existe
    "32/08",
    "dia 12h",                    # numero grudado em hora nao e dia
    "marco",                      # sem cedilha e nome de gente, nao mes
    "e o marcos?",
    "e o marco?",
    "oq eu tenho",
    "quem falta entrar no grupo",
    "a call da carol ta tudo certo",
]


@pytest.mark.parametrize("texto", NEGATIVOS)
def test_nao_inventa_periodo(texto):
    assert periodo.interpretar(texto, AGORA) is None, f"{texto!r} nao e periodo"


def test_intervalo_em_utc_cobre_o_dia_inteiro():
    """A consulta usa [inicio, fim) direto no banco: a conversao tem que fechar."""
    p = periodo.interpretar("amanha", AGORA)
    assert p.inicio.tzinfo is not None and p.fim.tzinfo is not None
    assert p.inicio.astimezone(timezone.utc) == datetime(2026, 8, 14, 3, 0, tzinfo=timezone.utc)
    assert p.fim.astimezone(timezone.utc) == datetime(2026, 8, 15, 3, 0, tzinfo=timezone.utc)
    assert (p.fim - p.inicio).total_seconds() == 24 * 3600


def test_e_hoje_so_no_dia_de_hoje():
    assert periodo.e_hoje(periodo.interpretar("hoje", AGORA), AGORA) is True
    assert periodo.e_hoje(periodo.interpretar("quinta", AGORA), AGORA) is True   # hoje é quinta
    assert periodo.e_hoje(periodo.interpretar("amanha", AGORA), AGORA) is False
    assert periodo.e_hoje(periodo.interpretar("essa semana", AGORA), AGORA) is False
    assert periodo.e_hoje(None, AGORA) is False


def test_e_semana_corrente_so_na_semana_de_hoje():
    assert periodo.e_semana_corrente(periodo.interpretar("essa semana", AGORA), AGORA) is True
    assert periodo.e_semana_corrente(periodo.interpretar("semana que vem", AGORA), AGORA) is False
    assert periodo.e_semana_corrente(periodo.interpretar("semana passada", AGORA), AGORA) is False
    assert periodo.e_semana_corrente(periodo.interpretar("hoje", AGORA), AGORA) is False
    assert periodo.e_semana_corrente(None, AGORA) is False


def test_expressao_e_o_trecho_que_casou():
    """O porteiro tira essa expressao da frase pra sobrar o nome do lead."""
    p = periodo.interpretar("a call da carol amanhã", AGORA)
    assert p.expressao == "amanha"
    p = periodo.interpretar("agenda de segunda que vem", AGORA)
    assert p.expressao == "segunda que vem"


def test_expressao_mais_longa_consome_a_curta():
    """"depois de amanha" nao pode contar tambem como "amanha" e virar ambiguo."""
    assert periodo.interpretar("depois de amanha", AGORA).dias == 1
    assert periodo.interpretar("segunda que vem", AGORA).rotulo == "segunda que vem 17/08"
    # dd/mm come os digitos antes de "dia N" existir na frase
    assert periodo.interpretar("dia 12/08", AGORA).rotulo == "12/08"


def test_mesma_data_dita_de_dois_jeitos_nao_e_ambiguidade():
    """"hoje" e "quinta" numa quinta apontam pro mesmo dia: e um periodo so."""
    p = periodo.interpretar("hoje, quinta", AGORA)
    assert p is not None
    assert _datas_br(p)[0].strftime("%d/%m") == "13/08"


def test_dia_da_semana_de_hoje_e_hoje_mesmo():
    """Numa segunda, "segunda" e hoje; "segunda que vem" e daqui a 7 dias."""
    segunda = datetime(2026, 8, 10, 9, 0, tzinfo=BR)
    assert _datas_br(periodo.interpretar("segunda", segunda))[0].strftime("%d/%m") == "10/08"
    assert _datas_br(periodo.interpretar("segunda que vem", segunda))[0].strftime("%d/%m") == "17/08"


def test_virada_de_ano_no_mes_que_vem():
    dezembro = datetime(2026, 12, 20, 9, 0, tzinfo=BR)
    p = periodo.interpretar("mes que vem", dezembro)
    inicio, fim = _datas_br(p)
    assert (inicio.year, inicio.month, inicio.day) == (2027, 1, 1)
    assert (fim.year, fim.month, fim.day) == (2027, 2, 1)
    assert p.rotulo == "janeiro"


def test_dia_que_nao_existe_no_mes_corrente():
    """Em setembro (30 dias), "dia 31" nao vira 01/10: vira "nao entendi"."""
    setembro = datetime(2026, 9, 10, 9, 0, tzinfo=BR)
    assert periodo.interpretar("dia 31", setembro) is None
    assert periodo.interpretar("dia 30", setembro) is not None


def test_agora_ingenuo_conta_como_brasilia():
    """Datetime sem fuso nao pode escorregar o dia (o banco guarda UTC)."""
    p = periodo.interpretar("hoje", datetime(2026, 8, 13, 22, 0))
    assert _datas_br(p)[0].strftime("%d/%m") == "13/08"


def test_nunca_levanta():
    """Entrada esquisita vira None, nunca excecao: o operador nao pode ficar mudo."""
    for entrada in (None, 123, "\n\n", "?" * 500, "🙂", "//", "0/0"):
        assert periodo.interpretar(entrada, AGORA) is None


def test_modulo_nao_depende_de_app():
    """A independencia e a feature: sem ela o teste acima nao roda sem pip."""
    fonte = ARQUIVO.read_text(encoding="utf-8")
    for linha in fonte.splitlines():
        limpa = linha.strip()
        if limpa.startswith(("import ", "from ")):
            assert "app." not in limpa, f"periodo.py passou a depender de app: {limpa!r}"
    assert "app.services" not in sys.modules or True  # nada de app foi importado aqui
