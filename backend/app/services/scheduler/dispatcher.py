"""Dispatcher: envia macro_agendada vencidas pelo WhatsApp.

Roda em ciclos (a cada 30s pelo APScheduler ou manualmente via endpoint dev).

Sequencia de cada ciclo:
1. Verifica se chip esta conectado. Se nao → pula ciclo (NAO marca falhou —
   espera reconectar). Importante: nao acionar dispatcher sobre chip down,
   gera retentativas que viram falsa sensacao de falha definitiva.
2. SELECT FOR UPDATE SKIP LOCKED nas macros pendentes vencidas
   (limita a CAP_POR_CICLO pra nao monopolizar).
3. Pra cada macro:
   - Pega group_jid via call → grupo_whatsapp
   - Renderiza envio (texto ja esta renderizado em macro_agendada.texto_renderizado)
   - Envia via Evolution client
   - Em sucesso: grava Mensagem, vincula em macro_agendada.mensagem_id, marca enviada
   - Em falha tecnica: incrementa tentativas_envio. >= MAX_TENTATIVAS → falhou.
4. Sleep aleatorio 3-8s entre envios (anti-banimento).

Idempotencia:
- SELECT FOR UPDATE garante que outro ciclo concorrente nao pega a mesma macro
- Antes de enviar, re-checa estado=pendente (defesa)
- Mensagem tem UniqueConstraint em wa_message_id (proteje contra duplicar)

NAO levanta excecao — todo erro vira log + segue. Caller (scheduler/endpoint)
pode confiar no resumo retornado.
"""
from __future__ import annotations

import logging
import os
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.alerta_humano import AlertaHumano
from app.models.call import Call, ESTADOS_TERMINAIS_NAO_DISPARA
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lead import Lead
from app.models.macro_agendada import MacroAgendada
from app.models.macro_catalogo import MacroCatalogo
from app.models.mensagem import Mensagem
from app.models.mensagem_avulsa import MensagemAvulsa
from app.models.mensagem_livre import MensagemLivre
from app.models.tentativa_remarcacao import TentativaRemarcacao
from app.services.rate_limit import janela_cheia
from app.services.template_renderer import TemplateRenderError, render_macro_template
from app.services.whatsapp import EvolutionClient, StatusInstancia


logger = logging.getLogger("nous.dispatcher")


CAP_POR_CICLO = 5
# Skip nao consome o CAP: o teto de visitas e o que impede o laco de girar a
# toa numa fila grande so de itens pulados.
TETO_VISITAS_POR_CICLO = 50
MAX_TENTATIVAS = 3
DELAY_MIN_S = 3
DELAY_MAX_S = 8


def _graca_obsolescencia() -> timedelta:
    """Janela pos-inicio da call em que macro atrasada AINDA vale ser enviada.

    Ex.: a macro do link atrasou 5min por um blip e a call comecou — o lead
    atrasado ainda aproveita o link. Depois da graca, enviar "sua call e hoje"
    e mensagem obsoleta que queima credibilidade (incidente 2026-07-06).
    """
    try:
        minutos = int(os.getenv("MACRO_OBSOLETA_GRACA_MIN") or "15")
    except ValueError:
        minutos = 15
    return timedelta(minutes=minutos)


ResultadoIndividual = Literal[
    "enviada", "falhou", "skip_estado", "skip_sem_grupo",
    "skip_aguardando_entrada", "skip_pausada", "skip_call_encerrada",
    "skip_obsoleta", "abortar_ciclo",
]


@dataclass
class ResultadoCiclo:
    """Resumo de um ciclo do dispatcher pra log/UI/teste."""

    processadas: int = 0
    enviadas: int = 0
    falharam: int = 0
    skipadas: int = 0
    chip_offline: bool = False
    detalhes: list[dict] = field(default_factory=list)


def processar_ciclo(
    db: Session | None = None,
    client: EvolutionClient | None = None,
    status: StatusInstancia | None = None,
) -> ResultadoCiclo:
    """Processa um ciclo. Sempre retorna ResultadoCiclo — nunca levanta.

    `status`: estado do chip ja consultado pelo caller (_job_dispatcher consulta
    1x e distribui aos 3 dispatchers — antes cada um batia na Evolution).
    """
    own_db = db is None
    if own_db:
        db = SessionLocal()
    client = client or EvolutionClient()
    try:
        return _executar_ciclo(db, client, status)
    except Exception as e:  # ultima linha de defesa
        logger.exception("dispatcher.ciclo.erro_inesperado erro=%s", e)
        return ResultadoCiclo(detalhes=[{"erro_geral": str(e)}])
    finally:
        if own_db:
            db.close()


