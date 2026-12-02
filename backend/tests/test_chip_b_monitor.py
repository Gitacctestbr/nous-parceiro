"""D1: sondagem do chip B, a instancia de alerta (services/chip_monitor.py).

Chip B com 401 nao emite connection.update nenhum (instancia invalida ou
apagada): so a sondagem enxerga a queda. Offline por CHIP_ALERTA_OFFLINE_APOS_S
(10 min) ou mais = 1 AlertaHumano por queda (tipo `outro`, payload com
fonte='chip_monitor_alerta') + 1 aviso pela cadeia out-of-band (tenta o B,
pula a webhook vazia, entrega pelo chip A). Polls seguintes nao criam 2o; o
alerta aberto no banco sobrevive a restart; voltar online resolve.
ALERT_EVOLUTION_INSTANCE vazia (kill switch) = nenhum HTTP.

Nenhum teste faz HTTP: cliente e banco falsos, bomba em httpx.Client.
"""
from __future__ import annotations

import ast
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import BACKEND_DIR, exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi", "anthropic", "httpx")

from app.models.alerta_humano import AlertaHumano  # noqa: E402
from app.services import chip_monitor as cm  # noqa: E402
from app.services import whatsapp as wa  # noqa: E402
from app.services.agente import notificacao  # noqa: E402
from app.services.whatsapp import StatusInstancia  # noqa: E402


# Sanitizacao do repo: numero com forma de telefone BR mas claramente ficticio.
NUMERO_DE_ALERTA = "55" + "0" * 11
CHIP_B = "chip-b"
DEZ_MIN = 600
CINCO_MIN = 300

OFFLINE_401 = StatusInstancia(
    state="desconhecido", conectado=False, mock=False, erro="api key invalida (401/403)",
)
ONLINE = StatusInstancia(state="open", conectado=True, mock=False, erro=None)
MOCK = StatusInstancia(state="open", conectado=True, mock=True, erro=None)


def _boom(*_a: Any, **_k: Any) -> None:
    raise AssertionError("HTTP real disparado num teste: proibido")


class _ClienteFalso:
    def __init__(self, status: StatusInstancia) -> None:
        self.status = status
        self.sondagens = 0

    def get_instance_state(self) -> StatusInstancia:
        self.sondagens += 1
        return self.status


class _Banco:
    """Linhas de alerta_humano que sobrevivem entre sessoes (e entre 'restarts')."""

    def __init__(self) -> None:
        self.alertas: list[AlertaHumano] = []


class _DbFalso:
    def __init__(self, banco: _Banco) -> None:
        self.banco = banco

    def scalar(self, stmt: Any) -> Any:
        sql = str(stmt)
        params = stmt.compile().params
        # A pergunta certa: alerta `outro` aberto carimbado com a fonte do monitor.
        assert "FROM alerta_humano" in sql
        assert "alerta_humano.resolvido_em IS NULL" in sql
        assert "alerta_humano.payload ->>" in sql
        assert "fonte" in params.values() and cm.FONTE_CHIP_ALERTA in params.values()
        so_o_id = "," not in sql.split("FROM", 1)[0]
        for a in self.banco.alertas:
            if (
                a.resolvido_em is None
                and a.tipo == "outro"
                and (a.payload or {}).get("fonte") == cm.FONTE_CHIP_ALERTA
            ):
                return a.id if so_o_id else a
        return None

    def add(self, obj: AlertaHumano) -> None:
        obj.id = uuid.uuid4()
        self.banco.alertas.append(obj)

    def commit(self) -> None:
        pass

    def close(self) -> None:
        pass


AGORA = datetime(2026, 10, 9, 12, 0, tzinfo=timezone.utc)


class _RelogioDeParede(datetime):
    """`datetime` cujo `now` anda junto com o monotonico falso do cenario."""

    deslocamento_s = [0.0]

    @classmethod
    def now(cls, tz=None):
        t = AGORA + timedelta(seconds=cls.deslocamento_s[0])
        return t.astimezone(tz) if tz else t.replace(tzinfo=None)


