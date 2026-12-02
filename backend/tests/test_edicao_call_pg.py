"""Edicao de call no POSTGRES DESCARTAVEL (16/11/2026).

Cobre o que o gestor reclamou e o que a inspecao achou: remarcar tem que
levar as mensagens junto (horario E texto), pausa esquecida, mensagem que o
robo cortou pela data antiga, link sem "https://", fila real x selecao, e a
trava de 10 min que impedia corrigir o link em cima da hora.

So roda com NOUS_PG_TESTE_URL (mesmo padrao de test_lembrete_privado_pg.py:
Postgres vazio de teste, NUNCA producao). Evolution sempre falsa.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from tests import test_lembrete_privado_pg as base
from tests.test_lembrete_privado_pg import api, engine  # noqa: F401  (fixtures)

from alembic import command  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

UTC = timezone.utc
pytestmark = base.pytestmark


@pytest.fixture(scope="module", autouse=True)
def _schema(engine):  # noqa: F811
    """Sobe o schema ate o head se o banco de teste estiver vazio."""
    mp = pytest.MonkeyPatch()
    try:
        command.upgrade(base._cfg(mp), "head")
    finally:
        mp.undo()
    yield
    # Banco DESCARTAVEL (o arquivo nem roda sem NOUS_PG_TESTE_URL): limpa o que
    # este modulo criou, senao os testes vizinhos que contam calls quebram.
    # Trava extra: so apaga se o banco se chama "...teste...". Variavel
    # apontada errado (dev com dados copiados, producao) nunca vira TRUNCATE.
    if "teste" not in (engine.url.database or ""):
        return
    with engine.begin() as c:
        c.execute(text("TRUNCATE lead, call CASCADE"))


def _criar(client, fabrica, *, dias=5, hora=15, link="https://meet.google.com/abc-defg-hij"):
    from app.models.macro_catalogo import MacroCatalogo

    closer_id = base._catalogo(fabrica)
    with fabrica() as db:
        m3 = db.scalar(select(MacroCatalogo).where(
            MacroCatalogo.funil == "outbound", MacroCatalogo.ativo.is_(True),
            MacroCatalogo.posicao == 3,
        ))
        m3.template = "Oi {nome_lead}, sua call e dia {data_call} as {hora_call}"
        db.commit()
    data_call = base._br(datetime.now(UTC) + timedelta(days=dias), hora)
    numero = "55119" + str(uuid.uuid4().int)[:8]
    r = client.post("/api/calls", json={
        "lead": {"nome": "Maria Souza", "numero_whatsapp": numero},
        "closer_id": closer_id, "data_hora": data_call.isoformat(), "funil": "outbound",
        "contexto": "faturamento 80 mil", "link_call": link,
        "grupo_existente_link": "https://chat.whatsapp.com/ABCDEFGHIJ1234",
    })
    assert r.status_code == 201, r.text
    # a fila nasce na criacao do grupo, que aqui e falsa: gera na mao
    g = client.post(f"/api/calls/{r.json()['id']}/gerar-macros")
    assert g.status_code == 200, g.text
    return client.get(f"/api/calls/{r.json()['id']}").json(), data_call


def _fila(client, call_id):
    return client.get(f"/api/calls/{call_id}/macros-agendadas").json()


def _selecao_como_a_tela(client, call_id):
    """Payload de macros igual ao que a tela nova manda: horario da FILA."""
    call = client.get(f"/api/calls/{call_id}").json()
    pend = {m["macro_catalogo_id"]: m["previsto_para"] for m in _fila(client, call_id)
            if m["estado"] == "pendente"}
    return [
        {
            "macro_catalogo_id": s["macro_catalogo_id"],
            "previsto_para": pend.get(s["macro_catalogo_id"], s["previsto_para_estimado"]),
            "ja_enviada_manual": s["ja_enviada_manual"], "ancora": "relativa",
        }
        for s in call["macros_selecionadas"]
    ]


def _editar(client, call_id, corpo, **extra):
    previa = client.post(f"/api/calls/{call_id}/edicao/preview", json=corpo)
    assert previa.status_code == 200, previa.text
    plano = previa.json()
    r = client.patch(f"/api/calls/{call_id}", json={
        **corpo, "plano_token": plano["plano_token"],
        "avisos_confirmados": [a["codigo"] for a in plano["avisos"] if a["exige_confirmacao"]],
        **extra,
    })
    return plano, r


def test_link_sem_https_e_completado_no_cadastro_e_na_edicao(api):  # noqa: F811
    client, fabrica = api
    call, _ = _criar(client, fabrica, link="meet.google.com/abc-defg-hij")
    assert call["link_call"] == "https://meet.google.com/abc-defg-hij"
    plano, r = _editar(client, call["id"], {"link_call": "zoom.us/j/123"})
    assert r.status_code == 200, r.text
    assert r.json()["call"]["link_call"] == "https://zoom.us/j/123"
    # a macro 6 usa {link_call}: o texto pendente acompanha
    m6 = [m for m in _fila(client, call["id"]) if "zoom.us/j/123" in m["texto_renderizado"]]
    assert len(m6) == 1


def test_remarcar_leva_horario_e_texto_de_todas_as_pendentes(api):  # noqa: F811
    from app.services.regra_cadencia import BR

    client, fabrica = api
    call, data_call = _criar(client, fabrica)
    antes = {m["macro_catalogo_id"]: m for m in _fila(client, call["id"])}
    nova = data_call + timedelta(days=2, hours=-4)  # outro dia, 11h
    plano, r = _editar(client, call["id"], {"data_hora": nova.isoformat()})
    assert r.status_code == 200, r.text
    depois = _fila(client, call["id"])
    assert all(m["estado"] == "pendente" for m in depois)
    for m in depois:
        quando = datetime.fromisoformat(m["previsto_para"])
        assert quando <= nova, m
    com_data = [m for m in depois if "sua call e dia" in m["texto_renderizado"]]
    assert len(com_data) == 1
    local = nova.astimezone(BR)
    assert local.strftime("%d/%m") in com_data[0]["texto_renderizado"]
    assert "11h" in com_data[0]["texto_renderizado"]
    velho = antes[com_data[0]["macro_catalogo_id"]]["texto_renderizado"]
    assert velho != com_data[0]["texto_renderizado"]
    # F5: o que o servidor devolve depois e a data nova
    assert datetime.fromisoformat(client.get(f"/api/calls/{call['id']}").json()["data_hora"]) == nova


def test_call_pausada_avisa_e_so_religa_se_pedir(api):  # noqa: F811
    client, fabrica = api
    call, data_call = _criar(client, fabrica)
    assert client.patch(f"/api/calls/{call['id']}/pausar-envios").status_code == 200
    nova = data_call + timedelta(days=1)
    plano, r = _editar(client, call["id"], {"data_hora": nova.isoformat()})
    assert "envios_pausados" in [a["codigo"] for a in plano["avisos"]]
    assert r.status_code == 200, r.text
    assert r.json()["call"]["envios_pausados_em"] is not None  # nao pediu: continua pausada
    plano, r = _editar(
        client, call["id"], {"data_hora": (nova + timedelta(hours=1)).isoformat()},
        retomar_envios=True,
    )
    assert r.status_code == 200, r.text
    assert r.json()["call"]["envios_pausados_em"] is None


def test_religar_sem_mudar_mais_nada_tambem_salva(api):  # noqa: F811
    client, fabrica = api
    call, _ = _criar(client, fabrica)
    client.patch(f"/api/calls/{call['id']}/pausar-envios")
    plano, r = _editar(client, call["id"], {"contexto": "faturamento 80 mil"}, retomar_envios=True)
    assert plano["tem_efeito"] is False, (plano["campos"], [i["acao"] for i in plano["macros"]])
    assert r.status_code == 200, r.text
    assert r.json()["call"]["envios_pausados_em"] is None


def test_corte_do_robo_volta_na_data_nova_e_cancelamento_manual_nao(api):  # noqa: F811
    from app.models.macro_agendada import MacroAgendada

    client, fabrica = api
    call, data_call = _criar(client, fabrica)
    fila = sorted(_fila(client, call["id"]), key=lambda m: m["previsto_para"])
    do_robo, na_mao = fila[1]["id"], fila[2]["id"]
    with fabrica() as db:
        a = db.get(MacroAgendada, uuid.UUID(do_robo))
        a.estado, a.motivo_descarte = "cancelada", "lead_nao_entrou_grupo_24h"
        b = db.get(MacroAgendada, uuid.UUID(na_mao))
        b.estado, b.motivo_descarte = "cancelada", "cancelada_manualmente_pelo_gestor"
        db.commit()
    marcas = {m["id"]: m["corte_automatico"] for m in _fila(client, call["id"])}
    assert marcas[do_robo] is True and marcas[na_mao] is False

    # sem mudar a data: as duas continuam mortas
    previa = client.post(
        f"/api/calls/{call['id']}/edicao/preview", json={"contexto": "outro contexto"},
    ).json()
    assert sum(1 for i in previa["macros"] if i["acao"] == "encerrada") == 2
    assert not any(i["acao"] == "nova" for i in previa["macros"])

    # mudando a data: so a do robo renasce
    nova = data_call + timedelta(days=3)
    plano, r = _editar(client, call["id"], {"data_hora": nova.isoformat()})
    assert r.status_code == 200, r.text
    acoes = {i["macro_agendada_id"]: i["acao"] for i in plano["macros"]}
    assert acoes[na_mao] == "encerrada"
    assert sum(1 for i in plano["macros"] if i["acao"] == "nova") == 1
    depois = _fila(client, call["id"])
    assert sum(1 for m in depois if m["estado"] == "pendente") == 5
    assert sum(1 for m in depois if m["estado"] == "cancelada") == 2  # historico intacto


def test_fila_reorganizada_nao_trava_trocar_o_link(api):  # noqa: F811
    """O lead entrou e o robo mexeu na fila: a tela manda o horario da fila."""
    from app.models.macro_agendada import MacroAgendada

    client, fabrica = api
    call, _ = _criar(client, fabrica)
    fila = sorted(_fila(client, call["id"]), key=lambda m: m["previsto_para"])
    vencida = datetime.now(UTC) - timedelta(minutes=30, seconds=17)
    with fabrica() as db:
        db.get(MacroAgendada, uuid.UUID(fila[0]["id"])).previsto_para = vencida
        db.commit()
    corpo = {
        "link_call": "meet.google.com/novo-link",
        "macros_selecionadas": _selecao_como_a_tela(client, call["id"]),
    }
    plano, r = _editar(client, call["id"], corpo)
    assert plano["bloqueios"] == [], plano["bloqueios"]
    assert r.status_code == 200, r.text
    acao = {i["macro_agendada_id"]: i["acao"] for i in plano["macros"]}
    assert acao[fila[0]["id"]] == "intocada"


def test_corrigir_link_com_a_call_em_cima_da_hora(api):  # noqa: F811
    client, fabrica = api
    call, _ = _criar(client, fabrica)
    with fabrica() as db:
        db.execute(text("UPDATE call SET data_hora = now() + interval '8 minutes' WHERE id = :i"),
                   {"i": call["id"]})
        db.execute(text("UPDATE macro_agendada SET estado='enviada', enviado_em=now() WHERE call_id = :i"),
                   {"i": call["id"]})
        db.commit()
    plano, r = _editar(client, call["id"], {"link_call": "meet.google.com/certo"})
    assert r.status_code == 200, r.text
    # mudar a DATA pra daqui 5 minutos continua barrado
    perto = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    r = client.post(f"/api/calls/{call['id']}/edicao/preview", json={"data_hora": perto})
    assert r.status_code == 422


def test_texto_editado_a_mao_pede_confirmacao(api):  # noqa: F811
    from app.models.macro_agendada import MacroAgendada

    client, fabrica = api
    call, data_call = _criar(client, fabrica)
    fila = _fila(client, call["id"])
    alvo = next(m for m in fila if "sua call e dia" in m["texto_renderizado"])
    with fabrica() as db:
        db.get(MacroAgendada, uuid.UUID(alvo["id"])).texto_renderizado = "Texto meu, escrito na mao"
        db.commit()
    nova = data_call + timedelta(days=1)
    previa = client.post(
        f"/api/calls/{call['id']}/edicao/preview", json={"data_hora": nova.isoformat()},
    ).json()
    aviso = [a for a in previa["avisos"] if a["codigo"] == "texto_editado_a_mao"]
    assert len(aviso) == 1 and aviso[0]["exige_confirmacao"] is True
    # sem confirmar o aviso, nao salva
    r = client.patch(f"/api/calls/{call['id']}", json={
        "data_hora": nova.isoformat(), "plano_token": previa["plano_token"],
        "avisos_confirmados": [],
    })
    assert r.status_code == 422


@pytest.mark.parametrize("digitado, esperado", [
    ("meet.google.com/abc", "https://meet.google.com/abc"),
    (" https://meet.google.com/x ", "https://meet.google.com/x"),
    ("http://zoom.us/j/1", "http://zoom.us/j/1"),
    ("Entre em https://meet.google.com/abc-defg-hij.", "https://meet.google.com/abc-defg-hij"),
    ("Link: https://zoom.us/j/1?pwd=a#b, senha 123", "https://zoom.us/j/1?pwd=a#b"),
    ("https:/meet.google.com/a", "https://meet.google.com/a"),
    ("https//meet.google.com/a", "https://meet.google.com/a"),
    ("", None),
])
def test_normalizador_de_link_aceita(digitado, esperado):
    from app.schemas.call import CallEdit

    assert CallEdit(link_call=digitado).link_call == esperado


@pytest.mark.parametrize("lixo", ["a combinar", "sem link", "zoom", "-", "te mando depois", "ftp://x.com/a"])
def test_normalizador_de_link_recusa_o_que_nao_e_link(lixo):
    """Completar https:// em texto solto fabricaria um link falso pro lead."""
    from pydantic import ValidationError

    from app.schemas.call import CallEdit

    with pytest.raises(ValidationError):
        CallEdit(link_call=lixo)


