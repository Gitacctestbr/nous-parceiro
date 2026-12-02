"""Guarda: UMA ficha viva por call, e so enquanto ela ainda executa (12/08/2026).

O furo original, na ordem em que acontecia:

    1. Call as 20h. Pergunta pos-call as 20h13.
    2. Ele responde `2` (ou diz "nao compareceu fabiana"): abre a ficha de nao
       compareceu, codigo XXXX.
    3. O cron das 08h55 ve a call sem veredito e abria OUTRA ficha pra MESMA
       call, codigo YYYY: dois codigos na tela pro mesmo furo.

A primeira tentativa de conserto foi reexibir XXXX e nao abrir YYYY. Ela
PIOROU o caso, e este arquivo existe pra que ninguem a repita:

    08h52  ele responde `2`      -> nasce XXXX, payload com estado_call
                                    ='confirmada', validade de 5 MINUTOS
                                    (a do verbo, ver o teste da validade).
    08h55  o cron faz call.estado='no_show', COMMITA, e so entao pede o
           veredito. XXXX ainda esta viva: reexibi-la entrega um codigo cujo
           snapshot ('confirmada') ja nao bate com o mundo ('no_show').
    08h56  `confirmo XXXX fabiana` -> a revalidacao compara snapshot com
           realidade e RECUSA. Antes da trava existiam dois codigos, um deles
           bom; com a trava sobrava so o condenado.

O conserto: reusar ficha SO quando ela ainda passaria no `confirmo` de agora.
Snapshot velho = mata a antiga e abre a nova, avisando que o codigo mudou.
Mesmo desenho de `operador/acoes_remarcar` (mesmos parametros = mesma ficha;
parametros diferentes = troca).

A metade dificil continua sendo a de tras, e tem teste pras duas pontas: a
trava nao pode deixar o cron MUDO quando a ficha antiga ja venceu, nem gerar
codigo novo a cada chamada pra mesma call (enxurrada de ficha).

Sem banco (conftest): o cofre de fichas e um dublê em memoria e o relogio e
controlado. O que NAO e dublê, de proposito: o `portao.ficha_viva`, o
`portao.cancelar`, o `portao.montar_texto_ficha`, a validade lida do REGISTRY,
o payload montado por `iniciativas._payload_da_call` e a revalidacao real do
verbo (`acoes._revalidar_marcar_no_show`). Dublê com validade que o sistema
nunca produz, ou sem payload nenhum, passa verde sem testar nada: foi assim que
a primeira tentativa de conserto chegou em producao.
"""
from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from tests.conftest import BACKEND_DIR, exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi")

from app.models.call import Call  # noqa: E402
from app.models.lead import Lead  # noqa: E402
from app.services.operador import acoes  # noqa: E402  (registra os verbos)
from app.services.operador import core as operador_core  # noqa: E402
from app.services.operador import iniciativas, portao, saida  # noqa: E402
from app.services.scheduler import remarcacao  # noqa: E402


PORTAO_PY = BACKEND_DIR / "app" / "services" / "operador" / "portao.py"
REMARCACAO_PY = BACKEND_DIR / "app" / "services" / "scheduler" / "remarcacao.py"

BR = ZoneInfo("America/Sao_Paulo")
VERBO = remarcacao.VERBO_VEREDITO_NO_SHOW

# A validade REAL do verbo, lida do registry. Nao escrever 5 aqui e o ponto:
# quem mudar a validade do verbo muda o tamanho da janela em que a ficha do `2`
# ainda esta viva quando o cron roda, e o teste tem que andar junto.
VALIDADE_DO_VERBO_MIN = portao.REGISTRY[VERBO].validade_min

# O dia do cron. A call e da vespera as 20h, que e o caso real: a pergunta
# pos-call saiu as 20h13 e ele so respondeu de manha.
DIA = 2026, 8, 12
CALL_EM = datetime(2026, 8, 11, 20, 0, tzinfo=BR)


def _hora(h: int, m: int) -> datetime:
    return datetime(*DIA, h, m, tzinfo=BR)


# ---------------------------------------------------------------------------
# Dublês: relogio, banco e cofre de fichas
# ---------------------------------------------------------------------------


class _Relogio:
    """Tempo controlado. Todo modulo que olha o relogio olha PRA CA."""

    def __init__(self, inicio: datetime) -> None:
        self.agora = inicio

    def utc(self) -> datetime:
        return self.agora.astimezone(timezone.utc)

    def anda_para(self, h: int, m: int) -> None:
        self.agora = _hora(h, m)


