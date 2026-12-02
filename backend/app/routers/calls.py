import logging
import os
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models.call import Call, ESTADOS_TERMINAIS_NAO_DISPARA
from app.models.call_edicao import CallEdicao
from app.models.call_macro_selecionada import CallMacroSelecionada
from app.models.closer import Closer
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lead import Lead
from app.models.macro_agendada import MacroAgendada
from app.models.mensagem import Mensagem
from app.models.mensagem_avulsa import MensagemAvulsa
from app.models.tentativa_remarcacao import TentativaRemarcacao
from app.schemas.call import (
    CallCreate,
    CallEdicaoOut,
    CallEdit,
    CallEditAplicar,
    CallEditResultado,
    CallOut,
    CallRetroativaCreate,
    ConectarGrupoInput,
    MacroAgendadaOut,
    MacroAgendadaPatch,
    MacrosSugeridasResposta,
    MacroSugeridaOut,
    MarcarRealizadaInput,
    MensagemAvulsaCreate,
    MensagemAvulsaOut,
    PlanoEdicaoOut,
    RelatorioGeracaoOut,
    StatusEnviosOut,
)
from app.services.call_edicao import (
    Aviso,
    CallProjetada,
    LeadProjetado,
    MudancaCampo,
    ROTULOS as ROTULOS_CAMPO,
    aplicar_plano,
    montar_plano,
    plano_para_json,
    corte_automatico,
)
from app.services.call_plan import (
    MARGEM_MINIMA_CALL,
    MARGEM_MINIMA_MACRO,
    PlanoInvalido,
    calcular_offset_minutos,
    funil_exige_link as _funil_exige_link,
    resolver_e_validar_selecao,
    selecao_a_partir_do_banco,
    texto_proprio_do_lembrete,
    validar_horarios_do_cadastro,
    validar_campos_call,
)
from app.services.call_status import calcular_status
from app.services.entry_flow import executar_entrada
from app.services.group_creation import (
    adotar_grupo_existente,
    adotar_grupo_por_jid,
    criar_grupo_para_call,
)
from app.services.macro_planner import sugerir_macros_para_call
from app.services.scheduler.generator import gerar_macros_agendadas


logger = logging.getLogger("nous.calls")

router = APIRouter(prefix="/api/calls", tags=["calls"])

GROUP_PICS_DIR = Path(os.getenv("GROUP_PICS_DIR") or "/app/static/group_pics")
FOTO_MAX_BYTES = 3 * 1024 * 1024  # 3 MB
FOTO_MIME_PERMITIDOS = {"image/png", "image/jpeg", "image/jpg", "image/webp"}
FOTO_EXT_PERMITIDAS = {".png", ".jpg", ".jpeg", ".webp"}


@router.post("/upload-foto-grupo")
async def upload_foto_grupo(file: UploadFile = File(...)) -> dict:
    """Recebe imagem pra ser usada como foto do grupo.

    Salva localmente em GROUP_PICS_DIR com nome aleatorio. Retorna o path
    pra ser passado no campo `foto_grupo_path` do POST /api/calls.

    Valida MIME (png/jpg/webp) e tamanho (<= 3 MB).
    """
    ct = (file.content_type or "").lower()
    nome_orig = file.filename or ""
    ext = (Path(nome_orig).suffix or "").lower()

    if ct not in FOTO_MIME_PERMITIDOS and ext not in FOTO_EXT_PERMITIDAS:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Tipo de arquivo nao suportado: {ct or ext}. Use PNG, JPG ou WEBP.",
        )

    dados = await file.read()
    if len(dados) > FOTO_MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Arquivo grande demais ({len(dados)} bytes). Maximo {FOTO_MAX_BYTES} bytes.",
        )

    GROUP_PICS_DIR.mkdir(parents=True, exist_ok=True)
    if not ext:
        ext = ".jpg" if "jpeg" in ct else f".{ct.split('/')[-1]}"
    nome_arquivo = f"{uuid.uuid4().hex}{ext}"
    destino = GROUP_PICS_DIR / nome_arquivo
    destino.write_bytes(dados)

    return {
        "path": str(destino),
        "tamanho_bytes": len(dados),
        "content_type": ct,
        "nome_original": nome_orig,
    }


# Desde 22/10/2026 as macros 1 a 6 seguem a regra pela distancia
# (services/regra_cadencia.py): o aviso nao fala mais em cadencia reduzida.
_AVISO_REGRA = (
    "As macros seguem a regra pela distância até a call. Confira os horários e o "
    "motivo das que ficaram de fora."
)
AVISOS_POR_JANELA = {
    "5+_dias": _AVISO_REGRA,
    "2-4_dias": _AVISO_REGRA,
    "1_dia": _AVISO_REGRA,
    "mesmo_dia": _AVISO_REGRA,
    "passado": "A data da call já passou, nenhuma macro entra.",
}


def _traduzir(fn, *args, **kwargs):
    """Chama uma regra do `call_plan` e traduz `PlanoInvalido` em 422.

    O service nao sabe o que e HTTP; o router nao sabe o que e regra de negocio.
    Criar e editar passam pelas MESMAS funcoes atraves daqui.
    """
    try:
        return fn(*args, **kwargs)
    except PlanoInvalido as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=e.motivo,
        ) from e


@router.get("/funil-exige-link/{funil}")
def funil_exige_link(funil: str, db: Session = Depends(get_db)) -> dict[str, bool]:
    return {"exige_link": _funil_exige_link(db, funil)}


@router.get("/macros-sugeridas", response_model=MacrosSugeridasResposta)
def macros_sugeridas(
    funil: str = Query(..., description="ex: outbound"),
    data_hora: datetime = Query(..., description="ISO 8601 com timezone"),
    db: Session = Depends(get_db),
):
    """Lista macros do funil com sugestao automatica baseada no tempo ate a call.

    Frontend chama isso depois de o usuario preencher funil + data, antes de
    renderizar o checklist. Cada item ja vem com sugerido_ativo + previsto_para.
    """
    if funil not in ("outbound", "social_selling", "recomendacao", "indicacao", "mkt", "outro"):
        raise HTTPException(status_code=422, detail=f"funil invalido: {funil}")
    if data_hora.tzinfo is None:
        raise HTTPException(status_code=422, detail="data_hora precisa ter timezone")
    janela, sugeridas = sugerir_macros_para_call(db, funil, data_hora)
    aviso = AVISOS_POR_JANELA.get(janela, "")
    return {
        "janela_temporal": janela,
        "aviso": aviso,
        "macros": [
            MacroSugeridaOut(
                macro_catalogo_id=s.macro_catalogo_id,
                codigo=s.codigo,
                titulo=s.titulo,
                fase=s.fase,
                posicao=s.posicao,
                template=s.template,
                previsto_para_estimado=s.previsto_para_estimado,
                sugerido_ativo=s.sugerido_ativo,
                motivo_sugestao=s.motivo_sugestao,
            )
            for s in sugeridas
        ],
    }


def _carrega_grupo(db: Session, call: Call) -> GrupoWhatsapp | None:
    return db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call.id))


def _carrega_macros_selecionadas(db: Session, call_id: uuid.UUID) -> list[dict]:
    # desmarcada_em IS NULL: macro tirada da cadencia numa edicao nao e mais
    # "selecionada" (a linha fica no banco como historico da escolha).
    rows = list(
        db.scalars(
            select(CallMacroSelecionada)
            .where(
                CallMacroSelecionada.call_id == call_id,
                CallMacroSelecionada.desmarcada_em.is_(None),
            )
            .order_by(CallMacroSelecionada.posicao_snapshot)
        ).all()
    )
    out = []
    for r in rows:
        out.append({
            "id": r.id,
            "macro_catalogo_id": r.macro_catalogo_id,
            "codigo": r.macro.codigo if r.macro else "",
            "titulo": r.macro.titulo if r.macro else "",
            "fase": r.macro.fase if r.macro else "",
            "posicao_snapshot": r.posicao_snapshot,
            "previsto_para_estimado": r.previsto_para_estimado,
            "ja_enviada_manual": r.ja_enviada_manual,
            "ancora": r.ancora,
            "offset_minutos": r.offset_minutos,
        })
    return out


def _serializar(db: Session, call: Call) -> dict:
    grupo = _carrega_grupo(db, call)
    return {
        "id": call.id,
        "lead": call.lead,
        "closer": call.closer,
        "data_hora": call.data_hora,
        "funil": call.funil,
        "funil_texto_livre": call.funil_texto_livre,
        "contexto": call.contexto,
        "link_call": call.link_call,
        "nome_grupo": call.nome_grupo,
        "foto_grupo_path": call.foto_grupo_path,
        "estado": call.estado,
        "tipo_comparecimento": call.tipo_comparecimento,
        "grupo": grupo,
        "erro_criacao_grupo": call.erro_criacao_grupo,
        "envios_pausados_em": call.envios_pausados_em,
        "agente_desativado_em": call.agente_desativado_em,
        "macros_selecionadas": _carrega_macros_selecionadas(db, call.id),
        "origem_registro": call.origem_registro,
        "realizada_em": call.realizada_em,
        "no_show_em": call.no_show_em,
        "created_at": call.created_at,
        "updated_at": call.updated_at,
    }


@router.get("", response_model=list[CallOut])
def listar(
    db: Session = Depends(get_db),
    estado: str | None = Query(default=None),
    futuras: bool | None = Query(
        default=None,
        description="true=so calls com data >= agora; false=so passadas; null=todas",
    ),
):
    stmt = select(Call).options(joinedload(Call.lead))
    if estado is not None:
        stmt = stmt.where(Call.estado == estado)
    if futuras is True:
        stmt = stmt.where(Call.data_hora >= datetime.now(timezone.utc))
    elif futuras is False:
        stmt = stmt.where(Call.data_hora < datetime.now(timezone.utc))
    stmt = stmt.order_by(Call.data_hora.desc())
    calls = list(db.scalars(stmt).unique().all())
    return [_serializar(db, c) for c in calls]


@router.get("/{call_id}", response_model=CallOut)
def detalhar(call_id: uuid.UUID, db: Session = Depends(get_db)):
    call = db.scalar(
        select(Call).options(joinedload(Call.lead)).where(Call.id == call_id)
    )
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")
    return _serializar(db, call)


