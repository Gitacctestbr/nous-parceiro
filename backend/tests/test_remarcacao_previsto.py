"""Testes de `_previsto_para` (services/scheduler/remarcacao.py).

Contrato (decisao do gestor, docstring do modulo):
  D1 (n=1): hoje 09h BR; se 09h ja passou, agora+1min (dispatcher pega ja).
  D2+ (n>=2): 09h BR de hoje + (n-1) dias, SEM ajuste de "ja passou".
  Resultado sempre aware em UTC (grava direto no TIMESTAMPTZ).

A funcao usa `datetime.now(BR).date()` por dentro pra ancorar o "hoje"; os
testes recalculam a mesma data e re-tentam se o dia virar no meio (so
acontece rodando exatamente na meia-noite BR).
"""
from __future__ import annotations

from datetime import datetime, time, timedelta, timezone

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "httpx")

from app.services.scheduler.remarcacao import (  # noqa: E402
    BR,
    HORA_TENTATIVA_BR,
    _previsto_para,
)


def _as_9h_br(dia) -> datetime:
    return datetime.combine(dia, time(HORA_TENTATIVA_BR, 0), tzinfo=BR)


def _chamar_com_dia_estavel(numero_tentativa: int, hora_br: time):
    """Chama _previsto_para com `agora` = hoje BR na hora dada.

    Retorna (hoje_br, agora_utc, resultado). Re-tenta se a data BR virou
    entre montar o `agora` e a funcao ler datetime.now(BR).date().
    """
    for _ in range(3):
        hoje = datetime.now(BR).date()
        agora = datetime.combine(hoje, hora_br, tzinfo=BR).astimezone(timezone.utc)
        resultado = _previsto_para(numero_tentativa, agora)
        if datetime.now(BR).date() == hoje:
            return hoje, agora, resultado
    pytest.skip("dia BR virou durante o teste (rodando na meia-noite): re-rodar")


def test_d1_antes_das_9h_vai_pras_9h_de_hoje():
    hoje, _agora, resultado = _chamar_com_dia_estavel(1, time(7, 0))
    assert resultado == _as_9h_br(hoje)


def test_d1_depois_das_9h_vira_agora_mais_1min():
    _hoje, agora, resultado = _chamar_com_dia_estavel(1, time(15, 30))
    assert resultado == agora + timedelta(minutes=1)


def test_d1_exatamente_9h_fica_nas_9h():
    # Borda: alvo < agora e False quando sao iguais: mantem 09h, sem +1min.
    hoje, agora, resultado = _chamar_com_dia_estavel(1, time(9, 0))
    assert resultado == _as_9h_br(hoje)
    assert resultado == agora


def test_d2_e_sempre_amanha_9h_mesmo_com_9h_de_hoje_passadas():
    # O ajuste "agora+1min" e EXCLUSIVO da tentativa 1.
    hoje, _agora, resultado = _chamar_com_dia_estavel(2, time(15, 30))
    assert resultado == _as_9h_br(hoje) + timedelta(days=1)


def test_d2_antes_das_9h_tambem_e_amanha():
    hoje, _agora, resultado = _chamar_com_dia_estavel(2, time(7, 0))
    assert resultado == _as_9h_br(hoje) + timedelta(days=1)


def test_dn_soma_n_menos_1_dias():
    hoje, _agora, resultado = _chamar_com_dia_estavel(5, time(12, 0))
    assert resultado == _as_9h_br(hoje) + timedelta(days=4)


def test_resultado_sai_em_utc_aware():
    for n, hora in ((1, time(7, 0)), (1, time(15, 0)), (3, time(12, 0))):
        _hoje, _agora, resultado = _chamar_com_dia_estavel(n, hora)
        assert resultado.tzinfo is not None
        assert resultado.utcoffset() == timedelta(0)
