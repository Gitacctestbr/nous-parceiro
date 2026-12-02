import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, String, TIMESTAMP
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


# Espelho do CHECK real do banco (migrations 008 → 014 → 019 → 025 → 029). O
# model ja esteve defasado (faltavam os 3 tipos da 014): manter em sincronia
# SEMPRE que uma migration mexer em ck_alerta_tipo.
TIPOS = (
    "objecao",
    "pediu_humano",
    "midia_nao_texto",
    "link_suspeito",
    "cap_turnos",
    "reagendamento_pediu_horario",
    "no_show_marcado",
    "lead_perdido",
    "outro",
    "lead_confirmou",
    "pre_call_sem_confirmacao",
    "lead_nao_entrou_grupo",
    "chip_desconectado",
    "falha_envio_macro",
    "falha_criacao_grupo",
    "falha_envio_remarcacao",
    "falha_envio_lembrete",
    "regua_degrau_sem_resposta",  # degrau da regua de resgate esgotou sem retorno (migration 029)
)


class AlertaHumano(Base):
    """Evento que pede olho do gestor. Ver migration 008 pra motivacao."""

    __tablename__ = "alerta_humano"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid(),
    )
    call_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("call.id", ondelete="RESTRICT", name="fk_alerta_call"),
        nullable=True,
    )
    tipo: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    mensagem_disparo_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mensagem.id", ondelete="RESTRICT", name="fk_alerta_mensagem"),
        nullable=True,
    )
    lido_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    resolvido_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    notificado_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        CheckConstraint(f"tipo IN {TIPOS}", name="ck_alerta_tipo"),
    )
