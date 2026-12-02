import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, Integer, SmallInteger, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.database import Base


FUNIS = ("outbound", "social_selling", "recomendacao", "indicacao", "mkt", "outro", "remarcacao")
FASES = ("aquecimento", "vespera", "dia_call", "anti_no_show", "pos_call", "remarcacao")


class MacroCatalogo(Base):
    __tablename__ = "macro_catalogo"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid())
    codigo: Mapped[str] = mapped_column(String(40), nullable=False)
    titulo: Mapped[str] = mapped_column(String(120), nullable=False)
    template: Mapped[str] = mapped_column(Text, nullable=False)
    fase: Mapped[str] = mapped_column(String(30), nullable=False)
    # No banco real esta coluna tem chave estrangeira pra funil_config (migration
    # 034). Fica fora do modelo de proposito: os testes em sqlite montam o schema
    # daqui e criam calls sem cadastrar funil.
    funil: Mapped[str] = mapped_column(String(30), nullable=False)
    funil_texto_livre: Mapped[str | None] = mapped_column(String(200), nullable=True)
    posicao: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    janela_min_dias: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    janela_max_dias: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    offset_horas_antes_call: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ativo: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    versao: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    __table_args__ = (
        UniqueConstraint("codigo", name="uq_macro_codigo"),
        CheckConstraint(f"fase IN {FASES}", name="ck_macro_fase"),
        CheckConstraint("posicao BETWEEN 1 AND 15", name="ck_macro_catalogo_posicao"),
    )
