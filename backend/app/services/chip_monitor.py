"""Monitor do chip WhatsApp: detecta queda, alerta o humano e tenta recuperar.

Nascido do incidente 2026-07-06: o chip nous-prod ficou 1,5 dia preso em
state='connecting' e o gestor nao soube — o unico canal de alerta era o
WhatsApp do proprio chip caido (o alarme de incendio DENTRO da casa em chamas).

Este modulo quebra o catch-22 em 3 camadas, todas independentes do chip:

1. ALERTA NO BANCO — apos CHIP_ALERTA_OFFLINE_APOS_S (default 10min) de queda
   continua, cria AlertaHumano tipo='chip_desconectado' (1 por queda, nao 1 por
   ciclo). O frontend exibe banner vermelho + alerta na lista. Resolvido
   automaticamente quando o chip volta.
2. CANAL OUT-OF-BAND EM 3 DEGRAUS (agente/notificacao.enviar_alerta_out_of_band):
   instancia de alerta (chip B, ALERT_EVOLUTION_INSTANCE), webhook
   ALERT_WEBHOOK_URL (ntfy.sh, Telegram bot, Slack, qualquer endpoint HTTP) e,
   em ultimo caso, o chip principal. Para no primeiro degrau que funcionar;
   sem canal nenhum configurado, so loga.
3. AUTO-RESTART CONSERVADOR — apos CHIP_RESTART_APOS_S (default 5min) offline,
   chama POST /instance/restart na Evolution (a acao exata que recuperou o
   incidente real), com cooldown CHIP_RESTART_COOLDOWN_S (default 30min) e teto
   CHIP_RESTART_MAX_POR_DIA (default 6). Desligavel via CHIP_AUTO_RESTART=false.
   Nao ha risco de perder pareamento: restart reusa as credenciais salvas; se a
   sessao foi invalidada de vez, o restart nao piora (ja estava sem sessao).

Estado em memoria de modulo (processo unico do backend; reinicio do container
zera contadores — aceitavel, o pior caso e um alerta/restart a mais).

Chamado pelo _job_dispatcher (main.py) a cada ciclo de 30s com o status ja
consultado — zero chamadas HTTP extras. O webhook connection.update tambem
alimenta o monitor (registrar_evento_webhook) pra reacao mais rapida.

Chip B (a instancia de alerta, degrau 1 do canal out-of-band): sondado por
`verificar_chip_alerta`, job proprio a cada 5 min em main.py. Com 401 a
Evolution nao emite connection.update nenhum, entao so a sondagem enxerga a
queda. Queda = 1 AlertaHumano (tipo `outro`, payload fonte=FONTE_CHIP_ALERTA)
+ 1 aviso pela mesma cadeia (que entao entrega pelo chip A).
Defensivo: NUNCA levanta excecao.
"""
from __future__ import annotations

import logging
import os
import threading
import time as time_mod
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import select

from app.database import SessionLocal
from app.models.alerta_humano import AlertaHumano
from app.services.whatsapp import (
    EvolutionClient,
    StatusInstancia,
    get_alert_evolution_client,
    nome_instancia_alerta,
)

if TYPE_CHECKING:
    from app.services.agente.notificacao import ResultadoAlertaOOB


logger = logging.getLogger("nous.chip_monitor")


_lock = threading.Lock()
_offline_desde_mono: float | None = None
_offline_desde_utc: datetime | None = None
_ultimo_restart_mono: float | None = None
_restarts_dia: str = ""       # data ISO (UTC) do contador
_restarts_hoje: int = 0

# Chip B (instancia de alerta): queda em curso, mesma mecanica do chip A.
_offline_desde_mono_alerta: float | None = None
_offline_desde_utc_alerta: datetime | None = None

# Carimbo no payload do AlertaHumano (tipo `outro`) da queda do chip B: e por
# ele que a sondagem acha o alerta aberto (1 por queda, sobrevive a restart).
FONTE_CHIP_ALERTA = "chip_monitor_alerta"


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in {"1", "true", "yes", "sim", "on"}


def _env_int(nome: str, default: int) -> int:
    try:
        return int(os.getenv(nome) or default)
    except ValueError:
        return default


