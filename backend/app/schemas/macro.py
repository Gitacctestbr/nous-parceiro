import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


from app.schemas.funil import Funil  # noqa: E402
Fase = Literal["aquecimento", "vespera", "dia_call", "anti_no_show", "pos_call", "remarcacao"]


class MacroBase(BaseModel):
    titulo: str = Field(min_length=1, max_length=120)
    template: str = Field(min_length=1)
    funil: Funil
    funil_texto_livre: str | None = Field(default=None, max_length=200)
    fase: Fase
    janela_min_dias: int | None = Field(default=None, ge=0)
    janela_max_dias: int | None = Field(default=None, ge=0)
    offset_horas_antes_call: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _funil_texto_livre_obrigatorio(self):
        if self.funil in ("mkt", "outro") and not self.funil_texto_livre:
            raise ValueError("funil_texto_livre e obrigatorio quando funil e 'mkt' ou 'outro'")
        if self.janela_min_dias is not None and self.janela_max_dias is not None:
            if self.janela_min_dias > self.janela_max_dias:
                raise ValueError("janela_min_dias nao pode ser maior que janela_max_dias")
        return self


class MacroCreate(MacroBase):
    pass


class MacroUpdate(MacroBase):
    pass


class MacroOut(MacroBase):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    codigo: str
    posicao: int
    ativo: bool
    versao: int
    created_at: datetime
    updated_at: datetime


class ReordenarItem(BaseModel):
    id: uuid.UUID
    posicao: int = Field(ge=1, le=15)


class ReordenarRequest(BaseModel):
    funil: Funil
    itens: list[ReordenarItem]
