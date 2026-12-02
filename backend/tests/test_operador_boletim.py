"""AS GUARDAS DO LOTE DE 12/08/2026: o que chega no celular do gestor.

═══════════════════════════════════════════════════════════════════════════
POR QUE ESTE ARQUIVO EXISTE
═══════════════════════════════════════════════════════════════════════════

O gestor mandou print de duas mensagens do Nous e perguntou, com razao, "o
que está acontecendo aqui?". Estavam certas tecnicamente e ilegíveis pra ele:

    "As falhas de envio pararam às 10h40. Duraram 43670 min."
    "Ainda tem 12 mensagens passadas da hora na fila."
    "Motivo. call 4dcbe4f2-... estava em estado pre-call e data_hora ja passou."

E, no mesmo dia, ele respondeu "2" às 05h49 pra uma pergunta das 20h13 e o
sistema fingiu que não entendeu: a janela de resposta tinha vencido calada.

O histórico deste projeto é claro: trava sem teste é desfeita no deploy
seguinte e ninguém nota (o `--reload` foi removido em 02/06 depois de seis
dias de operação parada, voltou sozinho e teve que ser rechaçado em 12/08).
Por isso cada correção do lote virou uma guarda aqui, e cada guarda foi
provada desfazendo a correção numa cópia e conferindo o vermelho.

═══════════════════════════════════════════════════════════════════════════
AS 8 GUARDAS
═══════════════════════════════════════════════════════════════════════════

    G1  "1"/"2" DENTRO da janela nova continua executando.
    G2  "1"/"2" FORA da janela devolve TEXTO explicando (nunca None, nunca o
        cardápio do porteiro), e o texto oferece uma saída que o porteiro
        SABE ler (conferida contra o parser real).
    G3  "1"/"2" sem pergunta NENHUMA aberta continua devolvendo None (cai no
        porteiro). É o caso que não pode regredir junto com o G2.
    G4  Duas perguntas abertas LISTAM e pedem o nome, nunca chutam a mais
        recente (chutar marca no show do lead errado: 6 cobranças pra quem
        compareceu).
    G5  Duração de incidente em português de gente ("1h30", "30 dias").
    G6  Incidente não conta alerta velho além do horizonte (o "43670 min").
    G7  Contador de fila atrasada ignora call com envios pausados (as "12").
    G8  VARREDURA: nenhuma mensagem que sai pro WhatsApp dele carrega UUID ou
        nome de coluna do banco.

Nenhum teste toca banco, Evolution ou VPS: o banco é de mentira e guarda o
SQL recebido, o resto é texto puro.

Rodar: cd backend && python3 -m pytest -q tests/test_operador_boletim.py
"""
from __future__ import annotations

import ast
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from tests.conftest import BACKEND_DIR, exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi", "anthropic", "httpx")

from app.services import texto_humano  # noqa: E402
from app.services.agente import notificacao  # noqa: E402
from app.services.operador import iniciativas, porteiro, resolver, saida  # noqa: E402


BR = ZoneInfo("America/Sao_Paulo")

# O dia do print. 10h40 BR = 13h40 UTC.
DIA = datetime(2026, 8, 12, tzinfo=BR).date()
AGORA = datetime(2026, 8, 12, 13, 40, tzinfo=timezone.utc)

CALL_A = "4dcbe4f2-c6b4-4569-8a6d-76fc337dfb1a"  # o UUID que apareceu no print
CALL_B = "9b1f0a52-7c33-4a10-9f21-0c5b8e77d411"

# O motivo exato que vazou pro celular dele, guardado como veneno de teste:
# tem UUID, nome de coluna (`data_hora`) e estado interno (`no_show`) juntos.
MOTIVO_ENVENENADO = (
    f"call {CALL_A} estava em estado pre-call e data_hora ja passou. "
    "Marcada como no_show apenas para a metrica."
)


# ---------------------------------------------------------------------------
# Aparelhagem: banco de mentira (nenhum teste do Nous fala com Postgres)
# ---------------------------------------------------------------------------


class _LeadFalso:
    def __init__(self, nome: str | None = "Fabiana Prado") -> None:
        self.nome = nome


class _CallFalsa:
    """Só o que os módulos leem da call: id, estado, horário e o lead."""

    def __init__(
        self,
        call_id: str,
        data_hora: datetime,
        *,
        nome: str | None = "Fabiana Prado",
        estado: str = "confirmada",
    ) -> None:
        self.id = call_id
        self.data_hora = data_hora.astimezone(timezone.utc)
        self.estado = estado
        self.lead = _LeadFalso(nome)
        self.envios_pausados_em = None


class _AlertaFalso:
    def __init__(
        self, tipo: str, created_at: datetime, *, motivo: str = "",
    ) -> None:
        self.tipo = tipo
        self.created_at = created_at
        self.payload = {"motivo": motivo} if motivo else {}
        self.notificado_em = None