class _Lead:
    nome = "Fabiana Souza"


class _Call:
    """A call que furou. `estado` e de instancia porque o cron MEXE nele."""

    id = "11111111-1111-1111-1111-111111111111"
    lead_id = "22222222-2222-2222-2222-222222222222"
    data_hora = CALL_EM

    def __init__(self, estado: str = "confirmada") -> None:
        self.estado = estado
        self.lead = _Lead()


class _Alerta:
    id = "33333333-3333-3333-3333-333333333333"


class _DbFalso:
    """So o que o caminho usa do banco: buscar lead/call e contar tentativas."""

    def __init__(self, call: _Call) -> None:
        self.call = call

    def get(self, modelo, _id):
        if modelo is Lead:
            return self.call.lead
        if modelo is Call:
            return self.call
        return None

    def scalar(self, _stmt):
        # COUNT de tentativa_remarcacao: o cron do veredito deixa ZERO.
        return 0

    def commit(self) -> None:  # `portao.cancelar` commita a sessao do caller
        pass

    def rollback(self) -> None:
        pass


class _FichaFalsa:
    """O que o portao guardaria no banco (AcaoPendente), so com o que se usa."""

    def __init__(self, codigo, verbo, alvo_id, payload, ficha_texto, expira_em):
        self.codigo = codigo
        self.verbo = verbo
        self.alvo_id = alvo_id
        self.payload = payload
        self.ficha_texto = ficha_texto
        self.expira_em = expira_em
        self.estado = "pendente"
        self.resultado = None


class _Cofre:
    """Fichas em memoria + os codigos na ordem em que a historia os cita."""

    # O miolo da ficha nao esta sob teste aqui (quem o monta e
    # `acoes._ficha_marcar_no_show`, com banco). O que importa pra trava e o
    # codigo, o payload e a validade, e esses sao reais.
    CORPO = "Marcar NÃO COMPARECEU · Fabiana Souza · call ontem 20h00"

    def __init__(self, relogio: _Relogio) -> None:
        self.relogio = relogio
        self.fichas: list[_FichaFalsa] = []
        self.proximos = ["XXXX", "YYYY", "ZZZZ", "WWWW"]
        self.cancelar_falha = False

    # -- espelho do que o portao faz de verdade ------------------------------

    def listar_pendentes(self, _db=None) -> list[_FichaFalsa]:
        """Espelha `expirar_vencidas`: ficha vencida morre ANTES de responder."""
        agora = self.relogio.utc()
        for f in self.fichas:
            if f.estado == "pendente" and f.expira_em <= agora:
                f.estado = "expirada"
        return [f for f in self.fichas if f.estado == "pendente"]

    def abrir_acao(self, _db, verbo, *, payload, alvo_id=None,
                   corpo_ficha=None, validade_min=None):
        v = portao.REGISTRY[verbo]
        minutos = validade_min if validade_min is not None else v.validade_min
        expira_em = self.relogio.utc() + timedelta(minutes=minutos)
        codigo = self.proximos.pop(0)
        texto = portao.montar_texto_ficha(
            codigo, corpo_ficha or self.CORPO, expira_em,
            exige_nome=v.exige_nome_do_lead,
            nome_lead=str(payload.get("nome_lead") or ""),
        )
        ficha = _FichaFalsa(codigo, verbo, str(alvo_id), dict(payload), texto, expira_em)
        self.fichas.append(ficha)
        return SimpleNamespace(acao=ficha, texto=texto, codigo=codigo)

    def cancelar(self, _db, codigo=None):
        """Dublê SO do caso 'o banco recusou'. O resto usa o `cancelar` real."""
        return SimpleNamespace(
            texto="Tentei cancelar e o banco recusou.", motivo="erro", codigo=codigo,
        )

    # -- atalhos do teste ----------------------------------------------------

    def por_codigo(self, codigo: str) -> _FichaFalsa:
        return next(f for f in self.fichas if f.codigo == codigo)

    def responde_2(self, call: _Call) -> _FichaFalsa:
        """A ficha que a resposta `2` (ou o "nao compareceu fabiana") deixa aberta.

        Payload REAL (`iniciativas._payload_da_call`, o mesmo que roda em
        producao) e validade REAL do verbo: e o snapshot desse payload que a
        revalidacao vai comparar com o mundo la na frente.
        """
        ficha = self.abrir_acao(
            None, VERBO, payload=iniciativas._payload_da_call(call),
            alvo_id=str(call.id),
        )
        return ficha.acao


