"""N3: o cracha do webhook (app/webhooks/evolution.py).

A comparacao do `apikey` com WEBHOOK_SECRET e em tempo constante
(`hmac.compare_digest`) e nenhum fragmento da chave recebida (nem do secret)
vai pro log. Sem WEBHOOK_SECRET o comportamento de hoje fica: aceita com
aviso (rejeitar derrubaria a entrada de eventos se a env sumir na VPS).

Nenhum teste faz HTTP nem sobe o FastAPI: `_validar_secret` e chamada direto.
"""
from __future__ import annotations

import hmac
import logging

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi", "anthropic", "httpx")

from fastapi import HTTPException  # noqa: E402

from app.webhooks import evolution as wh  # noqa: E402


SECRET = "segredo-de-teste-0123456789"
RECEBIDA = "chave-errada-que-nao-pode-ir-pro-log"


@pytest.fixture
def com_secret(monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)


def test_chave_certa_passa(com_secret):
    assert wh._validar_secret(SECRET) is None
    assert wh._validar_secret(f"  {SECRET} ") is None


@pytest.mark.parametrize("recebida", [RECEBIDA, "", None, SECRET[:-1], SECRET + "x"])
def test_chave_errada_ou_ausente_da_401(com_secret, recebida):
    with pytest.raises(HTTPException) as exc:
        wh._validar_secret(recebida)
    assert exc.value.status_code == 401


def test_comparacao_em_tempo_constante(com_secret, monkeypatch):
    """A decisao passa por hmac.compare_digest (nao por `!=`)."""
    chamadas: list[tuple] = []
    original = hmac.compare_digest

    def _espiao(a, b):
        chamadas.append((a, b))
        return original(a, b)

    monkeypatch.setattr(wh.hmac, "compare_digest", _espiao)
    with pytest.raises(HTTPException):
        wh._validar_secret(RECEBIDA)
    assert len(chamadas) == 1
    assert wh._validar_secret(SECRET) is None
    assert len(chamadas) == 2


def test_nenhum_fragmento_da_chave_no_log(com_secret, caplog):
    caplog.set_level(logging.DEBUG, logger="nous.webhook")
    with pytest.raises(HTTPException):
        wh._validar_secret(RECEBIDA)
    assert "webhook.secret_invalido" in caplog.text
    assert RECEBIDA[:8] not in caplog.text
    assert "chave" not in caplog.text
    assert SECRET[:8] not in caplog.text


@pytest.mark.parametrize("valor_env", [None, "", "   "])
def test_sem_secret_aceita_tudo_com_aviso(monkeypatch, caplog, valor_env):
    if valor_env is None:
        monkeypatch.delenv("WEBHOOK_SECRET", raising=False)
    else:
        monkeypatch.setenv("WEBHOOK_SECRET", valor_env)
    caplog.set_level(logging.WARNING, logger="nous.webhook")
    assert wh._validar_secret("qualquer-coisa") is None
    assert wh._validar_secret(None) is None
    assert "webhook.sem_secret" in caplog.text
