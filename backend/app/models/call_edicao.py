import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, String, Text, TIMESTAMP
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func, text

from app.database import Base


ORIGENS = ("ui", "mnemosine", "api", "operador")


class CallEdicao(Base):
    """Trilha de uma edicao aplicada numa call agendada (migration 024).

    Por que existe: ate 2026-07-31 nao havia NENHUM registro de "campo X foi de
    A pra B" numa call. Existiam carimbos de transicao de estado e o log do que
    trafegou no WhatsApp, mas nada que explicasse por que a cadencia de uma call
    e diferente hoje do que era ontem. Se a feature de edicao vai reescrever o
    futuro de uma call, esse buraco precisa ser fechado junto: toda edicao grava
    uma linha aqui, na MESMA transacao. Auditoria falhou, edicao falhou.

    `campos`: {campo: {antes, depois}} do que mudou na call e no lead.
    `plano`:  o efeito aplicado macro a macro (o mesmo que o gestor leu na tela
              antes de confirmar), pra dar pra reconstruir a decisao depois.
    `origem`: por qual porta veio (ui | mnemosine | api | operador). Nao e
              autoria de pessoa: o Nous e mono-usuario atras do basic_auth do
              Caddy. 'operador' (migration 029) e o verbo remarcar_call do
              chip B, que reusa o endpoint de edicao depois de ficha
              confirmada pelo gestor.
    """

    __tablename__ = "call_edicao"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid(),
    )
    call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("call.id", ondelete="RESTRICT", name="fk_call_edicao_call"),
        nullable=False,
        index=True,
    )
    origem: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'ui'"),
    )
    motivo: Mapped[str | None] = mapped_column(Text, nullable=True)
    resumo: Mapped[str] = mapped_column(Text, nullable=False)
    campos: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    plano: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            "origem IN ('ui','mnemosine','api','operador')",
            name="ck_call_edicao_origem",
        ),
    )