@pytest.fixture
def cenario(monkeypatch):
    """08h52 do dia do cron. Operador ligado, canal aberto, saida capturada."""
    relogio = _Relogio(_hora(8, 52))
    call = _Call(estado="confirmada")
    db = _DbFalso(call)
    cofre = _Cofre(relogio)
    enviadas: list[str] = []

    monkeypatch.setattr(portao, "_agora", relogio.utc)
    monkeypatch.setattr(acoes, "_agora", relogio.utc)
    monkeypatch.setattr(remarcacao, "_agora_utc", relogio.utc)

    monkeypatch.setattr(operador_core, "operador_ativo", lambda: True)
    monkeypatch.setattr(portao, "canal_trancado", lambda _db: False)
    # `ficha_viva` e `cancelar` continuam sendo os REAIS: so a leitura do banco
    # vira dublê. E isso que mantem a trava testada contra o portao de verdade.
    monkeypatch.setattr(portao, "listar_pendentes", cofre.listar_pendentes)
    monkeypatch.setattr(portao, "abrir_acao", cofre.abrir_acao)

    def _responder(texto, contexto=""):
        enviadas.append(texto)
        return True

    monkeypatch.setattr(saida, "responder", _responder)
    return SimpleNamespace(
        relogio=relogio, call=call, db=db, cofre=cofre, enviadas=enviadas,
        monkeypatch=monkeypatch,
    )


def _cron_marca_no_show(c) -> bool:
    """Os dois passos do cron, na ORDEM em que `_processar_call` os faz:
    muda o estado e commita PRIMEIRO, pede o veredito DEPOIS."""
    c.call.estado = "no_show"
    return remarcacao._pedir_veredito_ao_operador(c.db, c.call, _Alerta())


# ---------------------------------------------------------------------------
# O relogio inteiro: 08h52 responde `2` -> 08h55 o cron -> 08h56 confirma
# ---------------------------------------------------------------------------


def test_o_confirmo_funciona_depois_do_cron_08h55(cenario):
    """O teste que faltava. No fim da historia o `confirmo` TEM que passar."""
    c = cenario

    # 08h52: ele responde `2`. Nasce XXXX com o estado de agora fotografado.
    xxxx = c.cofre.responde_2(c.call)
    assert xxxx.codigo == "XXXX"
    assert xxxx.payload["estado_call"] == "confirmada"
    assert xxxx.expira_em == _hora(8, 52).astimezone(timezone.utc) + timedelta(
        minutes=VALIDADE_DO_VERBO_MIN
    )

    # 08h55: o cron marca no_show e pede o veredito. XXXX ainda esta viva.
    c.relogio.anda_para(8, 55)
    assert portao.ficha_viva(c.db, VERBO, c.call.id) is xxxx
    assert _cron_marca_no_show(c) is True

    # A ficha condenada morreu e a nova nasceu, com o snapshot de AGORA.
    assert xxxx.estado == "cancelada"
    vivas = c.cofre.listar_pendentes()
    assert len(vivas) == 1, "sobrou mais de uma ficha viva pra mesma call"
    yyyy = vivas[0]
    assert yyyy.codigo == "YYYY"
    assert yyyy.payload["estado_call"] == "no_show"

    texto = c.enviadas[-1]
    assert "cancelei a ficha XXXX" in texto
    assert "confirmo YYYY fabiana" in texto

    # 08h56: `confirmo YYYY fabiana`. A revalidacao REAL do verbo, que e quem
    # recusou a ficha reexibida na tentativa anterior de conserto.
    c.relogio.anda_para(8, 56)
    assert acoes._revalidar_marcar_no_show(c.db, yyyy) is None

    # E a prova de que reexibir XXXX teria sido o desastre: ela seria recusada.
    motivo_da_antiga = acoes._revalidar_marcar_no_show(c.db, xxxx)
    assert motivo_da_antiga and "estado da call mudou" in motivo_da_antiga


def test_a_ficha_do_2_vale_a_validade_do_verbo_e_nao_uma_inventada(cenario):
    """A janela em que as duas fichas se cruzam e essa, e so essa.

    A ficha do `2` nasce com a validade do verbo (`abrir_acao` sem
    `validade_min`), que e curta de proposito: ela dispara mensagem pro lead.
    Dublê com validade maior faz o teste passar verde sem nunca encostar no
    caso real, que foi como o furo chegou em producao.
    """
    c = cenario
    xxxx = c.cofre.responde_2(c.call)

    duracao = xxxx.expira_em - _hora(8, 52).astimezone(timezone.utc)
    assert duracao == timedelta(minutes=VALIDADE_DO_VERBO_MIN)
    assert VALIDADE_DO_VERBO_MIN < remarcacao.VALIDADE_FICHA_VEREDITO_MIN, (
        "a ficha que ELE pede vale menos que a que o cron abre: se isso mudar, "
        "a janela de sobreposicao muda junto"
    )


