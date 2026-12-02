"""Lembretes no PRIVADO do lead (vespera e dia da call), migration 031.

Tabelas isoladas. So o passo do dispatcher em
services/lembrete_privado/envio.py le as pendentes e manda WhatsApp. Detalhe
e motivacao no docstring da migration 031.

Ids e carimbos tem default do lado do Python (alem do server_default do
Postgres) pra funcionar igual no sqlite dos testes.
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    TIMESTAMP,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


TIPOS = ("vespera", "dia")
ESTADOS = (
    "pendente",
    "aguardando_entrada",
    "enviando",
    "enviado",
    "simulado",
    "pulado",
    "cancelado",
    "falhou",
)
# Estados que ainda podem sair (o dispatcher le so estes)
ESTADOS_ABERTOS = ("pendente", "aguardando_entrada")
# Estados em que a mensagem saiu (ou pode ter saido): historico sagrado
ESTADOS_QUE_SAIRAM = ("enviando", "enviado", "falhou")


def _agora_utc() -> datetime:
    return datetime.now(timezone.utc)


class LembretePrivado(Base):
    """Um lembrete no privado do lead, por call e por tipo (unico).

    estado: pendente | aguardando_entrada (lead ainda fora do grupo) ->
    enviando (reivindicado e COMMITADO antes do WhatsApp) -> enviado.
    simulado = modo teste (nada saiu). pulado e cancelado sempre com motivo.
    falhou = definitivo, com motivo legivel (pode ter saido, nunca reenvia).
    """

    __tablename__ = "lembrete_privado"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("call.id", ondelete="RESTRICT", name="fk_lembrete_privado_call"),
        nullable=False,
    )
    tipo: Mapped[str] = mapped_column(String(10), nullable=False)
    previsto_para: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pendente")
    tentativas: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default="0",
    )
    motivo: Mapped[str | None] = mapped_column(Text, nullable=True)
    texto_enviado: Mapped[str | None] = mapped_column(Text, nullable=True)
    wa_message_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    mensagem_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mensagem.id", ondelete="RESTRICT", name="fk_lembrete_privado_mensagem"),
        nullable=True,
    )
    criado_em: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, default=_agora_utc,
        server_default=func.now(),
    )
    enviado_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    atualizado_em: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, default=_agora_utc,
        server_default=func.now(),
    )

    __table_args__ = (
        UniqueConstraint("call_id", "tipo", name="uq_lembrete_privado_call_tipo"),
        CheckConstraint(f"tipo IN {TIPOS}", name="ck_lembrete_privado_tipo"),
        CheckConstraint(f"estado IN {ESTADOS}", name="ck_lembrete_privado_estado"),
        CheckConstraint("tentativas >= 0", name="ck_lembrete_privado_tentativas"),
        # enviado e simulado sempre tem a hora da saida; os outros nunca tem
        CheckConstraint(
            "(estado IN ('enviado', 'simulado')) = (enviado_em IS NOT NULL)",
            name="ck_lembrete_privado_enviado_em",
        ),
        # o que ainda pode sair precisa de horario
        CheckConstraint(
            "estado NOT IN ('pendente', 'aguardando_entrada') OR previsto_para IS NOT NULL",
            name="ck_lembrete_privado_previsto",
        ),
        Index("ix_lembrete_privado_fila", "estado", "previsto_para"),
    )


class LembretePrivadoFreio(Base):
    """O freio de TODOS os privados (uma linha so, id = 1).

    Liga sozinho ao primeiro erro de envio com cara de restricao do WhatsApp.
    So solta a mao (endpoint + botao na tela), nunca sozinho.
    """

    __tablename__ = "lembrete_privado_freio"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, default=1)
    ligado: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false"),
    )
    desde: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    motivo: Mapped[str | None] = mapped_column(Text, nullable=True)
    solto_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    atualizado_em: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, default=_agora_utc,
        server_default=func.now(),
    )

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_lembrete_privado_freio_unico"),
        # ligado sempre tem desde; desligado nunca tem
        CheckConstraint("ligado = (desde IS NOT NULL)", name="ck_lembrete_privado_freio_desde"),
    )