def _cortar_tudo(fabrica, call_id, motivo="lead_nao_entrou_grupo_24h"):
    from app.models.macro_agendada import MacroAgendada

    with fabrica() as db:
        for m in db.scalars(select(MacroAgendada).where(MacroAgendada.call_id == uuid.UUID(call_id))):
            m.estado, m.motivo_descarte = "cancelada", motivo
        db.commit()


def _entrar_no_grupo(fabrica, call_id, entrou=True):
    from app.models.grupo_whatsapp import GrupoWhatsapp

    with fabrica() as db:
        g = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == uuid.UUID(call_id)))
        if g is None:
            g = GrupoWhatsapp(
                call_id=uuid.UUID(call_id), group_jid=f"{uuid.uuid4().hex}@g.us",
                nome_grupo="teste", metodo_entrada="add_direto",
            )
            db.add(g)
        g.entrou_em = datetime.now(UTC) if entrou else None
        db.commit()


def test_remarcar_sem_lista_com_tudo_cortado_nao_trava_e_boas_vindas_espera_a_entrada(api):  # noqa: F811
    """Caminho do operador (sem lista de macros), lead ainda fora do grupo."""
    client, fabrica = api
    call, data_call = _criar(client, fabrica, dias=5)
    _cortar_tudo(fabrica, call["id"])
    nova = data_call + timedelta(hours=-3)  # delta que joga a M1 pro passado
    plano, r = _editar(client, call["id"], {"data_hora": nova.isoformat()})
    assert plano["bloqueios"] == [], plano["bloqueios"]
    assert r.status_code == 200, r.text
    m1 = next(i for i in plano["macros"] if i["posicao"] == 1)
    assert m1["acao"] == "nova"
    assert datetime.fromisoformat(m1["horario_depois"]) == nova  # marcador: sai na entrada
    for i in plano["macros"]:
        if i["acao"] == "nova":
            assert datetime.fromisoformat(i["horario_depois"]) <= nova


