from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, String, TIMESTAMP, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


# Funis de fabrica. Desde a 034 a lista viva e a propria tabela.
FUNIS = ("outbound", "social_selling", "recomendacao", "indicacao", "mkt", "outro")


class FunilConfig(Base):
    """Configuracao por funil. Linhas seedadas na migration 005 com template NULL.

    `mensagem_convite_template`: texto enviado no chat individual do lead quando
    o addParticipant falha. Suporta as variaveis {nome}, {nome_completo},
    {data_call}, {hora_call}, {link_convite}, {funil}, {contexto}.
    """

    __tablename__ = "funil_config"

    funil: Mapped[str] = mapped_column(String(30), primary_key=True)
    # nome = o que aparece na tela. interno = funil de motor (remarcacao, resgate),
    # nao e origem de lead e nao aparece nas telas. Migration 034.
    nome: Mapped[str] = mapped_column(
        String(60), nullable=False,
        default=lambda ctx: ctx.get_current_parameters()["funil"],
    )
    interno: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    mensagem_convite_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("funil ~ '^[a-z0-9_]{1,30}$'", name="ck_funil_config_slug"),
    )