def _executar_ciclo(
    db: Session, client: EvolutionClient, status: StatusInstancia | None = None,
) -> ResultadoCiclo:
    resultado = ResultadoCiclo()

    # 1. Verifica chip ANTES de qualquer coisa
    status = status or client.get_instance_state()
    if not status.conectado:
        resultado.chip_offline = True
        logger.warning(
            "dispatcher.chip_offline state=%s erro=%s — pulando ciclo",
            status.state, status.erro,
        )
        return resultado

    # 2. Loop com lock INDIVIDUAL por macro.
    # Lock em batch nao funciona aqui — o commit apos cada envio liberaria
    # o lock das macros nao processadas, abrindo brecha pra outra instancia
    # (APScheduler + endpoint manual rodando em paralelo) pegar a mesma macro.
    # Solucao: cada iteracao faz seu proprio SELECT FOR UPDATE LIMIT 1, processa,
    # commita (libera so essa macro). Outras instancias pegam a proxima com SKIP LOCKED.
    # Macro skipada (call pausada, lead fora do grupo, call encerrada) continua
    # 'pendente' com o mesmo previsto_para: o skip-set exclui as ja vistas no
    # ciclo, e skip nao consome o CAP nem dorme. Senao 5+ delas na cabeca da
    # fila deixariam a macro real atras sem sair nunca, e o ciclo de 30 s iria
    # embora em sleeps entre skips.
    dormir = False
    ja_vistas: set = set()
    while (
        resultado.enviadas + resultado.falharam < CAP_POR_CICLO
        and len(ja_vistas) < TETO_VISITAS_POR_CICLO
    ):
        # Teto global anti-banimento (10 msg/min entre TODOS os canais):
        # janela cheia = cede o ciclo, restante fica pro proximo tick de 30s.
        if janela_cheia():
            break

        agora = datetime.now(timezone.utc)
        # Desempate por posicao (regra do CLAUDE.md): duas macros no mesmo
        # instante saem na ordem do funil, nunca na ordem fisica da tabela.
        query = (
            select(MacroAgendada)
            .join(MacroCatalogo, MacroCatalogo.id == MacroAgendada.macro_catalogo_id)
            .where(
                MacroAgendada.estado == "pendente",
                MacroAgendada.previsto_para <= agora,
            )
            .order_by(MacroAgendada.previsto_para.asc(), MacroCatalogo.posicao.asc())
            .limit(1)
        )
        if ja_vistas:
            query = query.where(MacroAgendada.id.not_in(ja_vistas))

        # Anti-banimento: delay entre envios reais (nunca apos skip). A espiada
        # sem lock evita dormir a toa com a fila ja vazia.
        if dormir:
            ha_proxima = db.scalar(query) is not None
            db.rollback()
            if not ha_proxima:
                break
            delay = random.uniform(DELAY_MIN_S, DELAY_MAX_S)
            logger.debug("dispatcher.delay segundos=%.1f", delay)
            time.sleep(delay)

        macro = db.scalar(query.with_for_update(of=MacroAgendada, skip_locked=True))
        if macro is None:
            # Nenhuma macro pra processar (ou todas tomadas por outras instancias)
            db.rollback()  # libera transacao aberta pelo SELECT
            break

        ja_vistas.add(macro.id)
        resultado.processadas += 1
        outcome = _processar_uma(db, client, macro)
        dormir = outcome in ("enviada", "falhou")
        resultado.detalhes.append({
            "macro_id": str(macro.id),
            "titulo": macro.macro.titulo if macro.macro else "?",
            "acao": outcome,
        })
        if outcome == "enviada":
            resultado.enviadas += 1
        elif outcome == "falhou":
            resultado.falharam += 1
        elif outcome == "abortar_ciclo":
            # Rate limit da Evolution: continuar enviando poe o chip em risco
            resultado.falharam += 1
            logger.warning("dispatcher.ciclo_abortado_rate_limit")
            break
        else:
            resultado.skipadas += 1

    if len(ja_vistas) >= TETO_VISITAS_POR_CICLO:
        # 50+ itens pulados na frente: macro real pode ter ficado pra tras.
        # Nunca em silencio.
        logger.warning(
            "dispatcher.teto_visitas laco=macros visitas=%d enviadas=%d",
            len(ja_vistas), resultado.enviadas,
        )
    if resultado.processadas == 0:
        logger.debug("dispatcher.nada_pra_processar")
    else:
        logger.info(
            "dispatcher.ciclo_fim processadas=%d enviadas=%d falharam=%d skipadas=%d",
            resultado.processadas, resultado.enviadas, resultado.falharam, resultado.skipadas,
        )
    return resultado


