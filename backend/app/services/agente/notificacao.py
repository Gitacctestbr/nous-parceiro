"""Envia alertas pro gestor por canais em cascata (Fatia 6b.4 + canal B).

Destinatario WhatsApp: env ALERT_WHATSAPP_NUMBER (sem `+`, formato 55XXXXXXXXXXX).

Ordem de canais (enviar_alerta_out_of_band, para no primeiro sucesso):
1. Instancia de alerta (chip B, env ALERT_EVOLUTION_INSTANCE, default
   nous-alerta): o alarme FORA da casa em chamas, envia mesmo com o chip
   principal caido. Env presente mas vazia = kill switch do canal.
2. Webhook ALERT_WEBHOOK_URL (ntfy.sh, Telegram bot, Slack, qualquer endpoint
   HTTP que aceite POST JSON {"text": ...}).
3. Chip principal: ultimo recurso. No cenario chip_desconectado falha
   naturalmente e o alerta fica pro retry.

Principios:
- Idempotente. Se `notificado_em` ja esta preenchido, retorna sem reenviar.
- Defensiva. Erro de envio NAO levanta excecao: vira log + retorno informativo.
  Alerta permanece com notificado_em=NULL pro renotificar_pendentes tentar
  de novo no proximo ciclo.
- Mensagem curta e pratica. Lembra o gestor do contexto sem precisar abrir nada.

Funcao publica: `notificar_alerta(alerta_id, db)` retorna ResultadoNotificacao.
"""
from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

import httpx
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.alerta_humano import AlertaHumano
from app.models.call import Call
from app.models.lead import Lead
from app.services import texto_humano
from app.services.whatsapp import (
    EvolutionClient,
    get_alert_evolution_client,
    nome_instancia_alerta,
)


logger = logging.getLogger("nous.agente.notificacao")


StatusNotificacao = Literal[
    "enviado",
    "ja_notificado",
    "sem_destinatario",
    "erro_envio",
    "alerta_nao_encontrado",
    "erro",
]


@dataclass
class ResultadoNotificacao:
    status: StatusNotificacao
    detalhe: str
    alerta_id: str | None = None
    wa_message_id: str | None = None
    mock: bool = False
    canal: str | None = None  # canal que entregou (ver CanalAlerta); None em falha


# Canais da cascata de alerta, na ordem tentada.
CanalAlerta = Literal["instancia_alerta", "webhook", "chip_principal", "nenhum"]


@dataclass
class ResultadoAlertaOOB:
    """Resultado de enviar_alerta_out_of_band. Sempre retornado (nunca raise)."""

    sucesso: bool
    canal: CanalAlerta
    wa_message_id: str | None
    mock: bool
    tentativas: list[str]  # trilha "canal: motivo", uma entrada por tentativa
    detalhe: str


# Texto curto e fácil de bater o olho. Mantém empresarial (sem `:`, `-`, `_`).
TITULOS_POR_TIPO: dict[str, str] = {
    "objecao": "Lead trouxe objeção",
    "pediu_humano": "Lead pediu falar com humano",
    "midia_nao_texto": "Lead mandou mídia (não texto)",
    "link_suspeito": "Lead mandou link suspeito",
    "cap_turnos": "Agente atingiu cap de turnos",
    "reagendamento_pediu_horario": "Lead pediu para remarcar",
    "no_show_marcado": "Call marcada como no show",
    "lead_perdido": "Lead perdido (10 tentativas esgotadas)",
    "lead_confirmou": "Lead confirmou presença",
    "pre_call_sem_confirmacao": "Call em 1h sem confirmação do lead",
    "lead_nao_entrou_grupo": "Lead não entrou no grupo",
    "chip_desconectado": "Chip do WhatsApp desconectado",
    "falha_envio_macro": "Falha definitiva no envio de macro",
    "falha_criacao_grupo": "Falha na criação/adoção do grupo",
    "falha_envio_remarcacao": "Falha definitiva no envio de remarcação",
    "falha_envio_lembrete": "Falha definitiva no envio de lembrete de convite",
    "outro": "Alerta",
}


def _destino() -> str:
    return (os.getenv("ALERT_WHATSAPP_NUMBER") or "").strip()


