"""Endpoint de status do agente conversacional (Fatia 6b.5).

Espelha as env vars que controlam o agente — UI usa pra mostrar badge
LIGADO/PAUSADO/SHADOW na sidebar.
"""
import os

from fastapi import APIRouter


router = APIRouter(prefix="/api/agente", tags=["agente"])


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in {"1", "true", "yes", "sim", "on"}


@router.get("/status")
def status() -> dict:
    autopilot = _truthy(os.getenv("AGENTE_AUTOPILOT_ATIVO"))
    raw_shadow = os.getenv("AGENTE_SHADOW_MODE")
    # Default TRUE quando nao configurada — espelha core._shadow_mode
    shadow = True if raw_shadow is None else _truthy(raw_shadow)
    try:
        cap = int(os.getenv("AGENTE_CAP_TURNOS") or "6")
    except ValueError:
        cap = 6
    return {
        "autopilot_ativo": autopilot,
        "shadow_mode": shadow,
        "cap_turnos": cap,
    }
