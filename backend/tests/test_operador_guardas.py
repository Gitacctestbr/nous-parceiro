"""AS 8 GUARDAS DAS TRAVAS DE 11/08/2026: cada trava tem que ter um teste que morre com ela.

═══════════════════════════════════════════════════════════════════════════
POR QUE ESTE ARQUIVO EXISTE (o achado que o originou)
═══════════════════════════════════════════════════════════════════════════

O lote de 11/08 colocou 5 travas novas no operador. O revisador final rodou
teste de MUTACAO em copia isolada (desfaz a trava de proposito e roda a
bateria) e descobriu que a bateria continuava VERDE com QUALQUER uma delas
desfeita:

    colado_de_lead = False               (o texto colado do lead volta a
                                          executar sem ficha)          verde
    apagar o `if _tem_forma_de_bloco0`   (voltar a pular o bloco 0 calado) verde
    origem_do_verbo sempre "gestor"     (teto global de novo)         verde
    GRUPOS_EXCLUSIVOS = ()               (duas fichas opostas vivas)   verde

Trava sem teste que morra junto com ela nao e trava, e decoracao: ela some no
primeiro refactor bem intencionado e ninguem fica sabendo. Este arquivo e o
guarda das 8, e o criterio de aceite dele e um so: DESFAZER A TRAVA TEM QUE
PINTAR ESTE ARQUIVO DE VERMELHO.

═══════════════════════════════════════════════════════════════════════════
AS 8 GUARDAS, E A MUTACAO QUE CADA UMA MATA
═══════════════════════════════════════════════════════════════════════════

    G1 ORDEM          `_tentar_acao` (passo 1) roda ANTES de `_tentar_interprete`
                      (a IA) no `_atender`. As 08h55 o servidor pede o veredito
                      ("responda: fabiana veio"). Com a IA na frente, basta o
                      Haiku ler isso como `estado_da_call` pro veredito virar
                      leitura e a regua nunca ligar.
                      Mata: trocar os dois passos de lugar.

    G2 TRAVA A3       frase AFIRMATIVA de status nao vira ficha de acao, nos DOIS
                      caminhos (palavra chave e IA). "a juliana entrou no grupo"
                      tem sinal de presenca dentro e nao e ordem.
                      Mata: tirar o `_termo_e_so_nome` de `_tentar_acao` ou de
                      `_marcar_da_ia`.

    G3 PORTAO 0y      transcricao colada NAO chega no bloco 0 (que executa sem
                      ficha e grava as duas metades VERBATIM na mensagem que vai
                      PRO LEAD), e a resposta diz o que o codigo viu.
                      Mata: `colado_de_lead = False`.

    G4 NAO PULAR      texto barrado que TINHA forma de comando do bloco 0 AVISA
       CALADO         que foi barrado, em vez de deixar outro passo responder
                      outra coisa (ele sairia achando que ficou registrado).
                      Mata: apagar o `if _tem_forma_de_bloco0(...)`.

    G5 TETO POR       ficha aberta pelo SERVIDOR (degrau da regua) nao consome o
       ORIGEM         teto das acoes DELE. 5 degraus maturando as 09h nao podem
                      calar o "fabiana veio" das 09h01.
                      Mata: `origem_do_verbo` devolvendo sempre ORIGEM_GESTOR.

    G6 FICHAS         "fabiana veio" seguido de "fabiana furou" na mesma call nao
       CONTRADITORIAS deixa dois codigos vivos dizendo o contrario (o `confirmo`
                      e burro de proposito, e o codigo do no_show liga a regua
                      de cobranca num lead que compareceu).
                      Mata: `GRUPOS_EXCLUSIVOS = ()`.

    G7 RECUSA QUE     com o teto REALMENTE estourado, a recusa cita o teto e
       EXPLICA        ensina `cancela`, nos TRES callers que abrem ficha.
                      Mata: trocar `portao.texto_da_recusa(e, ...)` de volta
                      pela frase muda em qualquer um dos tres.

    G8 FRASE          a guarda ANTI-REGRESSAO, a mais importante pro dono: as
       LEGITIMA       frases normais dele continuam chegando no bloco 0 e na IA.
       PASSA          Trava que barra frase legitima nao e seguranca, e o
                      problema original ("nao entendi") com outra roupa.
                      Mata: apertar o pre-filtro (voltar a condenar multilinha,
                      rotulo "obs:", ou duas horas em qualquer lugar do texto).

═══════════════════════════════════════════════════════════════════════════
POR QUE UM ARQUIVO SO (a escolha, e o motivo dela)
═══════════════════════════════════════════════════════════════════════════

As 8 guardas sao UMA historia (o lote de 11/08) e compartilham a mesma
aparelhagem: a sessao de banco de mentira, o registry de verbos de mentira, as
fichas pendentes de mentira e os gravadores de passo do `_atender`. Separar em
dois arquivos duplicaria essa aparelhagem, e duas copias da mesma regra
divergem: e exatamente a classe de bug que o projeto ja pagou caro (a terceira
trava do passo 1 valia num caminho e nao valia no outro, e foi assim que
"a juliana entrou no grupo" abria ficha pela IA). Um arquivo, uma aparelhagem.

═══════════════════════════════════════════════════════════════════════════
COMO ESTES TESTES RODAM SEM BANCO
═══════════════════════════════════════════════════════════════════════════

Duas tecnicas, escolhidas por guarda:

  · guardas de FLUXO (G1, G3, G4, G8): cada passo do `_atender` vira um
    GRAVADOR. O que se julga aqui nao e o que cada passo responde (isso ja tem
    teste proprio), e QUEM foi chamado, EM QUE ORDEM, e principalmente QUEM NAO
    foi chamado. Passo que nao devia rodar recebe uma resposta-armadilha:
    se a trava cair, a armadilha aparece na resposta e o teste morre.
  · guardas de PORTAO (G5, G6, G7): `portao.abrir_acao` roda DE VERDADE, com
    `listar_pendentes` trocado pela lista de fichas do cenario e uma sessao de
    mentira que so sabe `execute/add/commit`. E a maquina real decidindo teto,
    contradicao e recusa, com o mundo montado a mao.

Rodar: cd backend && python3 -m pytest -q tests/test_operador_guardas.py
"""
from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi", "anthropic", "httpx")