def _enviar_webhook_alerta(texto: str) -> str | None:
    """POST simples pra ALERT_WEBHOOK_URL (ntfy.sh, Telegram bot, Slack...).

    Retorna None em sucesso, str com o erro em falha. Nunca levanta. Mesma
    semantica do antigo chip_monitor._notificar_out_of_band, que virou o
    degrau 2 desta cadeia.
    """
    url = (os.getenv("ALERT_WEBHOOK_URL") or "").strip()
    if not url:
        return "ALERT_WEBHOOK_URL vazia"
    try:
        with httpx.Client(timeout=6.0) as client:
            r = client.post(url, json={"text": texto})
        logger.info("notificacao.oob.webhook.enviado status=%s", r.status_code)
        return None
    except httpx.HTTPError as e:
        return f"erro de rede: {e}"


def enviar_alerta_out_of_band(texto: str) -> ResultadoAlertaOOB:
    """Envia `texto` pelo primeiro canal que funcionar, na ordem:
    instancia de alerta (chip B), webhook, chip principal.

    Cada tentativa (ou pulo) entra na trilha `tentativas` como "canal: motivo".
    Falha de canal loga warning; falha total loga error (falha silenciosa e
    proibida). NUNCA levanta excecao.
    """
    tentativas: list[str] = []
    try:
        havia_canal_configurado = False
        destino = _destino()

        # Canal 1: instancia de alerta (chip B). O alarme FORA da casa em
        # chamas: envia mesmo com o chip principal caido.
        nome_b = nome_instancia_alerta()
        if not destino:
            tentativas.append("instancia_alerta: pulada (ALERT_WHATSAPP_NUMBER vazio)")
        elif nome_b == "":
            tentativas.append(
                "instancia_alerta: pulada (kill switch, ALERT_EVOLUTION_INSTANCE vazia)"
            )
        else:
            havia_canal_configurado = True
            envio = get_alert_evolution_client().send_text(destino, texto)
            if envio.erro is None:
                tentativas.append("instancia_alerta: ok")
                return ResultadoAlertaOOB(
                    sucesso=True,
                    canal="instancia_alerta",
                    wa_message_id=envio.wa_message_id,
                    mock=envio.mock,
                    tentativas=tentativas,
                    detalhe=f"enviado pela instancia {nome_b}",
                )
            tentativas.append(f"instancia_alerta: {envio.erro}")
            logger.warning(
                "notificacao.oob.instancia_alerta.falhou instancia=%s erro=%s",
                nome_b, envio.erro,
            )

        # Canal 2: webhook out-of-band (ALERT_WEBHOOK_URL).
        if not (os.getenv("ALERT_WEBHOOK_URL") or "").strip():
            tentativas.append("webhook: pulado (ALERT_WEBHOOK_URL vazia)")
        else:
            havia_canal_configurado = True
            erro_webhook = _enviar_webhook_alerta(texto)
            if erro_webhook is None:
                tentativas.append("webhook: ok")
                return ResultadoAlertaOOB(
                    sucesso=True,
                    canal="webhook",
                    wa_message_id=None,
                    mock=False,
                    tentativas=tentativas,
                    detalhe="enviado pelo webhook",
                )
            tentativas.append(f"webhook: {erro_webhook}")
            logger.warning("notificacao.oob.webhook.falhou erro=%s", erro_webhook)

        # Canal 3: chip principal, ultimo recurso. Cliente default registra na
        # janela anti-ban (correto: e o chip principal mesmo). No cenario
        # chip_desconectado vai falhar naturalmente, tudo bem.
        if not destino:
            tentativas.append("chip_principal: pulado (ALERT_WHATSAPP_NUMBER vazio)")
        else:
            havia_canal_configurado = True
            envio = EvolutionClient().send_text(destino, texto)
            if envio.erro is None:
                tentativas.append("chip_principal: ok")
                return ResultadoAlertaOOB(
                    sucesso=True,
                    canal="chip_principal",
                    wa_message_id=envio.wa_message_id,
                    mock=envio.mock,
                    tentativas=tentativas,
                    detalhe="enviado pelo chip principal",
                )
            tentativas.append(f"chip_principal: {envio.erro}")
            logger.warning(
                "notificacao.oob.chip_principal.falhou erro=%s", envio.erro,
            )

        # Nenhum canal funcionou.
        if havia_canal_configurado:
            logger.error(
                "notificacao.oob.falha_total tentativas=%s", " | ".join(tentativas),
            )
            return ResultadoAlertaOOB(
                sucesso=False,
                canal="nenhum",
                wa_message_id=None,
                mock=False,
                tentativas=tentativas,
                detalhe="todos os canais configurados falharam",
            )
        logger.error(
            "notificacao.oob.sem_canal_configurado texto=%r", texto[:80],
        )
        return ResultadoAlertaOOB(
            sucesso=False,
            canal="nenhum",
            wa_message_id=None,
            mock=False,
            tentativas=tentativas,
            detalhe="sem_canal_configurado",
        )
    except Exception as e:  # defesa final (padrao do modulo): nunca levanta
        logger.exception("notificacao.oob.erro_inesperado erro=%s", e)
        return ResultadoAlertaOOB(
            sucesso=False,
            canal="nenhum",
            wa_message_id=None,
            mock=False,
            tentativas=tentativas,
            detalhe=f"excecao: {type(e).__name__}: {e}",
        )


