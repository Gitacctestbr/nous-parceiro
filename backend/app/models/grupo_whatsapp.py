import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, SmallInteger, String, TIMESTAMP, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base


METODOS_ENTRADA = ("add_direto", "link_individual", "nao_entrou")

# Procedencia do grupo:
#   criado_nous: o Nous criou o grupo via Evolution (fluxo automatico classico)
#   adotado:     grupo criado manualmente pelo gestor; Nous so entrou pelo link
#                de convite e passou a gerenciar as macros (Sessao 2026-05-27)
ORIGENS = ("criado_nous", "adotado")


class GrupoWhatsapp(Base):
    __tablename__ = "grupo_whatsapp"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("call.id", ondelete="RESTRICT", name="fk_grupo_call"),
        nullable=False,
    )
    group_jid: Mapped[str | None] = mapped_column(String(80), nullable=True)
    nome_grupo: Mapped[str] = mapped_column(String(120), nullable=False)
    link_convite_grupo: Mapped[str | None] = mapped_column(String(500), nullable=True)
    metodo_entrada: Mapped[str | None] = mapped_column(String(20), nullable=True)
    origem: Mapped[str] = mapped_column(String(20), nullable=False, server_default="criado_nous")
    tentativas_convite: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    entrou_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    criado_em_wpp: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)

    call = relationship("Call", lazy="joined")

    __table_args__ = (
        UniqueConstraint("call_id", name="uq_grupo_call_id"),
        CheckConstraint(
            f"metodo_entrada IS NULL OR metodo_entrada IN {METODOS_ENTRADA}",
            name="ck_grupo_metodo_entrada",
        ),
        CheckConstraint(
            f"origem IN {ORIGENS}",
            name="ck_grupo_origem",
        ),
    )
