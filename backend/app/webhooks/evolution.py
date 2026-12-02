"""Webhook receiver da Evolution API.

Endpoints:
- POST /webhooks/evolution         — recebe eventos reais (valida WEBHOOK_SECRET)
- POST /api/dev/simular-webhook    — so em APP_ENV=development; dispara evento fake

Princípios:
- Validacao de secret em header `apikey` (padrao da Evolution).
- Resposta SEMPRE 200 OK (mesmo em erro de processamento) — Evolution faz retry
  agressivo em 5xx, gerando duplicatas e travando a fila dela.
- Processamento em BackgroundTask: resposta volta rapido, evita timeout no lado
  da Evolution.
- Excecao do unico ponto que retorna nao-200: secret invalido (401) — defesa
  contra injecao.
"""
from __future__ import annotations

import hmac
import logging
import os
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.services.agente.core import processar_inbound as agente_processar_inbound
from app.services.agente.notificacao import notificar_alerta as agente_notificar_alerta
from app.services.scheduler.dispatcher import processar_ciclo, processar_ciclo_remarcacao
from app.services.scheduler.remarcacao import detectar_no_shows
from app.services.scheduler.remarcacao_loop import processar_loop as processar_loop_remarcacao
from app.services.webhook_processor import processar_evento


logger = logging.getLogger("nous.webhook")


router = APIRouter(prefix="/webhooks", tags=["webhooks"])
dev_router = APIRouter(prefix="/api/dev", tags=["dev"])


class EventoEvolution(BaseModel):
    """Envelope minimo de evento da Evolution. Aceita campos extras."""

    event: str = Field(..., description="Tipo do evento, ex: 'messages.upsert'")
    instance: str | None = Field(None, description="Nome da instancia que originou")
    data: dict[str, Any] | None = Field(None, description="Payload do evento")

    model_config = {"extra": "allow"}


def _secret_configurado() -> str:
    return (os.getenv("WEBHOOK_SECRET") or "").strip()


def _validar_secret(apikey_header: str | None) -> None:
    """Valida o crachá. Em modo dev sem secret configurado, libera passagem."""
    secret = _secret_configurado()
    if not secret:
        # Sem secret: so libera em desenvolvimento. Fora dele, webhook aberto
        # deixaria qualquer um injetar evento falso (ex. "lead entrou no grupo").
        if (os.getenv("APP_ENV") or "").strip().lower() != "development":
            logger.error("webhook.sem_secret_recusado WEBHOOK_SECRET vazio fora de development")
            raise HTTPException(status_code=401, detail="webhook sem segredo configurado")
        logger.warning("webhook.sem_secret WEBHOOK_SECRET nao configurado — aceitando sem validacao")
        return
    # Tempo constante (nao vaza o tamanho do prefixo certo) e nada da chave no
    # log: fragmento de cracha em log e cracha pela metade.
    if not apikey_header or not hmac.compare_digest(
        apikey_header.strip().encode(), secret.encode(),
    ):
        logger.error("webhook.secret_invalido apikey_presente=%s", bool(apikey_header))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="apikey invalida ou ausente",
        )


def _processar_em_background(payload: dict[str, Any]) -> None:
    """Wrapper pra BackgroundTask — processor abre/fecha sessao propria."""
    try:
        resultado = processar_evento(payload)
        logger.info(
            "webhook.processado evento=%s acao=%s call=%s detalhe=%s",
            resultado.evento, resultado.acao, resultado.call_id, resultado.detalhe,
        )
    except Exception as e:  # ultima linha de defesa
        logger.exception("webhook.background.erro erro=%s", e)


@router.post("/evolution", status_code=status.HTTP_200_OK)
async def receber_evento_evolution(
    request: Request,
    background_tasks: BackgroundTasks,
    apikey: str | None = Header(default=None, alias="apikey"),
) -> dict[str, str]:
    """Endpoint que a Evolution chama em cada evento do WhatsApp.

    Resposta sempre 200 OK pra evitar retry agressivo. Erros de processamento
    sao logados, nao propagados.
    """
    _validar_secret(apikey)

    try:
        payload = await request.json()
    except Exception as e:
        logger.error("webhook.payload_invalido erro=%s", e)
        # Mesmo erro de parse retorna 200 — nao queremos retry de payload quebrado
        return {"status": "payload_invalido", "detalhe": str(e)}

    if not isinstance(payload, dict):
        logger.warning("webhook.payload_nao_dict tipo=%s", type(payload).__name__)
        return {"status": "payload_invalido", "detalhe": "esperado objeto JSON"}

    evento = payload.get("event") or "?"
    instance = payload.get("instance") or "?"
    logger.info("webhook.recebido evento=%s instance=%s", evento, instance)

    background_tasks.add_task(_processar_em_background, payload)
    return {"status": "recebido", "evento": evento}


