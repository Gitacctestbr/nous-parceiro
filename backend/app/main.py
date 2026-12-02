import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.database import SessionLocal
from app.routers import (
    agente,
    alertas,
    calls,
    closers,
    funis_config,
    leads,
    lembretes_privado,
    macros,
    mensagens_livres,
    metricas,
    whatsapp,
)
from app.services import chip_monitor
from app.services.log_operacao import limpar_se_devido
from app.services.agente.notificacao import renotificar_pendentes
from app.services.group_creation import recuperar_criacoes_presas
from app.services.group_membership import verificar_entradas_pendentes
from app.services.lembretes_convite import (
    detectar_lead_nao_entrou_grupo,
    processar_ciclo_lembretes,
)
# OPERADOR (chip B, 06/08): importar aqui no boot tambem REGISTRA o gancho que
# entende o `1`/`2` da pergunta pos call. Sem este import, a pergunta sairia e
# a resposta dele nao marcaria nada.
from app.services.operador.iniciativas import (
    job_boletim,
    job_incidentes,
    job_pergunta_pos_call,
)
from app.services.pre_call_check import verificar_calls_sem_confirmacao
from app.services.scheduler.dispatcher import (
    processar_ciclo,
    processar_ciclo_avulsas,
    processar_ciclo_livres,
    processar_ciclo_remarcacao,
)
from app.services.scheduler.remarcacao import detectar_no_shows
from app.services.scheduler.remarcacao_loop import processar_loop as processar_loop_remarcacao
from app.services.whatsapp import EvolutionClient
from app.webhooks import evolution as webhook_evolution


logger = logging.getLogger("nous.main")


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in {"1", "true", "yes", "sim", "on"}


SCHEDULER_INTERVALO_S = int(os.getenv("SCHEDULER_INTERVALO_S") or "30")

# Estado do ultimo ciclo do dispatcher, exposto pelo /health: prova que o
# scheduler esta VIVO (nao so que o processo responde HTTP) e qual era o
# state do chip na ultima passada. None = scheduler nunca rodou ou desligado.
_ultimo_ciclo_ts: datetime | None = None
_ultimo_chip_state: str | None = None


def _job_dispatcher() -> None:
    """Wrapper sincrono pro APScheduler — captura excecao pra nao matar o job.

    Roda passos em sequencia no mesmo ciclo, isolados por try/except:
    0) consulta o status do chip UMA vez + alimenta o chip_monitor
       (alerta de queda + auto-restart — fix incidente 2026-07-06)
    1) polling defensivo de entradas no grupo
    2) macros agendadas (cadencia pre-call)
    2.5) mensagens avulsas (texto/horario do gestor via mnemosine)
    3) loop de manutencao da remarcacao (retoma 48h + lead_perdido)
    4) tentativas de remarcacao (envia pendentes)
    5) lembretes de convite (m5/m30/h24 pos addParticipant falho)
    6) retry de notificacoes de alerta que falharam (so com chip online)
    8) LEMBRETES NO PRIVADO (lembrete_privado, 22/10/2026), SEMPRE o ultimo:
       vespera e dia da call no privado do lead, so com
       LEMBRETE_PRIVADO_ATIVO=true (modo teste por padrao: so simula)

    Falha de um nao impede os outros. O status consultado em (0) e passado
    aos dispatchers — antes cada um batia na Evolution por conta propria
    (3 chamadas HTTP por ciclo pra mesma resposta).
    """
    global _ultimo_ciclo_ts, _ultimo_chip_state
    client = EvolutionClient()
    status = None
    try:
        status = client.get_instance_state()
        chip_monitor.registrar_ciclo(status, client)
    except Exception as e:
        logger.exception("scheduler.chip_monitor.erro_no_job erro=%s", e)
    # Marca do ciclo pro /health: atualiza mesmo se a consulta falhou
    # (o ciclo RODOU; state fica None quando o status nao veio).
    _ultimo_ciclo_ts = datetime.now(timezone.utc)
    _ultimo_chip_state = status.state if status is not None else None

    # Antes de despachar macros, faz polling defensivo de entradas pendentes
    # no grupo. Quando Evolution nao manda webhook GROUP_PARTICIPANTS_UPDATE
    # (fix 2026-05-20), esse polling marca entrou_em + cancela lembretes.
    # Recebe o status lido em (0): sem a 2a consulta connectionState por ciclo.
    try:
        verificar_entradas_pendentes(status=status)
    except Exception as e:
        logger.exception("scheduler.group_membership.erro_no_job erro=%s", e)
    try:
        processar_ciclo(status=status)
    except Exception as e:
        logger.exception("scheduler.dispatcher.erro_no_job erro=%s", e)
    try:
        processar_ciclo_avulsas(status=status)
    except Exception as e:
        logger.exception("scheduler.dispatcher.avulsa.erro_no_job erro=%s", e)
    try:
        processar_ciclo_livres(status=status)
    except Exception as e:
        logger.exception("scheduler.dispatcher.livre.erro_no_job erro=%s", e)
    try:
        processar_loop_remarcacao()
    except Exception as e:
        logger.exception("scheduler.remarcacao_loop.erro_no_job erro=%s", e)
    try:
        processar_ciclo_remarcacao(status=status)
    except Exception as e:
        logger.exception("scheduler.dispatcher.remarcacao.erro_no_job erro=%s", e)
    try:
        processar_ciclo_lembretes(status=status)
    except Exception as e:
        logger.exception("scheduler.lembretes_convite.erro_no_job erro=%s", e)
    try:
        if status is not None and status.conectado:
            renotificar_pendentes(cap=3)
    except Exception as e:
        logger.exception("scheduler.renotificar.erro_no_job erro=%s", e)
    try:
        recuperar_criacoes_presas()
    except Exception as e:
        logger.exception("scheduler.zelador_grupo.erro_no_job erro=%s", e)
    # Retencao do log operacional: 1x por dia (guard de data interno), sem
    # job novo no APScheduler. Passo isolado igual aos demais.
    try:
        limpar_se_devido()
    except Exception as e:
        logger.exception("scheduler.retencao_log.erro_no_job erro=%s", e)
    # 8) LEMBRETES NO PRIVADO: ULTIMO passo, de proposito (falha dele nunca derruba os passos acima).
    # Desligado (LEMBRETE_PRIVADO_ATIVO=false) nao abre nem sessao. Import
    # dentro do try: deploy parcial sem o modulo nao derruba o ciclo.
    try:
        from app.services.lembrete_privado.envio import processar_ciclo_lembrete_privado

        processar_ciclo_lembrete_privado(status=status)
    except Exception as e:
        logger.exception("scheduler.lembrete_privado.erro_no_job erro=%s", e)
        try:
            from app.services.lembrete_privado.alertas import (
                registrar_falha_do_passo as avisar_falha_lembrete,
            )

            avisar_falha_lembrete(e)
        except Exception as e2:
            logger.exception("scheduler.lembrete_privado.alerta_falhou erro=%s", e2)


