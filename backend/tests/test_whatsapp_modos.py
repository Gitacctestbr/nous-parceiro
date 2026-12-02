"""Testes dos modos do EvolutionClient (services/whatsapp.py).

Criterio vigente desde 2026-08-06 (T2/T6):
  - mock: SO explicito (EVOLUTION_MOCK=true ou mock_forcado=True).
  - degradado: credencial essencial faltando SEM mock explicito. NENHUM envio
    acontece; toda operacao retorna dataclass com erro=ERRO_DEGRADADO e
    mock=False. O sistema NUNCA finge que enviou (antes, credencial faltando
    virava mock involuntario e marcava mensagem como enviada sem enviar).
  - real: credencial completa: fora do alcance desta bateria (sem HTTP aqui).

Nenhum teste faz HTTP: no modo degradado a gente ainda PLANTA uma bomba em
httpx.Client pra provar que nenhuma chamada de rede escapa.
"""
from __future__ import annotations

import pytest

from tests.conftest import exigir_pip

exigir_pip("httpx")

from app.services import whatsapp as wa  # noqa: E402


# Numero claramente ficticio (sanitizacao: nenhum telefone real em git).
NUMERO_FICTICIO = "55" + "0" * 11

VARS_CREDENCIAL = (
    "EVOLUTION_API_URL",
    "EVOLUTION_API_KEY",
    "EVOLUTION_INSTANCE_NAME",
)


@pytest.fixture
def ambiente_sem_credencial(monkeypatch):
    """Sem credencial e sem EVOLUTION_MOCK: receita do modo degradado."""
    for var in VARS_CREDENCIAL + ("EVOLUTION_MOCK",):
        monkeypatch.delenv(var, raising=False)
    # Reseta o trinco do critical (1x por processo) pra nao vazar entre testes.
    monkeypatch.setattr(wa, "_degradado_ja_logado", False)


@pytest.fixture
def http_proibido(monkeypatch):
    """Bomba em httpx.Client: se o codigo tentar rede, o teste explode."""
    def _boom(*_args, **_kwargs):
        raise AssertionError("HTTP real disparado num teste: proibido")
    monkeypatch.setattr(wa.httpx, "Client", _boom)


# --- Modo DEGRADADO: sem credencial e sem mock, NUNCA sucesso --------------

def test_degradado_e_detectado(ambiente_sem_credencial):
    cliente = wa.EvolutionClient()
    assert cliente.degradado is True
    assert cliente.mock is False
    assert cliente.modo == "degradado"


def test_degradado_send_text_retorna_erro_e_nunca_sucesso(
    ambiente_sem_credencial, http_proibido
):
    envio = wa.EvolutionClient().send_text(NUMERO_FICTICIO, "ping de teste")
    # O trio que garante "nunca fingir envio": sem id, com erro, sem mock.
    assert envio.wa_message_id is None
    assert envio.erro == wa.ERRO_DEGRADADO
    assert envio.mock is False


def test_degradado_todas_as_operacoes_retornam_erro(
    ambiente_sem_credencial, http_proibido
):
    cliente = wa.EvolutionClient()

    status = cliente.get_instance_state()
    assert status.conectado is False
    assert status.erro == wa.ERRO_DEGRADADO

    grupo = cliente.create_group("Grupo Teste", [NUMERO_FICTICIO])
    assert grupo.group_jid is None
    assert grupo.erro == wa.ERRO_DEGRADADO

    add = cliente.add_participant("grupo-fake@g.us", NUMERO_FICTICIO)
    assert add.sucesso is False
    # recusado=False: falha TECNICA, caller NAO deve cair no fallback de link.
    assert add.recusado is False
    assert add.erro == wa.ERRO_DEGRADADO

    link = cliente.get_invite_link("grupo-fake@g.us")
    assert link.link is None
    assert link.erro == wa.ERRO_DEGRADADO

    restart = cliente.restart_instance()
    assert restart.sucesso is False
    assert restart.erro == wa.ERRO_DEGRADADO


def test_degradado_loga_critical_uma_vez_por_processo(
    ambiente_sem_credencial, caplog
):
    import logging

    caplog.set_level(logging.CRITICAL, logger="nous.whatsapp")
    wa.EvolutionClient()
    wa.EvolutionClient()  # segundo cliente NAO deve logar de novo
    criticals = [
        r for r in caplog.records
        if r.levelno == logging.CRITICAL and "degradado_sem_credencial" in r.getMessage()
    ]
    assert len(criticals) == 1


# --- Modo MOCK: so explicito, comportamento igual ao de antes --------------

def test_mock_por_env_ganha_do_degradado(monkeypatch):
    monkeypatch.setenv("EVOLUTION_MOCK", "true")
    for var in VARS_CREDENCIAL:
        monkeypatch.delenv(var, raising=False)
    cliente = wa.EvolutionClient()
    assert cliente.mock is True
    assert cliente.degradado is False
    assert cliente.modo == "mock"


def test_mock_send_text_simula_envio(monkeypatch, http_proibido):
    monkeypatch.setenv("EVOLUTION_MOCK", "true")
    envio = wa.EvolutionClient().send_text(NUMERO_FICTICIO, "ping de teste")
    assert envio.erro is None
    assert envio.mock is True
    assert envio.wa_message_id.startswith("mock-msg-")


def test_mock_create_group_e_state_simulados(monkeypatch, http_proibido):
    monkeypatch.setenv("EVOLUTION_MOCK", "true")
    cliente = wa.EvolutionClient()

    grupo = cliente.create_group("Grupo Teste", [NUMERO_FICTICIO])
    assert grupo.erro is None
    assert grupo.mock is True
    assert grupo.group_jid.endswith("@g.us")

    status = cliente.get_instance_state()
    assert status.state == "open"
    assert status.conectado is True
    assert status.mock is True


def test_mock_forcado_no_construtor(ambiente_sem_credencial, http_proibido):
    # mock_forcado=True vale mesmo sem env nenhum (uso em testes/scripts).
    cliente = wa.EvolutionClient(mock_forcado=True)
    assert cliente.modo == "mock"
    envio = cliente.send_text(NUMERO_FICTICIO, "ping de teste")
    assert envio.erro is None
    assert envio.mock is True