def get_estado_monitor() -> dict:
    """Snapshot pro endpoint /api/whatsapp/status (banner do frontend)."""
    with _lock:
        return {
            "offline_desde": _offline_desde_utc.isoformat() if _offline_desde_utc else None,
            "restarts_hoje": _restarts_hoje,
        }


def registrar_restart_manual() -> dict:
    """Reserva uma vaga pro restart MANUAL (botao 'Reiniciar chip' da UI),
    compartilhando o MESMO cooldown+teto do auto-restart.

    Motivo (auditoria 2026-07-10): o endpoint /reiniciar batia em
    restart_instance() direto, sem freio e sem tocar no contador do monitor.
    Rajada de cliques durante uma queda (exatamente quando o botao e usado)
    poderia desestabilizar o chip, e o monitor ficava cego (podia empilhar um
    auto-restart logo depois). Aqui o manual passa pelo mesmo lock/estado:
    cooldown curto proprio (CHIP_RESTART_MANUAL_COOLDOWN_S, default 60s) mas
    reservando _ultimo_restart_mono — o que tambem segura o auto-restart (que
    usa cooldown de 30min sobre o mesmo timestamp) logo apos um manual.

    Retorna {'permitido': bool, 'motivo': str}. NUNCA levanta (fail-open: se o
    guard quebrar, permite — o operador PRECISA conseguir reconectar)."""
    global _ultimo_restart_mono, _restarts_dia, _restarts_hoje
    try:
        cooldown = _env_int("CHIP_RESTART_MANUAL_COOLDOWN_S", 60)
        max_dia = _env_int("CHIP_RESTART_MAX_POR_DIA", 6)
        agora_mono = time_mod.monotonic()
        hoje = datetime.now(timezone.utc).date().isoformat()
        with _lock:
            if _restarts_dia != hoje:
                _restarts_dia = hoje
                _restarts_hoje = 0
            if _ultimo_restart_mono is not None and (agora_mono - _ultimo_restart_mono) < cooldown:
                return {"permitido": False, "motivo": "em_cooldown"}
            if _restarts_hoje >= max_dia:
                return {"permitido": False, "motivo": "teto_diario_atingido"}
            # Reserva a vaga ANTES do HTTP (igual _tentar_restart) — corrida vira no-op.
            _ultimo_restart_mono = agora_mono
            _restarts_hoje += 1
        logger.warning("chip_monitor.restart_manual.reservado tentativa_do_dia=%d", _restarts_hoje)
        return {"permitido": True, "motivo": "reservado"}
    except Exception as e:  # fail-open: guard nunca pode impedir a reconexao
        logger.exception("chip_monitor.restart_manual.erro erro=%s", e)
        return {"permitido": True, "motivo": "guard_falhou"}


def registrar_evento_webhook(state: str) -> None:
    """Reacao imediata ao webhook connection.update (antes era so logado).

    'close'/'connecting': marca inicio da queda na hora (nao espera o proximo
    ciclo). 'open': o proximo ciclo do dispatcher confirma e resolve o alerta —
    nao resolvemos aqui porque o webhook pode chegar fora de ordem.
    """
    global _offline_desde_mono, _offline_desde_utc
    try:
        if state in ("close", "connecting", "refused"):
            with _lock:
                if _offline_desde_mono is None:
                    _offline_desde_mono = time_mod.monotonic()
                    _offline_desde_utc = datetime.now(timezone.utc)
            logger.warning("chip_monitor.queda_via_webhook state=%s", state)
    except Exception as e:  # defensivo — webhook nunca pode quebrar
        logger.exception("chip_monitor.webhook.erro erro=%s", e)


def registrar_ciclo(status: StatusInstancia, client: EvolutionClient | None = None) -> dict:
    """Alimenta o monitor com o status do ciclo. Retorna resumo de acoes."""
    try:
        return _registrar_ciclo(status, client)
    except Exception as e:  # ultima linha de defesa
        logger.exception("chip_monitor.erro_inesperado erro=%s", e)
        return {"erro": str(e)}