class _Cenario:
    def __init__(self, monkeypatch) -> None:
        self.banco = _Banco()
        self.cliente = _ClienteFalso(OFFLINE_401)
        self.relogio = [1000.0]
        self.avisos: list[str] = []
        self.oob_sucesso = True
        # O que a cadeia OOB enxerga no alerta NO MOMENTO da chamada: e nessa
        # janela que o renotificar_pendentes (outra thread, 30 s) poderia ler.
        self.carimbado_durante_oob: list[bool] = []
        _RelogioDeParede.deslocamento_s[0] = 0.0
        monkeypatch.setattr(cm, "SessionLocal", lambda: _DbFalso(self.banco))
        monkeypatch.setattr(cm, "get_alert_evolution_client", lambda: self.cliente)
        monkeypatch.setattr(cm.time_mod, "monotonic", lambda: self.relogio[0])
        monkeypatch.setattr(cm, "datetime", _RelogioDeParede)
        monkeypatch.setattr(notificacao, "enviar_alerta_out_of_band", self._oob)

    def _oob(self, texto: str) -> notificacao.ResultadoAlertaOOB:
        self.avisos.append(texto)
        if self.banco.alertas:
            self.carimbado_durante_oob.append(self.banco.alertas[-1].notificado_em is not None)
        return notificacao.ResultadoAlertaOOB(
            sucesso=self.oob_sucesso,
            canal="chip_principal" if self.oob_sucesso else "nenhum",
            wa_message_id=None, mock=False, tentativas=[], detalhe="teste",
        )

    def avanca(self, segundos: float) -> None:
        self.relogio[0] += segundos
        _RelogioDeParede.deslocamento_s[0] += segundos

    def sondar(self) -> dict:
        return cm.verificar_chip_alerta()

    def restart(self) -> None:
        """Processo reiniciou: a memoria do monitor zera, o banco fica."""
        cm._offline_desde_mono_alerta = None
        cm._offline_desde_utc_alerta = None

    def cai_por_10_min(self) -> dict:
        self.sondar()
        self.avanca(CINCO_MIN)
        self.sondar()
        self.avanca(CINCO_MIN)
        return self.sondar()


