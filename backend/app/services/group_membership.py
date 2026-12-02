"""Deteccao de entrada do lead no grupo (fix bug 2026-05-20).

Por que existe:
  Evolution v2 nem sempre dispara webhook GROUP_PARTICIPANTS_UPDATE quando o
  lead entra via link de convite. Sem isso, `grupo_whatsapp.entrou_em` fica
  NULL pra sempre. Consequencias:
    - UI mostra "Aguardando entrar" indefinidamente
    - Lembretes m5/m30/h24 disparam achando que o lead nao entrou
    - Macros do grupo disparam num grupo onde o lead nao esta

Solucao (3 caminhos defensivos, todos chamam `marcar_entrada`):
  1) Webhook GROUP_PARTICIPANTS_UPDATE chega → ja funcionava
  2) Mensagem inbound do lead no grupo chega → infere que ele esta dentro
  3) Polling defensivo a cada ciclo do dispatcher → consulta Evolution
     /group/participants e checa se o numero do lead consta

Decisao do gestor em 2026-05-20:
  - Macros do grupo NAO disparam enquanto `entrou_em IS NULL` (gate no
    dispatcher de macros).
  - Apos 24h sem entrada, gera alerta `lead_nao_entrou_grupo` (esse
    processamento fica em `_processar_timeout_entrada`).

Regra nova em 2026-08-06 (desacoplamento alerta x cancelamento):
  - O ALERTA continua disparando em created_at + 24h, uma vez por call.
  - O CANCELAMENTO das macros pendentes so acontece quando, ALEM das 24h
    sem entrada, a call esta a 24h ou menos de distancia (ou ja passou).
    Antes, o cancelamento era ancorado so na criacao do grupo: call marcada
    com 7 dias de antecedencia perdia a cadencia inteira no dia 1, sem
    volta (`redistribuir_apos_entrada` so reagenda macro 'pendente' e a
    edicao de call nao ressuscita macro cancelada). Ver `deve_cancelar_macros`.
  - Efeito colateral corrigido de graca: quando o alerta nascia pelo caminho
    do lembrete h24 (`lembretes_convite.detectar_lead_nao_entrou_grupo`,
    mesmo tipo de alerta), o `continue` de idempotencia daqui suprimia o
    cancelamento pra sempre. Agora o cancelamento avalia a propria condicao,
    independente de quem criou o alerta.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.alerta_humano import AlertaHumano
from app.models.call import Call
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lead import Lead
from app.models.macro_agendada import MacroAgendada
from app.services.whatsapp import EvolutionClient, StatusInstancia


logger = logging.getLogger("nous.group_membership")


# Folga apos o horario da call em que ainda vale polar entrada (lead pode
# entrar atrasado, com a call ja em andamento). Depois disso, para de polar.
FOLGA_POS_CALL_POLLING = timedelta(hours=2)

# Estados de call em que nao faz sentido polar entrada (encerradas/no_show).
ESTADOS_SEM_POLLING = ("call_realizada", "cancelada", "no_show")

# Apos 24h sem o lead entrar: alertar humano (o cancelamento de macros tem
# condicao propria, ver `deve_cancelar_macros`).
TIMEOUT_ENTRADA = timedelta(hours=24)

# Vespera da call: dentro desta janela, lead ausente ha 24h+ = cadencia cancelada.
JANELA_CANCELAMENTO_PRE_CALL = timedelta(hours=24)


def deve_cancelar_macros(criado_em: datetime, data_call: datetime, agora: datetime) -> bool:
    """Decide se a cadencia pendente da call deve ser cancelada.

    True quando o lead esta ha 24h+ sem entrar no grupo E a call esta a 24h
    ou menos de distancia (o delta negativo cobre call que ja passou).

    Por que existe (bug corrigido em 2026-08-06): o cancelamento era ancorado
    so na criacao do grupo. Call marcada pra daqui 7 dias, grupo criado hoje,
    lead entra no dia 2: no dia 1 (+24h) a cadencia inteira virava 'cancelada'
    e nao voltava nunca, porque `redistribuir_apos_entrada` so reagenda macro
    'pendente' e a edicao de call nao ressuscita macro cancelada (regra
    explicita de `call_edicao.py`). Cadencia morta num lead vivo. Deixar as
    macros pendentes ate a vespera e seguro: o gate do dispatcher
    (`entrou_em IS NULL` vira skip_aguardando_entrada, nada e enviado) e a
    obsolescencia (macro de call que ja passou vira 'descartada') cobrem
    qualquer vazamento.

    Contrato de tipos: os tres datetimes chegam aware UTC (colunas
    TIMESTAMP(timezone=True) NOT NULL, o banco devolve aware); misturar
    naive com aware levanta TypeError.

    `data_call` None e defensivo (o schema e NOT NULL): retorna True,
    preservando o comportamento antigo pra dado corrompido.
    """
    if data_call is None:
        return True
    return (agora - criado_em >= TIMEOUT_ENTRADA) and (
        data_call - agora <= JANELA_CANCELAMENTO_PRE_CALL
    )


# =====================================================================
# Matching de numero — participante do grupo x numero do lead
# =====================================================================

def _normalizar_celular_br(digitos: str) -> str:
    """Remove o nono digito de celular BR: 55 + DDD(2) + 9 + 8 digitos (13).

    WhatsApp ora devolve o JID com o nono digito, ora sem — e o cadastro do
    lead tambem varia. Normalizar os dois lados pro formato de 12 digitos
    elimina o falso-negativo classico (bug latente achado em 2026-06-10).
    """
    if len(digitos) == 13 and digitos.startswith("55") and digitos[4] == "9":
        return digitos[:4] + digitos[5:]
    return digitos


def numeros_batem(participante: str, numero_lead: str) -> bool:
    """True se o numero de um participante do grupo bate com o numero do lead.

    Ambos devem vir como string so de digitos. Cobre: match exato, lead salvo
    sem codigo do pais (endswith) e o nono digito de celular BR pros dois lados.
    JIDs @lid (linked id) nao tem relacao com o telefone — nunca batem aqui,
    e a deteccao fica por conta dos outros caminhos (mensagem inbound/webhook).
    """
    if not participante or not numero_lead:
        return False
    if participante == numero_lead or participante.endswith(numero_lead):
        return True
    return _normalizar_celular_br(participante) == _normalizar_celular_br(numero_lead)


# =====================================================================
# Marcar entrada (idempotente) — caminho comum dos 3 detectores
# =====================================================================

def marcar_entrada(
    call_id: uuid.UUID,
    db: Session,
    fonte: str = "desconhecida",
) -> bool:
    """Marca grupo.entrou_em + cancela lembretes pendentes/pausados.

    Idempotente: se entrou_em ja preenchido, retorna False sem fazer nada.
    Sempre commita; nunca levanta.
    """
    grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call_id))
    if not grupo:
        logger.warning("group_membership.marcar.sem_grupo call=%s", call_id)
        return False
    if grupo.entrou_em is not None:
        return False

    agora = datetime.now(timezone.utc)
    grupo.entrou_em = agora
    # Quando o caminho foi addParticipant, metodo_entrada ja vem como add_direto.
    # Aqui (fallback via mensagem/polling) preservamos o que ja estava em metodo_entrada
    # (provavelmente link_individual) pra historico — so preenchemos quando esta nulo.
    if grupo.metodo_entrada is None:
        grupo.metodo_entrada = "link_individual"
    # SEM commit aqui (QA 05/11/2026): o gate do dispatcher le `entrou_em` em
    # outra sessao. Commitar antes de redistribuir abria uma janela em que o
    # ciclo de 30 s via o gate aberto e despejava as macros com horario
    # vencido (M1 da criacao, M2 da antevespera) em rajada, antes de a
    # redistribuicao decidir. A redistribuicao roda na MESMA transacao e o
    # commit dela (ou o de seguranca abaixo) publica `entrou_em` junto com os
    # horarios novos.
    db.flush()

    # Redistribui macros pendentes baseado no tempo restante ate a call.
    # Regra global (gestor 2026-05-20): a entrada do lead e o UNICO trigger.
    # Ver `services/scheduler/redistribuicao.py` pra a tabela de modos.
    try:
        from app.services.scheduler.redistribuicao import redistribuir_apos_entrada
        r = redistribuir_apos_entrada(call_id, db)
        logger.info(
            "group_membership.redistribuicao call=%s modo=%s tempo_disp_min=%d "
            "reagendadas=%d canceladas=%d",
            call_id, r.modo, r.tempo_disp_min, r.reagendadas, r.canceladas,
        )
    except Exception as e:
        logger.exception(
            "group_membership.redistribuicao_erro call=%s erro=%s", call_id, e,
        )
    # Garantia: a entrada e persistida mesmo se a redistribuicao falhou (ela
    # nunca levanta, mas pode ter feito rollback por dentro, ou deixado a
    # sessao em PendingRollback). Nunca levanta: o polling de 30 s refaz.
    try:
        if grupo.entrou_em is None:
            grupo.entrou_em = agora
            if grupo.metodo_entrada is None:
                grupo.metodo_entrada = "link_individual"
        db.commit()
    except Exception as e:
        logger.exception("group_membership.marcar.commit_erro call=%s erro=%s", call_id, e)
        try:
            db.rollback()
            grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call_id))
            if grupo is not None and grupo.entrou_em is None:
                grupo.entrou_em = agora
                if grupo.metodo_entrada is None:
                    grupo.metodo_entrada = "link_individual"
                db.commit()
        except Exception as e2:
            logger.exception("group_membership.marcar.commit_erro_2 call=%s erro=%s", call_id, e2)
            try:
                db.rollback()
            except Exception:
                pass
            return False
    logger.info(
        "group_membership.entrada_marcada call=%s fonte=%s entrou_em=%s",
        call_id, fonte, agora.isoformat(),
    )

    # Cancelar lembretes — import lazy pra evitar ciclo.
    try:
        from app.services.lembretes_convite import cancelar_lembretes_por_entrada
        cancelados = cancelar_lembretes_por_entrada(call_id, db)
        if cancelados:
            logger.info(
                "group_membership.lembretes_cancelados call=%s qtd=%d",
                call_id, cancelados,
            )
    except Exception as e:
        logger.exception(
            "group_membership.cancelar_lembretes_erro call=%s erro=%s", call_id, e,
        )

    return True


# =====================================================================
# Polling defensivo — chamado pelo APScheduler
# =====================================================================

@dataclass
class ResultadoPolling:
    avaliados: int = 0
    entradas_detectadas: int = 0
    timeouts_processados: int = 0
    erros_evolution: int = 0
    detalhes: list[dict] = field(default_factory=list)


def verificar_entradas_pendentes(
    db: Session | None = None,
    client: EvolutionClient | None = None,
    status: StatusInstancia | None = None,
) -> ResultadoPolling:
    """Pra cada grupo com entrou_em=NULL e link_individual (ou metodo_entrada nulo),
    consulta Evolution /group/participants e detecta entrada.

    Tambem processa grupos que passaram o TIMEOUT_ENTRADA: alerta em +24h e
    cancelamento de macros so na vespera da call (ver `_processar_timeout_entrada`).

    `status`: estado do chip que o ciclo ja leu (main._job_dispatcher). Sem
    ele, consulta aqui (1 HTTP + 1 linha de log_operacao a mais por ciclo).
    """
    own_db = db is None
    if own_db:
        db = SessionLocal()
    client = client or EvolutionClient()
    resultado = ResultadoPolling()
    try:
        agora = datetime.now(timezone.utc)

        # Timeout de 24h e trabalho de BANCO (cancela macros + cria alerta) —
        # roda ANTES das checagens de chip/mock (auditoria 2026-07-08: o
        # early-return de chip offline silenciava tambem o timeout, exatamente
        # no cenario em que ele mais importava; a notificacao WhatsApp falha
        # com chip caido, mas o retry do renotificar_pendentes cobre depois).
        resultado.timeouts_processados = _processar_timeout_entrada(db, agora)

        if client.mock:
            logger.debug("group_membership.polling.mock — pulando polling")
            return resultado

        if status is None:
            status = client.get_instance_state()
        if not status.conectado:
            logger.debug(
                "group_membership.polling.chip_offline state=%s — pulando polling",
                status.state,
            )
            return resultado
        # Pega grupos com entrou_em=NULL cuja CALL ainda esta viva (nao encerrada
        # e nao mais que 2h no passado). Antes a janela era "grupo criado nas
        # ultimas 26h", o que parava de detectar entrada em call criada com
        # dias de antecedencia (fix 2026-06-10).
        grupos = list(
            db.scalars(
                select(GrupoWhatsapp)
                .join(Call, Call.id == GrupoWhatsapp.call_id)
                .where(
                    GrupoWhatsapp.entrou_em.is_(None),
                    GrupoWhatsapp.group_jid.is_not(None),
                    Call.estado.not_in(ESTADOS_SEM_POLLING),
                    Call.data_hora >= agora - FOLGA_POS_CALL_POLLING,
                )
            )
        )

        for grupo in grupos:
            resultado.avaliados += 1
            call = db.get(Call, grupo.call_id)
            if not call:
                continue
            lead = db.get(Lead, call.lead_id)
            if not lead:
                continue

            participantes = client.get_group_participants(grupo.group_jid)
            if participantes.erro:
                resultado.erros_evolution += 1
                resultado.detalhes.append({
                    "call_id": str(call.id),
                    "acao": "erro_evolution",
                    "erro": participantes.erro,
                })
                continue

            numero_lead_digitos = "".join(c for c in (lead.numero_whatsapp or "") if c.isdigit())
            achou = any(numeros_batem(n, numero_lead_digitos) for n in participantes.numeros)

            if achou:
                marcou = marcar_entrada(call.id, db, fonte="polling")
                if marcou:
                    resultado.entradas_detectadas += 1
                    resultado.detalhes.append({
                        "call_id": str(call.id),
                        "acao": "entrada_detectada",
                    })

        if resultado.avaliados or resultado.timeouts_processados:
            logger.info(
                "group_membership.polling.fim avaliados=%d entradas=%d timeouts=%d erros=%d",
                resultado.avaliados, resultado.entradas_detectadas,
                resultado.timeouts_processados, resultado.erros_evolution,
            )
        return resultado
    except Exception as e:
        logger.exception("group_membership.polling.erro_inesperado erro=%s", e)
        return resultado
    finally:
        if own_db:
            db.close()


def _processar_timeout_entrada(db: Session, agora: datetime) -> int:
    """Pra cada grupo com entrou_em=NULL e criado ha >24h, toma DUAS decisoes
    independentes (desacopladas em 2026-08-06; antes eram uma so):

      (A) ALERTA: gera AlertaHumano 'lead_nao_entrou_grupo' em created_at+24h,
          uma vez por call (idempotente por tipo+call) + notifica o gestor.
      (B) CANCELAMENTO: cancela MacroAgendada pendentes da call SO quando a
          call esta a 24h ou menos de distancia ou ja passou (ver
          `deve_cancelar_macros`). Enquanto isso as macros ficam pendentes:
          o gate `entrou_em IS NULL` do dispatcher garante que nada e enviado.

    Cancelamento tardio (alerta ja existia, inclusive criado pelo caminho do
    lembrete h24 em `lembretes_convite.detectar_lead_nao_entrou_grupo`):
    commit + log proprios, sem segundo alerta e sem editar o payload JSONB do
    existente (mutacao in-place nao e rastreada pelo SQLAlchemy sem
    MutableDict); o alerta de +24h ja avisou o humano e o
    `pre_call_sem_confirmacao` cobre a reta final da call.

    Retorna quantos grupos tiveram acao (alerta criado OU macro cancelada).
    """
    limite = agora - TIMEOUT_ENTRADA
    grupos_atrasados = list(
        db.scalars(
            select(GrupoWhatsapp).where(
                GrupoWhatsapp.entrou_em.is_(None),
                GrupoWhatsapp.group_jid.is_not(None),
                GrupoWhatsapp.created_at <= limite,
            )
        )
    )

    processados = 0
    for grupo in grupos_atrasados:
        # A data da call passou a mandar no cancelamento. Grupo orfao de call
        # e dado corrompido (FK NOT NULL): loga e segue, sem quebrar o ciclo.
        call = db.get(Call, grupo.call_id)
        if call is None:
            logger.warning(
                "group_membership.timeout.call_inexistente grupo=%s call=%s",
                grupo.id, grupo.call_id,
            )
            continue

        # (B) Cancelamento: so na vespera da call (ou call ja passada).
        # Naturalmente idempotente: so toca estado='pendente'; segunda passada
        # acha zero e vira no-op sem log.
        canceladas_agora = 0
        if deve_cancelar_macros(grupo.created_at, call.data_hora, agora):
            macros_pendentes = list(
                db.scalars(
                    select(MacroAgendada).where(
                        MacroAgendada.call_id == grupo.call_id,
                        MacroAgendada.estado == "pendente",
                    )
                )
            )
            for m in macros_pendentes:
                m.estado = "cancelada"
                m.motivo_descarte = "lead_nao_entrou_grupo_24h"
            canceladas_agora = len(macros_pendentes)

        # (A) Alerta: idempotente por tipo+call. O mesmo tipo tambem nasce em
        # `lembretes_convite.detectar_lead_nao_entrou_grupo`; as duas
        # idempotencias se cruzam de proposito (um alerta por call no total).
        ja_alerta = db.scalar(
            select(AlertaHumano.id).where(
                AlertaHumano.call_id == grupo.call_id,
                AlertaHumano.tipo == "lead_nao_entrou_grupo",
            ).limit(1)
        )

        if ja_alerta is None:
            # Com o desacoplamento, o alerta pode nascer com macros_canceladas=0
            # e a cadencia inteira viva aguardando a entrada do lead.
            pendentes_aguardando = db.scalar(
                select(func.count(MacroAgendada.id)).where(
                    MacroAgendada.call_id == grupo.call_id,
                    MacroAgendada.estado == "pendente",
                )
            ) or 0
            alerta = AlertaHumano(
                call_id=grupo.call_id,
                tipo="lead_nao_entrou_grupo",
                payload={
                    "motivo": "Lead nao entrou no grupo apos 24h do convite.",
                    "fonte": "group_membership.timeout",
                    "macros_canceladas": canceladas_agora,
                    "macros_pendentes_aguardando": pendentes_aguardando,
                    "data_call": call.data_hora.isoformat() if call.data_hora else None,
                    "group_jid": grupo.group_jid,
                },
            )
            db.add(alerta)
            db.commit()
            db.refresh(alerta)

            try:
                from app.services.agente.notificacao import notificar_alerta
                notificar_alerta(alerta.id, db=db)
            except Exception as e:
                logger.exception(
                    "group_membership.timeout.notificacao_erro alerta=%s erro=%s",
                    alerta.id, e,
                )
            logger.warning(
                "group_membership.timeout.alerta call=%s macros_canceladas=%d "
                "macros_pendentes_aguardando=%d",
                grupo.call_id, canceladas_agora, pendentes_aguardando,
            )
            processados += 1
        elif canceladas_agora > 0:
            # Cancelamento tardio: o alerta ja existe (criado dias antes) e a
            # call acabou de entrar na vespera. Persiste os cancelamentos e
            # registra; sem commit aqui, o proximo rollback do polling desfaria
            # a marcacao e as macros voltariam pendentes.
            db.commit()
            logger.warning(
                "group_membership.timeout.cancelamento_tardio call=%s canceladas=%d",
                grupo.call_id, canceladas_agora,
            )
            processados += 1
        # Alerta existe e nada a cancelar: no-op sem commit e sem log
        # (evita spam a cada ciclo de 30s; e o custo de hoje).

    return processados


# =====================================================================
# Detector via mensagem inbound — chamado pelo webhook_processor
# =====================================================================

def detectar_via_mensagem_grupo(
    call_id: uuid.UUID, remetente_jid: str, lead: Lead | None, db: Session,
) -> bool:
    """Caminho 'lead respondeu no grupo' → infere que ele esta dentro.

    Confere que o remetente bate com o numero do lead (anti-falso-positivo:
    se for o chip ou outro participante, nao marca).
    Retorna True se marcou agora; False se ja estava marcado ou nao confere.
    """
    if not lead:
        return False
    numero_lead = "".join(c for c in (lead.numero_whatsapp or "") if c.isdigit())
    if not numero_lead:
        return False
    rem_digitos = "".join(c for c in (remetente_jid or "") if c.isdigit())
    # remetente_jid em grupo pode vir como '55...@s.whatsapp.net' ou como linked id (@lid).
    # Em @lid, os digitos extraidos nao casam com o numero do lead. Aceitamos
    # match positivo apenas quando casam — caso contrario fica por conta do polling.
    if not numeros_batem(rem_digitos, numero_lead) and not numero_lead.endswith(rem_digitos):
        return False
    return marcar_entrada(call_id, db, fonte="mensagem_grupo")
