"""Regra das macros pela distancia (services/regra_cadencia.py) contra a tabela
de casos COMPARTILHADA com o frontend (tests/fixtures/regra_cadencia_casos.json).

A mesma tabela roda no espelho do front (lib/cadencia.ts): se um lado mudar a
conta sem o outro, um dos dois testes quebra. Os esperados foram calculados a
mao a partir do desenho (22/10/2026), nao gerados pelo codigo.

Modulo puro (so stdlib): roda sem nenhum pip.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services import regra_cadencia as rc

CASOS = json.loads(
    (Path(__file__).parent / "fixtures" / "regra_cadencia_casos.json").read_text(encoding="utf-8")
)["casos"]


def _dt(texto):
    return datetime.fromisoformat(texto) if texto else None


@pytest.mark.parametrize("caso", CASOS, ids=[c["nome"][:2].strip(". ") for c in CASOS])
def test_tabela_de_casos(caso):
    e = caso["entrada"]
    plano = rc.planejar(
        agora=_dt(e["agora"]),
        data_hora_call=_dt(e["data_hora_call"]),
        entrou_em=_dt(e["entrou_em"]),
        posicoes=e["posicoes"],
        horario_privado_dia=_dt(e["horario_privado_dia"]),
    )
    obtido = [
        {
            "posicao": m.posicao,
            "previsto_para": m.previsto_para,
            "incluida": m.incluida,
            "depende_da_entrada": m.depende_da_entrada,
            "motivo": m.motivo,
            "na_regra": m.na_regra,
        }
        for m in plano
    ]
    esperado = [
        {
            "posicao": x["posicao"],
            "previsto_para": _dt(x["previsto_para"]),
            "incluida": x["incluida"],
            "depende_da_entrada": x["depende_da_entrada"],
            "motivo": x["motivo"],
            "na_regra": x.get("na_regra", True),
        }
        for x in caso["esperado"]
    ]
    assert obtido == esperado


def test_motivos_sem_dois_pontos_nem_travessao():
    """Os motivos aparecem na tela do gestor (regra dele)."""
    textos = [v for k, v in vars(rc).items() if k.isupper() and isinstance(v, str)]
    textos += [x["motivo"] for c in CASOS for x in c["esperado"]]
    assert textos
    for t in textos:
        assert ":" not in t and "—" not in t and "–" not in t, t


def test_previsto_sempre_em_minuto_cheio_e_com_fuso():
    for caso in CASOS:
        e = caso["entrada"]
        for m in rc.planejar(
            agora=_dt(e["agora"]), data_hora_call=_dt(e["data_hora_call"]),
            entrou_em=_dt(e["entrou_em"]), posicoes=e["posicoes"],
            horario_privado_dia=_dt(e["horario_privado_dia"]),
        ):
            if m.previsto_para is not None:
                assert m.previsto_para.tzinfo is not None
                assert m.previsto_para.second == 0 and m.previsto_para.microsecond == 0


def test_ordem_e_distancia_entre_vizinhas_em_varredura():
    """Varredura de 15 em 15 min por 3 dias: as incluidas da 2 a 4 ficam em
    ordem, 15min depois da anterior, dentro da janela e 15min antes da ancora."""
    call = datetime(2026, 10, 29, 15, 0, tzinfo=rc.BR)
    agora = datetime(2026, 10, 26, 6, 0, tzinfo=rc.BR)
    while agora < call:
        for privado in (None, datetime(2026, 10, 29, 8, 0, tzinfo=rc.BR)):
            plano = rc.por_posicao(rc.planejar(
                agora=agora, data_hora_call=call, posicoes=range(1, 7),
                horario_privado_dia=privado,
            ))
            anterior = plano[1].previsto_para
            ancora = plano[5].previsto_para if plano[5].incluida else plano[6].previsto_para
            for p in (2, 3, 4):
                m = plano[p]
                if not m.incluida:
                    continue
                assert m.previsto_para >= anterior + timedelta(minutes=15), (agora, p)
                local = m.previsto_para.astimezone(rc.BR)
                assert (local.hour, local.minute) >= (7, 30), (agora, p)
                assert (local.hour, local.minute) <= (21, 0), (agora, p)
                assert m.previsto_para <= ancora - timedelta(minutes=15), (agora, p)
                anterior = m.previsto_para
            assert plano[6].incluida, agora
        agora += timedelta(minutes=15)


def test_sem_fuso_levanta():
    with pytest.raises(ValueError):
        rc.planejar(
            agora=datetime(2026, 10, 26, 10, 0), data_hora_call=datetime(2026, 10, 27, 10, 0),
            posicoes=[1],
        )


def test_dias_ate_a_call_usa_o_calendario_de_brasilia():
    # 23h30 de Brasilia ja e o dia seguinte em UTC: d continua 1, nao 0
    agora = datetime(2026, 10, 26, 23, 30, tzinfo=rc.BR)
    call = datetime(2026, 10, 27, 9, 0, tzinfo=rc.BR)
    assert agora.astimezone(timezone.utc).date() == call.astimezone(timezone.utc).date()
    assert rc.dias_ate_a_call(agora, call) == 1
