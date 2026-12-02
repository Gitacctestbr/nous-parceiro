"""MEMORIA CURTA do operador: 10 minutos, 1 contexto por conversa, zero banco.

Existe por causa da pergunta encadeada. O gestor digita no celular, entre uma
call e outra, e fala como se falasse com gente:

    ele:  a carol entrou no grupo?
    nous: entrou 09h12, respondeu 2 vezes.
    ele:  e o marcos?

Sem memoria, "e o marcos?" vira a ficha generica do Marcos (ou nada). Com este
modulo, o porteiro sabe que a ULTIMA intencao foi prontidao e responde
prontidao do Marcos. O mesmo vale pra intencao que chegou SEM alvo ("consegue
ver a data da call de um lead?"): o porteiro pergunta "de quem?" e guarda a
intencao aqui, entao a proxima mensagem, que e so um nome, resolve.

═══════════════════════════════════════════════════════════════════════════
AS 3 REGRAS DURAS (criterio de aprovacao desta feature)
═══════════════════════════════════════════════════════════════════════════

1. SO ENTRA TEXTO QUE O GESTOR DIGITOU, OU IDENTIFICADOR DO SISTEMA.
   Aceito: (a) `lead_termo`, o pedaco de texto DELE ja normalizado por
   `resolver.limpar_termo`; (b) identificador resolvido pelo sistema (call_id,
   nome de consulta do registry, rotulo de periodo).
   PROIBIDO: `Mensagem.texto`, payload de alerta, nome de grupo, pushName, ou
   qualquer campo que o LEAD escreveu. E a mesma parede dos 2 cerebros: o
   porteiro nunca ve texto de lead, e a memoria alimenta o porteiro.
   A regra e codigo, nao so promessa: `lembrar` recusa `lead_termo` com mais
   de MAX_TERMO_CHARS ou com quebra de linha (loga e grava None). Fala de lead
   e longa e tem quebra de linha; nome de gente nao.

2. MEMORIA NUNCA AUTORIZA ACAO.
   Este modulo nao importa portao, nao importa acoes, nao conhece verbo nenhum
   e nao tem sessao de banco. Tudo que ele destrava sao CONSULTAS de leitura.
   `intencao_pendente` so pode ser nome de consulta com `precisa_alvo=True`: a
   checagem contra `consultas.CONSULTAS` acontece no porteiro ANTES de gravar e
   DE NOVO na hora de consumir (aqui nao da pra checar sem importar app.*, e
   importar app.* seria abrir a porta que o desenho fecha). O `confirmo`
   continua exigindo codigo de 4 letras, resolvido no core, que nem chega aqui.

3. EXPIRA EM 10 MINUTOS (VALIDADE_S) E GUARDA NO MAXIMO MAX_CONVERSAS
   registros, com purga do mais velho na hora de inserir. Contexto vencido nao
   e lido: `ler` apaga e devolve None. Nao existe leitor de contexto velho.

═══════════════════════════════════════════════════════════════════════════
ONDE MORA, E POR QUE NAO E TABELA
═══════════════════════════════════════════════════════════════════════════

Dict de modulo protegido por `threading.Lock` (o webhook roda em thread do
pool do FastAPI). Reinicio do processo perde tudo, POR DECISAO: contexto de 10
minutos nao vale uma migration, nao vale um INSERT por mensagem e nao pode
prender deploy a estado. O pior caso de um restart e o gestor repetir o nome
do lead uma vez.

Zero import de `app.*` de proposito: e o que deixa o modulo testavel sem pip e
sem banco, e o que garante, por construcao, que ele nunca vira caminho de acao.

═══════════════════════════════════════════════════════════════════════════
QUEM LE CADA CAMPO (pra ninguem achar que tem campo morto)
═══════════════════════════════════════════════════════════════════════════

    intencao_pendente      porteiro, passo 4 (nome solto resolve a pendencia)
    ultima_intencao        porteiro, passos 3c e 4b
    ultimo_lead_termo      porteiro, passo 3c
    ultimo_lead_call_id    linha de log do passo 5 e do `_responder_consulta`
    ultimo_periodo_rotulo  idem

Os dois ultimos sao TELEMETRIA DECLARADA, nao rota de decisao: existem pra um
`SELECT` futuro explicar por que o operador respondeu o que respondeu. Se um
dia virarem entrada de decisao, a mudanca passa pelas 3 regras duras de novo.

NUNCA levanta: qualquer erro vira `logger.warning` e o comportamento de "nao
tinha contexto". Memoria curta com defeito nao pode derrubar a resposta.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone


logger = logging.getLogger("nous.operador.contexto")


# O core (trava 4) so deixa o numero do gestor chegar no porteiro, e a
# assinatura do gancho (`db, texto`) nao carrega remetente. Entao existe UMA
# conversa, e a chave e constante. MAX_CONVERSAS abaixo e freio de bug, nao
# regra de negocio: se um dia entrar um segundo operador, a chave vira o numero
# e o resto do modulo continua igual.
CHAVE_UNICA = "operador"

# 10 minutos. Curto de proposito: memoria longa vira surpresa ("por que ele
# respondeu do Marcos se eu perguntei outra coisa?").
VALIDADE_S = 600

MAX_CONVERSAS = 4

# Nome de gente cabe em 40 caracteres e nao tem quebra de linha. Fala de lead
# nao cabe. Este numero e a regra dura 1 escrita como codigo.
MAX_TERMO_CHARS = 40

# Identificadores do sistema (call_id, rotulo de periodo): tetos generosos, so
# pra nada absurdo entrar num dict de RAM que vive num processo de producao.
MAX_ID_CHARS = 60
MAX_ROTULO_CHARS = 40

# Nome de consulta do registry: minusculo, sem espaco, tamanho de identificador.
MIN_NOME_CHARS = 2
MAX_NOME_CHARS = 40


@dataclass(frozen=True)
class Contexto:
    """O ULTIMO contexto util de uma conversa. Um por chave, nunca historico."""

    intencao_pendente: str | None    # consulta com precisa_alvo=True esperando o nome
    ultima_intencao: str | None      # consulta que respondeu por ultimo
    ultimo_lead_termo: str | None    # TERMO QUE O GESTOR DIGITOU (ja por limpar_termo)
    ultimo_lead_call_id: str | None  # id resolvido pelo SISTEMA (auditoria/log)
    ultimo_periodo_rotulo: str | None
    ts: datetime                     # UTC aware


_REGISTRO: dict[str, Contexto] = {}
_TRAVA = threading.Lock()


# ---------------------------------------------------------------------------
# Validacao de entrada (a regra dura 1, em codigo)
# ---------------------------------------------------------------------------


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _chave(valor: str | None) -> str:
    bruto = (valor or "").strip()
    return bruto[:60] if bruto else CHAVE_UNICA


def _nome_de_consulta(valor: object) -> str | None:
    """Nome de consulta do registry, ou None.

    Nao consulta `consultas.CONSULTAS` (importar app.* aqui derrubaria o
    isolamento do modulo): confere so o FORMATO de identificador. Quem confere
    a existencia e o `precisa_alvo` e o porteiro, antes de gravar e de novo na
    hora de consumir.
    """
    if not isinstance(valor, str):
        return None
    nome = valor.strip()
    if not (MIN_NOME_CHARS <= len(nome) <= MAX_NOME_CHARS):
        return None
    if nome != nome.lower() or not nome.isascii():
        return None
    if not nome.replace("_", "").isalnum():
        return None
    return nome


def _termo_do_gestor(valor: object) -> str | None:
    """Termo digitado por ELE. Recusa o que tem cara de texto de terceiro."""
    if valor is None:
        return None
    if not isinstance(valor, str):
        logger.warning("operador.contexto.termo_recusado motivo=nao_e_texto")
        return None
    termo = valor.strip()
    if not termo:
        return None
    if len(termo) > MAX_TERMO_CHARS or "\n" in termo or "\r" in termo:
        logger.warning(
            "operador.contexto.termo_recusado motivo=longo_ou_multilinha chars=%d",
            len(termo),
        )
        return None
    return termo


def _identificador(valor: object, teto: int) -> str | None:
    """id/rotulo vindo do SISTEMA. Corta e recusa multilinha, sem drama."""
    if valor is None:
        return None
    if not isinstance(valor, str):
        valor = str(valor)
    limpo = valor.strip()
    if not limpo:
        return None
    if "\n" in limpo or "\r" in limpo:
        logger.warning("operador.contexto.identificador_recusado motivo=multilinha")
        return None
    return limpo[:teto]


# ---------------------------------------------------------------------------
# Registro (sempre sob trava)
# ---------------------------------------------------------------------------


def _venceu(ctx: Contexto, agora: datetime) -> bool:
    try:
        return (agora - ctx.ts) > timedelta(seconds=VALIDADE_S)
    except Exception:  # ts corrompido: trata como vencido, nunca como valido
        return True


def _gravar(chave: str, ctx: Contexto) -> None:
    """Escreve o registro NOVO, purga vencidos e respeita MAX_CONVERSAS."""
    agora = ctx.ts
    with _TRAVA:
        for k in [k for k, v in _REGISTRO.items() if _venceu(v, agora)]:
            _REGISTRO.pop(k, None)
        _REGISTRO[chave] = ctx
        while len(_REGISTRO) > MAX_CONVERSAS:
            mais_velha = min(_REGISTRO.items(), key=lambda item: item[1].ts)[0]
            _REGISTRO.pop(mais_velha, None)


# ---------------------------------------------------------------------------
# API publica
# ---------------------------------------------------------------------------


def ler(chave: str = CHAVE_UNICA) -> Contexto | None:
    """O contexto vivo dessa conversa, ou None. Vencido e APAGADO na leitura."""
    try:
        alvo = _chave(chave)
        agora = _agora()
        with _TRAVA:
            ctx = _REGISTRO.get(alvo)
            if ctx is None:
                return None
            if _venceu(ctx, agora):
                _REGISTRO.pop(alvo, None)
                return None
            return ctx
    except Exception as e:
        logger.warning("operador.contexto.ler_falhou erro=%s", e)
        return None


def lembrar(
    chave: str = CHAVE_UNICA,
    *,
    intencao: str | None,
    lead_termo: str | None = None,
    lead_call_id: str | None = None,
    periodo_rotulo: str | None = None,
) -> None:
    """Grava o contexto da resposta que acabou de sair. NUNCA levanta.

    SOBRESCREVE TUDO, inclusive zerando o que nao foi passado, e zera
    `intencao_pendente`. E o "no maximo 1 contexto por conversa" ao pe da letra:
    merge parcial carregaria lead velho pra assunto novo, que e exatamente a
    surpresa que a memoria curta existe pra evitar.
    """
    try:
        _gravar(
            _chave(chave),
            Contexto(
                intencao_pendente=None,
                ultima_intencao=_nome_de_consulta(intencao),
                ultimo_lead_termo=_termo_do_gestor(lead_termo),
                ultimo_lead_call_id=_identificador(lead_call_id, MAX_ID_CHARS),
                ultimo_periodo_rotulo=_identificador(periodo_rotulo, MAX_ROTULO_CHARS),
                ts=_agora(),
            ),
        )
    except Exception as e:
        logger.warning("operador.contexto.lembrar_falhou erro=%s", e)


def guardar_pendencia(
    chave: str, intencao: str, *, periodo_rotulo: str | None = None,
) -> None:
    """Guarda a intencao que ficou esperando um nome ("de quem?"). NUNCA levanta.

    Tambem grava um registro NOVO e completo: pendencia nasce sem lead, e
    carregar o lead da pergunta anterior faria a resposta seguinte falar de
    outra pessoa. Nome de consulta invalido nao vira pendencia (loga e sai): o
    porteiro ja checou o registry, isto aqui e a segunda tranca.
    """
    try:
        nome = _nome_de_consulta(intencao)
        if nome is None:
            logger.warning("operador.contexto.pendencia_recusada intencao=%r", intencao)
            return
        _gravar(
            _chave(chave),
            Contexto(
                intencao_pendente=nome,
                ultima_intencao=None,
                ultimo_lead_termo=None,
                ultimo_lead_call_id=None,
                ultimo_periodo_rotulo=_identificador(periodo_rotulo, MAX_ROTULO_CHARS),
                ts=_agora(),
            ),
        )
    except Exception as e:
        logger.warning("operador.contexto.guardar_pendencia_falhou erro=%s", e)


def consumir_pendencia(chave: str = CHAVE_UNICA) -> str | None:
    """Devolve a intencao pendente e a APAGA na mesma chamada (single shot).

    Single shot de proposito: pendencia que sobrevive ao proprio uso responderia
    a mesma pergunta duas vezes, com nomes diferentes, sem ele pedir.
    """
    try:
        alvo = _chave(chave)
        agora = _agora()
        with _TRAVA:
            ctx = _REGISTRO.get(alvo)
            if ctx is None:
                return None
            if _venceu(ctx, agora):
                _REGISTRO.pop(alvo, None)
                return None
            if not ctx.intencao_pendente:
                return None
            _REGISTRO[alvo] = replace(ctx, intencao_pendente=None)
            return ctx.intencao_pendente
    except Exception as e:
        logger.warning("operador.contexto.consumir_falhou erro=%s", e)
        return None


def esquecer(chave: str = CHAVE_UNICA) -> None:
    """Joga o contexto fora. Chamado quando o porteiro nao entendeu a frase:
    contexto morto nao pode surpreender depois."""
    try:
        with _TRAVA:
            _REGISTRO.pop(_chave(chave), None)
    except Exception as e:
        logger.warning("operador.contexto.esquecer_falhou erro=%s", e)
