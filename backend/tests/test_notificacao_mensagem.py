"""A MENSAGEM de alerta que chega no celular do gestor (lote de 12/08/2026).

Ele recebeu isto, e nao entendeu (com razao: ele e leigo em codigo):

    [Nous] Call marcada como no show
    Lead. Rachell
    Motivo. call 4dcbe4f2-c6b4-4569-8a6d-76fc337dfb1a estava em estado pre-call
    e data_hora ja passou. Marcada como no_show apenas para a metrica.

E recebeu no MESMO MINUTO da ficha do veredito, que ja dizia a mesma coisa em
portugues e ainda trazia o codigo pra agir. Duas mensagens, um fato.

Guardas deste arquivo:
    - a mensagem nao carrega UUID, nome de coluna nem nome de estado interno;
    - a hora sai no fuso de Brasilia (o banco guarda UTC);
    - quando a ficha ja saiu pelo chip B, o alerta CALA (e so cala quando o
      destino e o mesmo numero);
    - o cron das 08h55 CHAMA esse silenciador (a guarda do callsite, D5): sem
      ela, apagar a chamada la em `scheduler/remarcacao.py` devolvia a
      duplicata com a suite inteira verde.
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
from app.services.agente import notificacao  # noqa: E402
from app.services import texto_humano  # noqa: E402
from app.services.scheduler import remarcacao  # noqa: E402


CALL_ID = uuid.UUID("4dcbe4f2-c6b4-4569-8a6d-76fc337dfb1a")

# O dia do print, 10h40 em Brasilia (13h40 UTC). `texto_humano.quando_br` le o
# relogio real pra dizer "ontem"/"hoje": sem prender o relogio, o teste da hora
# so bate no dia do print (e, das 21h em diante, o UTC ja virou o dia seguinte).
AGORA = datetime(2026, 8, 12, 13, 40, tzinfo=timezone.utc)


class _RelogioDoPrint(datetime):
    @classmethod
    def now(cls, tz=None):
        return AGORA.astimezone(tz) if tz else AGORA.replace(tzinfo=None)

# O repo do Nous e SANITIZADO (sem IP, telefone ou email, inclusive em teste e
# em doc). Numero de teste com forma de telefone brasileiro de verdade e
# exatamente o padrao que a regra existe pra impedir, entao aqui so entra numero
# que ninguem consegue discar. Os dois primeiros sao o MESMO numero escrito de
# duas formas: e assim que se prova que a comparacao e por digito, e que um
# `+55` a mais nao vira mensagem duplicada.
NUMERO_DE_TESTE = "5500000000000"
NUMERO_DE_TESTE_FORMATADO = "+55 00 00000-0000"
NUMERO_DE_TESTE_OUTRO = "5500000000009"


class _Alerta:
    def __init__(self, tipo: str, payload: dict[str, Any] | None = None) -> None:
        self.id = uuid.uuid4()
        self.tipo = tipo
        self.payload = payload or {}
        self.notificado_em: datetime | None = None


class _Call:
    def __init__(self, data_hora: datetime) -> None:
        self.id = CALL_ID
        self.data_hora = data_hora


class _Lead:
    def __init__(self, nome: str) -> None:
        self.nome = nome


class _DbFalso:
    def __init__(self) -> None:
        self.commits = 0

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        pass


# ---------------------------------------------------------------------------
# D3: nada de id, coluna ou estado interno na mensagem
# ---------------------------------------------------------------------------


@pytest.fixture
def relogio_do_print(monkeypatch):
    monkeypatch.setattr(texto_humano, "datetime", _RelogioDoPrint)


def test_mensagem_de_no_show_nao_leva_uuid_nem_nome_de_coluna(relogio_do_print):
    """A frase literal do print. Mata a mutacao: imprimir o motivo cru."""
    alerta = _Alerta(
        "no_show_marcado",
        {
            "motivo": (
                f"call {CALL_ID} estava em estado pré-call e data_hora ja passou. "
                "Marcada como no_show apenas para a metrica."
            )
        },
    )
    ontem_15h_br = AGORA.replace(hour=18, minute=0) - timedelta(days=1)

    texto = notificacao._formatar_mensagem(alerta, _Call(ontem_15h_br), _Lead("Rachell"))

    assert str(CALL_ID) not in texto, "UUID cru no WhatsApp de quem le no celular"
    assert "4dcbe4f2" not in texto
    assert "data_hora" not in texto, "nome de coluna do banco vazou"
    assert "no_show" not in texto, "nome de estado interno vazou"
    assert "Rachell" in texto


def test_hora_da_call_sai_em_brasilia_e_com_nome_do_dia(relogio_do_print):
    """Call das 15h BR e gravada 18h UTC: ele confere contra a agenda dele."""
    ontem_15h_br = AGORA.replace(hour=18, minute=0) - timedelta(days=1)

    texto = notificacao._formatar_mensagem(
        _Alerta("no_show_marcado"), _Call(ontem_15h_br), _Lead("Rachell"),
    )

    assert "Call. ontem 15h00" in texto, f"hora fora do fuso dele: {texto}"


def _motivos_do_repo() -> list[tuple[str, int, str]]:
    """Todo texto que vira `payload['motivo']` ou variavel `motivo` em app/.

    Varredura AST (mesma escola do `tests/test_boot.py`): roda so com stdlib e
    nao depende de nenhum caminho ser executado pra achar o vazamento.
    """
    achados: list[tuple[str, int, str]] = []
    for arquivo in sorted((BACKEND_DIR / "app").rglob("*.py")):
        if "__pycache__" in arquivo.parts:
            continue
        try:
            arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
        except SyntaxError:  # pragma: no cover - arquivo quebrado tem teste proprio
            continue
        for no in ast.walk(arvore):
            valores = []
            if isinstance(no, ast.Dict):
                valores = [
                    v for k, v in zip(no.keys, no.values)
                    if isinstance(k, ast.Constant) and k.value == "motivo"
                ]
            elif isinstance(no, ast.Assign):
                valores = [
                    no.value for alvo in no.targets
                    if isinstance(alvo, ast.Name) and alvo.id == "motivo"
                ]
            for valor in valores:
                achados.append(
                    (
                        str(arquivo.relative_to(BACKEND_DIR)),
                        getattr(valor, "lineno", 0),
                        ast.unparse(valor),
                    )
                )
    return achados


def test_nenhum_motivo_de_alerta_interpola_id():
    """O `motivo` termina na linha "Motivo." do WhatsApp dele: id nao entra ali.

    A limpeza no ultimo metro (`texto_humano.sem_jargao`) e a rede; esta
    varredura e a regra: o id nao deveria nem ser escrito, porque o alerta ja
    tem a coluna `call_id` e a tela mostra a call inteira.
    """
    vazando = [
        f"{arquivo}:{linha}: {trecho[:120]}"
        for arquivo, linha, trecho in _motivos_do_repo()
        if ".id" in trecho
    ]

    assert not vazando, "motivo de alerta carregando id pra mensagem:\n" + "\n".join(vazando)


def test_alerta_sem_call_continua_saindo():
    """Chip caido nao tem call. A mensagem nao pode morrer por causa disso."""
    texto = notificacao._formatar_mensagem(
        _Alerta("chip_desconectado", {"motivo": "Chip do WhatsApp sem conexao ha 12 minutos"}),
        None,
        None,
    )

    assert "Chip do WhatsApp desconectado" in texto
    assert "Call." not in texto


# ---------------------------------------------------------------------------
# D4: uma mensagem por CAUSA, nunca uma por sintoma
# ---------------------------------------------------------------------------


@pytest.fixture
def mesmo_numero(monkeypatch):
    monkeypatch.setenv("ALERT_WHATSAPP_NUMBER", NUMERO_DE_TESTE)
    monkeypatch.setenv("OPERADOR_NUMERO", NUMERO_DE_TESTE_FORMATADO)


def test_ficha_do_veredito_cala_o_alerta_gemeo(mesmo_numero):
    """As 08h55 ele recebia a ficha E o alerta no mesmo minuto.

    Mata a mutacao: parar de carimbar o alerta quando a ficha sai. Sem o
    carimbo, `renotificar_pendentes` pesca o alerta 30s depois e repete o fato.
    """
    alerta = _Alerta("no_show_marcado")
    db = _DbFalso()

    calou = notificacao.marcar_avisado_por_outro_canal(
        db, alerta, canal="ficha_veredito_operador",
    )

    assert calou is True
    assert alerta.notificado_em is not None, "o retry vai reenviar isto em 30 segundos"
    assert alerta.payload.get("avisado_por") == "ficha_veredito_operador"
    assert db.commits == 1


def test_nao_cala_quando_o_alerta_vai_pra_outro_numero(monkeypatch):
    """Se um dia o alerta for pro plantao e a ficha pro celular dele, calar
    aqui abriria um buraco no plantao. Nao e duplicidade: sao dois destinos."""
    monkeypatch.setenv("ALERT_WHATSAPP_NUMBER", NUMERO_DE_TESTE_OUTRO)
    monkeypatch.setenv("OPERADOR_NUMERO", NUMERO_DE_TESTE)
    alerta = _Alerta("no_show_marcado")
    db = _DbFalso()

    calou = notificacao.marcar_avisado_por_outro_canal(db, alerta, canal="ficha")

    assert calou is False
    assert alerta.notificado_em is None, "o plantao ficou sem o alerta"


def test_alerta_ja_notificado_nao_e_recarimbado(mesmo_numero):
    alerta = _Alerta("no_show_marcado")
    alerta.notificado_em = datetime.now(timezone.utc)
    db = _DbFalso()

    assert notificacao.marcar_avisado_por_outro_canal(db, alerta, canal="ficha") is False
    assert db.commits == 0


def test_silenciar_nunca_levanta(mesmo_numero):
    """Ela roda dentro do cron diario: excecao aqui mataria o processamento."""
    class _DbQueQuebra(_DbFalso):
        def commit(self) -> None:
            raise RuntimeError("banco caiu no meio")

    assert notificacao.marcar_avisado_por_outro_canal(
        _DbQueQuebra(), _Alerta("no_show_marcado"), canal="ficha",
    ) is False


# ---------------------------------------------------------------------------
# D5: a guarda do CALLSITE (o conserto das 08h55 mora em outro arquivo)
# ---------------------------------------------------------------------------
#
# Os testes acima provam a FUNCAO que cala o alerta. Nenhum deles provava que o
# cron das 08h55 continua CHAMANDO ela: trocar a chamada em
# `services/scheduler/remarcacao.py` por `pass` deixava a suite inteira verde e
# a duplicata voltava pro celular do gestor. Este bloco fecha esse buraco pelo
# COMPORTAMENTO: roda o cron sem veredito com a ficha entregue e depois roda o
# retry de verdade em cima do alerta que ele criou.


class _DbDoCron(_DbFalso):
    """Sessao do cron: call virgem, sem cadencia pendente pra encerrar.

    `scalar` None = a call ainda nao tem tentativa (passa pelo trinco de
    idempotencia); `scalars` vazio = nao ha macro nem lembrete pra descartar.
    """

    def __init__(self) -> None:
        super().__init__()
        self.adicionados: list[Any] = []

    def scalar(self, *_a: Any, **_kw: Any) -> Any:
        return None

    def scalars(self, *_a: Any, **_kw: Any) -> list[Any]:
        return []

    def add(self, objeto: Any) -> None:
        # O id nasce no banco (default da coluna); aqui ele e sorteado na mao
        # so pra que o alerta tenha a mesma cara de um alerta gravado quando o
        # retry for atras dele.
        if getattr(objeto, "id", None) is None:
            objeto.id = uuid.uuid4()
        self.adicionados.append(objeto)

    def refresh(self, _objeto: Any) -> None:
        pass


class _DbDoRetry:
    """Emula o UNICO filtro que decide a duplicata: `notificado_em IS NULL`.

    E o mesmo `where` do `renotificar_pendentes`. Escrito a mao porque aqui nao
    existe Postgres: alerta carimbado nao aparece pro retry, alerta sem carimbo
    aparece, que e exatamente a diferenca entre uma mensagem e duas.
    """

    def __init__(self, alertas: list[Any]) -> None:
        self._alertas = list(alertas)

    def scalars(self, *_a: Any, **_kw: Any) -> list[Any]:
        return [a for a in self._alertas if a.notificado_em is None]

    def close(self) -> None:
        pass


class _CallDoCron:
    """So o que `_processar_call` le e escreve numa call."""

    def __init__(self) -> None:
        self.id = CALL_ID
        self.lead_id = None
        self.estado = "confirmada"
        self.no_show_em = None
        self.data_hora = datetime.now(timezone.utc) - timedelta(hours=12)


def _rodar_cron_sem_veredito(monkeypatch) -> tuple[list[Any], list[Any]]:
    """Cron das 08h55 com a ficha do chip B ENTREGUE. Devolve (fichas, alertas).

    A ficha em si e trocada por um gravador de proposito: o que esta sob teste e
    o que acontece DEPOIS que ela sai, e montar Evolution, portao e operador
    inteiros aqui so mediria outra coisa.
    """
    fichas: list[Any] = []

    def _ficha_entregue(_db: Any, _call: Any, alerta: Any) -> bool:
        fichas.append(alerta)
        return True

    monkeypatch.setattr(remarcacao, "_pedir_veredito_ao_operador", _ficha_entregue)

    db = _DbDoCron()
    remarcacao._processar_call(
        db,
        _CallDoCron(),
        macros=[],
        agora=datetime.now(timezone.utc),
        resultado=remarcacao.ResultadoRemarcacao(),
        fonte="detectar_no_shows",
        criar_tentativas=False,
    )
    return fichas, [o for o in db.adicionados if isinstance(o, AlertaHumano)]


def test_cron_das_0855_carimba_o_alerta_quando_a_ficha_sai(monkeypatch, mesmo_numero):
    """Sem o carimbo, o retry de 30s pesca o alerta e repete o fato."""
    fichas, alertas = _rodar_cron_sem_veredito(monkeypatch)

    assert len(fichas) == 1, "a ficha do veredito deixou de sair pelo chip B"
    assert len(alertas) == 1, "o cron deixou de criar o alerta de no show"
    assert alertas[0].notificado_em is not None, (
        "o alerta ficou sem carimbo: `renotificar_pendentes` manda a segunda "
        "mensagem no mesmo minuto (a duplicata das 08h55)"
    )
    assert alertas[0].payload.get("avisado_por") == "ficha_veredito_operador"


def test_o_retry_de_30s_nao_manda_a_segunda_mensagem(monkeypatch, mesmo_numero):
    """A prova pelo comportamento: o retry REAL roda e nao acha nada pra mandar.

    Uma mensagem por CAUSA, nunca uma por sintoma. Quem sobrevive e a ficha:
    ela e a unica que ele consegue RESPONDER.
    """
    _fichas, alertas = _rodar_cron_sem_veredito(monkeypatch)

    reenviados: list[Any] = []

    def _fake_notificar(alerta_id: Any, db: Any = None) -> Any:
        reenviados.append(alerta_id)
        return SimpleNamespace(status="enviado", detalhe="")

    monkeypatch.setattr(notificacao, "notificar_alerta", _fake_notificar)

    notificacao.renotificar_pendentes(db=_DbDoRetry(alertas))

    assert reenviados == [], (
        "o gestor recebeu DUAS mensagens sobre a mesma call no mesmo minuto: "
        "a ficha do veredito e o alerta reenviado pelo retry"
    )