@router.post("", response_model=CallOut, status_code=status.HTTP_201_CREATED)
def criar(
    payload: CallCreate,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
):
    # Validacao de campos e de selecao vive em `services/call_plan.py` — as MESMAS
    # regras que a edicao de call usa. Aqui o router so traduz o erro em 422.
    closer = _traduzir(
        validar_campos_call,
        db,
        data_hora=payload.data_hora,
        funil=payload.funil,
        link_call=payload.link_call,
        closer_id=payload.closer_id,
        numero_lead=payload.lead.numero_whatsapp,
    )

    _traduzir(validar_horarios_do_cadastro, payload.macros_selecionadas, payload.data_hora)
    lembrete_vespera_texto = _traduzir(texto_proprio_do_lembrete, payload.lembrete_vespera_texto, "vespera")
    lembrete_dia_texto = _traduzir(texto_proprio_do_lembrete, payload.lembrete_dia_texto, "dia")
    # Resolve e valida selecao ANTES de criar a call (falha rapida)
    selecao = _traduzir(
        resolver_e_validar_selecao,
        db, payload.funil, payload.data_hora, payload.macros_selecionadas,
    )

    # Lead: reaproveita ou cria
    lead = db.scalar(
        select(Lead).where(Lead.numero_whatsapp == payload.lead.numero_whatsapp)
    )
    if lead and lead.arquivado_em is not None:
        lead.arquivado_em = None
    if not lead:
        lead = Lead(
            nome=payload.lead.nome.strip(),
            numero_whatsapp=payload.lead.numero_whatsapp,
            observacao=payload.observacao,
        )
        db.add(lead)
        try:
            db.flush()
        except IntegrityError as e:
            db.rollback()
            raise HTTPException(status_code=409, detail=f"Conflito ao criar lead: {e.orig}") from e
    elif payload.observacao and not lead.observacao:
        lead.observacao = payload.observacao

    call = Call(
        lead_id=lead.id,
        closer_id=closer.id,
        data_hora=payload.data_hora,
        funil=payload.funil,
        funil_texto_livre=payload.funil_texto_livre,
        contexto=payload.contexto.strip(),
        link_call=(payload.link_call or "").strip() or None,
        nome_grupo=(payload.nome_grupo or "").strip() or None,
        foto_grupo_path=(payload.foto_grupo_path or "").strip() or None,
        lembrete_vespera_texto=lembrete_vespera_texto,
        lembrete_dia_texto=lembrete_dia_texto,
    )
    db.add(call)
    try:
        db.flush()  # pra ter call.id antes de criar as selecoes
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"Conflito ao salvar call: {e.orig}") from e

    for item in selecao:
        db.add(CallMacroSelecionada(
            call_id=call.id,
            macro_catalogo_id=item.macro.id,
            posicao_snapshot=item.macro.posicao,
            previsto_para_estimado=item.previsto_para,
            ja_enviada_manual=item.ja_enviada_manual,
            ancora=item.ancora,
            offset_minutos=item.offset_minutos,
            template_personalizado=item.template_personalizado,
        ))
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"Conflito ao salvar selecoes: {e.orig}") from e
    db.refresh(call)

    # Lead remarcado (QA 05/11/2026): a regua D1-D6 de outra call dele em
    # no_show e encerrada aqui, senao segue cobrando quem acabou de marcar.
    # Transacao propria: falhar aqui nunca desfaz a call, e nunca e silencioso.
    try:
        from app.services.scheduler.remarcacao import cancelar_tentativas_por_call_nova

        if cancelar_tentativas_por_call_nova(db, lead.id, call.id):
            db.commit()
    except Exception as e:
        db.rollback()
        logger.exception("calls.criar.cancelar_regua_antiga_falhou call=%s erro=%s", call.id, e)

    # Lembretes no privado (22/10/2026): nascem junto, mesmo com o envio
    # desligado (ficam prontos). Transacao propria DEPOIS da call: falhar aqui
    # nunca desfaz a call (o backfill cria depois) e nunca e silencioso.
    _criar_lembretes_da_call(db, call)

    # Se o gestor apontou um grupo ja existente (link colado OU escolhido no
    # picker), adota esse grupo em vez de criar um novo. Caminho paralelo — a
    # maquinaria de macros e a mesma.
    link_existente = (payload.grupo_existente_link or "").strip()
    jid_existente = (payload.grupo_existente_jid or "").strip()
    if link_existente:
        background.add_task(adotar_grupo_existente, call.id, link_existente)
    elif jid_existente:
        background.add_task(
            adotar_grupo_por_jid, call.id, jid_existente, payload.grupo_existente_nome,
        )
    else:
        background.add_task(criar_grupo_para_call, call.id)

    return _serializar(db, call)


def _criar_lembretes_da_call(db: Session, call: Call) -> None:
    from app.services.lembrete_privado import servico as lembretes

    try:
        lembretes.criar_para_call(db, call)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.exception("calls.lembretes_privado.nao_criados call=%s erro=%s", call.id, e)
    db.refresh(call)


@router.post("/retroativa", response_model=CallOut, status_code=status.HTTP_201_CREATED)
def criar_retroativa(
    payload: CallRetroativaCreate,
    db: Session = Depends(get_db),
):
    """Registra uma call que JA aconteceu — so historico e metricas.

    Nasce DIRETO no estado final (call_realizada ou no_show) com
    origem_registro='retroativo'. Garantias de que NADA dispara:
    - zero BackgroundTask (nem grupo criado, nem adotado);
    - zero call_macro_selecionada / macro_agendada / tentativa_remarcacao;
    - detectar_no_shows filtra estados pre-call → nunca pega retroativa;
    - agente trata origem_registro='retroativo' como terminal (so alerta).

    Validacoes do POST normal que NAO se aplicam aqui (protegem a cadencia,
    que nao existe no retroativo): {link_call} nas macros do funil e
    mensagem_convite_template do funil.
    """
    if payload.data_hora.tzinfo is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="data_hora precisa ter fuso horario (ex: 2026-07-10T15:00:00-03:00)",
        )
    agora = datetime.now(timezone.utc)
    if payload.data_hora >= agora:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "data_hora precisa estar no passado — registro retroativo e pra "
                "call que ja aconteceu. Pra agendar call futura, use o cadastro normal."
            ),
        )

    closer = None
    if payload.closer_id is not None:
        closer = db.get(Closer, payload.closer_id)
        if not closer or closer.arquivado_em is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="closer_id invalido (nao encontrado ou arquivado)",
            )
        if closer.numero_whatsapp == payload.lead.numero_whatsapp:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="O closer e o lead nao podem ter o mesmo numero de WhatsApp.",
            )

    # Lead: reaproveita ou cria (mesmo bloco do POST normal)
    lead = db.scalar(
        select(Lead).where(Lead.numero_whatsapp == payload.lead.numero_whatsapp)
    )
    if lead and lead.arquivado_em is not None:
        lead.arquivado_em = None
    if not lead:
        lead = Lead(
            nome=payload.lead.nome.strip(),
            numero_whatsapp=payload.lead.numero_whatsapp,
            observacao=payload.observacao,
        )
        db.add(lead)
        try:
            db.flush()
        except IntegrityError as e:
            db.rollback()
            raise HTTPException(status_code=409, detail=f"Conflito ao criar lead: {e.orig}") from e
    elif payload.observacao and not lead.observacao:
        lead.observacao = payload.observacao

    if payload.resultado == "no_show":
        estado, tipo = "no_show", None
    else:
        estado = "call_realizada"
        tipo = "primeira" if payload.resultado == "realizada_primeira" else "remarcacao"

    call = Call(
        lead_id=lead.id,
        closer_id=closer.id if closer else None,
        data_hora=payload.data_hora,
        funil=payload.funil,
        funil_texto_livre=payload.funil_texto_livre,
        contexto=(payload.contexto or "").strip() or "registro retroativo (sem cadencia)",
        estado=estado,
        tipo_comparecimento=tipo,
        origem_registro="retroativo",
        # Carimbos best-effort: a transicao real aconteceu na epoca da call.
        realizada_em=payload.data_hora if estado == "call_realizada" else None,
        no_show_em=payload.data_hora if estado == "no_show" else None,
    )
    db.add(call)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"Conflito ao salvar call retroativa: {e.orig}") from e
    db.refresh(call)

    logger.info(
        "calls.retroativa_criada call=%s resultado=%s data=%s",
        call.id, payload.resultado, payload.data_hora.isoformat(),
    )
    return _serializar(db, call)


# =====================================================================
# Edicao de call agendada (2026-07-31)
#
# Regra: editar NAO e um UPDATE, e aplicar um plano conferido. O detalhe do
# porque esta em `services/call_edicao.py`. Aqui moram os portoes: quem pode
# ser editada, o que exige confirmacao explicita, e a transacao travada.
# =====================================================================

# Estados em que editar nao faz sentido (a call ja teve desfecho).
ESTADOS_NAO_EDITAVEIS = ("call_realizada", "cancelada")


def _rotulo_closer(db: Session, closer_id: uuid.UUID | None) -> str | None:
    if closer_id is None:
        return None
    c = db.get(Closer, closer_id)
    return c.nome if c else str(closer_id)


@dataclass
class _ContextoEdicao:
    futuro: CallProjetada
    lead_futuro: LeadProjetado
    selecao: list
    campos: list[MudancaCampo]
    avisos: list[Aviso]
    closer_id: uuid.UUID | None
    numero_lead: str
    nome_lead: str
    observacao: str | None
    nome_grupo: str | None


