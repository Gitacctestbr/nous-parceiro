"""Configura o chip B de alerta na Evolution (instancia de alerta).

Motivacao: o incidente 2026-07-06 mostrou que o unico canal de alerta era o
WhatsApp do proprio chip caido, o alarme de incendio DENTRO da casa em chamas.
O chip B e um segundo numero, numa instancia separada da MESMA Evolution, que
envia os alertas pro ALERT_WHATSAPP_NUMBER (chip A) mesmo com o chip principal
fora do ar. Este script cria a instancia e pareia o chip B, de forma
idempotente (rodar de novo nao quebra nada).

Endpoints Evolution v2 usados:
- GET  /instance/fetchInstances?instanceName={nome}   confere se ja existe
- POST /instance/create                               cria (WHATSAPP-BAILEYS)
- GET  /instance/connect/{nome}                       pairing code ou QR
  (via EvolutionClient.connect_instance, o cliente de producao)
- GET  /instance/connectionState/{nome}               poll ate 'open'
  (via EvolutionClient.get_instance_state)

Uso (de dentro do container backend ou do diretorio backend/):
    python3 scripts/setup_chip_alerta.py --numero 55XXXXXXXXXXX
    python3 scripts/setup_chip_alerta.py --qr

Exit codes:
    0  chip B conectado (ou ja estava)
    1  erro de configuracao, criacao ou pareamento
    2  timeout esperando o pareamento (rode de novo, o connect gera codigo novo)

Sanitizacao: nenhum numero de telefone real mora neste arquivo; o numero do
chip B entra SO por argumento de CLI. O QR (quando necessario) e gravado FORA
do repo git (default /tmp) pelo mesmo motivo.
"""
from __future__ import annotations

import argparse
import base64
import os
import sys
import time
from pathlib import Path

# Garante o import de app.services.whatsapp rodando de qualquer diretorio:
# aponta pro diretorio backend/ (pai de scripts/).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx

from app.services.whatsapp import EvolutionClient, nome_instancia_alerta


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in {"1", "true", "yes", "sim", "on"}


def _instancia_existe(base_url: str, api_key: str, nome: str) -> bool:
    """Confere na Evolution se a instancia ja existe (httpx cru de proposito:
    operacao administrativa de uso unico, nao inflar o cliente de producao)."""
    url = f"{base_url}/instance/fetchInstances"
    try:
        with httpx.Client(timeout=15.0) as client:
            r = client.get(url, headers={"apikey": api_key}, params={"instanceName": nome})
    except httpx.HTTPError as e:
        print(f"Aviso: nao consegui consultar as instancias ({e}). Vou tentar criar mesmo assim.")
        return False
    if r.status_code != 200:
        return False
    try:
        data = r.json()
    except ValueError:
        return False
    # Evolution v2 devolve lista de instancias; formatos variam por build,
    # entao procuramos o nome em qualquer nivel razoavel da resposta.
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            inst = item.get("instance") if isinstance(item.get("instance"), dict) else item
            if inst.get("instanceName") == nome or inst.get("name") == nome:
                return True
    return False


def _criar_instancia(base_url: str, api_key: str, nome: str) -> bool:
    """Cria a instancia. True = criada ou ja existia (idempotente)."""
    url = f"{base_url}/instance/create"
    payload = {"instanceName": nome, "integration": "WHATSAPP-BAILEYS", "qrcode": False}
    try:
        with httpx.Client(timeout=30.0) as client:
            r = client.post(url, headers={"apikey": api_key, "Content-Type": "application/json"}, json=payload)
    except httpx.HTTPError as e:
        print(f"Erro de rede ao criar a instancia: {e}")
        return False
    if r.status_code in (200, 201):
        print(f"Instancia '{nome}' criada na Evolution.")
        return True
    corpo = r.text.lower()
    if 400 <= r.status_code < 500 and ("already" in corpo or "in use" in corpo):
        print(f"Instancia '{nome}' ja existia. Seguindo (idempotente).")
        return True
    print(f"Erro ao criar a instancia. HTTP {r.status_code}: {r.text[:300]}")
    return False


def _configurar_webhook(base_url: str, api_key: str, nome: str) -> bool:
    """Aponta o webhook da instancia pro backend (idempotente: set sobrescreve).

    Sem isso, mensagem que chega no chip B morre na Evolution e nunca alcanca
    o operador (gap descoberto em 06/08/2026: a instancia nasceu sem webhook e
    o teste E2E do operador nao teria como funcionar). Espelha a config da
    nous-prod: mesma URL interna e o mesmo WEBHOOK_SECRET no header, so que
    com o cardapio minimo de eventos que o operador precisa.
    """
    segredo = os.getenv("WEBHOOK_SECRET") or ""
    if not segredo:
        print("WEBHOOK_SECRET vazio no ambiente: webhook NAO configurado.")
        return False
    url = f"{base_url}/webhook/set/{nome}"
    payload = {
        "webhook": {
            "enabled": True,
            "url": (os.getenv("WEBHOOK_URL_INTERNA") or "http://backend:8000/webhooks/evolution"),
            "headers": {"apikey": segredo, "Content-Type": "application/json"},
            "events": ["MESSAGES_UPSERT", "CONNECTION_UPDATE"],
        }
    }
    try:
        with httpx.Client(timeout=30.0) as client:
            r = client.post(url, headers={"apikey": api_key, "Content-Type": "application/json"}, json=payload)
    except httpx.HTTPError as e:
        print(f"Erro de rede ao configurar o webhook: {e}")
        return False
    if r.status_code in (200, 201):
        print(f"Webhook da '{nome}' apontado pro backend (MESSAGES_UPSERT, CONNECTION_UPDATE).")
        return True
    print(f"Erro ao configurar o webhook. HTTP {r.status_code}: {r.text[:300]}")
    return False


