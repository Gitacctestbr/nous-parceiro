import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql import func

from app.database import get_db
from app.models.call import ESTADOS_TERMINAIS_NAO_DISPARA, Call
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lead import Lead
from app.schemas.lead import LeadBusca, LeadCreate, LeadOut, LeadUpdate, _normalizar_numero


router = APIRouter(prefix="/api/leads", tags=["leads"])


@router.get("", response_model=list[LeadBusca])
def buscar(
    db: Session = Depends(get_db),
    busca: str = Query(default="", description="Trecho do nome ou digitos do numero"),
    limite: int = Query(default=10, ge=1, le=50),
):
    """Busca leads por trecho de nome OU digitos do numero. Usado pra autocompletar
    no formulario de criar call."""
    termo = (busca or "").strip()
    stmt = select(Lead).where(Lead.arquivado_em.is_(None))

    if termo:
        # Se digitou numero, normaliza pra comparar
        digitos = "".join(c for c in termo if c.isdigit())
        condicoes = [Lead.nome.ilike(f"%{termo}%")]
        if digitos:
            condicoes.append(Lead.numero_whatsapp.ilike(f"%{digitos}%"))
        stmt = stmt.where(or_(*condicoes))

    stmt = stmt.order_by(Lead.nome).limit(limite)
    return list(db.scalars(stmt).all())


@router.get("/por-numero/{numero}", response_model=LeadOut | None)
def por_numero(numero: str, db: Session = Depends(get_db)):
    """Procura lead pelo numero exato (ja normalizado). Retorna null se nao encontrar.

    Endpoint usado quando o usuario termina de digitar o telefone no formulario:
    se achar, preenche o nome automaticamente; se nao, mostra 'novo lead'."""
    try:
        digitos = _normalizar_numero(numero)
    except ValueError:
        return None
    lead = db.scalar(
        select(Lead).where(Lead.numero_whatsapp == digitos, Lead.arquivado_em.is_(None))
    )
    return lead


@router.post("", response_model=LeadOut, status_code=status.HTTP_201_CREATED)
def criar(payload: LeadCreate, db: Session = Depends(get_db)):
    existente = db.scalar(select(Lead).where(Lead.numero_whatsapp == payload.numero_whatsapp))
    if existente:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ja existe lead com este numero (id={existente.id})",
        )
    lead = Lead(
        nome=payload.nome.strip(),
        numero_whatsapp=payload.numero_whatsapp,
        observacao=payload.observacao,
    )
    db.add(lead)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"Conflito ao salvar lead: {e.orig}") from e
    db.refresh(lead)
    return lead


@router.get("/{lead_id}", response_model=LeadOut)
def detalhar(lead_id: uuid.UUID, db: Session = Depends(get_db)):
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead nao encontrado")
    return lead