from app.models.acao_pendente import AcaoPendente  # noqa: E402
from app.services.operador import (  # noqa: E402
    acoes_remarcar,
    iniciativas,
    portao,
    porteiro,
    resolver,
)


if porteiro.interprete is None:  # pragma: no cover - deploy parcial
    pytest.skip(
        "porteiro.interprete e None neste ambiente: as guardas 0y (G3, G4, G8) "
        "julgam justamente o pre-filtro que mora nele, e sem o modulo elas "
        "passariam sem provar nada.",
        allow_module_level=True,
    )

TEXTO_COLAGEM = porteiro.interprete.TEXTO_PARECE_COLAGEM

CALL_ID = "11111111-1111-1111-1111-111111111111"
LEAD_ID = "22222222-2222-2222-2222-222222222222"


# ---------------------------------------------------------------------------
# Aparelhagem: banco de mentira, verbos de mentira, fichas de mentira
# ---------------------------------------------------------------------------


class _DbFalso:
    """Sessao que o portao consegue usar sem Postgres nenhum.

    `abrir_acao` precisa de exatamente quatro coisas: `execute` (o sorteio do
    codigo confere os codigos vivos), `add`, `commit` e `rollback`. Devolver
    lista vazia no `execute` significa "nenhum codigo vivo", que e verdade: as
    fichas do cenario entram pelo `listar_pendentes` trocado, nao pelo banco.
    """

    def __init__(self) -> None:
        self.adicionados: list[Any] = []
        self.commits = 0

    def execute(self, *_a: Any, **_kw: Any) -> list:
        return []

    def scalars(self, *_a: Any, **_kw: Any) -> list:
        return []

    def scalar(self, *_a: Any, **_kw: Any) -> None:
        return None

    def get(self, *_a: Any, **_kw: Any) -> None:
        return None

    def add(self, obj: Any) -> None:
        self.adicionados.append(obj)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        pass


class _LeadFalso:
    def __init__(self, nome: str = "Fabiana") -> None:
        self.nome = nome


class _CallFalsa:
    """So o que os caminhos de ficha leem da call: id, estado e o lead."""

    def __init__(self, nome_lead: str = "Fabiana", call_id: str = CALL_ID) -> None:
        self.id = call_id
        self.estado = "confirmada"
        self.lead = _LeadFalso(nome_lead)
        self.envios_pausados_em = None


def _verbo_falso(nome: str, descricao: str, *, exige_nome: bool = False) -> portao.Verbo:
    """Verbo registravel de verdade (o portao le `montar_ficha` e os flags).

    O miolo da ficha nao importa em nenhuma guarda daqui: o que se julga e a
    decisao do portao ANTES do miolo (teto, contradicao, recusa).
    """
    return portao.Verbo(
        nome=nome,
        montar_ficha=lambda _db, payload: f"corpo de {nome} ({payload.get('nome_lead', '?')})",
        revalidar=lambda _db, _acao: None,
        executar=lambda _db, _acao: portao.Execucao(ok=True, resumo="feito"),
        alvo_tipo="call",
        exige_nome_do_lead=exige_nome,
        descricao=descricao,
    )


def _ficha(verbo: str, codigo: str, alvo_id: str, nome_lead: str = "Fabiana") -> AcaoPendente:
    """Uma ficha VIVA no banco. Objeto do modelo real, so que nunca persistido."""
    return AcaoPendente(
        codigo=codigo,
        verbo=verbo,
        alvo_tipo="call",
        alvo_id=alvo_id,
        ficha_texto=f"FICHA (nada foi executado) · código {codigo}",
        payload={"nome_lead": nome_lead, "call_id": alvo_id},
        expira_em=datetime.now(timezone.utc) + timedelta(minutes=15),
        estado="pendente",
    )


