"""Cache da lista de grupos do chip (services/whatsapp.py, defeito 7).

Contrato:
  - fetchAllGroups custa ~30 s e cada abertura do picker repetia a varredura
    inteira na Evolution (rajada de rate-overlimit, risco pro numero). Por
    processo, 1 varredura a cada CACHE_GRUPOS_TTL_S: 2 chamadas dentro do TTL
    fazem 1 fetch; TTL vencido faz outro.
  - forcar=True (botao "recarregar") fura o cache.
  - Resultado com erro NAO entra no cache: a proxima chamada varre de novo.
  - Uma varredura em voo por vez: quem chega durante os 30 s espera o lock e
    recebe o resultado dela, sem disparar outra (mesmo pedindo forcar).
  - Mock e degradado nao passam pelo cache (comportamento intacto).
  - Guarda AST: a string fetchAllGroups so existe em services/whatsapp.py e
    listar_grupos so e chamado em routers/whatsapp.py (ninguem contorna o
    cache nem varre grupos dentro de job).
  - Endpoint: GET /api/whatsapp/grupos?forcar=1 repassa forcar ao cliente.

Nenhum teste faz HTTP: httpx.Client vira um cliente falso que conta os GET.
O relogio (time.monotonic) e do teste; o unico teste com thread usa o
relogio real e um Event, nunca sleep.
"""
from __future__ import annotations

import ast
import json
import threading

import pytest

from tests.conftest import BACKEND_DIR, exigir_pip

exigir_pip("httpx", "fastapi")

from app.services import whatsapp as wa  # noqa: E402


APP_DIR = BACKEND_DIR / "app"

GRUPOS_EVOLUTION = [
    {"id": "1@g.us", "subject": "Grupo B", "size": 3},
    {"id": "2@g.us", "subject": "Grupo A", "size": 2},
]


class _RespostaFalsa:
    def __init__(self, status_code: int, corpo) -> None:
        self.status_code = status_code
        self._corpo = corpo
        self.text = json.dumps(corpo)

    def json(self):
        return self._corpo


class _HttpxFalso:
    """No lugar de httpx.Client: conta os GET e devolve as respostas na ordem
    (a ultima se repete). `barreira` segura o GET ate o teste liberar, pra
    simular a varredura de 30 s em voo."""

    def __init__(self, *respostas: _RespostaFalsa) -> None:
        self._respostas = list(respostas)
        self.chamadas = 0
        self.entrou = threading.Event()
        self.barreira: threading.Event | None = None

    def Client(self, **_kw):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def get(self, _url, headers=None, params=None):
        self.chamadas += 1
        self.entrou.set()
        if self.barreira is not None:
            self.barreira.wait(timeout=5)
        if len(self._respostas) > 1:
            return self._respostas.pop(0)
        return self._respostas[0]


@pytest.fixture(autouse=True)
def cache_limpo(monkeypatch):
    """Estado global por processo: cada teste comeca sem cache."""
    monkeypatch.setattr(wa, "_cache_grupos", None, raising=False)


@pytest.fixture
def credencial_falsa(monkeypatch):
    """Modo real com credencial ficticia (sem mock, sem degradado). Nenhum HTTP
    escapa: httpx.Client e substituido em cada teste. O log operacional nao
    tem banco aqui, entao vira no-op."""
    monkeypatch.setenv("EVOLUTION_API_URL", "http://evolution.test")
    monkeypatch.setenv("EVOLUTION_API_KEY", "chave-de-teste")
    monkeypatch.setenv("EVOLUTION_INSTANCE_NAME", "chip-a")
    monkeypatch.delenv("EVOLUTION_MOCK", raising=False)
    monkeypatch.setattr(wa.EvolutionClient, "_log_evo", lambda self, *a, **k: None)


@pytest.fixture
def relogio(monkeypatch):
    """time.monotonic controlado: a lista anda so quando o teste manda."""
    tick = [1000.0]
    monkeypatch.setattr(wa.time, "monotonic", lambda: tick[0])
    return tick


@pytest.fixture
def httpx_ok(monkeypatch):
    falso = _HttpxFalso(_RespostaFalsa(200, GRUPOS_EVOLUTION))
    monkeypatch.setattr(wa.httpx, "Client", falso.Client)
    return falso


@pytest.fixture
def http_proibido(monkeypatch):
    def _boom(*_a, **_k):
        raise AssertionError("HTTP real disparado num teste: proibido")
    monkeypatch.setattr(wa.httpx, "Client", _boom)


# --- cache por TTL ----------------------------------------------------------

def test_duas_chamadas_dentro_do_ttl_fazem_uma_varredura(credencial_falsa, relogio, httpx_ok):
    # O router cria um EvolutionClient por request: o cache tem que ser do
    # processo, nao da instancia.
    primeira = wa.EvolutionClient().listar_grupos()
    relogio[0] += 60
    segunda = wa.EvolutionClient().listar_grupos()

    assert httpx_ok.chamadas == 1
    assert primeira.erro is None
    assert segunda == primeira
    assert [g.nome for g in segunda.grupos] == ["Grupo A", "Grupo B"]


def test_ttl_vencido_varre_de_novo(credencial_falsa, relogio, httpx_ok):
    wa.EvolutionClient().listar_grupos()
    relogio[0] += wa.CACHE_GRUPOS_TTL_S + 1
    wa.EvolutionClient().listar_grupos()
    assert httpx_ok.chamadas == 2


def test_ttl_e_de_dez_minutos():
    assert wa.CACHE_GRUPOS_TTL_S == 600