def _montar_contexto(
    db: Session, call: Call, payload, *, agora: datetime,
) -> _ContextoEdicao:
    """Resolve o estado FUTURO da call, valida e lista o que muda.

    Usado identico pela previa e pelo PATCH — o PATCH so o executa de novo com
    tudo travado, pra garantir que o mundo nao mudou no meio do caminho.
    """
    vindos = payload.model_fields_set
    lead = call.lead
    grupo = _carrega_grupo(db, call)

    nome_lead = lead.nome
    numero_lead = lead.numero_whatsapp
    if payload.lead is not None:
        if payload.lead.nome:
            nome_lead = payload.lead.nome.strip()
        if payload.lead.numero_whatsapp:
            numero_lead = payload.lead.numero_whatsapp

    data_hora = payload.data_hora if "data_hora" in vindos and payload.data_hora else call.data_hora
    funil = payload.funil if "funil" in vindos and payload.funil else call.funil
    funil_texto_livre = (
        payload.funil_texto_livre if "funil_texto_livre" in vindos else call.funil_texto_livre
    )
    contexto = (payload.contexto or "").strip() if "contexto" in vindos and payload.contexto else call.contexto
    link_call = (
        ((payload.link_call or "").strip() or None) if "link_call" in vindos else call.link_call
    )
    nome_grupo = (
        ((payload.nome_grupo or "").strip() or None) if "nome_grupo" in vindos else call.nome_grupo
    )
    closer_id = payload.closer_id if "closer_id" in vindos else call.closer_id
    observacao = payload.observacao if "observacao" in vindos else lead.observacao

    # CHECK ck_call_funil_texto_livre: mkt/outro exigem descricao. Barrar aqui
    # da erro leigo; deixar passar daria IntegrityError cru do Postgres.
    if funil in ("mkt", "outro") and not (funil_texto_livre or "").strip():
        raise PlanoInvalido(
            f"O funil '{funil}' precisa de uma descrição curta (o campo de texto livre)."
        )

    _traduzir(
        validar_campos_call,
        db,
        data_hora=data_hora,
        funil=funil,
        link_call=link_call,
        closer_id=closer_id,
        numero_lead=numero_lead,
        # A margem existe pra sobrar tempo de reprogramar as mensagens. Sem
        # mexer na data nao ha o que reprogramar: travar aqui impedia corrigir
        # o link de uma call que comeca em 8 minutos (16/11/2026).
        margem_minima=(
            MARGEM_MINIMA_CALL if data_hora != call.data_hora else timedelta(0)
        ),
        # Call antiga cadastrada sem closer nao pode ficar ineditavel por isso:
        # so exige closer na edicao se a call ja tinha um (trocar por outro
        # continua validado; tirar o closer de quem tinha continua barrado).
        exigir_closer=call.closer_id is not None,
        agora=agora,
    )

    # Numero novo que ja pertence a OUTRO lead: o UNIQUE do banco recusaria com
    # erro cru. Aqui vira 409 leigo antes de qualquer escrita.
    if numero_lead != lead.numero_whatsapp:
        dono = db.scalar(select(Lead).where(Lead.numero_whatsapp == numero_lead))
        if dono is not None and dono.id != lead.id:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"O número {numero_lead} já está cadastrado no lead '{dono.nome}'. "
                    "Use o cadastro desse lead ou escolha outro número."
                ),
            )

    # Selecao de macros
    if payload.macros_selecionadas is not None:
        # `ja_enviada_manual` NAO pode cair pro default False quando o cliente
        # nao mandou o campo: essa flag marca "eu ja mandei essa no celular", e
        # perde-la faz a mensagem ser agendada de novo pro grupo. Herda do que
        # esta salvo, e so aceita mudanca quando ela vem explicita no payload.
        manual_atual = {
            s.macro_catalogo_id: s.ja_enviada_manual
            for s in db.scalars(
                select(CallMacroSelecionada).where(CallMacroSelecionada.call_id == call.id)
            ).all()
        }
        for item in payload.macros_selecionadas:
            if "ja_enviada_manual" not in item.model_fields_set:
                item.ja_enviada_manual = manual_atual.get(item.macro_catalogo_id, False)
        selecao = _traduzir(
            resolver_e_validar_selecao,
            db, funil, data_hora, payload.macros_selecionadas,
            auto_se_vazio=False, regra_pela_distancia=False,
        )
    else:
        if funil != call.funil:
            raise PlanoInvalido(
                "Trocar o funil muda o catálogo de mensagens, então você precisa "
                "escolher quais macros do funil novo entram nesta call."
            )
        selecao = selecao_a_partir_do_banco(
            db, call.id, data_hora, data_hora_atual=call.data_hora,
        )

    # O que mudou, em portugues
    campos: list[MudancaCampo] = []

    def _reg(campo: str, antes, depois):
        if antes != depois:
            campos.append(MudancaCampo(
                campo=campo, rotulo=ROTULOS_CAMPO.get(campo, campo),
                antes=None if antes is None else str(antes),
                depois=None if depois is None else str(depois),
            ))

    _reg("lead_nome", lead.nome, nome_lead)
    _reg("lead_numero", lead.numero_whatsapp, numero_lead)
    if closer_id != call.closer_id:
        campos.append(MudancaCampo(
            campo="closer_id", rotulo=ROTULOS_CAMPO["closer_id"],
            antes=_rotulo_closer(db, call.closer_id),
            depois=_rotulo_closer(db, closer_id),
        ))
    if data_hora != call.data_hora:
        campos.append(MudancaCampo(
            campo="data_hora", rotulo=ROTULOS_CAMPO["data_hora"],
            antes=call.data_hora.astimezone().strftime("%d/%m/%Y às %Hh%M"),
            depois=data_hora.astimezone().strftime("%d/%m/%Y às %Hh%M"),
        ))
    _reg("funil", call.funil, funil)
    _reg("funil_texto_livre", call.funil_texto_livre, funil_texto_livre)
    _reg("contexto", call.contexto, contexto)
    _reg("link_call", call.link_call, link_call)
    _reg("nome_grupo", call.nome_grupo, nome_grupo)
    _reg("observacao", lead.observacao, observacao)

    # Avisos. Os que EXIGEM confirmacao sao so os que tem consequencia fora do
    # Nous (mexem em outra call, ou deixam o WhatsApp fora de sincronia com o
    # que a tela mostra). Os demais sao informativos de proposito: aviso que
    # pede clique em toda edicao vira ruido e treina a pessoa a confirmar sem
    # ler, que e exatamente o contrario do que esta feature existe pra evitar.
    avisos: list[Aviso] = []
    outras = db.scalar(
        select(func.count(Call.id)).where(Call.lead_id == lead.id, Call.id != call.id)
    ) or 0
    if outras and (nome_lead != lead.nome or numero_lead != lead.numero_whatsapp):
        avisos.append(Aviso(
            codigo="lead_compartilhado",
            mensagem=(
                f"Esse lead está em mais {outras} call(s). Mudar o nome ou o número "
                "muda pra todas elas, não só pra esta."
            ),
        ))
    if numero_lead != lead.numero_whatsapp and grupo is not None:
        avisos.append(Aviso(
            codigo="numero_alterado_com_grupo",
            mensagem=(
                "O grupo do WhatsApp já existe com o número antigo. Trocar o número "
                "aqui NÃO tira ninguém do grupo nem coloca o novo: depois de salvar, "
                "use o botão 'Refazer entrada' pra convidar o número novo."
            ),
        ))
    if closer_id != call.closer_id and grupo is not None:
        avisos.append(Aviso(
            codigo="closer_alterado_com_grupo",
            mensagem=(
                "O closer antigo continua dentro do grupo do WhatsApp e o novo não "
                "entra sozinho. Ajuste os participantes na mão pelo celular."
            ),
        ))
    if funil != call.funil:
        avisos.append(Aviso(
            codigo="funil_alterado",
            mensagem=(
                "Trocar o funil troca o catálogo de mensagens desta call. As mensagens "
                "que já saíram continuam no histórico como estão."
            ),
        ))
    if nome_grupo != call.nome_grupo and grupo is not None:
        avisos.append(Aviso(
            codigo="nome_grupo_sem_efeito",
            mensagem=(
                "O grupo já foi criado no WhatsApp, então mudar o nome aqui NÃO "
                "renomeia o grupo no celular. Vale só pro registro no Nous."
            ),
            exige_confirmacao=False,
        ))
    # Mensagem avulsa vive numa tabela vizinha, com horario ABSOLUTO e texto
    # livre, e o dispatcher dela NAO tem obsolescencia por horario da call. Se
    # a data mudou, ela continua marcada pro horario velho: e a mesma classe de
    # bug que originou esta feature, entao aqui ela aparece na cara, exigindo
    # confirmacao (reprogramar avulsa continua sendo pela mnemosine).
    if data_hora != call.data_hora:
        avulsas = list(db.scalars(
            select(MensagemAvulsa).where(
                MensagemAvulsa.call_id == call.id,
                MensagemAvulsa.estado == "pendente",
            ).order_by(MensagemAvulsa.previsto_para)
        ).all())
        if avulsas:
            quando = ", ".join(
                a.previsto_para.astimezone().strftime("%d/%m às %Hh%M") for a in avulsas[:3]
            )
            avisos.append(Aviso(
                codigo="avulsa_no_horario_antigo",
                mensagem=(
                    f"Esta call tem {len(avulsas)} mensagem(ns) avulsa(s) marcada(s) pra {quando}. "
                    "Elas NÃO acompanham a data nova: continuam marcadas pro horário antigo. "
                    "Se não quiser mais, cancele cada uma antes de mudar a data."
                ),
            ))

    if data_hora != call.data_hora and call.estado == "confirmada":
        avisos.append(Aviso(
            codigo="confirmacao_desfeita",
            mensagem=(
                "O lead tinha confirmado a data antiga. Ao salvar, a call volta pra "
                "'aguardando confirmação' e o alerta de 1h antes vale pra data nova."
            ),
            exige_confirmacao=False,
        ))
    if data_hora != call.data_hora:
        from app.models.lembrete_privado import LembretePrivado

        ja_sairam = set(db.scalars(
            select(LembretePrivado.tipo).where(
                LembretePrivado.call_id == call.id,
                LembretePrivado.tipo.in_(("vespera", "dia")),
                LembretePrivado.estado == "enviado",
            )
        ).all())
        if "vespera" in ja_sairam:
            avisos.append(Aviso(
                codigo="lembrete_vespera_ja_saiu",
                mensagem=(
                    "O lembrete da véspera já foi mandado no privado do lead com a data "
                    "antiga. Avise o lead da mudança: o Nous não reenvia esse lembrete."
                ),
            ))
        if "dia" in ja_sairam:
            avisos.append(Aviso(
                codigo="lembrete_dia_ja_saiu",
                mensagem=(
                    "O lembrete do dia da call já foi mandado no privado do lead com o "
                    "horário antigo. Avise o lead da mudança: o Nous não reenvia esse lembrete."
                ),
            ))
        # Lead fora do grupo ha mais de 24h + call nova a 24h ou menos: o
        # vigia da entrada cancela a cadencia inteira no ciclo seguinte
        # (`deve_cancelar_macros`). Sem este aviso a edicao "salvava" e 30s
        # depois as mensagens sumiam.
        if grupo is not None and grupo.entrou_em is None:
            from app.services.group_membership import deve_cancelar_macros

            if deve_cancelar_macros(grupo.created_at, data_hora, agora):
                avisos.append(Aviso(
                    codigo="lead_fora_do_grupo_call_proxima",
                    mensagem=(
                        "O lead está há mais de 24h sem entrar no grupo e a data nova fica "
                        "a menos de 24h. Nessa situação o Nous cancela as mensagens desta "
                        "call sozinho (não manda nada pra grupo vazio). Elas só voltam se "
                        "você remarcar pra mais longe ou se o lead entrar no grupo antes."
                    ),
                ))
    if call.envios_pausados_em is not None:
        avisos.append(Aviso(
            codigo="envios_pausados",
            mensagem=(
                "Os envios desta call estão PAUSADOS. Enquanto estiverem pausados, "
                "nenhuma mensagem sai, nem as reprogramadas agora. Dá pra religar "
                "junto com esta edição."
            ),
            exige_confirmacao=False,
        ))
    if grupo is not None and grupo.entrou_em is None:
        avisos.append(Aviso(
            codigo="lead_ainda_nao_entrou",
            mensagem=(
                "O lead ainda não entrou no grupo. Quando ele entrar, o Nous "
                "reorganiza os horários das mensagens automaticamente, então os "
                "horários que você escolher agora podem mudar."
            ),
            exige_confirmacao=False,
        ))

    return _ContextoEdicao(
        futuro=CallProjetada(
            data_hora=data_hora, funil=funil, funil_texto_livre=funil_texto_livre,
            contexto=contexto, link_call=link_call,
        ),
        lead_futuro=LeadProjetado(nome=nome_lead),
        selecao=selecao, campos=campos, avisos=avisos,
        closer_id=closer_id, numero_lead=numero_lead, nome_lead=nome_lead,
        observacao=observacao, nome_grupo=nome_grupo,
    )