@pytest.fixture
def registry(monkeypatch) -> dict[str, portao.Verbo]:
    """Os verbos do operador, registrados sem importar `acoes` (que puxa meio backend).

    Os nomes e os flags sao os reais: `marcar_no_show` dispara mensagem pro
    lead, entao exige o nome junto do codigo.
    """
    reg = {
        "marcar_realizada": _verbo_falso("marcar_realizada", "marcar call realizada"),
        "marcar_no_show": _verbo_falso(
            "marcar_no_show", "marcar não compareceu", exige_nome=True,
        ),
        "remarcar_call": _verbo_falso("remarcar_call", "remarcar call"),
        "enviar_degrau_resgate": _verbo_falso(
            "enviar_degrau_resgate", "enviar degrau da régua", exige_nome=True,
        ),
    }
    monkeypatch.setattr(portao, "REGISTRY", reg)
    return reg


@pytest.fixture
def pendentes(monkeypatch) -> list[AcaoPendente]:
    """A lista de fichas VIVAS do cenario. O teste enche, o portao le.

    Troca `portao.listar_pendentes` (que faria SELECT e expiraria vencidas) por
    uma leitura da lista. Devolve copia pra que o `cancelar` de verdade possa
    mexer no estado dos objetos sem mexer na lista que o cenario montou.
    """
    fichas: list[AcaoPendente] = []
    monkeypatch.setattr(portao, "listar_pendentes", lambda _db: list(fichas))
    return fichas


# ---------------------------------------------------------------------------
# Aparelhagem: os gravadores de passo do `_atender`
# ---------------------------------------------------------------------------

P_HORARIOS = "_tentar_horarios"     # passo 0a: executa SEM ficha
P_LIGUEI = "_tentar_liguei"         # passo 0b: executa SEM ficha
P_FLUXO_A = "_tentar_fluxo_a"       # passo 0c: executa SEM ficha
P_REMARCAR = "_tentar_remarcar"     # passo 0d: so abre ficha
P_CODIGO = "_codigo_sem_confirmo"   # passo 0e
P_ACAO = "_tentar_acao"             # passo 1: verbo por nome
P_IA = "_tentar_interprete"         # passo 1b: o interprete

BLOCO_0 = (P_HORARIOS, P_LIGUEI, P_FLUXO_A)


class _Passos:
    """Diario de bordo do `_atender`: quem foi chamado, em que ordem."""

    def __init__(self) -> None:
        self.diario: list[str] = []
        self.respostas: dict[str, str] = {}

    def responde(self, passo: str, texto: str) -> None:
        """Esse passo passa a responder esse texto (None por padrao = 'nao era comigo')."""
        self.respostas[passo] = texto

    def chamou(self, passo: str) -> bool:
        return passo in self.diario

    def antes_de(self, primeiro: str, segundo: str) -> bool:
        assert primeiro in self.diario, f"{primeiro} nem foi chamado"
        assert segundo in self.diario, f"{segundo} nem foi chamado"
        return self.diario.index(primeiro) < self.diario.index(segundo)


@pytest.fixture
def passos(monkeypatch) -> _Passos:
    """Cada passo do `_atender` vira gravador. Nenhum deles toca banco.

    `_tentar_acao` e `_tentar_interprete` devolvem tupla (a assinatura real),
    o resto devolve texto ou None.
    """
    p = _Passos()

    def _simples(nome: str):
        def _passo(*_a: Any, **_kw: Any) -> str | None:
            p.diario.append(nome)
            return p.respostas.get(nome)
        return _passo

    def _tupla(nome: str, segundo: Any):
        def _passo(*_a: Any, **_kw: Any) -> tuple[str | None, Any]:
            p.diario.append(nome)
            return p.respostas.get(nome), segundo
        return _passo

    for nome in (P_HORARIOS, P_LIGUEI, P_FLUXO_A, P_REMARCAR, P_CODIGO):
        monkeypatch.setattr(porteiro, nome, _simples(nome))
    monkeypatch.setattr(porteiro, P_ACAO, _tupla(P_ACAO, None))
    monkeypatch.setattr(porteiro, P_IA, _tupla(P_IA, False))
    return p


# ---------------------------------------------------------------------------
# Aparelhagem: o lead resolvido (sem banco)
# ---------------------------------------------------------------------------

FICHA_ABERTA = "[ABRIU A FICHA]"


@pytest.fixture
def lead_no_banco(monkeypatch):
    """Devolve `usar(nome)`: a partir dai o resolver acha UMA call JA INICIADA dele.

    Nao mexe no `_abrir_ficha`: quem usa esta fixture crua (G5, G6, G7) quer a
    corrente inteira rodando de verdade ate o `portao.abrir_acao`.
    """
    def _usar(nome: str) -> None:
        candidato = resolver.Candidato(
            call_id=CALL_ID,
            lead_id=LEAD_ID,
            nome_lead=nome,
            # Ja comecou: `_call_ja_iniciada` recusa call que nao aconteceu, e
            # essa recusa esconderia a trava que estas guardas querem ver.
            data_hora=datetime.now(timezone.utc) - timedelta(minutes=90),
            estado="confirmada",
        )
        busca = resolver.Busca(termo=nome.lower(), candidatos=[candidato])
        monkeypatch.setattr(resolver, "resolver_call", lambda *_a, **_kw: busca)
        monkeypatch.setattr(porteiro, "_call_do_candidato", lambda *_a: _CallFalsa(nome))
        # Quem responde isto de verdade e `operador/acoes.py` (import que puxa
        # meio backend). None significa "a ficha nao nasce condenada", que e o
        # mundo em que as guardas daqui querem julgar o portao.
        monkeypatch.setattr(porteiro, "_motivo_para_nao", lambda *_a, **_kw: None)

    return _usar


