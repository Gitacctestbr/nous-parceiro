from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.services import chip_monitor
from app.services.whatsapp import EvolutionClient, StatusInstancia, get_evolution_client


router = APIRouter(prefix="/api/whatsapp", tags=["whatsapp"])


class ConectarPayload(BaseModel):
    """Corpo opcional de POST /conectar.

    numero: quando preenchido (so digitos, com DDI, ex '5511999999999'), a
    Evolution devolve um pairing_code pra 'Conectar com numero de telefone'.
    Vazio → QR code pra escanear.
    """

    numero: str | None = None


@router.get("/status")
def status(client: EvolutionClient = Depends(get_evolution_client)) -> dict:
    """Estado atual do chip. Sempre 200 — quem chama interpreta o payload.

    Resposta:
      - state: open | close | connecting | refused | desconhecido
      - conectado: bool (true so quando state=open)
      - mock: bool (true em dev sem credenciais)
      - erro: string ou null
      - detalhe: info extra (instancia, etc)
      - numero: numero pareado (so digitos) quando conectado, senao null
      - verificado_em: timestamp ISO da consulta
    """
    snap: StatusInstancia = client.get_instance_state()
    monitor = chip_monitor.get_estado_monitor()
    # Numero pareado: melhor-esforco, so quando conectado (evita chamada extra
    # inutil com o chip fora). Nunca derruba o /status.
    numero = None
    if snap.conectado and not snap.mock:
        try:
            numero = client.get_numero_conectado()
        except Exception:  # defensivo — status nunca pode quebrar
            numero = None
    return {
        "state": snap.state,
        "conectado": snap.conectado,
        "mock": snap.mock,
        "erro": snap.erro,
        "detalhe": snap.detalhe,
        "instancia": client.instance_name or None,
        "numero": numero,
        "verificado_em": datetime.now(timezone.utc).isoformat(),
        # desde quando o monitor ve o chip fora (null = nao esta fora) —
        # o frontend usa pro banner "desconectado ha X min"
        "offline_desde": monitor["offline_desde"],
        "restarts_hoje": monitor["restarts_hoje"],
    }


@router.get("/grupos")
def grupos(
    forcar: bool = Query(
        default=False,
        description="Ignora o cache de 10 min e varre a Evolution de novo (botao 'recarregar' do picker)",
    ),
    client: EvolutionClient = Depends(get_evolution_client),
) -> dict:
    """Lista os grupos que o chip participa (picker de 'conectar grupo existente').

    Sempre 200 — quem chama interpreta o payload (padrao do router). Erro de
    consulta vira `erro` legivel; a UI oferece o link de convite como plano B.
    A lista fica em cache por 10 min no backend (cada varredura custa ~30 s na
    Evolution); `?forcar=1` fura o cache.
    """
    res = client.listar_grupos(forcar=forcar)
    return {
        "grupos": [
            {
                "group_jid": g.group_jid,
                "nome": g.nome,
                "participantes": g.participantes,
                "foto_url": g.foto_url,
            }
            for g in res.grupos
        ],
        "mock": res.mock,
        "erro": res.erro,
        "detalhe": res.detalhe,
    }


@router.post("/conectar")
def conectar(
    payload: ConectarPayload,
    client: EvolutionClient = Depends(get_evolution_client),
) -> dict:
    """Gera QR (ou pairing code por numero) pra parear um WhatsApp na instancia.

    Se o chip ja esta conectado, nao forca novo pareamento (retorna ja_conectado).
    Qualquer aparelho que escanear/parear vira o chip do Nous.
    """
    numero = None
    if payload.numero:
        numero = "".join(c for c in payload.numero if c.isdigit()) or None

    estado = client.get_instance_state()
    if estado.conectado and not estado.mock:
        return {
            "ja_conectado": True,
            "qr_base64": None,
            "qr_code": None,
            "pairing_code": None,
            "mock": False,
            "erro": None,
            "instancia": client.instance_name or None,
        }

    res = client.connect_instance(numero)
    return {
        "ja_conectado": res.ja_conectado,
        "qr_base64": res.qr_base64,
        "qr_code": res.qr_code,
        "pairing_code": res.pairing_code,
        "mock": res.mock,
        "erro": res.erro,
        "instancia": client.instance_name or None,
    }


@router.post("/reiniciar")
def reiniciar(client: EvolutionClient = Depends(get_evolution_client)) -> dict:
    """Reinicia a instancia (desliga-e-liga) reusando a sessao salva.

    Primeira coisa a tentar quando o chip trava sem ter mudado de numero —
    foi o que recuperou o incidente 2026-07-06. Nao pede QR.

    Passa pelo freio do chip_monitor (cooldown + teto diario compartilhados com
    o auto-restart): rajada de cliques vira no-op apos o primeiro, e o monitor
    nao fica cego pros restarts manuais.
    """
    vaga = chip_monitor.registrar_restart_manual()
    if not vaga["permitido"]:
        legivel = (
            "Aguarde alguns segundos entre tentativas de reiniciar o chip."
            if vaga["motivo"] == "em_cooldown"
            else "Limite de reinícios do dia atingido. Use o QR Code ou o código pra reconectar."
        )
        return {"sucesso": False, "mock": False, "erro": legivel, "detalhe": vaga["motivo"], "throttled": True}
    r = client.restart_instance()
    return {"sucesso": r.sucesso, "mock": r.mock, "erro": r.erro, "detalhe": r.detalhe}


@router.post("/desconectar")
def desconectar(client: EvolutionClient = Depends(get_evolution_client)) -> dict:
    """Encerra a sessao atual pra parear OUTRO numero (troca de chip).

    Acao destrutiva: derruba o numero conectado. A UI confirma antes.
    """
    r = client.logout_instance()
    return {"sucesso": r.sucesso, "mock": r.mock, "erro": r.erro, "detalhe": r.detalhe}
