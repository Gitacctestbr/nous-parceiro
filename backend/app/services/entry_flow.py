"""Fluxo de entrada do lead no grupo de WhatsApp.

Sequencia (definida no CLAUDE.md):
1. addParticipant direto na Evolution API.
2. Se WhatsApp recusou (privacidade do lead) → pega link de convite e manda
   no chat individual do lead, com texto do FunilConfig daquele funil.
3. Se erro tecnico (rede, auth) → marca grupo como falhou e alerta.

Atualizacoes feitas em grupo_whatsapp:
- metodo_entrada: 'add_direto' | 'link_individual' | None
- link_convite_grupo: cachear o link quando obtido (evita re-chamar Evolution)
- tentativas_convite: incrementa cada vez que manda link no individual

Mensagens outbound enviadas sao gravadas em `mensagem` pra auditoria.

Idempotente:
- Se metodo_entrada ja e 'add_direto', nao faz nada
- Se metodo_entrada ja e 'link_individual', envia link de novo (=reenvio)
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.call import Call, ESTADOS_TERMINAIS_NAO_DISPARA
from app.models.funil_config import FunilConfig
from app.services.funis import nome_do_funil
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lead import Lead
from app.models.mensagem import Mensagem
from app.services.whatsapp import EvolutionClient, pausa_pacing


logger = logging.getLogger("nous.entry_flow")


def _primeiro_nome(nome_completo: str) -> str:
    return (nome_completo or "").strip().split(" ", 1)[0]


def _renderizar_convite(template: str, call: Call, lead: Lead, link_convite: str) -> str:
    """Aplica placeholders do template do convite com dados da call."""
    from app.services.template_renderer import FUNIL_LABEL

    data_local = call.data_hora.astimezone()
    # {funil} e o rotulo (ou o texto livre de mkt/outro), igual ao das macros.
    # Ate 05/11/2026 saia o slug cru ("social_selling") pro lead.
    if call.funil in ("mkt", "outro") and call.funil_texto_livre:
        funil_str = call.funil_texto_livre
    else:
        funil_str = nome_do_funil(call, call.funil, FUNIL_LABEL)
    return (
        template
        .replace("{nome}", _primeiro_nome(lead.nome))
        .replace("{nome_completo}", lead.nome.strip())
        .replace("{data_call}", data_local.strftime("%d/%m"))
        .replace("{hora_call}", data_local.strftime("%Hh%M"))
        .replace("{link_convite}", link_convite)
        .replace("{funil}", funil_str)
        .replace("{contexto}", call.contexto)
    )


def executar_entrada(
    call_id: uuid.UUID,
    db: Session | None = None,
    client: EvolutionClient | None = None,
    pacing: bool = False,
) -> dict:
    """Executa fluxo de entrada do lead. Sempre retorna dict — nao levanta excecao.

    pacing=True liga as pausas humanizadas (pos_add_lead e pos_link) entre as
    chamadas Evolution: usado SO pela criacao automatica de grupo. O default
    False preserva byte a byte o reenvio manual de convite e callers antigos.
    """
    own_db = db is None
    if own_db:
        db = SessionLocal()
    client = client or EvolutionClient()

    try:
        return _executar(db, client, call_id, pacing=pacing)
    finally:
        if own_db:
            db.close()


def _executar(
    db: Session, client: EvolutionClient, call_id: uuid.UUID, pacing: bool = False,
) -> dict:
    call = db.get(Call, call_id)
    if not call:
        return {"ok": False, "metodo_entrada": None, "erro": "call nao encontrada"}

    grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call_id))
    if not grupo or not grupo.group_jid:
        return {
            "ok": False, "metodo_entrada": None,
            "erro": "grupo ainda nao foi criado — rode criar-grupo primeiro",
        }

    if grupo.metodo_entrada == "add_direto":
        logger.info("entry_flow.skip call=%s ja entrou direto", call_id)
        return {"ok": True, "metodo_entrada": "add_direto", "erro": None}

    # Guards (auditoria 2026-07-08): o reenvio manual/automatico do convite
    # NAO pode alcancar lead que ja entrou, call pausada ou call encerrada.
    if grupo.entrou_em is not None:
        logger.info("entry_flow.skip call=%s lead ja entrou no grupo", call_id)
        return {"ok": True, "metodo_entrada": grupo.metodo_entrada, "erro": None}
    if call.envios_pausados_em is not None:
        return {
            "ok": False, "metodo_entrada": None,
            "erro": "envios desta call estao pausados (botao de panico) — retome antes de reenviar convite",
        }
    if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA or call.estado == "no_show":
        return {
            "ok": False, "metodo_entrada": None,
            "erro": f"call em estado '{call.estado}' — convite de grupo nao faz mais sentido",
        }

    lead = call.lead
    cfg = db.get(FunilConfig, call.funil)
    if not cfg or not (cfg.mensagem_convite_template or "").strip():
        return {
            "ok": False, "metodo_entrada": None,
            "erro": f"funil '{call.funil}' sem mensagem de convite configurada. Configure na tela de Macros",
        }

    # Passo 1: tenta addParticipant (so se ainda nao tentou)
    if grupo.metodo_entrada is None:
        add = client.add_participant(grupo.group_jid, lead.numero_whatsapp)
        if add.sucesso:
            # Marca o metodo e delega o entrou_em pra marcar_entrada: ela
            # cancela lembretes e redistribui as macros (boas-vindas → agora).
            # Antes setava entrou_em direto aqui e a redistribuicao nunca
            # rodava nesse caminho (fix 2026-06-10).
            grupo.metodo_entrada = "add_direto"
            db.commit()
            from app.services.group_membership import marcar_entrada
            marcar_entrada(call_id, db, fonte="add_direto")
            logger.info("entry_flow.add_direto.ok call=%s", call_id)
            return {"ok": True, "metodo_entrada": "add_direto", "erro": None}

        if not add.recusado:
            # Erro tecnico — nao tenta fallback. Caller pode retentar manualmente.
            logger.error("entry_flow.add_direto.erro_tecnico call=%s erro=%s", call_id, add.erro)
            return {
                "ok": False, "metodo_entrada": None,
                "erro": f"falha tecnica no addParticipant: {add.erro}",
            }
        # Caiu no fallback (recusa do WhatsApp)
        logger.info("entry_flow.fallback call=%s motivo=%s", call_id, add.erro)
        if pacing:
            # Pausa humanizada entre o add recusado e o pedido do link de
            # convite (anti-banimento): acoes coladas sao padrao de bot.
            pausa_pacing("pos_add_lead", client.mock)

    # Passo 2: pega o link de convite (se ainda nao cacheado)
    if not grupo.link_convite_grupo:
        invite = client.get_invite_link(grupo.group_jid)
        if not invite.link:
            logger.error("entry_flow.invite_link.erro call=%s erro=%s", call_id, invite.erro)
            return {
                "ok": False, "metodo_entrada": None,
                "erro": f"nao consegui o link de convite: {invite.erro}",
            }
        grupo.link_convite_grupo = invite.link
        db.commit()

    # Passo 3: renderiza template e envia no individual do lead
    texto = _renderizar_convite(
        cfg.mensagem_convite_template,
        call,
        lead,
        grupo.link_convite_grupo,
    )
    if pacing:
        # Pausa humanizada antes de mandar o convite no individual do lead.
        pausa_pacing("pos_link", client.mock)
    envio = client.send_text(lead.numero_whatsapp, texto)
    if envio.erro:
        logger.error("entry_flow.send_text.erro call=%s erro=%s", call_id, envio.erro)
        return {
            "ok": False, "metodo_entrada": None,
            "erro": f"nao consegui mandar link no individual: {envio.erro}",
        }

    # Loga a mensagem no banco (auditoria)
    chip_jid = (client.instance_name or "nous") + "@s.whatsapp.net"
    mensagem = Mensagem(
        call_id=call.id,
        direcao="outbound",
        canal="individual",
        wa_message_id=envio.wa_message_id,
        remetente_jid=chip_jid,
        texto=texto,
        tipo_midia="texto",
        origem="sistema",
        enviado_em_wpp=datetime.now(timezone.utc),
        payload_bruto={"tipo": "convite_grupo", "mock": envio.mock, "detalhe": envio.detalhe},
    )
    db.add(mensagem)
    grupo.metodo_entrada = "link_individual"
    grupo.tentativas_convite = (grupo.tentativas_convite or 0) + 1
    db.commit()

    # Agenda lembretes m5/m30/h24 baseados em now() — momento do envio do link.
    # Idempotente: se ja existir lembrete dessa call (ex: re-envio do link),
    # nao duplica. Falha aqui NAO bloqueia o sucesso da entrada — caller continua.
    try:
        from app.services.lembretes_convite import criar_lembretes_para_call
        criar_lembretes_para_call(call_id, db=db)
    except Exception as e:
        logger.exception("entry_flow.criar_lembretes_erro call=%s erro=%s", call_id, e)

    logger.info("entry_flow.link_individual.ok call=%s tentativa=%d", call_id, grupo.tentativas_convite)
    return {"ok": True, "metodo_entrada": "link_individual", "erro": None}