@pytest.fixture
def lead(monkeypatch, lead_no_banco):
    """`usar(nome)` com `_abrir_ficha` trocado por gravador, e devolve o gravador.

    As guardas do passo 1 (G2) julgam SE a ficha seria aberta, nao o texto dela.
    """
    aberturas: list[tuple[str, str]] = []

    def _abrir(_db, _call, nome_lead: str, intencao: str) -> str:
        aberturas.append((nome_lead, intencao))
        return FICHA_ABERTA

    def _usar(nome: str) -> list[tuple[str, str]]:
        lead_no_banco(nome)
        monkeypatch.setattr(porteiro, "_abrir_ficha", _abrir)
        return aberturas

    return _usar


class _IntencaoFalsa:
    """O que `_marcar_da_ia` le da resposta do interprete, e nada mais."""

    def __init__(self, nome: str, verbo: str) -> None:
        self.intencao = verbo
        self.tipo = "acao"
        self.lead = nome
        self.lead_do_catalogo = ""
        self.data_hora = None
        self.resposta_pronta = ""
        self.parafrase = ""


# ═══════════════════════════════════════════════════════════════════════════
# G1. ORDEM: o verbo por nome roda ANTES da IA
# ═══════════════════════════════════════════════════════════════════════════
#
# Custo de inverter: as 08h55 o scheduler manda "responda: fabiana veio /
# fabiana furou". Se a IA vier na frente, basta ela devolver `estado_da_call`
# com confianca media pro veredito do dia virar uma LEITURA da call. A call
# fica sem marcacao, a regua de recuperacao nunca liga, e ninguem percebe:
# a resposta que ele recebe tem cara de resposta certa.


def test_g1_o_veredito_das_0855_e_atendido_pelo_passo_1_e_a_ia_nem_e_chamada(passos):
    passos.responde(P_ACAO, "FICHA DO VEREDITO")
    # Armadilha: se a IA rodar antes, e ELA quem responde, e o veredito vira leitura.
    passos.responde(P_IA, "a call da Fabiana é hoje 09h00 e está confirmada")

    resposta = porteiro._atender(_DbFalso(), "fabiana veio")

    assert resposta == "FICHA DO VEREDITO"
    assert not passos.chamou(P_IA), (
        "a IA foi chamada com o veredito das 08h55 na mao: com ela na frente do "
        "passo 1, 'fabiana veio' vira leitura e a regua nunca liga"
    )


def test_g1_quando_o_passo_1_recusa_a_ia_recebe_a_frase_logo_depois(passos):
    """A ordem nao rouba nada da IA: passo 1 que devolve None cai nela na linha seguinte."""
    passos.responde(P_IA, "resposta da IA")

    resposta = porteiro._atender(
        _DbFalso(), "consegue jogar a call da juliana pra quinta 16h",
    )

    assert resposta == "resposta da IA"
    assert passos.antes_de(P_ACAO, P_IA)


def test_g1_a_ordem_esta_escrita_no_fonte_do_atender():
    """Guarda barata contra rearranjo: no fonte, o passo 1 aparece antes do 1b.

    Existe alem das duas de runtime porque ela quebra tambem no caso em que
    alguem move os passos pra dentro de um laco ou de um dispatch: la o teste
    de runtime ainda poderia passar por acidente de ordenacao do dicionario.
    """
    fonte = inspect.getsource(porteiro._atender)
    assert fonte.index("_tentar_acao(") < fonte.index("_tentar_interprete("), (
        "o passo 1 (verbo por nome) desceu pra depois da IA no `_atender`"
    )


# ═══════════════════════════════════════════════════════════════════════════
# G2. TRAVA A3: frase afirmativa de status NAO vira ficha de acao
# ═══════════════════════════════════════════════════════════════════════════
#
# Ela vale nos DOIS caminhos, e essa e a parte que ja esteve errada: ate
# 11/08/2026 o passo 1 recusava "a juliana entrou no grupo" por
# `termo_alem_do_nome` e a MESMA frase abria ficha pelo caminho da IA.
# O criterio e a FRASE inteira (o campo `lead` que o modelo extrai traz so
# "juliana", entao a trava aplicada nele passaria sempre e viraria teatro).

