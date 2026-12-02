"""Guarda do bloqueio F4 (11/08/2026): recusa de ficha nao pode ser muda.

O portao ja sabia dizer POR QUE recusou (`PortaoRecusou.texto`: teto de fichas
cheio, ficha oposta viva) e ja ensinava a saida (`confirmo CODIGO` ou
`cancela`). Mas so o caminho da remarcacao lia essa frase. Nos DOIS caminhos
principais, o gestor levava a mesma frase muda de sempre:

    "Nao consegui abrir a ficha agora, e nao executei nada."

Por que isso e diario e nao teorico: a pergunta de veredito sai as 08h55 e os
degraus da regua maturam as 09h00. Nessa janela o teto de fichas enche, e
"fabiana veio", "fabiana furou" e a resposta `2` da pergunta pos call param de
funcionar sem ele ter como saber o motivo nem como se desbloquear.

Criterio da entrega inteira: SER ENTENDIDO. Frase muda em recusa legitima e o
problema original com outra roupa.

Estes testes exercitam os dois callers em runtime (nada de banco: o
`portao.abrir_acao` e trocado por um que so levanta), entao eles quebram se
alguem trocar `texto_da_recusa` de volta por texto fixo.
"""
from __future__ import annotations

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi")

from app.services.operador import iniciativas, portao, porteiro  # noqa: E402


TEXTO_TETO = (
    "Não abri a ficha: já tem 5 fichas esperando resposta (ABCD, EFGH). "
    "Responda `confirmo` + o código de uma delas, ou `cancela` pra derrubar todas."
)


class _LeadFalso:
    nome = "Fabiana"


class _CallFalsa:
    """So o que os dois callers leem da call: id, estado e o nome do lead."""

    id = "11111111-1111-1111-1111-111111111111"
    estado = "confirmada"
    lead = _LeadFalso()


@pytest.fixture
def call() -> _CallFalsa:
    return _CallFalsa()


def _abrir_que_recusa(motivo: str = "teto_fichas", texto: str = TEXTO_TETO):
    def _abrir(*_a, **_kw):
        raise portao.PortaoRecusou(motivo, texto)
    return _abrir


def _abrir_que_quebra(*_a, **_kw):
    """Falha SEM motivo explicavel (banco fora): tem que cair no fallback."""
    raise RuntimeError("connection refused")


@pytest.fixture
def verbos_registrados(monkeypatch):
    """Registra os verbos usados pelos dois caminhos, sem importar `acoes`.

    O REGISTRY real e preenchido no import do modulo de acoes; aqui basta a
    chave existir, porque a recusa acontece antes de qualquer uso do verbo.
    """
    registry = {
        porteiro.VERBO_MARCAR_REALIZADA: object(),
        porteiro.VERBO_MARCAR_NO_SHOW: object(),
    }
    monkeypatch.setattr(portao, "REGISTRY", registry)
    return registry


# ---------------------------------------------------------------------------
# Caminho 1: "fabiana veio" / "fabiana furou" (porteiro)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("intencao", [porteiro.VEIO, porteiro.FUROU])
def test_porteiro_devolve_o_motivo_da_recusa(monkeypatch, call, verbos_registrados, intencao):
    monkeypatch.setattr(porteiro, "_motivo_para_nao", lambda *_a, **_kw: None)
    monkeypatch.setattr(porteiro, "_ficha_viva", lambda *_a, **_kw: None)
    monkeypatch.setattr(portao, "abrir_acao", _abrir_que_recusa())

    resposta = porteiro._abrir_ficha(None, call, "Fabiana", intencao)

    assert resposta == TEXTO_TETO
    assert "Não consegui abrir a ficha agora" not in resposta


def test_porteiro_mantem_a_frase_de_sempre_quando_o_motivo_e_banco(
    monkeypatch, call, verbos_registrados,
):
    """Erro sem `.texto` continua na frase antiga: o helper e fallback, nao troca."""
    monkeypatch.setattr(porteiro, "_motivo_para_nao", lambda *_a, **_kw: None)
    monkeypatch.setattr(porteiro, "_ficha_viva", lambda *_a, **_kw: None)
    monkeypatch.setattr(portao, "abrir_acao", _abrir_que_quebra)

    resposta = porteiro._abrir_ficha(None, call, "Fabiana", porteiro.VEIO)

    assert "Não consegui abrir a ficha agora" in resposta
    assert "marque na tela" in resposta.lower()


def test_porteiro_devolve_o_motivo_da_ficha_oposta_viva(monkeypatch, call, verbos_registrados):
    """A outra recusa nomeada do portao tambem tem que chegar inteira."""
    texto = (
        "Não abri: já tem a ficha WXYZ aberta pra marcar não compareceu nessa mesma call.\n"
        "Responda `cancela WXYZ` e me peça de novo."
    )
    monkeypatch.setattr(porteiro, "_motivo_para_nao", lambda *_a, **_kw: None)
    monkeypatch.setattr(porteiro, "_ficha_viva", lambda *_a, **_kw: None)
    monkeypatch.setattr(portao, "abrir_acao", _abrir_que_recusa("ficha_oposta_viva", texto))

    assert porteiro._abrir_ficha(None, call, "Fabiana", porteiro.VEIO) == texto


# ---------------------------------------------------------------------------
# Caminho 2: resposta `2` da pergunta pos call (iniciativas)
# ---------------------------------------------------------------------------


def test_resposta_2_devolve_o_motivo_da_recusa(monkeypatch, call, verbos_registrados):
    monkeypatch.setattr(iniciativas, "_ficha_viva", lambda *_a, **_kw: None)
    monkeypatch.setattr(portao, "abrir_acao", _abrir_que_recusa())

    resposta = iniciativas._abrir_ficha_no_show(None, call)

    assert resposta == TEXTO_TETO
    assert "Não consegui abrir a ficha agora" not in resposta


def test_resposta_2_mantem_a_frase_de_sempre_quando_o_motivo_e_banco(
    monkeypatch, call, verbos_registrados,
):
    monkeypatch.setattr(iniciativas, "_ficha_viva", lambda *_a, **_kw: None)
    monkeypatch.setattr(portao, "abrir_acao", _abrir_que_quebra)

    resposta = iniciativas._abrir_ficha_no_show(None, call)

    assert "Não consegui abrir a ficha agora" in resposta
    assert "recuperação" in resposta


# ---------------------------------------------------------------------------
# O helper: contrato minimo (e o que os dois callers dependem)
# ---------------------------------------------------------------------------


def test_texto_da_recusa_prefere_o_texto_do_portao_e_ignora_texto_vazio():
    padrao = "frase de sempre"
    assert portao.texto_da_recusa(portao.PortaoRecusou("teto_fichas", "diga o motivo"), padrao) == (
        "diga o motivo"
    )
    # Recusa sem texto util (`   `) nao pode devolver frase em branco pro gestor.
    assert portao.texto_da_recusa(portao.PortaoRecusou("x", "   "), padrao) == padrao
    assert portao.texto_da_recusa(ValueError("verbo desconhecido"), padrao) == padrao