def test_boas_vindas_cortada_nao_renasce_com_o_lead_ja_no_grupo(api):  # noqa: F811
    client, fabrica = api
    call, data_call = _criar(client, fabrica, dias=5)
    _cortar_tudo(fabrica, call["id"])
    _entrar_no_grupo(fabrica, call["id"])
    nova = data_call + timedelta(days=2)
    plano, r = _editar(client, call["id"], {"data_hora": nova.isoformat()})
    assert r.status_code == 200, r.text
    m1 = next(i for i in plano["macros"] if i["posicao"] == 1)
    assert m1["acao"] == "encerrada" and "boas-vindas" in m1["motivo"]
    fila = _fila(client, call["id"])
    agora = datetime.now(UTC)
    for m in fila:
        if m["estado"] == "pendente":
            assert datetime.fromisoformat(m["previsto_para"]) > agora, m


@pytest.mark.parametrize("motivo", [
    "tempo_insuficiente_apertado_20min", "sem_espaco_antes_do_link_crunch_5min",
    "colado_na_call_crunch_3min", "cortada_pra_caber_normal_66min",
    "obsoleta: call de 2026-11-10 ja tinha passado",
])
def test_motivos_de_corte_do_robo_sao_reconhecidos(motivo):
    from types import SimpleNamespace

    from app.services.call_edicao import corte_automatico

    assert corte_automatico(SimpleNamespace(estado="cancelada", motivo_descarte=motivo))