def _registrar_ciclo(status: StatusInstancia, client: EvolutionClient | None) -> dict:
    global _offline_desde_mono, _offline_desde_utc
    acoes: dict = {"offline": False}

    if status.mock:
        return acoes

    if status.conectado:
        with _lock:
            estava_offline = _offline_desde_mono is not None
            offline_utc = _offline_desde_utc
            _offline_desde_mono = None
            _offline_desde_utc = None
        if estava_offline:
            acoes["recuperado"] = True
            _resolver_alerta_aberto(offline_utc)
        elif not _conferiu_alerta_orfao[0]:
            # Uma vez por processo: o backend reiniciou DURANTE uma queda e a
            # memoria nao sabe dela. Sem isto o alerta ficava aberto pra sempre
            # e as proximas quedas nasciam mudas ("ja existia").
            _conferiu_alerta_orfao[0] = True
            _resolver_alerta_aberto(None)
        return acoes

    # ---- offline ----
    acoes["offline"] = True
    agora_mono = time_mod.monotonic()
    with _lock:
        if _offline_desde_mono is None:
            _offline_desde_mono = agora_mono
            _offline_desde_utc = datetime.now(timezone.utc)
        offline_s = agora_mono - _offline_desde_mono
    acoes["offline_s"] = int(offline_s)

    restart_apos = _env_int("CHIP_RESTART_APOS_S", 300)
    if _truthy(os.getenv("CHIP_AUTO_RESTART") or "true") and offline_s >= restart_apos:
        acoes["restart"] = _tentar_restart(client or EvolutionClient(), offline_s)

    alerta_apos = _env_int("CHIP_ALERTA_OFFLINE_APOS_S", 600)
    if offline_s >= alerta_apos:
        acoes["alerta"] = _garantir_alerta(status, offline_s)

    return acoes


def _tentar_restart(client: EvolutionClient, offline_s: float) -> str:
    """Restart com cooldown e teto diario. Retorna o que aconteceu (pra log)."""
    global _ultimo_restart_mono, _restarts_dia, _restarts_hoje

    cooldown = _env_int("CHIP_RESTART_COOLDOWN_S", 1800)
    max_dia = _env_int("CHIP_RESTART_MAX_POR_DIA", 6)
    agora_mono = time_mod.monotonic()
    hoje = datetime.now(timezone.utc).date().isoformat()

    with _lock:
        if _restarts_dia != hoje:
            _restarts_dia = hoje
            _restarts_hoje = 0
        if _ultimo_restart_mono is not None and (agora_mono - _ultimo_restart_mono) < cooldown:
            return "em_cooldown"
        if _restarts_hoje >= max_dia:
            return "teto_diario_atingido"
        # Reserva a vaga antes do HTTP (evita restart duplo em corrida)
        _ultimo_restart_mono = agora_mono
        _restarts_hoje += 1

    logger.warning(
        "chip_monitor.auto_restart offline_ha=%ds tentativa_do_dia=%d",
        int(offline_s), _restarts_hoje,
    )
    r = client.restart_instance()
    if r.erro:
        logger.error("chip_monitor.auto_restart.falhou erro=%s", r.erro)
        return f"falhou: {r.erro}"
    return "disparado"


def _garantir_alerta(status: StatusInstancia, offline_s: float) -> str:
    """Cria o alerta de chip caido UMA vez por queda (idempotente via banco)."""
    db = SessionLocal()
    try:
        aberto = db.scalar(
            select(AlertaHumano.id).where(
                AlertaHumano.tipo == "chip_desconectado",
                AlertaHumano.resolvido_em.is_(None),
            ).limit(1)
        )
        if aberto is not None:
            return "ja_existia"

        alerta = AlertaHumano(
            call_id=None,
            tipo="chip_desconectado",
            payload={
                "motivo": (
                    f"Chip do WhatsApp sem conexao ha {int(offline_s // 60)} minutos "
                    f"(state={status.state}). Cadencia de TODAS as calls pausada ate reconectar."
                ),
                "state": status.state,
                "erro": status.erro,
                "offline_desde": _offline_desde_utc.isoformat() if _offline_desde_utc else None,
                "fonte": "chip_monitor",
            },
        )
        db.add(alerta)
        db.commit()
        logger.error(
            "chip_monitor.alerta_criado offline_ha=%ds state=%s", int(offline_s), status.state,
        )
        _notificar_out_of_band(
            "[Nous] ALERTA chip do WhatsApp DESCONECTADO ha "
            f"{int(offline_s // 60)} minutos (state={status.state}). "
            "Cadencia de todas as calls pausada. O sistema tenta reconectar sozinho; "
            "se este aviso repetir, verifique a Evolution na VPS."
        )
        return "criado"
    finally:
        db.close()