@pytest.fixture(autouse=True)
def estado_limpo(monkeypatch):
    """Estado global do monitor zerado e envs fixas (nunca do shell); rede proibida."""
    monkeypatch.setattr(cm, "_offline_desde_mono_alerta", None)
    monkeypatch.setattr(cm, "_offline_desde_utc_alerta", None)
    monkeypatch.setattr(cm, "_offline_desde_mono", None)
    monkeypatch.setattr(cm, "_offline_desde_utc", None)
    monkeypatch.setenv("ALERT_EVOLUTION_INSTANCE", CHIP_B)
    monkeypatch.setenv("ALERT_WHATSAPP_NUMBER", NUMERO_DE_ALERTA)
    monkeypatch.delenv("ALERT_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("CHIP_ALERTA_OFFLINE_APOS_S", raising=False)
    monkeypatch.setattr(wa.httpx, "Client", _boom)


@pytest.fixture
def cenario(monkeypatch) -> _Cenario:
    return _Cenario(monkeypatch)


# --- kill switch e mock ----------------------------------------------------

def test_instancia_vazia_nao_faz_http_nenhum(cenario, monkeypatch):
    monkeypatch.setenv("ALERT_EVOLUTION_INSTANCE", "")
    cenario.cliente.status = OFFLINE_401
    for _ in range(3):
        r = cenario.sondar()
        cenario.avanca(CINCO_MIN)
    assert cenario.cliente.sondagens == 0
    assert r["offline"] is False and "pulado" in r
    assert cenario.banco.alertas == [] and cenario.avisos == []


def test_mock_nao_conta_como_queda(cenario):
    cenario.cliente.status = MOCK
    r = cenario.cai_por_10_min()
    assert r["offline"] is False
    assert cenario.banco.alertas == [] and cenario.avisos == []


# --- queda: 1 alerta e 1 aviso por queda ------------------------------------

def test_offline_por_menos_de_10_min_so_observa(cenario):
    r = cenario.sondar()
    assert r["offline"] is True and "alerta" not in r
    cenario.avanca(DEZ_MIN - 1)
    r = cenario.sondar()
    assert r["offline_s"] == DEZ_MIN - 1 and "alerta" not in r
    assert cenario.cliente.sondagens == 2
    assert cenario.banco.alertas == [] and cenario.avisos == []


def test_offline_por_10_min_cria_1_alerta_e_1_aviso(cenario):
    r = cenario.cai_por_10_min()
    assert r["alerta"] == "criado"
    assert len(cenario.banco.alertas) == 1
    alerta = cenario.banco.alertas[0]
    assert alerta.tipo == "outro"
    assert alerta.call_id is None
    assert alerta.payload["fonte"] == cm.FONTE_CHIP_ALERTA
    assert alerta.payload["instancia"] == CHIP_B
    assert alerta.payload["erro"] == OFFLINE_401.erro
    assert alerta.payload["offline_desde"]
    # Aviso entregue: carimbado, senao o renotificar_pendentes repetiria em 30 s.
    assert alerta.notificado_em is not None
    assert len(cenario.avisos) == 1
    assert CHIP_B in cenario.avisos[0] and "10 minutos" in cenario.avisos[0]


def test_polls_seguintes_nao_criam_segundo_alerta(cenario):
    cenario.cai_por_10_min()
    for _ in range(5):
        cenario.avanca(CINCO_MIN)
        r = cenario.sondar()
        assert r["alerta"] == "ja_existia"
    assert len(cenario.banco.alertas) == 1
    assert len(cenario.avisos) == 1


def test_restart_com_alerta_aberto_nao_duplica(cenario):
    cenario.cai_por_10_min()
    cenario.restart()
    r = cenario.cai_por_10_min()
    assert r["alerta"] == "ja_existia"
    assert len(cenario.banco.alertas) == 1
    assert len(cenario.avisos) == 1


def test_alerta_ja_esta_carimbado_enquanto_a_cadeia_oob_roda(cenario):
    """Janela fechada: o renotificar_pendentes (outra thread, a cada 30 s) nao
    pode achar o alerta sem carimbo durante o HTTP da cadeia e mandar 2x."""
    cenario.cai_por_10_min()
    assert cenario.carimbado_durante_oob == [True]
    assert cenario.banco.alertas[0].notificado_em is not None


def test_aviso_que_falhou_deixa_o_alerta_para_o_retry(cenario):
    cenario.oob_sucesso = False
    cenario.cai_por_10_min()
    alerta = cenario.banco.alertas[0]
    # Carimbado durante a tentativa (janela fechada) e devolvido ao retry depois.
    assert cenario.carimbado_durante_oob == [True]
    assert alerta.notificado_em is None
    assert len(cenario.avisos) == 1


# --- volta: resolve ---------------------------------------------------------

def test_volta_online_resolve_e_avisa_uma_vez(cenario):
    cenario.cai_por_10_min()
    cenario.cliente.status = ONLINE
    cenario.avanca(CINCO_MIN)
    r = cenario.sondar()
    assert r["offline"] is False and r["recuperado"] is True
    alerta = cenario.banco.alertas[0]
    assert alerta.resolvido_em is not None
    assert alerta.payload["fora_por_min"] == 15
    assert len(cenario.avisos) == 2 and "RECONECTADO" in cenario.avisos[1]
    assert cm._offline_desde_mono_alerta is None
    # Seguir online: nada muda, nenhum aviso novo.
    for _ in range(3):
        cenario.avanca(CINCO_MIN)
        r = cenario.sondar()
        assert "recuperado" not in r
    assert len(cenario.avisos) == 2


def test_volta_online_depois_de_restart_tambem_resolve(cenario):
    cenario.cai_por_10_min()
    cenario.restart()
    cenario.cliente.status = ONLINE
    r = cenario.sondar()
    assert r["recuperado"] is True
    assert cenario.banco.alertas[0].resolvido_em is not None
    assert len(cenario.avisos) == 2


def test_segunda_queda_gera_alerta_novo(cenario):
    cenario.cai_por_10_min()
    cenario.cliente.status = ONLINE
    cenario.sondar()
    cenario.cliente.status = OFFLINE_401
    cenario.cai_por_10_min()
    assert len(cenario.banco.alertas) == 2
    assert cenario.banco.alertas[0].resolvido_em is not None
    assert cenario.banco.alertas[1].resolvido_em is None
    assert len(cenario.avisos) == 3


def test_sondagem_nunca_levanta(cenario, monkeypatch):
    monkeypatch.setattr(cm, "get_alert_evolution_client", _boom)
    r = cenario.sondar()
    assert "erro" in r


# --- a cadeia out-of-band de verdade: tenta o B, pula webhook vazia, entrega pelo A

def test_cadeia_oob_pula_webhook_vazia_e_entrega_pelo_chip_a(monkeypatch):
    class _ChipB:
        def send_text(self, _numero: str, _texto: str) -> Any:
            return SimpleNamespace(erro="api key invalida (401/403)", wa_message_id=None, mock=False)

    class _ChipA:
        def send_text(self, _numero: str, _texto: str) -> Any:
            return SimpleNamespace(erro=None, wa_message_id="WA1", mock=False)

    monkeypatch.setattr(notificacao, "get_alert_evolution_client", lambda: _ChipB())
    monkeypatch.setattr(notificacao, "EvolutionClient", lambda *a, **k: _ChipA())
    r = notificacao.enviar_alerta_out_of_band("[Nous] teste")
    assert r.sucesso is True and r.canal == "chip_principal"
    assert r.tentativas[0].startswith("instancia_alerta: api key invalida")
    assert "webhook: pulado (ALERT_WEBHOOK_URL vazia)" in r.tentativas
    assert r.tentativas[-1] == "chip_principal: ok"


# --- o job em app/main.py --------------------------------------------------

ID_DO_JOB = "chip_alerta_check"


def _add_job_do_chip_b() -> dict[str, ast.expr]:
    """Argumentos do `add_job` real em app/main.py, por AST (o lifespan so roda
    com a aplicacao de pe; mesmo padrao do teste do boletim)."""
    arvore = ast.parse((BACKEND_DIR / "app" / "main.py").read_text(encoding="utf-8"))
    for no in ast.walk(arvore):
        if not isinstance(no, ast.Call):
            continue
        chaves = {k.arg: k.value for k in no.keywords if k.arg}
        alvo = chaves.get("id")
        if isinstance(alvo, ast.Constant) and alvo.value == ID_DO_JOB:
            chaves["func"] = no.args[0]
            return chaves
    pytest.fail(f"nao achei o add_job do job {ID_DO_JOB!r} em app/main.py")


def test_job_de_5_em_5_min_registrado_no_main():
    chaves = _add_job_do_chip_b()
    assert isinstance(chaves["func"], ast.Name) and chaves["func"].id == "_job_chip_alerta"
    gatilho = chaves["trigger"]
    assert isinstance(gatilho, ast.Call) and gatilho.func.id == "IntervalTrigger"
    minutos = {k.arg: k.value for k in gatilho.keywords}["minutes"]
    assert isinstance(minutos, ast.Constant) and minutos.value == 5
    assert chaves["max_instances"].value == 1
    assert chaves["coalesce"].value is True


def test_wrapper_do_job_engole_excecao_com_logger_exception():
    """Mesmo padrao dos jobs vizinhos: try/except + logger.exception."""
    arvore = ast.parse((BACKEND_DIR / "app" / "main.py").read_text(encoding="utf-8"))
    defs = [
        no for no in ast.walk(arvore)
        if isinstance(no, ast.FunctionDef) and no.name == "_job_chip_alerta"
    ]
    assert len(defs) == 1
    corpo = defs[0].body
    tentativa = next(no for no in corpo if isinstance(no, ast.Try))
    fonte = ast.unparse(tentativa)
    assert "chip_monitor.verificar_chip_alerta()" in fonte
    assert "except Exception" in fonte and "logger.exception(" in fonte
    # INFO so quando ha fato novo (criado/recuperado), nao a cada 5 min em `ja_existia`.
    assert "== 'criado'" in fonte and "'recuperado'" in fonte
