"""Prepara a instancia do chip principal do Nous na Evolution.

Roda uma vez depois de instalar (e pode rodar de novo: nao quebra nada).

O que ele faz.
1. Cria a instancia EVOLUTION_INSTANCE_NAME, sem pedir QR aqui. O QR sai na
   tela Conexao do painel, onde voce pareia o numero.
2. Aponta o webhook da instancia para o backend, com o WEBHOOK_SECRET no
   header apikey e os eventos que o sistema usa.
3. Aplica os ajustes da instancia (nao recusa ligacao, enxerga grupo, nao
   fica online o tempo todo, nao marca como lido, nao puxa historico antigo).

Uso, de dentro do container do backend (le o mesmo .env dele).
    docker compose exec backend python scripts/setup_chip_principal.py

Saida 0 = tudo configurado. Saida 1 = erro de configuracao ou da Evolution.
"""
from __future__ import annotations

import os
import sys

import httpx

# Eventos que o Nous escuta.
EVENTOS = ["MESSAGES_UPSERT", "CONNECTION_UPDATE", "GROUP_PARTICIPANTS_UPDATE", "QRCODE_UPDATED"]

# Nao recusa ligacao, enxerga grupo, nao
# fica online o tempo todo, nao marca como lido e nao puxa historico antigo.
AJUSTES = {
    "rejectCall": False,
    "msgCall": "",
    "groupsIgnore": False,
    "alwaysOnline": False,
    "readMessages": False,
    "readStatus": False,
    "syncFullHistory": False,
}

WEBHOOK_PADRAO = "http://backend:8000/webhooks/evolution"


def _ligado(valor: str | None) -> bool:
    return (valor or "").strip().lower() in {"1", "true", "yes", "sim", "on"}


def _instancia_existe(cliente: httpx.Client, base_url: str, nome: str) -> bool:
    r = cliente.get(f"{base_url}/instance/fetchInstances", params={"instanceName": nome})
    if r.status_code != 200:
        return False
    try:
        dados = r.json()
    except ValueError:
        return False
    # O formato da lista varia por build da Evolution, entao o nome e procurado
    # no item e no objeto "instance" de cada item.
    if not isinstance(dados, list):
        return False
    for item in dados:
        if not isinstance(item, dict):
            continue
        inst = item.get("instance") if isinstance(item.get("instance"), dict) else item
        if inst.get("instanceName") == nome or inst.get("name") == nome:
            return True
    return False


def _criar(cliente: httpx.Client, base_url: str, nome: str) -> bool:
    payload = {"instanceName": nome, "integration": "WHATSAPP-BAILEYS", "qrcode": False}
    r = cliente.post(f"{base_url}/instance/create", json=payload)
    if r.status_code in (200, 201):
        print(f"Instancia '{nome}' criada.")
        return True
    corpo = r.text.lower()
    if 400 <= r.status_code < 500 and ("already" in corpo or "in use" in corpo):
        print(f"Instancia '{nome}' ja existia.")
        return True
    print(f"Erro ao criar a instancia. HTTP {r.status_code}. {r.text[:300]}")
    return False


def _webhook(cliente: httpx.Client, base_url: str, nome: str, url: str, segredo: str) -> bool:
    payload = {
        "webhook": {
            "enabled": True,
            "url": url,
            "headers": {"apikey": segredo, "Content-Type": "application/json"},
            "byEvents": False,
            "base64": False,
            "events": EVENTOS,
        }
    }
    r = cliente.post(f"{base_url}/webhook/set/{nome}", json=payload)
    if r.status_code in (200, 201):
        print(f"Webhook apontado para {url} ({', '.join(EVENTOS)}).")
        return True
    print(f"Erro ao configurar o webhook. HTTP {r.status_code}. {r.text[:300]}")
    return False


def _ajustes(cliente: httpx.Client, base_url: str, nome: str) -> bool:
    r = cliente.post(f"{base_url}/settings/set/{nome}", json=AJUSTES)
    if r.status_code in (200, 201):
        print("Ajustes da instancia aplicados.")
        return True
    print(f"Erro ao aplicar os ajustes. HTTP {r.status_code}. {r.text[:300]}")
    return False


def main() -> int:
    if _ligado(os.getenv("EVOLUTION_MOCK")):
        print("EVOLUTION_MOCK esta ligado. Em modo mock nada e criado de verdade, entao o script nao roda.")
        return 1

    base_url = (os.getenv("EVOLUTION_API_URL") or "").rstrip("/")
    api_key = os.getenv("EVOLUTION_API_KEY") or ""
    nome = (os.getenv("EVOLUTION_INSTANCE_NAME") or "").strip()
    segredo = (os.getenv("WEBHOOK_SECRET") or "").strip()
    url_webhook = (os.getenv("WEBHOOK_URL_INTERNA") or WEBHOOK_PADRAO).strip()

    faltando = [n for n, v in (
        ("EVOLUTION_API_URL", base_url),
        ("EVOLUTION_API_KEY", api_key),
        ("EVOLUTION_INSTANCE_NAME", nome),
        ("WEBHOOK_SECRET", segredo),
    ) if not v]
    if faltando:
        print("Faltou configuracao no ambiente. " + ", ".join(faltando) + ".")
        return 1

    cabecalho = {"apikey": api_key, "Content-Type": "application/json"}
    try:
        with httpx.Client(timeout=30.0, headers=cabecalho) as cliente:
            if _instancia_existe(cliente, base_url, nome):
                print(f"Instancia '{nome}' ja existe.")
            elif not _criar(cliente, base_url, nome):
                return 1
            if not _webhook(cliente, base_url, nome, url_webhook, segredo):
                return 1
            if not _ajustes(cliente, base_url, nome):
                return 1
    except httpx.HTTPError as e:
        print(f"Erro de rede falando com a Evolution em {base_url}. {e}")
        return 1

    print("Pronto. Agora pareie o numero pela tela Conexao do painel.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
