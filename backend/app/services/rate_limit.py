"""Janela global anti-banimento: no maximo N mensagens por minuto pelo chip.

Contexto (auditoria 2026-07-08): o teto de 10 msg/min era garantido so pelo
delay 3-8s DENTRO de cada dispatcher, mas o _job_dispatcher encadeia 4
dispatchers no mesmo tick (macros, loop remarcacao, tentativas, lembretes) e
o agente/notificacoes enviam por fora — no pior caso o chip passava de 10/min.
Ban do chip = sistema inteiro parado (risco financeiro real).

Janela deslizante em memoria (processo unico do backend; nao precisa de banco):
- `registrar_envio()` — chamar apos TODO send_text real bem-sucedido.
- `janela_cheia()` — dispatchers consultam ANTES de enviar; se cheia, param o
  ciclo e deixam o restante pendente pro proximo tick (30s depois). Nunca
  bloqueia thread; a espera natural entre ciclos e o backoff.

O agente conversacional NAO e barrado pela janela (resposta a lead em tempo
real perde valor se atrasar), mas REGISTRA os envios — assim os dispatchers,
que toleram atraso, cedem a vez quando a conversa esta quente.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque


logger = logging.getLogger("nous.rate_limit")

_lock = threading.Lock()
_envios: deque[float] = deque()

JANELA_S = 60.0


def _max_por_min() -> int:
    try:
        return int(os.getenv("CHIP_MAX_MSG_POR_MIN") or "10")
    except ValueError:
        return 10


def _purgar(agora: float) -> None:
    corte = agora - JANELA_S
    while _envios and _envios[0] < corte:
        _envios.popleft()


def registrar_envio() -> None:
    """Registra 1 envio real na janela. Chamar apos sucesso de send_text."""
    agora = time.monotonic()
    with _lock:
        _purgar(agora)
        _envios.append(agora)


def janela_cheia() -> bool:
    """True se o chip ja atingiu o teto no ultimo minuto."""
    agora = time.monotonic()
    with _lock:
        _purgar(agora)
        cheia = len(_envios) >= _max_por_min()
    if cheia:
        logger.warning(
            "rate_limit.janela_cheia envios_no_minuto=%d teto=%d — dispatcher cede o ciclo",
            len(_envios), _max_por_min(),
        )
    return cheia
