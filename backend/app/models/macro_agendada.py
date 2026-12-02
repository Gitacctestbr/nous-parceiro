import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, SmallInteger, String, Text, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base


ESTADOS = (
    "pendente",
    "enviada",
    "falhou",
    "descartada",
    "cancelada",
    "aguardando_decisao_humana",
    # Registro historico: o gestor mandou a macro pelo celular dele antes de
    # cadastrar a call. Nunca transiciona, nunca e disparada — toda a maquinaria
    # de envio filtra por estado='pendente' (migration 020).
    "enviada_manual",
)


class MacroAgendada(Base):
    """Macro pronta pra disparo pelo dispatcher.

    Gerada pelo scheduler/generator a partir de call_macro_selecionada,
    com texto ja renderizado e horario definitivo. Estado evolui:
    pendente → enviada (sucesso) | falhou (erros tecnicos) | cancelada (parou).
    """

    __tablename__ = "macro_agendada"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid(),
    )
    call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("call.id", ondelete="RESTRICT", name="fk_macro_agendada_call"),
        nullable=False,
    )
    macro_catalogo_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("macro_catalogo.id", ondelete="RESTRICT", name="fk_macro_agendada_catalogo"),
        nullable=False,
    )
    macro_catalogo_versao: Mapped[int] = mapped_column(nullable=False)
    texto_renderizado: Mapped[str] = mapped_column(Text, nullable=False)
    previsto_para: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    enviado_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pendente")
    motivo_descarte: Mapped[str | None] = mapped_column(Text, nullable=True)
    tentativas_envio: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    erro_ultimo_envio: Mapped[str | None] = mapped_column(Text, nullable=True)
    mensagem_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mensagem.id", ondelete="RESTRICT", name="fk_macro_agendada_mensagem"),
        nullable=True,
    )
    decisao_humana_pedida_em: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True,
    )
    decisao_humana_resolvida_em: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )

    macro = relationship("MacroCatalogo", lazy="joined")

    __table_args__ = (
        CheckConstraint(f"estado IN {ESTADOS}", name="ck_macro_agendada_estado"),
    )
