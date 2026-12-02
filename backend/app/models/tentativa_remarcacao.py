import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, SmallInteger, String, Text, TIMESTAMP, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


ESTADOS = (
    "pendente",
    "enviada",
    "respondida",
    "cancelada",
    "ultima_esgotada",
    "pausada",
    "falhou",  # 3 falhas TECNICAS de envio esgotadas (migration 025)
    # Estados EXCLUSIVOS de degrau da regua de resgate (migration 029): o
    # CHECK ck_tentativa_estado_degrau garante que linha da cadencia velha
    # (tipo_degrau IS NULL) nunca usa nenhum deles.
    "aguardando_horarios",   # M1 esperando o gestor mandar os 2 horarios do closer
    "bloqueada",             # degrau travado ate o anterior destravar
    "aguardando_aprovacao",  # ficha aberta no chip B esperando o "confirmo CODIGO"
    "aguardando_humano",     # degrau de ligacao esperando o "liguei" do gestor
    "feita",                 # ligacao registrada (unico degrau que nao envia mensagem)
)

# Discriminadores da regua de resgate (migration 029). fluxo/tipo_degrau
# NULL = tentativa da cadencia velha D1-D6; preenchidos (sempre juntos, ver
# ck_tentativa_degrau_fluxo) = degrau da regua nova.
FLUXOS = ("reagendamento", "resgate")
TIPOS_DEGRAU = ("msg", "ligacao")


class TentativaRemarcacao(Base):
    """Uma tentativa pos-no-show. Ver migration 008 pra motivacao.

    Desde a migration 029 a tabela guarda DOIS mundos, discriminados por
    `tipo_degrau`: IS NULL e a cadencia automatica D1-D6 (1 macro por dia);
    IS NOT NULL e um degrau da regua de resgate (M1..M4 + ligacao), que so
    envia mensagem depois de ficha aprovada pelo gestor (texto_aprovado e
    acao_pendente_id amarram o degrau ao portao da migration 027).
    """

    __tablename__ = "tentativa_remarcacao"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid(),
    )
    call_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("call.id", ondelete="RESTRICT", name="fk_tentativa_call"),
        nullable=False,
    )
    numero_tentativa: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    previsto_para: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    enviado_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    estado: Mapped[str] = mapped_column(String(20), nullable=False, server_default="pendente")
    mensagem_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("mensagem.id", ondelete="RESTRICT", name="fk_tentativa_mensagem"),
        nullable=True,
    )
    erro_ultimo_envio: Mapped[str | None] = mapped_column(Text, nullable=True)
    tentativas_envio: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")

    # ---- Regua de resgate (migration 029); NULL nas tentativas D1-D6 ----
    fluxo: Mapped[str | None] = mapped_column(String(15), nullable=True)
    tipo_degrau: Mapped[str | None] = mapped_column(String(10), nullable=True)
    opcao_a: Mapped[str | None] = mapped_column(String(80), nullable=True)
    opcao_b: Mapped[str | None] = mapped_column(String(80), nullable=True)
    texto_aprovado: Mapped[str | None] = mapped_column(Text, nullable=True)
    acao_pendente_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("acao_pendente.id", ondelete="RESTRICT", name="fk_tentativa_acao_pendente"),
        nullable=True,
    )
    re_avisos: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")
    remontagens: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="0")

    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), nullable=False,
    )

    __table_args__ = (
        UniqueConstraint("call_id", "numero_tentativa", name="uq_tentativa_call_numero"),
        CheckConstraint("numero_tentativa BETWEEN 1 AND 10", name="ck_tentativa_numero"),
        CheckConstraint(f"estado IN {ESTADOS}", name="ck_tentativa_estado"),
        # Espelho dos 4 CHECKs da migration 029 (mesmos nomes)
        CheckConstraint(
            "fluxo IN ('reagendamento','resgate') OR fluxo IS NULL",
            name="ck_tentativa_fluxo",
        ),
        CheckConstraint(
            "tipo_degrau IN ('msg','ligacao') OR tipo_degrau IS NULL",
            name="ck_tentativa_tipo_degrau",
        ),
        CheckConstraint(
            "(tipo_degrau IS NULL) = (fluxo IS NULL)",
            name="ck_tentativa_degrau_fluxo",
        ),
        CheckConstraint(
            "estado NOT IN ('aguardando_horarios','bloqueada',"
            "'aguardando_aprovacao','aguardando_humano','feita') "
            "OR tipo_degrau IS NOT NULL",
            name="ck_tentativa_estado_degrau",
        ),
    )
