import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, SmallInteger, String, Text, TIMESTAMP, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


TIPOS = ("m5", "m30", "h24")
ESTADOS = ("pendente", "enviado", "cancelado", "pausado", "falhou")


class LembreteConvite(Base):
    """Lembrete enviado no privado do lead apos addParticipant falhar (Fatia 6b.10).

    3 lembretes por call: m5 (5min), m30 (30min), h24 (24h). Estado:
      - pendente: aguardando previsto_para chegar
      - enviado: mensagem efetivamente despachada
      - cancelado: lead entrou no grupo OU agente decidiu cancelar
      - pausado: lead disse "vou entrar depois" — sistema mantem pra retomar futuro
      - falhou: erro de envio sem retry
    """

    __tablename__ = "lembrete_convite"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid(),
    )
    call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("call.id", ondelete="RESTRICT", name="fk_lembrete_convite_call"),
        nullable=False,
    )
    tipo: Mapped[str] = mapped_column(String(10), nullable=False)
    previsto_para: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    enviado_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pendente")
    mensagem_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mensagem.id", ondelete="RESTRICT", name="fk_lembrete_convite_mensagem"),
        nullable=True,
    )
    erro_ultimo_envio: Mapped[str | None] = mapped_column(Text, nullable=True)
    tentativas_envio: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        UniqueConstraint("call_id", "tipo", name="uq_lembrete_convite_call_tipo"),
        CheckConstraint(f"tipo IN {TIPOS}", name="ck_lembrete_convite_tipo"),
        CheckConstraint(f"estado IN {ESTADOS}", name="ck_lembrete_convite_estado"),
    )
