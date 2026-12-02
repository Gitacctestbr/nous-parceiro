"""INCIDENTES: as guardas do lote de 12/08/2026 (o print do "Duraram 43670 min").

O que aconteceu de verdade, em ordem:

    10h35  os 102 alertas abertos desde maio foram resolvidos em lote, na mao,
           pelo endpoint oficial (faxina administrativa, a pedido do gestor).
    10h40  o sistema anunciou: "As falhas de envio pararam as 10h40. Duraram
           43670 min. (...) Ainda tem 12 mensagens passadas da hora na fila."

Tres defeitos numa frase so:

    D1  43670 min = 30 dias. O incidente nascia do `min(created_at)` de TODOS
        os alertas abertos, e `falha_envio_*` nao morre sozinho: um esquecido
        de 13/07 dizia que o incidente comecou ha 30 dias. Alem de ninguem
        falar "43670 min".
    D2  nada tinha parado. O que parou foi a CONSULTA de achar alerta. Fechar
        incidente passou a exigir PROVA de que o mundo melhorou.
    D5  as 12 "mensagens passadas da hora" eram de 3 calls com os envios
        PAUSADOS: fila que nunca vai sair, contada como atraso pra sempre.

Cada teste aqui morre se a trava correspondente for desfeita. Nenhum toca
banco: as consultas sao capturadas e lidas como SQL, e o resto e texto.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi", "anthropic", "httpx")

from app.services.operador import iniciativas, saida  # noqa: E402


AGORA = datetime(2026, 8, 12, 13, 40, tzinfo=timezone.utc)  # 10h40 BR do print


# ---------------------------------------------------------------------------
# Aparelhagem: banco de mentira que devolve o que o teste mandar e GUARDA o SQL
# ---------------------------------------------------------------------------


class _DbFalso:
    """Sessao suficiente pros incidentes: `scalars`, `scalar` e `execute`.

    Guarda toda consulta recebida em `sqls` (ja compilada em texto): e assim
    que os testes de horizonte e de fila provam que o FILTRO existe, sem
    precisar de um Postgres de verdade.
    """

    def __init__(
        self,
        *,
        scalars: list[Any] | None = None,
        scalar: Any = None,
        execute: list[Any] | None = None,
    ) -> None:
        self._scalars = scalars or []
        self._scalar = scalar
        self._execute = execute or []
        self.sqls: list[str] = []

    def _guardar(self, stmt: Any) -> None:
        try:
            self.sqls.append(str(stmt))
        except Exception:  # pragma: no cover - statement exotico
            pass

    def scalars(self, stmt: Any, *_a: Any, **_kw: Any) -> list[Any]:
        self._guardar(stmt)
        return list(self._scalars)

    def scalar(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        self._guardar(stmt)
        return self._scalar

    def execute(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        self._guardar(stmt)
        linhas = list(self._execute)

        class _R:
            def all(self) -> list[Any]:
                return linhas

        return _R()

    def close(self) -> None:
        pass


class _AlertaFalso:
    def __init__(self, tipo: str, created_at: datetime, motivo: str = "") -> None:
        self.tipo = tipo
        self.created_at = created_at
        self.payload = {"motivo": motivo} if motivo else {}


@pytest.fixture(autouse=True)
def _memoria_limpa(monkeypatch):
    """Incidente e estado de MODULO: teste que suja mata o vizinho."""
    iniciativas._incidentes.clear()
    monkeypatch.setattr(iniciativas, "_envios_absorvidos_ate", None)
    yield
    iniciativas._incidentes.clear()


@pytest.fixture
def falado(monkeypatch) -> list[str]:
    """Captura o que teria ido pro WhatsApp dele, sem Evolution nenhuma."""
    ditos: list[str] = []

    def _responder(texto: str, **_kw: Any) -> bool:
        ditos.append(texto)
        return True

    monkeypatch.setattr(saida, "responder", _responder)
    monkeypatch.setattr(iniciativas, "registrar_log", lambda *_a, **_kw: None)
    return ditos


def _incidente(grupo: str, *, desde: datetime, avisado: bool = True) -> iniciativas._Incidente:
    inc = iniciativas._Incidente(
        grupo=grupo,
        detectado_em=desde,
        avisado_em=AGORA - timedelta(minutes=5) if avisado else None,
        ultimo_erro_em=desde,
    )
    iniciativas._incidentes[grupo] = inc
    return inc


# ---------------------------------------------------------------------------
# D1 (a): o horizonte. Alerta velho nao e sintoma de agora.
# ---------------------------------------------------------------------------


def test_horizonte_corta_alerta_velho_na_consulta():
    """Mata a mutacao: tirar o corte de 24h da consulta de alertas abertos."""
    db = _DbFalso(scalars=[])

    iniciativas._incidentes_abertos(db, AGORA)

    sql = " ".join(db.sqls)
    assert "created_at >=" in sql, (
        "a consulta voltou a aceitar alerta de qualquer idade: um falha_envio "
        "esquecido de 30 dias vira 'o incidente comecou ha 30 dias'"
    )


def test_horizonte_nao_vale_pro_chip():
    """Alerta que morre sozinho nao pode ser cortado por idade.

    O `chip_desconectado` e resolvido pelo proprio chip_monitor quando o chip
    volta. Cortar por idade mataria o acompanhamento de uma queda de 30 horas
    no meio dela, e o gestor nunca ouviria o "voltou".
    """
    assert "chip_desconectado" in iniciativas.TIPOS_QUE_MORREM_SOZINHOS

    db = _DbFalso(scalars=[])
    iniciativas._incidentes_abertos(db, AGORA)

    sql = " ".join(db.sqls)
    assert "IN (" in sql and "created_at" in sql, (
        "o corte por idade deixou de ter excecao: ele passou a valer pra todo tipo"
    )


def test_alerta_velho_nao_entra_no_grupo_mesmo_se_o_banco_devolver():
    """Cinto e suspensorio: se a consulta falhar em filtrar, a duracao nao mente.

    Aqui o banco devolve um alerta de 30 dias (o de 13/07). O incidente que
    nasce dele so pode comecar dentro do horizonte, nunca em 43670 minutos.
    """
    velho = _AlertaFalso("falha_envio_macro", AGORA - timedelta(days=30))
    novo = _AlertaFalso("falha_envio_macro", AGORA - timedelta(minutes=20))
    db = _DbFalso(scalars=[velho, novo])

    por_grupo = iniciativas._incidentes_abertos(db, AGORA)
    alertas = por_grupo.get("envios", [])
    nascimento = min(iniciativas._utc(a.created_at) for a in alertas)
    minutos = int((AGORA - nascimento).total_seconds() // 60)

    assert velho not in alertas, "o alerta de 30 dias entrou no incidente de hoje"
    assert minutos <= iniciativas.INCIDENTE_JANELA_ALERTA_H * 60, (
        f"incidente nasceu ha {minutos} min: o alerta velho voltou a envenenar a conta"
    )


# ---------------------------------------------------------------------------
# D1 (b): a duracao em portugues de gente
# ---------------------------------------------------------------------------


def test_fechamento_fala_em_dias_nao_em_43670_min(falado, monkeypatch):
    """A frase literal do print dele. Mata a mutacao: voltar a imprimir minutos."""
    inc = _incidente("envios", desde=AGORA - timedelta(minutes=43670))
    monkeypatch.setattr(iniciativas, "_movimento_desde", lambda *_a: (103, 0))
    monkeypatch.setattr(iniciativas, "_linha_fila_atrasada", lambda *_a: "")

    texto = iniciativas._texto_fechamento(_DbFalso(), "envios", inc, AGORA)

    assert "43670 min" not in texto
    assert "30 dias" in texto


def test_insistencia_tambem_fala_como_gente(falado, monkeypatch):
    inc = _incidente("envios", desde=AGORA - timedelta(minutes=95))
    inc.avisado_em = AGORA - timedelta(minutes=40)
    monkeypatch.setattr(iniciativas, "_linha_presas", lambda *_a: "Nada na fila.")
    monkeypatch.setattr(iniciativas, "_recuperacao_comprovada", lambda *_a: False)

    iniciativas._abrir_ou_insistir(
        _DbFalso(), "envios",
        [_AlertaFalso("falha_envio_macro", AGORA - timedelta(minutes=95))],
        AGORA,
    )

    assert falado, "a insistencia deixou de sair"
    assert "1h35" in falado[0], f"voltou a contar em minuto puro: {falado[0]}"


# ---------------------------------------------------------------------------
# D2: fechar exige PROVA, nao lista vazia
# ---------------------------------------------------------------------------


def test_faxina_de_alerta_nao_anuncia_que_voltou(falado):
    """O caso literal de 10h35: 102 alertas resolvidos na mao, nada consertado.

    Mata a mutacao: fechar so porque o grupo sumiu da lista de alertas abertos.
    """
    _incidente("envios", desde=AGORA - timedelta(minutes=30))
    db = _DbFalso(scalar=None)  # nenhum envio depois do ultimo erro = sem prova

    fechou = iniciativas._fechar(db, "envios", AGORA)

    assert fechou is False
    assert falado == [], f"anunciou conserto que nao aconteceu: {falado}"
    assert "envios" in iniciativas._incidentes, "desistiu do incidente cedo demais"


def test_envio_que_deu_certo_depois_do_erro_fecha_o_incidente(falado, monkeypatch):
    """A outra metade: com prova, o fechamento SAI (a promessa de avisar vale)."""
    _incidente("envios", desde=AGORA - timedelta(minutes=30))
    monkeypatch.setattr(iniciativas, "_movimento_desde", lambda *_a: (12, 0))
    monkeypatch.setattr(iniciativas, "_linha_fila_atrasada", lambda *_a: "")
    db = _DbFalso(scalar="uma-mensagem-que-saiu")

    fechou = iniciativas._fechar(db, "envios", AGORA)

    assert fechou is True
    assert falado and "pararam" in falado[0]
    assert "envios" not in iniciativas._incidentes


def test_sem_prova_por_uma_hora_o_incidente_e_ARQUIVADO_com_outro_texto(falado):
    """Incidente sem conserto comprovado nao "acabou": foi arquivado.

    E a frase tem que dizer isso. Mata a mutacao: reaproveitar o texto de
    fechamento ("voltou", "pararam") pro caminho sem prova.
    """
    inc = _incidente("envios", desde=AGORA - timedelta(hours=3))
    inc.sem_sintoma_desde = AGORA - timedelta(
        minutes=iniciativas.INCIDENTE_ESPERA_PROVA_MIN + 1
    )
    db = _DbFalso(scalar=None)

    iniciativas._fechar(db, "envios", AGORA)

    assert falado, "arquivou calado: ele foi avisado da quebra e nunca soube do fim"
    texto = falado[0]
    assert "Parei de acompanhar" in texto
    assert "pararam" not in texto and "voltou a funcionar" not in texto.replace(
        "não posso dizer que voltou a funcionar", ""
    )
    assert "3h" in texto, f"a duracao sumiu do arquivamento: {texto}"
    assert "envios" not in iniciativas._incidentes, "a chave do grupo ficou presa"


def test_arquivado_no_ledger_nao_ressuscita_no_restart():
    """`_reidratar` precisa tratar 'arquivado' como fim, senao o restart repete tudo."""
    db = _DbFalso(
        execute=[
            ("envios", AGORA - timedelta(hours=2), {"fase": "abertura"}),
            ("envios", AGORA - timedelta(hours=1), {"fase": "arquivado"}),
        ]
    )
    iniciativas._reidratado = False
    try:
        iniciativas._reidratar(db)
    finally:
        iniciativas._reidratado = False

    assert "envios" not in iniciativas._incidentes, (
        "incidente arquivado voltou vivo do ledger: no proximo restart ele "
        "ouviria a novela inteira de novo"
    )


# ---------------------------------------------------------------------------
# D5: fila atrasada que nunca vai sair nao e atraso
# ---------------------------------------------------------------------------


def test_call_com_envios_pausados_sai_da_conta_da_fila():
    """Mata a mutacao: voltar a contar pendente de call pausada.

    12 das 16 tentativas pendentes do print eram de 3 calls com
    `envios_pausados_em` preenchido (uma desde 30/07). Envio pausado nao sai
    enquanto ninguem retomar: contar como atraso e alarme falso permanente, e
    alarme falso permanente ensina o dono a ignorar o alarme.
    """
    db = _DbFalso(execute=[])

    total, nomes = iniciativas._presas(db, AGORA)

    assert (total, nomes) == (0, [])
    sql = " ".join(db.sqls)
    assert "envios_pausados_em IS NULL" in sql
    assert "estado NOT IN" in sql, "call realizada/cancelada voltou a contar fila"


def test_fila_atrasada_diz_de_quem_e():
    """Numero sem dono nao vira acao. `_de_quem` e quem transforma em acao."""
    assert iniciativas._de_quem([]) == ""
    assert iniciativas._de_quem(["Bruna"]) == " (Bruna)"
    assert iniciativas._de_quem(["Bruna", "Adriane", "Wanderson"]) == (
        " (Bruna, Adriane, Wanderson)"
    )
    assert iniciativas._de_quem(["a", "b", "c", "d", "e"]) == " (a, b, c e mais 2)"


def test_linha_da_fila_some_quando_nao_tem_atraso_de_verdade(monkeypatch):
    """"Saiu tudo" so pode ser dito quando saiu tudo mesmo."""
    monkeypatch.setattr(iniciativas, "_presas", lambda *_a: (0, []))
    assert iniciativas._linha_fila_atrasada(_DbFalso(), AGORA) == ""

    monkeypatch.setattr(iniciativas, "_presas", lambda *_a: (2, ["Bruna"]))
    linha = iniciativas._linha_fila_atrasada(_DbFalso(), AGORA)
    assert "2 mensagens passadas da hora" in linha
    assert "(Bruna)" in linha
