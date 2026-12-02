"""Log operacional persistente: registrar tudo que o backend FEZ, sem nunca atrapalhar.

Nascido do Plano NOUS 2026 (decisao do gestor 06/08) e do incidente 27/05: o
chip ficou restrito pelo WhatsApp e ninguem conseguiu reconstruir o passo a
passo do que o sistema tinha feito (o log de texto do container gira e some).

Tres funcoes, tres regras duras:

1. `registrar()` NUNCA levanta excecao (requisito duro): qualquer falha vira
   logger.warning e retorna None. Log jamais pode bloquear envio de mensagem.
   Sessao PROPRIA e curta por chamada: nunca reusa a sessao do caller (nao
   pode envenenar transacao com FOR UPDATE aberto nem depender de commit alheio).
2. `detalhe` SEMPRE curto: truncagem defensiva aqui no service (payload grande
   vira {"truncado": True, "parcial": ...}), nao so por disciplina do caller.
3. Retencao de 45 dias (env LOG_OPERACAO_RETENCAO_DIAS), delete diario em lotes
   com commit por rodada (nunca uma transacao gigante travando a tabela).
   `limpar_se_devido()` roda 1x/dia DENTRO do ciclo de 30s existente, por guard
   de data em America/Sao_Paulo (mesmo desenho do contador diario do
   chip_monitor): sem job novo no APScheduler; max_instances=1 do ciclo torna
   o guard simples suficiente, sem lock.

Schema: migration 026 (tabela log_operacao, sem FK de proposito).
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.database import SessionLocal
from app.models.log_operacao import LogOperacao


logger = logging.getLogger("nous.log_operacao")

# Fuso de referencia do "dia" da limpeza: meia-noite de Brasilia, mesmo padrao
# BR do teto diario de grupos (group_creation) e da remarcacao.
BR = ZoneInfo("America/Sao_Paulo")

RETENCAO_DIAS_DEFAULT = 45

# Payload de `detalhe` acima disso e substituido por versao truncada
# (regra "CURTO: nunca payload inteiro" garantida aqui, nao no caller).
DETALHE_MAX_CHARS = 1000

# Guard do "1x por dia": data ISO (BR) da ultima limpeza executada neste processo.
_ultima_limpeza_dia: str = ""


def _env_int(nome: str, default: int) -> int:
    """Parse defensivo de env inteira (mesmo desenho do chip_monitor)."""
    try:
        return int(os.getenv(nome) or default)
    except ValueError:
        return default


def registrar(
    categoria: str,
    acao: str,
    *,
    alvo: str | None = None,
    resultado: str = "ok",
    latencia_ms: int | None = None,
    detalhe: dict | None = None,
) -> None:
    """Grava UMA linha em log_operacao. NUNCA levanta: falha vira warning.

    Sessao propria e curta (SessionLocal), aberta e fechada aqui dentro.
    Truncagem defensiva de todos os campos antes do INSERT.
    """
    try:
        if detalhe is not None and len(str(detalhe)) > DETALHE_MAX_CHARS:
            detalhe = {"truncado": True, "parcial": str(detalhe)[:500]}
        db = SessionLocal()
        try:
            db.add(
                LogOperacao(
                    categoria=(categoria or "")[:30],
                    acao=(acao or "")[:60],
                    alvo=alvo[:120] if isinstance(alvo, str) else None,
                    resultado=(resultado or "")[:20],
                    latencia_ms=latencia_ms,
                    detalhe=detalhe,
                )
            )
            db.commit()
        finally:
            db.close()
    except Exception as e:
        # O proprio erro do log e logado no logger padrao: falha silenciosa
        # proibida, mas log jamais derruba a operacao que chamou.
        logger.warning(
            "log_operacao.registro_falhou categoria=%s acao=%s erro=%s",
            categoria, acao, e,
        )


def limpar_logs_antigos(
    dias: int | None = None,
    limite_por_rodada: int = 5000,
    max_rodadas: int = 10,
) -> int:
    """Deleta linhas com ts alem da retencao, em lotes com commit por rodada.

    Para quando uma rodada deleta menos que o limite (acabou o atraso) ou ao
    atingir max_rodadas (o resto fica pro dia seguinte, sem travar a tabela).
    Retorna o total deletado. NUNCA levanta: falha vira warning e o proprio
    resultado (ok ou erro) e registrado com categoria='sistema'.
    """
    total = 0
    rodadas = 0
    erro: str | None = None
    if dias is None:
        dias = _env_int("LOG_OPERACAO_RETENCAO_DIAS", RETENCAO_DIAS_DEFAULT)
    try:
        corte = datetime.now(timezone.utc) - timedelta(days=dias)
        # DELETE por subselect com LIMIT: cada rodada apaga no maximo
        # limite_por_rodada linhas e commita, liberando o lock entre rodadas.
        sql = text(
            "DELETE FROM log_operacao WHERE id IN ("
            "SELECT id FROM log_operacao WHERE ts < :corte "
            "ORDER BY ts ASC LIMIT :limite)"
        )
        for _ in range(max_rodadas):
            db = SessionLocal()
            try:
                r = db.execute(sql, {"corte": corte, "limite": limite_por_rodada})
                db.commit()
                deletadas = int(r.rowcount or 0)
            finally:
                db.close()
            rodadas += 1
            total += deletadas
            if deletadas < limite_por_rodada:
                break
    except Exception as e:
        erro = str(e)[:200]
        logger.warning("log_operacao.retencao_falhou erro=%s", e)

    detalhe: dict = {"deletadas": total, "rodadas": rodadas, "retencao_dias": dias}
    if erro:
        detalhe["erro"] = erro
    registrar(
        "sistema", "retencao_log",
        resultado="erro" if erro else "ok",
        detalhe=detalhe,
    )
    return total


def limpar_se_devido() -> None:
    """Roda a limpeza de retencao 1x por dia, dentro do ciclo de 30s.

    Guard por data em America/Sao_Paulo: quando o dia virou, marca o dia ANTES
    de rodar (se a limpeza falhar, nao re-executa a cada 30s ate meia-noite;
    o proprio limpar_logs_antigos ja registrou o erro). O ciclo do dispatcher
    tem max_instances=1, entao o guard simples basta, sem lock.
    """
    global _ultima_limpeza_dia
    try:
        hoje = datetime.now(BR).date().isoformat()
        if _ultima_limpeza_dia == hoje:
            return
        _ultima_limpeza_dia = hoje
        limpar_logs_antigos()
    except Exception as e:
        logger.warning("log_operacao.limpeza_diaria_falhou erro=%s", e)
