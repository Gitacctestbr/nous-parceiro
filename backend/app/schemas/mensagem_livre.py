"""Schemas da mensagem livre (numero digitado, sem call). Sessao 2026-07-27."""
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MensagemLivreCreate(BaseModel):
    """Body do POST /api/mensagens-livres.

    O gestor escolhe NUMERO, TEXTO e HORARIO. O numero e normalizado no
    servidor (services/numero_whatsapp.py): aceita '11 99999-0000',
    '+55 11 99999-0000' ou '5511999990000' e vira E.164 so digitos.

    `quando` = 'agora' (dispara no proximo ciclo do dispatcher, ~30s,
    respeitando o rate-limit do chip) ou um ISO 8601 COM fuso.
    """

    numero: str = Field(min_length=8, max_length=32, description="Numero do destinatario, em qualquer formato")
    texto: str = Field(min_length=1, max_length=4096)
    quando: str = Field(default="agora", description="'agora' ou ISO 8601 com fuso, ex 2026-07-27T09:00:00-03:00")
    nome_referencia: str | None = Field(default=None, max_length=80, description="So pra sua conferencia: quem e essa pessoa")


class MensagemLivreOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    numero_destino: str
    nome_referencia: str | None = None
    texto: str
    previsto_para: datetime
    estado: Literal["pendente", "enviada", "falhou", "cancelada"]
    enviado_em: datetime | None = None
    tentativas_envio: int = 0
    erro_ultimo_envio: str | None = None
    wa_message_id: str | None = None
    criado_por: str | None = None
    created_at: datetime


class MensagemLivreCriada(MensagemLivreOut):
    """Resposta do POST: alem da linha, o que o servidor entendeu do numero."""

    numero_formatado: str
    avisos_numero: list[str] = []
