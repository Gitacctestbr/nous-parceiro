"""A regra pela distancia (services/regra_cadencia.py) dentro do Nous:
sugestao de macros, geracao das macro_agendada sem horario e redistribuicao
na entrada do lead (modo normal; apertado e crunch nao mudam). No fim, o
caminho inteiro (POST /api/calls, geracao e entrada do lead) com o relogio
preso: call do mesmo dia sem o privado do dia e macros sem horario do integrador.

sqlite em memoria com todas as tabelas, relogio da redistribuicao preso.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi", "httpx")

from sqlalchemy import DateTime, event, func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.models.call import Call  # noqa: E402
from app.models.call_macro_selecionada import CallMacroSelecionada  # noqa: E402
from app.models.grupo_whatsapp import GrupoWhatsapp  # noqa: E402
from app.models.lead import Lead  # noqa: E402
from app.models.macro_agendada import MacroAgendada  # noqa: E402
from app.models.macro_catalogo import MacroCatalogo  # noqa: E402
from app.services import call_plan, macro_planner  # noqa: E402
from app.services.scheduler import generator, redistribuicao  # noqa: E402
from tests._banco_sqlite import novo_engine  # noqa: E402

UTC = timezone.utc
FASES = ("aquecimento", "aquecimento", "vespera", "dia_call", "dia_call", "dia_call", "dia_call", "dia_call")


def brt(dia: int, hora: int, minuto: int = 0) -> datetime:
    return datetime(2026, 10, dia, hora + 3, minuto, tzinfo=UTC)


def _com_fuso(obj, *_a):
    for coluna in obj.__table__.columns:
        if isinstance(coluna.type, DateTime) and coluna.type.timezone:
            valor = obj.__dict__.get(coluna.key)
            if isinstance(valor, datetime) and valor.tzinfo is None:
                obj.__dict__[coluna.key] = valor.replace(tzinfo=UTC)


@pytest.fixture
def fuso_no_banco():
    """sqlite devolve horario sem fuso; o Postgres de producao devolve com.
    A redistribuicao (codigo antigo) faz conta com o horario do banco, entao
    aqui todo horario carregado ganha o fuso UTC (o banco grava em UTC)."""
    from app.database import Base

    event.listen(Base, "load", _com_fuso, propagate=True)
    event.listen(Base, "refresh", _com_fuso, propagate=True)
    yield
    event.remove(Base, "load", _com_fuso)
    event.remove(Base, "refresh", _com_fuso)


@pytest.fixture
def engine(monkeypatch, fuso_no_banco):
    monkeypatch.delenv("LEMBRETE_PRIVADO_ATIVO", raising=False)  # privado do dia nao sai
    from tests._lembrete_banco import ids_no_python

    ids_no_python(monkeypatch)
    return novo_engine(todas_as_tabelas=True)


def _relogio(monkeypatch, agora: datetime, modulos=(redistribuicao,)):
    class _Fixo(datetime):
        @classmethod
        def now(cls, tz=None):
            return agora.astimezone(tz) if tz else agora.replace(tzinfo=None)

    for modulo in modulos:
        monkeypatch.setattr(modulo, "datetime", _Fixo)


def _montar(engine, data_call: datetime, previstos: dict[int, datetime], *, posicoes=range(1, 7)):
    """Call + catalogo + macro_agendada pendentes nos horarios dados."""
    call_id = uuid.uuid4()
    with Session(engine) as db:
        lead = Lead(id=uuid.uuid4(), nome="Maria", numero_whatsapp="5511987654321")
        db.add(lead)
        db.flush()
        db.add(Call(
            id=call_id, lead_id=lead.id, data_hora=data_call, funil="outbound",
            contexto="t", estado="em_cadencia", link_call="https://meet.google.com/x",
        ))
        db.flush()
        for pos in posicoes:
            mid = uuid.uuid4()
            db.add(MacroCatalogo(
                id=mid, codigo=f"m{pos}-{call_id.hex[:6]}", titulo=f"MACRO {pos}",
                template="oi", fase=FASES[pos - 1], funil="outbound", posicao=pos,
                ativo=True, versao=1,
            ))
            db.flush()
            db.add(MacroAgendada(
                id=uuid.uuid4(), call_id=call_id, macro_catalogo_id=mid, macro_catalogo_versao=1,
                texto_renderizado="oi", previsto_para=previstos[pos], estado="pendente",
            ))
        db.commit()
    return call_id


def _fila(engine, call_id) -> dict[int, MacroAgendada]:
    with Session(engine) as db:
        linhas = list(db.scalars(select(MacroAgendada).where(MacroAgendada.call_id == call_id)))
        out = {m.macro.posicao: m for m in linhas}
        db.expunge_all()
    return out


def _hora(m: MacroAgendada) -> datetime:
    return m.previsto_para.replace(tzinfo=UTC)


def test_call_amanha_entrada_aplica_a_regra_de_amanha(engine, monkeypatch):
    call = brt(27, 15)
    criacao = {1: brt(26, 8), 2: brt(26, 9), 3: brt(26, 19), 4: brt(27, 8, 30),
               5: brt(27, 14), 6: brt(27, 14, 30)}
    call_id = _montar(engine, call, criacao)
    entrada = brt(26, 10)
    _relogio(monkeypatch, entrada)
    with Session(engine) as db:
        r = redistribuicao.redistribuir_apos_entrada(call_id, db)
    assert r.modo == "normal" and r.canceladas == 0
    fila = _fila(engine, call_id)
    assert _hora(fila[1]) == entrada
    assert _hora(fila[2]) == brt(26, 11)  # entrada + 1h, nao + 15min
    assert _hora(fila[3]) == brt(26, 19)
    assert _hora(fila[4]) == brt(27, 8, 30)
    assert _hora(fila[5]) == brt(27, 14)
    assert _hora(fila[6]) == brt(27, 14, 30)


def test_call_em_dias_nao_puxa_antevespera_nem_vespera(engine, monkeypatch):
    call = brt(30, 15)  # sexta
    criacao = {1: brt(26, 9), 2: brt(28, 11), 3: brt(29, 16), 4: brt(30, 8, 30),
               5: brt(30, 14), 6: brt(30, 14, 30)}
    call_id = _montar(engine, call, criacao)
    _relogio(monkeypatch, brt(26, 10))
    with Session(engine) as db:
        redistribuicao.redistribuir_apos_entrada(call_id, db)
    fila = _fila(engine, call_id)
    assert _hora(fila[2]) == brt(28, 11) and _hora(fila[3]) == brt(29, 16)


def test_antevespera_hoje_depois_das_11h_m2_vai_pra_entrada_mais_1h(engine, monkeypatch):
    call = brt(29, 15)  # quinta; antevespera = terca 27
    criacao = {1: brt(26, 9), 2: brt(27, 11), 3: brt(28, 16), 4: brt(29, 8, 30),
               5: brt(29, 14), 6: brt(29, 14, 30)}
    call_id = _montar(engine, call, criacao)
    _relogio(monkeypatch, brt(27, 14))
    with Session(engine) as db:
        redistribuicao.redistribuir_apos_entrada(call_id, db)
    fila = _fila(engine, call_id)
    assert _hora(fila[2]) == brt(27, 15) and _hora(fila[3]) == brt(28, 16)


def test_call_hoje_corta_o_que_a_regra_exclui(engine, monkeypatch):
    call = brt(26, 15)
    criacao = {1: brt(26, 9), 2: brt(26, 9, 15), 3: brt(26, 10, 15), 4: brt(26, 8, 30),
               5: brt(26, 14), 6: brt(26, 14, 30)}
    call_id = _montar(engine, call, criacao)
    _relogio(monkeypatch, brt(26, 13))
    with Session(engine) as db:
        r = redistribuicao.redistribuir_apos_entrada(call_id, db)
    assert r.modo == "normal"
    fila = _fila(engine, call_id)
    assert fila[3].estado == "cancelada"
    assert fila[3].motivo_descarte == "regra_distancia_nao_coube_antes_da_macro_5"
    # M4 das 8h30 ja passou e o privado do dia nao sai: a regra encadeia a M4
    # 15min depois da M2 (a M3 saiu primeiro), como em producao
    assert fila[4].estado == "pendente"
    assert _hora(fila[4]) == brt(26, 13, 30)
    assert _hora(fila[2]) == brt(26, 13, 15)
    assert _hora(fila[5]) == brt(26, 14) and _hora(fila[6]) == brt(26, 14, 30)


def test_m4_que_passou_sem_privado_nao_some_quando_o_lead_entra_tarde(engine, monkeypatch):
    """Regressao da revisao de 22/10: lead entra 11h numa call das 15h com a
    M4 pendente das 8h30 e o privado do dia desligado (todo o modo teste).
    Producao reagenda a M4; ela nao pode ser cancelada."""
    call = brt(26, 15)
    criacao = {1: brt(26, 8), 2: brt(26, 8, 15), 3: brt(26, 9, 15), 4: brt(26, 8, 30),
               5: brt(26, 14), 6: brt(26, 14, 30)}
    call_id = _montar(engine, call, criacao)
    _relogio(monkeypatch, brt(26, 11))
    with Session(engine) as db:
        r = redistribuicao.redistribuir_apos_entrada(call_id, db)
    assert r.modo == "normal" and r.canceladas == 0
    fila = _fila(engine, call_id)
    assert all(m.estado == "pendente" for m in fila.values())
    assert _hora(fila[2]) == brt(26, 11, 15)
    assert _hora(fila[3]) == brt(26, 12, 15)
    assert _hora(fila[4]) == brt(26, 12, 30)  # 15min depois da M3
    assert _hora(fila[5]) == brt(26, 14) and _hora(fila[6]) == brt(26, 14, 30)


def _privado_do_dia_saindo(engine, monkeypatch, call_id, previsto: datetime) -> None:
    """Envio real ligado e o lembrete do dia ainda aberto (esperando a entrada)."""
    from app.models.lembrete_privado import LembretePrivado

    monkeypatch.setenv("LEMBRETE_PRIVADO_ATIVO", "true")
    monkeypatch.setenv("LEMBRETE_PRIVADO_MODO_TESTE", "false")
    with Session(engine) as db:
        db.add(LembretePrivado(
            id=uuid.uuid4(), call_id=call_id, tipo="dia", previsto_para=previsto,
            estado="aguardando_entrada", motivo="esperando o lead entrar no grupo", tentativas=0,
        ))
        db.commit()


def test_m4_que_passou_com_o_privado_saindo_e_cancelada(engine, monkeypatch):
    """Com o privado do dia saindo, ele leva o tudo pronto: a M4 que passou cai."""
    call = brt(26, 15)
    criacao = {1: brt(26, 8), 2: brt(26, 8, 15), 3: brt(26, 9, 15), 4: brt(26, 10),
               5: brt(26, 14), 6: brt(26, 14, 30)}
    call_id = _montar(engine, call, criacao)
    _privado_do_dia_saindo(engine, monkeypatch, call_id, brt(26, 8))
    _relogio(monkeypatch, brt(26, 11))
    with Session(engine) as db:
        redistribuicao.redistribuir_apos_entrada(call_id, db)
    fila = _fila(engine, call_id)
    assert fila[4].estado == "cancelada"
    assert fila[4].motivo_descarte == "regra_distancia_o_horario_ja_passou"
    assert _hora(fila[3]) == brt(26, 12, 15)


def test_m4_com_o_privado_saindo_vai_pra_2h_depois_do_privado(engine, monkeypatch):
    call = brt(26, 15)
    criacao = {1: brt(26, 8), 2: brt(26, 8, 15), 3: brt(26, 9, 15), 4: brt(26, 8, 30),
               5: brt(26, 14), 6: brt(26, 14, 30)}
    call_id = _montar(engine, call, criacao)
    _privado_do_dia_saindo(engine, monkeypatch, call_id, brt(26, 8))
    _relogio(monkeypatch, brt(26, 7, 45))
    with Session(engine) as db:
        r = redistribuicao.redistribuir_apos_entrada(call_id, db)
    assert r.canceladas == 0
    fila = _fila(engine, call_id)
    assert fila[4].estado == "pendente" and _hora(fila[4]) == brt(26, 10)


def test_horario_guardado_mais_tarde_continua(engine, monkeypatch):
    call = brt(27, 15)
    criacao = {1: brt(26, 8), 2: brt(26, 9), 3: brt(26, 20), 4: brt(27, 8, 30),
               5: brt(27, 14), 6: brt(27, 14, 30)}
    call_id = _montar(engine, call, criacao)
    _relogio(monkeypatch, brt(26, 10))
    with Session(engine) as db:
        redistribuicao.redistribuir_apos_entrada(call_id, db)
    assert _hora(_fila(engine, call_id)[3]) == brt(26, 20)


def test_modo_apertado_nao_muda(engine, monkeypatch):
    call = brt(26, 15)
    criacao = {p: brt(26, 9) for p in range(1, 7)}
    call_id = _montar(engine, call, criacao)
    _relogio(monkeypatch, brt(26, 14, 40))
    with Session(engine) as db:
        r = redistribuicao.redistribuir_apos_entrada(call_id, db)
    assert r.modo == "apertado"
    fila = _fila(engine, call_id)
    # mesmo resultado de sempre (20 min ate a call): so boas-vindas e o link
    assert [p for p, m in sorted(fila.items()) if m.estado == "pendente"] == [1, 6]
    canceladas = [m for m in fila.values() if m.estado == "cancelada"]
    assert canceladas and all(
        m.motivo_descarte.startswith("tempo_insuficiente_apertado") for m in canceladas
    )


# ---------------------------------------------------------------------------
# sugestao (macro_planner) e geracao sem horario
# ---------------------------------------------------------------------------

def test_sugestao_usa_a_regra_nas_posicoes_1_a_8_e_o_catalogo_na_9(engine):
    with Session(engine) as db:
        for pos in range(1, 10):
            db.add(MacroCatalogo(
                id=uuid.uuid4(), codigo=f"s{pos}", titulo=f"MACRO {pos}", template="oi",
                fase=FASES[pos - 1] if pos <= 8 else "dia_call", funil="outbound", posicao=pos,
                ativo=True, versao=1, offset_horas_antes_call=2 if pos == 9 else None,
            ))
        db.commit()
        call = datetime.now(UTC) + timedelta(days=6)
        janela, sugeridas = macro_planner.sugerir_macros_para_call(db, "outbound", call)
    assert janela == "5+_dias"
    por_pos = {s.posicao: s for s in sugeridas}
    assert all(por_pos[p].sugerido_ativo and por_pos[p].previsto_para_estimado for p in range(1, 9))
    assert por_pos[2].motivo_sugestao == "antevéspera às 11h"
    assert por_pos[7].previsto_para_estimado == call - timedelta(minutes=10)
    assert por_pos[8].previsto_para_estimado == call
    assert por_pos[9].previsto_para_estimado == call - timedelta(hours=2)


def test_geracao_sem_horario_pega_o_horario_da_regra(engine):
    call_id = uuid.uuid4()
    data_call = datetime.now(UTC) + timedelta(days=6)
    with Session(engine) as db:
        lead = Lead(id=uuid.uuid4(), nome="Maria", numero_whatsapp="5511987654321")
        db.add(lead)
        db.flush()
        db.add(Call(
            id=call_id, lead_id=lead.id, data_hora=data_call, funil="outbound",
            contexto="t", estado="grupo_criado", link_call="https://meet.google.com/x",
        ))
        db.flush()
        for pos in (2, 3):
            mid = uuid.uuid4()
            db.add(MacroCatalogo(
                id=mid, codigo=f"g{pos}", titulo=f"MACRO {pos}", template="oi {nome_lead}",
                fase=FASES[pos - 1], funil="outbound", posicao=pos, ativo=True, versao=1,
            ))
            db.flush()
            db.add(CallMacroSelecionada(
                id=uuid.uuid4(), call_id=call_id, macro_catalogo_id=mid, posicao_snapshot=pos,
                previsto_para_estimado=None, ja_enviada_manual=False,
            ))
        db.add(GrupoWhatsapp(id=uuid.uuid4(), call_id=call_id, group_jid="1@g.us", nome_grupo="g"))
        db.commit()
        rel = generator.gerar_macros_agendadas(call_id, db)
    assert rel.puladas == [] and len(rel.geradas) == 2
    fila = _fila(engine, call_id)
    from app.services.regra_cadencia import BR

    local_call = data_call.astimezone(BR)
    assert fila[2].previsto_para.replace(tzinfo=UTC).astimezone(BR).date() == (
        local_call - timedelta(days=2)
    ).date()
    assert fila[3].previsto_para.replace(tzinfo=UTC).astimezone(BR).hour == 16


# ---------------------------------------------------------------------------
# caminho inteiro com o relogio preso: POST /api/calls, geracao e entrada
# ---------------------------------------------------------------------------

@pytest.fixture
def cen(monkeypatch, fuso_no_banco):
    """Cenario dos lembretes (envio real ligado) com a API de calls de verdade
    e os grupos em segundo plano desligados."""
    from app.routers import calls as rota_calls
    from tests._lembrete_banco import montar

    cenario = montar(monkeypatch)
    for nome in ("adotar_grupo_existente", "adotar_grupo_por_jid", "criar_grupo_para_call"):
        monkeypatch.setattr(rota_calls, nome, lambda *a, **k: None)
    return cenario


def _congelar(monkeypatch, cen, agora: datetime) -> None:
    """Um relogio so pra criar a call, gerar as macros e redistribuir."""
    cen.ir(agora)
    _relogio(monkeypatch, agora, (call_plan, macro_planner, generator, redistribuicao))


def _post_call(cen, data_call: datetime, macros=None):
    corpo = {
        "lead": {"nome": "Maria Souza", "numero_whatsapp": "5511987654321"},
        "closer_id": str(cen.closer()),
        "data_hora": data_call.isoformat(),
        "funil": "outbound",
        "contexto": "faturamento 80 mil",
        "link_call": "https://meet.google.com/abc-defg-hij",
        "grupo_existente_link": "https://chat.whatsapp.com/ABCDEFGHIJ1234",
    }
    if macros is not None:
        corpo["macros_selecionadas"] = macros
    return cen.app().post("/api/calls", json=corpo)


def _criar_pela_api(cen, data_call: datetime, macros=None) -> uuid.UUID:
    r = _post_call(cen, data_call, macros)
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _selecoes(cen, call_id) -> dict[int, datetime | None]:
    with cen.db() as db:
        linhas = list(db.scalars(
            select(CallMacroSelecionada).where(CallMacroSelecionada.call_id == call_id)
        ))
    return {s.posicao_snapshot: s.previsto_para_estimado for s in linhas}


def _grupo_e_geracao(cen, call_id):
    with cen.db() as db:
        db.add(GrupoWhatsapp(
            id=uuid.uuid4(), call_id=call_id, group_jid="1203630001@g.us", nome_grupo="g",
        ))
        db.commit()
        return generator.gerar_macros_agendadas(call_id, db)


def _entrar(cen, call_id, quando: datetime):
    with cen.db() as db:
        grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call_id))
        grupo.entrou_em = quando
        db.commit()
        return redistribuicao.redistribuir_apos_entrada(call_id, db)


@pytest.mark.parametrize("ativo", ["true", "false"])
def test_marcada_as_11h_pra_15h_do_mesmo_dia_a_m4_entra_e_fica_na_entrada_das_11h10(
    cen, monkeypatch, ativo,
):
    """Regressao de producao (b05b29f): call marcada no mesmo dia depois do
    horario do privado (8h). O privado do dia nao sai (com o envio ligado ou
    nao) e a M4 tem que entrar encadeada, nunca "o horario ja passou".
    Criacao 11h, M2 11h15, M3 12h15, M4 12h30. Lead entra 11h10, a regra
    refaz com a entrada real, M2 11h25, M3 12h25, M4 12h40."""
    monkeypatch.setenv("LEMBRETE_PRIVADO_ATIVO", ativo)
    cen.catalogo()
    _congelar(monkeypatch, cen, brt(27, 11))
    call_id = _criar_pela_api(cen, brt(27, 15))
    assert cen.lembretes(call_id)["dia"].estado == "pulado"  # marcada no mesmo dia
    assert _selecoes(cen, call_id) == {
        1: brt(27, 11), 2: brt(27, 11, 15), 3: brt(27, 12, 15), 4: brt(27, 12, 30),
        5: brt(27, 14), 6: brt(27, 14, 30),
    }
    rel = _grupo_e_geracao(cen, call_id)
    assert rel.puladas == [] and len(rel.geradas) == 6

    _congelar(monkeypatch, cen, brt(27, 11, 10))
    r = _entrar(cen, call_id, brt(27, 11, 10))

    assert r.modo == "normal" and r.canceladas == 0
    fila = _fila(cen.engine, call_id)
    assert all(m.estado == "pendente" for m in fila.values())
    assert {p: _hora(m) for p, m in fila.items()} == {
        1: brt(27, 11, 10), 2: brt(27, 11, 25), 3: brt(27, 12, 25), 4: brt(27, 12, 40),
        5: brt(27, 14), 6: brt(27, 14, 30),
    }


def test_m4_encadeada_fica_quando_a_entrada_tardia_corta_a_m3_e_a_m2(cen, monkeypatch):
    """Call 14h30 marcada 11h (M4 nasce 12h30). Lead entra 13h, limite M5 -
    15min = 13h15. Ordem de corte M3, depois M2: sem a M3, M2 13h15 e M4
    13h30 ainda nao cabem; sem a M2, a M4 encadeia na M1 (13h15) e fica."""
    cen.catalogo()
    _congelar(monkeypatch, cen, brt(27, 11))
    call_id = _criar_pela_api(cen, brt(27, 14, 30))
    assert _selecoes(cen, call_id)[4] == brt(27, 12, 30)
    _grupo_e_geracao(cen, call_id)

    _congelar(monkeypatch, cen, brt(27, 13))
    r = _entrar(cen, call_id, brt(27, 13))

    assert r.modo == "normal"
    fila = _fila(cen.engine, call_id)
    for p in (2, 3):
        assert fila[p].estado == "cancelada"
        assert fila[p].motivo_descarte == "regra_distancia_nao_coube_antes_da_macro_5"
    assert fila[4].estado == "pendente" and _hora(fila[4]) == brt(27, 13, 15)
    assert _hora(fila[5]) == brt(27, 13, 30) and _hora(fila[6]) == brt(27, 14)


def test_integrador_macros_sem_horario_que_a_regra_exclui_sao_puladas_com_o_motivo(cen, monkeypatch):
    """O integrador (integrador/app/tools.py, exec_nous_agendar_call) manda as macros
    escolhidas so com o id. Call 14h20 marcada 13h, limite M5 - 15min = 13h05:
    a regra deixa M2, M3 e M4 de fora. Como em producao, a call nasce (201), a
    selecao fica sem horario e a geracao pula com o motivo da regra."""
    ids = cen.catalogo()
    _congelar(monkeypatch, cen, brt(27, 13))
    call_id = _criar_pela_api(
        cen, brt(27, 14, 20), macros=[{"macro_catalogo_id": str(i)} for i in ids],
    )
    assert _selecoes(cen, call_id) == {
        1: brt(27, 13), 2: None, 3: None, 4: None, 5: brt(27, 13, 20), 6: brt(27, 13, 50),
    }
    rel = _grupo_e_geracao(cen, call_id)
    assert len(rel.geradas) == 3
    assert sorted((p.titulo, p.motivo) for p in rel.puladas) == [
        (f"MACRO {p}", "a regra deixou de fora (não coube antes da macro 5)") for p in (2, 3, 4)
    ]
    assert sorted(_fila(cen.engine, call_id)) == [1, 5, 6]


@pytest.mark.parametrize("previsto, trecho", [
    ("2026-10-27T14:00:00", "precisa ter fuso horario"),  # validacao de sempre do call_plan
    ("amanha cedo", "previsto_para"),  # nem e horario (schema)
])
def test_macro_com_horario_explicito_invalido_continua_422(cen, monkeypatch, previsto, trecho):
    ids = cen.catalogo()
    _congelar(monkeypatch, cen, brt(27, 11))
    r = _post_call(cen, brt(27, 15), macros=[
        {"macro_catalogo_id": str(ids[0])},
        {"macro_catalogo_id": str(ids[2]), "previsto_para": previsto},
    ])
    assert r.status_code == 422, r.text
    assert trecho in str(r.json()["detail"])
    with cen.db() as db:
        assert db.scalar(select(func.count()).select_from(Call)) == 0


# ---------------------------------------------------------------------------
# macros 7 (10min antes) e 8 (na hora da call), pedido de 29/10/2026
# ---------------------------------------------------------------------------

def test_entrada_normal_mantem_link_na_m6_e_m7_m8_presas_na_call(engine, monkeypatch):
    call = brt(27, 15)
    criacao = {1: brt(26, 8), 2: brt(26, 9), 3: brt(26, 19), 4: brt(27, 8, 30),
               5: brt(27, 14), 6: brt(27, 14, 30), 7: brt(27, 14, 50), 8: brt(27, 15)}
    call_id = _montar(engine, call, criacao, posicoes=range(1, 9))
    _relogio(monkeypatch, brt(26, 10))
    with Session(engine) as db:
        r = redistribuicao.redistribuir_apos_entrada(call_id, db)
    assert r.modo == "normal" and r.canceladas == 0
    fila = _fila(engine, call_id)
    # sem a correcao, a M8 virava a "ultima" (link) e ia pra 14h30, cortando M6 e M7
    assert _hora(fila[5]) == brt(27, 14)
    assert _hora(fila[6]) == brt(27, 14, 30)
    assert _hora(fila[7]) == brt(27, 14, 50)
    assert _hora(fila[8]) == brt(27, 15)


def test_entrada_apertada_corta_m7_colada_no_link_e_mantem_m8(engine, monkeypatch):
    call = brt(26, 15)
    criacao = {p: brt(26, 9) for p in range(1, 9)}
    call_id = _montar(engine, call, criacao, posicoes=range(1, 9))
    _relogio(monkeypatch, brt(26, 14, 40))
    with Session(engine) as db:
        r = redistribuicao.redistribuir_apos_entrada(call_id, db)
    assert r.modo == "apertado"
    fila = _fila(engine, call_id)
    assert [p for p, m in sorted(fila.items()) if m.estado == "pendente"] == [1, 6, 8]
    assert _hora(fila[6]) == brt(26, 14, 50)
    assert fila[7].motivo_descarte.startswith("colada_no_link_apertado")
    assert _hora(fila[8]) == call


def test_entrada_crunch_m7_passou_e_m8_na_hora(engine, monkeypatch):
    call = brt(26, 15)
    criacao = {p: brt(26, 9) for p in range(1, 9)}
    call_id = _montar(engine, call, criacao, posicoes=range(1, 9))
    _relogio(monkeypatch, brt(26, 14, 55))
    with Session(engine) as db:
        r = redistribuicao.redistribuir_apos_entrada(call_id, db)
    assert r.modo == "crunch"
    fila = _fila(engine, call_id)
    assert fila[6].estado == "pendente"
    assert fila[7].estado == "cancelada" and fila[7].motivo_descarte.startswith("passou_presa_na_call")
    assert fila[8].estado == "pendente" and _hora(fila[8]) == call


def test_entrada_so_com_m7_m8_pendentes_nao_quebra(engine, monkeypatch):
    call = brt(26, 15)
    criacao = {7: brt(26, 14, 50), 8: brt(26, 15)}
    call_id = _montar(engine, call, criacao, posicoes=(7, 8))
    _relogio(monkeypatch, brt(26, 10))
    with Session(engine) as db:
        redistribuicao.redistribuir_apos_entrada(call_id, db)
    fila = _fila(engine, call_id)
    assert _hora(fila[7]) == brt(26, 14, 50) and _hora(fila[8]) == call