def _job_detectar_no_shows() -> None:
    """Wrapper pro cron diario — detecta no_shows e cria cadencia de remarcacao."""
    try:
        r = detectar_no_shows()
        logger.info(
            "scheduler.remarcacao detectadas=%d convertidas=%d tentativas=%d erros=%d",
            r.detectadas, r.convertidas_no_show, r.tentativas_criadas, r.erros,
        )
    except Exception as e:
        logger.exception("scheduler.remarcacao.erro_no_job erro=%s", e)


def _job_detectar_lead_nao_entrou() -> None:
    """Wrapper do check 30-em-30 min: lembrete h24 enviado + lead nao entrou."""
    try:
        r = detectar_lead_nao_entrou_grupo()
        if r.get("alertas_criados"):
            logger.info("scheduler.lembrete_h24 alertas=%d", r["alertas_criados"])
    except Exception as e:
        logger.exception("scheduler.lembrete_h24.erro_no_job erro=%s", e)


def _job_pre_call_check() -> None:
    """Wrapper do check 5-em-5 min: call em ~1h sem confirmacao."""
    try:
        r = verificar_calls_sem_confirmacao()
        if r.alertas_criados:
            logger.info(
                "scheduler.pre_call_check candidatas=%d alertas=%d",
                r.candidatas, r.alertas_criados,
            )
    except Exception as e:
        logger.exception("scheduler.pre_call_check.erro_no_job erro=%s", e)


def _job_chip_alerta() -> None:
    """Wrapper da sondagem 5-em-5 min do chip B (instancia de alerta): com 401
    nao chega connection.update nenhum, so a sondagem ve a queda."""
    try:
        r = chip_monitor.verificar_chip_alerta()
        # So fato novo: `ja_existia` a cada 5 min seria 288 linhas/dia sem informacao.
        if r.get("alerta") == "criado" or r.get("recuperado"):
            logger.info("scheduler.chip_alerta %s", r)
    except Exception as e:
        logger.exception("scheduler.chip_alerta.erro_no_job erro=%s", e)


def _job_operador_pergunta_pos_call() -> None:
    """Wrapper do check 5-em-5 min: call que acabou de passar e ainda nao tem
    veredito vira UMA pergunta de duas opcoes no WhatsApp do gestor."""
    try:
        r = job_pergunta_pos_call()
        if r.get("perguntas"):
            logger.info("scheduler.operador.pergunta perguntas=%d", r["perguntas"])
    except Exception as e:
        logger.exception("scheduler.operador.pergunta.erro_no_job erro=%s", e)


