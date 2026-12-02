"""Testes da janela global anti-banimento (services/rate_limit.py).

Contrato (auditoria 2026-07-08): no maximo N mensagens por minuto pelo chip
(default 10, env CHIP_MAX_MSG_POR_MIN). Janela deslizante de 60s em memoria:
`registrar_envio()` apos todo send_text real; `janela_cheia()` consultada
pelos dispatchers ANTES de enviar.

Modulo 100% stdlib: estes testes rodam em QUALQUER Python, sem pip.
"""
from __future__ import annotations

import time

import pytest

from app.services import rate_limit as rl


@pytest.fixture(autouse=True)
def janela_zerada(monkeypatch):
    """Cada teste comeca com a janela vazia e sem env override."""
    rl._envios.clear()
    monkeypatch.delenv("CHIP_MAX_MSG_POR_MIN", raising=False)
    yield
    rl._envios.clear()


def test_janela_vazia_nao_esta_cheia():
    assert rl.janela_cheia() is False


def test_9_envios_no_minuto_nao_enche():
    for _ in range(9):
        rl.registrar_envio()
    assert rl.janela_cheia() is False


def test_10_envios_no_minuto_enche_a_janela():
    for _ in range(10):
        rl.registrar_envio()
    assert rl.janela_cheia() is True


def test_envios_com_mais_de_60s_saem_da_janela():
    # Planta 10 envios "velhos" (61s atras): a purga tira todos e libera.
    antigo = time.monotonic() - rl.JANELA_S - 1.0
    for _ in range(10):
        rl._envios.append(antigo)
    assert rl.janela_cheia() is False
    assert len(rl._envios) == 0  # purga de fato removeu


def test_envio_no_59o_segundo_ainda_conta():
    # Borda: dentro da janela (corte e "< agora - 60s", nao "<=").
    recente = time.monotonic() - rl.JANELA_S + 1.0
    for _ in range(10):
        rl._envios.append(recente)
    assert rl.janela_cheia() is True


def test_mistura_velhos_e_novos_so_conta_os_novos():
    agora = time.monotonic()
    for _ in range(8):
        rl._envios.append(agora - rl.JANELA_S - 1.0)  # velhos: saem
    for _ in range(9):
        rl._envios.append(agora)  # novos: 9 < 10
    assert rl.janela_cheia() is False


def test_teto_configuravel_por_env(monkeypatch):
    monkeypatch.setenv("CHIP_MAX_MSG_POR_MIN", "3")
    for _ in range(3):
        rl.registrar_envio()
    assert rl.janela_cheia() is True


def test_env_invalido_cai_no_default_10(monkeypatch):
    monkeypatch.setenv("CHIP_MAX_MSG_POR_MIN", "dez")
    for _ in range(9):
        rl.registrar_envio()
    assert rl.janela_cheia() is False
    rl.registrar_envio()
    assert rl.janela_cheia() is True