RECUSAR = [
    # (frase dele, nome do lead que o resolver acha)
    ("a juliana entrou no grupo", "Juliana"),
    ("a fabiana veio ou nao veio", "Fabiana"),
    ("me confirma que o marcos furou", "Marcos"),
    ("acho que a carol nao apareceu", "Carol"),
    (
        "gestor pode marcar que a fabiana veio na call de hoje, ela me confirmou",
        "Fabiana",
    ),
]

ABRIR = [
    ("fabiana veio", "Fabiana", porteiro.VERBO_MARCAR_REALIZADA),
    ("a fabiana furou", "Fabiana", porteiro.VERBO_MARCAR_NO_SHOW),
    ("marcos nao compareceu", "Marcos", porteiro.VERBO_MARCAR_NO_SHOW),
]


@pytest.mark.parametrize("frase,nome", RECUSAR)
def test_g2_palavra_chave_nao_abre_ficha_com_frase_de_status(lead, frase, nome):
    aberturas = lead(nome)

    resposta, aviso = porteiro._tentar_acao(_DbFalso(), resolver.normalizar(frase))

    assert aberturas == [], f"abriu ficha pra uma frase de status: {frase!r}"
    assert resposta is None, (
        f"{frase!r} devolveu resposta propria em vez de cair na rede de consulta"
    )
    assert aviso is None


@pytest.mark.parametrize("frase,nome", RECUSAR)
def test_g2_a_ia_tambem_nao_abre_ficha_com_frase_de_status(lead, frase, nome):
    """O buraco que existiu de verdade: a trava valia no passo 1 e nao na IA."""
    aberturas = lead(nome)
    verbo = porteiro.VERBO_MARCAR_REALIZADA
    intencao = _IntencaoFalsa(nome.lower(), verbo)

    resposta = porteiro._marcar_da_ia(
        _DbFalso(), intencao, verbo, resolver.normalizar(frase),
    )

    assert aberturas == [], f"a IA abriu ficha pra uma frase de status: {frase!r}"
    assert resposta is None


@pytest.mark.parametrize("frase,nome,verbo", ABRIR)
def test_g2_a_ordem_de_verdade_continua_abrindo_ficha(lead, frase, nome, verbo):
    """O outro lado da trava, e o que impede de a consertarem barrando tudo.

    Se estas tres pararem de abrir ficha, a trava deixou de separar pergunta de
    ordem e passou a barrar o dono: e o problema original com outra roupa.
    """
    aberturas = lead(nome)

    resposta, _aviso = porteiro._tentar_acao(_DbFalso(), resolver.normalizar(frase))

    assert resposta == FICHA_ABERTA, f"{frase!r} deixou de abrir ficha"
    assert len(aberturas) == 1
    nome_aberto, intencao = aberturas[0]
    assert nome_aberto == nome
    esperada = porteiro.VEIO if verbo == porteiro.VERBO_MARCAR_REALIZADA else porteiro.FUROU
    assert intencao == esperada


@pytest.mark.parametrize("frase,nome,verbo", ABRIR)
def test_g2_a_ordem_de_verdade_continua_abrindo_ficha_pela_ia(lead, frase, nome, verbo):
    aberturas = lead(nome)
    intencao = _IntencaoFalsa(nome.lower(), verbo)

    resposta = porteiro._marcar_da_ia(
        _DbFalso(), intencao, verbo, resolver.normalizar(frase),
    )

    assert resposta == FICHA_ABERTA, f"{frase!r} deixou de abrir ficha pela IA"
    assert len(aberturas) == 1


# ═══════════════════════════════════════════════════════════════════════════
# G3. PORTAO 0y: transcricao colada nao chega no bloco 0
# ═══════════════════════════════════════════════════════════════════════════
#
# O bloco 0 e o unico lugar do operador que EXECUTA sem ficha, e o passo 0a
# grava as duas metades VERBATIM como o {opcao_a}/{opcao_b} da M1, que e a
# mensagem que sai PRO LEAD. Com uma regua esperando horarios, colar
# "[10:32] Fabiana: consigo terca 14h ou quinta 10h" mandava o texto do lead
# pro proprio lead, sem ficha nenhuma.

TRANSCRICAO = "[10:32] Fabiana: consigo terça 14h ou quinta 10h"


def test_g3_transcricao_colada_nao_chega_no_bloco_0(passos):
    # Armadilha: se o bloco 0 rodar, e ele quem responde, e a resposta denuncia.
    passos.responde(P_HORARIOS, "Anotei pra Fabiana: [10:32] Fabiana: consigo terça 14h")

    resposta = porteiro._atender(_DbFalso(), TRANSCRICAO)

    for passo in BLOCO_0:
        assert not passos.chamou(passo), (
            f"{passo} rodou com texto colado do lead: e o unico caminho que "
            "executa sem ficha, e o 0a grava o texto de terceiro VERBATIM na "
            "mensagem que vai pro lead"
        )
    assert TEXTO_COLAGEM in resposta