def _job_operador_incidentes() -> None:
    """Wrapper do check 2-em-2 min: abre o aviso de quebra consolidado (uma
    mensagem por incidente, apos 10 min) e manda o fechamento quando normaliza."""
    try:
        r = job_incidentes()
        if r.get("avisados") or r.get("fechados"):
            logger.info(
                "scheduler.operador.incidente avisados=%s fechados=%s",
                r.get("avisados"), r.get("fechados"),
            )
    except Exception as e:
        logger.exception("scheduler.operador.incidente.erro_no_job erro=%s", e)


def _job_operador_boletim() -> None:
    """Wrapper do cron 07h30 BR: o boletim do dia (todos os dias da semana)."""
    try:
        r = job_boletim()
        logger.info("scheduler.operador.boletim %s", r)
    except Exception as e:
        logger.exception("scheduler.operador.boletim.erro_no_job erro=%s", e)


@asynccontextmanager
async def lifespan(app: FastAPI):
    enabled = _truthy(os.getenv("SCHEDULER_ENABLED") or "true")
    scheduler: BackgroundScheduler | None = None
    if enabled:
        scheduler = BackgroundScheduler(timezone="UTC")
        scheduler.add_job(
            _job_dispatcher,
            trigger=IntervalTrigger(seconds=SCHEDULER_INTERVALO_S),
            id="dispatcher_macros",
            name="Dispatcher de macros agendadas",
            max_instances=1,  # nunca dois ciclos rodando em paralelo
            coalesce=True,    # se atrasou, roda 1 vez (nao acumula)
            misfire_grace_time=30,
        )
        # Cron diario 08h55 America/Sao_Paulo — antes das tentativas de 09h.
        # Toggle separado pra permitir desligar so a remarcacao em algum cenario.
        if _truthy(os.getenv("REMARCACAO_SCHEDULER_ENABLED") or "true"):
            scheduler.add_job(
                _job_detectar_no_shows,
                trigger=CronTrigger(hour=8, minute=55, timezone="America/Sao_Paulo"),
                id="remarcacao_detectar_no_shows",
                name="Detector diário de no-show + cadência de remarcação",
                max_instances=1,
                coalesce=True,
                misfire_grace_time=3600,  # se atrasou ate 1h, ainda roda
            )
            logger.info("scheduler.remarcacao.start cron=08:55 BR")
        else:
            logger.warning("scheduler.remarcacao.disabled REMARCACAO_SCHEDULER_ENABLED=false")

        # Lembrete h24: verifica a cada 30min se passou janela sem o lead entrar
        scheduler.add_job(
            _job_detectar_lead_nao_entrou,
            trigger=IntervalTrigger(minutes=30),
            id="lembrete_h24_check",
            name="Check lembrete h24 sem entrada no grupo",
            max_instances=1, coalesce=True, misfire_grace_time=600,
        )

        # Pre-call check: a cada 5min, alerta calls em ~1h sem confirmacao
        scheduler.add_job(
            _job_pre_call_check,
            trigger=IntervalTrigger(minutes=5),
            id="pre_call_check",
            name="Alerta 1h antes da call se nao confirmada",
            max_instances=1, coalesce=True, misfire_grace_time=300,
        )

        # Chip B (instancia de alerta): sondagem a cada 5 min. Kill switch e a
        # env ALERT_EVOLUTION_INSTANCE vazia (ai o job nao faz HTTP nenhum).
        scheduler.add_job(
            _job_chip_alerta,
            trigger=IntervalTrigger(minutes=5),
            id="chip_alerta_check",
            name="Sondagem do chip B (instancia de alerta)",
            max_instances=1, coalesce=True, misfire_grace_time=300,
        )

        # ── OPERADOR (chip B): as 3 iniciativas (catalogo, secao 2) ──────
        # Os jobs ficam SEMPRE registrados; quem manda e o kill switch
        # OPERADOR_ATIVO, lido na primeira linha de cada job, antes de
        # qualquer consulta ao banco. Operador desligado = job no-op de
        # custo zero. Pra calar so as iniciativas mantendo as respostas:
        # OPERADOR_INICIATIVAS_ATIVO=false.
        scheduler.add_job(
            _job_operador_pergunta_pos_call,
            trigger=IntervalTrigger(minutes=5),
            id="operador_pergunta_pos_call",
            name="Pergunta pos call (o lead entrou ou furou?)",
            max_instances=1, coalesce=True, misfire_grace_time=300,
        )
        scheduler.add_job(
            _job_operador_incidentes,
            trigger=IntervalTrigger(minutes=2),
            id="operador_incidentes",
            name="Aviso de quebra consolidado (abre e fecha)",
            max_instances=1, coalesce=True, misfire_grace_time=120,
        )
        # Todos os dias, inclusive sabado e domingo (decisao do gestor 06/08:
        # boletim que some e indistinguivel de sistema morto).
        scheduler.add_job(
            _job_operador_boletim,
            trigger=CronTrigger(hour=7, minute=30, timezone="America/Sao_Paulo"),
            id="operador_boletim",
            name="Boletim das 07h30 (todos os dias)",
            max_instances=1, coalesce=True, misfire_grace_time=3600,
        )

        scheduler.start()
        logger.info("scheduler.start intervalo=%ds", SCHEDULER_INTERVALO_S)
    else:
        logger.warning("scheduler.disabled SCHEDULER_ENABLED=false")

    app.state.scheduler = scheduler
    yield

    if scheduler:
        scheduler.shutdown(wait=False)
        logger.info("scheduler.shutdown")