def _checar_elegibilidade(call: Call) -> None:
    """Portoes de quem pode ser editada. Fora daqui, nada e escrito."""
    if call.origem_registro == "retroativo":
        raise HTTPException(
            status_code=422,
            detail=(
                "Essa call foi cadastrada como registro retroativo (uma reunião que "
                "já aconteceu). Ela não tem cadência pra reprogramar."
            ),
        )
    if call.estado in ESTADOS_NAO_EDITAVEIS:
        raise HTTPException(
            status_code=422,
            detail=f"Essa call já está encerrada ('{call.estado}'). Não dá pra editar.",
        )
    if call.estado == "no_show":
        raise HTTPException(
            status_code=422,
            detail=(
                "Essa call já virou 'não compareceu' e a cadência de remarcação "
                "assumiu. Reagendar uma call nesse estado exige cancelar as "
                "cobranças armadas, o que ainda não está disponível aqui."
            ),
        )
    if call.estado == "grupo_criando":
        raise HTTPException(
            status_code=409,
            detail=(
                "O grupo desta call está sendo criado agora no WhatsApp. "
                "Espere alguns segundos e tente de novo."
            ),
        )


def _plano_para_out(plano) -> dict:
    return {
        "pode_salvar": plano.pode_salvar,
        "tem_efeito": plano.tem_efeito,
        "resumo": plano.resumo,
        "bloqueios": plano.bloqueios,
        "avisos": [
            {"codigo": a.codigo, "mensagem": a.mensagem, "exige_confirmacao": a.exige_confirmacao}
            for a in plano.avisos
        ],
        "campos": [
            {"campo": c.campo, "rotulo": c.rotulo, "antes": c.antes, "depois": c.depois}
            for c in plano.campos
        ],
        "macros": [
            {
                "macro_catalogo_id": i.macro_catalogo_id,
                "macro_agendada_id": i.macro_agendada_id,
                "titulo": i.titulo, "fase": i.fase, "posicao": i.posicao,
                "estado_atual": i.estado_atual, "acao": i.acao,
                "horario_antes": i.horario_antes, "horario_depois": i.horario_depois,
                "texto_antes": i.texto_antes, "texto_depois": i.texto_depois,
                "motivo": i.motivo,
            }
            for i in plano.macros
        ],
        "plano_token": plano.plano_token,
    }


@router.post("/{call_id}/edicao/preview", response_model=PlanoEdicaoOut)
def previa_edicao(
    call_id: uuid.UUID,
    payload: CallEdit,
    db: Session = Depends(get_db),
):
    """Mostra o que VAI acontecer se essa edicao for salva. Nao escreve nada.

    Devolve, macro a macro: o que ja saiu (e nao muda), o que vai ser
    reprogramado, o que vai ser reescrito, o que nasce e o que e cancelado.
    O `plano_token` da resposta e obrigatorio no PATCH: e ele que garante que o
    que foi salvo e exatamente o que foi lido.
    """
    call = db.scalar(
        select(Call).options(joinedload(Call.lead)).where(Call.id == call_id)
    )
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")
    _checar_elegibilidade(call)

    agora = datetime.now(timezone.utc)
    ctx = _traduzir(_montar_contexto, db, call, payload, agora=agora)
    plano = montar_plano(
        db, call, call.lead,
        futuro=ctx.futuro, lead_futuro=ctx.lead_futuro,
        selecao_desejada=ctx.selecao, campos_alterados=ctx.campos,
        avisos=ctx.avisos, agora=agora,
    )
    # A previa nao pode deixar transacao aberta segurando linha nenhuma.
    db.rollback()
    return _plano_para_out(plano)


@router.patch("/{call_id}", response_model=CallEditResultado)
def editar_call(
    call_id: uuid.UUID,
    payload: CallEditAplicar,
    db: Session = Depends(get_db),
):
    """Aplica uma edicao ja conferida na previa. Transacao unica, tudo travado.

    Sequencia (a ordem importa):
      1. lock_timeout curto: se o dispatcher estiver enviando uma macro desta
         call agora, falha rapido com 409 em vez de pendurar a tela.
      2. trava a call e TODAS as macros dela. O dispatcher usa SKIP LOCKED,
         entao a partir daqui ele pula esta call inteira e nunca fica preso.
      3. portoes de elegibilidade.
      4. remonta o plano do zero, com tudo travado, e confere o token: se o
         mundo mudou (uma macro saiu) ou o payload nao e o mesmo da previa,
         devolve 409 e pede pra conferir de novo.
      5. aplica, grava a trilha na MESMA transacao e so entao commita.

    Nenhuma BackgroundTask, nenhuma chamada ao WhatsApp. Nada sai daqui.
    """
    try:
        db.execute(text("SET LOCAL lock_timeout = '5s'"))
        # key_share=True emite FOR NO KEY UPDATE. FOR UPDATE puro seria um tiro
        # no pe: o dispatcher, ao registrar o envio, faz INSERT em `mensagem`
        # (FK -> call), e todo INSERT com FK pega FOR KEY SHARE na linha pai.
        # FOR UPDATE conflita com FOR KEY SHARE; com o lock das macros tomado
        # em ordem inversa pelos dois lados, isso vira DEADLOCK. A edicao nunca
        # mexe em call.id, entao FOR NO KEY UPDATE serializa o que precisa
        # (os outros escritores da call) sem brigar com o registro do envio.
        call = db.get(Call, call_id, with_for_update={"of": Call, "key_share": True})
        if not call:
            db.rollback()
            raise HTTPException(status_code=404, detail="Call nao encontrada")
        # ORDER BY id evita deadlock com qualquer outro caminho que trave macros.
        db.execute(
            select(MacroAgendada.id)
            .where(MacroAgendada.call_id == call_id)
            .order_by(MacroAgendada.id)
            .with_for_update()
        )
    except OperationalError as e:
        db.rollback()
        logger.warning("calls.editar.lock_timeout call=%s erro=%s", call_id, e)
        raise HTTPException(
            status_code=409,
            detail=(
                "O robô está enviando uma mensagem desta call agora. "
                "Espere alguns segundos e tente de novo."
            ),
        ) from e

    _checar_elegibilidade(call)

    agora = datetime.now(timezone.utc)
    lead = call.lead
    try:
        ctx = _traduzir(_montar_contexto, db, call, payload, agora=agora)
        plano = montar_plano(
            db, call, lead,
            futuro=ctx.futuro, lead_futuro=ctx.lead_futuro,
            selecao_desejada=ctx.selecao, campos_alterados=ctx.campos,
            avisos=ctx.avisos, agora=agora,
        )
    except HTTPException:
        db.rollback()
        raise

    # Bloqueio ANTES do token: um horario que cruzou a margem de 5 min entre
    # conferir e confirmar muda o token, e a pessoa lia "a programacao mudou"
    # em vez do motivo de verdade.
    if plano.bloqueios:
        db.rollback()
        raise HTTPException(status_code=422, detail=" ".join(plano.bloqueios))
    if plano.plano_token != payload.plano_token:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail=(
                "A programação desta call mudou enquanto você conferia (ou o que "
                "você mandou salvar não é o mesmo que apareceu no resumo). "
                "Abra o resumo de novo pra ver como está agora."
            ),
        )

    faltando = [
        a.codigo for a in plano.avisos
        if a.exige_confirmacao and a.codigo not in payload.avisos_confirmados
    ]
    if faltando:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail=(
                "Tem aviso importante que ainda não foi confirmado: "
                + ", ".join(faltando)
            ),
        )

    vai_retomar = payload.retomar_envios and call.envios_pausados_em is not None
    if not plano.tem_efeito and not vai_retomar:
        db.rollback()
        raise HTTPException(
            status_code=422, detail="Nada mudou: não há o que salvar.",
        )

    data_hora_antiga = call.data_hora
    try:
        # 1) lead (registro compartilhado por numero)
        lead.nome = ctx.nome_lead
        lead.numero_whatsapp = ctx.numero_lead
        lead.observacao = ctx.observacao

        # 2) call
        # Confirmacao era pra data antiga (QA 05/11/2026): volta pro estado
        # de cadencia, senao a call fica 'confirmada' na data nova e o alerta
        # de 1h antes nunca nasce.
        if ctx.futuro.data_hora != data_hora_antiga and call.estado == "confirmada":
            call.estado = "grupo_criado" if _carrega_grupo(db, call) is not None else "cadastrada"
        call.data_hora = ctx.futuro.data_hora
        call.funil = ctx.futuro.funil
        call.funil_texto_livre = ctx.futuro.funil_texto_livre
        call.contexto = ctx.futuro.contexto
        call.link_call = ctx.futuro.link_call
        call.nome_grupo = ctx.nome_grupo
        call.closer_id = ctx.closer_id
        # Religar os envios junto com a edicao, quando o humano escolheu isso
        # no resumo. Caso real (09/11/2026): call pausada, data editada, pausa
        # esquecida: as 6 mensagens reprogramadas nunca sairam.
        if vai_retomar:
            call.envios_pausados_em = None

        # 3) selecao + fila de disparo, por reconciliacao
        aplicado = aplicar_plano(
            db, call, plano=plano, selecao_desejada=ctx.selecao,
            futuro=ctx.futuro, lead_futuro=ctx.lead_futuro,
        )

        # 4) trilha, na MESMA transacao: auditoria falhou, edicao falhou
        db.add(CallEdicao(
            call_id=call.id,
            origem=payload.origem,
            motivo=(payload.motivo or "").strip() or None,
            resumo=plano.resumo + (" Envios religados junto." if vai_retomar else ""),
            campos={
                c.campo: {"antes": c.antes, "depois": c.depois} for c in plano.campos
            },
            plano=plano_para_json(plano),
        ))

        # 4.5) lembretes no privado: a data mudou, refaz o que ainda nao saiu
        # (na MESMA transacao: edicao falhou, lembrete nao mudou)
        if data_hora_antiga != call.data_hora:
            from app.services.lembrete_privado import servico as lembretes

            lembretes.refazer_para_call(db, call, agora)

        # 5) alerta de 1h antes: o do horario ANTIGO nao vale mais. Resolver aqui
        # e o que faz o pre_call_check criar o alerta do horario novo.
        if data_hora_antiga != call.data_hora:
            from app.models.alerta_humano import AlertaHumano
            db.execute(
                update(AlertaHumano)
                .where(
                    AlertaHumano.call_id == call.id,
                    AlertaHumano.tipo == "pre_call_sem_confirmacao",
                    AlertaHumano.resolvido_em.is_(None),
                )
                .values(resolvido_em=agora)
            )

        db.commit()
    except IntegrityError as e:
        db.rollback()
        logger.exception("calls.editar.integridade call=%s erro=%s", call_id, e)
        raise HTTPException(
            status_code=409,
            detail=f"Conflito ao salvar a edição (nada foi alterado): {e.orig}",
        ) from e
    except Exception as e:
        db.rollback()
        logger.exception("calls.editar.falha call=%s erro=%s", call_id, e)
        raise HTTPException(
            status_code=500,
            detail=f"Não consegui salvar a edição (nada foi alterado): {type(e).__name__}",
        ) from e

    logger.info(
        "calls.editada call=%s campos=%s aplicado=%s",
        call_id, [c.campo for c in plano.campos], aplicado,
    )

    db.expire_all()
    call = db.scalar(
        select(Call).options(joinedload(Call.lead)).where(Call.id == call_id)
    )
    return {
        "call": _serializar(db, call),
        "plano": _plano_para_out(plano),
        "aplicado": aplicado,
    }


