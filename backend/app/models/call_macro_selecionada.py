import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Integer,
    Text,
    SmallInteger,
    String,
    TIMESTAMP,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base


class CallMacroSelecionada(Base):
    """Escolha humana de quais macros do funil entram nessa call especifica.

    Ver migration 007 para motivacao completa. Presenca da linha = macro ativa
    nessa call. Desmarcar = DELETE (so seguro antes do scheduler agendar).
    """

    __tablename__ = "call_macro_selecionada"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid(),
    )
    call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("call.id", ondelete="RESTRICT", name="fk_cms_call"),
        nullable=False,
    )
    macro_catalogo_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("macro_catalogo.id", ondelete="RESTRICT", name="fk_cms_macro"),
        nullable=False,
    )
    posicao_snapshot: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    previsto_para_estimado: Mapped[datetime | None] = mapped_column(
        TIMESTAMP(timezone=True), nullable=True,
    )
    # O gestor ja mandou essa macro pelo celular dele ANTES de cadastrar a
    # call (grupo criado na mao). O generator cria a macro_agendada direto em
    # estado 'enviada_manual' — registro historico, nunca disparada (migration 020).
    ja_enviada_manual: Mapped[bool] = mapped_column(
        nullable=False, server_default=func.false(),
    )
    # Ancora do horario (migration 024). 'relativa' = o que importa e a distancia
    # ate a call ("3h antes"), entao adiar a call reprograma a macro junto,
    # preservando o ajuste manual do gestor. 'absoluta' = horario de relogio
    # travado por ele, que nao anda sozinho quando a call muda.
    ancora: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default=text("'relativa'"),
    )
    # Minutos ANTES da call (positivo = antes). E a memoria que faltava: sem ela
    # so sobrava o timestamp absoluto e mudar a data da call nao movia nada.
    offset_minutos: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Texto proprio desta call pra esta macro (migration 032). NULL = texto do
    # catalogo. Mesmos campos automaticos do catalogo ({nome_lead} etc).
    template_personalizado: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Soft-unselect (migration 024): desmarcar NAO apaga a linha (a escolha some
    # da historia da call e a macro_agendada pendente continuaria disparando).
    desmarcada_em: Mapped[datetime | None] = mapped_column(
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
        UniqueConstraint("call_id", "macro_catalogo_id", name="uq_cms_call_macro"),
        CheckConstraint("posicao_snapshot BETWEEN 1 AND 15", name="ck_cms_posicao_snapshot"),
        CheckConstraint("ancora IN ('relativa','absoluta')", name="ck_cms_ancora"),
    )
