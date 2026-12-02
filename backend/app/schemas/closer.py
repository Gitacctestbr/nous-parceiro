import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.lead import _normalizar_numero


class CloserCreate(BaseModel):
    nome: str = Field(min_length=1, max_length=120)
    numero_whatsapp: str = Field(min_length=1, max_length=30)

    @field_validator("numero_whatsapp")
    @classmethod
    def _normalizar(cls, v: str) -> str:
        return _normalizar_numero(v)


class CloserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    nome: str
    numero_whatsapp: str
    arquivado_em: datetime | None
    created_at: datetime
    updated_at: datetime
