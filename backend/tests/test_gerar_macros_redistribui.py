"""Re-gerar macros com o lead ja no grupo reancora a cadencia (defeito 3).

Cenario real: a vespera cancelou as macros (lead_nao_entrou_grupo_24h), o
lead entrou depois e o gestor clica "Re-gerar macros"
(POST /api/calls/{id}/gerar-macros?reset_pendentes=true). As pendentes
renascem com o previsto_para ORIGINAL, ja no passado, e o dispatcher
despejaria tudo em rajada, fora de ordem. Contrato:
  - reset_pendentes=True com grupo.entrou_em preenchido: redistribuir_apos_entrada
    roda 1x na mesma sessao; nenhuma macro regerada fica com previsto_para
    < agora e a ultima (sagrada) fica <= call - 1 min.
  - entrou_em nulo, call sem grupo ou sem reset_pendentes: nada muda (o gate
    skip_aguardando_entrada do dispatcher segura).
  - Resposta do endpoint intacta.

Sessao falsa (padrao da suite): nenhum banco, nenhum envio, nenhum HTTP.
O relogio da redistribuicao fica preso em AGORA.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "fastapi", "pydantic")

from app.models.call import Call  # noqa: E402
from app.models.macro_agendada import MacroAgendada  # noqa: E402
from app.models.macro_catalogo import MacroCatalogo  # noqa: E402
from app.routers import calls as rota_calls  # noqa: E402
from app.services.scheduler import generator, redistribuicao  # noqa: E402


CALL_ID = uuid.UUID("7c1b2f7e-0d3a-4d7c-9b6e-2a9f1c4e8d10")
AGORA = datetime(2026, 10, 9, 13, 0, tzinfo=timezone.utc)
MOTIVO_TIMEOUT = "lead_nao_entrou_grupo_24h"
UM_MINUTO = timedelta(minutes=1)


class _RelogioFixo(datetime):
    @classmethod
    def now(cls, tz=None):
        return AGORA.astimezone(tz) if tz else AGORA.replace(tzinfo=None)


class _Lote(list):
    def all(self):
        return list(self)


class _DbFalso:
    """Entende as consultas do generator e a da redistribuicao pelo SQL
    compilado; guarda o que foi adicionado."""

    def __init__(self, *, call, grupo, existentes, selecoes, catalogo) -> None:
        self.call = call
        self.grupo = grupo
        self.existentes = list(existentes)
        self.selecoes = list(selecoes)
        self.catalogo = {m.id: m for m in catalogo}
        self.added: list[MacroAgendada] = []
        self.sqls: list[str] = []
        self.commits = 0

    def get(self, modelo, chave):
        if modelo is Call:
            return self.call if chave == self.call.id else None
        if modelo is MacroCatalogo:
            return self.catalogo.get(chave)
        raise AssertionError(f"get inesperado: {modelo}")

    def scalars(self, stmt, *_a, **_k):
        sql = str(stmt)
        self.sqls.append(sql)
        if "FROM call_macro_selecionada" in sql:
            return _Lote(self.selecoes)
        if "ORDER BY macro_catalogo.posicao" in sql:
            pendentes = [m for m in self.existentes + self.added if m.estado == "pendente"]
            pendentes.sort(key=lambda m: m.macro.posicao)
            return _Lote(pendentes)
        if "FROM macro_agendada" in sql:
            return _Lote(self.existentes)
        raise AssertionError(f"scalars inesperado: {sql}")

    def scalar(self, stmt, *_a, **_k):
        sql = str(stmt)
        self.sqls.append(sql)
        if "FROM grupo_whatsapp" in sql:
            return self.grupo
        raise AssertionError(f"scalar inesperado: {sql}")

    def execute(self, stmt, *_a, **_k):
        sql = str(stmt)
        self.sqls.append(sql)
        assert sql.startswith("DELETE FROM macro_agendada"), sql
        apagadas = [m for m in self.existentes if m.estado == "pendente"]
        self.existentes = [m for m in self.existentes if m.estado != "pendente"]
        return SimpleNamespace(rowcount=len(apagadas))

    def add(self, obj) -> None:
        # id e server_default no banco; a redistribuicao usa m.id como chave
        obj.id = uuid.uuid4()
        obj.macro = self.catalogo[obj.macro_catalogo_id]
        self.added.append(obj)

    def flush(self) -> None:
        pass

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        pass

    @property
    def redistribuicoes(self) -> int:
        return sum("ORDER BY macro_catalogo.posicao" in s for s in self.sqls)


def _catalogo(posicao: int, fase: str) -> MacroCatalogo:
    return MacroCatalogo(
        id=uuid.uuid4(),
        titulo=f"Macro {posicao}",
        template="Oi {nome_lead}, tudo certo pra {data_call} as {hora_call}?",
        fase=fase,
        funil="outbound",
        posicao=posicao,
        ativo=True,
        versao=1,
    )


def _macro_agendada(cat: MacroCatalogo, previsto: datetime, estado: str, motivo=None) -> MacroAgendada:
    m = MacroAgendada(
        call_id=CALL_ID,
        macro_catalogo_id=cat.id,
        macro_catalogo_versao=1,
        texto_renderizado="x",
        previsto_para=previsto,
        estado=estado,
        motivo_descarte=motivo,
    )
    m.id = uuid.uuid4()
    m.macro = cat
    return m


def _selecao(cat: MacroCatalogo, previsto: datetime) -> SimpleNamespace:
    return SimpleNamespace(
        macro_catalogo_id=cat.id,
        previsto_para_estimado=previsto,
        ja_enviada_manual=False,
        posicao_snapshot=cat.posicao,
        desmarcada_em=None,
    )


CATALOGO = [_catalogo(1, "aquecimento"), _catalogo(2, "vespera"), _catalogo(3, "dia_call")]
# Horarios originais da cadencia: todos no passado quando o gestor regera.
ORIGINAIS = [AGORA - timedelta(hours=26), AGORA - timedelta(hours=20), AGORA - timedelta(hours=1)]
CALL = SimpleNamespace(
    id=CALL_ID,
    lead=SimpleNamespace(nome="Lead de Teste"),
    data_hora=AGORA + timedelta(hours=2),
    funil="outbound",
    funil_texto_livre=None,
    contexto=None,
    link_call=None,
    estado="em_cadencia",
)


@pytest.fixture(autouse=True)
def relogio_fixo(monkeypatch):
    monkeypatch.setattr(redistribuicao, "datetime", _RelogioFixo)


def _db_apos_vespera(*, entrou_em, com_grupo=True, existentes=None) -> _DbFalso:
    """A vespera cancelou as 3 macros; o lead entrou em `entrou_em`."""
    if existentes is None:
        existentes = [
            _macro_agendada(cat, prev, "cancelada", MOTIVO_TIMEOUT)
            for cat, prev in zip(CATALOGO, ORIGINAIS)
        ]
    grupo = SimpleNamespace(entrou_em=entrou_em, origem="criado_nous") if com_grupo else None
    return _DbFalso(
        call=CALL,
        grupo=grupo,
        existentes=existentes,
        selecoes=[_selecao(cat, prev) for cat, prev in zip(CATALOGO, ORIGINAIS)],
        catalogo=CATALOGO,
    )


@pytest.fixture
def espiao(monkeypatch):
    chamadas: list[tuple] = []

    def _falso(call_id, db):
        chamadas.append((call_id, db))
        return redistribuicao.ResultadoRedistribuicao("normal", 120, 3, 0, [])

    monkeypatch.setattr(generator, "redistribuir_apos_entrada", _falso, raising=False)
    return chamadas


# --- o defeito: regerar vira rajada ------------------------------------------

def test_regerar_com_lead_no_grupo_reancora_sem_rajada():
    db = _db_apos_vespera(entrou_em=AGORA - timedelta(minutes=30))

    resposta = rota_calls.gerar_macros(CALL_ID, reset_pendentes=True, db=db)

    assert set(resposta) == {"call_id", "geradas", "puladas", "ja_existiam", "erro"}
    assert resposta["geradas"] == 3 and resposta["puladas"] == []
    assert resposta["ja_existiam"] is False and resposta["erro"] is None

    assert db.redistribuicoes == 1
    pendentes = sorted(
        (m for m in db.added if m.estado == "pendente"), key=lambda m: m.macro.posicao
    )
    assert [m.macro.posicao for m in pendentes] == [1, 2, 3]
    assert all(m.previsto_para >= AGORA for m in pendentes), "macro no passado = rajada"
    ultima = pendentes[-1]
    assert ultima.previsto_para <= CALL.data_hora - UM_MINUTO
    # modo normal (2 h ate a call): boas-vindas agora, meio +15 min, link call -30 min
    assert [m.previsto_para for m in pendentes] == [
        AGORA, AGORA + timedelta(minutes=15), CALL.data_hora - timedelta(minutes=30),
    ]


def test_redistribuicao_roda_uma_vez_na_mesma_sessao(espiao):
    db = _db_apos_vespera(entrou_em=AGORA - timedelta(minutes=30))
    rota_calls.gerar_macros(CALL_ID, reset_pendentes=True, db=db)
    assert espiao == [(CALL_ID, db)]


# --- fora do caso: nada muda ---------------------------------------------------

def test_lead_ainda_fora_do_grupo_mantem_horarios_originais(espiao):
    db = _db_apos_vespera(entrou_em=None)
    resposta = rota_calls.gerar_macros(CALL_ID, reset_pendentes=True, db=db)
    assert resposta["geradas"] == 3
    assert espiao == []
    assert [m.previsto_para for m in db.added] == ORIGINAIS


def test_call_sem_grupo_nao_redistribui(espiao):
    db = _db_apos_vespera(entrou_em=None, com_grupo=False)
    rota_calls.gerar_macros(CALL_ID, reset_pendentes=True, db=db)
    assert espiao == []


def test_sem_reset_nada_muda(espiao):
    # 1a geracao (sem reset) com o lead ja dentro: caminho da criacao do grupo,
    # que ja chama marcar_entrada depois de gerar. Nao e daqui.
    db = _db_apos_vespera(entrou_em=AGORA, existentes=[])
    rota_calls.gerar_macros(CALL_ID, reset_pendentes=False, db=db)
    assert espiao == []
    # caminho idempotente (ja tem macro, sem reset): nem regera
    db = _db_apos_vespera(
        entrou_em=AGORA, existentes=[_macro_agendada(CATALOGO[0], ORIGINAIS[0], "pendente")],
    )
    resposta = rota_calls.gerar_macros(CALL_ID, reset_pendentes=False, db=db)
    assert resposta["ja_existiam"] is True
    assert espiao == [] and db.added == []