# ---------------------------------------------------------------------------
# Snapshot velho: troca. Snapshot valido: reusa.
# ---------------------------------------------------------------------------


def test_snapshot_velho_e_substituido_e_nao_reexibido(cenario):
    """Reexibir a condenada era o bug. Trocar e o conserto."""
    c = cenario
    c.cofre.responde_2(c.call)
    c.relogio.anda_para(8, 55)

    assert _cron_marca_no_show(c) is True

    texto = c.enviadas[-1]
    # Ele DEU o veredito as 08h52: dizer "passou sem veredito" seria mentira.
    assert "passou sem veredito" not in texto
    assert "continua esperando o seu confirmo" in texto
    # E o codigo velho continua na tela do celular dele: tem que ser nomeado.
    assert "O código mudou" in texto
    assert "cancelei a ficha XXXX" in texto
    assert "YYYY" in texto


def test_snapshot_que_ainda_bate_reexibe_a_mesma_ficha(cenario):
    """Mundo parado = mesma ficha, mesmo codigo, sem abrir uma segunda."""
    c = cenario
    # Ficha aberta pelo porteiro DEPOIS do cron: o snapshot ja nasce 'no_show'.
    c.call.estado = "no_show"
    xxxx = c.cofre.responde_2(c.call)
    assert xxxx.payload["estado_call"] == "no_show"

    c.relogio.anda_para(8, 56)
    assert _cron_marca_no_show(c) is True

    assert [f.codigo for f in c.cofre.listar_pendentes()] == ["XXXX"]
    texto = c.enviadas[-1]
    assert "Não abri outra" in texto
    # O tempo que sobrou vem recalculado: reexibir o texto cru mentiria no
    # "Vale ate HH:MM" gravado no nascimento da ficha.
    assert "ainda vale por" in texto
    assert "O código mudou" not in texto


def test_chamar_de_novo_nao_gera_codigo_novo(cenario):
    """O oposto do furo: enxurrada de ficha pra mesma call.

    A trava so pode trocar o codigo quando o MUNDO mudou. Repetido o pedido com
    o mundo parado, ele recebe o mesmo codigo, sempre.
    """
    c = cenario
    c.cofre.responde_2(c.call)
    c.relogio.anda_para(8, 55)
    _cron_marca_no_show(c)  # troca XXXX por YYYY (aqui o mundo mudou mesmo)

    for minuto in (56, 57, 58):
        c.relogio.anda_para(8, minuto)
        assert _cron_marca_no_show(c) is True

    assert [f.codigo for f in c.cofre.listar_pendentes()] == ["YYYY"]
    assert c.cofre.proximos[0] == "ZZZZ", "nasceu ficha nova com o mundo parado"


# ---------------------------------------------------------------------------
# O oposto, que seria pior: ficar mudo
# ---------------------------------------------------------------------------


def test_sem_ficha_viva_o_cron_abre_a_ficha_de_sempre(cenario):
    """Caminho antigo byte a byte: ficha nova, validade longa, snapshot de agora."""
    c = cenario
    c.relogio.anda_para(8, 55)

    assert _cron_marca_no_show(c) is True

    ficha = c.cofre.por_codigo("XXXX")
    assert ficha.payload["estado_call"] == "no_show"
    assert ficha.payload["tentativas_criadas"] == 0
    assert ficha.expira_em == _hora(8, 55).astimezone(timezone.utc) + timedelta(
        minutes=remarcacao.VALIDADE_FICHA_VEREDITO_MIN
    )
    texto = c.enviadas[-1]
    assert "passou sem veredito" in texto
    assert "confirmo XXXX fabiana" in texto