@router.patch("/{lead_id}", response_model=LeadOut)
def editar(lead_id: uuid.UUID, payload: LeadUpdate, db: Session = Depends(get_db)):
    """Corrige nome e/ou numero de um lead ja cadastrado.

    - Nome: sempre pode. As macros ainda pendentes das calls vivas desse lead
      sao REESCRITAS aqui com o nome novo (o dispatcher envia o texto ja
      renderizado em `macro_agendada.texto_renderizado`; ate 05/11/2026 a
      docstring prometia render na hora do envio e a mensagem saia com o nome
      velho). O que ja saiu fica como saiu no historico.
    - Numero: bloqueado se o lead tem call ativa com grupo ja criado no WhatsApp,
      porque o grupo tem o numero antigo dentro e a deteccao de entrada/inbound
      passaria a olhar o numero errado. O caminho pra isso e a edicao da call
      (que avisa e permite refazer a entrada).
    """
    lead = db.get(Lead, lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead nao encontrado")

    mudou = False
    reescritas = 0

    if payload.nome is not None:
        nome = payload.nome.strip()
        if not nome:
            raise HTTPException(status_code=422, detail="Nome nao pode ficar vazio")
        if nome != lead.nome:
            nome_antigo = lead.nome
            lead.nome = nome
            mudou = True
            reescritas = _reescrever_macros_pendentes(db, lead, nome_antigo)

    if payload.numero_whatsapp is not None and payload.numero_whatsapp != lead.numero_whatsapp:
        outro = db.scalar(
            select(Lead).where(
                Lead.numero_whatsapp == payload.numero_whatsapp, Lead.id != lead.id
            )
        )
        if outro:
            raise HTTPException(
                status_code=409,
                detail=f"Ja existe outro lead com este numero ({outro.nome})",
            )
        grupo_ativo = db.scalar(
            select(GrupoWhatsapp.id)
            .join(Call, Call.id == GrupoWhatsapp.call_id)
            .where(
                Call.lead_id == lead.id,
                Call.estado.not_in(ESTADOS_TERMINAIS_NAO_DISPARA),
                GrupoWhatsapp.group_jid.is_not(None),
            )
            .limit(1)
        )
        if grupo_ativo:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Nao da pra trocar o numero por aqui: este lead tem call ativa com grupo "
                    "ja criado no WhatsApp com o numero antigo. Abra a call, clique em "
                    "'Editar call', troque o numero la e depois use 'Refazer entrada'."
                ),
            )
        lead.numero_whatsapp = payload.numero_whatsapp
        mudou = True

    if mudou:
        lead.updated_at = func.now()
        try:
            db.commit()
        except IntegrityError as e:
            db.rollback()
            raise HTTPException(status_code=409, detail=f"Conflito ao salvar lead: {e.orig}") from e
        db.refresh(lead)
        if reescritas:
            logging.getLogger("nous.leads").info(
                "leads.nome_alterado lead=%s macros_reescritas=%d", lead.id, reescritas,
            )
    return lead


def _reescrever_macros_pendentes(db: Session, lead: Lead, nome_antigo: str) -> int:
    """Reescreve o texto das macros pendentes das calls vivas do lead com o
    nome atual, sem apagar texto editado a mao.

    Macro cujo texto ainda e o do catalogo (renderizado com o nome antigo) e
    renderizada de novo. Macro editada a mao na call (ex. endereco do
    escritorio) NAO volta pro catalogo: so o nome antigo e trocado pelo novo
    dentro do texto editado, e um warning registra o que ficou como estava.
    Template que nao renderiza (ex. sem link) fica como esta.
    """
    from types import SimpleNamespace

    from app.models.macro_agendada import MacroAgendada
    from app.models.macro_catalogo import MacroCatalogo
    from app.services.template_renderer import TemplateRenderError, render_macro_template

    log = logging.getLogger("nous.leads")
    linhas = list(db.execute(
        select(MacroAgendada, Call, MacroCatalogo)
        .join(Call, Call.id == MacroAgendada.call_id)
        .join(MacroCatalogo, MacroCatalogo.id == MacroAgendada.macro_catalogo_id)
        .where(
            Call.lead_id == lead.id,
            Call.estado.not_in(ESTADOS_TERMINAIS_NAO_DISPARA),
            MacroAgendada.estado == "pendente",
        )
    ).all())
    n = 0
    antigo = (nome_antigo or "").strip()
    for macro, call, catalogo in linhas:
        try:
            novo = render_macro_template(catalogo.template, call, lead)
            do_catalogo_antes = render_macro_template(
                catalogo.template, call, SimpleNamespace(nome=antigo),
            )
        except TemplateRenderError:
            continue
        if macro.texto_renderizado == do_catalogo_antes:
            if novo != macro.texto_renderizado:
                macro.texto_renderizado = novo
                n += 1
            continue
        # Texto editado a mao: preserva a edicao, troca so o nome.
        if antigo and antigo in macro.texto_renderizado:
            macro.texto_renderizado = macro.texto_renderizado.replace(antigo, lead.nome.strip())
            n += 1
        else:
            log.warning(
                "leads.nome_alterado.macro_editada_mantida lead=%s macro=%s", lead.id, macro.id,
            )
    return n
