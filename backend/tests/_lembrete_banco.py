"""Cenario dos LEMBRETES NO PRIVADO, so teste.

sqlite em memoria com TODAS as tabelas (copia do metadata do
tests/_banco_sqlite.py), relogio congelado e um cliente WhatsApp de MENTIRA
que so grava o que mandaria. Nada sai da maquina. Datas sempre em UTC (o
sqlite guarda o relogio sem fuso).

Importar SO depois de `exigir_pip(...)`.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.database import get_db
from app.models.alerta_humano import AlertaHumano
from app.models.call import Call
from app.models.closer import Closer
from app.models.funil_config import FunilConfig
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lead import Lead
from app.models.lembrete_privado import LembretePrivado, LembretePrivadoFreio
from app.models.macro_catalogo import MacroCatalogo
from app.models.mensagem import Mensagem
from app.services import rate_limit
from app.services.lembrete_privado import alertas, envio, servico
from app.services.whatsapp import (
    AssuntoGrupoResult,
    FotoGrupoResult,
    GrupoPorConvite,
    InfoGrupo,
    MensagemEnviada,
    StatusInstancia,
)
from tests._banco_sqlite import _metadata_sqlite

UTC = timezone.utc
# segunda 26/10/2026, 8h em Brasilia (11h UTC)
AGORA = datetime(2026, 10, 26, 11, 0, tzinfo=UTC)
# terca 27/10/2026, 15h em Brasilia
CALL_TERCA_15H = datetime(2026, 10, 27, 18, 0, tzinfo=UTC)
# quinta 22/10/2026, marcada 4 dias antes (a vespera existe)
MARCADA_QUINTA = datetime(2026, 10, 22, 15, 0, tzinfo=UTC)
NUMERO_LEAD = "5511987654321"  # sintetico
CHIP = "5511900000000"  # sintetico


def novo_engine_completo():
    """sqlite com TODAS as tabelas do Nous (o DELETE de call apaga em 9).

    Mesma copia do metadata do _banco_sqlite (JSONB vira JSON, sem CHECK de
    regex, sem gen_random_uuid) e tambem sem os defaults com cast do Postgres
    ('{}'::jsonb). O metadata de verdade nao e tocado.
    """
    from sqlalchemy import create_engine, event
    from sqlalchemy.pool import StaticPool

    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _fk(dbapi_conn, _):  # noqa: ANN001
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    md = _metadata_sqlite()
    for tabela in md.sorted_tables:
        for coluna in tabela.columns:
            padrao = getattr(coluna.server_default, "arg", None)
            if padrao is not None and "::" in str(padrao):
                coluna.server_default = None
    md.create_all(engine)
    return engine


def ids_no_python(monkeypatch) -> None:
    """O Postgres gera o id (gen_random_uuid); no sqlite quem gera e o Python.
    So durante o teste (o monkeypatch devolve o default original no fim)."""
    from sqlalchemy import ColumnDefault

    from app.models.call_macro_selecionada import CallMacroSelecionada
    from app.models.macro_agendada import MacroAgendada

    for modelo in (Lead, Call, CallMacroSelecionada, MacroAgendada, GrupoWhatsapp, Mensagem):
        coluna = modelo.__table__.c.id
        if coluna.default is None:
            monkeypatch.setattr(coluna, "default", None)
            ColumnDefault(uuid.uuid4)._set_parent(coluna)


@dataclass
class ClienteFalso:
    """EvolutionClient de mentira. `respostas`: fila de erros (str) ou None."""

    conectado: bool = True
    respostas: list[str | None] = field(default_factory=list)
    instance_name: str = "nous-teste"
    enviados: list[tuple[str, str, int | None]] = field(default_factory=list)
    # conferir grupo
    info: InfoGrupo | None = None
    numero_chip: str | None = CHIP
    convite_nome: str | None = None
    acoes_grupo: list[tuple[str, str]] = field(default_factory=list)
    mock: bool = False

    def get_instance_state(self) -> StatusInstancia:
        return StatusInstancia(
            state="open" if self.conectado else "close", conectado=self.conectado,
            mock=True, erro=None,
        )

    def send_text(self, numero: str, mensagem: str, delay_ms: int | None = None) -> MensagemEnviada:
        self.enviados.append((numero, mensagem, delay_ms))
        erro = self.respostas.pop(0) if self.respostas else None
        if erro:
            return MensagemEnviada(None, False, erro)
        return MensagemEnviada(f"wa-{uuid.uuid4().hex[:12]}", False, None)

    def info_grupo(self, group_jid: str) -> InfoGrupo:
        return self.info or InfoGrupo(None, None, [], self.mock, None)

    def get_numero_conectado(self) -> str | None:
        return self.numero_chip

    def set_group_subject(self, group_jid: str, nome: str) -> AssuntoGrupoResult:
        self.acoes_grupo.append(("nome", nome))
        return AssuntoGrupoResult(True, self.mock, None)

    def set_group_picture(self, group_jid: str, caminho: str) -> FotoGrupoResult:
        self.acoes_grupo.append(("foto", caminho))
        return FotoGrupoResult(True, self.mock, None)

    def resolver_grupo_por_convite(self, codigo: str) -> GrupoPorConvite:
        return GrupoPorConvite("1203630000@g.us", self.convite_nome, self.mock, None)


@dataclass
class Cenario:
    engine: Any
    relogio: dict
    notificados: list = field(default_factory=list)

    @property
    def agora(self) -> datetime:
        return self.relogio["agora"]

    def ir(self, quando: datetime) -> None:
        self.relogio["agora"] = quando

    def db(self) -> Session:
        return Session(self.engine, autoflush=False)

    def app(self) -> TestClient:
        from app.routers import calls, lembretes_privado

        fabrica = sessionmaker(bind=self.engine, autoflush=False, future=True)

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
        return TestClient(app)

    def criar_call(
        self,
        data_hora: datetime = CALL_TERCA_15H,
        *,
        criada_em: datetime = MARCADA_QUINTA,
        estado: str = "em_cadencia",
        grupo: bool = True,
        entrou: bool = True,
        numero: str = NUMERO_LEAD,
        nome: str = "Maria Souza",
        lembretes: bool = True,
    ) -> uuid.UUID:
        call_id = uuid.uuid4()
        with self.db() as db:
            lead = db.scalar(select(Lead).where(Lead.numero_whatsapp == numero))
            if lead is None:
                lead = Lead(id=uuid.uuid4(), nome=nome, numero_whatsapp=numero)
                db.add(lead)
                db.flush()
            db.add(Call(
                id=call_id, lead_id=lead.id, data_hora=data_hora, funil="outbound",
                contexto="teste", estado=estado, created_at=criada_em, updated_at=criada_em,
                link_call="https://meet.google.com/abc-defg-hij",
            ))
            db.flush()
            if grupo:
                db.add(GrupoWhatsapp(
                    id=uuid.uuid4(), call_id=call_id, group_jid=f"1203630{call_id.hex[:8]}@g.us",
                    nome_grupo="🔵 Maria - Consultoria",
                    entrou_em=criada_em + timedelta(hours=1) if entrou else None,
                ))
            db.commit()
            if lembretes:
                call = db.get(Call, call_id)
                servico.criar_para_call(db, call, criada_em)
                db.commit()
        return call_id

    def lembretes(self, call_id: uuid.UUID) -> dict[str, LembretePrivado]:
        with self.db() as db:
            linhas = list(db.scalars(select(LembretePrivado).where(LembretePrivado.call_id == call_id)))
            db.expunge_all()
        return {l.tipo: l for l in linhas}

    def mudar(self, call_id: uuid.UUID, tipo: str, **campos) -> None:
        with self.db() as db:
            l = db.scalar(select(LembretePrivado).where(
                LembretePrivado.call_id == call_id, LembretePrivado.tipo == tipo,
            ))
            for k, v in campos.items():
                setattr(l, k, v)
            db.commit()

    def mudar_call(self, call_id: uuid.UUID, **campos) -> None:
        with self.db() as db:
            call = db.get(Call, call_id)
            for k, v in campos.items():
                setattr(call, k, v)
            db.commit()

    def freio(self) -> LembretePrivadoFreio | None:
        with self.db() as db:
            f = db.get(LembretePrivadoFreio, 1)
            db.expunge_all()
        return f

    def alertas(self) -> list[AlertaHumano]:
        with self.db() as db:
            linhas = list(db.scalars(select(AlertaHumano).order_by(AlertaHumano.created_at)))
            db.expunge_all()
        return linhas

    def mensagens(self) -> list[Mensagem]:
        with self.db() as db:
            linhas = list(db.scalars(select(Mensagem)))
            db.expunge_all()
        return linhas

    def ciclo(self, cliente: ClienteFalso, status: StatusInstancia | None = None):
        with self.db() as db:
            return envio.processar_ciclo_lembrete_privado(db=db, client=cliente, status=status)

    def catalogo(self, funil: str = "outbound") -> list[uuid.UUID]:
        """As 6 macros do funil + mensagem de convite (pra criar call pela API)."""
        ids = []
        with self.db() as db:
            db.add(FunilConfig(funil=funil, mensagem_convite_template="Oi {nome}"))
            for pos, fase in enumerate(
                ("aquecimento", "aquecimento", "vespera", "dia_call", "dia_call", "dia_call"), 1,
            ):
                mid = uuid.uuid4()
                template = "Link {link_call}" if pos == 6 else f"Macro {pos} {{nome_lead}}"
                db.add(MacroCatalogo(
                    id=mid, codigo=f"{funil}-m{pos}", titulo=f"MACRO {pos}", template=template,
                    fase=fase, funil=funil, posicao=pos, ativo=True, versao=1,
                ))
                ids.append(mid)
            db.commit()
        return ids

    def closer(self) -> uuid.UUID:
        cid = uuid.uuid4()
        with self.db() as db:
            db.add(Closer(id=cid, nome="closer", numero_whatsapp="5511911112222"))
            db.commit()
        return cid


def montar(monkeypatch, *, ativo: str = "true", modo_teste: str = "false") -> Cenario:
    monkeypatch.setenv("LEMBRETE_PRIVADO_ATIVO", ativo)
    monkeypatch.setenv("LEMBRETE_PRIVADO_MODO_TESTE", modo_teste)
    monkeypatch.setenv("LEMBRETE_PRIVADO_NUMEROS_TESTE_ARQUIVO", "/nao/existe/numeros.json")
    monkeypatch.delenv("LEMBRETE_PRIVADO_TETO_DIA", raising=False)
    relogio = {"agora": AGORA}
    monkeypatch.setattr(servico, "relogio", lambda: relogio["agora"])
    ids_no_python(monkeypatch)
    cen = Cenario(engine=novo_engine_completo(), relogio=relogio)
    monkeypatch.setattr(alertas, "notificar", lambda _db, alerta_id: cen.notificados.append(alerta_id))
    envio.limpar_memoria()
    alertas.limpar_memoria()
    rate_limit._envios.clear()
    return cen
