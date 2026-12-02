"""Testes de `deve_cancelar_macros` (services/group_membership.py).

Regra desacoplada em 2026-08-06 (bug da cadencia morta em lead vivo):
  cancela a cadencia pendente SOMENTE quando as DUAS condicoes valem:
    (1) lead ha 24h+ sem entrar no grupo (agora - criado_em >= 24h), E
    (2) call a 24h ou menos de distancia (data_call - agora <= 24h; o delta
        negativo cobre call que ja passou).
  Fora disso as macros ficam pendentes: o gate `entrou_em IS NULL` do
  dispatcher garante que nada e enviado enquanto o lead nao entra.

Funcao pura (3 datetimes aware UTC -> bool): da pra testar as 4 combinacoes
e as bordas exatas de 24h sem banco nenhum.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "httpx")

from app.services.group_membership import (  # noqa: E402
    JANELA_CANCELAMENTO_PRE_CALL,
    TIMEOUT_ENTRADA,
    deve_cancelar_macros,
)


# Instante fixo: teste deterministico, nada de datetime.now().
AGORA = datetime(2026, 8, 6, 15, 0, 0, tzinfo=timezone.utc)


def _h(horas: float) -> timedelta:
    return timedelta(hours=horas)


def test_constantes_do_contrato_sao_24h():
    # Se alguem mudar o produto (24h), este teste avisa que a bateria de
    # bordas abaixo precisa acompanhar.
    assert TIMEOUT_ENTRADA == _h(24)
    assert JANELA_CANCELAMENTO_PRE_CALL == _h(24)


# --- As 4 combinacoes (grupo recente/velho x call longe/perto) -------------

def test_grupo_recente_call_longe_nao_cancela():
    assert deve_cancelar_macros(AGORA - _h(1), AGORA + _h(24 * 7), AGORA) is False


def test_grupo_velho_call_longe_nao_cancela():
    # O fix de 2026-08-06: antes, 24h sem entrar cancelava mesmo com a call
    # a 7 dias: cadencia morta sem volta num lead que entraria no dia 2.
    assert deve_cancelar_macros(AGORA - _h(48), AGORA + _h(24 * 7), AGORA) is False


def test_grupo_recente_call_perto_nao_cancela():
    # Ainda nao deu 24h sem entrada: o alerta/cancelamento nao pode antecipar.
    assert deve_cancelar_macros(AGORA - _h(1), AGORA + _h(2), AGORA) is False


def test_grupo_velho_call_na_vespera_cancela():
    assert deve_cancelar_macros(AGORA - _h(25), AGORA + _h(12), AGORA) is True


def test_call_ja_passou_cancela():
    # delta negativo (call no passado) esta dentro do "<= 24h" de proposito.
    assert deve_cancelar_macros(AGORA - _h(25), AGORA - _h(1), AGORA) is True


# --- Bordas exatas de 24h --------------------------------------------------

def test_borda_exatamente_24h_sem_entrada_e_call_a_24h_cancela():
    # >= e <= nas duas pontas: a igualdade exata conta pros dois lados.
    assert deve_cancelar_macros(AGORA - _h(24), AGORA + _h(24), AGORA) is True


def test_borda_1s_antes_de_completar_24h_sem_entrada_nao_cancela():
    criado = AGORA - _h(24) + timedelta(seconds=1)
    assert deve_cancelar_macros(criado, AGORA + _h(1), AGORA) is False


def test_borda_call_a_24h_e_1s_nao_cancela():
    data_call = AGORA + _h(24) + timedelta(seconds=1)
    assert deve_cancelar_macros(AGORA - _h(48), data_call, AGORA) is False


def test_data_call_none_defensivo_cancela():
    # Dado corrompido (schema e NOT NULL): preserva o comportamento antigo.
    assert deve_cancelar_macros(AGORA - _h(48), None, AGORA) is True