def _processar_uma(db: Session, client: EvolutionClient, macro: MacroAgendada) -> ResultadoIndividual:
    """Envia 1 macro. Retorna outcome simples; commit feito aqui."""
    call = db.get(Call, macro.call_id)
    if not call:
        macro.estado = "falhou"
        macro.erro_ultimo_envio = "call associada nao existe mais"
        db.commit()
        return "falhou"

    # Botao panico do gestor: call pausada -> macro fica pendente pro proximo ciclo
    # Sem decrementar tentativas nem cancelar. Quando /retomar-envios, dispara normal.
    if call.envios_pausados_em is not None:
        db.rollback()
        logger.info(
            "dispatcher.skip_pausada macro=%s call=%s desde=%s",
            macro.id, call.id, call.envios_pausados_em,
        )
        return "skip_pausada"

    # Call em estado terminal (call_realizada/cancelada) -> nao dispara mais macros.
    # A pendente vira 'descartada' (linha preservada, historico sagrado). Ate
    # 05/11/2026 ela ficava 'pendente' e era visitada em TODO ciclo, mais
    # antiga que tudo: com 50 delas o teto de visitas esgotava e a macro real
    # de outro lead nunca saia (QA 05/11, fome na fila, outra vez).
    if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA:
        macro.estado = "descartada"
        macro.motivo_descarte = f"call em estado terminal ({call.estado}) antes do envio"
        db.commit()
        logger.info(
            "dispatcher.skip_call_encerrada macro=%s call=%s estado=%s (descartada)",
            macro.id, call.id, call.estado,
        )
        return "skip_call_encerrada"

    # Obsolescencia (fix incidente 2026-07-06): chip offline segura macros como
    # 'pendente' (correto), mas na reconexao o backlog dispararia "sua call e
    # hoje as 10h" DIAS depois da call. Macro pre-call de call que ja passou
    # (ou que virou no_show — a remarcacao assume o lead) e descartada, nunca
    # enviada. 'descartada' preserva a linha (historico e sagrado).
    agora = datetime.now(timezone.utc)
    if call.estado == "no_show":
        macro.estado = "descartada"
        macro.motivo_descarte = "obsoleta: call virou no_show, cadencia de remarcacao assume"
        db.commit()
        logger.warning(
            "dispatcher.descartada_obsoleta macro=%s call=%s motivo=no_show",
            macro.id, call.id,
        )
        return "skip_obsoleta"
    if call.data_hora is not None and agora > call.data_hora + _graca_obsolescencia():
        macro.estado = "descartada"
        macro.motivo_descarte = (
            f"obsoleta: call de {call.data_hora.isoformat()} ja tinha passado "
            f"quando a macro venceu (provavel chip offline no periodo)"
        )
        db.commit()
        logger.warning(
            "dispatcher.descartada_obsoleta macro=%s call=%s data_call=%s",
            macro.id, call.id, call.data_hora.isoformat(),
        )
        return "skip_obsoleta"

    grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call.id))
    if not grupo or not grupo.group_jid:
        # Grupo nao existe ainda — deixa pendente (proximo ciclo pode encontrar)
        # Mas conta como skip pra nao trancar dispatcher.
        # rollback OBRIGATORIO (fix 2026-07-31): era o UNICO caminho de saida sem
        # commit nem rollback, entao o SELECT ... FOR UPDATE da macro ficava aberto.
        # Pelo dispatcher isso segurava o lock ate o fim do ciclo; por
        # `enviar_macro_agora` (que passa a sessao do request) segurava ate o
        # request fechar, travando qualquer edicao concorrente da mesma call.
        db.rollback()
        logger.warning("dispatcher.skip_sem_grupo macro=%s call=%s", macro.id, call.id)
        return "skip_sem_grupo"

    # Gate de entrada (fix 2026-05-20): NAO envia macro no grupo enquanto o lead
    # nao entrou. Decisao gestor: chip nao polui grupo vazio + lead nao entra
    # num grupo cheio de mensagem antiga. Apos 24h sem entrar, o polling de
    # group_membership dispara o alerta humano; o cancelamento das macros e
    # desacoplado (fix 2026-08-06) e so acontece na vespera da call (24h ou
    # menos, ou call ja passada), ver `deve_cancelar_macros` em
    # group_membership.py.
    if grupo.entrou_em is None:
        # Libera o lock devolvendo a transacao — macro fica pendente pro proximo ciclo
        db.rollback()
        logger.info(
            "dispatcher.skip_aguardando_entrada macro=%s call=%s grupo=%s",
            macro.id, call.id, grupo.group_jid,
        )
        return "skip_aguardando_entrada"

    # Envia via Evolution (group_jid funciona como destinatario no send_text)
    envio = client.send_text(grupo.group_jid, macro.texto_renderizado)

    if envio.erro:
        macro.tentativas_envio = (macro.tentativas_envio or 0) + 1
        macro.erro_ultimo_envio = envio.erro
        rate_limited = "rate limit" in envio.erro or "429" in envio.erro
        if macro.tentativas_envio >= MAX_TENTATIVAS:
            macro.estado = "falhou"
            logger.error(
                "dispatcher.falhou_definitivo macro=%s tentativas=%d erro=%s",
                macro.id, macro.tentativas_envio, envio.erro,
            )
            # Falha silenciosa e PROIBIDA: lead ativo vai ficar sem a mensagem,
            # entao o gestor precisa saber AGORA (antes so ficava no log).
            alerta = AlertaHumano(
                call_id=call.id,
                tipo="falha_envio_macro",
                payload={
                    "motivo": (
                        f"Macro '{macro.macro.titulo if macro.macro else '?'}' falhou "
                        f"{macro.tentativas_envio}x e NAO sera mais tentada. "
                        f"Ultimo erro: {envio.erro}"
                    ),
                    "macro_agendada_id": str(macro.id),
                    "fonte": "dispatcher",
                },
            )
            db.add(alerta)
            db.commit()
            db.refresh(alerta)
            try:
                from app.services.agente.notificacao import notificar_alerta
                notificar_alerta(alerta.id, db=db)
            except Exception as e:  # notificacao nunca derruba o ciclo
                logger.exception("dispatcher.notificacao_excecao alerta=%s erro=%s", alerta.id, e)
        else:
            # Backoff entre tentativas (fix auditoria 2026-07-08): sem isso as
            # 3 tentativas queimavam em ~10s no MESMO ciclo — um blip transiente
            # da Evolution matava a macro definitivamente. Adiar espalha as
            # tentativas por ciclos diferentes.
            backoff = timedelta(minutes=2 * macro.tentativas_envio)
            macro.previsto_para = datetime.now(timezone.utc) + backoff
            logger.warning(
                "dispatcher.tentativa_falhou macro=%s tentativa=%d backoff=%s erro=%s",
                macro.id, macro.tentativas_envio, backoff, envio.erro,
            )
            db.commit()
        if rate_limited:
            return "abortar_ciclo"
        return "falhou"

    # Sucesso: grava Mensagem outbound + vincula
    chip_jid = (client.instance_name or "nous") + "@s.whatsapp.net"
    msg = Mensagem(
        call_id=call.id,
        direcao="outbound",
        canal="grupo",
        wa_message_id=envio.wa_message_id,
        remetente_jid=chip_jid,
        texto=macro.texto_renderizado,
        tipo_midia="texto",
        origem="macro",
        enviado_em_wpp=datetime.now(timezone.utc),
        payload_bruto={
            "tipo": "macro_agendada",
            "macro_agendada_id": str(macro.id),
            "mock": envio.mock,
            "detalhe": envio.detalhe,
        },
    )
    db.add(msg)
    db.flush()

    macro.estado = "enviada"
    macro.enviado_em = datetime.now(timezone.utc)
    macro.mensagem_id = msg.id
    macro.erro_ultimo_envio = None
    db.commit()
    logger.info(
        "dispatcher.enviada macro=%s call=%s wa_id=%s",
        macro.id, call.id, envio.wa_message_id,
    )
    return "enviada"


# =====================================================================
# Dispatcher das tentativas de remarcacao (Fatia 6b.3.c)
# =====================================================================
#
# Estrutura espelha o dispatcher de macros logo acima, mas com 3 diferencas:
# 1. Le `tentativa_remarcacao` (nao `macro_agendada`).
# 2. Renderiza on-the-fly do `macro_catalogo` (funil='remarcacao', posicao=N),
#    diferente do dispatcher de macros, que recebe texto ja renderizado.
# 3. Envia no INDIVIDUAL do lead (lead.numero_whatsapp), nao no grupo.
#    Grupo da call ja era: apos no_show o canal de reconquista e o direct.
#
# Falha TECNICA de envio (migration 025): mesmo padrao do dispatcher de macros.
# Cada falha incrementa `tentativas_envio` e empurra `previsto_para` em
# 2min x tentativa (backoff, espalha as tentativas por ciclos diferentes).
# Ao atingir MAX_TENTATIVAS a tentativa vira `falhou` + AlertaHumano tipo
# `falha_envio_remarcacao` + notificar_alerta. Antes da 025 nao havia contador:
# a tentativa ficava pendente e o ciclo de 30s retentava pra sempre em silencio.
# Falha de CONFIGURACAO (sem macro, render quebrado, lead/call sumiu) continua
# virando `cancelada` com erro_ultimo_envio, sem passar pelo contador.
#
# Nota: a trilha lead_perdido (remarcacao_loop._processar_lead_perdido_direto)
# depende da 6a tentativa chegar em estado 'enviada'. Se a 6a morrer como
# 'falhou', aquele alerta especifico nao dispara por essa trilha; a visibilidade
# humana fica garantida pelo proprio alerta falha_envio_remarcacao.


