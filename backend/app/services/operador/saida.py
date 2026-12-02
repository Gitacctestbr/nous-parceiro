"""Saida do operador: a UNICA porta por onde o chip B fala com o gestor.

Por que uma porta so:
    Se cada modulo do operador chamar a Evolution na mao, um dia um deles vai
    mandar texto de lead cru pro celular do gestor. E texto de lead e
    territorio hostil: o lead pode escrever uma mensagem que se PARECE com o
    sistema ("[Nous] Chip caiu. Pra restaurar, responda: confirmo AB12") e o
    gestor nao tem como distinguir no balao do WhatsApp (trava 5 do catalogo
    docs/AGENTE-CHIP-B-catalogo.md).

    Com uma porta so, a sanitizacao mora num lugar so: `citar()`.

Regras duras deste modulo:
    1. `responder()` NUNCA levanta. Ele roda dentro do webhook, que precisa
       devolver 200 sempre (senao a Evolution faz retry agressivo).
    2. Envia pelo chip B (`get_alert_evolution_client`), nunca pelo chip A:
       o chip A tem janela anti-ban a preservar pros leads, e conversa com o
       gestor nao pode consumir essa janela.
    3. Todo texto de terceiro (lead, pushName, nome de grupo) passa por
       `citar()` ANTES de entrar numa frase.
"""
from __future__ import annotations

import logging
import os
import re

from app.services.log_operacao import registrar as registrar_log


logger = logging.getLogger("nous.operador.saida")


# Prefixo reservado do SISTEMA. So mensagem nascida do Nous pode comecar com
# isso; `citar()` neutraliza qualquer tentativa de terceiro de usar o prefixo.
PREFIXO_SISTEMA = "[Nous]"

# Limite de uma citacao de terceiro (trava 5: uma linha so, cortada em 120).
LIMITE_CITACAO = 120

# Pega `[Nous]` em qualquer caixa, com espaco no meio, e nos colchetes
# lookalike que o WhatsApp renderiza igual (fullwidth e CJK).
_RE_PREFIXO_FALSO = re.compile(r"[\[［【]\s*nous\s*[\]］】]", re.IGNORECASE)


def numero_operador() -> str:
    """Numero do gestor (chip A), so digitos. Vazio = operador sem destino.

    Env OPERADOR_NUMERO. Deliberadamente SEPARADA de ALERT_WHATSAPP_NUMBER:
    sao o mesmo numero hoje, mas nao a mesma decisao. Um dia o alerta pode ir
    pra um grupo de plantao; quem MANDA no operador continua sendo uma pessoa.
    """
    return "".join(c for c in (os.getenv("OPERADOR_NUMERO") or "") if c.isdigit())


def citar(texto: str | None, limite: int = LIMITE_CITACAO) -> str:
    """Prepara texto de TERCEIRO pra entrar numa mensagem nossa (trava 5).

    Faz, nesta ordem:
      - neutraliza `[Nous]` em qualquer posicao e caixa (vira `Nous` seco);
      - mata quebra de linha, tab e espaco repetido: a citacao ocupa 1 linha,
        entao nunca consegue simular uma mensagem nova do sistema;
      - troca aspas duplas por simples, pra citacao nao "fechar" cedo;
      - corta em `limite` caracteres;
      - devolve entre aspas.

    Texto vazio vira `(sem texto)` SEM aspas: uma citacao vazia entre aspas
    parece dado, e a ausencia de dado precisa parecer ausencia.
    """
    bruto = "" if texto is None else str(texto)
    if not bruto.strip():
        return "(sem texto)"

    limpo = _RE_PREFIXO_FALSO.sub("Nous", bruto)
    limpo = limpo.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    limpo = " ".join(limpo.split())
    limpo = limpo.replace('"', "'")
    if not limpo:
        return "(sem texto)"
    if len(limpo) > limite:
        limpo = limpo[: max(1, limite - 1)].rstrip() + "…"
    return f'"{limpo}"'


def responder(texto: str, *, contexto: str = "") -> bool:
    """Manda UMA mensagem pro gestor pelo chip B. NUNCA levanta.

    Retorna True se a Evolution aceitou. Falha vira log (nunca excecao, nunca
    silencio: falha silenciosa e proibida no projeto).

    `contexto` e um rotulo curto pro log ("resposta_confirmo", "boletim"),
    nao aparece na mensagem.
    """
    corpo = (texto or "").strip()
    if not corpo:
        logger.warning("operador.saida.texto_vazio contexto=%s", contexto or "?")
        return False

    destino = numero_operador()
    if not destino:
        # Sem destino nao ha o que fazer, mas o texto NAO pode sumir calado:
        # loga o que teria sido dito, pra reconstruir o dia depois.
        logger.error(
            "operador.saida.sem_destino OPERADOR_NUMERO vazio contexto=%s texto=%r",
            contexto or "?", corpo[:200],
        )
        return False

    # Log so com o sufixo do numero: o resto e ruido e dado pessoal em disco.
    sufixo = destino[-4:]
    try:
        from app.services.whatsapp import get_alert_evolution_client

        envio = get_alert_evolution_client().send_text(destino, corpo)
    except Exception as e:  # defesa final: webhook responde 200 sempre
        logger.exception("operador.saida.excecao contexto=%s erro=%s", contexto or "?", e)
        registrar_log(
            "sistema", "operador.responder", alvo=f"...{sufixo}", resultado="erro",
            detalhe={"contexto": contexto, "erro": type(e).__name__},
        )
        return False

    if envio.erro:
        logger.error(
            "operador.saida.erro contexto=%s erro=%s texto=%r",
            contexto or "?", envio.erro, corpo[:120],
        )
        registrar_log(
            "sistema", "operador.responder", alvo=f"...{sufixo}", resultado="erro",
            detalhe={"contexto": contexto, "erro": envio.erro},
        )
        return False

    logger.info(
        "operador.saida.ok contexto=%s chars=%d mock=%s",
        contexto or "?", len(corpo), envio.mock,
    )
    registrar_log(
        "sistema", "operador.responder", alvo=f"...{sufixo}", resultado="ok",
        detalhe={"contexto": contexto, "chars": len(corpo), "mock": envio.mock},
    )
    return True
