"""Envio dos LEMBRETES NO PRIVADO (passo 8 do _job_dispatcher): portoes um a
um, freio, modo teste sem envio, falhas, vassoura e isolamento do passo.

sqlite em memoria + cliente WhatsApp FALSO (tests/_lembrete_banco.py). Nada
sai da maquina.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy", "pydantic", "fastapi", "httpx")

from app.models.lembrete_privado import LembretePrivado  # noqa: E402
from app.services import rate_limit, whatsapp  # noqa: E402
from app.services.lembrete_privado import alertas, envio, regra, servico  # noqa: E402
from tests._lembrete_banco import (  # noqa: E402
    AGORA,
    CALL_TERCA_15H,
    NUMERO_LEAD,
    UTC,
    ClienteFalso,
    montar,
)


@pytest.fixture
def cen(monkeypatch):
    return montar(monkeypatch)


def _brt(dia: int, hora: int, minuto: int = 0) -> datetime:
    """Horario de Brasilia em outubro/2026, devolvido em UTC."""
    return datetime(2026, 10, dia, tzinfo=UTC) + timedelta(hours=hora + 3, minutes=minuto)


# ---------------------------------------------------------------------------
# caminho feliz
# ---------------------------------------------------------------------------

def test_vespera_sai_no_privado_com_digitando_e_fica_gravada(cen):
    call_id = cen.criar_call()
    antes = cen.lembretes(call_id)
    assert antes["vespera"].estado == "pendente" and antes["dia"].estado == "pendente"
    cliente = ClienteFalso()

    r = cen.ciclo(cliente)

    assert r.enviados == 1 and r.falharam == 0
    assert len(cliente.enviados) == 1
    numero, texto, delay = cliente.enviados[0]
    assert numero == NUMERO_LEAD
    assert 2000 <= delay <= 4000
    assert texto == regra.TEXTO_VESPERA.format(nome="Maria Souza", hora="15h")
    depois = cen.lembretes(call_id)
    v = depois["vespera"]
    assert v.estado == "enviado" and v.wa_message_id and v.texto_enviado == texto
    assert v.tentativas == 1 and v.enviado_em is not None and v.mensagem_id is not None
    assert depois["dia"].estado == "pendente"  # o do dia e amanha
    (msg,) = cen.mensagens()
    assert msg.canal == "individual" and msg.direcao == "outbound" and msg.origem == "sistema"
    assert msg.payload_bruto["tipo"] == "lembrete_privado"
    assert msg.payload_bruto["tipo_lembrete"] == "vespera"

    # ciclo seguinte nao repete
    assert cen.ciclo(cliente).enviados == 0
    assert len(cliente.enviados) == 1


def test_numero_sem_55_sai_normalizado(cen):
    call_id = cen.criar_call(numero="11987654321")
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    assert cliente.enviados[0][0] == "5511987654321"
    assert cen.lembretes(call_id)["vespera"].estado == "enviado"


def test_dia_sai_no_dia_da_call_com_o_texto_do_dia(cen):
    call_id = cen.criar_call()
    cen.mudar(call_id, "vespera", estado="cancelado", motivo="teste")
    cen.ir(_brt(27, 8))
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    assert cliente.enviados[0][1] == regra.TEXTO_DIA.format(nome="Maria Souza", hora="15h")
    assert cen.lembretes(call_id)["dia"].estado == "enviado"


# ---------------------------------------------------------------------------
# portao 1: chave e freio
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("valor", ["false", "", "0"])
def test_desligado_nao_faz_nada(cen, monkeypatch, valor):
    call_id = cen.criar_call()
    monkeypatch.setenv("LEMBRETE_PRIVADO_ATIVO", valor)
    cliente = ClienteFalso()
    r = cen.ciclo(cliente)
    assert r.desligado is True and cliente.enviados == []
    assert cen.lembretes(call_id)["vespera"].estado == "pendente"


def test_freio_ligado_para_todos_os_privados(cen):
    call_id = cen.criar_call()
    with cen.db() as db:
        servico.ligar_freio(db, "teste", AGORA)
        db.commit()
    cliente = ClienteFalso()
    r = cen.ciclo(cliente)
    assert r.freado is True and cliente.enviados == []
    assert cen.lembretes(call_id)["vespera"].estado == "pendente"


# ---------------------------------------------------------------------------
# modo teste: SENTINELA (zero chamadas ao WhatsApp)
# ---------------------------------------------------------------------------

def test_modo_teste_simula_sem_chamar_o_whatsapp(cen, monkeypatch):
    monkeypatch.delenv("LEMBRETE_PRIVADO_MODO_TESTE", raising=False)  # padrao = teste
    chamadas = []

    def _proibido(*_a, **_k):
        chamadas.append("send_text")
        raise AssertionError("send_text no modo teste")

    monkeypatch.setattr(whatsapp.EvolutionClient, "send_text", _proibido)
    call_id = cen.criar_call()
    status = ClienteFalso().get_instance_state()

    r = cen.ciclo(None, status=status)  # cliente de verdade (armadilhado)

    assert chamadas == [] and r.simulados == 1 and r.enviados == 0
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "simulado" and v.enviado_em is not None
    assert v.texto_enviado.startswith("Olá, Maria Souza!")
    assert cen.mensagens() == []
    with cen.db() as db:
        assert servico.enviados_hoje(db, AGORA) == 0  # simulado nao conta no teto


def test_numero_da_lista_de_teste_sai_de_verdade_no_modo_teste(cen, monkeypatch, tmp_path):
    arquivo = tmp_path / "numeros_teste.json"
    arquivo.write_text(json.dumps({"numeros": ["(11) 98765-4321"]}), encoding="utf-8")
    monkeypatch.setenv("LEMBRETE_PRIVADO_MODO_TESTE", "true")
    monkeypatch.setenv("LEMBRETE_PRIVADO_NUMEROS_TESTE_ARQUIVO", str(arquivo))
    liberado = cen.criar_call()
    outro = cen.criar_call(numero="5521999998888", nome="Joana")
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    envio.limpar_memoria()
    cen.ir(AGORA + timedelta(minutes=2))
    cen.ciclo(cliente)
    assert [e[0] for e in cliente.enviados] == [NUMERO_LEAD]
    assert cen.lembretes(liberado)["vespera"].estado == "enviado"
    assert cen.lembretes(outro)["vespera"].estado == "simulado"


# ---------------------------------------------------------------------------
# portao 2: estado da call e pausa
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("estado,motivo", [
    ("cancelada", "a call foi cancelada"),
    ("call_realizada", "a call foi marcada como realizada"),
    ("no_show", "a call virou no-show"),
])
def test_call_fora_do_pre_call_cancela(cen, estado, motivo):
    call_id = cen.criar_call(estado=estado)
    cliente = ClienteFalso()
    r = cen.ciclo(cliente)
    assert cliente.enviados == [] and r.cancelados == 1
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "cancelado" and v.motivo == motivo


def test_envios_pausados_espera_com_motivo(cen):
    call_id = cen.criar_call()
    cen.mudar_call(call_id, envios_pausados_em=AGORA)
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    v = cen.lembretes(call_id)["vespera"]
    assert cliente.enviados == [] and v.estado == "pendente" and v.motivo == envio.M_PAUSADA
    cen.mudar_call(call_id, envios_pausados_em=None)
    cen.ciclo(cliente)
    assert cen.lembretes(call_id)["vespera"].estado == "enviado"


# ---------------------------------------------------------------------------
# portao 3: lead dentro do grupo
# ---------------------------------------------------------------------------

def test_sem_entrada_espera_e_sai_quando_o_lead_entra(cen):
    call_id = cen.criar_call(entrou=False)
    cliente = ClienteFalso()
    r = cen.ciclo(cliente)
    assert r.aguardando == 1 and cliente.enviados == []
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "aguardando_entrada" and v.motivo == envio.M_AGUARDANDO
    # o lead entra
    from app.models.grupo_whatsapp import GrupoWhatsapp
    from sqlalchemy import select

    with cen.db() as db:
        g = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call_id))
        g.entrou_em = AGORA
        db.commit()
    cen.ir(AGORA + timedelta(minutes=1))
    cen.ciclo(cliente)
    assert cen.lembretes(call_id)["vespera"].estado == "enviado"


def test_sem_grupo_conta_como_fora(cen):
    call_id = cen.criar_call(grupo=False)
    cen.ciclo(ClienteFalso())
    assert cen.lembretes(call_id)["vespera"].estado == "aguardando_entrada"


def test_dia_sem_entrada_ate_30min_antes_pula_e_alerta(cen):
    call_id = cen.criar_call(entrou=False)
    cen.mudar(call_id, "vespera", estado="cancelado", motivo="teste")
    cen.ir(CALL_TERCA_15H - timedelta(minutes=30))
    cliente = ClienteFalso()
    r = cen.ciclo(cliente)
    assert r.pulados == 1 and cliente.enviados == []
    d = cen.lembretes(call_id)["dia"]
    assert d.estado == "pulado" and d.motivo == envio.M_SEM_ENTRADA_DIA
    (alerta,) = cen.alertas()
    assert alerta.tipo == "outro" and alerta.call_id == call_id
    assert alerta.payload["fonte"] == "lembrete_privado"
    assert alerta.payload["evento"] == "lead_fora_do_grupo"
    assert ":" not in alerta.payload["motivo"] and "15h" in alerta.payload["motivo"]
    assert cen.notificados == [alerta.id]


def test_vespera_sem_entrada_depois_das_20h_pula_sem_alerta(cen):
    call_id = cen.criar_call(entrou=False)
    cen.ciclo(ClienteFalso())
    cen.ir(_brt(26, 20, 1))
    cen.ciclo(ClienteFalso())
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "pulado" and v.motivo == envio.M_SEM_ENTRADA_VESPERA
    assert cen.alertas() == []


# ---------------------------------------------------------------------------
# portao 4: chip, cota e janela (espera sem gravar)
# ---------------------------------------------------------------------------

def test_chip_offline_espera_sem_gravar(cen):
    call_id = cen.criar_call()
    cliente = ClienteFalso(conectado=False)
    r = cen.ciclo(cliente)
    assert r.chip_offline is True and cliente.enviados == []
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "pendente" and v.tentativas == 0


def test_cota_do_chip_cheia_cede_o_ciclo(cen, monkeypatch):
    call_id = cen.criar_call()
    monkeypatch.setenv("CHIP_MAX_MSG_POR_MIN", "1")
    rate_limit.registrar_envio()
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    assert cliente.enviados == [] and cen.lembretes(call_id)["vespera"].estado == "pendente"


def test_fora_da_janela_espera_e_o_atraso_pula_depois(cen):
    """Ordem dos portoes: as 21h45 a janela segura (nada grava); as 7h do dia
    seguinte a janela abre e o prazo da vespera (20h) ja passou: pulado."""
    call_id = cen.criar_call()
    cen.ir(_brt(26, 21, 45))
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "pendente" and cliente.enviados == []
    cen.ir(_brt(27, 7, 0))
    cen.ciclo(cliente)
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "pulado" and v.motivo == envio.M_ATRASOU
    assert cliente.enviados == []


# ---------------------------------------------------------------------------
# portao 5: atraso tolerado
# ---------------------------------------------------------------------------

def test_vespera_atrasada_depois_das_20h_pula(cen):
    call_id = cen.criar_call()
    cen.ir(_brt(26, 20, 30))
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "pulado" and v.motivo == envio.M_ATRASOU and cliente.enviados == []


def test_dia_atrasado_depois_de_call_menos_1h_pula(cen):
    call_id = cen.criar_call()
    cen.mudar(call_id, "vespera", estado="cancelado", motivo="teste")
    cen.ir(CALL_TERCA_15H - timedelta(minutes=59))
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    d = cen.lembretes(call_id)["dia"]
    assert d.estado == "pulado" and d.motivo == envio.M_ATRASOU and cliente.enviados == []


def test_dia_atrasado_sai_ate_o_meio_dia(cen):
    """Call 15h: call - 1h seria 14h, mas o texto abre com "Bom dia". Atrasado
    (chip fora de manha, por exemplo), ainda sai as 12h em ponto."""
    call_id = cen.criar_call()
    cen.mudar(call_id, "vespera", estado="cancelado", motivo="teste")
    cen.ir(_brt(27, 12, 0))
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    assert cliente.enviados[0][1] == regra.TEXTO_DIA.format(nome="Maria Souza", hora="15h")
    assert cen.lembretes(call_id)["dia"].estado == "enviado"


def test_dia_atrasado_depois_do_meio_dia_pula_mesmo_longe_da_call(cen):
    call_id = cen.criar_call()
    cen.mudar(call_id, "vespera", estado="cancelado", motivo="teste")
    cen.ir(_brt(27, 12, 1))
    cliente = ClienteFalso()
    r = cen.ciclo(cliente)
    d = cen.lembretes(call_id)["dia"]
    assert r.pulados == 1 and cliente.enviados == []
    assert d.estado == "pulado" and d.motivo == envio.M_ATRASOU
    assert ":" not in d.motivo and "—" not in d.motivo


def test_dia_com_call_as_12h30_vale_call_menos_1h(cen):
    """Call 12h30: call - 1h (11h30) vem antes do meio dia e manda."""
    call_id = cen.criar_call(data_hora=_brt(27, 12, 30))
    cen.mudar(call_id, "vespera", estado="cancelado", motivo="teste")
    cen.ir(_brt(27, 11, 31))
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    d = cen.lembretes(call_id)["dia"]
    assert d.estado == "pulado" and d.motivo == envio.M_ATRASOU and cliente.enviados == []


# ---------------------------------------------------------------------------
# portao 6: teto do dia, um por ciclo e pausa entre privados
# ---------------------------------------------------------------------------

def test_teto_do_dia_segura(cen, monkeypatch):
    monkeypatch.setenv("LEMBRETE_PRIVADO_TETO_DIA", "1")
    primeira = cen.criar_call()
    segunda = cen.criar_call(numero="5521999998888", nome="Joana")
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    envio.limpar_memoria()
    cen.ir(AGORA + timedelta(minutes=5))
    cen.ciclo(cliente)
    assert len(cliente.enviados) == 1
    estados = {cen.lembretes(primeira)["vespera"].estado, cen.lembretes(segunda)["vespera"].estado}
    assert estados == {"enviado", "pendente"}
    parada = [
        l for l in (cen.lembretes(primeira)["vespera"], cen.lembretes(segunda)["vespera"])
        if l.estado == "pendente"
    ][0]
    assert parada.motivo == envio.M_TETO


def test_um_privado_por_ciclo_e_pausa_entre_eles(cen):
    cen.criar_call()
    cen.criar_call(numero="5521999998888", nome="Joana")
    cliente = ClienteFalso()
    assert cen.ciclo(cliente).enviados == 1
    # ciclo seguinte (30 s depois): a pausa de 20 a 60 s em memoria segura
    cen.ir(AGORA + timedelta(seconds=30))
    r = cen.ciclo(cliente)
    assert len(cliente.enviados) == 1
    # processo reiniciou (memoria zerada): o banco ainda segura 20 s
    envio.limpar_memoria()
    cen.ir(AGORA + timedelta(seconds=10))
    cen.ciclo(cliente)
    assert len(cliente.enviados) == 1
    # passou a pausa
    cen.ir(AGORA + timedelta(seconds=61))
    cen.ciclo(cliente)
    assert len(cliente.enviados) == 2
    assert r.enviados == 0


# ---------------------------------------------------------------------------
# portao 7: numero
# ---------------------------------------------------------------------------

def test_numero_invalido_falha_e_alerta(cen):
    call_id = cen.criar_call(numero="0000000000")
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "falhou" and v.motivo == envio.M_NUMERO_INVALIDO and cliente.enviados == []
    (alerta,) = cen.alertas()
    assert alerta.tipo == "falha_envio_lembrete" and ":" not in alerta.payload["motivo"]


# ---------------------------------------------------------------------------
# portao 8: falhas e FREIO
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("erro", [
    "HTTP 403: Forbidden",
    "rate limit (429) — chip em risco",
    "HTTP 401: Unauthorized",
    "HTTP 404: instance not found",
    "HTTP 400: {\"error\":\"rate-overlimit\"}",
    "HTTP 500: blocked by WhatsApp",
])
def test_erro_com_cara_de_restricao_liga_o_freio(cen, erro):
    call_id = cen.criar_call()
    outra = cen.criar_call(numero="5521999998888", nome="Joana")
    cliente = ClienteFalso(respostas=[erro])
    r = cen.ciclo(cliente)
    assert r.falharam == 1
    freio = cen.freio()
    assert freio.ligado is True and freio.desde is not None and ":" not in freio.motivo
    falhou = [l for l in (cen.lembretes(call_id)["vespera"], cen.lembretes(outra)["vespera"])
              if l.estado == "falhou"]
    assert len(falhou) == 1 and envio.M_FREIO in falhou[0].motivo
    (alerta,) = cen.alertas()
    assert alerta.payload["evento"] == "freio_ligado" and ":" not in alerta.payload["motivo"]
    # nada mais sai ate soltar a mao
    envio.limpar_memoria()
    cen.ir(AGORA + timedelta(minutes=5))
    assert cen.ciclo(cliente).freado is True
    assert len(cliente.enviados) == 1
    with cen.db() as db:
        servico.soltar_freio(db, AGORA + timedelta(minutes=6))
    cen.ir(AGORA + timedelta(minutes=7))
    assert cen.ciclo(cliente).enviados == 1
    assert cen.freio().ligado is False and cen.freio().solto_em is not None


@pytest.mark.parametrize("erro", [
    'HTTP 400: {"exists":false,"number":"5511900403999"}',  # numero sintetico com 403
    'HTTP 422: {"message":"5511900429000 sem WhatsApp"}',  # numero sintetico com 429
])
def test_numero_ecoado_no_erro_de_validacao_nao_liga_o_freio(cen, erro):
    """403 e 429 contam pelo codigo HTTP, nao como pedaco do texto do erro."""
    from app.services.lembrete_privado import alertas

    assert alertas.eh_restricao(erro) is False
    call_id = cen.criar_call()
    cen.ciclo(ClienteFalso(respostas=[erro]))
    assert cen.freio() is None or cen.freio().ligado is False
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "pendente" and envio.M_VAI_TENTAR in v.motivo


def test_erro_de_validacao_tenta_de_novo_e_desiste_na_terceira(cen):
    call_id = cen.criar_call()
    cliente = ClienteFalso(respostas=["HTTP 400: Bad Request"] * 3)
    cen.ciclo(cliente)
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "pendente" and v.tentativas == 1 and envio.M_VAI_TENTAR in v.motivo
    assert v.previsto_para.replace(tzinfo=UTC) == AGORA + timedelta(minutes=2)
    assert cen.freio() is None or cen.freio().ligado is False
    for minutos in (3, 10):
        cen.ir(AGORA + timedelta(minutes=minutos))
        cen.ciclo(cliente)
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "falhou" and v.tentativas == 3
    assert len(cliente.enviados) == 3
    (alerta,) = cen.alertas()
    assert alerta.tipo == "falha_envio_lembrete"


@pytest.mark.parametrize("erro", [
    "timeout (20.0s)",
    "erro de rede: Server disconnected without sending a response.",
    "HTTP 502: Bad Gateway",
    "resposta nao e JSON",
])
def test_erro_ambiguo_nunca_repete(cen, erro):
    call_id = cen.criar_call()
    cliente = ClienteFalso(respostas=[erro])
    cen.ciclo(cliente)
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "falhou" and v.tentativas == 1
    assert "pode ter saído" in v.motivo and ":" not in v.motivo
    cen.ir(AGORA + timedelta(minutes=10))
    envio.limpar_memoria()
    cen.ciclo(cliente)
    assert len(cliente.enviados) == 1


def test_chip_caiu_na_hora_tenta_de_novo(cen):
    call_id = cen.criar_call()
    cliente = ClienteFalso(respostas=[whatsapp.ERRO_CHIP_SEM_CONEXAO])
    cen.ciclo(cliente)
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "pendente" and v.tentativas == 1
    cen.ir(AGORA + timedelta(minutes=3))
    cen.ciclo(cliente)
    assert cen.lembretes(call_id)["vespera"].estado == "enviado"


def test_vassoura_vira_falhou_o_enviando_preso(cen):
    call_id = cen.criar_call()
    cen.mudar(call_id, "vespera", estado="enviando", tentativas=1,
              atualizado_em=AGORA - timedelta(minutes=16))
    cliente = ClienteFalso()
    r = cen.ciclo(cliente)
    assert r.vassoura == 1 and cliente.enviados == []
    v = cen.lembretes(call_id)["vespera"]
    assert v.estado == "falhou" and v.motivo == alertas.ERRO_SEM_CONFIRMACAO
    (alerta,) = cen.alertas()
    assert alerta.tipo == "falha_envio_lembrete"


def test_enviando_recente_nao_e_varrido_nem_reenviado(cen):
    call_id = cen.criar_call()
    cen.mudar(call_id, "vespera", estado="enviando", tentativas=1, atualizado_em=AGORA)
    cliente = ClienteFalso()
    cen.ciclo(cliente)
    assert cliente.enviados == [] and cen.lembretes(call_id)["vespera"].estado == "enviando"


# ---------------------------------------------------------------------------
# o passo nunca derruba o ciclo
# ---------------------------------------------------------------------------

def test_excecao_no_meio_vira_alerta_e_nao_levanta(cen, monkeypatch):
    cen.criar_call()
    avisos = []
    monkeypatch.setattr(alertas, "registrar_falha_do_passo", lambda e: avisos.append(str(e)))

    def _quebra(*_a, **_k):
        raise RuntimeError("banco sumiu")

    monkeypatch.setattr(envio, "_processar_um", _quebra)
    r = cen.ciclo(ClienteFalso())
    assert r.detalhes == [{"erro_geral": "banco sumiu"}] and avisos == ["banco sumiu"]


def test_job_dispatcher_isola_o_passo_dos_lembretes(monkeypatch):
    from app import main

    ordem: list[str] = []
    for nome in (
        "verificar_entradas_pendentes", "processar_ciclo", "processar_ciclo_avulsas",
        "processar_ciclo_livres", "processar_loop_remarcacao", "processar_ciclo_remarcacao",
        "processar_ciclo_lembretes", "renotificar_pendentes", "recuperar_criacoes_presas",
        "limpar_se_devido",
    ):
        monkeypatch.setattr(main, nome, lambda *a, _n=nome, **k: ordem.append(_n))

    def _explode(**_k):
        ordem.append("lembrete_privado")
        raise RuntimeError("quebrou")

    monkeypatch.setattr(envio, "processar_ciclo_lembrete_privado", _explode)
    avisos = []
    monkeypatch.setattr(alertas, "registrar_falha_do_passo", lambda e: avisos.append(str(e)))
    main._job_dispatcher()  # nao levanta
    assert ordem[-1] == "lembrete_privado"
    assert avisos == ["quebrou"]


def test_alerta_de_passo_quebrado_no_maximo_um_por_hora(monkeypatch):
    criados = []

    class _Sessao:
        def add(self, obj):
            criados.append(obj)

        def commit(self):
            pass

        def close(self):
            pass

    alertas.limpar_memoria()
    monkeypatch.setattr(alertas, "SessionLocal", _Sessao)
    monkeypatch.setattr(alertas, "notificar", lambda *_a: None)
    for _ in range(5):
        alertas.registrar_falha_do_passo(RuntimeError("x"))
    assert len(criados) == 1 and ":" not in criados[0].payload["motivo"]
    alertas.limpar_memoria()


# ---------------------------------------------------------------------------
# sentinela no _job_dispatcher de verdade
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ativo,modo_teste,deve_enviar", [
    ("false", "false", False),   # kill switch desligado
    ("", "false", False),        # ativo ausente = desligado
    ("true", "true", False),     # modo teste: simula
    ("true", "", False),         # modo teste e o padrao
    ("true", "false", True),     # controle positivo: a armadilha pega
])
def test_chaves_decidem_o_envio_no_job_dispatcher(monkeypatch, ativo, modo_teste, deve_enviar):
    from app import database, main

    cen = montar(monkeypatch)
    call_id = cen.criar_call()
    monkeypatch.setenv("LEMBRETE_PRIVADO_ATIVO", ativo)
    monkeypatch.setenv("LEMBRETE_PRIVADO_MODO_TESTE", modo_teste)
    monkeypatch.setenv("ANTINOSHOW_ATIVO", "false")
    chamadas: list[str] = []

    def _armado(*_a, **_k):
        chamadas.append("send_text")
        raise AssertionError("send_text chamado")

    monkeypatch.setattr(whatsapp.EvolutionClient, "send_text", _armado)
    monkeypatch.setattr(
        whatsapp.EvolutionClient, "get_instance_state",
        lambda self: ClienteFalso().get_instance_state(),
    )
    for nome in (
        "verificar_entradas_pendentes", "processar_ciclo", "processar_ciclo_avulsas",
        "processar_ciclo_livres", "processar_loop_remarcacao", "processar_ciclo_remarcacao",
        "processar_ciclo_lembretes", "renotificar_pendentes", "recuperar_criacoes_presas",
        "limpar_se_devido",
    ):
        monkeypatch.setattr(main, nome, lambda *a, **k: None)
    from app.services import chip_monitor
    monkeypatch.setattr(chip_monitor, "registrar_ciclo", lambda *a, **k: None)
    monkeypatch.setattr(alertas, "registrar_falha_do_passo", lambda e: None)

    vinculo_original = database.SessionLocal.kw.get("bind")
    database.SessionLocal.configure(bind=cen.engine)
    try:
        main._job_dispatcher()
    finally:
        database.SessionLocal.configure(bind=vinculo_original)

    estado = cen.lembretes(call_id)["vespera"].estado
    if deve_enviar:
        assert chamadas == ["send_text"]
    else:
        assert chamadas == []
        assert estado in ("pendente", "simulado")


def test_motivos_e_textos_sem_dois_pontos_nem_travessao():
    textos = [
        v for mod in (envio, regra, servico, alertas)
        for k, v in vars(mod).items()
        if k.isupper() and isinstance(v, str) and k not in vars(whatsapp)  # so os da feature
    ]
    assert textos
    for t in textos:
        assert ":" not in t and "—" not in t and "–" not in t, t


def test_lembrete_unico_por_call_e_tipo(cen):
    from sqlalchemy.exc import IntegrityError

    call_id = cen.criar_call()
    with cen.db() as db:
        db.add(LembretePrivado(
            id=uuid.uuid4(), call_id=call_id, tipo="dia", previsto_para=AGORA, estado="pendente",
        ))
        with pytest.raises(IntegrityError):
            db.commit()