def processar_ciclo_remarcacao(
    db: Session | None = None,
    client: EvolutionClient | None = None,
    status: StatusInstancia | None = None,
) -> ResultadoCiclo:
    """Processa 1 ciclo do dispatcher de remarcacao. Sempre retorna ResultadoCiclo."""
    own_db = db is None
    if own_db:
        db = SessionLocal()
    client = client or EvolutionClient()
    try:
        return _executar_ciclo_remarcacao(db, client, status)
    except Exception as e:  # ultima linha de defesa
        logger.exception("dispatcher.remarcacao.erro_inesperado erro=%s", e)
        return ResultadoCiclo(detalhes=[{"erro_geral": str(e)}])
    finally:
        if own_db:
            db.close()


def _espacar_tentativas_da_call(db: Session, call_id, apos_numero: int) -> int:
    """Re-espaca tentativas pendentes VENCIDAS da mesma call em 1/dia 09h BR.

    Fix auditoria 2026-07-08: com o chip offline por N dias, D1..DN venciam
    juntas e a cadencia "1 cobranca por dia" virava rajada de N mensagens em
    30 segundos (cara de spam, risco de ban). Apos enviar UMA tentativa da
    call, as demais vencidas voltam pro ritmo original: +1 dia cada, 09h BR.
    """
    from zoneinfo import ZoneInfo

    br = ZoneInfo("America/Sao_Paulo")
    agora = datetime.now(timezone.utc)
    atrasadas = list(
        db.scalars(
            select(TentativaRemarcacao)
            .where(
                TentativaRemarcacao.call_id == call_id,
                TentativaRemarcacao.estado == "pendente",
                TentativaRemarcacao.previsto_para <= agora,
                TentativaRemarcacao.numero_tentativa > apos_numero,
                # Degrau da regua de resgate nao entra no re-espacamento: o
                # ritmo dele e por offset da M1/ligacao, nao 1/dia 09h.
                TentativaRemarcacao.tipo_degrau.is_(None),
            )
            .order_by(TentativaRemarcacao.numero_tentativa.asc())
        )
    )
    if not atrasadas:
        return 0
    amanha_9h_br = (agora.astimezone(br) + timedelta(days=1)).replace(
        hour=9, minute=0, second=0, microsecond=0,
    )
    for i, t in enumerate(atrasadas):
        t.previsto_para = amanha_9h_br + timedelta(days=i)
    db.commit()
    logger.info(
        "dispatcher.remarcacao.reespacadas call=%s qtd=%d a_partir_de=%s",
        call_id, len(atrasadas), amanha_9h_br.isoformat(),
    )
    return len(atrasadas)


def _executar_ciclo_remarcacao(
    db: Session, client: EvolutionClient, status: StatusInstancia | None = None,
) -> ResultadoCiclo:
    resultado = ResultadoCiclo()

    status = status or client.get_instance_state()
    if not status.conectado:
        resultado.chip_offline = True
        logger.warning(
            "dispatcher.remarcacao.chip_offline state=%s erro=%s — pulando ciclo",
            status.state, status.erro,
        )
        return resultado

    # Skip (call pausada, call encerrada) nao consome o CAP nem dorme: mesma
    # regra do laco de macros. Tentativa de call pausada fica 'pendente' por
    # dias, e 5+ delas travavam a fila e comiam ~22 s do ciclo em sleeps.
    dormir = False
    ja_vistas: set = set()
    while (
        resultado.enviadas + resultado.falharam < CAP_POR_CICLO
        and len(ja_vistas) < TETO_VISITAS_POR_CICLO
    ):
        if janela_cheia():
            break

        agora = datetime.now(timezone.utc)
        query = (
            select(TentativaRemarcacao)
            .where(
                TentativaRemarcacao.estado == "pendente",
                TentativaRemarcacao.previsto_para <= agora,
                # Degrau da REGUA DE RESGATE (tipo_degrau preenchido, migration
                # 029) NUNCA passa por aqui: ele vira FICHA no portao do
                # operador (services/regua_resgate.py), jamais envio direto.
                # Este dispatcher segue dono SO da cadencia antiga D1-D6.
                TentativaRemarcacao.tipo_degrau.is_(None),
            )
            .order_by(TentativaRemarcacao.previsto_para.asc())
            .limit(1)
        )
        if ja_vistas:
            query = query.where(TentativaRemarcacao.id.not_in(ja_vistas))

        # Anti-banimento: delay entre envios reais (nunca apos skip), e so se
        # a espiada sem lock mostrar que ha proxima.
        if dormir:
            ha_proxima = db.scalar(query) is not None
            db.rollback()
            if not ha_proxima:
                break
            delay = random.uniform(DELAY_MIN_S, DELAY_MAX_S)
            logger.debug("dispatcher.remarcacao.delay segundos=%.1f", delay)
            time.sleep(delay)

        tentativa = db.scalar(query.with_for_update(of=TentativaRemarcacao, skip_locked=True))
        if tentativa is None:
            db.rollback()
            break

        ja_vistas.add(tentativa.id)
        resultado.processadas += 1
        outcome = _processar_uma_tentativa(db, client, tentativa)
        dormir = outcome in ("enviada", "falhou")
        resultado.detalhes.append({
            "tentativa_id": str(tentativa.id),
            "numero_tentativa": tentativa.numero_tentativa,
            "call_id": str(tentativa.call_id),
            "acao": outcome,
        })
        if outcome == "enviada":
            resultado.enviadas += 1
            # Cadencia e 1 cobranca/dia: se as proximas tambem ja venceram
            # (chip ficou dias offline), re-espaca em vez de metralhar o lead.
            _espacar_tentativas_da_call(db, tentativa.call_id, tentativa.numero_tentativa)
        elif outcome == "falhou":
            resultado.falharam += 1
        elif outcome == "abortar_ciclo":
            resultado.falharam += 1
            logger.warning("dispatcher.remarcacao.ciclo_abortado_rate_limit")
            break
        else:
            resultado.skipadas += 1

    if len(ja_vistas) >= TETO_VISITAS_POR_CICLO:
        # 50+ tentativas puladas na frente: real pode ter ficado pra tras.
        logger.warning(
            "dispatcher.teto_visitas laco=remarcacao visitas=%d enviadas=%d",
            len(ja_vistas), resultado.enviadas,
        )
    if resultado.processadas == 0:
        logger.debug("dispatcher.remarcacao.nada_pra_processar")
    else:
        logger.info(
            "dispatcher.remarcacao.ciclo_fim processadas=%d enviadas=%d falharam=%d skipadas=%d",
            resultado.processadas, resultado.enviadas, resultado.falharam, resultado.skipadas,
        )
    return resultado


