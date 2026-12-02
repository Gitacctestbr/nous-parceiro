"""D9: lead em @lid no webhook messages.upsert (services/webhook_processor.py).

O WhatsApp entrega `participant` (grupo) e `remoteJid` (individual) em @lid,
um id interno cujos digitos nao tem relacao com o telefone, e manda o numero
de verdade em `participantAlt` / `remoteJidAlt`. Sem resolver o Alt, a
mensagem do lead no grupo vira origem='manual' (agente mudo, camada 2 de
entrada morta) e no individual e descartada ("nao pertence a nenhum lead").

O Alt e sempre "a outra forma" do mesmo contato: quando o JID principal ja e
o telefone, o Alt e o @lid. Por isso o Alt so vence quando o principal
termina em @lid; fora disso o fluxo de hoje fica intocado.

Nenhum teste faz HTTP: o agente e o marcar_entrada sao espioes, o banco e falso.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi", "anthropic", "httpx")

from app.services import group_membership  # noqa: E402
from app.services import webhook_processor as wp  # noqa: E402
from app.services.agente import core as agente_core  # noqa: E402


# Sanitizacao do repo: numero com forma de telefone BR mas claramente ficticio.
NUMERO_LEAD = "55" + "0" * 11
JID_LEAD = f"{NUMERO_LEAD}@s.whatsapp.net"
JID_LID = "123456789012345@lid"
JID_GRUPO = "120363000000000000@g.us"

CALL_ID = uuid.UUID("4dcbe4f2-c6b4-4569-8a6d-76fc337dfb1a")
LEAD_ID = uuid.UUID("9b1deb4d-3b7d-4bad-9bdd-2b0d7b3dcb6d")


class _DbFalso:
    """Sessao falsa: devolve o grupo, a call e o lead do cenario; guarda o que foi gravado."""

    def __init__(self, grupo: Any, call: Any, lead: Any) -> None:
        self.grupo, self.call, self.lead = grupo, call, lead
        self.added: list[Any] = []

    def scalar(self, stmt: Any) -> Any:
        sql = str(stmt)
        params = stmt.compile().params
        if "FROM grupo_whatsapp" in sql:
            return self.grupo
        if "FROM lead" in sql:
            # Mesma pergunta do codigo: existe lead com ESTE numero_whatsapp?
            return self.lead if params.get("numero_whatsapp_1") == self.lead.numero_whatsapp else None
        if "FROM call" in sql:
            return self.call
        return None

    def get(self, model: Any, _pk: Any) -> Any:
        return {"Call": self.call, "Lead": self.lead}.get(model.__name__)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass


def _cenario() -> _DbFalso:
    grupo = SimpleNamespace(call_id=CALL_ID, entrou_em=None, group_jid=JID_GRUPO)
    call = SimpleNamespace(id=CALL_ID, lead_id=LEAD_ID)
    lead = SimpleNamespace(id=LEAD_ID, numero_whatsapp=NUMERO_LEAD, nome="Lead")
    return _DbFalso(grupo, call, lead)


def _payload(key: dict[str, Any]) -> dict[str, Any]:
    return {
        "event": "messages.upsert",
        "instance": "chip-a",
        "data": {
            "key": {"fromMe": False, "id": "ABC123", **key},
            "message": {"conversation": "cheguei"},
            "messageTimestamp": 1700000000,
            "pushName": "Lead",
        },
    }


@pytest.fixture
def espioes(monkeypatch) -> dict[str, list]:
    """Instancias fixas por env (nunca do shell) + espioes no lugar de quem age."""
    monkeypatch.setenv("EVOLUTION_INSTANCE_NAME", "chip-a")
    monkeypatch.setenv("ALERT_EVOLUTION_INSTANCE", "chip-b")
    registro: dict[str, list] = {"marcar_entrada": [], "agente": []}

    def _marcar(call_id: Any, _db: Any, fonte: str = "desconhecida") -> bool:
        registro["marcar_entrada"].append((call_id, fonte))
        return True

    def _agente(mensagem_id: Any, db: Any = None) -> agente_core.ResultadoAgente:
        registro["agente"].append(mensagem_id)
        return agente_core.ResultadoAgente(decisao="skipped", motivo="teste")

    monkeypatch.setattr(group_membership, "marcar_entrada", _marcar)
    monkeypatch.setattr(agente_core, "processar_inbound", _agente)
    return registro


# --- helper puro -----------------------------------------------------------

def test_remetente_do_grupo_prefere_alt_quando_participant_e_lid():
    key = {"remoteJid": JID_GRUPO, "participant": JID_LID, "participantAlt": JID_LEAD}
    assert wp._remetente_do_grupo(key) == JID_LEAD


def test_remetente_do_grupo_sem_alt_usa_participant():
    assert wp._remetente_do_grupo({"remoteJid": JID_GRUPO, "participant": JID_LID}) == JID_LID
    assert wp._remetente_do_grupo({"remoteJid": JID_GRUPO, "participant": JID_LEAD}) == JID_LEAD


def test_remetente_do_grupo_sem_ambos_usa_remote_jid():
    assert wp._remetente_do_grupo({"remoteJid": JID_GRUPO}) == JID_GRUPO
    assert wp._remetente_do_grupo({"remoteJid": JID_GRUPO, "participant": 42}) == JID_GRUPO


def test_remetente_do_grupo_nao_troca_telefone_por_lid():
    """Participant ja e o telefone e o Alt e o @lid: fica o telefone (sem regressao)."""
    key = {"remoteJid": JID_GRUPO, "participant": JID_LEAD, "participantAlt": JID_LID}
    assert wp._remetente_do_grupo(key) == JID_LEAD


# --- grupo, ponta a ponta --------------------------------------------------

def test_grupo_lid_com_alt_reconhece_o_lead(espioes):
    db = _cenario()
    r = wp._processar_messages_upsert(
        _payload({"remoteJid": JID_GRUPO, "participant": JID_LID, "participantAlt": JID_LEAD}), db,
    )
    assert r.acao == "gravou_mensagem"
    assert espioes["marcar_entrada"] == [(CALL_ID, "mensagem_grupo")]
    msg = db.added[0]
    assert msg.origem == "lead"
    assert msg.remetente_jid == JID_LEAD
    assert len(espioes["agente"]) == 1


def test_grupo_lid_sem_alt_segue_o_fluxo_de_hoje(espioes):
    """Sem Alt nao ha como resolver: nao marca entrada, nao aciona o agente."""
    db = _cenario()
    r = wp._processar_messages_upsert(
        _payload({"remoteJid": JID_GRUPO, "participant": JID_LID}), db,
    )
    assert r.acao == "gravou_mensagem"
    assert espioes["marcar_entrada"] == []
    msg = db.added[0]
    assert msg.origem == "manual"
    assert msg.remetente_jid == JID_LID
    assert espioes["agente"] == []


def test_detectar_via_mensagem_grupo_so_marca_com_jid_resolvido(espioes):
    lead = SimpleNamespace(numero_whatsapp=NUMERO_LEAD)
    assert group_membership.detectar_via_mensagem_grupo(CALL_ID, JID_LEAD, lead, db=None) is True
    assert espioes["marcar_entrada"] == [(CALL_ID, "mensagem_grupo")]
    assert group_membership.detectar_via_mensagem_grupo(CALL_ID, JID_LID, lead, db=None) is False
    assert len(espioes["marcar_entrada"]) == 1


# --- individual, ponta a ponta --------------------------------------------

def test_individual_lid_com_alt_acha_o_lead(espioes):
    db = _cenario()
    r = wp._processar_messages_upsert(
        _payload({"remoteJid": JID_LID, "remoteJidAlt": JID_LEAD}), db,
    )
    assert r.acao == "gravou_mensagem"
    msg = db.added[0]
    assert msg.canal == "individual"
    assert msg.origem == "lead"
    assert msg.remetente_jid == JID_LEAD
    assert len(espioes["agente"]) == 1


def test_individual_lid_sem_alt_segue_o_fluxo_de_hoje(espioes):
    db = _cenario()
    r = wp._processar_messages_upsert(_payload({"remoteJid": JID_LID}), db)
    assert r.acao == "ignorado"
    assert "nao pertence a nenhum lead" in r.detalhe
    assert db.added == []
    assert espioes["agente"] == []


def test_individual_telefone_nao_e_trocado_pelo_alt_lid(espioes):
    """remoteJid ja e o telefone e o Alt e o @lid: nada muda (sem regressao)."""
    db = _cenario()
    r = wp._processar_messages_upsert(
        _payload({"remoteJid": JID_LEAD, "remoteJidAlt": JID_LID}), db,
    )
    assert r.acao == "gravou_mensagem"
    assert db.added[0].remetente_jid == JID_LEAD
    assert len(espioes["agente"]) == 1
