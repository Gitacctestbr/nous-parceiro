"""Núcleo do agente conversacional autônomo (Fatia 6b.2.c).

Ponto de entrada único: `processar_inbound(mensagem_id, db)`.

Nesta fatia (c), o agente ainda NÃO chama Claude — só:
1) roda triggers determinísticos (escalonamento óbvio antes de gastar token);
2) se escalou, cria `alerta_humano`;
3) se não escalou, marca como "agente responderia" (placeholder pro 6b.2.d
   que vai plugar o Claude).

Kill switch:
    AGENTE_AUTOPILOT_ATIVO env (default OFF). Controla SO o ramo "agente
    responderia" — triggers de escalonamento rodam SEMPRE, mesmo desligado.
    Razão: triggers detectam casos onde silêncio é prejudicial (objeção,
    pediu humano, mídia). Sandbox precisa ver esses alertas.

O MODO SOMBRA DEIXOU DE SER UM RALO (decisão do gestor, 06/08/2026):
    Até aqui, em shadow mode a resposta gerada pelo Claude era logada e
    MORRIA: não ia pro lead e não chegava no gestor. Trabalho pago, jogado
    fora, e ele sem saber que existia uma resposta pronta.

    Agora a resposta gerada vira uma AÇÃO PENDENTE de aprovação: o gestor
    recebe a ficha no chip B e, se ele responder `confirmo CÓDIGO`, o SISTEMA
    envia pelo chip A. Sem confirmação, nada acontece: exatamente como antes.

    O que NÃO mudou (de propósito): shadow mode continua não enviando sozinho;
    o cap de turnos, os triggers de escalonamento e o kill switch
    AGENTE_AUTOPILOT_ATIVO seguem idênticos. Mudou SÓ o destino da resposta
    gerada: antes o log, agora a ficha.

    `OPERADOR_APROVA_RESPOSTA=false` volta ao comportamento antigo (resposta
    só no log) sem deploy. Com o operador desligado (`OPERADOR_ATIVO`), nada
    é enviado e o fluxo é o de sempre.

    ⚠️ DEPENDÊNCIA: a ficha usa o verbo `aprovar_resposta_lead` do registry do
    operador (`services/operador/portao.REGISTRY`), implementado pela tarefa
    irmã. Enquanto ele não existir, o gestor recebe a resposta em texto (pra
    copiar e colar na mão), sem código e sem poder de execução.

Princípios (CLAUDE.md):
- NUNCA levanta exceção — qualquer erro vira log + dataclass com decisao='erro'.
- Idempotente: rodar 2x pra mesma mensagem nao deve criar 2 alertas.
  Garantia: marcamos via mensagem_disparo_id; antes de criar, checa se já
  existe alerta com mesma mensagem_disparo_id.
- Sessão SQLAlchemy: aceita `db` ou abre a própria (BackgroundTask do FastAPI
  não reusa sessão do request).
"""
from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from datetime import datetime, timezone

from app.database import SessionLocal
from app.models.alerta_humano import AlertaHumano
from app.models.call import Call, ESTADOS_TERMINAIS_NAO_DISPARA
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lead import Lead
from app.models.mensagem import Mensagem
from app.services.agente.claude_client import decidir_resposta
from app.services.agente.contexto import (
    contar_turnos_agente,
    montar_dados_call,
    montar_historico,
)
from app.services.agente.notificacao import notificar_alerta
from app.services.agente.triggers import detectar_escalonamento
from app.services.lembretes_convite import pausar_lembretes as pausar_lembretes_convite
from app.services.scheduler.remarcacao_loop import pausar_cadencia_do_lead
from app.services.whatsapp import EvolutionClient
from app.models.lembrete_convite import LembreteConvite
from sqlalchemy import func as sa_func


CAP_TURNOS_DEFAULT = 6

# Verbo (registry do operador) que envia pro lead a resposta aprovada. Vive na
# tarefa irmã; ausente, o shadow mode manda a resposta em texto pro gestor.
VERBO_APROVAR_RESPOSTA = "aprovar_resposta_lead"


def _notificar_seguro(alerta_id, db) -> None:
    """Notifica o gestor via WhatsApp. NUNCA propaga exceção pro caller.

    Falha aqui só vira WARN — alerta permanece notificado_em=NULL pra retry
    futuro. NÃO bloqueia o retorno do processamento principal.
    """
    try:
        r = notificar_alerta(alerta_id, db=db)
        if r.status not in ("enviado", "ja_notificado"):
            logger.warning(
                "agente.notificacao.falhou alerta=%s status=%s detalhe=%s",
                alerta_id, r.status, r.detalhe,
            )
    except Exception as e:  # paranoia — notificar_alerta já é defensiva
        logger.exception(
            "agente.notificacao.excecao_inesperada alerta=%s erro=%s",
            alerta_id, e,
        )


logger = logging.getLogger("nous.agente")


