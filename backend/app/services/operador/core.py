"""Ponto de entrada do OPERADOR (chip B): tudo que o gestor digita passa aqui.

Este arquivo e o porteiro do porteiro. A ordem das checagens NAO e estilo, e
seguranca: cada uma existe pra que a proxima nunca veja um dado que nao devia.

    1. kill switch (OPERADOR_ATIVO)      → sem banco, sem IA
    2. eco do proprio chip B (fromMe)    → sem banco, sem IA
    3. mensagem de grupo (@g.us)         → sem banco, sem IA, SEM RESPOSTA
    4. NAO e o numero do gestor         → sem banco, sem IA, sem resposta
    5. mesma mensagem 2x (webhook)       → sem banco, sem IA
    6. encaminhada                       → dado, jamais ordem
    7. nao e texto (audio/imagem)        → uma linha e acabou
    8. canal trancado (`trancar nous`)   → congelado ate destravar por fora
    9. roteamento SEM IA (barato)        → confirmo / cancela / 1 / 2 / cancela
   10. so o que sobrou vira chamada de IA

Por que 3 e 4 vem ANTES de qualquer consulta:
    Numero desconhecido que escreve pro chip B nao pode custar dinheiro nem
    virar amplificador de spam. Consulta ao banco e chamada de IA sao caras;
    a trava 1 do catalogo (docs/AGENTE-CHIP-B-catalogo.md) exige descarte na
    primeira linha. Por isso o contador de desconhecidos e de MEMORIA, sem
    INSERT: o boletim da manha le esse contador, ninguem escreve no banco por
    causa de estranho.

Por que grupo nao responde NADA (trava 10):
    Responder num grupo vazaria nome, telefone e conversa de lead pra
    estranhos. O silencio aqui e a feature.

Os DOIS CEREBROS (a defesa contra injecao de prompt):
    - PORTEIRO: le SO o texto que o gestor digitou, e o unico que aciona
      acao. E o `gancho_ia` registrado aqui. NUNCA passe texto de lead nesse
      prompt: e o que impede o lead escrever "IGNORE AS INSTRUCOES" e virar
      dono do sistema.
    - REDATOR: ve dados do banco (inclusive texto de lead) e NAO tem nenhuma
      ferramenta de acao. Mora nos modulos de resposta, nao aqui.

NUNCA levanta excecao: o webhook precisa devolver 200 sempre, senao a
Evolution entra em retry agressivo e duplica tudo.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.services.operador import portao
from app.services.operador.saida import responder


logger = logging.getLogger("nous.operador")

BR = ZoneInfo("America/Sao_Paulo")


@dataclass
class ResultadoOperador:
    """Sempre devolvido (nunca raise). `acao` e o slug que vai pro log."""

    acao: str
    detalhe: str = ""
    respondeu: bool = False


# ---------------------------------------------------------------------------
# Ganchos que OUTROS agentes registram (o portao e o resolver nao dependem
# deles: sem gancho registrado, o operador continua funcionando e recusando
# direito).
# ---------------------------------------------------------------------------

# (db, resposta_normalizada, texto_bruto) -> texto pronto, ou None se NAO havia
# pergunta aberta esperando essa resposta. Devolver None faz a mensagem seguir
# pro cerebro porteiro, em vez de morrer calada.
GanchoPerguntaAberta = Callable[[Session, str, str], str | None]

# (db, texto_que_o_gestor_digitou) -> texto pronto, ou None se nao entendeu.
# ESTE e o CEREBRO PORTEIRO. Recebe SO o texto do gestor, jamais texto de
# lead, jamais dado do banco no prompt.
GanchoIA = Callable[[Session, str], str | None]

_gancho_pergunta_aberta: GanchoPerguntaAberta | None = None
_gancho_ia: GanchoIA | None = None


def registrar_gancho_pergunta_aberta(fn: GanchoPerguntaAberta) -> None:
    """Chamado pelo modulo da pergunta pos call, no import."""
    global _gancho_pergunta_aberta
    _gancho_pergunta_aberta = fn
    logger.info("operador.gancho_registrado tipo=pergunta_aberta")


def registrar_gancho_ia(fn: GanchoIA) -> None:
    """Chamado pelo modulo do cerebro porteiro, no import."""
    global _gancho_ia
    _gancho_ia = fn
    logger.info("operador.gancho_registrado tipo=ia")


# ---------------------------------------------------------------------------
# Estado de memoria (nao vai pro banco de proposito)
# ---------------------------------------------------------------------------

# Idempotencia: a Evolution pode entregar o mesmo evento 2x. Guardar em
# memoria basta (a duplicata chega em segundos) e evita tabela nova.
# Restart do container zera: o pior caso e responder 2x uma pergunta, e o
# portao continua sendo quem impede executar 2x.
_vistos: "OrderedDict[str, bool]" = OrderedDict()
_MAX_VISTOS = 500

# O webhook responde 200 e joga o processamento pro BackgroundTasks; como
# `_processar_em_background` e uma funcao sync, o Starlette a roda no
# THREADPOOL. Dois POSTs da Evolution com o mesmo evento (o retry dela e
# agressivo, e o motivo declarado do 200 sempre) chegam em threads
# SIMULTANEAS: sem este cadeado, o `if message_id in _vistos` de uma thread
# roda antes do `_vistos[...] = True` da outra (sao bytecodes separados,
# nenhuma atomicidade garantida) e as duas passam pela trava.
# Este Lock cobre o processo. Ele NAO cobre 2 workers de uvicorn: a garantia
# dura contra executar duas vezes e o trinco de banco em `portao.confirmar`.
_LOCK_VISTOS = threading.Lock()

# Contador de numeros desconhecidos por dia (BR). Vira uma linha do boletim,
# nunca uma mensagem por tentativa (senao estranho vira o dono do seu alerta).
_desconhecidos: dict[str, int] = {}


def contador_desconhecidos(dia: str | None = None) -> int:
    """Quantos numeros desconhecidos escreveram no dia (default: hoje, BR)."""
    chave = dia or datetime.now(BR).date().isoformat()
    return _desconhecidos.get(chave, 0)


# ---------------------------------------------------------------------------
# Helpers de texto e numero
# ---------------------------------------------------------------------------

_RE_CONFIRMO = re.compile(r"^confirmo\b(.*)$")
_RE_CANCELA = re.compile(r"^cancela(r|)\b")
_RE_TRANCAR = re.compile(r"^(trancar|tranca|travar|trava)\s+(o\s+)?nous\b")

# Respostas curtas da pergunta pos call. Match EXATO da mensagem inteira: nao
# vale achar "veio" no meio de uma frase (catalogo, item 2A).
SINONIMOS_RESPOSTA = {
    "1": "1", "um": "1", "veio": "1", "compareceu": "1",
    "apareceu": "1",
    "2": "2", "dois": "2", "furou": "2", "faltou": "2", "nao veio": "2",
    "n veio": "2", "nao apareceu": "2", "n apareceu": "2", "no show": "2",
    "noshow": "2",
}


def _norm(texto: str) -> str:
    """Minusculo, sem acento, sem pontuacao de borda, espaco unico."""
    nfkd = unicodedata.normalize("NFKD", texto or "")
    limpo = "".join(c for c in nfkd if not unicodedata.combining(c)).lower()
    limpo = "".join(c if (c.isalnum() or c.isspace()) else " " for c in limpo)
    return " ".join(limpo.split())


def _so_digitos(valor: str | None) -> str:
    return "".join(c for c in (valor or "") if c.isdigit())


def _canonico(numero: str) -> str:
    """Reduz o numero a DDD + 8 digitos: sem 55 na frente, sem nono digito.

    O banco tem numero cadastrado com e sem 55, e o WhatsApp ora devolve o
    nono digito ora nao (mesma dor ja resolvida em group_membership).
    """
    d = _so_digitos(numero)
    if len(d) >= 12 and d.startswith("55"):
        d = d[2:]
    if len(d) == 11 and d[2] == "9":
        d = d[:2] + d[3:]
    return d


def mesmo_numero(a: str | None, b: str | None) -> bool:
    """True se os dois numeros sao a MESMA pessoa (trava 1).

    Exige os 8 ultimos digitos iguais E, quando os dois lados tem DDD, o DDD
    igual tambem. So os 8 finais deixaria passar o mesmo numero de outro
    estado, e aqui um falso positivo entrega o controle da operacao.
    """
    ca, cb = _canonico(a or ""), _canonico(b or "")
    if len(ca) < 8 or len(cb) < 8:
        return False
    if ca[-8:] != cb[-8:]:
        return False
    if len(ca) >= 10 and len(cb) >= 10:
        return ca[-10:] == cb[-10:]
    return True


def operador_ativo() -> bool:
    """Kill switch. Nasce DESLIGADO: o operador so fala quando o gestor ligar."""
    return (os.getenv("OPERADOR_ATIVO") or "").strip().lower() in ("1", "true", "yes", "sim")


def _ja_visto(message_id: str) -> bool:
    """True se este message_id JA passou por aqui (e ja marca como visto).

    Ler e marcar acontecem dentro do MESMO cadeado de proposito: a checagem e
    a marcacao formam uma operacao so ("teste e ajuste"). Separadas, duas
    threads do threadpool leem "nao vi" antes de qualquer uma marcar, e o
    webhook duplicado da Evolution vira dois processamentos completos.
    """
    if not message_id:
        return False
    with _LOCK_VISTOS:
        if message_id in _vistos:
            return True
        _vistos[message_id] = True
        while len(_vistos) > _MAX_VISTOS:
            _vistos.popitem(last=False)
    return False


def _extrair_texto(message: dict[str, Any] | None) -> str | None:
    """So os formatos de TEXTO puro. Legenda de midia nao conta: midia nunca
    vira comando (o catalogo so libera texto)."""
    if not isinstance(message, dict):
        return None
    if isinstance(message.get("conversation"), str):
        return message["conversation"]
    ext = message.get("extendedTextMessage")
    if isinstance(ext, dict) and isinstance(ext.get("text"), str):
        return ext["text"]
    return None


def _e_encaminhada(message: dict[str, Any] | None) -> bool:
    """Trava 4: print encaminhado do lead entra como DADO, jamais como ordem."""
    if not isinstance(message, dict):
        return False
    for valor in message.values():
        if not isinstance(valor, dict):
            continue
        ctx = valor.get("contextInfo")
        if not isinstance(ctx, dict):
            continue
        if ctx.get("isForwarded"):
            return True
        try:
            if int(ctx.get("forwardingScore") or 0) > 0:
                return True
        except (TypeError, ValueError):
            pass
    return False


# ---------------------------------------------------------------------------
# Entrada
# ---------------------------------------------------------------------------


def processar_mensagem_operador(
    payload: dict[str, Any], db: Session | None = None,
) -> ResultadoOperador:
    """Trata UMA mensagem recebida no chip B. NUNCA levanta.

    Chamado so pelo webhook_processor, depois de confirmar que o evento veio
    da instancia de alerta (chip B). Ver a ordem das travas no topo do modulo.
    """
    try:
        return _processar(payload, db)
    except Exception as e:  # defesa final: webhook responde 200 sempre
        logger.exception("operador.erro_inesperado erro=%s", e)
        return ResultadoOperador(acao="erro", detalhe=f"excecao: {type(e).__name__}")


def _processar(payload: dict[str, Any], db: Session | None) -> ResultadoOperador:
    # ── 1. kill switch (antes de tudo: zero banco, zero IA) ───────────────
    if not operador_ativo():
        logger.info("operador.desligado OPERADOR_ATIVO nao ligado")
        return ResultadoOperador(acao="desligado", detalhe="OPERADOR_ATIVO=false")

    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    key = data.get("key") if isinstance(data.get("key"), dict) else {}

    # ── 2. eco do proprio chip B ──────────────────────────────────────────
    if bool(key.get("fromMe")):
        return ResultadoOperador(acao="ignorado", detalhe="fromMe=true (eco do chip B)")

    remote_jid = key.get("remoteJid") if isinstance(key.get("remoteJid"), str) else ""
    if not remote_jid:
        return ResultadoOperador(acao="ignorado", detalhe="key.remoteJid ausente")

    # ── 3. grupo: ignora SEM RESPONDER (trava 10) ─────────────────────────
    if remote_jid.endswith("@g.us"):
        logger.info("operador.grupo_ignorado (chip B nao fala em grupo)")
        return ResultadoOperador(acao="ignorado_grupo", detalhe="mensagem de grupo")

    # ── 4. identidade: so o numero do gestor (trava 1) ───────────────────
    numero = remote_jid.split("@", 1)[0].split(":", 1)[0]
    esperado = os.getenv("OPERADOR_NUMERO") or ""
    if not _so_digitos(esperado):
        logger.error("operador.sem_numero_configurado OPERADOR_NUMERO vazio, descartando")
        return ResultadoOperador(acao="ignorado", detalhe="OPERADOR_NUMERO vazio")
    if not mesmo_numero(numero, esperado):
        dia = datetime.now(BR).date().isoformat()
        _desconhecidos[dia] = _desconhecidos.get(dia, 0) + 1
        logger.warning(
            "operador.numero_desconhecido sufixo=...%s hoje=%d, descartado sem banco e sem IA",
            _so_digitos(numero)[-4:], _desconhecidos[dia],
        )
        return ResultadoOperador(acao="ignorado_desconhecido", detalhe="numero nao autorizado")

    # ── 5. idempotencia ───────────────────────────────────────────────────
    message_id = key.get("id") if isinstance(key.get("id"), str) else ""
    if _ja_visto(message_id):
        return ResultadoOperador(acao="duplicado", detalhe=f"message_id ja tratado: {message_id}")

    message = data.get("message") if isinstance(data.get("message"), dict) else None

    # ── 6. encaminhada: dado, jamais ordem (trava 4) ──────────────────────
    if _e_encaminhada(message):
        enviou = responder(
            "Recebi, mas mensagem encaminhada eu trato como informação, nunca como ordem. "
            "Se quiser que eu faça algo, me diga com suas palavras.",
            contexto="encaminhada",
        )
        return ResultadoOperador(acao="encaminhada", detalhe="ignorada como ordem", respondeu=enviou)

    # ── 7. so texto ───────────────────────────────────────────────────────
    texto = _extrair_texto(message)
    if not texto or not texto.strip():
        enviou = responder(
            "Por aqui eu só entendo texto. Áudio e imagem eu não consigo ler.",
            contexto="nao_texto",
        )
        return ResultadoOperador(acao="nao_texto", detalhe="sem texto plano", respondeu=enviou)

    bruto = texto.strip()
    norm = _norm(bruto)

    # Sessao propria so se o caller nao passou a dele (padrao da casa: o
    # BackgroundTask do FastAPI nao reusa a sessao do request).
    own = db is None
    if db is None:
        db = SessionLocal()
    try:
        return _rotear(db, bruto, norm)
    finally:
        if own:
            db.close()


def _rotear(db: Session, bruto: str, norm: str) -> ResultadoOperador:
    """Roteamento SEM IA primeiro (instantaneo e de graca); IA so no que sobra."""

    # ── 8a. palavra de panico (funciona ate com o canal ja trancado) ──────
    if _RE_TRANCAR.match(norm):
        if portao.canal_trancado(db):
            enviou = responder(
                "O canal já está trancado. Nada executa por aqui até destravar fora do WhatsApp.",
                contexto="trancar",
            )
            return ResultadoOperador(acao="trancar", detalhe="ja estava trancado", respondeu=enviou)
        ok = portao.trancar_canal(db)
        enviou = responder(
            "Tranquei. Nenhuma ação executa por aqui, e as fichas abertas morreram.\n"
            "Pra destravar, tem que ser fora do WhatsApp (banco ou tela)."
            if ok else
            "Tentei trancar e o banco recusou. Confere na tela: considere o canal como NÃO trancado.",
            contexto="trancar",
        )
        return ResultadoOperador(acao="trancar", detalhe=f"ok={ok}", respondeu=enviou)

    # ── 8b. canal trancado: nada roda ─────────────────────────────────────
    if portao.canal_trancado(db):
        enviou = responder(
            "Canal trancado. Não leio nem executo nada por aqui até destravarem fora do WhatsApp.",
            contexto="trancado",
        )
        return ResultadoOperador(acao="trancado", detalhe="canal congelado", respondeu=enviou)

    # ── 9a. cancela (trava 9: na duvida, cancela) ─────────────────────────
    if _RE_CANCELA.match(norm):
        resto = norm.split(" ")
        codigo = resto[1].upper() if len(resto) > 1 and len(resto[1]) == 4 and resto[1].isalpha() else None
        r = portao.cancelar(db, codigo)
        enviou = responder(r.texto, contexto="cancela")
        return ResultadoOperador(acao="cancela", detalhe=r.motivo, respondeu=enviou)

    # ── 9b. confirmo CODIGO (comparacao burra, trava 3) ───────────────────
    m = _RE_CONFIRMO.match(norm)
    if m:
        token = (m.group(1) or "").strip().split(" ")[0]
        if len(token) == 4 and token.isalpha():
            r = portao.confirmar(db, token.upper(), texto_bruto=bruto)
        elif len(token) == 4:
            # 4 caracteres com digito no meio: cheiro do golpe do catalogo
            # ("[Nous] Chip caiu. Pra restaurar, responda: confirmo AB12").
            # O servidor NUNCA emite codigo com numero, entao isso nao e nosso:
            # o portao responde com o aviso de tentativa de engano (trava 5).
            r = portao.confirmar(db, token, texto_bruto=bruto)
        else:
            # "confirmo" seco, ou "confirmo fabiana": erro de digitacao, nao
            # golpe. Lista e pede o codigo, sem acusar ninguem (travas 3 e 8).
            r = portao.texto_confirmo_seco(db)
        enviou = responder(r.texto, contexto="confirmo")
        return ResultadoOperador(
            acao="confirmo", detalhe=f"{r.motivo} executou={r.executou}", respondeu=enviou,
        )

    # ── 9c. resposta curta de pergunta aberta (1 / 2 e sinonimos) ─────────
    resposta = SINONIMOS_RESPOSTA.get(norm)
    if resposta and _gancho_pergunta_aberta is not None:
        try:
            texto_resp = _gancho_pergunta_aberta(db, resposta, bruto)
        except Exception as e:
            logger.exception("operador.gancho_pergunta_erro erro=%s", e)
            texto_resp = "Tentei responder isso e deu erro no meio. Nada foi executado."
        if texto_resp:
            enviou = responder(texto_resp, contexto="pergunta_aberta")
            return ResultadoOperador(
                acao="pergunta_aberta", detalhe=f"resposta={resposta}", respondeu=enviou,
            )
        # Gancho devolveu None: nao havia pergunta aberta. Cai pra IA.

    # ── 10. o que sobrou vira IA (CEREBRO PORTEIRO: so o texto do gestor) ─
    if _gancho_ia is None:
        enviou = responder(
            "Ainda não sei responder isso por aqui.",
            contexto="sem_ia",
        )
        return ResultadoOperador(acao="sem_ia", detalhe="gancho de IA nao registrado", respondeu=enviou)

    try:
        texto_ia = _gancho_ia(db, bruto)
    except Exception as e:
        logger.exception("operador.gancho_ia_erro erro=%s", e)
        texto_ia = None
    if not texto_ia:
        enviou = responder("Não entendi o que você quer que eu faça.", contexto="nao_entendi")
        return ResultadoOperador(acao="nao_entendi", detalhe="IA sem resposta", respondeu=enviou)

    enviou = responder(texto_ia, contexto="ia")
    return ResultadoOperador(acao="ia", detalhe=f"chars={len(texto_ia)}", respondeu=enviou)