app = FastAPI(title="Nous", version="0.1.0", lifespan=lifespan)
app.include_router(macros.router)
app.include_router(leads.router)
app.include_router(closers.router)
app.include_router(calls.router)
app.include_router(whatsapp.router)
app.include_router(funis_config.router)
app.include_router(alertas.router)
app.include_router(agente.router)
app.include_router(metricas.router)
app.include_router(mensagens_livres.router)
# Plano da call (regra pela distancia) e lembretes no privado; envio so no passo 8
app.include_router(lembretes_privado.router_calls)
app.include_router(lembretes_privado.router)
app.include_router(webhook_evolution.router)
app.include_router(webhook_evolution.dev_router)


# ── Senha do painel (opcional, por env) ─────────────────────────────────────
# Com PAINEL_SENHA preenchida, tudo que nao for /health e /webhooks exige
# usuario e senha (HTTP Basic: o proprio navegador pergunta, o front nao muda).
# Vazia = sem senha na aplicacao; ai a tranca TEM que estar no proxy na frente.
import base64 as _b64
import hmac as _hmac


@app.middleware("http")
async def _senha_do_painel(request, call_next):
    senha = (os.getenv("PAINEL_SENHA") or "").strip()
    caminho = request.url.path
    livre = (
        request.method == "OPTIONS"
        or caminho == "/health"
        or caminho.startswith("/webhooks/")
    )
    if livre:
        return await call_next(request)
    if not senha:
        # Sem senha so em desenvolvimento. Em producao o painel nao abre sem
        # ela: a API muda estado e dispara WhatsApp, nunca pode ficar aberta.
        if (os.getenv("APP_ENV") or "").strip().lower() == "development":
            return await call_next(request)
        from fastapi.responses import PlainTextResponse

        return PlainTextResponse(
            "Painel bloqueado: defina PAINEL_SENHA no arquivo .env e reinicie.",
            status_code=503,
        )
    usuario = (os.getenv("PAINEL_USUARIO") or "nous").strip()
    esperado = _b64.b64encode(f"{usuario}:{senha}".encode()).decode()
    recebido = request.headers.get("authorization") or ""
    if recebido.startswith("Basic ") and _hmac.compare_digest(recebido[6:].strip(), esperado):
        return await call_next(request)
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(
        "Senha do painel necessaria.", status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="Nous"'},
    )


cors_origins = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health():
    """Health de verdade: banco, modo da Evolution e vitalidade do scheduler.

    Antes este endpoint respondia {"status": "ok"} incondicional (so provava
    que o processo aceitava HTTP). Agora o payload carrega o diagnostico:
    - db: 'ok' ou 'erro: ...' (SELECT 1 numa sessao propria e curta)
    - modo: 'real' | 'mock' | 'degradado' (construtor do EvolutionClient nao
      faz HTTP, custo zero; o critical de degradado ja e 1x por processo)
    - chip_state_ultimo_ciclo / ultimo_ciclo_scheduler_ts: null quando o
      scheduler nunca rodou ou esta desligado (SCHEDULER_ENABLED=false)
    - status: 'ok' quando db ok e modo != 'degradado'; senao 'degradado'

    SEMPRE HTTP 200: quem chama interpreta o payload (mesmo padrao do
    /api/whatsapp/status; nao quebrar uptime checks que so olham o codigo).
    """
    db_status = "ok"
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
    except Exception as e:
        db_status = f"erro: {str(e)[:120]}"
    finally:
        db.close()

    modo = EvolutionClient().modo
    status_geral = "ok" if (db_status == "ok" and modo != "degradado") else "degradado"
    return {
        "status": status_geral,
        "db": db_status,
        "modo": modo,
        "chip_state_ultimo_ciclo": _ultimo_chip_state,
        "ultimo_ciclo_scheduler_ts": (
            _ultimo_ciclo_ts.isoformat() if _ultimo_ciclo_ts else None
        ),
    }