Decisao = Literal[
    "escalou",            # criou alerta_humano (trigger deterministico OU escalar do Claude)
    "responderia",        # Claude gerou resposta — em shadow mode NÃO envia
    "enviou",             # agente respondeu de fato via Evolution (mock ou real)
    "desligado",          # autopilot OFF, agente fica em silencio
    "duplicado",          # mensagem ja processada (alerta ja existe)
    "skipped",            # nao e mensagem de lead processavel
    "erro",               # excecao capturada
]


@dataclass
class ResultadoAgente:
    decisao: Decisao
    motivo: str
    tipo_alerta: str | None = None
    alerta_id: str | None = None
    mensagem_id: str | None = None
    call_id: str | None = None
    resposta_gerada: str | None = None
    veredito: str | None = None
    # Shadow mode: o que aconteceu com a resposta gerada ("ficha ABCD",
    # "texto", ou None quando ela ficou só no log, como era até 06/08).
    aprovacao: str | None = None
    tokens_input: int = 0
    tokens_output: int = 0
    tokens_cache_read: int = 0
    modelo: str | None = None


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in {"1", "true", "yes", "on", "sim"}


def _autopilot_ativo() -> bool:
    return _truthy(os.getenv("AGENTE_AUTOPILOT_ATIVO"))


def _shadow_mode() -> bool:
    """Default TRUE — agente NUNCA envia até flip explícito (6b.2.e)."""
    raw = os.getenv("AGENTE_SHADOW_MODE")
    if raw is None:
        return True
    return _truthy(raw)


def _cap_turnos() -> int:
    try:
        return int(os.getenv("AGENTE_CAP_TURNOS") or CAP_TURNOS_DEFAULT)
    except ValueError:
        return CAP_TURNOS_DEFAULT


def _aprovacao_ativa() -> bool:
    """True (default) = resposta gerada em shadow mode vira ficha pro gestor.

    Env `OPERADOR_APROVA_RESPOSTA`. Ausente ou vazia = ligado. `false` volta ao
    comportamento antigo (a resposta morre no log) sem precisar de deploy.
    """
    raw = os.getenv("OPERADOR_APROVA_RESPOSTA")
    if raw is None or not raw.strip():
        return True
    return _truthy(raw)


def _encaminhar_para_aprovacao(
    db,
    call: Call,
    lead: Lead,
    msg_inbound: Mensagem,
    decisao_claude,
    veredito: str | None,
    motivo_pausa: str | None = None,
) -> str | None:
    """Shadow mode: transforma a resposta gerada em ficha de aprovação no chip B.

    Devolve `"ficha ABCD"`, `"texto"` (verbo ainda não registrado, foi só pra
    copiar e colar) ou `None` (nada saiu: aprovação desligada, operador
    desligado, canal trancado ou resposta vazia).

    NUNCA levanta e NUNCA envia nada pro lead: quem envia é o verbo, depois do
    `confirmo CÓDIGO`. Import preguiçoso porque o operador é módulo novo e o
    agente não pode morrer por causa dele.
    """
    texto_gerado = (getattr(decisao_claude, "texto", "") or "").strip()
    if not texto_gerado or not _aprovacao_ativa():
        return None

    try:
        from app.services.operador import core as operador_core
        from app.services.operador import portao, saida
    except Exception as e:
        logger.warning("agente.aprovacao.operador_indisponivel call=%s erro=%s", call.id, e)
        return None

    try:
        if not operador_core.operador_ativo():
            return None
        if portao.canal_trancado(db):
            logger.info("agente.aprovacao.canal_trancado call=%s", call.id)
            return None

        nome = (lead.nome or "").strip() or "lead sem nome"
        payload = {
            "call_id": str(call.id),
            "lead_id": str(lead.id),
            "nome_lead": nome,
            "mensagem_inbound_id": str(msg_inbound.id),
            "canal": msg_inbound.canal,
            "texto": texto_gerado,
            "veredito": veredito,
            "motivo_pausa": motivo_pausa,
            "modelo": getattr(decisao_claude, "modelo", None),
            "origem": "agente_shadow_mode",
            "gerada_em": datetime.now(timezone.utc).isoformat(),
        }

        if VERBO_APROVAR_RESPOSTA in portao.REGISTRY:
            # Sugestão velha da MESMA call morre antes de nascer a nova. Duas
            # razões: o lead já falou de novo (aprovar a antiga mandaria uma
            # resposta fora de hora pra ele), e o portão só aceita 5 fichas
            # abertas, então um lead tagarela travaria as fichas de todo o resto.
            try:
                for antiga in portao.listar_pendentes(db):
                    if antiga.verbo == VERBO_APROVAR_RESPOSTA and str(antiga.alvo_id) == str(call.id):
                        portao.cancelar(db, antiga.codigo)
                        logger.info(
                            "agente.aprovacao.ficha_antiga_cancelada call=%s codigo=%s",
                            call.id, antiga.codigo,
                        )
            except Exception as e:
                logger.warning("agente.aprovacao.limpeza_falhou call=%s erro=%s", call.id, e)

            try:
                ficha = portao.abrir_acao(
                    db, VERBO_APROVAR_RESPOSTA, payload=payload, alvo_id=str(call.id),
                )
                if saida.responder(ficha.texto, contexto="ficha_aprovar_resposta"):
                    logger.info(
                        "agente.aprovacao.ficha call=%s msg=%s codigo=%s",
                        call.id, msg_inbound.id, ficha.codigo,
                    )
                    return f"ficha {ficha.codigo}"
                # Ficha aberta e mensagem não entregue: mata a ficha, senão fica
                # um código vivo que o gestor nunca viu.
                portao.cancelar(db, ficha.codigo)
                logger.warning(
                    "agente.aprovacao.ficha_nao_entregue call=%s codigo=%s",
                    call.id, ficha.codigo,
                )
                return None
            except Exception as e:
                # Teto de fichas abertas, banco fora: cai no texto puro em vez
                # de perder a resposta.
                logger.warning("agente.aprovacao.ficha_falhou call=%s erro=%s", call.id, e)

        # Sem verbo registrado: informa, não executa. O texto gerado nasceu de
        # uma conversa com o lead, então vai CITADO (trava 5 do catálogo).
        # Limite maior que os 120 padrão de propósito: aqui a citação existe pra
        # ser copiada e colada, e o que defende não é o corte, é o `citar()`:
        # ele neutraliza `[Nous]` e achata pra uma linha, então a sugestão não
        # consegue se passar por mensagem nova do sistema.
        entregue = saida.responder(
            f"{saida.PREFIXO_SISTEMA} {nome} respondeu e eu tenho uma resposta pronta.\n"
            f"Sugestão: {saida.citar(texto_gerado, 400)}\n"
            "Não mandei nada. Se quiser usar, copie e cole.",
            contexto="aprovar_resposta_sem_verbo",
        )
        return "texto" if entregue else None
    except Exception as e:
        logger.exception("agente.aprovacao.erro call=%s erro=%s", call.id, e)
        try:
            db.rollback()
        except Exception:
            pass
        return None


