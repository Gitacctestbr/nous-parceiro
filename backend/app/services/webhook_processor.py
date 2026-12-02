"""Processamento de eventos recebidos da Evolution API via webhook.

Princípios (ver CLAUDE.md + skill nous-whatsapp):
- Funcoes NUNCA levantam excecao — qualquer erro vira log + retorno informativo.
  Razao: Evolution faz retry agressivo se receber HTTP 5xx, gerando duplicatas
  e travando a fila dela.
- Idempotente: receber 2x o mesmo evento nao deve criar dado duplicado.
- Webhook so LE/GRAVA — nao dispara mensagens, nao chama scheduler, nao
  classifica. Isso e responsabilidade das fatias seguintes (5, 6, 7).

Eventos suportados nesta fatia (4):
- connection.update          → muda em estado do chip (so logado)
- group-participants.update  → marca lead como entrou no grupo
- messages.upsert            → grava mensagem inbound na tabela `mensagem`

Sessao SQLAlchemy: caller passa db ou funcao abre/fecha SessionLocal sozinha
(BackgroundTask do FastAPI nao reusa sessao do request).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.call import Call
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lead import Lead
from app.models.mensagem import Mensagem


logger = logging.getLogger("nous.webhook")


EVENTOS_SUPORTADOS = {
    "connection.update",
    "group-participants.update",
    "groups.update",
    "messages.upsert",
}


@dataclass
class ResultadoProcessamento:
    """Resultado do processamento de UM evento. Sempre retornado (nunca raise)."""

    evento: str
    acao: str  # "marcou_entrada" | "gravou_mensagem" | "ignorado" | "erro" | "duplicado" | ...
    detalhe: str
    call_id: str | None = None


def processar_evento(payload: dict[str, Any], db: Session | None = None) -> ResultadoProcessamento:
    """Roteia o evento para o handler correto. Ponto de entrada unico do processor."""
    own_db = db is None
    if own_db:
        db = SessionLocal()

    evento = (payload.get("event") or "").strip()
    if not evento:
        logger.warning("webhook.evento_vazio payload_keys=%s", list(payload.keys()))
        if own_db:
            db.close()
        return ResultadoProcessamento(evento="", acao="ignorado", detalhe="campo 'event' ausente")

    try:
        if evento == "connection.update":
            return _processar_connection_update(payload, db)
        if evento in ("group-participants.update", "groups.update"):
            return _processar_group_participants(payload, db)
        if evento == "messages.upsert":
            return _processar_messages_upsert(payload, db)

        logger.info("webhook.evento_nao_suportado evento=%s", evento)
        return ResultadoProcessamento(
            evento=evento, acao="ignorado", detalhe="evento nao tratado nesta versao",
        )
    except Exception as e:  # defesa final — nunca propaga
        logger.exception("webhook.erro_inesperado evento=%s erro=%s", evento, e)
        return ResultadoProcessamento(
            evento=evento, acao="erro", detalhe=f"excecao nao tratada: {type(e).__name__}",
        )
    finally:
        if own_db:
            db.close()


# ---------------------------------------------------------------------------
# Handlers por tipo de evento
# ---------------------------------------------------------------------------


def _processar_connection_update(payload: dict[str, Any], db: Session) -> ResultadoProcessamento:
    """Chip mudou de estado (open/close/connecting).

    Alem de logar, alimenta o chip_monitor (fix incidente 2026-07-06: este
    webhook chegava na hora exata da queda e era descartado — o monitor agora
    marca o inicio da queda de imediato, sem esperar o proximo ciclo de 30s).
    """
    from app.services.chip_monitor import registrar_evento_webhook

    data = payload.get("data") or {}
    state = (data.get("state") if isinstance(data, dict) else None) or "desconhecido"
    instance = payload.get("instance")

    # Guard de instancia (nasceu com o chip B de alerta, 2026-08-06): o
    # container recebe connection.update de TODAS as instancias da Evolution.
    # Sem este filtro, uma queda da instancia de alerta marcaria o chip
    # PRINCIPAL como offline e poderia disparar auto restart de chip saudavel.
    # instance ausente (None) continua alimentando o monitor: payloads antigos
    # sem o campo, preserva o fix do incidente 2026-07-06.
    if instance not in (None, os.getenv("EVOLUTION_INSTANCE_NAME")):
        logger.info(
            "webhook.connection.update.outra_instancia instance=%s state=%s",
            instance, state,
        )
        return ResultadoProcessamento(
            evento="connection.update",
            acao="ignorado_outra_instancia",
            detalhe=f"instance={instance} state={state}",
        )

    logger.info("webhook.connection.update instance=%s state=%s", instance or "?", state)
    registrar_evento_webhook(state)
    return ResultadoProcessamento(
        evento="connection.update",
        acao="monitorado",
        detalhe=f"instance={instance or '?'} state={state}",
    )


def _processar_group_participants(payload: dict[str, Any], db: Session) -> ResultadoProcessamento:
    """Lead entrou (ou saiu) de um grupo gerenciado pelo Nous.

    Evolution v2 envia formato aproximado:
      data = { "id": "<group_jid>", "participants": ["55...@s.whatsapp.net", ...], "action": "add"|"remove"|... }
    """
    data = payload.get("data") or {}
    group_jid = data.get("id") if isinstance(data, dict) else None
    action = (data.get("action") if isinstance(data, dict) else None) or "?"
    participants = data.get("participants") if isinstance(data, dict) else None
    if not group_jid or not isinstance(group_jid, str):
        return ResultadoProcessamento(
            evento="group-participants.update", acao="ignorado",
            detalhe="data.id (group_jid) ausente",
        )

    grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.group_jid == group_jid))
    if not grupo:
        # Grupo nao e do Nous (alguem adicionou o chip num grupo externo) — ignora
        logger.info("webhook.group.fora_do_nous jid=%s action=%s", group_jid, action)
        return ResultadoProcessamento(
            evento="group-participants.update", acao="ignorado",
            detalhe=f"group_jid {group_jid} nao pertence ao Nous",
        )

    call_id_str = str(grupo.call_id)

    # So tratamos 'add' nesta fatia. 'remove'/'promote' ficam pra fatia futura.
    if action != "add":
        logger.info("webhook.group.action_ignorada jid=%s action=%s", group_jid, action)
        return ResultadoProcessamento(
            evento="group-participants.update", acao="ignorado",
            detalhe=f"action={action} nao processada",
            call_id=call_id_str,
        )

    if grupo.entrou_em is not None:
        # Ja marcou antes — idempotente
        return ResultadoProcessamento(
            evento="group-participants.update", acao="duplicado",
            detalhe=f"entrou_em ja preenchido ({grupo.entrou_em.isoformat()})",
            call_id=call_id_str,
        )

    # So marca entrada se confirmar que foi O LEAD que entrou. O webhook de
    # 'add' tambem dispara quando o closer (ou o proprio chip, na adocao)
    # entra no grupo — marcar sem conferir era falso-positivo: badge de
    # "lead no grupo" + boas-vindas disparada num grupo ainda sem o lead.
    # (Endurecido em 2026-06-10 junto com a redistribuicao na entrada.)
    from app.services.group_membership import marcar_entrada, numeros_batem

    call = db.get(Call, grupo.call_id)
    lead = db.get(Lead, call.lead_id) if call else None
    numero_lead = "".join(c for c in ((lead.numero_whatsapp if lead else "") or "") if c.isdigit())

    achou = False
    if numero_lead and isinstance(participants, list):
        for p in participants:
            if not isinstance(p, str):
                continue
            digitos = "".join(c for c in p.split("@", 1)[0] if c.isdigit())
            if numeros_batem(digitos, numero_lead):
                achou = True
                break

    if not achou and numero_lead:
        # Payload pode vir como @lid (digitos sem relacao com o telefone).
        # Confirma na fonte: consulta a lista atual de participantes do grupo.
        from app.services.whatsapp import EvolutionClient
        parts = EvolutionClient().get_group_participants(group_jid)
        if not parts.erro:
            achou = any(numeros_batem(n, numero_lead) for n in parts.numeros)

    if not achou:
        logger.info(
            "webhook.group.add_nao_confirmado call=%s jid=%s participants=%s — entrada NAO marcada (polling 30s confirma se for o lead)",
            call_id_str, group_jid, participants,
        )
        return ResultadoProcessamento(
            evento="group-participants.update", acao="ignorado",
            detalhe="add de participante que nao e o lead (ou nao confirmavel) — entrada nao marcada",
            call_id=call_id_str,
        )

    marcar_entrada(grupo.call_id, db, fonte="webhook_group_participants")
    logger.info(
        "webhook.group.entrada call=%s jid=%s participants=%s",
        call_id_str, group_jid, participants,
    )
    return ResultadoProcessamento(
        evento="group-participants.update", acao="marcou_entrada",
        detalhe=f"participants={participants}",
        call_id=call_id_str,
    )


def _processar_messages_upsert(payload: dict[str, Any], db: Session) -> ResultadoProcessamento:
    """Mensagem inbound (lead respondeu) — grava em `mensagem` pra futura classificacao.

    Evolution v2 envia formato aproximado:
      data = {
        "key": { "remoteJid": "55...@s.whatsapp.net" | "...@g.us",
                 "fromMe": false, "id": "<wa_message_id>",
                 "participant": "55...@s.whatsapp.net"   # so em grupo
        },
        "message": { "conversation": "texto..." | "extendedTextMessage": {"text": "..."} },
        "messageTimestamp": 1234567890,
        "pushName": "Nome do contato"
      }

    Mensagens fromMe=True sao ignoradas (nao precisamos espelhar enviadas — ja
    sao gravadas pelo entry_flow/dispatcher quando enviadas pelo Nous).
    """
    # ── Bifurcacao por instancia (BUG EM PROD corrigido em 2026-08-06) ────
    # O container recebe messages.upsert de TODAS as instancias da Evolution.
    # Sem este guard, mensagem que chega no chip B (o de alerta) caia no
    # pipeline de LEAD: resolvia por Lead.numero_whatsapp, gravava Mensagem
    # com origem='lead' e ACIONAVA o agente conversacional. Bastava o numero
    # do gestor estar cadastrado como lead (uma call de teste basta) pra que
    # as mensagens DELE virassem conversa de lead numa call de verdade.
    #
    # Mesmo padrao do guard de `_processar_connection_update`, com UMA
    # diferenca deliberada: la, na duvida, ignorar e o lado seguro; aqui,
    # ignorar DESCARTA mensagem de lead. Entao se EVOLUTION_INSTANCE_NAME
    # estiver vazia (env sumiu, ambiente de teste), o payload segue pro
    # pipeline de lead como sempre seguiu. Regra de ouro: nao regredir.
    instance = payload.get("instance")
    principal = (os.getenv("EVOLUTION_INSTANCE_NAME") or "").strip()
    if instance is not None and isinstance(instance, str):
        from app.services.whatsapp import nome_instancia_alerta

        alerta = nome_instancia_alerta()
        if alerta and instance == alerta and instance != principal:
            # Chip B: quem fala aqui e o gestor, nao lead. Modulo isolado.
            from app.services.operador.core import processar_mensagem_operador

            r = processar_mensagem_operador(payload, db=db)
            return ResultadoProcessamento(
                evento="messages.upsert",
                acao="operador",
                detalhe=f"instance={instance} operador={r.acao} {r.detalhe}".strip(),
            )
        if principal and instance != principal:
            logger.info(
                "webhook.messages.outra_instancia instance=%s ignorado", instance,
            )
            return ResultadoProcessamento(
                evento="messages.upsert",
                acao="ignorado_outra_instancia",
                detalhe=f"instance={instance}",
            )

    data = payload.get("data") or {}
    if not isinstance(data, dict):
        return ResultadoProcessamento(
            evento="messages.upsert", acao="ignorado", detalhe="data nao e dict",
        )

    key = data.get("key") if isinstance(data.get("key"), dict) else {}
    from_me = bool(key.get("fromMe"))
    if from_me:
        return ResultadoProcessamento(
            evento="messages.upsert", acao="ignorado", detalhe="fromMe=true (mensagem do proprio chip)",
        )

    remote_jid = (key.get("remoteJid") or "") if isinstance(key.get("remoteJid"), str) else ""
    wa_message_id = (key.get("id") or "") if isinstance(key.get("id"), str) else ""
    if not remote_jid:
        return ResultadoProcessamento(
            evento="messages.upsert", acao="ignorado", detalhe="key.remoteJid ausente",
        )

    # Resolve call. Em grupo: by group_jid. Em individual: by numero do lead.
    call: Call | None = None
    canal: str
    remetente_jid: str
    if remote_jid.endswith("@g.us"):
        canal = "grupo"
        grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.group_jid == remote_jid))
        if not grupo:
            return ResultadoProcessamento(
                evento="messages.upsert", acao="ignorado",
                detalhe=f"grupo {remote_jid} nao pertence ao Nous",
            )
        call = db.get(Call, grupo.call_id)
        # Em grupo, o real remetente vem em participant (ou no Alt, se @lid)
        remetente_jid = _remetente_do_grupo(key)
        # Fallback de deteccao de entrada (fix 2026-05-20):
        # Se o lead esta mandando mensagem no grupo, obviamente esta dentro.
        # Marca entrou_em + cancela lembretes m5/m30/h24 pendentes.
        if call and grupo.entrou_em is None:
            try:
                from app.services.group_membership import detectar_via_mensagem_grupo
                lead_da_call = db.get(Lead, call.lead_id)
                detectar_via_mensagem_grupo(call.id, remetente_jid, lead_da_call, db)
            except Exception as e:
                logger.exception(
                    "webhook.messages.detectar_entrada_erro call=%s erro=%s",
                    call.id, e,
                )
    else:
        canal = "individual"
        # Conversa em @lid: o telefone de verdade vem em remoteJidAlt. Resolve
        # ANTES de casar com Lead.numero_whatsapp, senao o lead e descartado.
        remote_jid = _com_numero_real(
            remote_jid,
            key.get("remoteJidAlt") if isinstance(key.get("remoteJidAlt"), str) else "",
        )
        numero = remote_jid.split("@", 1)[0]
        # Numero pode vir com sufixo `:NN` (device id) — limpar
        numero = numero.split(":", 1)[0]
        lead = _lead_pelo_numero(db, numero)
        if not lead:
            return ResultadoProcessamento(
                evento="messages.upsert", acao="ignorado",
                detalhe=f"numero {numero} nao pertence a nenhum lead",
            )
        # Pega call mais relevante: futura mais proxima; se nao houver, a mais
        # recente NAO-retroativa (retroativa nunca teve fluxo — nao pode
        # sequestrar o inbound de uma cadencia de remarcacao viva, revisao
        # 2026-07-11); retroativa so em ultimo caso, pra nao perder o alerta
        # de lead cujo unico registro e retroativo.
        agora = datetime.now(timezone.utc)
        call = db.scalar(
            select(Call)
            .where(Call.lead_id == lead.id, Call.data_hora >= agora)
            .order_by(Call.data_hora.asc())
            .limit(1)
        )
        if not call:
            call = db.scalar(
                select(Call)
                .where(Call.lead_id == lead.id, Call.origem_registro != "retroativo")
                .order_by(Call.data_hora.desc())
                .limit(1)
            )
        if not call:
            call = db.scalar(
                select(Call)
                .where(Call.lead_id == lead.id)
                .order_by(Call.data_hora.desc())
                .limit(1)
            )
        if not call:
            return ResultadoProcessamento(
                evento="messages.upsert", acao="ignorado",
                detalhe=f"lead {lead.id} sem nenhuma call associada",
            )
        remetente_jid = remote_jid

    texto = _extrair_texto(data.get("message") if isinstance(data.get("message"), dict) else None)
    tipo_midia = _detectar_tipo_midia(data.get("message") if isinstance(data.get("message"), dict) else None)
    enviado_em = _extrair_timestamp(data.get("messageTimestamp"))

    # Quem falou? No grupo ha closer/gestor alem do lead — mensagem deles NAO
    # pode virar 'lead' nem alimentar o agente (auditoria 2026-07-08: o agente
    # respondia mensagem do closer como se fosse o lead, conversa de robo com
    # a propria equipe na frente do cliente).
    remetente_e_lead = True
    if canal == "grupo":
        lead_da_call = db.get(Lead, call.lead_id)
        numero_lead = "".join(
            ch for ch in ((lead_da_call.numero_whatsapp if lead_da_call else "") or "")
            if ch.isdigit()
        )
        numero_remetente = remetente_jid.split("@", 1)[0].split(":", 1)[0]
        from app.services.group_membership import numeros_batem
        remetente_e_lead = bool(numero_lead) and numeros_batem(numero_remetente, numero_lead)

    msg = Mensagem(
        call_id=call.id,
        direcao="inbound",
        canal=canal,
        wa_message_id=wa_message_id or None,
        remetente_jid=remetente_jid,
        texto=texto,
        tipo_midia=tipo_midia,
        origem="lead" if remetente_e_lead else "manual",
        enviado_em_wpp=enviado_em,
        payload_bruto=data,
    )
    db.add(msg)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        # UniqueConstraint em wa_message_id — recebemos esse evento antes
        logger.info("webhook.messages.duplicado wa_id=%s erro=%s", wa_message_id, e)
        return ResultadoProcessamento(
            evento="messages.upsert", acao="duplicado",
            detalhe=f"wa_message_id ja registrado: {wa_message_id}",
            call_id=str(call.id),
        )

    logger.info(
        "webhook.messages.gravou call=%s canal=%s wa_id=%s texto=%r",
        call.id, canal, wa_message_id, (texto or "")[:60],
    )

    # Fatia 6b.2.c — dispara agente. Roda na mesma sessão; nunca levanta.
    # SO pra mensagem do proprio lead — closer/gestor falando no grupo nao
    # aciona o robo.
    if not remetente_e_lead:
        logger.info(
            "webhook.messages.remetente_nao_lead call=%s remetente=%s — agente nao acionado",
            call.id, remetente_jid,
        )
        return ResultadoProcessamento(
            evento="messages.upsert", acao="gravou_mensagem",
            detalhe=f"canal={canal} tipo={tipo_midia} remetente=nao_lead agente=skip",
            call_id=str(call.id),
        )
    from app.services.agente.core import processar_inbound as _agente_processar
    resultado_agente = _agente_processar(msg.id, db=db)
    detalhe = (
        f"canal={canal} tipo={tipo_midia} chars={len(texto or '')} "
        f"agente={resultado_agente.decisao}"
    )
    if resultado_agente.tipo_alerta:
        detalhe += f" alerta_tipo={resultado_agente.tipo_alerta}"

    return ResultadoProcessamento(
        evento="messages.upsert", acao="gravou_mensagem",
        detalhe=detalhe,
        call_id=str(call.id),
    )


# ---------------------------------------------------------------------------
# Helpers de extracao
# ---------------------------------------------------------------------------


def _variantes_do_numero(numero: str) -> list[str]:
    """Formas em que o MESMO telefone pode estar gravado em `lead.numero_whatsapp`.

    O cadastro guarda o que o gestor digitou (com ou sem 55, com ou sem o
    nono digito); o WhatsApp manda o JID sempre com 55 e, em numero antigo,
    sem o 9. Ate 05/11/2026 o inbound individual so casava byte a byte, e a
    resposta do lead era descartada em silencio (QA 05/11): agente mudo,
    regua de remarcacao sem pausar. Mesma tolerancia que `numeros_batem` usa
    no grupo e no polling.
    """
    digitos = "".join(c for c in (numero or "") if c.isdigit())
    # Fora de 10 a 13 digitos nao e telefone BR (ex. @lid): sem variantes.
    if not digitos or not 10 <= len(digitos) <= 13:
        return []
    formas = {digitos}
    nacionais = {digitos[2:]} if digitos.startswith("55") and len(digitos) in (12, 13) else set()
    for n in list(nacionais):
        formas.add(n)
    # Com e sem o nono digito (celular BR): 55 + DDD + 9 + 8 digitos.
    for base in list(formas):
        com_55 = base if base.startswith("55") and len(base) in (12, 13) else "55" + base
        # So celular (digito seguinte 6 a 9): fixo nunca ganha nem perde o 9.
        if len(com_55) == 13 and com_55[4] == "9" and com_55[5] in "6789":
            formas.add(com_55[:4] + com_55[5:])
            formas.add(com_55[2:4] + com_55[5:])
        elif len(com_55) == 12 and com_55[4] in "6789":
            formas.add(com_55[:4] + "9" + com_55[4:])
            formas.add(com_55[2:4] + "9" + com_55[4:])
        formas.add(com_55)
    return sorted(formas)


def _lead_pelo_numero(db: Session, numero: str) -> Lead | None:
    """Lead do inbound individual: match exato primeiro, depois as variantes."""
    exato = db.scalar(select(Lead).where(Lead.numero_whatsapp == numero))
    if exato is not None:
        return exato
    variantes = [v for v in _variantes_do_numero(numero) if v != numero]
    if not variantes:
        return None
    # Lead vivo primeiro; depois o mais recente.
    lead = db.scalar(
        select(Lead)
        .where(Lead.numero_whatsapp.in_(variantes))
        .order_by(Lead.arquivado_em.is_not(None), Lead.created_at.desc())
        .limit(1)
    )
    if lead is not None:
        logger.info(
            "webhook.messages.numero_casado_por_variante numero=%s lead=%s cadastro=%s",
            numero, lead.id, lead.numero_whatsapp,
        )
    return lead


def _com_numero_real(jid: str, alt: str) -> str:
    """Troca o @lid pelo JID com telefone quando o WhatsApp manda os dois.

    O `*Alt` e sempre "a outra forma" do mesmo contato: se o JID principal ja
    e o telefone, o Alt e o @lid. Por isso o Alt so vence quando o principal
    termina em @lid (digitos sem relacao com o numero do lead).
    """
    if jid.endswith("@lid") and alt:
        return alt
    return jid


def _remetente_do_grupo(key: dict[str, Any]) -> str:
    """Quem falou no grupo: participant (resolvido pelo participantAlt se
    vier em @lid); sem participant, o proprio remoteJid do grupo."""
    participant = key.get("participant") if isinstance(key.get("participant"), str) else ""
    alt = key.get("participantAlt") if isinstance(key.get("participantAlt"), str) else ""
    remote_jid = key.get("remoteJid") if isinstance(key.get("remoteJid"), str) else ""
    return _com_numero_real(participant, alt) or remote_jid


def _extrair_texto(message: dict[str, Any] | None) -> str | None:
    """Tenta extrair texto plano de varios formatos comuns da Evolution v2."""
    if not isinstance(message, dict):
        return None
    if isinstance(message.get("conversation"), str):
        return message["conversation"]
    ext = message.get("extendedTextMessage")
    if isinstance(ext, dict) and isinstance(ext.get("text"), str):
        return ext["text"]
    # Legendas de midia (imagem, video, documento)
    for chave in ("imageMessage", "videoMessage", "documentMessage"):
        m = message.get(chave)
        if isinstance(m, dict) and isinstance(m.get("caption"), str):
            return m["caption"]
    return None


def _detectar_tipo_midia(message: dict[str, Any] | None) -> str:
    """Mapeia tipo da mensagem pra check constraint da tabela `mensagem`."""
    if not isinstance(message, dict):
        return "texto"
    if "conversation" in message or "extendedTextMessage" in message:
        return "texto"
    if "imageMessage" in message:
        return "imagem"
    if "videoMessage" in message:
        return "video"
    if "audioMessage" in message:
        return "audio"
    if "documentMessage" in message:
        return "documento"
    return "outro"


def _extrair_timestamp(raw: Any) -> datetime:
    """Converte messageTimestamp (segundos epoch) pra datetime UTC.

    Se ausente ou invalido, usa agora — preferimos gravar com timestamp aproximado
    a perder a mensagem por causa de campo malformado.
    """
    try:
        if isinstance(raw, (int, float)) and raw > 0:
            return datetime.fromtimestamp(int(raw), tz=timezone.utc)
        if isinstance(raw, str) and raw.isdigit():
            return datetime.fromtimestamp(int(raw), tz=timezone.utc)
    except (ValueError, OSError, OverflowError):
        pass
    return datetime.now(timezone.utc)
