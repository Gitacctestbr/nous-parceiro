"""Testes de `pausa_pacing` (services/whatsapp.py, T9 anti-banimento).

Contrato:
  - mock=True NUNCA dorme (dev local e testes seguem instantaneos).
  - etapa desconhecida NAO explode: loga warning e nao dorme (falha visivel).
  - range por etapa vem de PACING_ETAPAS; o par PACING_GRUPO_MIN_S/MAX_S e o
    botao de emergencia global que substitui TODAS as etapas: mas SO quando
    os dois estao setados e validos (floats, 0 < min <= max). Env invalido
    loga warning e cai nos defaults.

time.sleep e random.uniform sao interceptados: nenhum teste dorme de verdade.
"""
from __future__ import annotations

import logging

import pytest

from tests.conftest import exigir_pip

exigir_pip("httpx")

from app.services import whatsapp as wa  # noqa: E402


@pytest.fixture
def dormidas(monkeypatch):
    """Intercepta time.sleep; devolve a lista do que teria dormido."""
    registro: list[float] = []
    monkeypatch.setattr(wa.time, "sleep", lambda s: registro.append(s))
    return registro


@pytest.fixture
def uniform_espiao(monkeypatch):
    """Intercepta random.uniform; registra os ranges pedidos, retorna o min."""
    chamadas: list[tuple[float, float]] = []

    def _uniform(a, b):
        chamadas.append((a, b))
        return a

    monkeypatch.setattr(wa.random, "uniform", _uniform)
    return chamadas


def test_mock_nao_dorme(dormidas):
    wa.pausa_pacing("pos_criacao", mock=True)
    assert dormidas == []


def test_etapa_desconhecida_nao_explode_e_nao_dorme(dormidas, caplog):
    caplog.set_level(logging.WARNING, logger="nous.whatsapp")
    wa.pausa_pacing("etapa_que_nao_existe", mock=False)  # nao pode levantar
    assert dormidas == []
    assert any(
        "etapa_desconhecida" in r.getMessage() for r in caplog.records
    ), "etapa desconhecida tem que logar warning (falha silenciosa proibida)"


def test_range_default_da_etapa(dormidas, uniform_espiao):
    wa.pausa_pacing("pos_participantes", mock=False)
    assert uniform_espiao == [wa.PACING_ETAPAS["pos_participantes"]]
    # dorme exatamente o valor sorteado (aqui o espiao devolve o minimo)
    assert dormidas == [wa.PACING_ETAPAS["pos_participantes"][0]]


def test_cada_etapa_usa_seu_proprio_range(dormidas, uniform_espiao):
    for etapa in wa.PACING_ETAPAS:
        wa.pausa_pacing(etapa, mock=False)
    assert uniform_espiao == list(wa.PACING_ETAPAS.values())


def test_env_override_substitui_o_range_da_etapa(monkeypatch, dormidas, uniform_espiao):
    monkeypatch.setenv("PACING_GRUPO_MIN_S", "0.5")
    monkeypatch.setenv("PACING_GRUPO_MAX_S", "0.9")
    wa.pausa_pacing("pos_link", mock=False)  # default seria (2.0, 4.0)
    assert uniform_espiao == [(0.5, 0.9)]
    assert dormidas == [0.5]


def test_env_so_com_min_setado_nao_vale(monkeypatch, dormidas, uniform_espiao):
    # O override exige o PAR completo; so um dos dois = defaults por etapa.
    monkeypatch.setenv("PACING_GRUPO_MIN_S", "0.5")
    monkeypatch.delenv("PACING_GRUPO_MAX_S", raising=False)
    wa.pausa_pacing("pos_link", mock=False)
    assert uniform_espiao == [wa.PACING_ETAPAS["pos_link"]]


def test_env_nao_numerico_cai_no_default_com_warning(
    monkeypatch, dormidas, uniform_espiao, caplog
):
    caplog.set_level(logging.WARNING, logger="nous.whatsapp")
    monkeypatch.setenv("PACING_GRUPO_MIN_S", "banana")
    monkeypatch.setenv("PACING_GRUPO_MAX_S", "4")
    wa.pausa_pacing("pos_criacao", mock=False)
    assert uniform_espiao == [wa.PACING_ETAPAS["pos_criacao"]]
    assert any("pacing.env_invalido" in r.getMessage() for r in caplog.records)


def test_env_min_maior_que_max_cai_no_default(monkeypatch, dormidas, uniform_espiao):
    monkeypatch.setenv("PACING_GRUPO_MIN_S", "5")
    monkeypatch.setenv("PACING_GRUPO_MAX_S", "2")
    wa.pausa_pacing("pos_criacao", mock=False)
    assert uniform_espiao == [wa.PACING_ETAPAS["pos_criacao"]]


def test_env_zero_e_invalido(monkeypatch, dormidas, uniform_espiao):
    # Contrato exige 0 < min: zero derruba o pacing inteiro, entao nao vale.
    monkeypatch.setenv("PACING_GRUPO_MIN_S", "0")
    monkeypatch.setenv("PACING_GRUPO_MAX_S", "2")
    wa.pausa_pacing("pos_criacao", mock=False)
    assert uniform_espiao == [wa.PACING_ETAPAS["pos_criacao"]]