def processar_inbound(
    mensagem_id: uuid.UUID | str,
    db: Session | None = None,
) -> ResultadoAgente:
    """Decide o que o agente faz com uma mensagem inbound recém-gravada.

    Fluxo:
      1. Carrega Mensagem; valida que é inbound de lead.
      2. Idempotência: se já existe alerta com mensagem_disparo_id=msg.id, sai.
      3. Roda triggers de escalonamento (objecao/pediu_humano/midia/link).
      4. Se escalou → cria AlertaHumano + commit + return 'escalou'.
      5. Se NÃO escalou:
            autopilot ON  → return 'agente_responderia' (placeholder 6b.2.d)
            autopilot OFF → return 'desligado'
    """
    own_db = db is None
    if own_db:
        db = SessionLocal()

    try:
        msg = db.get(Mensagem, mensagem_id) if mensagem_id else None
        if msg is None:
            logger.warning("agente.msg_nao_encontrada mensagem_id=%s", mensagem_id)
            return ResultadoAgente(
                decisao="skipped", motivo="mensagem nao encontrada",
                mensagem_id=str(mensagem_id),
            )

        if msg.direcao != "inbound" or msg.origem != "lead":
            return ResultadoAgente(
                decisao="skipped",
                motivo=f"nao e inbound de lead (direcao={msg.direcao}, origem={msg.origem})",
                mensagem_id=str(msg.id),
                call_id=str(msg.call_id),
            )

        call = db.get(Call, msg.call_id)
        if call is None:
            logger.error("agente.call_nao_encontrada mensagem=%s call=%s", msg.id, msg.call_id)
            return ResultadoAgente(
                decisao="erro", motivo="call associada nao encontrada",
                mensagem_id=str(msg.id), call_id=str(msg.call_id),
            )

        # Pausa a cadencia de remarcacao (idempotente) de TODA call do lead com
        # cobranca armada, nao so da call que ficou com o inbound. Roda ANTES do
        # guard de pausa e dos triggers (QA 05/11/2026): com a call pausada o
        # inbound era engolido e, ao retomar, a D2 saia pra quem ja tinha
        # respondido; e com o lead remarcado numa call nova, o inbound caia na
        # call nova e a regua da call antiga seguia cobrando.
        pausar_cadencia_do_lead(call.lead_id, call.id, db)

        # Botao panico do gestor (pausa total): agente fica em silencio completo.
        # NAO escala nem alerta — gestor ja clicou pausar e esta ciente. Quando
        # /retomar-envios, novas inbounds voltam ao fluxo normal.
        if call.envios_pausados_em is not None:
            logger.info(
                "agente.skip_pausada call=%s msg=%s desde=%s",
                call.id, msg.id, call.envios_pausados_em,
            )
            return ResultadoAgente(
                decisao="desligado",
                motivo=f"envios pausados pelo gestor desde {call.envios_pausados_em.isoformat()}",
                mensagem_id=str(msg.id), call_id=str(call.id),
            )

        # Idempotência: já alertou por esta mensagem? sai como duplicado.
        alerta_existente = db.scalar(
            select(AlertaHumano).where(AlertaHumano.mensagem_disparo_id == msg.id).limit(1)
        )
        if alerta_existente is not None:
            return ResultadoAgente(
                decisao="duplicado",
                motivo=f"alerta {alerta_existente.id} ja existe pra esta mensagem",
                tipo_alerta=alerta_existente.tipo,
                alerta_id=str(alerta_existente.id),
                mensagem_id=str(msg.id), call_id=str(call.id),
            )

        # Call em estado terminal (call_realizada/cancelada): agente NAO responde.
        # Mas lead voltando apos call encerrada pode ser oportunidade real — cria
        # 1 alerta `pediu_humano` por call (idempotente pela fonte) pra gestor ver.
        # NAO roda triggers nem chama Claude — contexto totalmente diferente.
        # Call RETROATIVA (migration 021) entra no mesmo guard mesmo em no_show:
        # ela nunca teve fluxo no Nous (sem grupo, sem cadencia) — o agente nao
        # tem contexto pra conversar por ela, so alerta o humano.
        if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA or call.origem_registro == "retroativo":
            alerta_aberto = db.scalar(
                select(AlertaHumano).where(
                    AlertaHumano.call_id == call.id,
                    AlertaHumano.tipo == "pediu_humano",
                    AlertaHumano.resolvido_em.is_(None),
                    AlertaHumano.payload["fonte"].astext == "call_em_estado_terminal",
                ).limit(1)
            )
            if alerta_aberto is None:
                alerta = AlertaHumano(
                    call_id=call.id,
                    tipo="pediu_humano",
                    mensagem_disparo_id=msg.id,
                    payload={
                        "motivo": (
                            f"Lead respondeu mas a call esta em estado '{call.estado}'. "
                            "Atender manualmente — agente nao responde call encerrada."
                        ),
                        "texto_lead": msg.texto,
                        "canal": msg.canal,
                        "fonte": "call_em_estado_terminal",
                        "estado_call": call.estado,
                    },
                )
                db.add(alerta)
                db.commit()
                db.refresh(alerta)
                _notificar_seguro(alerta.id, db)
                logger.info(
                    "agente.skip_call_encerrada call=%s msg=%s estado=%s alerta=%s",
                    call.id, msg.id, call.estado, alerta.id,
                )
                return ResultadoAgente(
                    decisao="escalou",
                    motivo=f"call em estado '{call.estado}' — atender manual",
                    tipo_alerta="pediu_humano", alerta_id=str(alerta.id),
                    mensagem_id=str(msg.id), call_id=str(call.id),
                )
            logger.info(
                "agente.skip_call_encerrada.alerta_ja_aberto call=%s msg=%s estado=%s alerta=%s",
                call.id, msg.id, call.estado, alerta_aberto.id,
            )
            return ResultadoAgente(
                decisao="duplicado",
                motivo=f"call em estado '{call.estado}'; alerta {alerta_aberto.id} ja aberto",
                tipo_alerta="pediu_humano", alerta_id=str(alerta_aberto.id),
                mensagem_id=str(msg.id), call_id=str(call.id),
            )

        # Triggers — barato, sempre roda
        trig = detectar_escalonamento(msg.texto, msg.tipo_midia)

        if trig.escalonar:
            alerta = AlertaHumano(
                call_id=call.id,
                tipo=trig.tipo,
                mensagem_disparo_id=msg.id,
                payload={
                    "motivo": trig.motivo,
                    "trecho": trig.trecho,
                    "texto": msg.texto,
                    "canal": msg.canal,
                    "tipo_midia": msg.tipo_midia,
                    "fonte": "triggers_deterministicos",
                },
            )
            db.add(alerta)
            db.commit()
            db.refresh(alerta)
            _notificar_seguro(alerta.id, db)
            logger.info(
                "agente.escalou call=%s msg=%s tipo=%s motivo=%s",
                call.id, msg.id, trig.tipo, trig.motivo,
            )
            return ResultadoAgente(
                decisao="escalou", motivo=trig.motivo,
                tipo_alerta=trig.tipo, alerta_id=str(alerta.id),
                mensagem_id=str(msg.id), call_id=str(call.id),
            )

        # Botao do gestor: agente Claude desligado SO pra essa call.
        # Macros/lembretes/remarcacao seguem normais (responsabilidade do dispatcher).
        # Triggers ja rodaram acima — casos criticos (objecao, midia, pediu humano)
        # ja escalaram. Aqui sao mensagens "normais" que o Claude responderia.
        # Cria 1 alerta humano por call (idempotente: nao duplica enquanto aberto).
        if call.agente_desativado_em is not None:
            alerta_aberto = db.scalar(
                select(AlertaHumano).where(
                    AlertaHumano.call_id == call.id,
                    AlertaHumano.tipo == "pediu_humano",
                    AlertaHumano.resolvido_em.is_(None),
                    AlertaHumano.payload["fonte"].astext == "agente_desativado_por_call",
                ).limit(1)
            )
            if alerta_aberto is None:
                alerta = AlertaHumano(
                    call_id=call.id,
                    tipo="pediu_humano",
                    mensagem_disparo_id=msg.id,
                    payload={
                        "motivo": (
                            "Lead respondeu mas o Claude esta desligado nesta call. "
                            "Responda manualmente pelo WhatsApp."
                        ),
                        "texto_lead": msg.texto,
                        "canal": msg.canal,
                        "fonte": "agente_desativado_por_call",
                        "agente_desativado_em": call.agente_desativado_em.isoformat(),
                    },
                )
                db.add(alerta)
                db.commit()
                db.refresh(alerta)
                _notificar_seguro(alerta.id, db)
                logger.info(
                    "agente.desligado_por_call call=%s msg=%s alerta_criado=%s",
                    call.id, msg.id, alerta.id,
                )
                return ResultadoAgente(
                    decisao="escalou",
                    motivo="Claude desligado nesta call — atender manual",
                    tipo_alerta="pediu_humano", alerta_id=str(alerta.id),
                    mensagem_id=str(msg.id), call_id=str(call.id),
                )
            logger.info(
                "agente.desligado_por_call.alerta_ja_aberto call=%s msg=%s alerta=%s",
                call.id, msg.id, alerta_aberto.id,
            )
            return ResultadoAgente(
                decisao="duplicado",
                motivo=f"agente desligado nesta call; alerta {alerta_aberto.id} ja aberto",
                tipo_alerta="pediu_humano", alerta_id=str(alerta_aberto.id),
                mensagem_id=str(msg.id), call_id=str(call.id),
            )

        # Não escalou pelo trigger — caminho do agente conversacional
        if not _autopilot_ativo():
            logger.info(
                "agente.desligado call=%s msg=%s — AGENTE_AUTOPILOT_ATIVO=false; lead em silencio",
                call.id, msg.id,
            )
            return ResultadoAgente(
                decisao="desligado",
                motivo="AGENTE_AUTOPILOT_ATIVO=false; agente nao responde nem alerta",
                mensagem_id=str(msg.id), call_id=str(call.id),
            )

        # Cap de turnos — economia de token: checa ANTES de chamar Claude
        cap = _cap_turnos()
        turnos = contar_turnos_agente(call.id, db)
        if turnos >= cap:
            alerta = AlertaHumano(
                call_id=call.id,
                tipo="cap_turnos",
                mensagem_disparo_id=msg.id,
                payload={
                    "motivo": f"agente atingiu cap de {cap} turnos sem resolver",
                    "turnos_acumulados": turnos,
                    "texto_lead": msg.texto,
                    "fonte": "cap_turnos_check",
                },
            )
            db.add(alerta)
            db.commit()
            db.refresh(alerta)
            _notificar_seguro(alerta.id, db)
            logger.info(
                "agente.cap_atingido call=%s msg=%s turnos=%d cap=%d",
                call.id, msg.id, turnos, cap,
            )
            return ResultadoAgente(
                decisao="escalou",
                motivo=f"cap de {cap} turnos atingido (turnos={turnos})",
                tipo_alerta="cap_turnos", alerta_id=str(alerta.id),
                mensagem_id=str(msg.id), call_id=str(call.id),
            )

        # Monta contexto e chama Claude
        lead = db.get(Lead, call.lead_id)
        if lead is None:
            logger.error("agente.lead_nao_encontrado call=%s lead=%s", call.id, call.lead_id)
            return ResultadoAgente(
                decisao="erro", motivo="lead da call nao encontrado",
                mensagem_id=str(msg.id), call_id=str(call.id),
            )

        # Conta lembretes pendentes pra avisar o Claude que pode pausar
        lembretes_pendentes = db.scalar(
            select(sa_func.count(LembreteConvite.id)).where(
                LembreteConvite.call_id == call.id,
                LembreteConvite.estado == "pendente",
            )
        ) or 0
        dados_call = montar_dados_call(call, lead, lembretes_pendentes=lembretes_pendentes)
        # Histórico anterior (sem a inbound atual) + acrescenta ela como última msg.
        # Garante que role[-1]='user' independentemente de timestamps fora de ordem.
        hist = montar_historico(call.id, db, limite=30, excluir_mensagem_id=msg.id)
        hist_anthropic = [{"role": h.role, "content": h.content} for h in hist]
        texto_atual = (msg.texto or "").strip() or f"[mídia: {msg.tipo_midia}]"
        hist_anthropic.append({"role": "user", "content": texto_atual})

        decisao_claude = decidir_resposta(
            dados_call, hist_anthropic,
            tem_lembretes_pendentes=lembretes_pendentes > 0,
        )

        if decisao_claude.tool == "erro":
            logger.error(
                "agente.claude.erro call=%s msg=%s erro=%s",
                call.id, msg.id, decisao_claude.erro,
            )
            # Falha do Claude → escala como 'outro' pra humano olhar
            alerta = AlertaHumano(
                call_id=call.id,
                tipo="outro",
                mensagem_disparo_id=msg.id,
                payload={
                    "motivo": f"falha ao gerar resposta: {decisao_claude.erro}",
                    "texto_lead": msg.texto,
                    "fonte": "claude_erro",
                    "modelo": decisao_claude.modelo,
                },
            )
            db.add(alerta)
            db.commit()
            db.refresh(alerta)
            _notificar_seguro(alerta.id, db)
            return ResultadoAgente(
                decisao="escalou",
                motivo=f"Claude falhou: {decisao_claude.erro}",
                tipo_alerta="outro", alerta_id=str(alerta.id),
                mensagem_id=str(msg.id), call_id=str(call.id),
                modelo=decisao_claude.modelo,
            )

        if decisao_claude.tool == "escalar":
            alerta = AlertaHumano(
                call_id=call.id,
                tipo=decisao_claude.tipo_escalar or "outro",
                mensagem_disparo_id=msg.id,
                payload={
                    "motivo": decisao_claude.motivo_escalar,
                    "texto_lead": msg.texto,
                    "fonte": "claude_decidiu_escalar",
                    "modelo": decisao_claude.modelo,
                    "tokens": {
                        "input": decisao_claude.tokens_input,
                        "output": decisao_claude.tokens_output,
                        "cache_read": decisao_claude.tokens_cache_read,
                    },
                },
            )
            db.add(alerta)
            db.commit()
            db.refresh(alerta)
            _notificar_seguro(alerta.id, db)
            logger.info(
                "agente.claude.escalou call=%s msg=%s tipo=%s motivo=%s",
                call.id, msg.id, decisao_claude.tipo_escalar, decisao_claude.motivo_escalar,
            )
            return ResultadoAgente(
                decisao="escalou",
                motivo=decisao_claude.motivo_escalar or "",
                tipo_alerta=decisao_claude.tipo_escalar, alerta_id=str(alerta.id),
                mensagem_id=str(msg.id), call_id=str(call.id),
                modelo=decisao_claude.modelo,
                tokens_input=decisao_claude.tokens_input,
                tokens_output=decisao_claude.tokens_output,
                tokens_cache_read=decisao_claude.tokens_cache_read,
            )

        # tool == "responder_e_pausar_convite"
        if decisao_claude.tool == "responder_e_pausar_convite":
            # 1. pausa lembretes (idempotente — se nao houver pendentes, no-op)
            try:
                pausados = pausar_lembretes_convite(
                    call.id, db, motivo=decisao_claude.motivo_pausa or "agente_pausou",
                )
                logger.info(
                    "agente.pausou_convite call=%s pausados=%d motivo=%s",
                    call.id, pausados, decisao_claude.motivo_pausa,
                )
            except Exception as e:
                logger.exception("agente.pausa_convite_erro call=%s erro=%s", call.id, e)

            # 2. envia a mensagem (mesmo caminho que responder, mas marca veredito='ambiguo'
            # — lead disse que vai entrar depois, ainda nao confirmou a call em si)
            if _shadow_mode():
                logger.info(
                    "agente.shadow.responder_e_pausar call=%s texto=%r",
                    call.id, (decisao_claude.texto or "")[:120],
                )
                # A resposta NAO morre mais aqui: vira ficha de aprovacao no
                # chip B. Continua sem enviar nada pro lead sozinha.
                aprovacao = _encaminhar_para_aprovacao(
                    db, call, lead, msg, decisao_claude, veredito="ambiguo",
                    motivo_pausa=decisao_claude.motivo_pausa,
                )
                return ResultadoAgente(
                    decisao="responderia",
                    motivo=(
                        f"shadow mode — pausou convite ({decisao_claude.motivo_pausa}) e geraria resposta"
                        + (f"; aguardando aprovação ({aprovacao})" if aprovacao else "")
                    ),
                    mensagem_id=str(msg.id), call_id=str(call.id),
                    resposta_gerada=decisao_claude.texto,
                    veredito="ambiguo",
                    aprovacao=aprovacao,
                    modelo=decisao_claude.modelo,
                    tokens_input=decisao_claude.tokens_input,
                    tokens_output=decisao_claude.tokens_output,
                    tokens_cache_read=decisao_claude.tokens_cache_read,
                )
            # Reusa _executar_envio (que ja sabe enviar e gravar Mensagem(origem='agente'))
            # — finge que e um "responder" comum, pq do ponto de vista da mensagem e isso.
            decisao_claude.veredito = "ambiguo"
            return _executar_envio(
                db=db, call=call, lead=lead, msg_inbound=msg,
                decisao_claude=decisao_claude,
            )

        # tool == "responder"
        if _shadow_mode():
            logger.info(
                "agente.shadow call=%s msg=%s veredito=%s tokens_in=%d cache_read=%d resposta=%r",
                call.id, msg.id, decisao_claude.veredito,
                decisao_claude.tokens_input, decisao_claude.tokens_cache_read,
                (decisao_claude.texto or "")[:120],
            )
            # Antes de 06/08 a resposta parava aqui. Agora ela vira ficha de
            # aprovacao no chip B; sem `confirmo CODIGO`, nada sai pro lead.
            aprovacao = _encaminhar_para_aprovacao(
                db, call, lead, msg, decisao_claude,
                veredito=decisao_claude.veredito,
            )
            return ResultadoAgente(
                decisao="responderia",
                motivo=(
                    f"shadow mode — resposta gerada mas NÃO enviada (veredito={decisao_claude.veredito})"
                    + (f"; aguardando aprovação ({aprovacao})" if aprovacao else "")
                ),
                mensagem_id=str(msg.id), call_id=str(call.id),
                resposta_gerada=decisao_claude.texto,
                veredito=decisao_claude.veredito,
                aprovacao=aprovacao,
                modelo=decisao_claude.modelo,
                tokens_input=decisao_claude.tokens_input,
                tokens_output=decisao_claude.tokens_output,
                tokens_cache_read=decisao_claude.tokens_cache_read,
            )

        # Envio real (6b.2.e)
        return _executar_envio(
            db=db, call=call, lead=lead, msg_inbound=msg,
            decisao_claude=decisao_claude,
        )

    except Exception as e:  # defesa final
        logger.exception("agente.erro_inesperado mensagem=%s erro=%s", mensagem_id, e)
        try:
            db.rollback()
        except Exception:
            pass
        return ResultadoAgente(
            decisao="erro",
            motivo=f"excecao nao tratada: {type(e).__name__}",
            mensagem_id=str(mensagem_id),
        )
    finally:
        if own_db:
            db.close()