@router.get("/{call_id}/edicoes", response_model=list[CallEdicaoOut])
def listar_edicoes(call_id: uuid.UUID, db: Session = Depends(get_db)):
    """Historico de edicoes desta call, da mais nova pra mais antiga."""
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")
    return list(
        db.scalars(
            select(CallEdicao)
            .where(CallEdicao.call_id == call_id)
            .order_by(CallEdicao.created_at.desc())
        ).all()
    )


@router.post("/{call_id}/criar-grupo", response_model=CallOut)
def acionar_criar_grupo(call_id: uuid.UUID, db: Session = Depends(get_db)):
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")

    criar_grupo_para_call(call_id, db=db)
    db.expire_all()
    call = db.scalar(
        select(Call).options(joinedload(Call.lead)).where(Call.id == call_id)
    )
    return _serializar(db, call)


@router.post("/{call_id}/conectar-grupo", response_model=CallOut)
def acionar_conectar_grupo(
    call_id: uuid.UUID,
    payload: ConectarGrupoInput,
    db: Session = Depends(get_db),
):
    """Adota um grupo ja existente: o chip gerencia as macros a partir daqui.

    Dois caminhos (o schema garante exatamente um): `link` de convite colado,
    ou `group_jid` escolhido no picker da lista de grupos do chip.

    Sincrono de proposito — o gestor age e ve o resultado na hora (sucesso ou
    erro leigo). A maquinaria de entrada/macros e a mesma do fluxo automatico.
    """
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")

    if payload.group_jid:
        resultado = adotar_grupo_por_jid(call_id, payload.group_jid, payload.nome, db=db)
    else:
        resultado = adotar_grupo_existente(call_id, payload.link, db=db)
    if not resultado["ok"]:
        raise HTTPException(status_code=422, detail=resultado["erro"])

    db.expire_all()
    call = db.scalar(
        select(Call).options(joinedload(Call.lead)).where(Call.id == call_id)
    )
    return _serializar(db, call)


def _serializar_macro_agendada(m: MacroAgendada) -> dict:
    return {
        "id": m.id,
        "macro_catalogo_id": m.macro_catalogo_id,
        "titulo": m.macro.titulo if m.macro else "?",
        "fase": m.macro.fase if m.macro else "?",
        "texto_renderizado": m.texto_renderizado,
        "previsto_para": m.previsto_para,
        "estado": m.estado,
        "enviado_em": m.enviado_em,
        "tentativas_envio": m.tentativas_envio,
        "erro_ultimo_envio": m.erro_ultimo_envio,
        "corte_automatico": corte_automatico(m),
    }


@router.get("/{call_id}/macros-agendadas", response_model=list[MacroAgendadaOut])
def listar_macros_agendadas(call_id: uuid.UUID, db: Session = Depends(get_db)):
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")
    rows = list(
        db.scalars(
            select(MacroAgendada)
            .where(MacroAgendada.call_id == call_id)
            .order_by(MacroAgendada.previsto_para.asc())
        ).all()
    )
    return [_serializar_macro_agendada(m) for m in rows]


@router.post("/{call_id}/gerar-macros", response_model=RelatorioGeracaoOut)
def gerar_macros(
    call_id: uuid.UUID,
    reset_pendentes: bool = Query(
        default=False,
        description="Apaga macros pendentes antes de regerar (mantem enviadas/falhou intactas)",
    ),
    db: Session = Depends(get_db),
):
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")
    rel = gerar_macros_agendadas(call_id, db=db, reset_pendentes=reset_pendentes)
    return {
        "call_id": rel.call_id,
        "geradas": len(rel.geradas),
        "puladas": [
            {"macro_catalogo_id": p.macro_catalogo_id, "titulo": p.titulo, "motivo": p.motivo}
            for p in rel.puladas
        ],
        "ja_existiam": rel.ja_existiam,
        "erro": rel.erro,
    }


@router.patch("/{call_id}/macros-agendadas/{macro_agendada_id}", response_model=MacroAgendadaOut)
def editar_macro_agendada(
    call_id: uuid.UUID,
    macro_agendada_id: uuid.UUID,
    payload: MacroAgendadaPatch,
    db: Session = Depends(get_db),
):
    """Edita horario e/ou TEXTO de uma macro_agendada. So permite se estado=pendente.

    Endurecido em 2026-07-31 (3 defeitos reais):
      1. lia SEM lock, entao o dispatcher podia enviar a macro no mesmo instante
         e o horario novo era gravado numa linha ja 'enviada';
      2. aceitava horario no PASSADO, e o dispatcher disparava no tick seguinte
         (ate 30s depois) sem ninguem entender por que a mensagem saiu na hora;
      3. escrevia SO em macro_agendada, nunca em call_macro_selecionada, entao o
         ajuste evaporava na primeira regeracao de macros.

    Edicao de texto (2026-08-12): adapta UMA call sem tocar no catalogo do funil.
    Nasceu de uma call presencial dentro de um funil online — o endereco do
    escritorio nao podia vazar pros proximos leads. `texto_renderizado` e a copia
    por call (o catalogo segue intacto), entao a edicao morre no escopo da call.
    `call_macro_selecionada` nao guarda texto; desde 05/11/2026 a REGERACAO
    (`gerar-macros?reset_pendentes=true`) preserva o texto editado enquanto o
    catalogo estiver na mesma versao, e a edicao da call re-renderiza com
    previa (texto_antes/texto_depois). Trocar o nome do lead troca so o nome
    dentro do texto editado.
    """
    # Lock de linha: mesmo padrao do cancelar e do enviar-agora. Serializa com o
    # dispatcher — ou a edicao vence, ou o envio vence e aqui sai 422 honesto.
    m = db.get(MacroAgendada, macro_agendada_id, with_for_update={"of": MacroAgendada})
    if not m or m.call_id != call_id:
        db.rollback()
        raise HTTPException(status_code=404, detail="macro_agendada nao encontrada nesta call")
    if m.estado != "pendente":
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail=f"Nao da pra editar macro em estado '{m.estado}' — so 'pendente'",
        )
    if payload.previsto_para is None and payload.texto_renderizado is None:
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail="Nada pra editar: mande previsto_para e/ou texto_renderizado.",
        )

    call = db.get(Call, call_id)

    # ── texto (opcional) ────────────────────────────────────────────────
    if payload.texto_renderizado is not None:
        texto = payload.texto_renderizado.strip()
        if not texto:
            db.rollback()
            raise HTTPException(status_code=422, detail="texto_renderizado vazio.")
        # Placeholder nao renderizado sairia CRU pro lead ("Ola {nome_lead}").
        # O texto aqui ja vem pronto: nada de chaves sobrando.
        sobrou = re.findall(r"\{[a-z_]+\}", texto)
        if sobrou:
            db.rollback()
            raise HTTPException(
                status_code=422,
                detail=(
                    f"O texto tem placeholder nao preenchido: {', '.join(sorted(set(sobrou)))}. "
                    "Aqui o texto ja vai pronto pro lead, entao troque pelo valor real."
                ),
            )
        m.texto_renderizado = texto

    # ── horario (opcional) ──────────────────────────────────────────────
    if payload.previsto_para is not None:
        if payload.previsto_para.tzinfo is None:
            db.rollback()
            raise HTTPException(status_code=422, detail="previsto_para precisa ter timezone")

        novo = payload.previsto_para
        if novo <= datetime.now(timezone.utc) + MARGEM_MINIMA_MACRO:
            db.rollback()
            minutos = int(MARGEM_MINIMA_MACRO.total_seconds() // 60)
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Esse horario esta muito perto de agora. Deixe pelo menos {minutos} "
                    "minutos de folga, senao a mensagem sai quase imediatamente."
                ),
            )
        if call is not None and call.data_hora is not None and novo > call.data_hora:
            db.rollback()
            raise HTTPException(
                status_code=422,
                detail=(
                    "Esse horario e DEPOIS da call. A mensagem seria descartada por "
                    "obsolescencia e nunca chegaria no lead."
                ),
            )

        m.previsto_para = novo
        # Espelha na selecao: sem isso o ajuste some na proxima regeracao de macros.
        sel = db.scalar(
            select(CallMacroSelecionada).where(
                CallMacroSelecionada.call_id == call_id,
                CallMacroSelecionada.macro_catalogo_id == m.macro_catalogo_id,
            )
        )
        if sel is not None:
            sel.previsto_para_estimado = novo
            sel.offset_minutos = calcular_offset_minutos(call.data_hora if call else None, novo)
    db.commit()
    db.refresh(m)
    return _serializar_macro_agendada(m)


