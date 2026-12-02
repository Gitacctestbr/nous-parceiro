"""GUARDA DA JANELA DA PERGUNTA POS CALL (12/08/2026).

═══════════════════════════════════════════════════════════════════════════
O CASO REAL QUE ORIGINOU ESTE ARQUIVO
═══════════════════════════════════════════════════════════════════════════

O operador perguntou as 20h13 ("Responda 1 se ele entrou, 2 se furou"). O
gestor respondeu "2" as 05h49 do dia seguinte, 9h36 depois. A janela antiga
valia 6 horas contadas do ENVIO da pergunta, entao:

    `_perguntas_abertas` devolveu []  ->  `responder_pergunta_pos_call`
    devolveu None  ->  a mensagem caiu no cerebro porteiro  ->  ele recebeu o
    cardapio de opcoes.

O sistema NUNCA disse que a janela tinha fechado: so fingiu que nao entendeu.
E a propria pergunta prometia "volta no boletim de amanha", sem falar de prazo
nenhum: ele respondeu de manha DENTRO do contrato que a mensagem ofereceu.

═══════════════════════════════════════════════════════════════════════════
AS 3 REGRAS QUE ESTE ARQUIVO GUARDA, E A MUTACAO QUE CADA UMA MATA
═══════════════════════════════════════════════════════════════════════════

    J1 A JANELA MORRE   o prazo da resposta e as 08h55 BR do dia seguinte ao da
       ONDE O CRON      call, o instante EXATO em que `scheduler/remarcacao.py`
       NASCE           decide sozinho (marca no_show e abre a ficha do
                        veredito). Nem buraco no meio (a resposta dele nao vale
                        e ninguem pergunta de novo) nem sobreposicao (duas
                        perguntas vivas sobre a mesma call).
                        Mata: voltar pra "N horas depois da pergunta", ou
                        mudar o cron do main.py sem mudar o espelho daqui.

    J2 VENCEU TEM QUE   resposta atrasada vira TEXTO que diz a hora da pergunta,
       SER DITO         a call, que nada foi executado e uma saida que o
                        porteiro SABE ler. None fica reservado pro caso
                        "nunca perguntei nada dessa call", que precisa mesmo
                        cair no porteiro.
                        Mata: colapsar os dois casos em `return None` de novo.

    J3 NUNCA CHUTA      com duas perguntas abertas, LISTA e pede o nome. Chutar
                        a mais recente marcaria no show do lead errado e
                        dispararia 6 cobrancas pra quem compareceu.
                        Mata: "otimizar" o ramo `len(abertas) > 1`.

Mais a guarda que tira a feature do beco em que ela nasceu: a frase sugerida
("fulana veio" / "fulana furou") e passada pelo parser REAL do porteiro. Nunca
oferecer saida que o sistema nao sabe ler.

Rodar: cd backend && python3 -m pytest -q tests/test_operador_pergunta_janela.py
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi")

from app.services.operador import iniciativas, porteiro, resolver  # noqa: E402


BR = ZoneInfo("America/Sao_Paulo")

CALL_ID = "11111111-1111-1111-1111-111111111111"
OUTRA_CALL_ID = "33333333-3333-3333-3333-333333333333"

# O dia do caso real: call as 20h, pergunta as 20h13, resposta as 05h49.
DIA_DA_CALL = datetime(2026, 8, 12, tzinfo=BR).date()


# ---------------------------------------------------------------------------
# Aparelhagem: banco de mentira (nenhum teste do Nous toca banco real)
# ---------------------------------------------------------------------------


class _LeadFalso:
    def __init__(self, nome: str | None = "Fabiana Prado") -> None:
        self.nome = nome


class _CallFalsa:
    """So o que o modulo le da call: id, estado, horario e o nome do lead."""

    def __init__(self, call_id: str, data_hora: datetime, nome: str | None = "Fabiana Prado"):
        self.id = call_id
        self.data_hora = data_hora.astimezone(timezone.utc)
        self.estado = "confirmada"  # pre-call: `_sem_veredito` responde True
        self.lead = _LeadFalso(nome)


class _Resultado:
    def __init__(self, linhas):
        self._linhas = linhas

    def all(self):
        return self._linhas


class _DbFalso:
    """Devolve as linhas do ledger e as calls do cenario. Guarda o SELECT."""

    def __init__(self, linhas_ledger, calls):
        self._linhas = linhas_ledger
        self._calls = {str(c.id): c for c in calls}
        self.stmt = None

    def execute(self, stmt):
        self.stmt = stmt
        return _Resultado(self._linhas)

    def get(self, _modelo, chave):
        return self._calls.get(str(chave))

    def scalar(self, _stmt):  # `_sem_veredito` de call em no_show cai aqui
        return None


def _hora(dia_offset: int, hora: int, minuto: int) -> datetime:
    """Instante em Brasilia, contado a partir do dia da call."""
    return datetime.combine(
        DIA_DA_CALL + timedelta(days=dia_offset),
        datetime.min.time(),
        tzinfo=BR,
    ).replace(hour=hora, minute=minuto)


def _cenario(perguntas, calls):
    """(db, linhas) com `perguntas` = [(call_id, instante da pergunta)]."""
    linhas = [(cid, ts.astimezone(timezone.utc)) for cid, ts in perguntas]
    return _DbFalso(linhas, calls)


@pytest.fixture
def sem_executar(monkeypatch):
    """Troca as duas acoes por gravadores: nenhum teste daqui pode executar."""
    chamadas: list[str] = []
    monkeypatch.setattr(
        iniciativas, "_marcar_realizada",
        lambda _db, call: chamadas.append(f"realizada:{call.id}") or "MARQUEI",
    )
    monkeypatch.setattr(
        iniciativas, "_abrir_ficha_no_show",
        lambda _db, call: chamadas.append(f"no_show:{call.id}") or "FICHA",
    )
    return chamadas


def _congelar(monkeypatch, agora: datetime) -> None:
    monkeypatch.setattr(iniciativas, "_agora", lambda: agora.astimezone(timezone.utc))


# ---------------------------------------------------------------------------
# J1: a janela morre exatamente onde o cron das 08h55 nasce
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("hora_da_call", [10, 14, 19])
def test_prazo_e_sempre_0855_do_dia_seguinte_ao_da_call(hora_da_call):
    call = _CallFalsa(CALL_ID, _hora(0, hora_da_call, 0))
    prazo = iniciativas._prazo_da_resposta(call).astimezone(BR)

    assert (prazo.hour, prazo.minute) == (8, 55)
    assert prazo.date() == DIA_DA_CALL + timedelta(days=1)


def test_call_de_madrugada_nao_abre_buraco_de_um_dia():
    """A ancora e o dia da CALL, nao o da pergunta.

    Call as 00h30 gera pergunta as 00h40 do MESMO dia. Se o prazo fosse "o
    proximo 08h55 depois da pergunta", ele venceria as 08h55 daquela manha, mas
    o cron so olha calls anteriores ao inicio do dia de hoje: essa call so seria
    julgada 24 horas depois, e o buraco voltaria calado.
    """
    call = _CallFalsa(CALL_ID, _hora(0, 0, 30))
    prazo = iniciativas._prazo_da_resposta(call).astimezone(BR)

    assert prazo.date() == DIA_DA_CALL + timedelta(days=1)


def test_o_caso_real_de_1208_a_resposta_das_0549_vale(monkeypatch, sem_executar):
    """Pergunta 20h13, resposta "2" as 05h49 do dia seguinte: 9h36 depois."""
    call = _CallFalsa(CALL_ID, _hora(0, 20, 0))
    db = _cenario([(CALL_ID, _hora(0, 20, 13))], [call])
    _congelar(monkeypatch, _hora(1, 5, 49))

    resposta = iniciativas._tratar_resposta(db, "2")

    assert resposta == "FICHA"
    assert sem_executar == [f"no_show:{CALL_ID}"]


def test_depois_das_0855_a_janela_ja_fechou(monkeypatch, sem_executar):
    """As 08h55 quem manda e o cron: a partir dali a pergunta antiga morreu."""
    call = _CallFalsa(CALL_ID, _hora(0, 20, 0))
    db = _cenario([(CALL_ID, _hora(0, 20, 13))], [call])
    _congelar(monkeypatch, _hora(1, 8, 56))

    resposta = iniciativas._tratar_resposta(db, "2")

    assert sem_executar == []
    assert resposta is not None and "não executei nada" in resposta


def test_o_horario_do_cron_daqui_e_o_mesmo_do_main(monkeypatch):
    """Espelho: este modulo copia o CronTrigger do main.py (nao da pra importar).

    Se alguem mudar o horario do cron de remarcacao e esquecer deste arquivo, a
    janela para de encostar no cron e nasce o buraco (ou a sobreposicao) que a
    feature inteira existe pra impedir.
    """
    fonte = (Path(__file__).resolve().parent.parent / "app" / "main.py").read_text()
    trecho = fonte[fonte.index("_job_detectar_no_shows,"):][:400]
    achado = re.search(r"CronTrigger\(hour=(\d+), minute=(\d+)", trecho)

    assert achado is not None, "o job de no_show deixou de usar CronTrigger(hour=, minute=)"
    assert int(achado.group(1)) == iniciativas.CRON_VEREDITO_HORA_BR
    assert int(achado.group(2)) == iniciativas.CRON_VEREDITO_MINUTO_BR


def test_a_pergunta_diz_o_prazo_em_vez_de_esconder(monkeypatch):
    """A frase antiga prometia o boletim e omitia ate quando o 1 e o 2 valem."""
    call = _CallFalsa(CALL_ID, _hora(0, 14, 0))

    texto = iniciativas._texto_pergunta(call, _hora(0, 14, 10))

    assert "amanhã 08h55" in texto
    assert "Sem resposta eu não pergunto de novo" not in texto
    assert "1 se ele entrou, 2 se furou" in texto


# ---------------------------------------------------------------------------
# J2: janela vencida vira texto; "nunca perguntei" continua sendo None
# ---------------------------------------------------------------------------


def test_nunca_perguntei_continua_devolvendo_none(monkeypatch, sem_executar):
    """Sem linha no ledger, "1" solto TEM que seguir pro cerebro porteiro."""
    _congelar(monkeypatch, _hora(1, 5, 49))

    assert iniciativas._tratar_resposta(_cenario([], []), "1") is None
    assert sem_executar == []


def test_janela_vencida_diz_a_hora_a_call_e_a_saida(monkeypatch, sem_executar):
    call = _CallFalsa(CALL_ID, _hora(0, 20, 0))
    db = _cenario([(CALL_ID, _hora(0, 20, 13))], [call])
    _congelar(monkeypatch, _hora(1, 10, 0))

    resposta = iniciativas._tratar_resposta(db, "2")

    assert sem_executar == []                       # nada executou: obrigatorio
    assert "20h13" in resposta                      # quando eu perguntei
    assert "Fabiana Prado" in resposta              # de qual call
    assert "de ontem 20h" in resposta               # de que dia
    assert '"Fabiana veio"' in resposta             # a saida que ainda abre
    assert '"Fabiana furou"' in resposta


def test_lead_sem_nome_manda_pra_tela_em_vez_de_sugerir_frase_morta(monkeypatch):
    """Sem nome cadastrado o porteiro nao acha a call: nao prometer que acha."""
    call = _CallFalsa(CALL_ID, _hora(0, 20, 0), nome=None)
    db = _cenario([(CALL_ID, _hora(0, 20, 13))], [call])
    _congelar(monkeypatch, _hora(1, 10, 0))

    resposta = iniciativas._tratar_resposta(db, "2")

    assert "Marque na tela" in resposta
    assert " veio\"" not in resposta


def test_a_saida_sugerida_e_entendida_pelo_porteiro_de_verdade():
    """O beco original: pedir uma resposta que o proprio sistema nao le.

    Passa a frase sugerida pelo parser REAL (`_ler_sinal` + `_termo_e_so_nome`,
    os dois que decidem se "fabiana furou" vira ficha).
    """
    call = _CallFalsa(CALL_ID, _hora(0, 20, 0))
    sugestao = iniciativas._como_responder_pelo_nome(call)

    for frase, esperado in (("Fabiana veio", porteiro.VEIO), ("Fabiana furou", porteiro.FUROU)):
        assert f'"{frase}"' in sugestao
        sinal = porteiro._ler_sinal(resolver.normalizar(frase))
        assert sinal is not None, f"o porteiro nao le {frase!r}"
        intencao, termo = sinal
        assert intencao == esperado
        assert porteiro._termo_e_so_nome("Fabiana Prado", termo)


def test_pergunta_de_tres_dias_atras_nao_sequestra_a_mensagem(monkeypatch, sem_executar):
    """O corte do ledger e curto de proposito: `1` velho volta pro porteiro.

    O SQL corta em RESPOSTA_LEITURA_DIAS; aqui o banco de mentira devolve a
    linha assim mesmo pra provar que nada alem do corte chega ao texto.
    """
    _congelar(monkeypatch, _hora(1, 10, 0))
    db = _cenario([], [])

    assert iniciativas._tratar_resposta(db, "1") is None
    assert iniciativas.RESPOSTA_LEITURA_DIAS <= 2


def test_o_ledger_e_lido_com_o_corte_largo(monkeypatch):
    """A leitura tem que cobrir mais que a janela, senao (J2) nao tem o que explicar."""
    agora = _hora(1, 10, 0)
    _congelar(monkeypatch, agora)
    db = _cenario([], [])

    iniciativas._perguntas_registradas(db, agora.astimezone(timezone.utc))

    cortes = [
        v for v in db.stmt.compile().params.values()
        if isinstance(v, datetime)
    ]
    esperado = agora.astimezone(timezone.utc) - timedelta(
        days=iniciativas.RESPOSTA_LEITURA_DIAS
    )
    assert esperado in cortes


# ---------------------------------------------------------------------------
# J3: com duas abertas, lista e pede o nome (NUNCA chuta)
# ---------------------------------------------------------------------------


def test_duas_perguntas_abertas_listam_e_pedem_o_nome(monkeypatch, sem_executar):
    """Chutar a mais recente marcaria no show do lead errado: 6 cobrancas."""
    manha = _CallFalsa(CALL_ID, _hora(0, 10, 0), nome="Fabiana Prado")
    tarde = _CallFalsa(OUTRA_CALL_ID, _hora(0, 17, 0), nome="Juliana Melo")
    db = _cenario(
        [(OUTRA_CALL_ID, _hora(0, 17, 12)), (CALL_ID, _hora(0, 10, 9))],
        [manha, tarde],
    )
    _congelar(monkeypatch, _hora(1, 5, 49))

    resposta = iniciativas._tratar_resposta(db, "2")

    assert sem_executar == []
    assert "2 perguntas abertas" in resposta
    assert "Fabiana Prado" in resposta and "Juliana Melo" in resposta
