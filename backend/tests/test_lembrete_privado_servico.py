"""Ciclo de vida e endpoints dos LEMBRETES NO PRIVADO (contrato com o motor).

Criar call cria os lembretes; editar a data refaz; realizada e no-show
cancelam; DELETE com lembrete enviado da 409; backfill; estado e freio;
respostas no privado; plano-preview; conferir-grupo com Evolution FALSA.

sqlite em memoria (todas as tabelas). Nada sai da maquina.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi", "httpx")

from sqlalchemy import func, select  # noqa: E402

from app.models.call import Call  # noqa: E402
from app.models.call_macro_selecionada import CallMacroSelecionada  # noqa: E402
from app.models.lembrete_privado import LembretePrivado  # noqa: E402
from app.models.mensagem import Mensagem  # noqa: E402
from app.routers import calls as rota_calls  # noqa: E402
from app.services.lembrete_privado import grupo as grupo_servico  # noqa: E402
from app.services.lembrete_privado import servico  # noqa: E402
from app.services.whatsapp import InfoGrupo  # noqa: E402
from tests._lembrete_banco import (  # noqa: E402
    AGORA,
    CALL_TERCA_15H,
    CHIP,
    NUMERO_LEAD,
    UTC,
    ClienteFalso,
    montar,
)


@pytest.fixture
def cen(monkeypatch):
    return montar(monkeypatch)


@pytest.fixture
def cen_real(monkeypatch):
    """Relogio de verdade (o POST /api/calls exige data no futuro real)."""
    cen = montar(monkeypatch)
    monkeypatch.setattr(servico, "relogio", lambda: datetime.now(timezone.utc))
    monkeypatch.setattr(rota_calls, "adotar_grupo_existente", lambda *a, **k: None)
    monkeypatch.setattr(rota_calls, "adotar_grupo_por_jid", lambda *a, **k: None)
    monkeypatch.setattr(rota_calls, "criar_grupo_para_call", lambda *a, **k: None)
    return cen


def _br(dt: datetime, hora: int, minuto: int = 0) -> datetime:
    from app.services.regra_cadencia import BR

    local = dt.astimezone(BR)
    return local.replace(hour=hora, minute=minuto, second=0, microsecond=0)


def _corpo_call(closer_id, data_hora: datetime, **extra) -> dict:
    corpo = {
        "lead": {"nome": "Maria Souza", "numero_whatsapp": NUMERO_LEAD},
        "closer_id": str(closer_id),
        "data_hora": data_hora.isoformat(),
        "funil": "outbound",
        "contexto": "faturamento 80 mil",
        "link_call": "https://meet.google.com/abc-defg-hij",
        "grupo_existente_link": "https://chat.whatsapp.com/ABCDEFGHIJ1234",
    }
    corpo.update(extra)
    return corpo


# ---------------------------------------------------------------------------
# criar call cria os lembretes e aplica a regra das macros
# ---------------------------------------------------------------------------

def test_criar_call_cria_os_lembretes_e_as_6_macros_com_horario(cen_real):
    cen_real.catalogo()
    closer = cen_real.closer()
    data_call = _br(datetime.now(timezone.utc) + timedelta(days=5), 15)
    client = cen_real.app()

    r = client.post("/api/calls", json=_corpo_call(closer, data_call))

    assert r.status_code == 201, r.text
    call_id = uuid.UUID(r.json()["id"])
    lembretes = cen_real.lembretes(call_id)
    assert set(lembretes) == {"vespera", "dia"}
    v, d = lembretes["vespera"], lembretes["dia"]
    assert v.estado == "pendente" and d.estado == "pendente"
    hora_vespera = 10 if (data_call - timedelta(days=1)).weekday() >= 5 else 8
    assert v.previsto_para.replace(tzinfo=UTC) == _br(data_call - timedelta(days=1), hora_vespera)
    assert d.previsto_para.replace(tzinfo=UTC) == _br(data_call, 8)
    with cen_real.db() as db:
        sels = list(db.scalars(select(CallMacroSelecionada).where(CallMacroSelecionada.call_id == call_id)))
    assert sorted(s.posicao_snapshot for s in sels) == [1, 2, 3, 4, 5, 6]
    assert all(s.previsto_para_estimado is not None for s in sels)
    por_pos = {s.posicao_snapshot: s.previsto_para_estimado.replace(tzinfo=UTC) for s in sels}
    assert por_pos[2] == _br(data_call - timedelta(days=2), 11)
    assert por_pos[3] == _br(data_call - timedelta(days=1), 16)
    # envio real ligado no cenario: a M4 vai 2h depois do privado do dia
    assert por_pos[4] == _br(data_call, 10)
    assert por_pos[5] == data_call - timedelta(hours=1)
    assert por_pos[6] == data_call - timedelta(minutes=30)


def test_criar_call_com_envio_desligado_cria_igual_e_m4_na_regra_antiga(cen_real, monkeypatch):
    monkeypatch.setenv("LEMBRETE_PRIVADO_ATIVO", "false")
    cen_real.catalogo()
    closer = cen_real.closer()
    data_call = _br(datetime.now(timezone.utc) + timedelta(days=5), 15)
    r = cen_real.app().post("/api/calls", json=_corpo_call(closer, data_call))
    assert r.status_code == 201, r.text
    call_id = uuid.UUID(r.json()["id"])
    assert {l.estado for l in cen_real.lembretes(call_id).values()} == {"pendente"}
    with cen_real.db() as db:
        m4 = db.scalar(select(CallMacroSelecionada).where(
            CallMacroSelecionada.call_id == call_id, CallMacroSelecionada.posicao_snapshot == 4,
        ))
    assert m4.previsto_para_estimado.replace(tzinfo=UTC) == _br(data_call, 8, 30)


def test_macro_explicita_sem_horario_pega_o_horario_da_regra(cen_real):
    ids = cen_real.catalogo()
    closer = cen_real.closer()
    data_call = _br(datetime.now(timezone.utc) + timedelta(days=5), 15)
    corpo = _corpo_call(closer, data_call, macros_selecionadas=[
        {"macro_catalogo_id": str(ids[1])},  # posicao 2, sem horario
    ])
    r = cen_real.app().post("/api/calls", json=corpo)
    assert r.status_code == 201, r.text
    (sel,) = r.json()["macros_selecionadas"]
    # sqlite devolve a hora sem fuso (ja em UTC): mesmo trato do teste de cima
    estimado = datetime.fromisoformat(sel["previsto_para_estimado"])
    if estimado.tzinfo is None:
        estimado = estimado.replace(tzinfo=UTC)
    assert estimado == _br(data_call - timedelta(days=2), 11)


# ---------------------------------------------------------------------------
# editar a data refaz; realizada e no-show cancelam
# ---------------------------------------------------------------------------

def test_refazer_quando_a_data_muda(cen):
    call_id = cen.criar_call()
    cen.mudar(call_id, "vespera", estado="enviado", enviado_em=AGORA, texto_enviado="x")
    nova = CALL_TERCA_15H + timedelta(days=1, hours=-6)  # quarta 9h
    with cen.db() as db:
        call = db.get(Call, call_id)
        call.data_hora = nova
        assert servico.refazer_para_call(db, call, AGORA) == 1
        db.commit()
    l = cen.lembretes(call_id)
    assert l["vespera"].estado == "enviado"  # historico nao muda
    assert l["dia"].estado == "pendente"
    assert l["dia"].previsto_para.replace(tzinfo=UTC) == datetime(2026, 10, 28, 10, 30, tzinfo=UTC)


def test_refazer_ressuscita_pulado_quando_a_call_vai_pra_frente(cen):
    # marcada segunda 9h pra segunda 15h: o do dia ja passou (pulado)
    call_id = cen.criar_call(
        data_hora=datetime(2026, 10, 26, 18, 0, tzinfo=UTC),
        criada_em=datetime(2026, 10, 26, 12, 0, tzinfo=UTC),
    )
    l = cen.lembretes(call_id)
    assert l["dia"].estado == "pulado" and l["vespera"].estado == "pulado"
    with cen.db() as db:
        call = db.get(Call, call_id)
        call.data_hora = datetime(2026, 10, 29, 18, 0, tzinfo=UTC)  # quinta 15h
        servico.refazer_para_call(db, call, datetime(2026, 10, 26, 12, 30, tzinfo=UTC))
        db.commit()
    l = cen.lembretes(call_id)
    # base continua a data em que foi marcada (segunda): quinta e 3 dias depois
    assert l["vespera"].estado == "pendente" and l["dia"].estado == "pendente"


def test_editar_call_chama_o_refazer_na_mesma_transacao():
    """O PATCH usa SET LOCAL (so Postgres): aqui a prova e no fonte (o e2e em
    Postgres descartavel cobre a execucao)."""
    import inspect

    fonte = inspect.getsource(rota_calls.editar_call)
    pos_refazer = fonte.index("refazer_para_call")
    assert pos_refazer < fonte.index("db.commit()")
    assert fonte.index("aplicar_plano(") < pos_refazer


def test_marcar_realizada_cancela_os_abertos(cen):
    call_id = cen.criar_call()
    cen.mudar(call_id, "vespera", estado="enviado", enviado_em=AGORA, texto_enviado="x")
    r = cen.app().patch(
        f"/api/calls/{call_id}/marcar-realizada", json={"tipo_comparecimento": "primeira"},
    )
    assert r.status_code == 200, r.text
    l = cen.lembretes(call_id)
    assert l["vespera"].estado == "enviado"
    assert l["dia"].estado == "cancelado" and l["dia"].motivo == servico.M_CALL_REALIZADA


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------

def test_delete_com_lembrete_so_pendente_apaga_junto(cen):
    call_id = cen.criar_call()
    r = cen.app().delete(f"/api/calls/{call_id}")
    assert r.status_code == 204, r.text
    with cen.db() as db:
        assert db.get(Call, call_id) is None
        assert db.scalar(select(func.count()).select_from(LembretePrivado)) == 0


@pytest.mark.parametrize("estado", ["enviado", "enviando", "falhou"])
def test_delete_com_lembrete_que_saiu_da_409_e_nao_apaga_nada(cen, estado):
    call_id = cen.criar_call()
    campos = {"estado": estado}
    if estado == "enviado":
        campos.update(enviado_em=AGORA, texto_enviado="x")
    cen.mudar(call_id, "vespera", **campos)
    r = cen.app().delete(f"/api/calls/{call_id}")
    assert r.status_code == 409, r.text
    assert "lembrete no privado" in r.json()["detail"] and ":" not in r.json()["detail"]
    with cen.db() as db:
        assert db.get(Call, call_id) is not None
        assert db.scalar(select(func.count()).select_from(LembretePrivado)) == 2


# ---------------------------------------------------------------------------
# endpoints de leitura e de acao
# ---------------------------------------------------------------------------

def test_listar_lembretes_da_call(cen):
    call_id = cen.criar_call()
    r = cen.app().get(f"/api/calls/{call_id}/lembretes")
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert [l["tipo"] for l in corpo] == ["vespera", "dia"]
    assert set(corpo[0]) == {
        "id", "call_id", "tipo", "previsto_para", "estado", "motivo", "tentativas", "texto",
        "enviado_em", "criado_em", "atualizado_em",
        "modelo", "modelo_padrao", "texto_proprio",
    }
    assert corpo[0]["texto"].startswith("Olá, Maria Souza!") and "15h" in corpo[0]["texto"]
    assert cen.app().get(f"/api/calls/{uuid.uuid4()}/lembretes").status_code == 404


def test_cancelar_um_lembrete(cen):
    call_id = cen.criar_call()
    client = cen.app()
    r = client.post(f"/api/calls/{call_id}/lembretes/dia/cancelar")
    assert r.status_code == 200 and r.json()["estado"] == "cancelado"
    assert r.json()["motivo"] == servico.M_CANCELADO_A_MAO
    r2 = client.post(f"/api/calls/{call_id}/lembretes/dia/cancelar")
    assert r2.status_code == 409 and ":" not in r2.json()["detail"]
    assert client.post(f"/api/calls/{call_id}/lembretes/semana/cancelar").status_code == 404
    assert cen.lembretes(call_id)["vespera"].estado == "pendente"


def test_estado_e_soltar_freio(cen):
    client = cen.app()
    r = client.get("/api/lembretes/estado")
    assert r.status_code == 200
    assert r.json() == {
        "ativo": True, "modo_teste": False,
        "freio": {"ligado": False, "desde": None, "motivo": None},
        "enviados_hoje": 0, "teto_dia": 12,
    }
    with cen.db() as db:
        servico.ligar_freio(db, "O WhatsApp deu sinal de restrição", AGORA)
        db.commit()
    freio = client.get("/api/lembretes/estado").json()["freio"]
    assert freio["ligado"] is True and freio["motivo"] and freio["desde"]
    solto = client.post("/api/lembretes/freio/soltar")
    assert solto.status_code == 200 and solto.json()["freio"]["ligado"] is False


def test_respostas_no_privado_depois_do_lembrete(cen):
    call_id = cen.criar_call()
    outra = cen.criar_call(numero="5521999998888", nome="Joana")
    cen.mudar(call_id, "vespera", estado="enviado", enviado_em=AGORA, texto_enviado="x")
    with cen.db() as db:
        def _msg(cid, quando, texto, canal="individual", direcao="inbound", midia="texto"):
            db.add(Mensagem(
                id=uuid.uuid4(), call_id=cid, direcao=direcao, canal=canal,
                wa_message_id=uuid.uuid4().hex, remetente_jid="x@s.whatsapp.net", texto=texto,
                tipo_midia=midia, origem="lead", enviado_em_wpp=quando, recebido_em_nous=quando,
            ))
        _msg(call_id, AGORA - timedelta(minutes=5), "antes do lembrete")
        _msg(call_id, AGORA + timedelta(minutes=3), "Obrigada, estarei lá")
        _msg(call_id, AGORA + timedelta(minutes=4), None, midia="audio")
        _msg(call_id, AGORA + timedelta(minutes=6), "no grupo", canal="grupo")
        _msg(outra, AGORA + timedelta(minutes=7), "sem lembrete enviado")
        db.commit()
    cen.ir(AGORA + timedelta(minutes=10))
    r = cen.app().get("/api/lembretes/respostas")
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert [x["texto"] for x in corpo] == ["Obrigada, estarei lá", "(mensagem de áudio)"]
    assert set(corpo[0]) == {"id", "call_id", "lead_nome", "texto", "recebido_em"}
    assert corpo[0]["call_id"] == str(call_id) and corpo[0]["lead_nome"] == "Maria Souza"
    desde = (AGORA + timedelta(minutes=3, seconds=30)).isoformat()
    r2 = cen.app().get("/api/lembretes/respostas", params={"desde": desde})
    assert [x["texto"] for x in r2.json()] == ["(mensagem de áudio)"]
    assert cen.app().get("/api/lembretes/respostas", params={"desde": "2026-10-26T10:00:00"}).status_code == 422


def test_respostas_so_das_ultimas_48h(cen):
    call_id = cen.criar_call()
    cen.mudar(call_id, "vespera", estado="enviado", enviado_em=AGORA, texto_enviado="x")
    cen.ir(AGORA + timedelta(hours=49))
    assert cen.app().get("/api/lembretes/respostas").json() == []


def test_backfill_lista_e_cria_so_com_aplicar(cen):
    futura = cen.criar_call(lembretes=False)
    realizada = cen.criar_call(numero="5521999998888", estado="call_realizada", lembretes=False)
    passada = cen.criar_call(
        numero="5531988887777", data_hora=AGORA - timedelta(days=1), lembretes=False,
    )
    client = cen.app()
    r = client.post("/api/lembretes/backfill")
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["aplicar"] is False and corpo["total_calls"] == 1
    assert corpo["pendentes_a_criar"] == 2 and corpo["pendentes_criados"] == 0
    (item,) = corpo["calls"]
    assert item["call_id"] == str(futura) and item["lead_nome"] == "Maria Souza"
    assert [l["tipo"] for l in item["lembretes"]] == ["vespera", "dia"]
    assert cen.lembretes(futura) == {}

    r = client.post("/api/lembretes/backfill", params={"aplicar": "true"})
    assert r.json()["pendentes_criados"] == 2
    assert {l.estado for l in cen.lembretes(futura).values()} == {"pendente"}
    assert cen.lembretes(realizada) == {} and cen.lembretes(passada) == {}
    # idempotente
    r = client.post("/api/lembretes/backfill", params={"aplicar": "true"})
    assert r.json()["pendentes_criados"] == 0 and r.json()["pendentes_a_criar"] == 0
    assert all(l["ja_existia"] for l in r.json()["calls"][0]["lembretes"])


def test_backfill_na_propria_vespera_depois_das_8h(cen):
    futura = cen.criar_call(lembretes=False)
    cen.ir(AGORA + timedelta(hours=1))  # segunda 9h, a vespera das 8h ja passou
    cen.app().post("/api/lembretes/backfill", params={"aplicar": "true"})
    l = cen.lembretes(futura)
    assert l["vespera"].estado == "pulado" and l["dia"].estado == "pendente"


# ---------------------------------------------------------------------------
# backfill reespaca a macro 4 (revisao de 22/10): call criada com o envio
# desligado guardou a M4 na regra antiga e sairia junto com o privado do dia
# ---------------------------------------------------------------------------

CALL_TERCA_9H = datetime(2026, 10, 27, 12, 0, tzinfo=UTC)  # terca 9h em Brasilia


def _macros_da_regra_antiga(cen, call_id, ids, data_call: datetime, m4: datetime,
                            estado_m4: str = "pendente") -> None:
    """As 6 macro_agendada como a call criada com o envio desligado guardou."""
    from app.models.macro_agendada import MacroAgendada

    horarios = {1: data_call - timedelta(days=4), 2: data_call - timedelta(days=2),
                3: data_call - timedelta(days=1), 4: m4,
                5: data_call - timedelta(hours=1), 6: data_call - timedelta(minutes=30)}
    with cen.db() as db:
        for pos, mid in enumerate(ids, 1):
            db.add(MacroAgendada(
                id=uuid.uuid4(), call_id=call_id, macro_catalogo_id=mid, macro_catalogo_versao=1,
                texto_renderizado="oi", previsto_para=horarios[pos],
                estado=estado_m4 if pos == 4 else "pendente",
            ))
        db.commit()


def _m4(cen, call_id):
    from app.models.macro_agendada import MacroAgendada
    from app.models.macro_catalogo import MacroCatalogo

    with cen.db() as db:
        m = db.scalar(
            select(MacroAgendada).join(MacroCatalogo, MacroCatalogo.id == MacroAgendada.macro_catalogo_id)
            .where(MacroAgendada.call_id == call_id, MacroCatalogo.posicao == 4)
        )
        db.expunge_all()
    return m


def _item(corpo, call_id):
    return next(c for c in corpo["calls"] if c["call_id"] == str(call_id))


def test_backfill_reespaca_a_m4_da_call_das_15h_e_cancela_a_das_9h(cen):
    ids = cen.catalogo()
    tarde = cen.criar_call()  # lembrete do dia ja existe (8h)
    cedo = cen.criar_call(CALL_TERCA_9H, numero="5521999998888", lembretes=False)
    _macros_da_regra_antiga(cen, tarde, ids, CALL_TERCA_15H, datetime(2026, 10, 27, 11, 30, tzinfo=UTC))
    _macros_da_regra_antiga(cen, cedo, ids, CALL_TERCA_9H, datetime(2026, 10, 27, 10, 30, tzinfo=UTC))
    client = cen.app()

    corpo = client.post("/api/lembretes/backfill").json()  # so lista
    assert corpo["macros_4_a_reespacar"] == 2 and corpo["macros_4_reespacadas"] == 0
    m4_tarde = _item(corpo, tarde)["macro_4"]
    assert m4_tarde["acao"] == "adiar" and m4_tarde["aplicado"] is False
    assert m4_tarde["previsto_para_novo"].startswith("2026-10-27T13:00:00")  # 10h BRT
    m4_cedo = _item(corpo, cedo)["macro_4"]
    assert m4_cedo["acao"] == "cancelar"
    assert m4_cedo["motivo"] == "o privado do dia já leva o tudo pronto"
    assert _m4(cen, tarde).previsto_para.replace(tzinfo=UTC) == datetime(2026, 10, 27, 11, 30, tzinfo=UTC)
    assert _m4(cen, cedo).estado == "pendente"

    corpo = client.post("/api/lembretes/backfill", params={"aplicar": "true"}).json()
    assert corpo["macros_4_reespacadas"] == 2
    assert _m4(cen, tarde).estado == "pendente"
    assert _m4(cen, tarde).previsto_para.replace(tzinfo=UTC) == datetime(2026, 10, 27, 13, 0, tzinfo=UTC)
    m4 = _m4(cen, cedo)
    assert m4.estado == "cancelada"
    assert m4.motivo_descarte == "regra_distancia_o_privado_do_dia_ja_leva_o_tudo_pronto"
    assert cen.lembretes(cedo)["dia"].estado == "pendente"

    # idempotente: a das 15h ja esta na regra, a das 9h nao tem mais M4 pendente
    corpo = client.post("/api/lembretes/backfill", params={"aplicar": "true"}).json()
    assert corpo["macros_4_a_reespacar"] == 0
    assert _item(corpo, tarde)["macro_4"]["acao"] == "manter"
    assert _item(corpo, cedo)["macro_4"] is None


def test_backfill_nao_mexe_na_m4_com_envio_real_desligado_ou_freio(cen, monkeypatch):
    ids = cen.catalogo()
    call_id = cen.criar_call()
    antiga = datetime(2026, 10, 27, 11, 30, tzinfo=UTC)
    _macros_da_regra_antiga(cen, call_id, ids, CALL_TERCA_15H, antiga)
    client = cen.app()

    monkeypatch.setenv("LEMBRETE_PRIVADO_MODO_TESTE", "true")
    corpo = client.post("/api/lembretes/backfill", params={"aplicar": "true"}).json()
    assert corpo["macros_4_a_reespacar"] == 0 and _item(corpo, call_id)["macro_4"] is None

    monkeypatch.setenv("LEMBRETE_PRIVADO_MODO_TESTE", "false")
    with cen.db() as db:
        servico.ligar_freio(db, "teste", AGORA)
        db.commit()
    corpo = client.post("/api/lembretes/backfill", params={"aplicar": "true"}).json()
    assert corpo["macros_4_a_reespacar"] == 0
    assert _m4(cen, call_id).previsto_para.replace(tzinfo=UTC) == antiga


def test_backfill_m4_so_pra_frente_e_so_pendente(cen):
    ids = cen.catalogo()
    editada = cen.criar_call()
    enviada = cen.criar_call(numero="5521999998888")
    mais_tarde = datetime(2026, 10, 27, 14, 0, tzinfo=UTC)  # 11h BRT, o gestor editou
    _macros_da_regra_antiga(cen, editada, ids, CALL_TERCA_15H, mais_tarde)
    _macros_da_regra_antiga(
        cen, enviada, ids, CALL_TERCA_15H, datetime(2026, 10, 27, 11, 30, tzinfo=UTC),
        estado_m4="enviada",
    )
    corpo = cen.app().post("/api/lembretes/backfill", params={"aplicar": "true"}).json()
    assert _item(corpo, editada)["macro_4"]["acao"] == "manter"
    assert _m4(cen, editada).previsto_para.replace(tzinfo=UTC) == mais_tarde
    assert _item(corpo, enviada)["macro_4"] is None
    assert _m4(cen, enviada).estado == "enviada"


# ---------------------------------------------------------------------------
# plano-preview
# ---------------------------------------------------------------------------

def test_plano_preview_contrato(cen_real):
    cen_real.catalogo()
    data_call = _br(datetime.now(timezone.utc) + timedelta(days=5), 15)
    r = cen_real.app().post("/api/calls/plano-preview", json={
        "data_hora": data_call.isoformat(), "funil": "outbound",
    })
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert set(corpo) == {"macros", "lembretes", "avisos"}
    assert [m["posicao"] for m in corpo["macros"]] == [1, 2, 3, 4, 5, 6]
    assert set(corpo["macros"][0]) == {
        "macro_catalogo_id", "posicao", "nome", "previsto_para", "depende_da_entrada",
        "incluida", "motivo",
    }
    assert all(m["incluida"] for m in corpo["macros"])
    assert corpo["macros"][0]["depende_da_entrada"] is True
    assert corpo["macros"][3]["motivo"] == "2h depois do privado do dia"
    assert [l["tipo"] for l in corpo["lembretes"]] == ["vespera", "dia"]
    assert all(l["vai_enviar"] for l in corpo["lembretes"])
    for texto in [m["motivo"] for m in corpo["macros"]] + corpo["avisos"]:
        assert ":" not in texto and "—" not in texto


def test_plano_preview_com_modo_teste_avisa_que_nao_sai(cen_real, monkeypatch):
    monkeypatch.setenv("LEMBRETE_PRIVADO_MODO_TESTE", "true")
    cen_real.catalogo()
    data_call = _br(datetime.now(timezone.utc) + timedelta(days=5), 15)
    corpo = cen_real.app().post("/api/calls/plano-preview", json={
        "data_hora": data_call.isoformat(), "funil": "outbound",
    }).json()
    assert not any(l["vai_enviar"] for l in corpo["lembretes"])
    assert all("modo teste" in l["motivo"] for l in corpo["lembretes"])
    assert corpo["macros"][3]["motivo"].startswith("manhã do dia da call")


def test_plano_preview_igual_ao_que_o_post_grava(cen_real):
    cen_real.catalogo()
    closer = cen_real.closer()
    data_call = _br(datetime.now(timezone.utc) + timedelta(days=5), 15)
    client = cen_real.app()
    previa = client.post("/api/calls/plano-preview", json={
        "data_hora": data_call.isoformat(), "funil": "outbound",
    }).json()
    r = client.post("/api/calls", json=_corpo_call(closer, data_call))
    gravado = {m["posicao_snapshot"]: m["previsto_para_estimado"] for m in r.json()["macros_selecionadas"]}
    for m in previa["macros"]:
        if m["depende_da_entrada"]:
            continue  # estimativa "se entrar agora": anda com o relogio
        gravado_utc = datetime.fromisoformat(gravado[m["posicao"]])
        gravado_utc = gravado_utc if gravado_utc.tzinfo else gravado_utc.replace(tzinfo=UTC)  # sqlite
        assert gravado_utc == datetime.fromisoformat(m["previsto_para"])


def test_plano_preview_valida_fuso(cen):
    r = cen.app().post("/api/calls/plano-preview", json={
        "data_hora": "2026-10-27T15:00:00", "funil": "outbound",
    })
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# conferir-grupo (Evolution falsa)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("nome,ok", [
    ("🔵 Maria - Consultoria", True),
    ("🔵 MARIA SOUZA - Consultoria", True),
    ("🔵 Mária - Consultoria", True),
    ("Maria - Consultoria", False),
    ("🔵 Maria — Consultoria", False),
    ("🔵 Joana - Consultoria", False),
    (None, False),
])
def test_regra_do_nome(nome, ok):
    assert grupo_servico.nome_ok(nome, "Maria Souza") is ok


def _conferir(cen, monkeypatch, call_id, cliente, aplicar):
    monkeypatch.setattr(grupo_servico, "EvolutionClient", lambda *a, **k: cliente)
    monkeypatch.setattr(grupo_servico, "pausa_pacing", lambda *a, **k: None)
    return cen.app().post(
        f"/api/calls/{call_id}/conferir-grupo", params={"aplicar": str(aplicar).lower()},
    )


def test_conferir_grupo_so_leitura_nao_mexe(cen, monkeypatch, tmp_path):
    foto = tmp_path / "foto.png"
    foto.write_bytes(b"png")
    monkeypatch.setenv("FOTO_GRUPO_DEFAULT_PATH", str(foto))
    call_id = cen.criar_call()
    cliente = ClienteFalso(info=InfoGrupo("Grupo da Maria", None, [CHIP], False, None))
    r = _conferir(cen, monkeypatch, call_id, cliente, aplicar=False)
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo == {
        "nome_atual": "Grupo da Maria",
        "nome_esperado": "🔵 Maria - Consultoria",
        "nome_ok": False, "foto_ok": False, "chip_admin": True,
        "acoes": ["trocar o nome pra 🔵 Maria - Consultoria", "pôr a foto padrão"],
    }
    assert cliente.acoes_grupo == []


def test_conferir_grupo_aplicar_corrige_com_chip_admin(cen, monkeypatch, tmp_path):
    foto = tmp_path / "foto.png"
    foto.write_bytes(b"png")
    monkeypatch.setenv("FOTO_GRUPO_DEFAULT_PATH", str(foto))
    call_id = cen.criar_call()
    cliente = ClienteFalso(info=InfoGrupo("Grupo da Maria", None, ["551190000000", CHIP], False, None))
    corpo = _conferir(cen, monkeypatch, call_id, cliente, aplicar=True).json()
    assert cliente.acoes_grupo == [("nome", "🔵 Maria - Consultoria"), ("foto", str(foto))]
    assert corpo["nome_ok"] is True and corpo["foto_ok"] is True
    assert corpo["acoes"] == ["nome trocado pra 🔵 Maria - Consultoria", "foto padrão colocada"]
    for acao in corpo["acoes"]:
        assert ":" not in acao


def test_conferir_grupo_aplicar_sem_admin_nao_mexe(cen, monkeypatch):
    call_id = cen.criar_call()
    cliente = ClienteFalso(info=InfoGrupo("Grupo da Maria", "https://foto", ["5511955554444"], False, None))
    corpo = _conferir(cen, monkeypatch, call_id, cliente, aplicar=True).json()
    assert cliente.acoes_grupo == [] and corpo["chip_admin"] is False and corpo["foto_ok"] is True
    assert corpo["acoes"] == ["não corrigi nada porque o chip não é admin do grupo"]


def test_conferir_grupo_tudo_certo(cen, monkeypatch):
    call_id = cen.criar_call()
    cliente = ClienteFalso(info=InfoGrupo(
        "🔵 Maria - Consultoria", "https://foto", [CHIP], False, None,
    ))
    corpo = _conferir(cen, monkeypatch, call_id, cliente, aplicar=True).json()
    assert corpo["acoes"] == ["nada a corrigir"] and cliente.acoes_grupo == []


def test_conferir_grupo_sem_grupo_409(cen, monkeypatch):
    call_id = cen.criar_call(grupo=False)
    r = _conferir(cen, monkeypatch, call_id, ClienteFalso(), aplicar=False)
    assert r.status_code == 409 and ":" not in r.json()["detail"]


def test_conferir_grupo_preview_pelo_link(cen, monkeypatch):
    cliente = ClienteFalso(convite_nome="Maria")
    monkeypatch.setattr(grupo_servico, "EvolutionClient", lambda *a, **k: cliente)
    client = cen.app()
    r = client.post("/api/calls/conferir-grupo-preview", json={
        "link_convite": "https://chat.whatsapp.com/ABCDEFGHIJ1234", "nome_lead": "Maria Souza",
    })
    assert r.status_code == 200, r.text
    assert r.json()["nome_ok"] is False and r.json()["foto_ok"] is None
    assert r.json()["acoes"] == [
        "trocar o nome pra 🔵 Maria - Consultoria depois que o Nous entrar no grupo",
    ]
    ruim = client.post("/api/calls/conferir-grupo-preview", json={
        "link_convite": "nada disso", "nome_lead": "Maria Souza",
    })
    assert ruim.status_code == 422


def test_conferir_grupo_com_erro_do_whatsapp_explica_sem_dois_pontos(cen, monkeypatch):
    call_id = cen.criar_call()
    cliente = ClienteFalso(info=InfoGrupo(None, None, [], False, "HTTP 404: Not Found"))
    r = _conferir(cen, monkeypatch, call_id, cliente, aplicar=True)
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["foto_ok"] is None and corpo["chip_admin"] is None
    assert corpo["acoes"] == ["não consegui ler o grupo no WhatsApp (o WhatsApp recusou, código 404), confira de novo"]
    assert cliente.acoes_grupo == []