def _processar_uma_tentativa(
    db: Session, client: EvolutionClient, tentativa: TentativaRemarcacao,
) -> ResultadoIndividual:
    """Envia 1 tentativa de remarcacao. Retorna outcome simples; commit feito aqui."""
    call = db.get(Call, tentativa.call_id)
    if not call:
        tentativa.estado = "cancelada"
        tentativa.erro_ultimo_envio = "call associada nao existe mais"
        db.commit()
        return "falhou"

    # Botao panico do gestor: call pausada -> tentativa fica pendente
    if call.envios_pausados_em is not None:
        db.rollback()
        logger.info(
            "dispatcher.remarcacao.skip_pausada tentativa=%s call=%s desde=%s",
            tentativa.id, call.id, call.envios_pausados_em,
        )
        return "skip_pausada"

    # Call em estado terminal (call_realizada/cancelada) -> nao reagenda mais.
    # Tentativas pendentes ficam pendentes (historico). Casos:
    #  - cancelada: gestor descartou a call, parar de incomodar
    #  - call_realizada: lead apareceu na proxima call ou marcou via outro canal
    #    e o estado foi corrigido manualmente — nao mandar D2/D3/...
    # `no_show` NAO entra: eh exatamente quando a remarcacao deve disparar.
    if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA:
        # Mesma correcao da fila de macros (QA 05/11/2026): tentativa de call
        # encerrada vira 'cancelada' em vez de ocupar o topo da fila pra sempre.
        tentativa.estado = "cancelada"
        tentativa.erro_ultimo_envio = f"call em estado terminal ({call.estado}) antes do envio"
        db.commit()
        logger.info(
            "dispatcher.remarcacao.skip_call_encerrada tentativa=%s call=%s estado=%s (cancelada)",
            tentativa.id, call.id, call.estado,
        )
        return "skip_call_encerrada"

    lead = db.get(Lead, call.lead_id)
    if not lead:
        tentativa.estado = "cancelada"
        tentativa.erro_ultimo_envio = "lead associado nao existe mais"
        db.commit()
        return "falhou"

    macro = db.scalar(
        select(MacroCatalogo).where(
            MacroCatalogo.funil == "remarcacao",
            MacroCatalogo.posicao == tentativa.numero_tentativa,
            MacroCatalogo.ativo.is_(True),
        )
    )
    if not macro:
        tentativa.estado = "cancelada"
        tentativa.erro_ultimo_envio = (
            f"sem macro ativa no funil remarcacao na posicao {tentativa.numero_tentativa}"
        )
        db.commit()
        logger.error(
            "dispatcher.remarcacao.sem_macro tentativa=%s posicao=%s",
            tentativa.id, tentativa.numero_tentativa,
        )
        return "falhou"

    try:
        texto = render_macro_template(macro.template, call, lead)
    except TemplateRenderError as e:
        tentativa.estado = "cancelada"
        tentativa.erro_ultimo_envio = f"render falhou: {e.motivo}"
        db.commit()
        logger.error(
            "dispatcher.remarcacao.render_falhou tentativa=%s motivo=%s",
            tentativa.id, e.motivo,
        )
        return "falhou"

    envio = client.send_text(lead.numero_whatsapp, texto)

    if envio.erro:
        tentativa.tentativas_envio = (tentativa.tentativas_envio or 0) + 1
        tentativa.erro_ultimo_envio = envio.erro
        rate_limited = "rate limit" in envio.erro or "429" in envio.erro
        if tentativa.tentativas_envio >= MAX_TENTATIVAS:
            tentativa.estado = "falhou"
            logger.error(
                "dispatcher.remarcacao.falhou_definitivo tentativa=%s numero=%d tentativas=%d erro=%s",
                tentativa.id, tentativa.numero_tentativa, tentativa.tentativas_envio, envio.erro,
            )
            # Falha silenciosa e PROIBIDA: o lead em recuperacao vai ficar sem
            # a cobranca do dia, entao o gestor precisa saber AGORA.
            alerta = AlertaHumano(
                call_id=call.id,
                tipo="falha_envio_remarcacao",
                payload={
                    "motivo": (
                        f"Tentativa de remarcacao {tentativa.numero_tentativa} falhou "
                        f"{tentativa.tentativas_envio}x e NAO sera mais tentada. "
                        f"Ultimo erro: {envio.erro}"
                    ),
                    "tentativa_id": str(tentativa.id),
                    "numero_tentativa": tentativa.numero_tentativa,
                    "fonte": "dispatcher_remarcacao",
                },
            )
            db.add(alerta)
            # Commit ANTES da notificacao: o alerta persiste mesmo se a
            # notificacao falhar, e renotificar_pendentes reenvia depois.
            db.commit()
            db.refresh(alerta)
            try:
                from app.services.agente.notificacao import notificar_alerta
                notificar_alerta(alerta.id, db=db)
            except Exception as e:  # notificacao nunca derruba o ciclo
                logger.exception("dispatcher.remarcacao.notificacao_excecao alerta=%s erro=%s", alerta.id, e)
        else:
            # Backoff entre tentativas: espalha as tentativas por ciclos
            # diferentes em vez de queimar as 3 no mesmo blip da Evolution.
            backoff = timedelta(minutes=2 * tentativa.tentativas_envio)
            tentativa.previsto_para = datetime.now(timezone.utc) + backoff
            logger.warning(
                "dispatcher.remarcacao.tentativa_falhou tentativa=%s tentativa_num=%d backoff=%s erro=%s",
                tentativa.id, tentativa.tentativas_envio, backoff, envio.erro,
            )
            db.commit()
        if rate_limited:
            return "abortar_ciclo"
        return "falhou"

    chip_jid = (client.instance_name or "nous") + "@s.whatsapp.net"
    msg = Mensagem(
        call_id=call.id,
        direcao="outbound",
        canal="individual",
        wa_message_id=envio.wa_message_id,
        remetente_jid=chip_jid,
        texto=texto,
        tipo_midia="texto",
        origem="macro",
        enviado_em_wpp=datetime.now(timezone.utc),
        payload_bruto={
            "tipo": "tentativa_remarcacao",
            "tentativa_id": str(tentativa.id),
            "numero_tentativa": tentativa.numero_tentativa,
            "macro_codigo": macro.codigo,
            "mock": envio.mock,
            "detalhe": envio.detalhe,
        },
    )
    db.add(msg)
    db.flush()

    tentativa.estado = "enviada"
    tentativa.enviado_em = datetime.now(timezone.utc)
    tentativa.mensagem_id = msg.id
    tentativa.erro_ultimo_envio = None
    db.commit()
    logger.info(
        "dispatcher.remarcacao.enviada tentativa=%s call=%s numero=%d wa_id=%s",
        tentativa.id, call.id, tentativa.numero_tentativa, envio.wa_message_id,
    )
    return "enviada"