def _formatar_mensagem(
    alerta: AlertaHumano, call: Call | None, lead: Lead | None,
) -> str:
    """A mensagem que chega no celular do gestor. Sem uma palavra de maquina.

    Duas faxinas obrigatorias aqui (12/08/2026, print dele perguntando "o que
    esta acontecendo aqui?"):

    1. HORA EM BRASILIA. `data_hora` e gravada em UTC; imprimir o carimbo cru
       mostrava 18h00 pra call das 15h00 e ele conferia contra a agenda dele.
    2. SEM JARGAO. O `motivo` nasce de codigo (vinha com UUID da call, nome de
       coluna e nome de estado interno dentro). `texto_humano.sem_jargao` limpa
       no ULTIMO metro: o registro no banco continua tecnico pra auditoria, so
       a mensagem muda de vocabulario.
    """
    titulo = TITULOS_POR_TIPO.get(alerta.tipo, "Alerta")
    nome = (lead.nome if lead else "lead sem nome").strip()
    motivo = ""
    if isinstance(alerta.payload, dict):
        motivo = (alerta.payload.get("motivo") or "").strip()
    trecho_lead = ""
    if isinstance(alerta.payload, dict):
        trecho_lead = (alerta.payload.get("texto_lead") or alerta.payload.get("texto") or "").strip()

    linhas = [f"[Nous] {titulo}", f"Lead. {nome}"]
    if call:
        linhas.append(f"Call. {texto_humano.quando_br(call.data_hora)}")
    if motivo:
        linhas.append(f"Motivo. {texto_humano.sem_jargao(motivo)}")
    if trecho_lead:
        # corta em 120 chars pra não inundar
        trecho_curto = trecho_lead[:120] + ("..." if len(trecho_lead) > 120 else "")
        linhas.append(f"Trecho. {trecho_curto}")

    return "\n".join(linhas)


def marcar_avisado_por_outro_canal(
    db: Session, alerta: AlertaHumano, canal: str,
) -> bool:
    """Carimba o alerta como JA avisado porque outra mensagem ja contou o fato.

    Existe por causa de um defeito de 12/08/2026: as 08h55 o gestor recebia
    DUAS mensagens no mesmo minuto sobre a mesma call. A primeira era a ficha
    do veredito (a util: diz o que aconteceu e traz o codigo pra agir); a
    segunda era este alerta, entregue segundos depois pelo `renotificar_pendentes`
    (que varre alerta com `notificado_em` NULL a cada ciclo de 30s). O cron ja
    pulava a notificacao quando a ficha saia, mas ninguem carimbava o alerta,
    entao o retry o pegava do chao e repetia o fato com outras palavras.

    A regra da casa e uma mensagem por CAUSA, nunca uma por sintoma. Quem
    sobrevive e a ficha: ela e a unica que ele consegue RESPONDER.

    So cala quando o outro canal fala com o MESMO numero. Se um dia o alerta
    for pra um grupo de plantao e a ficha continuar indo pro celular dele,
    calar aqui abriria um buraco no plantao. NUNCA levanta.
    """
    try:
        if alerta.notificado_em is not None:
            return False
        if not _mesmo_destino_do_operador():
            logger.info(
                "notificacao.nao_silenciada alerta=%s canal=%s "
                "(destino do alerta e do operador sao diferentes)",
                alerta.id, canal,
            )
            return False
        alerta.notificado_em = datetime.now(timezone.utc)
        payload = dict(alerta.payload) if isinstance(alerta.payload, dict) else {}
        payload["avisado_por"] = canal
        alerta.payload = payload
        db.commit()
        logger.info(
            "notificacao.silenciada_por_outro_canal alerta=%s canal=%s", alerta.id, canal,
        )
        return True
    except Exception as e:  # nunca derruba o caller (cron diario)
        logger.exception(
            "notificacao.silenciar_erro alerta=%s canal=%s erro=%s",
            getattr(alerta, "id", "?"), canal, e,
        )
        try:
            db.rollback()
        except Exception:
            pass
        return False