_conferiu_alerta_orfao = [False]


def _resolver_alerta_aberto(offline_desde: datetime | None) -> None:
    """Chip voltou: fecha o alerta aberto e avisa recuperacao."""
    db = SessionLocal()
    try:
        alerta = db.scalar(
            select(AlertaHumano).where(
                AlertaHumano.tipo == "chip_desconectado",
                AlertaHumano.resolvido_em.is_(None),
            ).limit(1)
        )
        agora = datetime.now(timezone.utc)
        fora_min = int((agora - offline_desde).total_seconds() // 60) if offline_desde else None
        if alerta is not None:
            alerta.resolvido_em = agora
            payload = dict(alerta.payload or {})
            payload["recuperado_em"] = agora.isoformat()
            payload["fora_por_min"] = fora_min
            alerta.payload = payload
            db.commit()
            logger.warning("chip_monitor.recuperado alerta=%s fora_por_min=%s", alerta.id, fora_min)
            _notificar_out_of_band(
                "[Nous] Chip do WhatsApp RECONECTADO"
                + (f" (ficou fora ~{fora_min} min). " if fora_min is not None else ". ")
                +
                "Cadencia retomada; macros de calls ja passadas sao descartadas sozinhas."
            )
        else:
            logger.info("chip_monitor.recuperado_sem_alerta fora_por_min=%s", fora_min)
    finally:
        db.close()


def _notificar_out_of_band(texto: str) -> "ResultadoAlertaOOB":
    """Aviso fora do chip principal. Nunca levanta; devolve o resultado da cadeia.

    Virou wrapper fino da cadeia central de 3 degraus em
    agente/notificacao.enviar_alerta_out_of_band: instancia de alerta (chip B),
    webhook ALERT_WEBHOOK_URL e, em ultimo caso, o chip principal. O webhook
    continua funcionando exatamente como antes (agora e o degrau 2 da cadeia).
    """
    # Import local (padrao do repo): evita surpresa de ordem de import na
    # subida do modulo. Nao ha ciclo (notificacao nao importa chip_monitor).
    from app.services.agente.notificacao import enviar_alerta_out_of_band

    r = enviar_alerta_out_of_band(texto)
    if r.sucesso:
        logger.info("chip_monitor.out_of_band.enviado canal=%s", r.canal)
    else:
        logger.error(
            "chip_monitor.out_of_band.falhou detalhe=%s tentativas=%s",
            r.detalhe, " | ".join(r.tentativas),
        )
    return r


# ---------------------------------------------------------------------------
# Chip B (instancia de alerta): sondagem a cada 5 min
# ---------------------------------------------------------------------------


def verificar_chip_alerta() -> dict:
    """Sonda o chip B e alerta se ele esta caido ha CHIP_ALERTA_OFFLINE_APOS_S.

    ALERT_EVOLUTION_INSTANCE vazia (kill switch do canal) = nenhum HTTP.
    Retorna resumo de acoes. NUNCA levanta.
    """
    try:
        return _verificar_chip_alerta()
    except Exception as e:  # ultima linha de defesa
        logger.exception("chip_monitor.alerta.erro_inesperado erro=%s", e)
        return {"erro": str(e)}


def _verificar_chip_alerta() -> dict:
    global _offline_desde_mono_alerta, _offline_desde_utc_alerta
    acoes: dict = {"offline": False}

    nome_b = nome_instancia_alerta()
    if nome_b == "":
        acoes["pulado"] = "ALERT_EVOLUTION_INSTANCE vazia"
        return acoes

    status = get_alert_evolution_client().get_instance_state()
    if status.mock:
        return acoes

    if status.conectado:
        with _lock:
            offline_utc = _offline_desde_utc_alerta
            _offline_desde_mono_alerta = None
            _offline_desde_utc_alerta = None
        # Resolve pelo banco, nao pela memoria: alerta aberto antes de um
        # restart tambem fecha quando o chip volta.
        if _resolver_alerta_chip_b(nome_b, offline_utc):
            acoes["recuperado"] = True
        return acoes

    acoes["offline"] = True
    agora_mono = time_mod.monotonic()
    with _lock:
        if _offline_desde_mono_alerta is None:
            _offline_desde_mono_alerta = agora_mono
            _offline_desde_utc_alerta = datetime.now(timezone.utc)
        offline_s = agora_mono - _offline_desde_mono_alerta
    acoes["offline_s"] = int(offline_s)

    if offline_s >= _env_int("CHIP_ALERTA_OFFLINE_APOS_S", 600):
        acoes["alerta"] = _garantir_alerta_chip_b(nome_b, status, offline_s)
    return acoes


def _alerta_chip_b_aberto(colunas):
    """SELECT do alerta de chip B ainda aberto (o carimbo `fonte` o distingue
    dos outros `outro`, que sao do agente e tem call)."""
    return (
        select(colunas)
        .where(
            AlertaHumano.tipo == "outro",
            AlertaHumano.resolvido_em.is_(None),
            AlertaHumano.payload["fonte"].astext == FONTE_CHIP_ALERTA,
        )
        .limit(1)
    )


def _garantir_alerta_chip_b(nome_b: str, status: StatusInstancia, offline_s: float) -> str:
    """Cria o alerta de chip B caido UMA vez por queda (idempotente via banco)."""
    db = SessionLocal()
    try:
        if db.scalar(_alerta_chip_b_aberto(AlertaHumano.id)) is not None:
            return "ja_existia"

        minutos = int(offline_s // 60)
        # Nasce carimbado: o renotificar_pendentes (outra thread, 30 s) nao pode
        # achar a linha sem carimbo durante o HTTP da cadeia e mandar o mesmo
        # fato 2x. Se a entrega falhar, o carimbo volta a NULL e o retry assume.
        alerta = AlertaHumano(
            call_id=None,
            tipo="outro",
            notificado_em=datetime.now(timezone.utc),
            payload={
                "motivo": (
                    f"Chip B de alerta ({nome_b}) sem conexao ha {minutos} minutos "
                    f"(state={status.state}, erro={status.erro}). Queda do chip "
                    "principal nao chega por ele ate reconectar."
                ),
                "state": status.state,
                "erro": status.erro,
                "instancia": nome_b,
                "offline_desde": (
                    _offline_desde_utc_alerta.isoformat() if _offline_desde_utc_alerta else None
                ),
                "fonte": FONTE_CHIP_ALERTA,
            },
        )
        db.add(alerta)
        db.commit()
        logger.error(
            "chip_monitor.alerta_chip_b.criado instancia=%s offline_ha=%ds state=%s erro=%s",
            nome_b, int(offline_s), status.state, status.erro,
        )
        r = _notificar_out_of_band(
            f"[Nous] ALERTA chip B de alerta ({nome_b}) DESCONECTADO ha {minutos} minutos "
            f"(state={status.state}). Se o chip principal cair, o aviso nao sai por ele. "
            "Reconecte a instancia na Evolution (QR code) na VPS."
        )
        if not r.sucesso:
            alerta.notificado_em = None
            db.commit()
        return "criado"
    finally:
        db.close()


def _resolver_alerta_chip_b(nome_b: str, offline_desde: datetime | None) -> bool:
    """Chip B voltou: fecha o alerta aberto (se houver) e avisa. True se fechou."""
    db = SessionLocal()
    try:
        alerta = db.scalar(_alerta_chip_b_aberto(AlertaHumano))
        if alerta is None:
            return False
        agora = datetime.now(timezone.utc)
        payload = dict(alerta.payload or {})
        # Apos restart a memoria nao sabe desde quando: vale o carimbo do alerta.
        inicio = offline_desde
        if inicio is None and payload.get("offline_desde"):
            try:
                inicio = datetime.fromisoformat(payload["offline_desde"])
            except ValueError:
                inicio = None
        fora_min = int((agora - inicio).total_seconds() // 60) if inicio else None
        alerta.resolvido_em = agora
        payload["recuperado_em"] = agora.isoformat()
        payload["fora_por_min"] = fora_min
        alerta.payload = payload
        db.commit()
        logger.warning(
            "chip_monitor.alerta_chip_b.recuperado alerta=%s fora_por_min=%s", alerta.id, fora_min,
        )
        _notificar_out_of_band(
            f"[Nous] Chip B de alerta ({nome_b}) RECONECTADO (ficou fora ~{fora_min} min)."
        )
        return True
    finally:
        db.close()
