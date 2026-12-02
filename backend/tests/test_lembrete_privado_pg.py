"""E2E dos lembretes no privado em POSTGRES DESCARTAVEL (padrao da fase 4 do
ANTI-NOSHOW). So roda com NOUS_PG_TESTE_URL apontando pra um Postgres vazio
de teste (NUNCA o de producao, nem o do dev local com dados copiados):

    docker run -d --rm --name nous-pg-teste-031 -e POSTGRES_PASSWORD=teste \\
        -e POSTGRES_DB=nous_teste postgres:16-alpine
    NOUS_PG_TESTE_URL=postgresql+psycopg://postgres:teste@<host>:5432/nous_teste pytest ...

O que prova:
  1. migration 031: upgrade, CHECKs de verdade, downgrade e upgrade de novo;
  2. fluxo pela API no Postgres: criar call (lembretes + 6 macros com horario),
     editar a data (PATCH com SET LOCAL e FOR NO KEY UPDATE, so Postgres)
     refaz os lembretes, ciclo do dispatcher no modo teste (simulado) e no
     envio real com WhatsApp FALSO (enviado + mensagem), DELETE 409 e 204,
     backfill, respostas;
  3. (revisao de 22/10) DELETE espera a trava do envio e da 409; backfill
     reespaca a M4 pendente com o envio real ligado.
Evolution sempre falsa: nada sai da maquina.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from tests.conftest import BACKEND_DIR, exigir_pip

PG = (os.getenv("NOUS_PG_TESTE_URL") or "").strip()
pytestmark = pytest.mark.skipif(not PG, reason="sem NOUS_PG_TESTE_URL (Postgres descartavel)")

exigir_pip("sqlalchemy", "pydantic", "fastapi", "httpx", "alembic", "psycopg")

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

UTC = timezone.utc


def _cfg(monkeypatch) -> Config:
    """Config SEM o alembic.ini de proposito: com o arquivo, o env.py roda
    fileConfig e desliga os loggers do processo (os testes de log que vem
    depois na bateria quebrariam). O env.py le a URL do DATABASE_URL."""
    monkeypatch.setenv("DATABASE_URL", PG)
    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return cfg


def _versao(engine) -> str:
    with engine.connect() as c:
        return c.execute(text("SELECT version_num FROM alembic_version")).scalar()


def _tabelas(engine) -> set[str]:
    with engine.connect() as c:
        return set(c.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
        )).scalars())


@pytest.fixture(scope="module")
def engine():
    return create_engine(PG, future=True)


def test_1_migration_031_sobe_desce_e_sobe(engine, monkeypatch):
    cfg = _cfg(monkeypatch)
    # alvo explicito: o head ja andou (032 em diante) e este teste e so da 031
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "031_lembrete_privado")
    assert _versao(engine) == "031_lembrete_privado"
    assert {"lembrete_privado", "lembrete_privado_freio"} <= _tabelas(engine)
    with engine.connect() as c:
        assert c.execute(text("SELECT ligado FROM lembrete_privado_freio WHERE id = 1")).scalar() is False

    command.downgrade(cfg, "029_regua_resgate")
    assert _versao(engine) == "029_regua_resgate"
    assert not ({"lembrete_privado", "lembrete_privado_freio"} & _tabelas(engine))

    command.upgrade(cfg, "031_lembrete_privado")
    assert _versao(engine) == "031_lembrete_privado"
    command.upgrade(cfg, "head")  # os testes seguintes usam o schema inteiro


def test_2_checks_de_verdade(engine):
    from app.models.call import Call
    from app.models.lead import Lead
    from app.models.lembrete_privado import LembretePrivado, LembretePrivadoFreio

    with Session(engine) as db:
        lead = Lead(nome="Check", numero_whatsapp="5511900001111")
        db.add(lead)
        db.flush()
        call = Call(
            lead_id=lead.id, data_hora=datetime.now(UTC) + timedelta(days=3),
            funil="outbound", contexto="t",
        )
        db.add(call)
        db.commit()
        call_id = call.id
    ruins = [
        dict(tipo="semana", estado="pendente", previsto_para=datetime.now(UTC)),
        dict(tipo="dia", estado="voando", previsto_para=datetime.now(UTC)),
        dict(tipo="dia", estado="enviado", previsto_para=datetime.now(UTC)),  # sem enviado_em
        dict(tipo="dia", estado="pendente", previsto_para=None),
    ]
    for campos in ruins:
        with Session(engine) as db:
            db.add(LembretePrivado(id=uuid.uuid4(), call_id=call_id, **campos))
            with pytest.raises(IntegrityError):
                db.commit()
    with Session(engine) as db:
        db.add(LembretePrivadoFreio(id=2, ligado=False))
        with pytest.raises(IntegrityError):
            db.commit()
    with Session(engine) as db:
        f = db.get(LembretePrivadoFreio, 1)
        f.ligado = True  # sem desde
        with pytest.raises(IntegrityError):
            db.commit()


class _Falso:
    """WhatsApp de mentira (so grava)."""

    instance_name = "nous-teste"

    def __init__(self):
        self.enviados = []

    def get_instance_state(self):
        from app.services.whatsapp import StatusInstancia

        return StatusInstancia(state="open", conectado=True, mock=True, erro=None)

    def send_text(self, numero, texto, delay_ms=None):
        from app.services.whatsapp import MensagemEnviada

        self.enviados.append((numero, texto))
        return MensagemEnviada(f"wa-pg-{uuid.uuid4().hex[:10]}", False, None)


@pytest.fixture
def api(engine, monkeypatch):
    from app import database
    from app.database import get_db
    from app.routers import calls, lembretes_privado
    from app.services.lembrete_privado import alertas, envio

    monkeypatch.setattr(calls, "adotar_grupo_existente", lambda *a, **k: None)
    monkeypatch.setattr(calls, "criar_grupo_para_call", lambda *a, **k: None)
    monkeypatch.setattr(alertas, "notificar", lambda *a, **k: None)
    monkeypatch.setenv("LEMBRETE_PRIVADO_ATIVO", "true")
    monkeypatch.setenv("LEMBRETE_PRIVADO_MODO_TESTE", "true")
    monkeypatch.setenv("LEMBRETE_PRIVADO_NUMEROS_TESTE_ARQUIVO", "/nao/existe.json")
    envio.limpar_memoria()
    fabrica = sessionmaker(bind=engine, autoflush=False, future=True)
    vinculo = database.SessionLocal.kw.get("bind")
    database.SessionLocal.configure(bind=engine)  # log_operacao e alertas usam o SessionLocal

    def _db():
        db = fabrica()
        try:
            yield db
        finally:
            db.close()

    app = FastAPI()
    app.include_router(calls.router)
    app.include_router(lembretes_privado.router_calls)
    app.include_router(lembretes_privado.router)
    app.dependency_overrides[get_db] = _db
    yield TestClient(app), fabrica
    database.SessionLocal.configure(bind=vinculo)


def _catalogo(fabrica) -> str:
    from app.models.closer import Closer
    from app.models.funil_config import FunilConfig
    from app.models.macro_catalogo import MacroCatalogo

    with fabrica() as db:
        if db.get(FunilConfig, "outbound") is None:
            db.add(FunilConfig(funil="outbound", mensagem_convite_template="Oi {nome}"))
        else:
            db.get(FunilConfig, "outbound").mensagem_convite_template = "Oi {nome}"
        db.query(MacroCatalogo).filter(MacroCatalogo.funil == "outbound").update({"ativo": False})
        fases = ("aquecimento", "aquecimento", "vespera", "dia_call", "dia_call", "dia_call")
        sufixo = uuid.uuid4().hex[:6]
        for pos, fase in enumerate(fases, 1):
            db.add(MacroCatalogo(
                codigo=f"pg-{sufixo}-{pos}", titulo=f"MACRO {pos}",
                template="Link {link_call}" if pos == 6 else f"Macro {pos} {{nome_lead}}",
                fase=fase, funil="outbound", posicao=pos, ativo=True,
            ))
        # reusa o closer de um teste anterior da bateria (numero e unico)
        closer = db.query(Closer).filter(Closer.numero_whatsapp == "5511911112222").first()
        if closer is None:
            closer = Closer(nome="closer", numero_whatsapp="5511911112222")
            db.add(closer)
        db.commit()
        return str(closer.id)


def _br(dt: datetime, hora: int, minuto: int = 0) -> datetime:
    from app.services.regra_cadencia import BR

    return dt.astimezone(BR).replace(hour=hora, minute=minuto, second=0, microsecond=0)


def test_3_fluxo_inteiro_no_postgres(api, monkeypatch):
    from sqlalchemy import select

    from app.models.grupo_whatsapp import GrupoWhatsapp
    from app.models.lembrete_privado import LembretePrivado
    from app.models.mensagem import Mensagem
    from app.services.lembrete_privado import envio, servico

    client, fabrica = api
    closer_id = _catalogo(fabrica)
    data_call = _br(datetime.now(UTC) + timedelta(days=5), 15)
    numero = "55119" + str(uuid.uuid4().int)[:8]
    r = client.post("/api/calls", json={
        "lead": {"nome": "Maria Souza", "numero_whatsapp": numero},
        "closer_id": closer_id, "data_hora": data_call.isoformat(), "funil": "outbound",
        "contexto": "faturamento 80 mil", "link_call": "https://meet.google.com/abc-defg-hij",
        "grupo_existente_link": "https://chat.whatsapp.com/ABCDEFGHIJ1234",
    })
    assert r.status_code == 201, r.text
    call_id = r.json()["id"]
    assert len(r.json()["macros_selecionadas"]) == 6
    assert all(m["previsto_para_estimado"] for m in r.json()["macros_selecionadas"])
    lembretes = client.get(f"/api/calls/{call_id}/lembretes").json()
    assert [l["estado"] for l in lembretes] == ["pendente", "pendente"]

    # editar a data (PATCH de verdade: SET LOCAL + FOR NO KEY UPDATE)
    nova = data_call + timedelta(days=1)
    corpo = {"data_hora": nova.isoformat()}
    previa = client.post(f"/api/calls/{call_id}/edicao/preview", json=corpo)
    assert previa.status_code == 200, previa.text
    plano = previa.json()
    aplicar = {
        **corpo, "plano_token": plano["plano_token"],
        "avisos_confirmados": [a["codigo"] for a in plano["avisos"] if a["exige_confirmacao"]],
    }
    r = client.patch(f"/api/calls/{call_id}", json=aplicar)
    assert r.status_code == 200, r.text
    dia = next(l for l in client.get(f"/api/calls/{call_id}/lembretes").json() if l["tipo"] == "dia")
    assert datetime.fromisoformat(dia["previsto_para"]) == _br(nova, 8)

    # lead no grupo + vespera vencida: modo teste simula, envio real manda.
    # Relogio do envio preso nas 10h de hoje (dentro da janela, qualquer hora
    # que a bateria rode).
    agora_janela = _br(datetime.now(UTC), 10)
    monkeypatch.setattr(servico, "relogio", lambda: agora_janela)
    with fabrica() as db:
        db.add(GrupoWhatsapp(
            call_id=uuid.UUID(call_id), group_jid="1203630000pg@g.us", nome_grupo="g",
            entrou_em=agora_janela - timedelta(hours=1),
        ))
        db.commit()
    with fabrica() as db:
        v = db.scalar(select(LembretePrivado).where(
            LembretePrivado.call_id == uuid.UUID(call_id), LembretePrivado.tipo == "vespera",
        ))
        v.previsto_para = servico.relogio() - timedelta(minutes=1)
        db.commit()
    falso = _Falso()
    with fabrica() as db:
        r = envio.processar_ciclo_lembrete_privado(db=db, client=falso)
    assert r.simulados == 1 and falso.enviados == []

    with fabrica() as db:
        v = db.scalar(select(LembretePrivado).where(
            LembretePrivado.call_id == uuid.UUID(call_id), LembretePrivado.tipo == "vespera",
        ))
        v.estado, v.enviado_em, v.texto_enviado = "pendente", None, None
        db.commit()
    monkeypatch.setenv("LEMBRETE_PRIVADO_MODO_TESTE", "false")
    with fabrica() as db:
        r = envio.processar_ciclo_lembrete_privado(db=db, client=falso)
    assert r.enviados == 1 and falso.enviados[0][0] == numero
    with fabrica() as db:
        msg = db.scalar(select(Mensagem).where(Mensagem.call_id == uuid.UUID(call_id)))
        assert msg.canal == "individual" and msg.payload_bruto["tipo"] == "lembrete_privado"

    # resposta do lead no privado
    with fabrica() as db:
        db.add(Mensagem(
            call_id=uuid.UUID(call_id), direcao="inbound", canal="individual",
            wa_message_id=uuid.uuid4().hex, remetente_jid=f"{numero}@s.whatsapp.net",
            texto="Obrigada!", tipo_midia="texto", origem="lead",
            enviado_em_wpp=agora_janela + timedelta(seconds=5),
            recebido_em_nous=agora_janela + timedelta(seconds=5),
        ))
        db.commit()
    assert [x["texto"] for x in client.get("/api/lembretes/respostas").json()] == ["Obrigada!"]

    # DELETE com lembrete enviado: 409
    assert client.delete(f"/api/calls/{call_id}").status_code == 409

    # outra call so com pendentes: DELETE apaga junto
    r = client.post("/api/calls", json={
        "lead": {"nome": "Joana", "numero_whatsapp": "55219" + str(uuid.uuid4().int)[:8]},
        "closer_id": closer_id, "data_hora": data_call.isoformat(), "funil": "outbound",
        "contexto": "x", "link_call": "https://meet.google.com/abc-defg-hij",
        "grupo_existente_link": "https://chat.whatsapp.com/ABCDEFGHIJ1235",
    })
    outra = r.json()["id"]
    assert client.delete(f"/api/calls/{outra}").status_code == 204
    with fabrica() as db:
        assert db.scalar(select(LembretePrivado).where(
            LembretePrivado.call_id == uuid.UUID(outra),
        )) is None

    # backfill: so a call criada direto no banco (teste 2) fica sem lembrete
    b = client.post("/api/lembretes/backfill").json()
    faltando = {c["lead_nome"] for c in b["calls"] if not all(l["ja_existia"] for l in c["lembretes"])}
    assert faltando == {"Check"} and b["pendentes_a_criar"] == 2
    b = client.post("/api/lembretes/backfill", params={"aplicar": "true"}).json()
    assert b["pendentes_criados"] == 2
    assert client.post("/api/lembretes/backfill").json()["pendentes_a_criar"] == 0


def test_4_delete_espera_o_envio_e_backfill_trava_a_m4(api, monkeypatch):
    """Revisao de 22/10, no Postgres de verdade (trava de linha nao existe no sqlite):
    - DELETE no meio da reivindicacao do envio (linha travada, 'enviando' ainda
      nao commitado) espera, rele e da 409, em vez de apagar a linha que ia sair;
    - backfill com o envio real ligado reespaca a M4 pendente da regra antiga
      pra 2h depois do privado do dia (linha travada com FOR UPDATE)."""
    import threading

    from sqlalchemy import select

    from app.models.call import Call
    from app.models.lead import Lead
    from app.models.lembrete_privado import LembretePrivado
    from app.models.macro_agendada import MacroAgendada
    from app.models.macro_catalogo import MacroCatalogo
    from app.services.lembrete_privado import servico

    client, fabrica = api
    _catalogo(fabrica)
    monkeypatch.setenv("LEMBRETE_PRIVADO_MODO_TESTE", "false")  # envio real ligado
    data_call = _br(datetime.now(UTC) + timedelta(days=3), 15)
    with fabrica() as db:
        lead = Lead(nome="Trava", numero_whatsapp="55119" + str(uuid.uuid4().int)[:8])
        db.add(lead)
        db.flush()
        call = Call(lead_id=lead.id, data_hora=data_call, funil="outbound", contexto="t",
                    estado="em_cadencia")
        db.add(call)
        db.flush()
        servico.criar_para_call(db, call, datetime.now(UTC))
        catalogo = list(db.scalars(select(MacroCatalogo).where(
            MacroCatalogo.funil == "outbound", MacroCatalogo.ativo.is_(True),
        )))
        for m in catalogo:
            db.add(MacroAgendada(
                call_id=call.id, macro_catalogo_id=m.id, macro_catalogo_versao=m.versao,
                texto_renderizado="oi", estado="pendente",
                previsto_para=_br(data_call, 8, 30) if m.posicao == 4
                else data_call - timedelta(hours=7 - m.posicao),
            ))
        db.commit()
        call_id = call.id
        m4_id = next(
            a.id for a in db.scalars(select(MacroAgendada).where(MacroAgendada.call_id == call_id))
            if a.macro.posicao == 4
        )

    b = client.post("/api/lembretes/backfill", params={"aplicar": "true"}).json()
    item = next(c for c in b["calls"] if c["call_id"] == str(call_id))
    assert item["macro_4"]["acao"] == "adiar" and item["macro_4"]["aplicado"] is True
    with fabrica() as db:
        assert db.get(MacroAgendada, m4_id).previsto_para == _br(data_call, 10)

    # o envio reivindica o lembrete do dia (linha travada, 'enviando' sem commit)
    envio_db = fabrica()
    linha = envio_db.scalar(
        select(LembretePrivado)
        .where(LembretePrivado.call_id == call_id, LembretePrivado.tipo == "dia")
        .with_for_update()
    )
    linha.estado, linha.tentativas = "enviando", 1
    resposta = {}
    t = threading.Thread(target=lambda: resposta.update(r=client.delete(f"/api/calls/{call_id}")))
    t.start()
    t.join(timeout=1.5)
    assert t.is_alive(), "o DELETE devia esperar a trava do envio"
    envio_db.commit()
    envio_db.close()
    t.join(timeout=15)
    assert not t.is_alive()
    assert resposta["r"].status_code == 409, resposta["r"].text
    with fabrica() as db:
        dia = db.scalar(select(LembretePrivado).where(
            LembretePrivado.call_id == call_id, LembretePrivado.tipo == "dia",
        ))
        assert dia is not None and dia.estado == "enviando"
        assert db.get(Call, call_id) is not None