# =====================================================================
# Dispatcher das mensagens avulsas (Sessao 2026-07-13, skill mnemosine)
# =====================================================================
#
# Espelha o dispatcher de macros, com 2 diferencas:
# 1. Le `mensagem_avulsa` (texto e horario definidos pelo gestor).
# 2. Vai pro grupo OU pro individual do lead, conforme `canal`.
#
# Reusa as MESMAS guardas: chip online, rate-limit global (janela_cheia),
# botao de panico (envios_pausados_em), estado terminal da call, gate de
# entrada no grupo (so pro canal grupo), backoff por tentativa, alerta em falha
# definitiva. NAO tem obsolescencia por horario da call: mensagem avulsa e uma
# ordem explicita do gestor, o horario dela e o que ele escolheu.


def processar_ciclo_avulsas(
    db: Session | None = None,
    client: EvolutionClient | None = None,
    status: StatusInstancia | None = None,
) -> ResultadoCiclo:
    """Processa 1 ciclo do dispatcher de mensagens avulsas. Sempre retorna ResultadoCiclo."""
    own_db = db is None
    if own_db:
        db = SessionLocal()
    client = client or EvolutionClient()
    try:
        return _executar_ciclo_avulsas(db, client, status)
    except Exception as e:  # ultima linha de defesa
        logger.exception("dispatcher.avulsa.erro_inesperado erro=%s", e)
        return ResultadoCiclo(detalhes=[{"erro_geral": str(e)}])
    finally:
        if own_db:
            db.close()


def _executar_ciclo_avulsas(
    db: Session, client: EvolutionClient, status: StatusInstancia | None = None,
) -> ResultadoCiclo:
    resultado = ResultadoCiclo()

    status = status or client.get_instance_state()
    if not status.conectado:
        resultado.chip_offline = True
        logger.warning(
            "dispatcher.avulsa.chip_offline state=%s erro=%s — pulando ciclo",
            status.state, status.erro,
        )
        return resultado

    # Skip nao consome o CAP nem dorme: mesma regra do laco de macros.
    dormir = False
    ja_vistas: set = set()
    while (
        resultado.enviadas + resultado.falharam < CAP_POR_CICLO
        and len(ja_vistas) < TETO_VISITAS_POR_CICLO
    ):
        if janela_cheia():
            break

        agora = datetime.now(timezone.utc)
        query = (
            select(MensagemAvulsa)
            .where(
                MensagemAvulsa.estado == "pendente",
                MensagemAvulsa.previsto_para <= agora,
            )
            .order_by(MensagemAvulsa.previsto_para.asc())
            .limit(1)
        )
        if ja_vistas:
            query = query.where(MensagemAvulsa.id.not_in(ja_vistas))

        # Anti-banimento: delay entre envios reais (nunca apos skip), e so se
        # a espiada sem lock mostrar que ha proxima.
        if dormir:
            ha_proxima = db.scalar(query) is not None
            db.rollback()
            if not ha_proxima:
                break
            delay = random.uniform(DELAY_MIN_S, DELAY_MAX_S)
            logger.debug("dispatcher.avulsa.delay segundos=%.1f", delay)
            time.sleep(delay)

        avulsa = db.scalar(query.with_for_update(of=MensagemAvulsa, skip_locked=True))
        if avulsa is None:
            db.rollback()
            break

        ja_vistas.add(avulsa.id)
        resultado.processadas += 1
        outcome = _processar_uma_avulsa(db, client, avulsa)
        dormir = outcome in ("enviada", "falhou")
        resultado.detalhes.append({
            "mensagem_avulsa_id": str(avulsa.id),
            "call_id": str(avulsa.call_id),
            "canal": avulsa.canal,
            "acao": outcome,
        })
        if outcome == "enviada":
            resultado.enviadas += 1
        elif outcome == "falhou":
            resultado.falharam += 1
        elif outcome == "abortar_ciclo":
            resultado.falharam += 1
            logger.warning("dispatcher.avulsa.ciclo_abortado_rate_limit")
            break
        else:
            resultado.skipadas += 1

    if len(ja_vistas) >= TETO_VISITAS_POR_CICLO:
        # 50+ avulsas puladas na frente: real pode ter ficado pra tras.
        logger.warning(
            "dispatcher.teto_visitas laco=avulsas visitas=%d enviadas=%d",
            len(ja_vistas), resultado.enviadas,
        )
    if resultado.processadas == 0:
        logger.debug("dispatcher.avulsa.nada_pra_processar")
    else:
        logger.info(
            "dispatcher.avulsa.ciclo_fim processadas=%d enviadas=%d falharam=%d skipadas=%d",
            resultado.processadas, resultado.enviadas, resultado.falharam, resultado.skipadas,
        )
    return resultado