class _DbFalso:
    """Sessão suficiente pros três caminhos, e que GUARDA o SQL recebido.

    Guardar o SQL é o que permite provar um FILTRO (o horizonte do incidente, o
    corte de fila pausada) sem um Postgres na frente: um banco de mentira
    devolve o que o teste mandar, então só o texto da consulta prova que a
    condição continua lá.
    """

    def __init__(
        self,
        *,
        ledger: list[tuple[str, datetime]] | None = None,
        calls: list[_CallFalsa] | None = None,
        scalars: list[Any] | None = None,
        scalar: Any = None,
        lotes: list[list[Any]] | None = None,
    ) -> None:
        self._ledger = ledger or []
        self._calls = {str(c.id): c for c in (calls or [])}
        self._scalars = scalars or []
        self._scalar = scalar
        self._lotes = list(lotes) if lotes is not None else None
        self.sqls: list[str] = []
        self.stmts: list[Any] = []

    def _guardar(self, stmt: Any) -> None:
        self.stmts.append(stmt)
        try:
            self.sqls.append(str(stmt))
        except Exception:  # pragma: no cover - statement exótico
            pass

    def execute(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        self._guardar(stmt)
        if self._lotes is not None:
            linhas = self._lotes.pop(0) if self._lotes else []
        else:
            linhas = [
                (alvo, ts.astimezone(timezone.utc)) for alvo, ts in self._ledger
            ]

        class _R:
            def all(self) -> list[Any]:
                return linhas

        return _R()

    def scalars(self, stmt: Any, *_a: Any, **_kw: Any) -> list[Any]:
        self._guardar(stmt)
        return list(self._scalars)

    def scalar(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        self._guardar(stmt)
        return self._scalar

    def get(self, _modelo: Any, chave: Any) -> Any:
        return self._calls.get(str(chave))

    def close(self) -> None:
        pass


def _hora(dia_offset: int, hora: int, minuto: int = 0) -> datetime:
    """Instante em Brasília, contado a partir do dia da call."""
    return datetime(2026, 8, 12, hora, minuto, tzinfo=BR) + timedelta(days=dia_offset)


def _congelar(monkeypatch, agora: datetime) -> None:
    monkeypatch.setattr(iniciativas, "_agora", lambda: agora.astimezone(timezone.utc))


class _RelogioDoPrint(datetime):
    """`datetime` cujo `now` está preso em AGORA: `quando_br` lê o relógio real
    pra decidir "hoje"/"ontem", e sem isto o catálogo só bate no dia do print."""

    @classmethod
    def now(cls, tz=None):
        return AGORA.astimezone(tz) if tz else AGORA.replace(tzinfo=None)


ID_DO_JOB_DO_BOLETIM = "operador_boletim"


def _hora_do_boletim_no_cron() -> tuple[int, int]:
    """(hora, minuto) do boletim, lidos do `add_job` real em `app/main.py`.

    Por AST e não por import: o `CronTrigger` mora dentro do `lifespan`, que só
    roda com a aplicação de pé. Ler o fonte é o jeito de a guarda falar do
    horário DE VERDADE em vez de repetir 07h30 de cabeça.
    """
    arvore = ast.parse((BACKEND_DIR / "app" / "main.py").read_text(encoding="utf-8"))
    for no in ast.walk(arvore):
        if not isinstance(no, ast.Call):
            continue
        chaves = {k.arg: k.value for k in no.keywords if k.arg}
        alvo = chaves.get("id")
        if not (isinstance(alvo, ast.Constant) and alvo.value == ID_DO_JOB_DO_BOLETIM):
            continue
        gatilho = chaves.get("trigger")
        if not isinstance(gatilho, ast.Call):
            break
        horas = {k.arg: k.value for k in gatilho.keywords if k.arg}
        hora = horas.get("hour")
        minuto = horas.get("minute")
        if isinstance(hora, ast.Constant) and isinstance(minuto, ast.Constant):
            return int(hora.value), int(minuto.value)
        break
    pytest.fail(
        f"não achei o CronTrigger do job {ID_DO_JOB_DO_BOLETIM!r} em app/main.py: "
        "se o agendamento mudou de forma, esta guarda precisa acompanhar"
    )


@pytest.fixture
def nao_executa(monkeypatch) -> list[str]:
    """Troca as duas ações por gravadores: nada aqui pode mexer numa call."""
    feitas: list[str] = []

    def _realizada(_db: Any, call: Any) -> str:
        feitas.append(f"realizada:{call.id}")
        return "MARQUEI REALIZADA"

    def _no_show(_db: Any, call: Any) -> str:
        feitas.append(f"no_show:{call.id}")
        return "ABRI A FICHA"

    monkeypatch.setattr(iniciativas, "_marcar_realizada", _realizada)
    monkeypatch.setattr(iniciativas, "_abrir_ficha_no_show", _no_show)
    return feitas


@pytest.fixture
def falado(monkeypatch) -> list[str]:
    """Captura o que teria ido pro WhatsApp dele, sem Evolution nenhuma."""
    ditos: list[str] = []

    def _responder(texto: str, **_kw: Any) -> bool:
        ditos.append(texto)
        return True

    monkeypatch.setattr(saida, "responder", _responder)
    monkeypatch.setattr(iniciativas, "registrar_log", lambda *_a, **_kw: None)
    return ditos


@pytest.fixture(autouse=True)
def _memoria_de_incidente_limpa(monkeypatch):
    """Incidente é estado de MÓDULO: teste que suja mata o vizinho."""
    iniciativas._incidentes.clear()
    monkeypatch.setattr(iniciativas, "_envios_absorvidos_ate", None)
    yield
    iniciativas._incidentes.clear()


# ===========================================================================
# G1 · resposta DENTRO da janela continua funcionando
# ===========================================================================


def test_g1_resposta_1_dentro_da_janela_marca_a_call(monkeypatch, nao_executa):
    """A função nova não pode ter custado o caso comum: call 20h, "1" às 20h20."""
    call = _CallFalsa(CALL_A, _hora(0, 20))
    db = _DbFalso(ledger=[(CALL_A, _hora(0, 20, 13))], calls=[call])
    _congelar(monkeypatch, _hora(0, 20, 20))

    resposta = iniciativas._tratar_resposta(db, "1")

    assert resposta == "MARQUEI REALIZADA"
    assert nao_executa == [f"realizada:{CALL_A}"]


def test_g1_resposta_2_de_madrugada_ainda_abre_a_ficha(monkeypatch, nao_executa):
    """O caso REAL do print: pergunta 20h13, resposta "2" às 05h49 (9h36 depois).

    Com as 6 horas antigas isso caía no vazio. Agora vale até as 08h55, que é o
    instante em que o cron de remarcação assume a call sozinho.
    """
    call = _CallFalsa(CALL_A, _hora(0, 20))
    db = _DbFalso(ledger=[(CALL_A, _hora(0, 20, 13))], calls=[call])
    _congelar(monkeypatch, _hora(1, 5, 49))

    resposta = iniciativas._tratar_resposta(db, "2")

    assert resposta == "ABRI A FICHA"
    assert nao_executa == [f"no_show:{CALL_A}"]


def test_g1_o_ultimo_minuto_da_janela_ainda_vale(monkeypatch, nao_executa):
    """08h54 é dentro, 08h56 é fora: a fronteira é o cron, não um arredondamento."""
    call = _CallFalsa(CALL_A, _hora(0, 20))
    ledger = [(CALL_A, _hora(0, 20, 13))]

    _congelar(monkeypatch, _hora(1, 8, 54))
    assert iniciativas._tratar_resposta(
        _DbFalso(ledger=ledger, calls=[call]), "1"
    ) == "MARQUEI REALIZADA"

    _congelar(monkeypatch, _hora(1, 8, 56))
    assert iniciativas._tratar_resposta(
        _DbFalso(ledger=ledger, calls=[call]), "1"
    ) != "MARQUEI REALIZADA"


def test_g1_a_pergunta_promete_o_prazo_que_o_codigo_aceita():
    """Prometer um prazo diferente do aceito é o defeito original com outra roupa."""
    call = _CallFalsa(CALL_A, _hora(0, 20))

    texto = iniciativas._texto_pergunta(call, _hora(0, 20, 13).astimezone(timezone.utc))
    prazo = iniciativas._prazo_da_resposta(call).astimezone(BR)

    assert f"amanhã {prazo.strftime('%Hh%M')}" in texto
    assert "Responda 1 se ele entrou, 2 se furou." in texto


def test_g1_a_pergunta_nao_inverte_a_ordem_do_boletim_e_do_prazo():
    """O boletim vem ANTES do prazo: a frase não pode prometer o contrário.

    A hora do boletim é lida do agendamento REAL (o `CronTrigger` de
    `app/main.py`), não deste teste: se um dia ele for movido pra depois das
    08h55, a ordem prometida na frase passa a ser verdade e esta guarda avisa
    em vez de mentir junto.
    """
    hora_boletim = _hora_do_boletim_no_cron()
    call = _CallFalsa(CALL_A, _hora(0, 20))
    prazo = iniciativas._prazo_da_resposta(call).astimezone(BR)

    assert hora_boletim < (prazo.hour, prazo.minute), (
        "o boletim passou a rodar depois do prazo: a frase da pergunta precisa "
        "ser reescrita, e esta guarda junto"
    )

    texto = iniciativas._texto_pergunta(call, _hora(0, 20, 13).astimezone(timezone.utc))
    frase = next(p for p in re.split(r"[.\n:;]", texto) if "boletim" in p)

    assert "antes" in frase.lower(), (
        "a frase voltou a oferecer o boletim como consequência do prazo vencer "
        f"(o boletim é {hora_boletim[0]:02d}h{hora_boletim[1]:02d}, o prazo é "
        f"{prazo.strftime('%Hh%M')}): {frase!r}"
    )


# ===========================================================================
# G2 · fora da janela: texto que explica e abre uma saída de verdade
# ===========================================================================


def test_g2_fora_da_janela_devolve_texto_e_nao_none(monkeypatch, nao_executa):
    """Devolver None ali fazia o sistema fingir que não entendia o que ele pediu."""
    call = _CallFalsa(CALL_A, _hora(0, 20))
    db = _DbFalso(ledger=[(CALL_A, _hora(0, 20, 13))], calls=[call])
    _congelar(monkeypatch, _hora(1, 10))

    resposta = iniciativas._tratar_resposta(db, "2")

    assert resposta is not None, "resposta vencida voltou a cair calada no porteiro"
    assert nao_executa == [], "a janela venceu e mesmo assim executou alguma coisa"
    assert "não executei nada" in resposta      # o que ele mais precisa saber
    assert "20h13" in resposta                  # quando eu perguntei
    assert "Fabiana Prado" in resposta          # de qual call eu estava falando


def test_g2_o_texto_nao_e_o_cardapio_do_porteiro(monkeypatch, nao_executa):
    """Cardápio genérico é o sintoma antigo: a resposta tem que citar A call."""
    call = _CallFalsa(CALL_A, _hora(0, 20))
    db = _DbFalso(ledger=[(CALL_A, _hora(0, 20, 13))], calls=[call])
    _congelar(monkeypatch, _hora(1, 10))

    resposta = iniciativas._tratar_resposta(db, "1")

    assert "de ontem 20h" in resposta
    assert "Perguntei às" in resposta


def test_g2_a_saida_sugerida_e_lida_pelo_porteiro_de_verdade():
    """O beco em que a feature nasceu: pedir frase que o sistema não sabe ler.

    Aqui a sugestão passa pelo parser REAL (`_ler_sinal` + `_termo_e_so_nome`),
    os dois que decidem se "fabiana furou" vira ficha.
    """
    call = _CallFalsa(CALL_A, _hora(0, 20))
    sugestao = iniciativas._como_responder_pelo_nome(call)

    for frase, esperado in (("Fabiana veio", porteiro.VEIO), ("Fabiana furou", porteiro.FUROU)):
        assert f'"{frase}"' in sugestao, f"a sugestão deixou de oferecer {frase!r}"
        sinal = porteiro._ler_sinal(resolver.normalizar(frase))
        assert sinal is not None, f"o porteiro não lê mais {frase!r}"
        intencao, termo = sinal
        assert intencao == esperado
        assert porteiro._termo_e_so_nome("Fabiana Prado", termo), (
            "o porteiro não casaria esse termo com o nome cadastrado do lead"
        )


def test_g2_a_saida_sugerida_aparece_na_mensagem_vencida(monkeypatch, nao_executa):
    """A frase testada acima tem que estar DENTRO da mensagem que ele recebe."""
    call = _CallFalsa(CALL_A, _hora(0, 20))
    db = _DbFalso(ledger=[(CALL_A, _hora(0, 20, 13))], calls=[call])
    _congelar(monkeypatch, _hora(1, 10))

    resposta = iniciativas._tratar_resposta(db, "2")

    assert '"Fabiana veio"' in resposta and '"Fabiana furou"' in resposta


def test_g2_lead_sem_nome_manda_pra_tela_em_vez_de_prometer(monkeypatch, nao_executa):
    """Sem nome cadastrado o porteiro não acha a call: não prometer que acha."""
    call = _CallFalsa(CALL_A, _hora(0, 20), nome=None)
    db = _DbFalso(ledger=[(CALL_A, _hora(0, 20, 13))], calls=[call])
    _congelar(monkeypatch, _hora(1, 10))

    resposta = iniciativas._tratar_resposta(db, "2")

    assert "Marque na tela" in resposta
    assert " veio\"" not in resposta


# ===========================================================================
# G3 · sem pergunta nenhuma, "1" continua sendo assunto do porteiro
# ===========================================================================


def test_g3_um_solto_sem_pergunta_nenhuma_devolve_none(monkeypatch, nao_executa):
    """O caso que não pode regredir junto com o G2.

    None aqui é o que faz a mensagem seguir pro cérebro porteiro, que pergunta
    do que ele está falando. Se este ramo virasse texto, qualquer "1" solto do
    gestor seria sequestrado por uma feature que não tem nada a ver com ele.
    """
    _congelar(monkeypatch, _hora(1, 10))

    for resposta in ("1", "2"):
        assert iniciativas._tratar_resposta(_DbFalso(), resposta) is None
    assert nao_executa == []


def test_g3_call_ja_resolvida_na_tela_tambem_volta_pro_porteiro(monkeypatch, nao_executa):
    """Perguntei, ele marcou na tela: a pergunta deixa de existir sozinha.

    Sem veredito pendente não há o que explicar nem o que executar, então o "1"
    volta a ser assunto do porteiro (e não vira "sua resposta chegou tarde",
    que seria mentira: ela chegou em cima de uma call já resolvida).
    """
    call = _CallFalsa(CALL_A, _hora(0, 20), estado="call_realizada")
    db = _DbFalso(ledger=[(CALL_A, _hora(0, 20, 13))], calls=[call])
    _congelar(monkeypatch, _hora(0, 20, 30))

    assert iniciativas._tratar_resposta(db, "1") is None
    assert nao_executa == []


def test_g3_ledger_de_call_que_sumiu_nao_vira_texto(monkeypatch, nao_executa):
    """Linha do ledger apontando pra call inexistente não pode virar mensagem."""
    db = _DbFalso(ledger=[(CALL_A, _hora(0, 20, 13))], calls=[])
    _congelar(monkeypatch, _hora(1, 10))

    assert iniciativas._tratar_resposta(db, "2") is None
    assert nao_executa == []


# ===========================================================================
# G4 · duas abertas: lista e pede o nome, NUNCA chuta
# ===========================================================================


def test_g4_duas_abertas_listam_as_duas_e_nao_executam(monkeypatch, nao_executa):
    """Chutar a mais recente marcaria no show do lead errado: 6 cobranças."""
    manha = _CallFalsa(CALL_A, _hora(0, 10), nome="Fabiana Prado")
    tarde = _CallFalsa(CALL_B, _hora(0, 17), nome="Juliana Melo")
    db = _DbFalso(
        ledger=[(CALL_B, _hora(0, 17, 12)), (CALL_A, _hora(0, 10, 9))],
        calls=[manha, tarde],
    )
    _congelar(monkeypatch, _hora(1, 5, 49))

    resposta = iniciativas._tratar_resposta(db, "2")

    assert nao_executa == [], "com duas perguntas abertas o sistema chutou uma"
    assert "2 perguntas abertas" in resposta
    assert "Fabiana Prado" in resposta and "Juliana Melo" in resposta


def test_g4_a_lista_diz_o_dia_de_cada_call(monkeypatch, nao_executa):
    """De madrugada a lista mistura a call de ontem com a de hoje.

    Com a janela indo até as 08h55, "call das 20h" sozinho não diz qual é qual:
    o dia na linha é o que impede ele de responder sobre a call errada.
    """
    ontem = _CallFalsa(CALL_A, _hora(-1, 20), nome="Fabiana Prado")
    madrugada = _CallFalsa(CALL_B, _hora(0, 0, 30), nome="Juliana Melo")
    db = _DbFalso(
        ledger=[(CALL_B, _hora(0, 0, 40)), (CALL_A, _hora(-1, 20, 11))],
        calls=[ontem, madrugada],
    )
    _congelar(monkeypatch, _hora(0, 5, 49))

    resposta = iniciativas._tratar_resposta(db, "1")

    assert nao_executa == []
    assert "de ontem 20h" in resposta and "de hoje 00h30" in resposta


def test_g4_a_lista_termina_ensinando_a_sair(monkeypatch, nao_executa):
    """Listar sem dizer como escolher só troca um beco por outro."""
    manha = _CallFalsa(CALL_A, _hora(0, 10), nome="Fabiana Prado")
    tarde = _CallFalsa(CALL_B, _hora(0, 17), nome="Juliana Melo")
    db = _DbFalso(
        ledger=[(CALL_B, _hora(0, 17, 12)), (CALL_A, _hora(0, 10, 9))],
        calls=[manha, tarde],
    )
    _congelar(monkeypatch, _hora(0, 18))

    resposta = iniciativas._tratar_resposta(db, "2")

    assert "Me diga pelo nome" in resposta


# ===========================================================================
# G5 · duração em português de gente
# ===========================================================================


@pytest.mark.parametrize(
    "minutos, esperado",
    [
        (0, "menos de 1 min"),
        (1, "1 min"),
        (59, "59 min"),
        (60, "1h"),
        (90, "1h30"),          # o caso do enunciado: NUNCA "90 min"
        (95, "1h35"),
        (1439, "23h59"),
        (1440, "1 dia"),
        (43670, "30 dias"),    # o número exato do print
    ],
)
def test_g5_duracao_fala_como_gente(minutos, esperado):
    assert texto_humano.duracao(minutos) == esperado


def test_g5_o_fechamento_do_incidente_usa_a_forma_humana(falado, monkeypatch):
    """A frase literal do print. Morre se alguém voltar a imprimir minutos crus."""
    inc = iniciativas._Incidente(
        grupo="envios",
        detectado_em=AGORA - timedelta(minutes=43670),
        avisado_em=AGORA - timedelta(minutes=60),
    )
    monkeypatch.setattr(iniciativas, "_movimento_desde", lambda *_a: (103, 0))

    texto = iniciativas._texto_fechamento(_DbFalso(lotes=[[], []]), "envios", inc, AGORA)

    assert "Duraram 30 dias." in texto
    assert "43670" not in texto


def test_g5_a_insistencia_tambem_fala_como_gente(falado, monkeypatch):
    """"Envios falhando há 95 min" virou "há 1h35": mesma régua nas duas frases."""
    inc = iniciativas._Incidente(
        grupo="envios",
        detectado_em=AGORA - timedelta(minutes=95),
        avisado_em=AGORA - timedelta(minutes=iniciativas.INCIDENTE_INSISTE_MIN + 1),
    )
    iniciativas._incidentes["envios"] = inc
    alerta = _AlertaFalso("falha_envio_macro", AGORA - timedelta(minutes=95))

    iniciativas._abrir_ou_insistir(_DbFalso(lotes=[[], []]), "envios", [alerta], AGORA)

    assert falado, "a insistência deixou de sair"
    assert "há 1h35" in falado[0]
    assert "95 min" not in falado[0]


def test_g5_duracao_nunca_levanta_com_relogio_torto():
    """Job de scheduler não pode morrer por causa de um carimbo estranho."""
    for entrada in (None, -5, "meia hora", float("nan")):
        assert isinstance(texto_humano.duracao(entrada), str)


# ===========================================================================
# G6 · horizonte: alerta velho não é sintoma de agora
# ===========================================================================


def test_g6_alerta_velho_nao_entra_no_incidente_de_hoje():
    """O caso dos "43670 min", provado na mão: o banco devolve o alerta de 30
    dias e o agrupamento tem que jogá-lo fora mesmo assim.

    Esta é a metade que não depende de Postgres: se amanhã alguém reescrever a
    consulta sem o corte, `_dentro_do_horizonte` continua barrando.
    """
    velho = _AlertaFalso("falha_envio_macro", AGORA - timedelta(days=30))
    novo = _AlertaFalso("falha_envio_macro", AGORA - timedelta(minutes=20))

    por_grupo = iniciativas._incidentes_abertos(
        _DbFalso(scalars=[velho, novo]), AGORA
    )
    alertas = por_grupo.get("envios", [])

    assert velho not in alertas, "o alerta de 30 dias voltou a envenenar a conta"
    assert alertas == [novo]

    nascimento = min(iniciativas._utc(a.created_at) for a in alertas)
    minutos = int((AGORA - nascimento).total_seconds() // 60)
    assert minutos <= iniciativas.INCIDENTE_JANELA_ALERTA_H * 60
    assert texto_humano.duracao(minutos) == "20 min"


def test_g6_o_corte_tambem_esta_na_consulta():
    """Cinto e suspensório: filtrar no banco é o que evita carregar 102 linhas."""
    db = _DbFalso(scalars=[])

    iniciativas._incidentes_abertos(db, AGORA)

    sql = " ".join(db.sqls)
    assert "created_at >=" in sql, (
        "a consulta voltou a aceitar alerta de qualquer idade"
    )


def test_g6_o_horizonte_nao_vale_pro_chip():
    """Alerta que morre sozinho não pode ser cortado por idade.

    O `chip_desconectado` é resolvido pelo próprio chip_monitor quando o chip
    volta: se ele está aberto, o problema é agora. Cortar por idade mataria o
    acompanhamento de uma queda de 30 horas no meio dela, e o gestor nunca
    ouviria o "voltou".
    """
    assert "chip_desconectado" in iniciativas.TIPOS_QUE_MORREM_SOZINHOS

    caido_ha_30h = _AlertaFalso("chip_desconectado", AGORA - timedelta(hours=30))
    por_grupo = iniciativas._incidentes_abertos(
        _DbFalso(scalars=[caido_ha_30h]), AGORA
    )

    assert por_grupo.get("chip") == [caido_ha_30h]


def test_g6_o_horizonte_e_uma_constante_com_nome():
    """Número mágico solto no meio do código é como o buraco anterior nasceu."""
    assert iniciativas.INCIDENTE_JANELA_ALERTA_H == 24


# ===========================================================================
# G7 · fila atrasada não conta call com envios pausados
# ===========================================================================


def test_g7_a_consulta_da_fila_ignora_call_com_envios_pausados():
    """As "12 mensagens passadas da hora" eram de 3 calls PAUSADAS.

    Envio pausado não sai enquanto ninguém retomar: contar aquilo como atraso é
    um número que só cresce e ensina o dono a ignorar o aviso.
    """
    db = _DbFalso(lotes=[[], []])

    iniciativas._presas(db, AGORA)

    assert len(db.sqls) == 2, "a fila deixou de olhar macro E remarcação"
    for sql in db.sqls:
        assert "envios_pausados_em IS NULL" in sql, (
            "a fila voltou a contar mensagem de call com os envios pausados"
        )


def test_g7_a_consulta_da_fila_tambem_ignora_call_terminal():
    """Fila pendente de call realizada ou cancelada é lixo histórico, não atraso."""
    db = _DbFalso(lotes=[[], []])

    iniciativas._presas(db, AGORA)

    for sql in db.sqls:
        assert "estado NOT IN" in sql


def test_g7_as_condicoes_sao_exatamente_essas_duas():
    """Guarda direta na peça compartilhada, sem depender do texto do SQL inteiro."""
    condicoes = [str(c) for c in iniciativas._condicoes_de_fila_viva()]

    assert any("envios_pausados_em IS NULL" in c for c in condicoes)
    assert any("estado NOT IN" in c for c in condicoes)
    assert not any("agente_desativado_em" in c for c in condicoes), (
        "esse botão desliga só o agente conversacional: macro, lembrete e "
        "remarcação continuam saindo, então a fila dessas calls está atrasada "
        "de verdade e tem que continuar aparecendo"
    )


def test_g7_sem_atraso_real_a_linha_some():
    """"Saiu tudo" só significa alguma coisa se a ressalva sumir quando não há."""
    assert iniciativas._linha_fila_atrasada(_DbFalso(lotes=[[], []]), AGORA) == ""


def test_g7_havendo_atraso_real_a_linha_diz_de_quem_e():
    """Número sem dono não vira ação: "2 mensagens" não diz em quem tocar."""
    db = _DbFalso(lotes=[[("Bruna", 1)], [("Adriane", 1)]])

    linha = iniciativas._linha_fila_atrasada(db, AGORA)

    assert linha == "Ainda tem 2 mensagens passadas da hora na fila (Bruna, Adriane)."


def test_g7_o_fechamento_nao_promete_fila_limpa_quando_nao_esta(monkeypatch):
    """Honestidade: com atraso real, a ressalva entra no texto do fechamento."""
    inc = iniciativas._Incidente(
        grupo="envios",
        detectado_em=AGORA - timedelta(minutes=90),
        avisado_em=AGORA - timedelta(minutes=60),
    )
    monkeypatch.setattr(iniciativas, "_movimento_desde", lambda *_a: (10, 0))
    db = _DbFalso(lotes=[[("Bruna", 2)], []])

    texto = iniciativas._texto_fechamento(db, "envios", inc, AGORA)

    assert "Ainda tem 2 mensagens passadas da hora na fila (Bruna)." in texto


# ===========================================================================
# G8 · VARREDURA: nada de UUID nem de nome de coluna no celular dele
# ===========================================================================

# Regex própria de propósito (não a de produção): se alguém afrouxar a regex do
# `texto_humano`, esta guarda tem que ficar vermelha em vez de afrouxar junto.
_RE_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)

# Nome de coluna e estado interno deste projeto são minúsculas com underscore
# no meio. Env var (MAIÚSCULA) fica de fora de propósito: `ALERT_WHATSAPP_NUMBER`
# dentro de um erro é informação útil, não jargão.
_RE_NOME_DE_COLUNA = re.compile(r"\b[a-zà-ú]{2,}_[a-zà-ú0-9_]{2,}\b")


def _mensagens_de_exemplo(monkeypatch, falado: list[str]) -> dict[str, str]:
    """Monta, com dados de exemplo ENVENENADOS, tudo que fala com o gestor.

    O veneno é o motivo real que vazou no print (UUID + `data_hora` + `no_show`
    na mesma frase). Toda porta que o recebe tem que devolver português.
    """
    call = _CallFalsa(CALL_A, _hora(0, 20))
    outra = _CallFalsa(CALL_B, _hora(0, 17), nome="Juliana Melo")
    alerta = _AlertaFalso(
        "falha_envio_macro", AGORA - timedelta(minutes=20), motivo=MOTIVO_ENVENENADO,
    )
    inc = iniciativas._Incidente(
        grupo="envios",
        detectado_em=AGORA - timedelta(minutes=90),
        avisado_em=AGORA - timedelta(minutes=60),
        ultimo_erro_em=AGORA - timedelta(minutes=20),
    )
    monkeypatch.setattr(iniciativas, "_movimento_desde", lambda *_a: (103, 1))
    # A varredura é do TEXTO: ela nunca pode marcar call nem abrir ficha (e sem
    # isto uma regressão na janela faria o catálogo explodir em vez de acusar).
    monkeypatch.setattr(iniciativas, "_marcar_realizada", lambda _db, _c: "(marcou)")
    monkeypatch.setattr(iniciativas, "_abrir_ficha_no_show", lambda _db, _c: "(ficha)")

    textos: dict[str, str] = {}

    # (a) a pergunta pós call e as duas respostas dela
    _congelar(monkeypatch, _hora(0, 20, 13))
    textos["pergunta_pos_call"] = iniciativas._texto_pergunta(
        call, _hora(0, 20, 13).astimezone(timezone.utc)
    )
    _congelar(monkeypatch, _hora(1, 10))
    textos["janela_vencida"] = iniciativas._tratar_resposta(
        _DbFalso(ledger=[(CALL_A, _hora(0, 20, 13))], calls=[call]), "2"
    )
    _congelar(monkeypatch, _hora(0, 18))
    textos["duas_perguntas_abertas"] = iniciativas._tratar_resposta(
        _DbFalso(
            ledger=[(CALL_B, _hora(0, 17, 12)), (CALL_A, _hora(0, 10, 9))],
            calls=[_CallFalsa(CALL_A, _hora(0, 10)), outra],
        ),
        "1",
    )

    # (b) o incidente inteiro: abre, insiste, fecha e arquiva
    textos["incidente_abertura"] = iniciativas._texto_abertura(
        _DbFalso(lotes=[[], []]), "envios", inc, [alerta], AGORA
    )
    textos["incidente_fechamento"] = iniciativas._texto_fechamento(
        _DbFalso(lotes=[[], []]), "envios", inc, AGORA
    )
    falado.clear()
    iniciativas._incidentes["envios"] = inc
    iniciativas._abrir_ou_insistir(_DbFalso(lotes=[[], []]), "envios", [alerta], AGORA)
    textos["incidente_insistencia"] = falado[-1] if falado else ""
    iniciativas._incidentes["envios"] = inc
    iniciativas._arquivar(_DbFalso(lotes=[[], []]), "envios", inc, AGORA)
    textos["incidente_arquivado"] = falado[-1] if falado else ""

    # (c) o boletim das 07h30 (as fontes de dado viram fixas: o teste é do TEXTO)
    agenda = [
        _CallFalsa(CALL_A, _hora(0, 15), estado="sem_resposta"),
        _CallFalsa(CALL_B, _hora(0, 18), estado="em_cadencia", nome="Juliana Melo"),
    ]
    pendente = _CallFalsa(CALL_A, _hora(-1, 15), estado="no_show")
    monkeypatch.setattr(iniciativas, "_calls_do_dia", lambda *_a: agenda)
    monkeypatch.setattr(iniciativas, "_grupos_das_calls", lambda *_a: {})
    monkeypatch.setattr(iniciativas, "_calls_sem_veredito", lambda *_a: [pendente])
    monkeypatch.setattr(iniciativas, "_numeros_do_dia", lambda *_a: (103, 1))
    monkeypatch.setattr(iniciativas, "_chip_linha", lambda *_a: ("Chip online.", True))
    monkeypatch.setattr(iniciativas, "_alertas_abertos", lambda *_a: 2)
    monkeypatch.setattr(iniciativas, "_desconhecidos", lambda *_a: 1)
    textos["boletim"] = iniciativas.montar_boletim(_DbFalso(), hoje=DIA)

    # (d) a outra porta que escreve no mesmo WhatsApp: a cascata de alertas
    monkeypatch.setattr(texto_humano, "datetime", _RelogioDoPrint)
    alerta_no_show = _AlertaFalso(
        "no_show_marcado", AGORA, motivo=MOTIVO_ENVENENADO,
    )
    textos["alerta_out_of_band"] = notificacao._formatar_mensagem(
        alerta_no_show, _CallFalsa(CALL_A, _hora(-1, 15)), _LeadFalso("Rachell"),
    )
    # Mensagem que sumiu vira string vazia, nunca None: quem acusa o
    # desaparecimento é o teste de catálogo completo, e a varredura de jargão
    # continua sendo só sobre jargão (um TypeError ali não ensinaria nada).
    return {nome: (texto or "") for nome, texto in textos.items()}


@pytest.fixture
def catalogo(monkeypatch, falado) -> dict[str, str]:
    return _mensagens_de_exemplo(monkeypatch, falado)


def test_g8_o_catalogo_da_varredura_esta_completo(catalogo):
    """Guarda da guarda: mensagem que sai do catálogo deixa de ser varrida.

    Se alguém apagar uma linha do `_mensagens_de_exemplo`, este teste cai antes
    que a varredura passe a proteger menos do que promete.
    """
    assert set(catalogo) == {
        "pergunta_pos_call",
        "janela_vencida",
        "duas_perguntas_abertas",
        "incidente_abertura",
        "incidente_fechamento",
        "incidente_insistencia",
        "incidente_arquivado",
        "boletim",
        "alerta_out_of_band",
    }
    for nome, texto in catalogo.items():
        assert texto and texto.strip(), f"{nome} saiu vazia"


def test_g8_nenhuma_mensagem_carrega_uuid(catalogo):
    """Ele lê no celular: UUID não informa nada e ensina o dedo a ignorar."""
    sujas = {
        nome: _RE_UUID.findall(texto)
        for nome, texto in catalogo.items()
        if _RE_UUID.search(texto)
    }

    assert not sujas, f"UUID vazou pro WhatsApp do gestor: {sujas}"


def test_g8_nenhuma_mensagem_carrega_nome_de_coluna(catalogo):
    """`data_hora`, `no_show`, `em_cadencia`: vocabulário de dentro do sistema."""
    sujas = {
        nome: _RE_NOME_DE_COLUNA.findall(texto)
        for nome, texto in catalogo.items()
        if _RE_NOME_DE_COLUNA.search(texto)
    }

    assert not sujas, f"nome de coluna ou estado interno vazou: {sujas}"


def test_g8_a_varredura_pegaria_o_texto_do_print():
    """Prova que a varredura tem dente: o texto original DELE falha nas duas."""
    assert _RE_UUID.search(MOTIVO_ENVENENADO)
    assert _RE_NOME_DE_COLUNA.search(MOTIVO_ENVENENADO)


def test_g8_a_limpeza_traduz_em_vez_de_so_apagar():
    """Tirar o UUID e deixar a frase mancando ("call  estava em...") não serve."""
    limpo = texto_humano.sem_jargao(MOTIVO_ENVENENADO)

    assert not _RE_UUID.search(limpo)
    assert "call estava" in limpo                      # o rótulo fica, o id some
    assert "ainda esperando acontecer" in limpo        # estado interno traduzido
    assert "horário da call" in limpo                  # nome de coluna traduzido
    assert "não compareceu" in limpo


def test_g8_env_var_continua_intacta():
    """MAIÚSCULA não é jargão: `ALERT_WHATSAPP_NUMBER` num erro é informação."""
    texto = "O ALERT_WHATSAPP_NUMBER está vazio."

    assert texto_humano.sem_jargao(texto) == texto
    assert not _RE_NOME_DE_COLUNA.search(texto)


def test_g8_a_hora_sai_em_brasilia_e_nao_em_utc(catalogo):
    """Bônus achado no caminho: `Call.` saía em UTC (15h virava 18h00).

    Número que não bate com a agenda dele custa mais confiança do que informa.
    """
    assert "Call. ontem 15h00" in catalogo["alerta_out_of_band"]