@router.patch(
    "/{call_id}/macros-agendadas/{macro_agendada_id}/cancelar",
    response_model=MacroAgendadaOut,
)
def cancelar_macro_agendada(
    call_id: uuid.UUID,
    macro_agendada_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    """Cancela UMA macro pendente (o gestor decidiu que ela nao deve sair).

    So estado='pendente' pode ser cancelado — enviada/falhou/descartada sao
    historico, e cancelar de novo e no-op honesto via 422. Se o dispatcher
    pegar a macro no mesmo instante, o lock de linha do Postgres serializa:
    ou o cancelamento vence (macro nunca sai), ou o envio vence (o guard aqui
    devolve 422 e a UI mostra o estado real). Sem janela de reenvio.
    """
    m = db.get(MacroAgendada, macro_agendada_id, with_for_update={"of": MacroAgendada})
    if not m or m.call_id != call_id:
        db.rollback()
        raise HTTPException(status_code=404, detail="macro_agendada nao encontrada nesta call")
    if m.estado != "pendente":
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail=f"Nao da pra cancelar macro em estado '{m.estado}' — so 'pendente'",
        )
    m.estado = "cancelada"
    m.motivo_descarte = "cancelada_manualmente_pelo_gestor"
    db.commit()
    db.refresh(m)
    logger.info("calls.macro_cancelada call=%s macro_agendada=%s", call_id, macro_agendada_id)
    return _serializar_macro_agendada(m)


# Mensagens leigas pros motivos de "skip" do dispatcher (quando o envio manual
# nao acontece). O envio em si tem risco financeiro, entao o motivo precisa ser claro.
_MOTIVO_SKIP_ENVIO = {
    "skip_aguardando_entrada": "O lead ainda não entrou no grupo. A macro só sai depois que ele entra.",
    "skip_pausada": "Os envios desta call estão pausados. Retome os envios antes de disparar.",
    "skip_call_encerrada": "Esta call está encerrada (realizada ou cancelada). Não dá pra disparar macro.",
    "skip_sem_grupo": "O grupo desta call ainda não foi criado/conectado.",
    # QA 05/11/2026: antes caia no 502 "erro desconhecido" e a macro sumia da fila.
    "skip_obsoleta": (
        "A call já passou (ou virou 'não compareceu'), então essa macro foi descartada "
        "e não vai mais sair. Se precisar mandar algo, use uma mensagem avulsa."
    ),
}


@router.post(
    "/{call_id}/macros-agendadas/{macro_agendada_id}/enviar-agora",
    response_model=MacroAgendadaOut,
)
def enviar_macro_agora(
    call_id: uuid.UUID,
    macro_agendada_id: uuid.UUID,
    db: Session = Depends(get_db),
):
    """Força o envio de UMA macro agora, ignorando o horário agendado.

    Reusa o mesmo motor do dispatcher (`_processar_uma`), então respeita as MESMAS
    travas de segurança: call pausada, call encerrada, grupo inexistente e o gate
    de entrada (não envia se o lead não entrou no grupo). Só age sobre macros
    'pendente' ou 'falhou' — nunca reenvia uma já enviada.
    """
    from app.services.scheduler.dispatcher import _processar_uma
    from app.services.whatsapp import EvolutionClient

    # Lock de linha: serializa com o botao "Cancelar" (mesmo padrao de la).
    # Ou o cancel vence (aqui ve 'cancelada' e devolve 422), ou o envio vence
    # (o cancel devolve 422 com o estado real). Sem janela de corrida.
    m = db.get(MacroAgendada, macro_agendada_id, with_for_update={"of": MacroAgendada})
    if not m or m.call_id != call_id:
        db.rollback()
        raise HTTPException(status_code=404, detail="macro_agendada nao encontrada nesta call")
    if m.estado not in ("pendente", "falhou"):
        db.rollback()
        raise HTTPException(
            status_code=422,
            detail=f"Essa macro está '{m.estado}' — só dá pra enviar manualmente macro pendente ou que falhou.",
        )

    # Macro que ja falhou 3x: o envio manual e uma tentativa NOVA, nao a 4a.
    # Sem zerar, cada clique reentrava em "falha definitiva" e criava outro
    # alerta + notificacao (QA 05/11/2026).
    if m.estado == "falhou":
        m.estado = "pendente"
        m.tentativas_envio = 0
        m.erro_ultimo_envio = None
        db.flush()

    outcome = _processar_uma(db, EvolutionClient(), m)
    db.refresh(m)

    if outcome == "enviada":
        logger.info("calls.enviar_macro_agora.ok call=%s macro=%s", call_id, m.id)
        return _serializar_macro_agendada(m)
    if outcome in _MOTIVO_SKIP_ENVIO:
        raise HTTPException(status_code=422, detail=_MOTIVO_SKIP_ENVIO[outcome])
    # "falhou" (erro tecnico no envio) ou qualquer outro
    raise HTTPException(
        status_code=502,
        detail=f"Não consegui enviar a macro: {m.erro_ultimo_envio or 'erro desconhecido'}",
    )


@router.delete("/{call_id}", status_code=status.HTTP_204_NO_CONTENT)
def excluir(call_id: uuid.UUID, db: Session = Depends(get_db)):
    """Exclui a call e TODOS os filhos (cascata manual — todas as FKs sao RESTRICT).

    8 tabelas referenciam call.id. Destas, 4 tambem referenciam mensagem.id
    (alerta_humano, lembrete_convite, macro_agendada, tentativa_remarcacao), entao
    PRECISAM ser apagadas ANTES de mensagem. Ordem:
      1. call_edicao           (-> call)          [migration 024]
      2. tentativa_remarcacao  (-> call, mensagem)
      3. lembrete_convite      (-> call, mensagem)
      4. alerta_humano         (-> call, mensagem)
      5. macro_agendada        (-> call, mensagem)
      6. call_macro_selecionada(-> call)
      7. mensagem              (agora sem ninguem apontando)
      8. grupo_whatsapp        (-> call)
      9. call
    Lead permanece (pode ter outras calls). Tudo numa transacao: se algo falhar,
    faz rollback e devolve erro claro (nada fica pela metade).

    Em producao isso idealmente vira 'cancelar' (estado=cancelada) — historico e
    sagrado. Mantido DELETE real porque o gestor precisa limpar calls de teste.
    """
    from sqlalchemy import delete
    from app.models.alerta_humano import AlertaHumano
    from app.models.call_edicao import CallEdicao
    from app.models.lembrete_convite import LembreteConvite

    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")

    # lembrete_privado (migration 031): lembrete que saiu e historico (409);
    # os que nao sairam vao junto com a call.
    from app.services.lembrete_privado import servico as lembretes

    try:
        lembretes.garantir_call_sem_lembrete_enviado(db, call_id)
    except lembretes.ConflitoLembrete as e:
        raise HTTPException(status_code=409, detail=e.motivo) from e

    try:
        # call_edicao (migration 024) tambem aponta pra call com FK RESTRICT:
        # sem esta linha, apagar uma call que ja foi editada quebra com
        # ForeignKeyViolation e a exclusao para de funcionar.
        db.execute(delete(CallEdicao).where(CallEdicao.call_id == call_id))
        # antes de mensagem (lembrete_privado.mensagem_id e FK RESTRICT)
        lembretes.apagar_da_call(db, call_id)
        db.execute(delete(TentativaRemarcacao).where(TentativaRemarcacao.call_id == call_id))
        db.execute(delete(LembreteConvite).where(LembreteConvite.call_id == call_id))
        db.execute(delete(AlertaHumano).where(AlertaHumano.call_id == call_id))
        db.execute(delete(MacroAgendada).where(MacroAgendada.call_id == call_id))
        db.execute(delete(CallMacroSelecionada).where(CallMacroSelecionada.call_id == call_id))
        # antes de mensagem (mensagem_avulsa.mensagem_id e FK RESTRICT): sem
        # esta linha, excluir call com mensagem avulsa sempre dava erro.
        db.execute(delete(MensagemAvulsa).where(MensagemAvulsa.call_id == call_id))
        db.execute(delete(Mensagem).where(Mensagem.call_id == call_id))
        db.execute(delete(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call_id))
        db.delete(call)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.exception("calls.excluir.falha call=%s erro=%s", call_id, e)
        raise HTTPException(
            status_code=500,
            detail=f"Nao consegui excluir a call (nada foi apagado): {type(e).__name__}",
        ) from e
    return None


# =====================================================================
# UI da Fatia 6b.5 — marcar realizada, mensagens, cadencia de remarcacao
# =====================================================================


# Estados pre-call: o lead ainda nao tinha sido resolvido. Daqui pode ir tanto
# pra "compareceu de primeira" quanto pra "nao compareceu" (no_show manual).
ESTADOS_PRE_CALL_MARCAVEL = (
    "cadastrada",
    "grupo_criado",
    "em_cadencia",
    "confirmada",
    "ambigua",
    "sem_resposta",
)

