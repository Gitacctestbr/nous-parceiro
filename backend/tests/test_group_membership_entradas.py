"""N2: o polling de entradas reusa o status do chip que o ciclo ja leu.

`_job_dispatcher` (app/main.py) consulta connectionState UMA vez por ciclo e
promete isso na docstring; `verificar_entradas_pendentes` fazia a 2a consulta
(+1 HTTP e +1 linha em log_operacao a cada 30 s). Com `status` recebido, zero
consulta; sem `status`, 1 como sempre foi (compatibilidade).

Nenhum teste faz HTTP: cliente falso conta as consultas, banco falso devolve vazio.
"""
from __future__ import annotations

import ast
from typing import Any

import pytest

from tests.conftest import BACKEND_DIR, exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi", "anthropic", "httpx")

from app.services import group_membership as gm  # noqa: E402
from app.services.whatsapp import StatusInstancia  # noqa: E402


ONLINE = StatusInstancia(state="open", conectado=True, mock=False, erro=None)
OFFLINE = StatusInstancia(state="close", conectado=False, mock=False, erro=None)


class _ClienteFalso:
    mock = False

    def __init__(self, status: StatusInstancia) -> None:
        self.status = status
        self.consultas = 0

    def get_instance_state(self) -> StatusInstancia:
        self.consultas += 1
        return self.status

    def get_group_participants(self, _jid: str) -> Any:
        raise AssertionError("sem grupo pendente, ninguem consulta participantes")


class _DbFalso:
    def __init__(self) -> None:
        self.consultas_de_grupo = 0

    def scalars(self, _stmt: Any) -> list:
        self.consultas_de_grupo += 1
        return []

    def commit(self) -> None:
        pass

    def close(self) -> None:
        pass


@pytest.fixture
def sem_timeout(monkeypatch):
    """O timeout de 24 h e trabalho de banco fora deste teste: vira no-op."""
    monkeypatch.setattr(gm, "_processar_timeout_entrada", lambda _db, _agora: 0)


def test_com_status_do_ciclo_nao_consulta_o_chip(sem_timeout):
    cliente = _ClienteFalso(ONLINE)
    db = _DbFalso()
    r = gm.verificar_entradas_pendentes(db=db, client=cliente, status=ONLINE)
    assert cliente.consultas == 0
    assert db.consultas_de_grupo == 1
    assert r.avaliados == 0


def test_status_offline_do_ciclo_pula_o_polling_sem_consultar(sem_timeout):
    """O ciclo disse offline: nem consulta o chip, nem lista grupos."""
    cliente = _ClienteFalso(ONLINE)
    db = _DbFalso()
    r = gm.verificar_entradas_pendentes(db=db, client=cliente, status=OFFLINE)
    assert cliente.consultas == 0
    assert db.consultas_de_grupo == 0
    assert r.avaliados == 0


def test_sem_status_consulta_uma_vez_como_sempre(sem_timeout):
    cliente = _ClienteFalso(OFFLINE)
    db = _DbFalso()
    gm.verificar_entradas_pendentes(db=db, client=cliente)
    assert cliente.consultas == 1
    assert db.consultas_de_grupo == 0


def test_job_do_ciclo_repassa_o_status_ja_lido():
    """Lido do fonte de app/main.py: a unica chamada passa `status=`."""
    arvore = ast.parse((BACKEND_DIR / "app" / "main.py").read_text(encoding="utf-8"))
    chamadas = [
        no for no in ast.walk(arvore)
        if isinstance(no, ast.Call)
        and isinstance(no.func, ast.Name)
        and no.func.id == "verificar_entradas_pendentes"
    ]
    assert len(chamadas) == 1, "esperava exatamente 1 chamada no ciclo"
    assert {k.arg for k in chamadas[0].keywords} == {"status"}
