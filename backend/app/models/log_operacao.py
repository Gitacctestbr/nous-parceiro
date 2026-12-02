from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, Integer, String, TIMESTAMP
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


CATEGORIAS = ("evolution_api", "scheduler", "grupo", "alerta", "sistema")
RESULTADOS = ("ok", "erro", "skip")


class LogOperacao(Base):
    """Uma linha por operacao relevante do backend (migration 026).

    Trilha fina e efemera (retencao 45 dias) nascida do incidente 27/05: o chip
    ficou restrito e ninguem conseguiu reconstruir o que o sistema tinha feito.
    Escrita SO pelo service app/services/log_operacao.registrar, que trunca os
    campos e nunca levanta excecao (log jamais bloqueia operacao de negocio).

    Sem FK nenhuma, de proposito: `alvo` e string livre (numero, group_jid,
    call_id ou instancia) e o log nao pode falhar por referencia. Sem
    relationships pelo mesmo motivo.
    """

    __tablename__ = "log_operacao"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now(),
    )
    categoria: Mapped[str] = mapped_column(String(30), nullable=False)
    acao: Mapped[str] = mapped_column(String(60), nullable=False)
    alvo: Mapped[str | None] = mapped_column(String(120), nullable=True)
    resultado: Mapped[str] = mapped_column(String(20), nullable=False)
    latencia_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detalhe: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        CheckConstraint(f"categoria IN {CATEGORIAS}", name="ck_log_operacao_categoria"),
        CheckConstraint(f"resultado IN {RESULTADOS}", name="ck_log_operacao_resultado"),
    )
