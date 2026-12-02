import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, SmallInteger, String, Text, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


ESTADOS = ("pendente", "enviada", "falhou", "cancelada")


class MensagemLivre(Base):
    """Mensagem pra um NUMERO qualquer, com ou sem cadastro no Nous.

    Diferenca pra `mensagem_avulsa`: aquela pendura numa call (o destino sai do
    lead ou do grupo). Esta e o facilitador do dia a dia do gestor: ele digita
    numero + texto + horario pela skill mnemosine (celular ou desktop) e o Nous
    envia, mesmo que a pessoa nunca tenha entrado no funil.

    Tabela ISOLADA de proposito, pela mesma razao que a 022 isolou a avulsa da
    macro: nao encostar no que ja roda em producao. O dispatcher ganha um passo
    proprio (`processar_ciclo_livres`) que REUSA as guardas globais (chip online,
    rate-limit anti-ban, delay entre envios, backoff por tentativa, alerta em
    falha definitiva).

    O que NAO se aplica aqui, e por que:
      - gate de entrada no grupo: nao ha grupo, e sempre individual;
      - botao de panico por call / estado terminal: nao ha call. O controle e
        cancelar a linha enquanto pendente (`PATCH .../cancelar`).

    O historico mora na propria linha (`wa_message_id`, `enviado_em`), e nao na
    tabela `mensagem`, porque `mensagem.call_id` e NOT NULL e aqui nao ha call.
    """

    __tablename__ = "mensagem_livre"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid(),
    )
    numero_destino: Mapped[str] = mapped_column(String(20), nullable=False)
    nome_referencia: Mapped[str | None] = mapped_column(String(80), nullable=True)
    texto: Mapped[str] = mapped_column(Text, nullable=False)
    previsto_para: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    estado: Mapped[str] = mapped_column(String(12), nullable=False, server_default="pendente")
    enviado_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    tentativas_envio: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    erro_ultimo_envio: Mapped[str | None] = mapped_column(Text, nullable=True)
    wa_message_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    criado_por: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        CheckConstraint(f"estado IN {ESTADOS}", name="ck_mensagem_livre_estado"),
        CheckConstraint("numero_destino ~ '^[0-9]{10,15}$'", name="ck_mensagem_livre_numero"),
    )