def _processar_uma_avulsa(
    db: Session, client: EvolutionClient, avulsa: MensagemAvulsa,
) -> ResultadoIndividual:
    """Envia 1 mensagem avulsa (grupo ou individual). Commit feito aqui."""
    call = db.get(Call, avulsa.call_id)
    if not call:
        avulsa.estado = "falhou"
        avulsa.erro_ultimo_envio = "call associada nao existe mais"
        db.commit()
        return "falhou"

    # Botao panico do gestor: call pausada -> avulsa fica pendente pro proximo ciclo
    if call.envios_pausados_em is not None:
        db.rollback()
        logger.info(
            "dispatcher.avulsa.skip_pausada avulsa=%s call=%s desde=%s",
            avulsa.id, call.id, call.envios_pausados_em,
        )
        return "skip_pausada"

    # Call encerrada (cancelada/realizada) -> nao faz sentido mandar avulsa.
    # Cancela (nao 'falhou': nao foi erro tecnico) preservando a linha.
    if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA:
        avulsa.estado = "cancelada"
        avulsa.erro_ultimo_envio = f"call em estado terminal ({call.estado}) antes do envio"
        db.commit()
        logger.info(
            "dispatcher.avulsa.skip_call_encerrada avulsa=%s call=%s estado=%s",
            avulsa.id, call.id, call.estado,
        )
        return "skip_call_encerrada"

    # no_show: NAO dispara sozinha (ordem do gestor 13/07: "so dispara se um
    # humano te autorizar"). O mundo mudou DEPOIS da autorizacao original; enviar
    # sozinha pra quem faltou seria presumir. Cancela sem enviar; se o gestor
    # ainda quiser mandar (ex: "vamos remarcar?"), ele reagenda pela mnemosine,
    # o que e uma nova autorizacao humana explicita. Nunca ha auto-fire em no_show.
    if call.estado == "no_show":
        avulsa.estado = "cancelada"
        avulsa.erro_ultimo_envio = (
            "call virou no_show: nao enviei sozinha. Precisa de nova autorizacao humana."
        )
        db.commit()
        logger.warning(
            "dispatcher.avulsa.cancelada_no_show avulsa=%s call=%s — aguarda nova autorizacao",
            avulsa.id, call.id,
        )
        return "skip_call_encerrada"

    # Destino conforme canal
    if avulsa.canal == "grupo":
        grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call.id))
        if not grupo or not grupo.group_jid:
            db.rollback()
            logger.warning("dispatcher.avulsa.skip_sem_grupo avulsa=%s call=%s", avulsa.id, call.id)
            return "skip_sem_grupo"
        # Mesmo gate das macros: nao poluir grupo antes do lead entrar
        if grupo.entrou_em is None:
            db.rollback()
            logger.info(
                "dispatcher.avulsa.skip_aguardando_entrada avulsa=%s call=%s grupo=%s",
                avulsa.id, call.id, grupo.group_jid,
            )
            return "skip_aguardando_entrada"
        destino = grupo.group_jid
        canal_msg = "grupo"
    else:  # individual
        lead = db.get(Lead, call.lead_id)
        if not lead:
            avulsa.estado = "falhou"
            avulsa.erro_ultimo_envio = "lead associado nao existe mais"
            db.commit()
            return "falhou"
        destino = lead.numero_whatsapp
        canal_msg = "individual"

    envio = client.send_text(destino, avulsa.texto)

    if envio.erro:
        avulsa.tentativas_envio = (avulsa.tentativas_envio or 0) + 1
        avulsa.erro_ultimo_envio = envio.erro
        rate_limited = "rate limit" in envio.erro or "429" in envio.erro
        if avulsa.tentativas_envio >= MAX_TENTATIVAS:
            avulsa.estado = "falhou"
            logger.error(
                "dispatcher.avulsa.falhou_definitivo avulsa=%s tentativas=%d erro=%s",
                avulsa.id, avulsa.tentativas_envio, envio.erro,
            )
            alerta = AlertaHumano(
                call_id=call.id,
                tipo="falha_envio_macro",
                payload={
                    "motivo": (
                        f"Mensagem avulsa ({avulsa.canal}) falhou {avulsa.tentativas_envio}x "
                        f"e NAO sera mais tentada. Ultimo erro: {envio.erro}"
                    ),
                    "mensagem_avulsa_id": str(avulsa.id),
                    "fonte": "dispatcher_avulsa",
                },
            )
            db.add(alerta)
            db.commit()
            db.refresh(alerta)
            try:
                from app.services.agente.notificacao import notificar_alerta
                notificar_alerta(alerta.id, db=db)
            except Exception as e:  # notificacao nunca derruba o ciclo
                logger.exception("dispatcher.avulsa.notificacao_excecao alerta=%s erro=%s", alerta.id, e)
        else:
            backoff = timedelta(minutes=2 * avulsa.tentativas_envio)
            avulsa.previsto_para = datetime.now(timezone.utc) + backoff
            logger.warning(
                "dispatcher.avulsa.tentativa_falhou avulsa=%s tentativa=%d backoff=%s erro=%s",
                avulsa.id, avulsa.tentativas_envio, backoff, envio.erro,
            )
            db.commit()
        if rate_limited:
            return "abortar_ciclo"
        return "falhou"

    # Sucesso: grava Mensagem outbound + vincula
    chip_jid = (client.instance_name or "nous") + "@s.whatsapp.net"
    msg = Mensagem(
        call_id=call.id,
        direcao="outbound",
        canal=canal_msg,
        wa_message_id=envio.wa_message_id,
        remetente_jid=chip_jid,
        texto=avulsa.texto,
        tipo_midia="texto",
        origem="manual",
        enviado_em_wpp=datetime.now(timezone.utc),
        payload_bruto={
            "tipo": "mensagem_avulsa",
            "mensagem_avulsa_id": str(avulsa.id),
            "canal": avulsa.canal,
            "mock": envio.mock,
            "detalhe": envio.detalhe,
        },
    )
    db.add(msg)
    db.flush()

    avulsa.estado = "enviada"
    avulsa.enviado_em = datetime.now(timezone.utc)
    avulsa.mensagem_id = msg.id
    avulsa.erro_ultimo_envio = None
    db.commit()
    logger.info(
        "dispatcher.avulsa.enviada avulsa=%s call=%s canal=%s wa_id=%s",
        avulsa.id, call.id, avulsa.canal, envio.wa_message_id,
    )
    return "enviada"


# =====================================================================
# Dispatcher das mensagens livres (Sessao 2026-07-27, skill mnemosine)
# =====================================================================
#
# Espelha o dispatcher de avulsas, sem a parte que depende de call: aqui o
# destino e um NUMERO digitado pelo gestor, de alguem que pode nem estar no
# sistema. E o facilitador do dia a dia (manda/agenda do celular).
#
# Reusa as MESMAS guardas globais: chip online, rate-limit global
# (janela_cheia), delay entre envios, backoff por tentativa, alerta em falha
# definitiva. NAO tem gate de grupo (e sempre individual) nem botao de panico
# por call (nao ha call): o freio e cancelar a linha enquanto pendente.
#
# O historico fica na propria linha (wa_message_id), nao em `mensagem`, porque
# mensagem.call_id e NOT NULL.