# "Compareceu de primeira": de um estado pre-call OU retroativamente de um
# no_show (corrige um registro: o lead apareceu na call original, mas ninguem
# marcou e o cron jogou pra no_show). Vindo de no_show, cancela as tentativas
# pendentes (nao faz sentido cobrar quem ja veio). Zero novo envio.
ESTADOS_QUE_PODEM_VIRAR_REALIZADA_PRIMEIRA = ESTADOS_PRE_CALL_MARCAVEL + ("no_show",)

# "Compareceu (era remarcacao)": a call ja tinha virado no_show e o lead voltou.
# Tambem aceita os pre-call (gestor pode marcar como remarcacao mesmo antes do
# cron rodar, se souber que aquela call ja e fruto de um reagendamento).
ESTADOS_QUE_PODEM_VIRAR_REALIZADA_REMARCACAO = ESTADOS_PRE_CALL_MARCAVEL + ("no_show",)


@router.get("/{call_id}/status-envios", response_model=StatusEnviosOut)
def status_envios(call_id: uuid.UUID, db: Session = Depends(get_db)):
    """Painel consolidado: mensagens pendentes + agente + plano de reagendamento.

    Cada secao traz `resumo` em PT-BR pronto pra UI renderizar. Atualiza a cada
    polling do frontend.
    """
    if not db.get(Call, call_id):
        raise HTTPException(status_code=404, detail="Call nao encontrada")
    try:
        status = calcular_status(call_id, db)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {
        "mensagens": {
            "pendentes": status.mensagens.pendentes,
            "proxima_em": status.mensagens.proxima_em,
            "proxima_titulo": status.mensagens.proxima_titulo,
            "aguardando_entrada_grupo": status.mensagens.aguardando_entrada_grupo,
            "pausada": status.mensagens.pausada,
            "resumo": status.mensagens.resumo,
        },
        "agente": {
            "estado": status.agente.estado,
            "resumo": status.agente.resumo,
        },
        "reagendamento": {
            "estado": status.reagendamento.estado,
            "resumo": status.reagendamento.resumo,
            "quando_pode_disparar": status.reagendamento.quando_pode_disparar,
            "tentativas_total": status.reagendamento.tentativas_total,
            "tentativas_enviadas": status.reagendamento.tentativas_enviadas,
        },
    }


@router.patch("/{call_id}/pausar-envios", response_model=CallOut)
def pausar_envios(call_id: uuid.UUID, db: Session = Depends(get_db)):
    """Para TUDO que o Nous emite pra essa call: macros, lembretes, remarcacao, agente.

    Idempotente: se ja esta pausada, retorna sem mudar o timestamp.
    Inbound da lead continua sendo gravado no banco — so as saidas sao bloqueadas.
    """
    call = db.scalar(
        select(Call).options(joinedload(Call.lead)).where(Call.id == call_id)
    )
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")
    if call.envios_pausados_em is None:
        call.envios_pausados_em = datetime.now(timezone.utc)
        db.commit()
        db.refresh(call)
    return _serializar(db, call)


@router.patch("/{call_id}/retomar-envios", response_model=CallOut)
def retomar_envios(call_id: uuid.UUID, db: Session = Depends(get_db)):
    """Reativa envios pausados pra essa call. Macros pendentes voltam ao normal
    no proximo ciclo do dispatcher."""
    call = db.scalar(
        select(Call).options(joinedload(Call.lead)).where(Call.id == call_id)
    )
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")
    if call.envios_pausados_em is not None:
        call.envios_pausados_em = None
        db.commit()
        db.refresh(call)
    return _serializar(db, call)


@router.patch("/{call_id}/desligar-agente", response_model=CallOut)
def desligar_agente(call_id: uuid.UUID, db: Session = Depends(get_db)):
    """Desliga so o agente Claude pra essa call. Macros/lembretes/remarcacao
    continuam normalmente. Quando lead manda inbound, sistema registra +
    cria alerta humano e Claude nao e chamado.

    Triggers deterministicos (objecao, midia, pediu humano) continuam ativos —
    casos criticos seguem escalando como sempre.
    """
    call = db.scalar(
        select(Call).options(joinedload(Call.lead)).where(Call.id == call_id)
    )
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")
    if call.agente_desativado_em is None:
        call.agente_desativado_em = datetime.now(timezone.utc)
        db.commit()
        db.refresh(call)
    return _serializar(db, call)


# ── Mensagem avulsa: texto e horario definidos pelo gestor (via mnemosine) ──

def _resolver_quando(quando: str) -> datetime:
    """'agora' -> now UTC. ISO -> datetime aware (sem fuso, assume Brasilia)."""
    from zoneinfo import ZoneInfo

    q = (quando or "agora").strip()
    if q.lower() == "agora":
        return datetime.now(timezone.utc)
    try:
        dt = datetime.fromisoformat(q.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(status_code=422, detail="quando invalido: use 'agora' ou ISO 8601 com fuso")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("America/Sao_Paulo"))
    return dt.astimezone(timezone.utc)


@router.post("/{call_id}/mensagem-avulsa", response_model=MensagemAvulsaOut, status_code=201)
def criar_mensagem_avulsa(
    call_id: uuid.UUID, body: MensagemAvulsaCreate, db: Session = Depends(get_db),
):
    """Agenda uma mensagem com o TEXTO e o HORARIO do gestor, no grupo da call
    ou no individual do lead. Nao dispara aqui: o dispatcher envia no horario,
    respeitando rate-limit, gate de entrada no grupo e botao de panico.

    A confirmacao humana e do lado de quem chama (skill mnemosine: ficha +
    'confirmo' + aprovacao no celular).
    """
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")

    # Call encerrada: o dispatcher cancelaria depois de qualquer jeito; falhar
    # AGORA da feedback imediato pra quem agenda (revisao adversarial 2026-07-13).
    if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA:
        raise HTTPException(
            status_code=409,
            detail=f"Call em estado terminal ({call.estado}): nao faz sentido agendar mensagem.",
        )

    previsto_para = _resolver_quando(body.quando)

    if body.canal == "grupo":
        grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call_id))
        if not grupo:
            raise HTTPException(
                status_code=409,
                detail="Essa call ainda nao tem grupo. Sem grupo nao ha onde postar a mensagem.",
            )

    # Anti disparo duplo na PORTA (revisao adversarial 2026-07-13): retry de rede
    # ou duplo "confirmo" criaria 2 linhas pendentes identicas e o lead receberia
    # a MESMA mensagem 2x. Regra: ja existe avulsa pendente com mesmo canal+texto
    # vencendo a menos de 10min da nova -> 409 (quem quer repetir de proposito
    # muda o texto ou o horario).
    janela = timedelta(minutes=10)
    duplicada = db.scalar(
        select(MensagemAvulsa).where(
            MensagemAvulsa.call_id == call_id,
            MensagemAvulsa.canal == body.canal,
            MensagemAvulsa.texto == body.texto,
            MensagemAvulsa.estado == "pendente",
            MensagemAvulsa.previsto_para >= previsto_para - janela,
            MensagemAvulsa.previsto_para <= previsto_para + janela,
        )
    )
    if duplicada:
        raise HTTPException(
            status_code=409,
            detail=(
                "Ja existe uma mensagem avulsa PENDENTE identica (mesmo canal e texto) "
                f"prevista pra {duplicada.previsto_para.isoformat()}. Enviar de novo seria "
                "disparo duplo. Se for intencional, mude o texto ou o horario."
            ),
        )

    avulsa = MensagemAvulsa(
        call_id=call_id,
        canal=body.canal,
        texto=body.texto,
        previsto_para=previsto_para,
        criado_por="mnemosine",
    )
    db.add(avulsa)
    db.commit()
    db.refresh(avulsa)
    logger.info(
        "mensagem_avulsa.criada avulsa=%s call=%s canal=%s previsto=%s",
        avulsa.id, call_id, body.canal, previsto_para.isoformat(),
    )
    return avulsa


@router.get("/{call_id}/mensagens-avulsas", response_model=list[MensagemAvulsaOut])
def listar_mensagens_avulsas(call_id: uuid.UUID, db: Session = Depends(get_db)):
    """Lista as mensagens avulsas de uma call (pra pos-voo e status)."""
    linhas = db.scalars(
        select(MensagemAvulsa)
        .where(MensagemAvulsa.call_id == call_id)
        .order_by(MensagemAvulsa.previsto_para.asc())
    ).all()
    return list(linhas)


@router.patch("/{call_id}/mensagens-avulsas/{avulsa_id}/cancelar", response_model=MensagemAvulsaOut)
def cancelar_mensagem_avulsa(
    call_id: uuid.UUID, avulsa_id: uuid.UUID, db: Session = Depends(get_db),
):
    """Cancela uma mensagem avulsa que ainda nao foi enviada (so se pendente)."""
    avulsa = db.scalar(
        select(MensagemAvulsa)
        .where(MensagemAvulsa.id == avulsa_id, MensagemAvulsa.call_id == call_id)
        .with_for_update()
    )
    if not avulsa:
        raise HTTPException(status_code=404, detail="Mensagem avulsa nao encontrada")
    if avulsa.estado != "pendente":
        raise HTTPException(
            status_code=409,
            detail=f"So da pra cancelar mensagem pendente. Essa esta '{avulsa.estado}'.",
        )
    avulsa.estado = "cancelada"
    avulsa.erro_ultimo_envio = "cancelada pelo gestor antes do envio"
    db.commit()
    db.refresh(avulsa)
    return avulsa


@router.patch("/{call_id}/religar-agente", response_model=CallOut)
def religar_agente(call_id: uuid.UUID, db: Session = Depends(get_db)):
    """Reativa o agente Claude pra essa call."""
    call = db.scalar(
        select(Call).options(joinedload(Call.lead)).where(Call.id == call_id)
    )
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")
    if call.agente_desativado_em is not None:
        call.agente_desativado_em = None
        db.commit()
        db.refresh(call)
    return _serializar(db, call)


