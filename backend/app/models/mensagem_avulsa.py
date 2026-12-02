import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, SmallInteger, String, Text, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


ESTADOS = ("pendente", "enviada", "falhou", "cancelada")
CANAIS = ("grupo", "individual")


class MensagemAvulsa(Base):
    """Mensagem custom que o gestor agenda pela skill mnemosine.

    Diferente da macro (texto fixo do catalogo, horario relativo a call): aqui o
    TEXTO e o HORARIO sao definidos pelo gestor, no grupo da call ou no
    individual do lead. Tabela isolada de proposito, pra nao tocar na maquina de
    macros. O dispatcher tem um passo proprio (`processar_ciclo_avulsas`) que
    reusa as guardas: rate-limit global, gate de entrada no grupo, botao de
    panico da call, log de Mensagem, alerta em falha definitiva.

    Estado: pendente -> enviada (sucesso) | falhou (3 tentativas tecnicas) |
    cancelada (gestor cancelou, ou a call foi encerrada antes do envio).
    """

    __tablename__ = "mensagem_avulsa"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid(),
    )
    call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("call.id", ondelete="RESTRICT", name="fk_mensagem_avulsa_call"),
        nullable=False,
    )
    canal: Mapped[str] = mapped_column(String(12), nullable=False)
    texto: Mapped[str] = mapped_column(Text, nullable=False)
    previsto_para: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    estado: Mapped[str] = mapped_column(String(12), nullable=False, server_default="pendente")
    enviado_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    tentativas_envio: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    erro_ultimo_envio: Mapped[str | None] = mapped_column(Text, nullable=True)
    mensagem_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mensagem.id", ondelete="RESTRICT", name="fk_mensagem_avulsa_mensagem"),
        nullable=True,
    )
    criado_por: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        CheckConstraint(f"canal IN {CANAIS}", name="ck_mensagem_avulsa_canal"),
        CheckConstraint(f"estado IN {ESTADOS}", name="ck_mensagem_avulsa_estado"),
    )