def processar_ciclo_livres(
    db: Session | None = None,
    client: EvolutionClient | None = None,
    status: StatusInstancia | None = None,
) -> ResultadoCiclo:
    """Processa 1 ciclo do dispatcher de mensagens livres. Sempre retorna ResultadoCiclo."""
    own_db = db is None
    if own_db:
        db = SessionLocal()
    client = client or EvolutionClient()
    try:
        return _executar_ciclo_livres(db, client, status)
    except Exception as e:  # ultima linha de defesa
        logger.exception("dispatcher.livre.erro_inesperado erro=%s", e)
        return ResultadoCiclo(detalhes=[{"erro_geral": str(e)}])
    finally:
        if own_db:
            db.close()


def _executar_ciclo_livres(
    db: Session, client: EvolutionClient, status: StatusInstancia | None = None,
) -> ResultadoCiclo:
    resultado = ResultadoCiclo()

    status = status or client.get_instance_state()
    if not status.conectado:
        resultado.chip_offline = True
        logger.warning(
            "dispatcher.livre.chip_offline state=%s erro=%s — pulando ciclo",
            status.state, status.erro,
        )
        return resultado

    # Skip nao consome o CAP nem dorme: mesma regra do laco de macros.
    dormir = False
    ja_vistas: set = set()
    while (
        resultado.enviadas + resultado.falharam < CAP_POR_CICLO
        and len(ja_vistas) < TETO_VISITAS_POR_CICLO
    ):
        if janela_cheia():
            break

        agora = datetime.now(timezone.utc)
        query = (
            select(MensagemLivre)
            .where(
                MensagemLivre.estado == "pendente",
                MensagemLivre.previsto_para <= agora,
            )
            .order_by(MensagemLivre.previsto_para.asc())
            .limit(1)
        )
        if ja_vistas:
            query = query.where(MensagemLivre.id.not_in(ja_vistas))

        # Anti-banimento: delay entre envios reais (nunca apos skip), e so se
        # a espiada sem lock mostrar que ha proxima.
        if dormir:
            ha_proxima = db.scalar(query) is not None
            db.rollback()
            if not ha_proxima:
                break
            delay = random.uniform(DELAY_MIN_S, DELAY_MAX_S)
            logger.debug("dispatcher.livre.delay segundos=%.1f", delay)
            time.sleep(delay)

        livre = db.scalar(query.with_for_update(of=MensagemLivre, skip_locked=True))
        if livre is None:
            db.rollback()
            break

        ja_vistas.add(livre.id)
        resultado.processadas += 1
        outcome = _processar_uma_livre(db, client, livre)
        dormir = outcome in ("enviada", "falhou")
        resultado.detalhes.append({
            "mensagem_livre_id": str(livre.id),
            "numero": livre.numero_destino,
            "acao": outcome,
        })
        if outcome == "enviada":
            resultado.enviadas += 1
        elif outcome == "falhou":
            resultado.falharam += 1
        elif outcome == "abortar_ciclo":
            resultado.falharam += 1
            logger.warning("dispatcher.livre.ciclo_abortado_rate_limit")
            break
        else:
            resultado.skipadas += 1

    if len(ja_vistas) >= TETO_VISITAS_POR_CICLO:
        # 50+ livres puladas na frente: real pode ter ficado pra tras.
        logger.warning(
            "dispatcher.teto_visitas laco=livres visitas=%d enviadas=%d",
            len(ja_vistas), resultado.enviadas,
        )
    if resultado.processadas == 0:
        logger.debug("dispatcher.livre.nada_pra_processar")
    else:
        logger.info(
            "dispatcher.livre.ciclo_fim processadas=%d enviadas=%d falharam=%d skipadas=%d",
            resultado.processadas, resultado.enviadas, resultado.falharam, resultado.skipadas,
        )
    return resultado


def _processar_uma_livre(
    db: Session, client: EvolutionClient, livre: MensagemLivre,
) -> ResultadoIndividual:
    """Envia 1 mensagem livre pro numero. Commit feito aqui."""
    envio = client.send_text(livre.numero_destino, livre.texto)

    if envio.erro:
        livre.tentativas_envio = (livre.tentativas_envio or 0) + 1
        livre.erro_ultimo_envio = envio.erro
        rate_limited = "rate limit" in envio.erro or "429" in envio.erro
        if livre.tentativas_envio >= MAX_TENTATIVAS:
            livre.estado = "falhou"
            logger.error(
                "dispatcher.livre.falhou_definitivo livre=%s numero=%s tentativas=%d erro=%s",
                livre.id, livre.numero_destino, livre.tentativas_envio, envio.erro,
            )
            # Alerta sem call (call_id nullable desde a 008); tipo reusado pra
            # nao mexer no CHECK de tipos, o payload diz o que e de verdade.
            alerta = AlertaHumano(
                call_id=None,
                tipo="falha_envio_macro",
                payload={
                    "motivo": (
                        f"Mensagem livre pro numero {livre.numero_destino} falhou "
                        f"{livre.tentativas_envio}x e NAO sera mais tentada. "
                        f"Ultimo erro: {envio.erro}"
                    ),
                    "mensagem_livre_id": str(livre.id),
                    "numero_destino": livre.numero_destino,
                    "nome_referencia": livre.nome_referencia,
                    "fonte": "dispatcher_livre",
                },
            )
            db.add(alerta)
            db.commit()
            db.refresh(alerta)
            try:
                from app.services.agente.notificacao import notificar_alerta
                notificar_alerta(alerta.id, db=db)
            except Exception as e:  # notificacao nunca derruba o ciclo
                logger.exception("dispatcher.livre.notificacao_excecao alerta=%s erro=%s", alerta.id, e)
        else:
            backoff = timedelta(minutes=2 * livre.tentativas_envio)
            livre.previsto_para = datetime.now(timezone.utc) + backoff
            logger.warning(
                "dispatcher.livre.tentativa_falhou livre=%s tentativa=%d backoff=%s erro=%s",
                livre.id, livre.tentativas_envio, backoff, envio.erro,
            )
            db.commit()
        if rate_limited:
            return "abortar_ciclo"
        return "falhou"

    livre.estado = "enviada"
    livre.enviado_em = datetime.now(timezone.utc)
    livre.wa_message_id = envio.wa_message_id
    livre.erro_ultimo_envio = None
    db.commit()
    logger.info(
        "dispatcher.livre.enviada livre=%s numero=%s wa_id=%s",
        livre.id, livre.numero_destino, envio.wa_message_id,
    )
    return "enviada"
