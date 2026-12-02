from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.funil import Funil


class FunilConfigOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    funil: Funil
    nome: str
    mensagem_convite_template: str | None
    configurado: bool  # True se mensagem_convite_template nao e null/vazio
    created_at: datetime
    updated_at: datetime


class FunilConfigUpdate(BaseModel):
    mensagem_convite_template: str | None = Field(
        default=None,
        description="Texto do convite enviado quando addParticipant falha. "
        "Use variaveis: {nome}, {nome_completo}, {data_call}, {hora_call}, "
        "{link_convite}, {funil}, {contexto}. Passar null limpa a config.",
    )


class FunilConfigCreate(BaseModel):
    nome: str = Field(min_length=1, max_length=60)
    mensagem_convite_template: str | None = Field(default=None, max_length=4000)
