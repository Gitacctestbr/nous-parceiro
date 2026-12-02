"""Envs dos lembretes no privado, lidas na hora (padrao do Nous: os.getenv no
momento do uso, nunca cacheado no import, pra virar a chave sem rebuild).

LEMBRETE_PRIVADO_ATIVO        kill switch do ENVIO. Padrao false: o passo do
                              dispatcher nao faz nada. Os lembretes nascem
                              igual (ficam prontos), so nao saem.
LEMBRETE_PRIVADO_MODO_TESTE   padrao true. Nao chama o WhatsApp, grava
                              'simulado'. Qualquer valor que nao seja
                              explicitamente falso conta como true.
LEMBRETE_PRIVADO_TETO_DIA     maximo de privados enviados por dia (BRT).
                              Padrao 12.
LEMBRETE_PRIVADO_NUMEROS_TESTE_ARQUIVO  JSON opcional com os numeros que
                              recebem de verdade MESMO no modo teste (lista
                              de numeros, ou {"numeros": [...]}). Padrao
                              /app/var/lembrete_privado/numeros_teste.json.

Envio real pra qualquer lead so com ATIVO true E MODO_TESTE explicitamente
falso (`envio_real_ligado`).
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

logger = logging.getLogger("nous.lembrete_privado.config")

TETO_DIA_PADRAO = 12
NUMEROS_TESTE_ARQUIVO_PADRAO = "/app/var/lembrete_privado/numeros_teste.json"

_VERDADEIROS = {"1", "true", "yes", "sim", "on"}
_FALSOS = {"0", "false", "no", "nao", "não", "off"}


def ativo() -> bool:
    return (os.getenv("LEMBRETE_PRIVADO_ATIVO") or "").strip().lower() in _VERDADEIROS


def modo_teste() -> bool:
    return (os.getenv("LEMBRETE_PRIVADO_MODO_TESTE") or "").strip().lower() not in _FALSOS


def envio_real_ligado() -> bool:
    return ativo() and not modo_teste()


def teto_dia() -> int:
    try:
        valor = int((os.getenv("LEMBRETE_PRIVADO_TETO_DIA") or "").strip())
    except ValueError:
        return TETO_DIA_PADRAO
    return valor if valor > 0 else TETO_DIA_PADRAO


def numeros_teste_arquivo() -> Path:
    return Path(
        (os.getenv("LEMBRETE_PRIVADO_NUMEROS_TESTE_ARQUIVO") or "").strip()
        or NUMEROS_TESTE_ARQUIVO_PADRAO
    )


def numeros_liberados_no_teste() -> set[str]:
    """Numeros (so digitos, ja normalizados com 55) que recebem de verdade no
    modo teste. Arquivo ausente ou quebrado = nenhum (o lado seguro)."""
    from app.services.numero_whatsapp import NumeroInvalido, normalizar

    caminho = numeros_teste_arquivo()
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return set()
    except (OSError, ValueError) as e:
        logger.warning("lembrete_privado.numeros_teste_ilegivel arquivo=%s erro=%s", caminho, e)
        return set()
    brutos = dados.get("numeros") if isinstance(dados, dict) else dados
    if not isinstance(brutos, list):
        return set()
    liberados: set[str] = set()
    for bruto in brutos:
        try:
            liberados.add(normalizar(str(bruto)).numero)
        except NumeroInvalido:
            logger.warning("lembrete_privado.numero_teste_invalido")
    return liberados