def test_forcar_fura_o_cache(credencial_falsa, relogio, httpx_ok):
    wa.EvolutionClient().listar_grupos()
    relogio[0] += 1
    res = wa.EvolutionClient().listar_grupos(forcar=True)
    assert httpx_ok.chamadas == 2
    assert res.erro is None
    # e o resultado novo substitui o cache
    relogio[0] += 1
    wa.EvolutionClient().listar_grupos()
    assert httpx_ok.chamadas == 2


def test_erro_nao_entra_no_cache(credencial_falsa, relogio, monkeypatch):
    falso = _HttpxFalso(
        _RespostaFalsa(500, {"erro": "caiu"}),
        _RespostaFalsa(200, GRUPOS_EVOLUTION),
    )
    monkeypatch.setattr(wa.httpx, "Client", falso.Client)

    com_erro = wa.EvolutionClient().listar_grupos()
    assert com_erro.erro is not None
    assert com_erro.grupos == []

    relogio[0] += 1
    ok = wa.EvolutionClient().listar_grupos()
    assert falso.chamadas == 2, "erro cacheado: a UI ficaria 10 min sem lista"
    assert ok.erro is None

    relogio[0] += 1
    wa.EvolutionClient().listar_grupos()
    assert falso.chamadas == 2


# --- uma varredura em voo por vez -------------------------------------------

def test_chamada_concorrente_espera_a_varredura_e_nao_dispara_outra(credencial_falsa, httpx_ok):
    """2 abas abrem o picker durante os 30 s: a 2a (ate com 'recarregar')
    espera a varredura em voo e recebe o resultado dela."""
    httpx_ok.barreira = threading.Event()
    resultados: list = []
    erros: list = []

    def _chamar(forcar: bool) -> None:
        try:
            resultados.append(wa.EvolutionClient().listar_grupos(forcar=forcar))
        except Exception as e:  # noqa: BLE001 - o teste reporta, nao engole
            erros.append(e)

    t1 = threading.Thread(target=_chamar, args=(False,))
    t1.start()
    assert httpx_ok.entrou.wait(timeout=5), "a 1a varredura nao comecou"

    t2 = threading.Thread(target=_chamar, args=(True,))
    t2.start()
    t2.join(timeout=0.2)
    assert t2.is_alive(), "a 2a chamada devia estar esperando a varredura em voo"

    httpx_ok.barreira.set()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert erros == []
    assert httpx_ok.chamadas == 1
    assert len(resultados) == 2 and resultados[0] == resultados[1]
    assert resultados[0].erro is None


# --- mock e degradado intactos ----------------------------------------------

def test_mock_nao_usa_cache(monkeypatch, http_proibido):
    monkeypatch.setenv("EVOLUTION_MOCK", "true")
    a = wa.EvolutionClient().listar_grupos()
    b = wa.EvolutionClient().listar_grupos(forcar=True)
    assert a.mock and b.mock
    assert len(a.grupos) == 3
    assert wa._cache_grupos is None


def test_degradado_nao_usa_cache(monkeypatch, http_proibido):
    for var in ("EVOLUTION_API_URL", "EVOLUTION_API_KEY", "EVOLUTION_INSTANCE_NAME", "EVOLUTION_MOCK"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(wa, "_degradado_ja_logado", True)
    res = wa.EvolutionClient().listar_grupos()
    assert res.erro == wa.ERRO_DEGRADADO
    assert wa._cache_grupos is None


# --- endpoint: GET /api/whatsapp/grupos?forcar=1 ----------------------------

class _ClienteFalso:
    instance_name = "chip-a"

    def __init__(self) -> None:
        self.forcar_recebido: list[bool] = []

    def listar_grupos(self, forcar: bool = False) -> wa.GruposDoChip:
        self.forcar_recebido.append(forcar)
        return wa.GruposDoChip(
            grupos=[wa.GrupoDoChip("1@g.us", "Grupo A", 2, None)],
            mock=False, erro=None, detalhe=None,
        )


def test_endpoint_repassa_forcar_ao_cliente():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.routers import whatsapp as rota

    falso = _ClienteFalso()
    app = FastAPI()
    app.include_router(rota.router)
    app.dependency_overrides[rota.get_evolution_client] = lambda: falso

    with TestClient(app) as c:
        sem = c.get("/api/whatsapp/grupos")
        com = c.get("/api/whatsapp/grupos", params={"forcar": "1"})

    assert sem.status_code == 200 and com.status_code == 200
    assert falso.forcar_recebido == [False, True]
    # payload intacto
    assert com.json() == {
        "grupos": [{"group_jid": "1@g.us", "nome": "Grupo A", "participantes": 2, "foto_url": None}],
        "mock": False,
        "erro": None,
        "detalhe": None,
    }


# --- guarda AST: ninguem contorna o cache -----------------------------------

def _arquivos_app():
    for arquivo in sorted(APP_DIR.rglob("*.py")):
        yield arquivo.relative_to(BACKEND_DIR).as_posix(), ast.parse(
            arquivo.read_text(encoding="utf-8")
        )


def test_fetchallgroups_so_no_service():
    onde = {
        nome
        for nome, tree in _arquivos_app()
        for no in ast.walk(tree)
        if isinstance(no, ast.Constant)
        and isinstance(no.value, str)
        and "fetchAllGroups" in no.value
    }
    assert onde == {"app/services/whatsapp.py"}


def test_listar_grupos_so_chamado_no_router():
    onde = {
        nome
        for nome, tree in _arquivos_app()
        for no in ast.walk(tree)
        if isinstance(no, ast.Call)
        and isinstance(no.func, ast.Attribute)
        and no.func.attr == "listar_grupos"
    }
    assert onde == {"app/routers/whatsapp.py"}
