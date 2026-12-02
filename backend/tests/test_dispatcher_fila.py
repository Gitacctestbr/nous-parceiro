"""Fome na fila dos 5 dispatchers (defeitos N1 e D8 da auditoria de 09/10).

Cada laco (macros, remarcacao, avulsas, livres, lembretes) pega 1 item por vez
em ORDER BY previsto_para, e um item pulado (call pausada, lead fora do grupo,
call encerrada) continua 'pendente' com o mesmo previsto_para. Com 5 ou mais
desses na cabeca da fila, o item real atras deles nunca era selecionado, e o
ciclo de 30 s ia embora dormindo 3-8 s entre skips.

Contrato dos 5 lacos (identico, provado por parametrizacao):
  - skip nao conta no CAP_POR_CICLO e nao dorme;
  - dorme (3-8 s) SO antes do proximo item quando o anterior foi envio real;
  - no maximo CAP_POR_CICLO envios reais por ciclo (protecao do numero);
  - no maximo TETO_VISITAS_POR_CICLO visitas por ciclo (nao gira a toa).

sqlite em memoria so com as tabelas da fila; `_processar_uma_*` substituido
por um gravador que decide por um conjunto de ids (nada e enviado, nunca).
"""
from __future__ import annotations

import importlib
import itertools
import logging
import pkgutil
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi", "httpx")

from sqlalchemy import CheckConstraint, create_engine, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import app.models as _models_pkg  # noqa: E402
from app.database import Base  # noqa: E402
from app.models.call import Call  # noqa: E402
from app.models.lead import Lead  # noqa: E402
from app.models.lembrete_convite import LembreteConvite  # noqa: E402
from app.models.macro_agendada import MacroAgendada  # noqa: E402
from app.models.macro_catalogo import MacroCatalogo  # noqa: E402
from app.models.mensagem_avulsa import MensagemAvulsa  # noqa: E402
from app.models.mensagem_livre import MensagemLivre  # noqa: E402
from app.models.tentativa_remarcacao import TentativaRemarcacao  # noqa: E402
from app.services import lembretes_convite  # noqa: E402
from app.services.scheduler import dispatcher  # noqa: E402
from app.services.whatsapp import EvolutionClient, StatusInstancia  # noqa: E402

# O create_all exige a Table alvo de cada FK no metadata, mesmo que a tabela
# nao seja criada: registra todos os models.
for _mi in pkgutil.iter_modules(_models_pkg.__path__):
    importlib.import_module(f"app.models.{_mi.name}")

TABELAS = [
    Lead.__table__, Call.__table__, MacroCatalogo.__table__, MacroAgendada.__table__,
    TentativaRemarcacao.__table__, MensagemAvulsa.__table__, MensagemLivre.__table__,
    LembreteConvite.__table__,
]
AGORA = datetime(2026, 10, 9, 12, 0, tzinfo=timezone.utc)
# Numero sintetico (lead.numero_whatsapp e UNIQUE): nunca um telefone real.
_sequencia = itertools.count(1)
STATUS_OK = StatusInstancia(state="open", conectado=True, mock=True, erro=None)


def _numero() -> str:
    return "5500" + f"{next(_sequencia):09d}"


def _criar_tabelas(engine) -> None:
    """O CHECK com regex do Postgres (`~`) em mensagem_livre nao compila no
    sqlite: sai do DDL de teste e volta pro model logo em seguida."""
    tabela = MensagemLivre.__table__
    checks = {
        c for c in tabela.constraints
        if isinstance(c, CheckConstraint) and "~" in str(c.sqltext)
    }
    tabela.constraints -= checks
    try:
        Base.metadata.create_all(engine, tables=TABELAS)
    finally:
        tabela.constraints |= checks


# ---------------------------------------------------------------------------
# Fabricas: 1 linha vencida por item, cada uma com a propria call
# ---------------------------------------------------------------------------


def _call(db: Session) -> Call:
    lead = Lead(id=uuid.uuid4(), nome="o lead", numero_whatsapp=_numero())
    call = Call(
        id=uuid.uuid4(), lead_id=lead.id, data_hora=AGORA + timedelta(days=2),
        funil="outbound", contexto="x", estado="em_cadencia",
        created_at=AGORA, updated_at=AGORA,
    )
    db.add_all([lead, call])
    return call


def _macro(db: Session, previsto_para: datetime) -> uuid.UUID:
    call = _call(db)
    catalogo = MacroCatalogo(
        id=uuid.uuid4(), codigo=f"m_{uuid.uuid4().hex[:8]}", titulo="t", template="x",
        fase="aquecimento", funil="outbound", posicao=1, ativo=True, versao=1,
    )
    item = MacroAgendada(
        id=uuid.uuid4(), call_id=call.id, macro_catalogo_id=catalogo.id,
        macro_catalogo_versao=1, texto_renderizado="x", previsto_para=previsto_para,
        estado="pendente", tentativas_envio=0, created_at=AGORA, updated_at=AGORA,
    )
    db.add_all([catalogo, item])
    return item.id