@pytest.mark.parametrize("motivo, estado", [
    ("cancelada_manualmente_pelo_gestor", "cancelada"), ("removida_na_edicao", "cancelada"),
    ("regerada: substituida por uma macro nova", "cancelada"),
    ("obsoleta: call virou no_show, cadencia de remarcacao assume", "descartada"),
    ("call marcada como realizada antes do envio", "descartada"),
    ("lead_nao_entrou_grupo_24h", "falhou"), (None, "cancelada"),
])
def test_o_que_nunca_renasce(motivo, estado):
    from types import SimpleNamespace

    from app.services.call_edicao import corte_automatico

    assert not corte_automatico(SimpleNamespace(estado=estado, motivo_descarte=motivo))


def test_vencida_com_lead_no_grupo_continua_bloqueando_e_fora_do_grupo_nao(api):  # noqa: F811
    from app.models.macro_agendada import MacroAgendada

    client, fabrica = api
    call, data_call = _criar(client, fabrica, dias=5)
    fila = sorted(_fila(client, call["id"]), key=lambda m: m["previsto_para"])
    alvo = fila[1]
    selecao = _selecao_como_a_tela(client, call["id"])
    with fabrica() as db:  # a fila anda pro passado DEPOIS de a tela ter lido
        db.get(MacroAgendada, uuid.UUID(alvo["id"])).previsto_para = datetime.now(UTC) - timedelta(hours=2)
        db.commit()
    for s in selecao:
        if s["macro_catalogo_id"] == alvo["macro_catalogo_id"]:
            s["previsto_para"] = (datetime.now(UTC) - timedelta(hours=5)).isoformat()
    corpo = {"link_call": "meet.google.com/outro", "macros_selecionadas": selecao}
    # lead fora do grupo: nao bloqueia, a vencida fica onde estava
    previa = client.post(f"/api/calls/{call['id']}/edicao/preview", json=corpo).json()
    assert previa["bloqueios"] == []
    # lead dentro do grupo: bloqueia, como antes (sairia no proximo ciclo)
    _entrar_no_grupo(fabrica, call["id"])
    previa = client.post(f"/api/calls/{call['id']}/edicao/preview", json=corpo).json()
    assert len(previa["bloqueios"]) == 1


