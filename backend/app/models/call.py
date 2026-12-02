import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, String, Text, TIMESTAMP
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.database import Base
from app.models.closer import Closer
from app.models.lead import Lead


FUNIS = ("outbound", "social_selling", "recomendacao", "indicacao", "mkt", "outro")
ESTADOS = (
    "cadastrada",
    "grupo_criando",
    "grupo_criado",
    "em_cadencia",
    "confirmada",
    "ambigua",
    "sem_resposta",
    "call_realizada",
    "no_show",
    "cancelada",
)

# Estados em que NENHUM canal automatico de envio dispara: macros do grupo,
# tentativas de remarcacao, lembretes de convite e agente Claude.
# `no_show` NAO entra: eh exatamente quando o dispatcher de remarcacao deve
# rodar, e o agente ainda precisa atender lead que volta apos faltar.
ESTADOS_TERMINAIS_NAO_DISPARA = ("call_realizada", "cancelada")

# Como o lead compareceu quando a presenca e confirmada MANUALMENTE (botao na UI).
# So preenchido junto com estado='call_realizada'. NULL nas calls antigas.
TIPOS_COMPARECIMENTO = ("primeira", "remarcacao")

# De onde a call nasceu: 'nous' = fluxo normal (grupo + cadencia);
# 'retroativo' = call passada cadastrada so pra historico/metricas, sem grupo
# nem cadencia, nasce direto no estado final (migration 021).
ORIGENS_REGISTRO = ("nous", "retroativo")


class Call(Base):
    __tablename__ = "call"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    lead_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("lead.id", ondelete="RESTRICT", name="fk_call_lead"),
        nullable=False,
    )
    closer_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("closer.id", ondelete="RESTRICT", name="fk_call_closer"),
        nullable=True,
    )
    data_hora: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    # No banco real esta coluna tem chave estrangeira pra funil_config (migration
    # 034). Fica fora do modelo de proposito: os testes em sqlite montam o schema
    # daqui e criam calls sem cadastrar funil.
    funil: Mapped[str] = mapped_column(String(30), nullable=False)
    funil_texto_livre: Mapped[str | None] = mapped_column(String(200), nullable=True)
    contexto: Mapped[str] = mapped_column(Text, nullable=False)
    link_call: Mapped[str | None] = mapped_column(String(500), nullable=True)
    nome_grupo: Mapped[str | None] = mapped_column(String(200), nullable=True)
    foto_grupo_path: Mapped[str | None] = mapped_column(String(400), nullable=True)
    estado: Mapped[str] = mapped_column(String(30), nullable=False, server_default="cadastrada")
    tipo_comparecimento: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Carimbos de transicao (migration 021): preenchidos nos pontos de mudanca
    # de estado, NUNCA sobrescritos depois (or-guard nos callsites). NULL nas
    # calls antigas — metricas historicas usam a trilha (alertas/tentativas).
    realizada_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    no_show_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    cancelada_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    origem_registro: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="nous",
    )
    erro_criacao_grupo: Mapped[str | None] = mapped_column(Text, nullable=True)
    envios_pausados_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    agente_desativado_em: Mapped[datetime | None] = mapped_column(TIMESTAMP(timezone=True), nullable=True)
    # Texto proprio dos lembretes no privado desta call (migration 033).
    # NULL = texto padrao. Campos automaticos: {nome} e {hora}.
    lembrete_vespera_texto: Mapped[str | None] = mapped_column(Text, nullable=True)
    lembrete_dia_texto: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), server_default=func.now(), nullable=False)

    lead: Mapped[Lead] = relationship("Lead", lazy="joined")
    closer: Mapped[Closer | None] = relationship("Closer", lazy="joined")

    __table_args__ = (
        CheckConstraint(f"estado IN {ESTADOS}", name="ck_call_estado"),
        CheckConstraint(
            "(funil NOT IN ('mkt','outro')) OR (funil_texto_livre IS NOT NULL)",
            name="ck_call_funil_texto_livre",
        ),
        CheckConstraint(
            f"tipo_comparecimento IS NULL OR tipo_comparecimento IN {TIPOS_COMPARECIMENTO}",
            name="ck_call_tipo_comparecimento",
        ),
        CheckConstraint(
            f"origem_registro IN {ORIGENS_REGISTRO}",
            name="ck_call_origem_registro",
        ),
    )
