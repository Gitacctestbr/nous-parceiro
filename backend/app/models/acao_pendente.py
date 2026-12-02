"""Modelos do PORTAO do operador (chip B vira agente, 06/08/2026).

Duas tabelas moram aqui porque sao a mesma peca de infraestrutura: o portao
que separa "o gestor pediu" de "o sistema executou".

1. `acao_pendente`: a FICHA. Toda acao que o operador pode executar nasce
   parada nesta tabela, com um codigo de 4 letras gerado pelo SERVIDOR, e so
   sai daqui quando chega um `confirmo CODIGO` literal. Silencio nunca executa.

2. `operador_canal`: linha unica (id=1) com o estado do canal WhatsApp do
   operador. Guarda a palavra de panico `trancar nous` (trava 12 do catalogo):
   trancado por dentro, destrancado SO por fora do WhatsApp (SQL ou env).
   Precisa ser tabela, e nao flag em memoria, porque um restart do container
   nao pode levantar sozinho um panico que o gestor baixou.

Fonte da verdade do comportamento: docs/AGENTE-CHIP-B-catalogo.md (secao 4,
travas numeradas). Schema: migration 027_operador_acao_pendente.
"""
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, SmallInteger, String, Text, TIMESTAMP
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


# Ciclo de vida da ficha.
#   pendente    → nasceu, esperando `confirmo CODIGO`
#   confirmada  → o gestor confirmou E o verbo executou
#   cancelada   → `cancela` (trava 9: o lado que nao manda mensagem vence)
#   expirada    → passou de expira_em sem confirmacao (trava 6)
#   invalidada  → o mundo mudou entre a ficha e o confirmo (trava 7)
ESTADOS = ("pendente", "confirmada", "cancelada", "expirada", "invalidada")

# Tipos de alvo. Polimorfico DE PROPOSITO, sem FK (mesma decisao da 026):
# o portao precisa abrir ficha pra coisa que nao e linha de tabela (reiniciar
# o chip, por exemplo). Quem cruza com call/lead e a consulta, nao o schema.
ALVOS = ("call", "lead", "chip", "sistema")


class AcaoPendente(Base):
    """Uma ficha aberta: o que EXATAMENTE o gestor leu, e o que executa se ele confirmar."""

    __tablename__ = "acao_pendente"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid(),
    )
    # 4 letras MAIUSCULAS, so consoantes (ver portao.gerar_codigo): nao forma
    # palavra e nao confunde I com 1 nem O com 0 na tela do celular.
    codigo: Mapped[str] = mapped_column(String(4), nullable=False)
    verbo: Mapped[str] = mapped_column(String(40), nullable=False)
    alvo_tipo: Mapped[str] = mapped_column(String(20), nullable=False)
    alvo_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # O texto EXATO que saiu no WhatsApp. Guardado byte a byte pra auditoria:
    # se um dia a ficha disser uma coisa e o sistema fizer outra, e aqui que
    # a divergencia aparece.
    ficha_texto: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    criada_em: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )
    expira_em: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    estado: Mapped[str] = mapped_column(String(12), nullable=False, server_default="pendente")
    confirmada_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    # Desfecho da execucao (ok/erro + resumo + dados do verbo). Preenchido no
    # confirmo; tambem guarda o motivo quando a ficha morre invalidada.
    resultado: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        CheckConstraint(f"estado IN {ESTADOS}", name="ck_acao_pendente_estado"),
        CheckConstraint(f"alvo_tipo IN {ALVOS}", name="ck_acao_pendente_alvo_tipo"),
        CheckConstraint("codigo ~ '^[A-Z]{4}$'", name="ck_acao_pendente_codigo_formato"),
    )


class OperadorCanal(Base):
    """Estado do canal WhatsApp do operador. Linha unica, id=1 (seedada na 027).

    `trancado_em` preenchido = canal congelado: o operador le, loga e nao
    executa nem responde nada alem de avisar que esta trancado. Destravar e
    UPDATE no banco ou `OPERADOR_ATIVO=false` + deploy, nunca mensagem.
    """

    __tablename__ = "operador_canal"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    trancado_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    trancado_motivo: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        CheckConstraint("id = 1", name="ck_operador_canal_linha_unica"),
    )