def _mesmo_destino_do_operador() -> bool:
    """O chip B do operador fala com o mesmo numero do alerta?

    Sao duas envs de proposito (`OPERADOR_NUMERO` e `ALERT_WHATSAPP_NUMBER`):
    hoje o numero e o mesmo, mas nao e a mesma decisao. Comparo por digito,
    porque uma escrita com `+55` e outra sem nao pode virar mensagem duplicada.
    """
    try:
        from app.services.operador import saida

        do_operador = saida.numero_operador()
    except Exception:  # operador ausente ou quebrado: nao cala ninguem
        return False
    do_alerta = "".join(c for c in _destino() if c.isdigit())
    return bool(do_operador) and do_operador == do_alerta


def notificar_alerta(
    alerta_id: uuid.UUID | str,
    db: Session | None = None,
) -> ResultadoNotificacao:
    """Envia o alerta pro WhatsApp do gestor. Idempotente e defensiva."""
    own_db = db is None
    if own_db:
        db = SessionLocal()

    try:
        # Lock da linha (QA 05/11/2026): a chamada inline de quem criou o
        # alerta e o `renotificar_pendentes` do ciclo de 30 s podiam ler
        # `notificado_em IS NULL` ao mesmo tempo e mandar o aviso duas vezes.
        # Serializado aqui, o segundo ve o carimbo e devolve ja_notificado.
        try:
            # populate_existing: sem isso o lock e decorativo, a instancia ja
            # carregada na sessao nao recarregaria o notificado_em do outro lado.
            alerta = db.get(
                AlertaHumano, alerta_id,
                populate_existing=True, with_for_update={"of": AlertaHumano},
            )
        except Exception:
            # sqlite dos testes e sessoes sem transacao: segue sem lock.
            alerta = db.get(AlertaHumano, alerta_id)
        if alerta is None:
            logger.warning("notificacao.alerta_nao_encontrado id=%s", alerta_id)
            return ResultadoNotificacao(
                status="alerta_nao_encontrado",
                detalhe=f"alerta_id {alerta_id} nao existe",
            )

        if alerta.notificado_em is not None:
            return ResultadoNotificacao(
                status="ja_notificado",
                detalhe=f"notificado_em={alerta.notificado_em.isoformat()}",
                alerta_id=str(alerta.id),
            )

        # Sem numero E sem webhook nao ha canal nenhum: nem adianta montar o
        # texto. Com so o webhook configurado o alerta SAI (antes o check
        # ignorava o webhook e retornava sem_destinatario).
        if not _destino() and not (os.getenv("ALERT_WEBHOOK_URL") or "").strip():
            logger.error(
                "notificacao.sem_destinatario ALERT_WHATSAPP_NUMBER e ALERT_WEBHOOK_URL vazios"
            )
            return ResultadoNotificacao(
                status="sem_destinatario",
                detalhe="nenhum canal configurado (ALERT_WHATSAPP_NUMBER e ALERT_WEBHOOK_URL vazios)",
                alerta_id=str(alerta.id),
            )

        call = db.get(Call, alerta.call_id) if alerta.call_id else None
        lead = db.get(Lead, call.lead_id) if call else None

        texto = _formatar_mensagem(alerta, call, lead)

        resultado = enviar_alerta_out_of_band(texto)

        if not resultado.sucesso:
            logger.error(
                "notificacao.erro_envio alerta=%s tentativas=%s",
                alerta.id, " | ".join(resultado.tentativas),
            )
            return ResultadoNotificacao(
                status="erro_envio",
                detalhe=f"todos os canais falharam: {' | '.join(resultado.tentativas)}",
                alerta_id=str(alerta.id),
                mock=resultado.mock,
                canal=resultado.canal,
            )

        # Sucesso em QUALQUER canal marca notificado_em (idempotencia
        # preservada); falha total deixa NULL e o renotificar_pendentes
        # tenta de novo no proximo ciclo.
        alerta.notificado_em = datetime.now(timezone.utc)
        db.commit()
        logger.info(
            "notificacao.enviada alerta=%s tipo=%s canal=%s mock=%s",
            alerta.id, alerta.tipo, resultado.canal, resultado.mock,
        )
        return ResultadoNotificacao(
            status="enviado",
            detalhe=f"canal={resultado.canal} mock={resultado.mock}",
            alerta_id=str(alerta.id),
            wa_message_id=resultado.wa_message_id,
            mock=resultado.mock,
            canal=resultado.canal,
        )

    except Exception as e:  # defesa final
        logger.exception("notificacao.erro_inesperado alerta=%s erro=%s", alerta_id, e)
        try:
            db.rollback()
        except Exception:
            pass
        return ResultadoNotificacao(
            status="erro",
            detalhe=f"excecao: {type(e).__name__}: {e}",
            alerta_id=str(alerta_id),
        )
    finally:
        if own_db:
            db.close()


