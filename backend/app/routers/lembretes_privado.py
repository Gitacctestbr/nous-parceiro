"""Plano da call (regra pela distancia) e lembretes no privado (22/10/2026).

Contrato com a tela de nova call e com o agente Nous do integrador (motor):
    POST /api/calls/plano-preview                     plano de uma call NOVA
    POST /api/calls/conferir-grupo-preview            nome do grupo pelo link (antes da call)
    GET  /api/calls/{id}/lembretes                    lembretes da call
    POST /api/calls/{id}/lembretes/{tipo}/cancelar    cancela 1 (so o que ainda nao saiu)
    POST /api/calls/{id}/conferir-grupo?aplicar=      confere (e corrige) nome e foto
    GET  /api/lembretes/estado                        chave, modo teste, freio, teto
    POST /api/lembretes/freio/soltar                  solta o freio (so a mao)
    GET  /api/lembretes/respostas?desde=ISO           lead respondeu no privado
    POST /api/lembretes/backfill?aplicar=             calls ja agendadas

Como em todo router do Nous: nenhuma regra mora aqui, so a traducao de erro
de dominio em HTTP. Nada aqui manda WhatsApp pro lead (o envio e o passo 8
do _job_dispatcher); o unico caminho que fala com a Evolution e o
conferir-grupo (leitura, e com aplicar=true troca nome e foto do grupo).
Mensagens de erro sem dois-pontos e sem travessao.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.call import Call
from app.schemas.lembrete_privado import (
    LembreteTextoIn,
    BackfillOut,
    ConferirGrupoOut,
    ConferirGrupoPreviewIn,
    EstadoLembretesOut,
    LembreteOut,
    PlanoPreviewIn,
    PlanoPreviewOut,
    RespostaPrivadoOut,
)
from app.services.lembrete_privado import grupo as grupo_servico
from app.services.lembrete_privado import servico
from app.services.macro_planner import plano_da_regra, sugerir_macros_para_call

router_calls = APIRouter(prefix="/api/calls", tags=["lembretes-privado"])
router = APIRouter(prefix="/api/lembretes", tags=["lembretes-privado"])


def _call_ou_404(db: Session, call_id: uuid.UUID) -> Call:
    call = db.get(Call, call_id)
    if call is None:
        raise HTTPException(status_code=404, detail="Call não encontrada")
    return call


@router_calls.post("/plano-preview", response_model=PlanoPreviewOut)
def plano_preview(payload: PlanoPreviewIn, db: Session = Depends(get_db)):
    """O plano que uma call NOVA teria: macros pela regra da distancia e os
    lembretes no privado. So leitura. A tela de nova call e o agente usam ESTE
    plano (POST /api/calls sem macros_selecionadas aplica o mesmo)."""
    if payload.data_hora.tzinfo is None:
        raise HTTPException(status_code=422, detail="data_hora precisa ter fuso horário")
    if payload.agora is not None and payload.agora.tzinfo is None:
        raise HTTPException(status_code=422, detail="agora precisa ter fuso horário")
    agora = payload.agora or datetime.now(timezone.utc)
    # MESMA conta do POST /api/calls sem macros_selecionadas (sugestao automatica)
    _, sugeridas = sugerir_macros_para_call(db, payload.funil, payload.data_hora, agora=agora)
    plano = plano_da_regra(
        db, payload.data_hora, [s.posicao for s in sugeridas], agora=agora,
    ) if sugeridas else {}
    itens = []
    for s in sugeridas:
        p = plano.get(s.posicao)
        itens.append({
            "macro_catalogo_id": s.macro_catalogo_id,
            "posicao": s.posicao,
            "nome": s.titulo,
            "previsto_para": s.previsto_para_estimado,
            "depende_da_entrada": bool(p is not None and p.na_regra and p.depende_da_entrada),
            "incluida": s.sugerido_ativo,
            "motivo": s.motivo_sugestao,
        })
    lembretes = servico.plano_preview(db, payload.data_hora, agora)

    avisos: list[str] = []
    if payload.data_hora <= agora:
        avisos.append("A data da call já passou")
    if not sugeridas:
        avisos.append("Esse funil não tem macro ativa")
    if any(i["depende_da_entrada"] for i in itens):
        avisos.append(
            "Os horários marcados como estimativa dependem da entrada do lead no grupo e "
            "são recalculados quando ele entrar"
        )
    porque_nao = servico.motivo_de_nao_sair(db)
    if porque_nao:
        avisos.append(f"Lembretes no privado, {porque_nao}")
    avisos.append("Os lembretes no privado só saem se o lead já tiver entrado no grupo")
    return {"macros": itens, "lembretes": lembretes, "avisos": avisos}


@router_calls.post("/conferir-grupo-preview", response_model=ConferirGrupoOut)
def conferir_grupo_preview(payload: ConferirGrupoPreviewIn):
    """So leitura, ANTES de a call existir: le o nome do grupo pelo link de
    convite (sem entrar no grupo). Foto e admin vem null (so dao pra saber
    depois que o chip entra)."""
    try:
        return grupo_servico.conferir_link(payload.link_convite, payload.nome_lead)
    except grupo_servico.GrupoIndisponivel as e:
        raise HTTPException(status_code=422, detail=e.motivo) from e


@router_calls.get("/{call_id}/lembretes", response_model=list[LembreteOut])
def listar_lembretes(call_id: uuid.UUID, db: Session = Depends(get_db)):
    call = _call_ou_404(db, call_id)
    return [servico.serializar(l, call) for l in servico.lembretes_da_call(db, call_id)]


@router_calls.post("/{call_id}/lembretes/{tipo}/cancelar", response_model=LembreteOut)
def cancelar_lembrete(call_id: uuid.UUID, tipo: str, db: Session = Depends(get_db)):
    call = _call_ou_404(db, call_id)
    try:
        lembrete = servico.cancelar_um(db, call_id, tipo)
    except servico.LembreteNaoEncontrado as e:
        raise HTTPException(status_code=404, detail=e.motivo) from e
    except servico.ConflitoLembrete as e:
        raise HTTPException(status_code=409, detail=e.motivo) from e
    return servico.serializar(lembrete, call)


@router_calls.put("/{call_id}/lembretes/{tipo}/texto", response_model=LembreteOut)
def editar_texto_lembrete(
    call_id: uuid.UUID, tipo: str, payload: LembreteTextoIn, db: Session = Depends(get_db),
):
    """Texto do lembrete no privado so desta call ({nome} e {hora}). Vazio = padrao."""
    from app.services.call_plan import PlanoInvalido

    call = _call_ou_404(db, call_id)
    try:
        lembrete = servico.editar_texto(db, call, tipo, payload.texto)
    except servico.LembreteNaoEncontrado as e:
        raise HTTPException(status_code=404, detail=e.motivo) from e
    except servico.ConflitoLembrete as e:
        raise HTTPException(status_code=409, detail=e.motivo) from e
    except PlanoInvalido as e:
        raise HTTPException(status_code=422, detail=e.motivo) from e
    db.refresh(call)
    return servico.serializar(lembrete, call)


@router_calls.post("/{call_id}/conferir-grupo", response_model=ConferirGrupoOut)
def conferir_grupo(
    call_id: uuid.UUID,
    aplicar: bool = Query(default=False, description="true troca nome e foto (so com o chip admin)"),
    db: Session = Depends(get_db),
):
    _call_ou_404(db, call_id)
    try:
        return grupo_servico.conferir_call(db, call_id, aplicar=aplicar)
    except grupo_servico.GrupoIndisponivel as e:
        raise HTTPException(status_code=409, detail=e.motivo) from e


@router.get("/estado", response_model=EstadoLembretesOut)
def estado(db: Session = Depends(get_db)):
    return servico.estado(db)


@router.post("/freio/soltar", response_model=EstadoLembretesOut)
def soltar_freio(db: Session = Depends(get_db)):
    servico.soltar_freio(db)
    return servico.estado(db)


@router.get("/respostas", response_model=list[RespostaPrivadoOut])
def respostas(
    desde: datetime | None = Query(default=None, description="ISO com fuso; vazio = ultimas 48h"),
    db: Session = Depends(get_db),
):
    if desde is not None and desde.tzinfo is None:
        raise HTTPException(status_code=422, detail="desde precisa ter fuso horário")
    return servico.respostas(db, desde)


@router.post("/backfill", response_model=BackfillOut)
def backfill(
    aplicar: bool = Query(default=False, description="false so lista; true cria os que faltam"),
    db: Session = Depends(get_db),
):
    """Calls futuras ja agendadas e os lembretes que ganhariam. Nunca gera nem
    apaga macro (nada de gerar-macros com reset). Com o envio real ligado,
    tambem lista (e com aplicar=true grava) o reespaco da macro 4 pendente
    pra 2h depois do privado do dia. Rodar logo depois de virar MODO_TESTE=false."""
    return servico.backfill(db, aplicar)