def test_g3_o_helper_do_portao_condena_a_transcricao_e_ela_tinha_forma_de_bloco_0():
    """As duas metades do `if` do 0y, uma a uma.

    A segunda importa tanto quanto a primeira: e ela que faz o texto ser
    BARRADO COM AVISO em vez de barrado calado (ver G4).
    """
    assert porteiro._parece_colado_de_lead(TRANSCRICAO) is True
    assert porteiro._tem_forma_de_bloco0(
        TRANSCRICAO, resolver.normalizar(TRANSCRICAO),
    ) is True


# ═══════════════════════════════════════════════════════════════════════════
# G4. NAO PULAR CALADO: o portao que apaga um comando fala
# ═══════════════════════════════════════════════════════════════════════════
#
# Pular o bloco 0 em silencio era o pior dos dois mundos: o texto tinha forma
# de "os 2 horarios" ou de "liguei", o bloco 0 nao rodava, e algum passo la
# embaixo respondia OUTRA coisa. Ele saia da conversa achando que ficou
# registrado. Falha silenciosa e proibida no projeto.

COLADO_COM_FORMA_DE_LIGUEI = (
    "liguei pra fabiana\n"
    "[10:32] Fabiana: nao consigo hoje\n"
    "[10:35] Fabiana: pode ser terca?"
)


def test_g4_texto_barrado_com_forma_de_comando_avisa_em_vez_de_seguir(passos):
    # Armadilhas: os dois passos que atenderiam essa frase se o fluxo seguisse.
    passos.responde(P_REMARCAR, "Abri a ficha da remarcação da Fabiana")
    passos.responde(P_ACAO, "Abri a ficha de não compareceu da Fabiana")

    resposta = porteiro._atender(_DbFalso(), COLADO_COM_FORMA_DE_LIGUEI)

    assert TEXTO_COLAGEM in resposta, (
        "o bloco 0 foi pulado e o texto seguiu o fluxo: ele recebeu resposta de "
        "outro passo e sai achando que a ligacao ficou registrada"
    )
    for passo in BLOCO_0 + (P_REMARCAR, P_ACAO, P_IA):
        assert not passos.chamou(passo), f"{passo} rodou depois do portao 0y ter barrado"


def test_g4_o_cenario_e_mesmo_o_de_um_texto_barrado_com_forma_de_bloco_0():
    """Prova que a guarda acima nao esta passando por acidente de cenario."""
    norm = resolver.normalizar(COLADO_COM_FORMA_DE_LIGUEI)
    assert porteiro._parece_colado_de_lead(COLADO_COM_FORMA_DE_LIGUEI) is True
    assert porteiro._tem_forma_de_bloco0(COLADO_COM_FORMA_DE_LIGUEI, norm) is True


# ═══════════════════════════════════════════════════════════════════════════
# G5. TETO POR ORIGEM: o servidor nao cala o dono
# ═══════════════════════════════════════════════════════════════════════════
#
# Os degraus da regua maturam TODOS as 09h BR e abrem uma ficha por call em
# regua, com 60 minutos de validade. Com teto global, 5 calls em regua enchiam
# o teto sozinhas, sem ele digitar nada, e na hora seguinte "fabiana veio",
# "fabiana furou" e a remarcacao morriam todas.

DEGRAU = "enviar_degrau_resgate"

# Codigos no formato real (4 consoantes maiusculas), escritos a mao pra que a
# mensagem de erro do teste diga qual ficha e qual.
CODIGOS_REGUA = ("BCDF", "GHJK", "LMNP", "QRST", "VWXZ")
CODIGOS_DELE = ("BBBB", "CCCC", "DDDD", "FFFF", "GGGG")


def test_g5_cinco_fichas_do_servidor_nao_impedem_o_fabiana_veio(
    registry, pendentes, lead_no_banco,
):
    lead_no_banco("Fabiana")
    # O 09h00 da regua: 5 degraus maduros, todos com ficha aberta, nenhum pedido dele.
    pendentes.extend(
        _ficha(DEGRAU, cod, f"alvo-regua-{cod}") for cod in CODIGOS_REGUA
    )
    assert len(pendentes) >= portao.MAX_FICHAS_ABERTAS

    resposta = porteiro._tentar_acao(_DbFalso(), "fabiana veio")[0]

    assert "FICHA (nada foi executado)" in resposta, (
        "as fichas do SERVIDOR comeram o teto das acoes DELE: as 09h01 o "
        f"veredito do dia para de funcionar. Resposta: {resposta!r}"
    )


def test_g5_o_teto_dele_continua_existindo(registry, pendentes, lead_no_banco):
    """O outro lado: cinco fichas DELE ainda seguram a sexta.

    Sem esta, "consertar" o teto apagando ele passaria despercebido, e o freio
    de bug (verbo em laco enchendo o WhatsApp dele de codigo) sumiria junto.
    """
    lead_no_banco("Fabiana")
    pendentes.extend(
        _ficha("marcar_no_show", cod, f"alvo-dele-{cod}") for cod in CODIGOS_DELE
    )

    resposta = porteiro._tentar_acao(_DbFalso(), "fabiana veio")[0]

    assert "Não abri a ficha" in resposta
    assert "FICHA (nada foi executado)" not in resposta


