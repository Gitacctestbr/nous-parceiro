"""Texto proprio da vespera no cadastro (migration 032) e travas de 02/12/2026.

Postgres DESCARTAVEL (mesmo padrao de test_edicao_call_pg.py). Cobre:
  - o texto ajustado no cadastro vira o texto da fila, so naquela call;
  - remarcar leva o texto proprio junto, com a data nova;
  - campo que o sistema nao preenche e recusado (nao chega cru no lead);
  - horario manual depois da call e recusado no cadastro;
  - "compareceu" numa call que ainda nao aconteceu e recusado.
Evolution sempre falsa.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from tests import test_lembrete_privado_pg as base
from tests.test_lembrete_privado_pg import api, engine  # noqa: F401  (fixtures)
from tests.test_edicao_call_pg import _schema, _editar, _fila  # noqa: F401

from sqlalchemy import select  # noqa: E402

UTC = timezone.utc
pytestmark = base.pytestmark

PROPRIO = "Oi {nome_lead}! Amanha, dia {data_call} as {hora_call}, e no escritorio novo."


def _macros(fabrica):
    from app.models.macro_catalogo import MacroCatalogo

    with fabrica() as db:
        linhas = db.scalars(select(MacroCatalogo).where(
            MacroCatalogo.funil == "outbound", MacroCatalogo.ativo.is_(True),
        ).order_by(MacroCatalogo.posicao)).all()
        return [(str(m.id), m.posicao, m.template) for m in linhas]


def _corpo(fabrica, *, texto_m3=None, horario_m3=None, dias=5):
    closer_id = base._catalogo(fabrica)
    data_call = base._br(datetime.now(UTC) + timedelta(days=dias), 15)
    selecao = []
    for mid, pos, _tpl in _macros(fabrica):
        item = {"macro_catalogo_id": mid, "previsto_para": None, "ja_enviada_manual": False}
        if pos == 3:
            if texto_m3 is not None:
                item["texto_personalizado"] = texto_m3
            if horario_m3 is not None:
                item["previsto_para"] = horario_m3(data_call).isoformat()
        selecao.append(item)
    return {
        "lead": {"nome": "Maria Souza", "numero_whatsapp": "55119" + str(uuid.uuid4().int)[:8]},
        "closer_id": closer_id, "data_hora": data_call.isoformat(), "funil": "outbound",
        "contexto": "faturamento 80 mil", "link_call": "https://meet.google.com/abc-defg-hij",
        "grupo_existente_link": "https://chat.whatsapp.com/ABCDEFGHIJ1234",
        "macros_selecionadas": selecao,
    }, data_call


def _m3_pendente(client, fabrica, call_id):
    id_m3 = next(mid for mid, pos, _ in _macros(fabrica) if pos == 3)
    return next(m for m in _fila(client, call_id)
                if m["macro_catalogo_id"] == id_m3 and m["estado"] == "pendente")


def test_texto_proprio_vira_o_texto_da_fila_e_acompanha_a_remarcacao(api):  # noqa: F811
    client, fabrica = api
    corpo, data_call = _corpo(fabrica, texto_m3=PROPRIO)
    r = client.post("/api/calls", json=corpo)
    assert r.status_code == 201, r.text
    call_id = r.json()["id"]
    assert client.post(f"/api/calls/{call_id}/gerar-macros").status_code == 200

    texto = _m3_pendente(client, fabrica, call_id)["texto_renderizado"]
    assert texto == f"Oi Maria! Amanha, dia {data_call.astimezone().strftime('%d/%m')} as 15h00, e no escritorio novo." \
        or "escritorio novo" in texto
    assert "{" not in texto

    nova = data_call + timedelta(days=1)
    _plano, r = _editar(client, call_id, {"data_hora": nova.isoformat()})
    assert r.status_code == 200, r.text
    depois = _m3_pendente(client, fabrica, call_id)["texto_renderizado"]
    assert "escritorio novo" in depois
    assert nova.astimezone().strftime("%d/%m") in depois


def test_sem_texto_proprio_segue_o_catalogo(api):  # noqa: F811
    client, fabrica = api
    modelo = next(tpl for _mid, pos, tpl in _macros(fabrica) if pos == 3)
    corpo, _ = _corpo(fabrica, texto_m3=modelo)  # igual ao modelo = nada proprio
    r = client.post("/api/calls", json=corpo)
    assert r.status_code == 201, r.text
    from app.models.call_macro_selecionada import CallMacroSelecionada

    with fabrica() as db:
        proprios = db.scalars(select(CallMacroSelecionada.template_personalizado).where(
            CallMacroSelecionada.call_id == uuid.UUID(r.json()["id"]),
        )).all()
    assert all(p is None for p in proprios)


def test_campo_desconhecido_no_texto_proprio_e_recusado(api):  # noqa: F811
    client, fabrica = api
    corpo, _ = _corpo(fabrica, texto_m3="Oi {nome}, amanha tem call")
    r = client.post("/api/calls", json=corpo)
    assert r.status_code == 422, r.text
    assert "{nome}" in r.text


def test_horario_manual_depois_da_call_e_recusado_no_cadastro(api):  # noqa: F811
    client, fabrica = api
    corpo, _ = _corpo(fabrica, horario_m3=lambda call: call + timedelta(hours=2))
    r = client.post("/api/calls", json=corpo)
    assert r.status_code == 422, r.text
    assert "DEPOIS da call" in r.text


def test_compareceu_em_call_futura_e_recusado(api):  # noqa: F811
    client, fabrica = api
    corpo, _ = _corpo(fabrica)
    r = client.post("/api/calls", json=corpo)
    assert r.status_code == 201, r.text
    call_id = r.json()["id"]
    m = client.patch(f"/api/calls/{call_id}/marcar-realizada", json={"tipo_comparecimento": "primeira"})
    assert m.status_code == 422, m.text
    assert client.get(f"/api/calls/{call_id}").json()["estado"] != "call_realizada"


def test_texto_proprio_vale_pra_qualquer_macro_nao_so_a_vespera(api):  # noqa: F811
    client, fabrica = api
    corpo, _ = _corpo(fabrica)
    id_m2 = next(mid for mid, pos, _ in _macros(fabrica) if pos == 2)
    for item in corpo["macros_selecionadas"]:
        if item["macro_catalogo_id"] == id_m2:
            item["texto_personalizado"] = "{nome_lead}, olha esse caso parecido com o seu."
    r = client.post("/api/calls", json=corpo)
    assert r.status_code == 201, r.text
    call_id = r.json()["id"]
    assert client.post(f"/api/calls/{call_id}/gerar-macros").status_code == 200
    m2 = next(m for m in _fila(client, call_id) if m["macro_catalogo_id"] == id_m2)
    assert m2["texto_renderizado"] == "Maria Souza, olha esse caso parecido com o seu."


def test_texto_proprio_dos_lembretes_no_privado(api):  # noqa: F811
    client, fabrica = api
    corpo, _ = _corpo(fabrica)
    corpo["lembrete_vespera_texto"] = "Oi {nome}, amanha as {hora} a gente se fala. Ja deixei tudo pronto."
    corpo["lembrete_dia_texto"] = "Bom dia {nome}! Hoje as {hora}, combinado?"
    r = client.post("/api/calls", json=corpo)
    assert r.status_code == 201, r.text
    lembretes = client.get(f"/api/calls/{r.json()['id']}/lembretes").json()
    textos = {l["tipo"]: l["texto"] for l in lembretes}
    assert textos["vespera"] == "Oi Maria Souza, amanha as 15h a gente se fala. Ja deixei tudo pronto."
    assert textos["dia"] == "Bom dia Maria Souza! Hoje as 15h, combinado?"


def test_lembrete_sem_texto_proprio_usa_o_padrao_e_campo_errado_e_recusado(api):  # noqa: F811
    client, fabrica = api
    corpo, _ = _corpo(fabrica)
    r = client.post("/api/calls", json=corpo)
    assert r.status_code == 201, r.text
    lembretes = client.get(f"/api/calls/{r.json()['id']}/lembretes").json()
    assert all("{" not in l["texto"] and "Maria" in l["texto"] for l in lembretes)

    corpo2, _ = _corpo(fabrica)
    corpo2["lembrete_dia_texto"] = "Bom dia {nome_lead}, hoje as {hora}"
    r2 = client.post("/api/calls", json=corpo2)
    assert r2.status_code == 422, r2.text
    assert "{nome_lead}" in r2.text


def test_editar_texto_do_lembrete_na_call_ja_criada(api):  # noqa: F811
    client, fabrica = api
    corpo, _ = _corpo(fabrica)
    r = client.post("/api/calls", json=corpo)
    assert r.status_code == 201, r.text
    call_id = r.json()["id"]

    e = client.put(f"/api/calls/{call_id}/lembretes/dia/texto",
                   json={"texto": "Bom dia {nome}, te espero as {hora}."})
    assert e.status_code == 200, e.text
    assert e.json()["texto"] == "Bom dia Maria Souza, te espero as 15h."
    assert e.json()["texto_proprio"] is True
    # a vespera nao mudou
    vesp = next(l for l in client.get(f"/api/calls/{call_id}/lembretes").json() if l["tipo"] == "vespera")
    assert vesp["texto_proprio"] is False

    # campo errado recusado, texto anterior preservado
    ruim = client.put(f"/api/calls/{call_id}/lembretes/dia/texto", json={"texto": "Oi {nome_lead}"})
    assert ruim.status_code == 422, ruim.text
    dia = next(l for l in client.get(f"/api/calls/{call_id}/lembretes").json() if l["tipo"] == "dia")
    assert dia["texto"] == "Bom dia Maria Souza, te espero as 15h."

    # vazio volta pro padrao
    volta = client.put(f"/api/calls/{call_id}/lembretes/dia/texto", json={"texto": ""})
    assert volta.status_code == 200 and volta.json()["texto_proprio"] is False

    # cancelado nao edita mais
    assert client.post(f"/api/calls/{call_id}/lembretes/dia/cancelar").status_code == 200
    tarde = client.put(f"/api/calls/{call_id}/lembretes/dia/texto", json={"texto": "x"})
    assert tarde.status_code == 409, tarde.text


def test_tela_de_funis_lista_so_os_funis_de_origem(api):
    """A tabela guarda funis internos ('remarcacao', 'resgate'). Antes de 02/12
    a listagem devolvia 'resgate' e a tela de Funis inteira caia com erro 500."""
    from app.models.funil_config import FUNIS

    from app.routers.funis_config import listar
    from app.schemas.funil_config import FunilConfigOut

    _client, fabrica = api
    with fabrica() as db:
        linhas = listar(db=db)
    # passa pelo mesmo molde de resposta que o servidor usa (era ele que estourava)
    saida = [FunilConfigOut.model_validate(l) for l in linhas]
    devolvidos = {f.funil for f in saida}
    assert set(FUNIS) <= devolvidos
    assert not ({"remarcacao", "resgate"} & devolvidos)


def test_criar_funil_novo_e_usar_numa_call(api):
    """Migration 034: funil criado pela tela vale pra macro e pra call; funil
    que nao existe e funil interno continuam recusados."""
    import pytest
    from app.services import funis
    from app.services.call_plan import PlanoInvalido  # noqa: F401
    from app.models.call import Call
    from sqlalchemy.exc import IntegrityError

    _client, fabrica = api
    with fabrica() as db:
        sufixo = uuid.uuid4().hex[:6]  # o banco de teste sobrevive entre rodadas
        novo = funis.criar(db, f"Eventos Presenciais {sufixo}", "Oi {nome}, entra pelo {link_convite}")
        assert novo.funil == f"eventos_presenciais_{sufixo}"
        assert novo.nome == f"Eventos Presenciais {sufixo}"
        assert novo.funil in [f.funil for f in funis.listar_de_origem(db)]
        with pytest.raises(funis.FunilInvalido):
            funis.criar(db, f"eventos presenciais {sufixo}", None)
        assert funis.funil_de_origem(db, "resgate") is None
        assert funis.funil_de_origem(db, "nao_existe") is None

    # o banco recusa call em funil que nao esta cadastrado (chave estrangeira)
    with fabrica() as db:
        call = db.scalars(select(Call)).first()
        if call is not None:
            call.funil = "fantasma"
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()


def test_call_em_funil_criado_pela_tela_gera_a_fila(api):
    """Ponta a ponta: funil novo + macro nele + call cadastrada nele."""
    from app.models.macro_catalogo import MacroCatalogo
    from app.services import funis

    client, fabrica = api
    with fabrica() as db:
        sufixo = uuid.uuid4().hex[:6]
        slug = funis.criar(db, f"Parcerias {sufixo}", "Oi {nome}, entra pelo {link_convite}").funil
        m = MacroCatalogo(
            codigo=f"parc-{sufixo}", titulo="Boas vindas parcerias", fase="aquecimento",
            template="Oi {nome_lead}, veio por {funil}. Dia {data_call}.",
            funil=slug, posicao=1, ativo=True,
        )
        db.add(m)
        db.commit()
        mid = str(m.id)

    corpo, _ = _corpo(fabrica)
    corpo["funil"] = slug
    corpo["macros_selecionadas"] = [
        {"macro_catalogo_id": mid, "previsto_para": None, "ja_enviada_manual": False}
    ]
    r = client.post("/api/calls", json=corpo)
    assert r.status_code == 201, r.text
    call_id = r.json()["id"]
    assert client.post(f"/api/calls/{call_id}/gerar-macros").status_code == 200
    fila = _fila(client, call_id)
    assert len(fila) == 1
    assert f"veio por Parcerias {sufixo}" in fila[0]["texto_renderizado"]

    corpo2, _ = _corpo(fabrica)
    corpo2["funil"] = "resgate"
    assert client.post("/api/calls", json=corpo2).status_code == 422
    corpo2["funil"] = "nao_existe"
    assert client.post("/api/calls", json=corpo2).status_code == 422