@dev_router.post("/dispatcher/rodar-ciclo")
async def dev_rodar_ciclo_dispatcher() -> dict[str, Any]:
    """Dispara 1 ciclo do dispatcher manualmente (sem esperar o APScheduler).

    Util em dev pra ver macros pendentes serem processadas na hora.
    So funciona em APP_ENV=development.
    """
    if (os.getenv("APP_ENV") or "").strip().lower() != "development":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="endpoint disponivel apenas em APP_ENV=development",
        )
    logger.info("dispatcher.dev.rodar_ciclo")
    resultado = processar_ciclo()
    return {
        "processadas": resultado.processadas,
        "enviadas": resultado.enviadas,
        "falharam": resultado.falharam,
        "skipadas": resultado.skipadas,
        "chip_offline": resultado.chip_offline,
        "detalhes": resultado.detalhes,
    }


@dev_router.post("/dispatcher/rodar-ciclo-remarcacao")
async def dev_rodar_ciclo_remarcacao() -> dict[str, Any]:
    """Dispara 1 ciclo do dispatcher de remarcacao manualmente. So em dev."""
    if (os.getenv("APP_ENV") or "").strip().lower() != "development":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="endpoint disponivel apenas em APP_ENV=development",
        )
    logger.info("dispatcher.remarcacao.dev.rodar_ciclo")
    resultado = processar_ciclo_remarcacao()
    return {
        "processadas": resultado.processadas,
        "enviadas": resultado.enviadas,
        "falharam": resultado.falharam,
        "skipadas": resultado.skipadas,
        "chip_offline": resultado.chip_offline,
        "detalhes": resultado.detalhes,
    }


@dev_router.post("/remarcacao/processar-loop")
async def dev_processar_loop_remarcacao() -> dict[str, Any]:
    """Dispara 1 passada do loop de retoma + lead_perdido. So em dev."""
    if (os.getenv("APP_ENV") or "").strip().lower() != "development":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="endpoint disponivel apenas em APP_ENV=development",
        )
    r = processar_loop_remarcacao()
    return {
        "calls_avaliadas": r.calls_avaliadas,
        "retomadas": r.retomadas,
        "leads_perdidos": r.leads_perdidos,
        "pulou_sem_silencio": r.pulou_sem_silencio,
        "erros": r.erros,
        "detalhes": r.detalhes,
    }


@dev_router.post("/remarcacao/detectar-no-shows")
async def dev_detectar_no_shows() -> dict[str, Any]:
    """Dispara o detector de no-show manualmente. So em dev."""
    if (os.getenv("APP_ENV") or "").strip().lower() != "development":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="endpoint disponivel apenas em APP_ENV=development",
        )
    r = detectar_no_shows()
    return {
        "detectadas": r.detectadas,
        "convertidas_no_show": r.convertidas_no_show,
        "tentativas_criadas": r.tentativas_criadas,
        "ja_processadas": r.ja_processadas,
        "erros": r.erros,
        "sem_macros_ativas": r.sem_macros_ativas,
        "detalhes": r.detalhes,
    }


@dev_router.post("/alertas/notificar/{alerta_id}")
async def dev_notificar_alerta(alerta_id: str) -> dict[str, Any]:
    """Reenvia notificacao WhatsApp pro gestor. Idempotente. So em dev."""
    if (os.getenv("APP_ENV") or "").strip().lower() != "development":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="endpoint disponivel apenas em APP_ENV=development",
        )
    r = agente_notificar_alerta(alerta_id)
    return {
        "status": r.status,
        "detalhe": r.detalhe,
        "alerta_id": r.alerta_id,
        "wa_message_id": r.wa_message_id,
        "mock": r.mock,
    }


@dev_router.post("/agente/processar/{mensagem_id}")
async def dev_agente_processar(mensagem_id: str) -> dict[str, Any]:
    """Roda o agente manualmente pra uma mensagem ja gravada. So em dev.

    Util pra testar idempotencia (rodar 2x) e pra reprocessar uma mensagem
    apos ajuste de triggers ou playbook. Idempotente — segunda chamada
    retorna decisao='duplicado' se ja gerou alerta.
    """
    if (os.getenv("APP_ENV") or "").strip().lower() != "development":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="endpoint disponivel apenas em APP_ENV=development",
        )
    resultado = agente_processar_inbound(mensagem_id)
    return {
        "decisao": resultado.decisao,
        "motivo": resultado.motivo,
        "tipo_alerta": resultado.tipo_alerta,
        "alerta_id": resultado.alerta_id,
        "mensagem_id": resultado.mensagem_id,
        "call_id": resultado.call_id,
    }


@dev_router.post("/simular-webhook")
async def simular_webhook(evento: EventoEvolution) -> dict[str, Any]:
    """Dispara o mesmo dispatcher do webhook real com payload manual.

    So funciona em APP_ENV=development. Util pra testar sem chip real.

    Diferenca pro endpoint real: aqui rodamos SINCRONO e retornamos o resultado
    do processamento — pra voce ver o efeito imediato. No real e async.
    """
    if (os.getenv("APP_ENV") or "").strip().lower() != "development":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="endpoint disponivel apenas em APP_ENV=development",
        )

    payload = evento.model_dump()
    logger.info("webhook.dev.simulado evento=%s", payload.get("event"))
    resultado = processar_evento(payload)
    return {
        "evento": resultado.evento,
        "acao": resultado.acao,
        "detalhe": resultado.detalhe,
        "call_id": resultado.call_id,
    }