def test_g5_a_origem_de_cada_verbo_e_a_conta_de_cada_origem(registry):
    """A tabela crua, pra que o motivo da guarda acima fique legivel.

    `marcar_no_show` fica na conta DELE de proposito mesmo sendo aberta pelo
    cron das 08h55: aquela ficha e uma PERGUNTA esperando a resposta dele.
    """
    assert portao.origem_do_verbo(DEGRAU) == portao.ORIGEM_SERVIDOR
    assert portao.origem_do_verbo("aprovar_resposta_lead") == portao.ORIGEM_SERVIDOR
    assert portao.origem_do_verbo("marcar_no_show") == portao.ORIGEM_GESTOR
    assert portao.origem_do_verbo("marcar_realizada") == portao.ORIGEM_GESTOR
    assert portao.origem_do_verbo("remarcar_call") == portao.ORIGEM_GESTOR
    assert portao.teto_da_origem(portao.ORIGEM_SERVIDOR) > portao.teto_da_origem(
        portao.ORIGEM_GESTOR
    )


# ═══════════════════════════════════════════════════════════════════════════
# G6. FICHAS CONTRADITORIAS: duas verdades opostas nao ficam vivas juntas
# ═══════════════════════════════════════════════════════════════════════════
#
# A dedup normal e por (verbo, alvo) e nao enxerga o par oposto. Dois codigos
# vivos dizendo o contrario transformam o `confirmo` em loteria, e o pior lado
# do sorteio liga a regua de cobranca num lead que compareceu.


def test_g6_a_ficha_nova_mata_a_oposta_da_mesma_call(registry, pendentes, lead_no_banco):
    lead_no_banco("Fabiana")
    antiga = _ficha("marcar_realizada", "BCDF", CALL_ID)
    pendentes.append(antiga)

    # Ele corrigindo o proprio veredito: "fabiana veio" e, logo depois, "fabiana furou".
    resposta = porteiro._tentar_acao(_DbFalso(), "fabiana furou")[0]

    assert antiga.estado == "cancelada", (
        "a ficha oposta continuou viva: sobraram dois codigos na tela do "
        "celular, um deles ligando a cobranca de quem compareceu"
    )
    assert "substitui a ficha BCDF" in resposta, (
        "a ficha nova nasceu sem dizer qual codigo ela matou: ele responde por "
        "memoria muscular o codigo que ainda esta na tela"
    )
    assert "FICHA (nada foi executado)" in resposta


def test_g6_a_ficha_oposta_de_OUTRA_call_nao_e_tocada(registry, pendentes, lead_no_banco):
    """A trava e por ALVO: no show da Carol nao pode morrer porque a Fabiana veio."""
    lead_no_banco("Fabiana")
    de_outra_call = _ficha("marcar_no_show", "GHJK", "outra-call-qualquer", "Carol")
    pendentes.append(de_outra_call)

    porteiro._tentar_acao(_DbFalso(), "fabiana veio")

    assert de_outra_call.estado == "pendente"


def test_g6_o_par_oposto_esta_declarado(registry):
    """A tabela crua da trava. `_contraditorias` sem alvo nao condena nada."""
    antiga = _ficha("marcar_realizada", "BCDF", CALL_ID)
    assert portao._contraditorias([antiga], "marcar_no_show", CALL_ID) == [antiga]
    assert portao._contraditorias([antiga], "marcar_no_show", "outra") == []
    assert portao._contraditorias([antiga], "marcar_no_show", None) == []
    assert portao._contraditorias([antiga], "remarcar_call", CALL_ID) == []


# ═══════════════════════════════════════════════════════════════════════════
# G7. RECUSA QUE EXPLICA: com o teto cheio, a frase diz o motivo e a saida
# ═══════════════════════════════════════════════════════════════════════════
#
# Frase muda em recusa legitima e o problema original com outra roupa: ele
# parava de conseguir marcar as 09h e nao tinha como saber por que nem como se
# desbloquear. Aqui o teto e estourado DE VERDADE (5 fichas dele na lista), pra
# que a guarda cubra a corrente inteira e nao so o helper.

MUDA = "Não consegui abrir a ficha agora"


@pytest.fixture
def teto_estourado(registry, pendentes) -> list[AcaoPendente]:
    """Cinco fichas DELE vivas: a proxima acao dele bate no teto de verdade.

    Os alvos sao outros de proposito: ficha oposta da MESMA call fica fora da
    conta do teto (ela vai morrer), e isso mascararia a recusa que se julga aqui.
    """
    pendentes.extend(
        _ficha("marcar_no_show", cod, f"alvo-dele-{cod}") for cod in CODIGOS_DELE
    )
    return pendentes


def _confere_recusa(resposta: str) -> None:
    assert MUDA not in resposta, "voltou a frase muda: ele nao sabe o motivo nem a saida"
    assert "Não abri a ficha" in resposta
    assert "esperando resposta" in resposta
    assert "cancela" in resposta, "a recusa nao ensina como se desbloquear"


def test_g7_caller_1_fabiana_veio(teto_estourado, lead_no_banco):
    """Caminho do porteiro: o veredito das 08h55."""
    lead_no_banco("Fabiana")

    _confere_recusa(porteiro._tentar_acao(_DbFalso(), "fabiana veio")[0])