@router.patch("/{call_id}/marcar-realizada", response_model=CallOut)
def marcar_realizada(
    call_id: uuid.UUID,
    body: MarcarRealizadaInput,
    db: Session = Depends(get_db),
):
    """gestor confirma MANUALMENTE que o lead compareceu — a call vira call_realizada.

    A presenca nunca e automatica: so este clique muda o estado. `tipo_comparecimento`
    distingue:
      - 'primeira'   : lead apareceu na call originalmente agendada.
      - 'remarcacao' : a call ja tinha virado no_show e o lead voltou numa
                       remarcacao. Nesse caso, cancela as tentativas de remarcacao
                       pendentes (nao faz sentido seguir cobrando quem ja veio).

    Idempotente em 'call_realizada' (atualiza o tipo se mudou). Bloqueia transicoes
    invalidas (ex: marcar realizada uma call 'cancelada').
    """
    call = db.scalar(
        select(Call).options(joinedload(Call.lead)).where(Call.id == call_id)
    )
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")

    tipo = body.tipo_comparecimento

    if call.estado == "call_realizada":
        # idempotente — permite corrigir o tipo de um clique anterior
        if call.tipo_comparecimento != tipo:
            call.tipo_comparecimento = tipo
            db.commit()
            db.refresh(call)
        return _serializar(db, call)

    # Clique errado numa call que ainda nao chegou descartava a cadencia inteira,
    # sem volta. Tolerancia de 3h cobre call que comecou adiantada.
    _quando = call.data_hora if call.data_hora.tzinfo else call.data_hora.replace(tzinfo=timezone.utc)
    if _quando > datetime.now(timezone.utc) + timedelta(hours=3):
        raise HTTPException(
            status_code=422,
            detail=(
                "Essa call ainda nao aconteceu, entao nao da pra marcar que o lead "
                "compareceu. Se a data mudou, use Editar call."
            ),
        )

    permitidos = (
        ESTADOS_QUE_PODEM_VIRAR_REALIZADA_REMARCACAO
        if tipo == "remarcacao"
        else ESTADOS_QUE_PODEM_VIRAR_REALIZADA_PRIMEIRA
    )
    if call.estado not in permitidos:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Nao da pra marcar como '{tipo}' uma call em '{call.estado}'. "
                f"Estados permitidos: {', '.join(permitidos)}"
            ),
        )

    veio_de_no_show = call.estado == "no_show"

    call.estado = "call_realizada"
    call.tipo_comparecimento = tipo
    # Carimbo de transicao (migration 021): preserva o primeiro — correcao de
    # tipo num clique posterior nao reescreve QUANDO a call foi realizada.
    call.realizada_em = call.realizada_em or datetime.now(timezone.utc)

    # Lembretes no privado que ainda nao sairam nao fazem mais sentido.
    from app.services.lembrete_privado import servico as lembretes

    lembretes.cancelar_abertos(db, call.id, lembretes.M_CALL_REALIZADA)

    # Macros pendentes (M7/M8 depois da call, ou qualquer outra) viram
    # 'descartada' aqui (QA 05/11/2026): deixadas 'pendente', o dispatcher as
    # visitava em todo ciclo pra sempre e, acumuladas, esgotavam o teto de
    # visitas antes de chegar na macro real de outro lead.
    for m in db.scalars(
        select(MacroAgendada).where(
            MacroAgendada.call_id == call.id, MacroAgendada.estado == "pendente",
        )
    ):
        m.estado = "descartada"
        m.motivo_descarte = "call marcada como realizada antes do envio"

    # Lead voltou numa remarcacao: encerra a cobranca pendente (historico sagrado:
    # cancela, nao apaga). So toca pendente/pausada — enviadas ficam no historico.
    if veio_de_no_show:
        pendentes = list(
            db.scalars(
                select(TentativaRemarcacao).where(
                    TentativaRemarcacao.call_id == call.id,
                    TentativaRemarcacao.estado.in_(("pendente", "pausada")),
                )
            )
        )
        for t in pendentes:
            t.estado = "cancelada"

    db.commit()
    db.refresh(call)
    return _serializar(db, call)


@router.patch("/{call_id}/marcar-nao-compareceu", response_model=CallOut)
def marcar_nao_compareceu(call_id: uuid.UUID, db: Session = Depends(get_db)):
    """gestor confirma MANUALMENTE que o lead NAO compareceu — a call vira no_show.

    Liga a cadencia de remarcacao na hora (mesmo caminho do cron diario, via
    `marcar_no_show_manual`), sem esperar ate amanha. Idempotente: se a call ja
    TEM tentativa de remarcacao, retorna sem duplicar. Bloqueia estados terminais.

    ⚠️ O que prova idempotencia aqui e a TABELA `tentativa_remarcacao`, nunca o
    estado da call. Ate 06/08/2026 este endpoint retornava cedo com
    `call.estado == 'no_show'`, porque "no_show" implicava "regua ligada". Deixou
    de implicar: com `OPERADOR_VEREDITO_OBRIGATORIO` (o default), o cron das
    08h55 marca `no_show` SO pra metrica e nao cria tentativa nenhuma, esperando
    o veredito do gestor. Nesse estado o botao "Nao compareceu" da tela virava
    um no-op silencioso (HTTP 200, nada acontecia) e a call ficava PARA SEMPRE
    sem as 6 mensagens de recuperacao, sem ninguem ser avisado.
    """
    call = db.scalar(
        select(Call).options(joinedload(Call.lead)).where(Call.id == call_id)
    )
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")

    # Retroativa e registro historico: nao tem cadencia, nao tem grupo, e o
    # lead pode ser de meses atras. Ligar a regua de 6 mensagens aqui seria
    # cobrar um fantasma (delta apontado pelo revisador em 06/08/2026: antes
    # era no-op silencioso, entao o guard vira recusa explicita).
    if call.origem_registro == "retroativo":
        raise HTTPException(
            status_code=422,
            detail=(
                "Call retroativa e so registro historico: marcar 'nao compareceu' "
                "ligaria a cadencia de recuperacao num lead antigo. Nada foi feito."
            ),
        )

    ja_tem_tentativa = db.scalar(
        select(TentativaRemarcacao)
        .where(TentativaRemarcacao.call_id == call.id)
        .limit(1)
    )
    if call.estado == "no_show" and ja_tem_tentativa is not None:
        return _serializar(db, call)  # idempotente: a regua ja esta rodando

    # Call que ainda nao aconteceu nao pode "nao ter comparecido" (QA
    # 05/11/2026): um clique errado matava a cadencia pre-call e mandava a D1
    # "tinhamos a sua consultoria marcada hoje" em 60 segundos.
    if call.data_hora is not None and call.data_hora > datetime.now(timezone.utc):
        from zoneinfo import ZoneInfo

        raise HTTPException(
            status_code=422,
            detail=(
                "Essa call ainda nao aconteceu "
                f"({call.data_hora.astimezone(ZoneInfo('America/Sao_Paulo')).strftime('%d/%m às %Hh%M')}). "
                "So da pra marcar 'nao compareceu' depois do horario dela."
            ),
        )

    # `no_show` entra na lista de propósito: e o estado em que o cron deixa a
    # call quando marca a metrica e espera o veredito. Mesmo criterio que
    # `operador/acoes.motivo_para_nao_marcar_no_show` ja usa.
    estados_permitidos = ESTADOS_PRE_CALL_MARCAVEL + ("no_show",)
    if call.estado not in estados_permitidos:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Nao da pra marcar como 'nao compareceu' uma call em '{call.estado}'. "
                f"Estados permitidos: {', '.join(estados_permitidos)}"
            ),
        )

    from app.services.scheduler.remarcacao import marcar_no_show_manual

    resultado = marcar_no_show_manual(call, db)
    if resultado.erros:
        raise HTTPException(
            status_code=500,
            detail=f"Falha ao marcar no_show: {'; '.join(resultado.detalhes) or 'erro interno'}",
        )

    # Lembretes no privado que ainda nao sairam: cancelados. Transacao propria
    # depois do no_show (se falhar, o portao 2 do envio cancela sozinho).
    from app.services.lembrete_privado import servico as lembretes

    try:
        if lembretes.cancelar_abertos(db, call.id, lembretes.M_CALL_NO_SHOW):
            db.commit()
    except Exception as e:
        db.rollback()
        logger.exception("calls.lembretes_privado.cancelar_falhou call=%s erro=%s", call.id, e)

    db.refresh(call)
    return _serializar(db, call)


@router.get("/{call_id}/mensagens")
def listar_mensagens(call_id: uuid.UUID, db: Session = Depends(get_db)) -> list[dict]:
    """Timeline da call: todas as Mensagens ordenadas por enviado_em_wpp ASC.

    Retorna campos minimos pra UI montar a timeline tipada por origem
    (lead/macro/agente/sistema/manual).
    """
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")
    rows = list(
        db.scalars(
            select(Mensagem)
            .where(Mensagem.call_id == call_id)
            .order_by(Mensagem.enviado_em_wpp.asc())
        ).all()
    )
    return [
        {
            "id": str(m.id),
            "direcao": m.direcao,
            "canal": m.canal,
            "origem": m.origem,
            "tipo_midia": m.tipo_midia,
            "texto": m.texto,
            "enviado_em_wpp": m.enviado_em_wpp.isoformat() if m.enviado_em_wpp else None,
            "wa_message_id": m.wa_message_id,
        }
        for m in rows
    ]


@router.get("/{call_id}/tentativas-remarcacao")
def listar_tentativas_remarcacao(
    call_id: uuid.UUID, db: Session = Depends(get_db),
) -> list[dict]:
    """Lista as 6 tentativas de remarcacao desta call (vazio se nunca virou no_show)."""
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")
    rows = list(
        db.scalars(
            select(TentativaRemarcacao)
            .where(TentativaRemarcacao.call_id == call_id)
            .order_by(TentativaRemarcacao.numero_tentativa.asc())
        ).all()
    )
    return [
        {
            "id": str(t.id),
            "numero_tentativa": t.numero_tentativa,
            "previsto_para": t.previsto_para.isoformat() if t.previsto_para else None,
            "enviado_em": t.enviado_em.isoformat() if t.enviado_em else None,
            "estado": t.estado,
            "mensagem_id": str(t.mensagem_id) if t.mensagem_id else None,
            "erro_ultimo_envio": t.erro_ultimo_envio,
        }
        for t in rows
    ]


@router.post("/{call_id}/refazer-entrada", response_model=CallOut)
def acionar_refazer_entrada(call_id: uuid.UUID, db: Session = Depends(get_db)):
    call = db.get(Call, call_id)
    if not call:
        raise HTTPException(status_code=404, detail="Call nao encontrada")

    resultado = executar_entrada(call_id, db=db)
    if resultado["ok"]:
        call.erro_criacao_grupo = None
        db.commit()
    db.expire_all()
    call = db.scalar(
        select(Call).options(joinedload(Call.lead)).where(Call.id == call_id)
    )
    return _serializar(db, call)