def _salvar_qr(qr_base64: str, caminho: str) -> bool:
    """Decodifica o data URI do QR e grava o PNG em `caminho`."""
    try:
        dados = qr_base64.split(",", 1)[1] if qr_base64.startswith("data:") else qr_base64
        Path(caminho).write_bytes(base64.b64decode(dados))
        return True
    except Exception as e:
        print(f"Nao consegui gravar o QR em {caminho}: {e}")
        return False


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Cria e pareia a instancia do chip B de alerta na Evolution.",
    )
    parser.add_argument(
        "--numero",
        help="Numero do chip B, SO digitos com DDI (ex: 55XXXXXXXXXXX). Obrigatorio a menos que use --qr.",
    )
    parser.add_argument(
        "--qr", action="store_true",
        help="Forca o fluxo por QR code em vez de pairing code por numero.",
    )
    parser.add_argument(
        "--arquivo-qr", default="/tmp/nous-chip-alerta-qr.png",
        help="Onde gravar o PNG do QR (default /tmp, FORA do repo por sanitizacao).",
    )
    parser.add_argument(
        "--timeout-pareamento", type=int, default=120,
        help="Segundos esperando o pareamento completar (default 120).",
    )
    args = parser.parse_args()

    # a. Configuracao: sem env essencial nao da pra falar com a Evolution.
    if _truthy(os.getenv("EVOLUTION_MOCK")):
        print(
            "EVOLUTION_MOCK esta ligado. Em modo mock nada e criado de verdade na "
            "Evolution, entao este script se recusa a rodar. Rode no ambiente com "
            "a Evolution real (EVOLUTION_MOCK vazio)."
        )
        return 1

    base_url = (os.getenv("EVOLUTION_API_URL") or "").rstrip("/")
    api_key = os.getenv("EVOLUTION_API_KEY") or ""
    nome = nome_instancia_alerta()
    if not base_url or not api_key:
        print(
            "Faltou configuracao: EVOLUTION_API_URL e EVOLUTION_API_KEY precisam "
            "estar no ambiente (mesmo .env do backend)."
        )
        return 1
    if not nome:
        print(
            "ALERT_EVOLUTION_INSTANCE esta vazia (kill switch do canal de alerta). "
            "Defina um nome (ou remova a variavel pra usar o default nous-alerta)."
        )
        return 1

    if not args.qr:
        if not args.numero:
            print("Informe --numero (so digitos com DDI) ou use --qr pro fluxo por QR code.")
            return 1
        if not args.numero.isdigit() or not (10 <= len(args.numero) <= 15):
            print("Numero invalido: use SO digitos com DDI, entre 10 e 15 digitos (ex: 55XXXXXXXXXXX).")
            return 1

    # c. Existencia + criacao idempotente.
    if _instancia_existe(base_url, api_key, nome):
        print(f"Instancia '{nome}' ja existe na Evolution.")
    elif not _criar_instancia(base_url, api_key, nome):
        return 1

    # c2. Webhook SEMPRE (idempotente): instancia sem webhook e operador surdo.
    if not _configurar_webhook(base_url, api_key, nome):
        return 1

    # d. Pareamento: reusa o cliente de producao. registrar_na_janela=False
    # porque o chip B nao participa da janela anti-ban do chip principal.
    client = EvolutionClient(instance_name=nome, registrar_na_janela=False)
    conexao = client.connect_instance(numero=None if args.qr else args.numero)

    if conexao.ja_conectado:
        print("Chip B ja conectado. Nada a fazer.")
        return 0
    if conexao.erro:
        print(f"Erro ao pedir o pareamento: {conexao.erro}")
        return 1

    if conexao.pairing_code:
        print("")
        print("=" * 46)
        print(f"   CODIGO DE PAREAMENTO:  {conexao.pairing_code}")
        print("=" * 46)
        print("")
        print("No celular do chip B: abra o WhatsApp, va em Aparelhos conectados,")
        print("toque em Conectar aparelho, depois em Conectar com numero de telefone,")
        print("e digite o codigo acima.")
    elif conexao.qr_base64:
        # Fallback documentado: alguns builds da Evolution nao devolvem
        # pairingCode; nesse caso sai o QR em arquivo local fora do repo.
        if not _salvar_qr(conexao.qr_base64, args.arquivo_qr):
            return 1
        print(f"QR code gravado em: {args.arquivo_qr}")
        print("No celular do chip B: WhatsApp, Aparelhos conectados, Conectar aparelho,")
        print("e escaneie o QR desse arquivo.")
    else:
        print("A Evolution nao devolveu nem pairing code nem QR. Rode de novo em instantes.")
        return 1

    # e. Poll ate conectar (ou estourar o timeout).
    limite = time.monotonic() + args.timeout_pareamento
    while time.monotonic() < limite:
        time.sleep(10)
        status = client.get_instance_state()
        print(f"Estado da instancia: {status.state}" + (f" (erro: {status.erro})" if status.erro else ""))
        if status.state == "open":
            print("Chip B conectado. Canal de alerta out-of-band pronto.")
            return 0

    print(
        f"Timeout de {args.timeout_pareamento}s esperando o pareamento. "
        "Rode o script de novo (idempotente: o connect gera um codigo novo)."
    )
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nInterrompido. Rode de novo quando quiser (idempotente).")
        sys.exit(2)
    except Exception as e:  # sem stack trace cru pro usuario leigo
        print(f"Erro inesperado: {type(e).__name__}: {e}")
        sys.exit(1)