def test_pausada_com_atrasada_exige_confirmacao(api):  # noqa: F811
    from app.models.macro_agendada import MacroAgendada

    client, fabrica = api
    call, _ = _criar(client, fabrica, dias=5)
    _entrar_no_grupo(fabrica, call["id"])
    client.patch(f"/api/calls/{call['id']}/pausar-envios")
    fila = sorted(_fila(client, call["id"]), key=lambda m: m["previsto_para"])
    with fabrica() as db:
        db.get(MacroAgendada, uuid.UUID(fila[2]["id"])).previsto_para = datetime.now(UTC) - timedelta(hours=2)
        db.commit()
    previa = client.post(
        f"/api/calls/{call['id']}/edicao/preview", json={"link_call": "meet.google.com/outro"},
    ).json()
    aviso = [a for a in previa["avisos"] if a["codigo"] == "atrasadas_saem_ao_religar"]
    assert len(aviso) == 1 and aviso[0]["exige_confirmacao"] is True


def test_selecao_guarda_o_horario_que_valeu_e_nao_o_pedido(api):  # noqa: F811
    """Vencida mantida: a ancora nao pode virar o horario pedido que o plano ignorou."""
    from app.models.call_macro_selecionada import CallMacroSelecionada
    from app.models.macro_agendada import MacroAgendada

    client, fabrica = api
    call, _ = _criar(client, fabrica, dias=5)
    fila = sorted(_fila(client, call["id"]), key=lambda m: m["previsto_para"])
    alvo = fila[1]
    na_fila = datetime.now(UTC) - timedelta(hours=2)
    selecao = _selecao_como_a_tela(client, call["id"])
    with fabrica() as db:
        db.get(MacroAgendada, uuid.UUID(alvo["id"])).previsto_para = na_fila
        db.commit()
    pedido = datetime.now(UTC) - timedelta(hours=5)
    for s in selecao:
        if s["macro_catalogo_id"] == alvo["macro_catalogo_id"]:
            s["previsto_para"] = pedido.isoformat()
    plano, r = _editar(client, call["id"], {
        "link_call": "meet.google.com/outro", "macros_selecionadas": selecao,
    })
    assert r.status_code == 200, r.text
    with fabrica() as db:
        sel = db.scalar(select(CallMacroSelecionada).where(
            CallMacroSelecionada.call_id == uuid.UUID(call["id"]),
            CallMacroSelecionada.macro_catalogo_id == uuid.UUID(alvo["macro_catalogo_id"]),
        ))
        assert abs((sel.previsto_para_estimado - na_fila).total_seconds()) < 1
        assert abs((sel.previsto_para_estimado - pedido).total_seconds()) > 3600


@pytest.mark.parametrize("ruim", ["user@x.com", "mailto:a@b.com", "https://user@x.com"])
def test_email_nao_vira_link(ruim):
    from pydantic import ValidationError

    from app.schemas.call import CallEdit

    with pytest.raises(ValidationError):
        CallEdit(link_call=ruim)


def test_link_colado_sozinho_nao_perde_o_fim():
    from app.schemas.call import CallEdit

    link = 'https://teams.microsoft.com/l/meetup-join/abc?context={"a":"b"}'
    assert CallEdit(link_call=link).link_call == link
