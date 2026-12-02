import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, String, TIMESTAMP, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


DIRECOES = ("inbound", "outbound")
CANAIS = ("grupo", "individual")
TIPOS_MIDIA = ("texto", "audio", "imagem", "video", "documento", "outro")
ORIGENS = ("lead", "macro", "sistema", "agente", "manual")


class Mensagem(Base):
    """Log de toda mensagem trafegada — outbound (Nous envia) e inbound (lead responde).

    Persistencia obrigatoria pra:
    - Auditoria (o que o chip mandou pra quem, quando)
    - Reprocessamento de classificacoes Claude
    - Anti-no-show (sabe se ja mandou lembrete)
    """

    __tablename__ = "mensagem"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("call.id", ondelete="RESTRICT", name="fk_mensagem_call"),
        nullable=False,
    )
    direcao: Mapped[str] = mapped_column(String(10), nullable=False)
    canal: Mapped[str] = mapped_column(String(15), nullable=False)
    wa_message_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    remetente_jid: Mapped[str] = mapped_column(String(80), nullable=False)
    texto: Mapped[str | None] = mapped_column(Text, nullable=True)
    tipo_midia: Mapped[str] = mapped_column(String(15), nullable=False, server_default="texto")
    origem: Mapped[str] = mapped_column(String(15), nullable=False, server_default="macro")
    enviado_em_wpp: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    recebido_em_nous: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    payload_bruto: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("wa_message_id", name="uq_mensagem_wa_id"),
        CheckConstraint(f"direcao IN {DIRECOES}", name="ck_mensagem_direcao"),
        CheckConstraint(f"canal IN {CANAIS}", name="ck_mensagem_canal"),
        CheckConstraint(f"tipo_midia IN {TIPOS_MIDIA}", name="ck_mensagem_tipo_midia"),
        CheckConstraint(f"origem IN {ORIGENS}", name="ck_mensagem_origem"),
    )