def test_g7_caller_2_resposta_2_da_pergunta_pos_call(teto_estourado):
    """Caminho das iniciativas: ele responde `2` na pergunta pos call."""
    resposta = iniciativas._abrir_ficha_no_show(_DbFalso(), _CallFalsa())

    _confere_recusa(resposta)


def test_g7_caller_3_remarcacao(teto_estourado, monkeypatch):
    """Caminho da remarcacao: `acoes_remarcar`, que ja lia a frase boa.

    A previa e o corpo da ficha vem trocados porque eles puxam `routers.calls`
    (meio backend) e nao tem nada a ver com o que se julga aqui: o que importa
    e que a recusa do portao chegue inteira no gestor.
    """
    monkeypatch.setattr(
        acoes_remarcar, "_previa",
        lambda *_a, **_kw: ({"plano_token": "tok", "bloqueios": [], "avisos": []}, None),
    )
    monkeypatch.setattr(acoes_remarcar, "_pausa_automatica_da_regua", lambda *_a: False)
    monkeypatch.setattr(acoes_remarcar, "_corpo_ficha", lambda *_a, **_kw: "corpo da prévia")
    data_nova = datetime.now(timezone.utc) + timedelta(days=2)

    resposta = acoes_remarcar.abrir_ficha_remarcar(
        _DbFalso(), _CallFalsa(), "Fabiana", data_nova,
    )

    _confere_recusa(resposta)


def test_g7_erro_de_banco_continua_na_frase_de_sempre(
    registry, pendentes, lead_no_banco, monkeypatch,
):
    """O helper e fallback, nao troca: falha SEM motivo explicavel nao vira teto.

    Prometer "tem 5 fichas abertas" quando o banco caiu seria mentir sobre o
    estado do sistema, que e pior que a frase generica.
    """
    lead_no_banco("Fabiana")

    def _quebra(*_a: Any, **_kw: Any):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(portao, "abrir_acao", _quebra)

    resposta = porteiro._tentar_acao(_DbFalso(), "fabiana veio")[0]

    assert MUDA in resposta


# ═══════════════════════════════════════════════════════════════════════════
# G8. FRASE LEGITIMA PASSA: a guarda anti-regressao (a que mais importa)
# ═══════════════════════════════════════════════════════════════════════════
#
# O pedido que originou o lote inteiro: "preciso que o agente entenda uma
# linguagem 100% natural, preciso de agilidade e nao de decorar codigo".
# Cada trava acima e um `if` a mais no caminho do dono. Trava que barra frase
# legitima dele NAO e seguranca: e o "nao entendi" de volta, com crachá.
#
# As 7 frases abaixo sao as que ja foram barradas de verdade em algum momento
# do dia 11/08: multilinha (shift+enter e normal no WhatsApp), rotulo dele
# ("obs:", "aviso:", "hoje:"), e o par de horarios com ":" nas duas metades,
# que e a resposta que o PROPRIO servidor ensina.

LEGITIMAS = [
    "manda as 9:15 ou 16:45",
    "horarios da fabiana: terca 14:00 ou quinta 10:30",
    "remarca pra sexta 10:30",
    "liguei pra fabiana\nela nao atendeu",
    "obs: liguei pra fabiana",
    "aviso: a carol furou",
    "hoje: 4 calls",
]


@pytest.mark.parametrize("frase", LEGITIMAS)
def test_g8_o_portao_0y_nao_condena_frase_dele(frase):
    assert porteiro._parece_colado_de_lead(frase) is False, (
        f"o portao 0y condenou uma frase legitima dele: {frase!r}. Barrar frase "
        "dele nao e seguranca, e o problema original com outra roupa"
    )


@pytest.mark.parametrize("frase", LEGITIMAS)
def test_g8_a_frase_dele_chega_no_bloco_0_e_na_ia(passos, frase):
    passos.responde(P_IA, "resposta da IA")

    resposta = porteiro._atender(_DbFalso(), frase)

    for passo in BLOCO_0:
        assert passos.chamou(passo), f"{frase!r} nao chegou no {passo}"
    assert passos.chamou(P_IA), f"{frase!r} nao chegou na IA"
    assert resposta == "resposta da IA"
    assert TEXTO_COLAGEM not in resposta


def test_g8_o_pre_filtro_ainda_condena_o_que_tem_que_condenar():
    """O contraponto de G8: afrouxar ate deixar passar transcricao nao vale.

    Sem esta, "consertar" G8 devolvendo False sempre no pre-filtro passaria
    limpo, e o buraco do 0a (texto de terceiro virando mensagem pro lead)
    voltaria inteiro.
    """
    assert porteiro._parece_colado_de_lead(TRANSCRICAO) is True
    assert porteiro._parece_colado_de_lead(COLADO_COM_FORMA_DE_LIGUEI) is True
    assert porteiro._parece_colado_de_lead("horarios da fabiana: [10:32] Fabiana: terça 14h") is True
