import re
import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


_NUM_RE = re.compile(r"\d")


def _normalizar_numero(v: str) -> str:
    """Mantem so digitos. Aceita formatos com +, espacos, parenteses etc.

    Nao prefixa codigo de pais — gestor cadastra como quer. Mas garante que
    o que vai pro banco e comparavel: '+55 (11) 95310-XXXX' e '55119XXXXXXXX'
    devem ser tratados como o mesmo numero pelo UNIQUE constraint.
    """
    digits = "".join(_NUM_RE.findall(v or ""))
    if len(digits) < 10:
        raise ValueError("numero_whatsapp precisa ter pelo menos 10 digitos")
    if len(digits) > 20:
        raise ValueError("numero_whatsapp longo demais")
    return digits


class LeadBase(BaseModel):
    nome: str = Field(min_length=1, max_length=120)
    numero_whatsapp: str = Field(min_length=1, max_length=30)
    observacao: str | None = None

    @field_validator("numero_whatsapp")
    @classmethod
    def _normalizar(cls, v: str) -> str:
        return _normalizar_numero(v)


class LeadCreate(LeadBase):
    pass


class LeadUpdate(BaseModel):
    """Correcao de cadastro: nome e/ou numero. Campo ausente = nao mexe."""

    nome: str | None = Field(default=None, min_length=1, max_length=120)
    numero_whatsapp: str | None = Field(default=None, min_length=1, max_length=30)

    @field_validator("numero_whatsapp")
    @classmethod
    def _normalizar(cls, v: str | None) -> str | None:
        return None if v is None else _normalizar_numero(v)


class LeadOut(LeadBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    arquivado_em: datetime | None = None
    created_at: datetime
    updated_at: datetime


class LeadBusca(BaseModel):
    """Resultado leve da busca de leads (autocompletar)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    nome: str
    numero_whatsapp: str