def _tentativa(db: Session, previsto_para: datetime) -> uuid.UUID:
    call = _call(db)
    item = TentativaRemarcacao(
        id=uuid.uuid4(), call_id=call.id, numero_tentativa=1, previsto_para=previsto_para,
        estado="pendente", tentativas_envio=0, re_avisos=0, remontagens=0,
        created_at=AGORA, updated_at=AGORA,
    )
    db.add(item)
    return item.id


def _avulsa(db: Session, previsto_para: datetime) -> uuid.UUID:
    call = _call(db)
    item = MensagemAvulsa(
        id=uuid.uuid4(), call_id=call.id, canal="grupo", texto="x",
        previsto_para=previsto_para, estado="pendente", tentativas_envio=0,
        created_at=AGORA, updated_at=AGORA,
    )
    db.add(item)
    return item.id


def _livre(db: Session, previsto_para: datetime) -> uuid.UUID:
    item = MensagemLivre(
        id=uuid.uuid4(), numero_destino=_numero(), texto="x", previsto_para=previsto_para,
        estado="pendente", tentativas_envio=0, created_at=AGORA, updated_at=AGORA,
    )
    db.add(item)
    return item.id


def _lembrete(db: Session, previsto_para: datetime) -> uuid.UUID:
    call = _call(db)
    item = LembreteConvite(
        id=uuid.uuid4(), call_id=call.id, tipo="m5", previsto_para=previsto_para,
        estado="pendente", tentativas_envio=0, created_at=AGORA, updated_at=AGORA,
    )
    db.add(item)
    return item.id


# laco -> (modulo, nome do executor, nome do processador a substituir,
#          outcome de envio real, model, fabrica)
LACOS = {
    "macros": (dispatcher, "_executar_ciclo", "_processar_uma", "enviada", MacroAgendada, _macro),
    "remarcacao": (
        dispatcher, "_executar_ciclo_remarcacao", "_processar_uma_tentativa", "enviada",
        TentativaRemarcacao, _tentativa,
    ),
    "avulsas": (dispatcher, "_executar_ciclo_avulsas", "_processar_uma_avulsa", "enviada", MensagemAvulsa, _avulsa),
    "livres": (dispatcher, "_executar_ciclo_livres", "_processar_uma_livre", "enviada", MensagemLivre, _livre),
    "lembretes": (lembretes_convite, "_executar_ciclo", "_processar_um", "enviado", LembreteConvite, _lembrete),
}


class Fila:
    """Uma fila de teste: banco proprio, gravador no lugar do envio, espioes."""

    def __init__(self, laco: str, monkeypatch):
        self.modulo, executor, processador, self.ok, self.modelo, self.fabrica = LACOS[laco]
        self.engine = create_engine("sqlite://")
        _criar_tabelas(self.engine)
        self.db = Session(self.engine)
        self.skips: set[uuid.UUID] = set()
        self.visitados: list[uuid.UUID] = []
        self.sleeps: list[float] = []
        self.faixas: list[tuple[float, float]] = []
        self._executar = getattr(self.modulo, executor)

        def _gravador(db_, client, item):
            self.visitados.append(item.id)
            if item.id in self.skips:
                db_.rollback()
                return "skip_pausada"
            item.estado = self.ok  # 'enviada', ou 'enviado' nos lembretes
            db_.commit()
            return self.ok

        def _uniform(a, b):
            self.faixas.append((a, b))
            return a

        monkeypatch.setattr(self.modulo, processador, _gravador)
        monkeypatch.setattr(self.modulo, "janela_cheia", lambda: False)
        monkeypatch.setattr(self.modulo.time, "sleep", self.sleeps.append)
        monkeypatch.setattr(self.modulo.random, "uniform", _uniform)

    def enfileirar(self, qtd: int, *, skip: bool, a_partir_de: timedelta) -> list[uuid.UUID]:
        """`qtd` itens vencidos, 1 min entre eles, do mais antigo pro mais novo."""
        ids = []
        for i in range(qtd):
            item_id = self.fabrica(self.db, AGORA - a_partir_de + timedelta(minutes=i))
            if skip:
                self.skips.add(item_id)
            ids.append(item_id)
        self.db.commit()
        return ids

    def ciclo(self):
        self.visitados.clear()
        self.sleeps.clear()
        self.faixas.clear()
        return self._executar(self.db, EvolutionClient(), STATUS_OK)

    def pendentes(self) -> int:
        return len(list(self.db.scalars(select(self.modelo).where(self.modelo.estado == "pendente"))))

    def fechar(self):
        self.db.close()
        self.engine.dispose()


@pytest.fixture(params=list(LACOS))
def fila(request, monkeypatch):
    f = Fila(request.param, monkeypatch)
    yield f
    f.fechar()


