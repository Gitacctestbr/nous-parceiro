"""Contratos dos endpoints do plano da call e dos lembretes no privado (22/10/2026).

Quem consome: a tela de nova call do Nous e o agente Nous do integrador (motor),
que entra pela VPS e chama a API em 127.0.0.1:8000.
"""
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.call import Funil


class PlanoPreviewIn(BaseModel):
    """Body do POST /api/calls/plano-preview."""

    data_hora: datetime = Field(description="Horario da call, ISO com fuso.")
    funil: Funil
    agora: datetime | None = Field(
        default=None,
        description="Relogio da conta (so pra simular). Vazio = agora de verdade.",
    )


class MacroPlanoOut(BaseModel):
    macro_catalogo_id: uuid.UUID
    posicao: int
    nome: str
    previsto_para: datetime | None
    depende_da_entrada: bool
    incluida: bool
    motivo: str


class LembretePlanoOut(BaseModel):
    tipo: Literal["vespera", "dia"]
    previsto_para: datetime | None
    vai_enviar: bool
    motivo: str
    modelo: str = Field(default="", description="Texto padrao do lembrete, com {nome} e {hora}.")


class PlanoPreviewOut(BaseModel):
    macros: list[MacroPlanoOut]
    lembretes: list[LembretePlanoOut]
    avisos: list[str]


class LembreteTextoIn(BaseModel):
    """Body do PUT /api/calls/{id}/lembretes/{tipo}/texto. Vazio = volta pro padrao."""

    texto: str | None = Field(default=None, max_length=2000)


class LembreteOut(BaseModel):
    id: uuid.UUID
    call_id: uuid.UUID
    tipo: Literal["vespera", "dia"]
    previsto_para: datetime | None
    estado: str
    motivo: str | None
    tentativas: int
    texto: str
    modelo: str = ""
    modelo_padrao: str = ""
    texto_proprio: bool = False
    enviado_em: datetime | None
    criado_em: datetime | None
    atualizado_em: datetime | None


class FreioOut(BaseModel):
    ligado: bool
    desde: datetime | None
    motivo: str | None


class EstadoLembretesOut(BaseModel):
    ativo: bool
    modo_teste: bool
    freio: FreioOut
    enviados_hoje: int
    teto_dia: int


class RespostaPrivadoOut(BaseModel):
    id: uuid.UUID
    call_id: uuid.UUID
    lead_nome: str
    texto: str
    recebido_em: datetime


class ConferirGrupoOut(BaseModel):
    nome_atual: str | None
    nome_esperado: str
    nome_ok: bool
    foto_ok: bool | None
    chip_admin: bool | None
    acoes: list[str]


class ConferirGrupoPreviewIn(BaseModel):
    """Body do POST /api/calls/conferir-grupo-preview (antes de a call existir)."""

    link_convite: str = Field(min_length=4, max_length=500)
    nome_lead: str = Field(min_length=1, max_length=120)


class BackfillLembreteOut(BaseModel):
    tipo: Literal["vespera", "dia"]
    previsto_para: datetime | None
    estado: str
    motivo: str
    ja_existia: bool
    estado_atual: str | None


class BackfillMacro4Out(BaseModel):
    """Reespaco da macro 4 com o privado do dia saindo (so com envio real ligado)."""

    macro_agendada_id: uuid.UUID
    previsto_para_atual: datetime | None
    previsto_para_novo: datetime | None
    acao: Literal["adiar", "cancelar", "manter"]
    motivo: str
    aplicado: bool


class BackfillCallOut(BaseModel):
    call_id: uuid.UUID
    lead_nome: str
    data_hora: datetime
    estado_call: str
    lembretes: list[BackfillLembreteOut]
    macro_4: BackfillMacro4Out | None = None


class BackfillOut(BaseModel):
    aplicar: bool
    agora: datetime
    total_calls: int
    pendentes_a_criar: int
    pendentes_criados: int
    macros_4_a_reespacar: int = 0
    macros_4_reespacadas: int = 0
    calls: list[BackfillCallOut]