def renotificar_pendentes(cap: int = 3, db: Session | None = None) -> int:
    """Retry das notificacoes que falharam (o retry prometido no cabecalho).

    Alerta criado com o chip caido ficava com notificado_em=NULL pra sempre —
    sumia do canal sem ninguem saber (incidente 2026-07-06). Este job roda no
    _job_dispatcher SOMENTE com chip online: pega os mais antigos nao
    notificados (ultimos 7 dias, nao resolvidos), max `cap` por ciclo pra nao
    estourar a janela anti-ban. Idempotente via notificado_em.
    """
    from datetime import timedelta

    from sqlalchemy import select as _select

    # Sem NENHUM canal configurado (nem numero de destino, nem webhook),
    # notificar_alerta sempre retorna 'sem_destinatario' e o loop tentaria o
    # mesmo alerta orfao a cada ciclo de 30s (ruido puro). O check espelha o
    # de notificar_alerta: com destino OU webhook a cadeia de canais de
    # enviar_alerta_out_of_band tem pra onde ir e o retry volta a rodar.
    if not _destino() and not (os.getenv("ALERT_WEBHOOK_URL") or "").strip():
        return 0

    own_db = db is None
    if own_db:
        db = SessionLocal()
    try:
        corte = datetime.now(timezone.utc) - timedelta(days=7)
        pendentes = list(
            db.scalars(
                _select(AlertaHumano)
                .where(
                    AlertaHumano.notificado_em.is_(None),
                    AlertaHumano.resolvido_em.is_(None),
                    AlertaHumano.created_at >= corte,
                )
                .order_by(AlertaHumano.created_at.asc())
                .limit(cap)
            )
        )
        enviados = 0
        for alerta in pendentes:
            r = notificar_alerta(alerta.id, db=db)
            if r.status == "enviado":
                enviados += 1
            else:
                # Falhou de novo (ex.: chip caiu no meio) — para o lote; o
                # proximo ciclo tenta de novo do comeco.
                logger.warning(
                    "notificacao.retry_parou alerta=%s status=%s", alerta.id, r.status,
                )
                break
        if enviados:
            logger.info("notificacao.retry_enviados qtd=%d", enviados)
        return enviados
    except Exception as e:  # defensivo — job de retry nunca derruba o ciclo
        logger.exception("notificacao.retry.erro_inesperado erro=%s", e)
        return 0
    finally:
        if own_db:
            db.close()