def _contagem(resultado) -> tuple[int, int, int]:
    """(processadas, enviadas, skipadas): o dataclass dos lembretes usa o masculino."""
    return (
        getattr(resultado, "processadas", None) or getattr(resultado, "processados", 0),
        getattr(resultado, "enviadas", None) or getattr(resultado, "enviados", 0),
        getattr(resultado, "skipadas", None) or getattr(resultado, "skipados", 0),
    )


# ---------------------------------------------------------------------------
# Testes
# ---------------------------------------------------------------------------


def test_item_real_atras_de_16_skips_sai_no_primeiro_ciclo(fila):
    """Prova do Tech Lead: 16 pausadas na frente, 1 real atras. Antes: 20
    ciclos e a real nunca saia (5 skips consumiam o CAP)."""
    fila.enfileirar(16, skip=True, a_partir_de=timedelta(days=5))
    [real] = fila.enfileirar(1, skip=False, a_partir_de=timedelta(minutes=1))

    resultado = fila.ciclo()

    processadas, enviadas, skipadas = _contagem(resultado)
    assert real in fila.visitados, "a mensagem real nunca foi selecionada (fome na fila)"
    assert (processadas, enviadas, skipadas) == (17, 1, 16)
    assert fila.pendentes() == 16


def _avisos_de_teto(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if "teto_visitas" in r.getMessage()]


def test_so_skips_nao_dorme_nem_envia(fila, caplog):
    """D8: 16 tentativas congeladas dormiam 4x 3-8 s (~22 s do ciclo de 30 s)."""
    caplog.set_level(logging.WARNING, logger=fila.modulo.logger.name)
    fila.enfileirar(16, skip=True, a_partir_de=timedelta(days=5))

    resultado = fila.ciclo()

    _, enviadas, skipadas = _contagem(resultado)
    assert (enviadas, skipadas) == (0, 16)
    assert fila.sleeps == [] and fila.faixas == []
    assert _avisos_de_teto(caplog) == [], "abaixo do teto nao pode avisar"


def test_dois_enviaveis_exatamente_um_sleep_na_faixa_anti_ban(fila):
    """Pacing entre envios reais intacto: 1 sleep sorteado em [3, 8] s."""
    fila.enfileirar(2, skip=False, a_partir_de=timedelta(minutes=10))

    resultado = fila.ciclo()

    assert _contagem(resultado)[1] == 2
    assert fila.faixas == [(dispatcher.DELAY_MIN_S, dispatcher.DELAY_MAX_S)] == [(3, 8)]
    assert len(fila.sleeps) == 1 and 3 <= fila.sleeps[0] <= 8


def test_seis_enviaveis_cap_de_cinco_um_fica_pro_proximo_ciclo(fila):
    """CAP_POR_CICLO e protecao do numero: skip nao conta, envio real conta."""
    fila.enfileirar(6, skip=False, a_partir_de=timedelta(minutes=10))

    resultado = fila.ciclo()

    assert _contagem(resultado)[1] == dispatcher.CAP_POR_CICLO == 5
    assert fila.pendentes() == 1
    assert len(fila.sleeps) == 4


def test_skip_entre_envios_reais_nao_dorme_mas_envio_anterior_sim(fila):
    """Sequencia skip, skip, real, skip, skip, real: 2 enviadas e 1 sleep, que
    e o delay apos o 1o envio real (o chip acabou de falar)."""
    fila.enfileirar(2, skip=True, a_partir_de=timedelta(hours=6))
    fila.enfileirar(1, skip=False, a_partir_de=timedelta(hours=5))
    fila.enfileirar(2, skip=True, a_partir_de=timedelta(hours=4))
    fila.enfileirar(1, skip=False, a_partir_de=timedelta(hours=3))

    resultado = fila.ciclo()

    processadas, enviadas, skipadas = _contagem(resultado)
    assert (processadas, enviadas, skipadas) == (6, 2, 4)
    assert len(fila.sleeps) == 1


def test_teto_de_visitas_por_ciclo_nao_gira_a_toa(fila, caplog):
    """Fila grande so de skips: para em TETO_VISITAS_POR_CICLO, sem dormir, e
    avisa 1x (item real pode ter ficado pra tras; falha silenciosa proibida)."""
    caplog.set_level(logging.WARNING, logger=fila.modulo.logger.name)
    fila.enfileirar(60, skip=True, a_partir_de=timedelta(days=5))

    resultado = fila.ciclo()

    assert _contagem(resultado)[0] == fila.modulo.TETO_VISITAS_POR_CICLO == 50
    assert fila.sleeps == []
    [aviso] = _avisos_de_teto(caplog)
    assert "visitas=50" in aviso and "laco=" in aviso
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_fila_vazia_nao_dorme(fila):
    resultado = fila.ciclo()

    assert _contagem(resultado) == (0, 0, 0)
    assert fila.sleeps == []