def test_ficha_vencida_nao_cala_o_cron(cenario):
    """A ficha do `2` morre em 5 min. As 09h00 o cron abre a dele, normalmente."""
    c = cenario
    c.cofre.responde_2(c.call)          # 08h52, vence 08h57
    c.relogio.anda_para(9, 0)

    assert _cron_marca_no_show(c) is True

    assert c.cofre.por_codigo("XXXX").estado == "expirada"
    assert [f.codigo for f in c.cofre.listar_pendentes()] == ["YYYY"]
    # Ficha vencida nao e ficha "que ele esta esperando": nada de "continua
    # esperando o seu confirmo" nem de "o codigo mudou".
    texto = c.enviadas[-1]
    assert "passou sem veredito" in texto
    assert "O código mudou" not in texto


def test_condenada_que_nao_morre_nao_vira_segunda_ficha(cenario):
    """Cancelar falhou: melhor um codigo condenado E explicado do que dois vivos."""
    c = cenario
    c.cofre.responde_2(c.call)
    c.monkeypatch.setattr(portao, "cancelar", c.cofre.cancelar)
    c.relogio.anda_para(8, 55)

    assert _cron_marca_no_show(c) is True

    assert [f.codigo for f in c.cofre.listar_pendentes()] == ["XXXX"]
    assert c.cofre.proximos[0] == "YYYY", "abriu ficha nova com a antiga viva"
    texto = c.enviadas[-1]
    assert "cancela XXXX" in texto
    # A saida ensinada tem que ser uma frase que o porteiro entende de volta.
    assert "não compareceu fabiana" in texto


def test_ficha_viva_de_outra_call_nao_cala_o_cron(cenario):
    """A trava e por ALVO: o furo da Fabiana nao pode engolir o do Marcelo."""
    c = cenario
    c.cofre.responde_2(c.call)

    assert portao.ficha_viva(c.db, VERBO, "outra-call-qualquer") is None
    assert portao.ficha_viva(c.db, "outro_verbo", c.call.id) is None
    assert portao.ficha_viva(c.db, VERBO, c.call.id) is not None
    # Sem alvo nao da pra afirmar que as duas falam da mesma call.
    assert portao.ficha_viva(c.db, VERBO, None) is None


# ---------------------------------------------------------------------------
# Guardas estruturais (o codigo dos dois lados tem que continuar no lugar)
# ---------------------------------------------------------------------------


def _funcao(arquivo: Path, nome: str) -> tuple[ast.FunctionDef, str]:
    fonte = arquivo.read_text(encoding="utf-8")
    arvore = ast.parse(fonte)
    for no in ast.walk(arvore):
        if isinstance(no, ast.FunctionDef) and no.name == nome:
            return no, ast.get_source_segment(fonte, no) or ""
    pytest.fail(f"funcao {nome} sumiu de {arquivo.name}")


def test_ficha_viva_le_por_listar_pendentes_que_expira_as_vencidas():
    """Guarda do "vencida nao conta como viva".

    Quem trocar `listar_pendentes` por um SELECT direto em `estado ==
    'pendente'` faz a trava enxergar ficha vencida como viva, e o cron fica
    MUDO justamente no dia em que a ficha antiga morreu sem resposta. Esse
    silencio custa a recuperacao de um lead que furou, que e dinheiro.
    """
    no, _ = _funcao(PORTAO_PY, "ficha_viva")
    chamadas = {
        n.func.id for n in ast.walk(no)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    assert "listar_pendentes" in chamadas


def test_o_cron_nunca_reusa_ficha_no_escuro():
    """Reuso sem conferir o snapshot foi o bug. Ele nao pode voltar calado.

    Guarda estrutural pelo mesmo motivo do `test_operador_trinco`: o caminho de
    verdade exige Postgres e dois relogios, e o que precisa ser garantido aqui e
    que a CONFERENCIA e a TROCA continuam existindo dentro da funcao.
    """
    _, fonte = _funcao(REMARCACAO_PY, "_pedir_veredito_ao_operador")
    assert "_ficha_ainda_executaria" in fonte, (
        "o cron voltou a reexibir ficha sem conferir se ela ainda executa"
    )
    assert "_matar_ficha_condenada" in fonte, (
        "sem matar a ficha velha, a troca deixa dois codigos vivos pra mesma call"
    )


def test_a_conferencia_pergunta_pro_juiz_do_confirmo():
    """A regra de "pode executar" mora num lugar so.

    Se a conferencia virar uma comparacao de estado escrita aqui, ela passa a
    divergir da revalidacao do `confirmo` no dia em que uma das duas mudar, e a
    divergencia so aparece com o gestor segurando um codigo recusado.
    """
    _, fonte = _funcao(REMARCACAO_PY, "_ficha_ainda_executaria")
    assert "motivo_para_nao_marcar_no_show" in fonte