def _executar_envio(
    db,
    call: Call,
    lead: Lead,
    msg_inbound: Mensagem,
    decisao_claude,
) -> ResultadoAgente:
    """Envia a resposta gerada via EvolutionClient e grava Mensagem(origem='agente').

    Erro de envio NÃO levanta exceção. Vira alerta tipo 'outro' pro humano olhar.
    Resolve destino pelo canal da mensagem inbound:
      grupo       -> group_jid do GrupoWhatsapp da call
      individual  -> numero_whatsapp do lead
    """
    canal = msg_inbound.canal
    destino: str | None
    if canal == "grupo":
        grupo = db.scalar(
            select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call.id)
        )
        destino = grupo.group_jid if grupo else None
    else:
        destino = lead.numero_whatsapp

    if not destino:
        return _registrar_falha_envio(
            db, call, msg_inbound, decisao_claude,
            motivo=f"destino nao resolvido (canal={canal})",
        )

    client = EvolutionClient()
    texto = decisao_claude.texto or ""
    envio = client.send_text(destino, texto)

    if envio.erro:
        logger.error(
            "agente.envio.erro call=%s msg=%s destino=%s erro=%s",
            call.id, msg_inbound.id, destino, envio.erro,
        )
        return _registrar_falha_envio(
            db, call, msg_inbound, decisao_claude,
            motivo=f"falha ao enviar via Evolution: {envio.erro}",
        )

    chip_jid = (client.instance_name or "nous") + "@s.whatsapp.net"
    msg_out = Mensagem(
        call_id=call.id,
        direcao="outbound",
        canal=canal,
        wa_message_id=envio.wa_message_id,
        remetente_jid=chip_jid,
        texto=texto,
        tipo_midia="texto",
        origem="agente",
        enviado_em_wpp=datetime.now(timezone.utc),
        payload_bruto={
            "tipo": "agente_resposta",
            "veredito": decisao_claude.veredito,
            "modelo": decisao_claude.modelo,
            "tokens": {
                "input": decisao_claude.tokens_input,
                "output": decisao_claude.tokens_output,
                "cache_creation": decisao_claude.tokens_cache_creation,
                "cache_read": decisao_claude.tokens_cache_read,
            },
            "mensagem_disparo_id": str(msg_inbound.id),
            "mock": envio.mock,
            "detalhe": envio.detalhe,
        },
    )
    db.add(msg_out)
    db.commit()
    db.refresh(msg_out)

    logger.info(
        "agente.enviou call=%s msg_in=%s msg_out=%s veredito=%s mock=%s texto=%r",
        call.id, msg_inbound.id, msg_out.id, decisao_claude.veredito,
        envio.mock, texto[:120],
    )

    # Pos-envio: se veredito='confirmado', muda estado da call + alerta humano
    if decisao_claude.veredito == "confirmado":
        try:
            _registrar_confirmacao(db, call, msg_inbound, decisao_claude)
        except Exception as e:
            logger.exception("agente.confirmacao_pos_envio_erro call=%s erro=%s", call.id, e)

    return ResultadoAgente(
        decisao="enviou",
        motivo=f"resposta enviada (mock={envio.mock}, veredito={decisao_claude.veredito})",
        mensagem_id=str(msg_inbound.id), call_id=str(call.id),
        resposta_gerada=texto, veredito=decisao_claude.veredito,
        modelo=decisao_claude.modelo,
        tokens_input=decisao_claude.tokens_input,
        tokens_output=decisao_claude.tokens_output,
        tokens_cache_read=decisao_claude.tokens_cache_read,
    )


def _registrar_confirmacao(
    db, call: Call, msg_inbound: Mensagem, decisao_claude,
) -> None:
    """Lead confirmou via agente. Idempotente. Cria alerta + notifica + muda estado.

    Idempotencia: usa call.estado='confirmada' como guard. Se ja esta confirmada,
    nao alerta de novo.

    Gate de estado (QA 05/11/2026): confirmar so faz sentido numa call que
    ainda vai acontecer. Em no_show (regua de remarcacao viva), call encerrada
    ou call ja passada, a confirmacao NAO muda o estado: vira alerta `outro`
    pro gestor decidir (antes a call em no_show virava 'confirmada' e ficava
    assim pra sempre, com a cobranca armada).
    """
    if call.estado == "confirmada":
        return
    from app.services.regra_cadencia import como_utc

    agora = datetime.now(timezone.utc)
    data_call = como_utc(call.data_hora)
    passada = data_call is not None and data_call < agora
    if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA or call.estado == "no_show" or passada:
        alerta = AlertaHumano(
            call_id=call.id,
            tipo="outro",
            mensagem_disparo_id=msg_inbound.id,
            payload={
                "motivo": (
                    f"Lead falou em confirmar, mas a call esta em '{call.estado}'"
                    + (" e ja passou" if passada else "")
                    + ". Nao marquei como confirmada: veja se e remarcacao."
                ),
                "fonte": "agente_confirmacao_recusada",
                "texto_lead": msg_inbound.texto,
                "veredito": decisao_claude.veredito,
                "modelo": decisao_claude.modelo,
            },
        )
        db.add(alerta)
        db.commit()
        db.refresh(alerta)
        _notificar_seguro(alerta.id, db)
        logger.warning(
            "agente.confirmacao_recusada call=%s estado=%s passada=%s alerta=%s",
            call.id, call.estado, passada, alerta.id,
        )
        return
    estado_anterior = call.estado
    call.estado = "confirmada"
    alerta = AlertaHumano(
        call_id=call.id,
        tipo="lead_confirmou",
        mensagem_disparo_id=msg_inbound.id,
        payload={
            "motivo": f"Lead confirmou presença via agente. Estado anterior. {estado_anterior}.",
            "fonte": "agente_veredito_confirmado",
            "texto_lead": msg_inbound.texto,
            "veredito": decisao_claude.veredito,
            "modelo": decisao_claude.modelo,
        },
    )
    db.add(alerta)
    db.commit()
    db.refresh(alerta)
    _notificar_seguro(alerta.id, db)
    logger.info(
        "agente.lead_confirmou call=%s alerta=%s anterior=%s",
        call.id, alerta.id, estado_anterior,
    )


def _registrar_falha_envio(
    db,
    call: Call,
    msg_inbound: Mensagem,
    decisao_claude,
    motivo: str,
) -> ResultadoAgente:
    alerta = AlertaHumano(
        call_id=call.id,
        tipo="outro",
        mensagem_disparo_id=msg_inbound.id,
        payload={
            "motivo": motivo,
            "texto_lead": msg_inbound.texto,
            "resposta_gerada": decisao_claude.texto,
            "veredito": decisao_claude.veredito,
            "fonte": "falha_envio_agente",
            "modelo": decisao_claude.modelo,
        },
    )
    db.add(alerta)
    db.commit()
    db.refresh(alerta)
    _notificar_seguro(alerta.id, db)
    logger.error(
        "agente.falha_envio call=%s msg=%s motivo=%s",
        call.id, msg_inbound.id, motivo,
    )
    return ResultadoAgente(
        decisao="escalou", motivo=motivo,
        tipo_alerta="outro", alerta_id=str(alerta.id),
        mensagem_id=str(msg_inbound.id), call_id=str(call.id),
        resposta_gerada=decisao_claude.texto,
        veredito=decisao_claude.veredito,
        modelo=decisao_claude.modelo,
    )
