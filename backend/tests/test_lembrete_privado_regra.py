"""Regra dos lembretes no privado (services/lembrete_privado/regra.py), pura.

Decisoes do gestor de 22/10/2026: vespera 8h (10h no fim de semana) so com a
call 2+ dias depois de marcada; dia 8h, 7h30 com call antes das 10h, nunca
depois de call - 1h15; marcada no mesmo dia so o do dia se ainda nao passou.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tests.conftest import exigir_pip

exigir_pip("sqlalchemy")  # o pacote lembrete_privado importa o config (sem banco)

from app.services.lembrete_privado import regra  # noqa: E402
from app.services.regra_cadencia import BR  # noqa: E402


def brt(dia: int, hora: int, minuto: int = 0, mes: int = 10) -> datetime:
    return datetime(2026, mes, dia, hora, minuto, tzinfo=BR)


def _plano(criado, call, agora=None):
    return {p.tipo: p for p in regra.planejar(criado_em=criado, data_hora_call=call, agora=agora or criado)}


# (marcada, call, vespera esperada, dia esperado, motivo vespera, motivo dia)
CASOS = [
    # call terca 15h marcada quinta: vespera segunda 8h, dia terca 8h
    (brt(22, 15), brt(27, 15), brt(26, 8), brt(27, 8), regra.M_VESPERA, regra.M_DIA),
    # call segunda 15h: vespera no domingo, 10h
    (brt(22, 15), brt(26, 15), brt(25, 10), brt(26, 8), regra.M_VESPERA_FDS, regra.M_DIA),
    # call domingo: vespera no sabado, 10h
    (brt(22, 15), brt(25, 11), brt(24, 10), brt(25, 8), regra.M_VESPERA_FDS, regra.M_DIA),
    # call antes das 10h: dia 7h30
    (brt(22, 15), brt(27, 9, 30), brt(26, 8), brt(27, 7, 30), regra.M_VESPERA, regra.M_DIA_CEDO),
    # call 10h em ponto nao e "antes das 10h": dia 8h
    (brt(22, 15), brt(27, 10), brt(26, 8), brt(27, 8), regra.M_VESPERA, regra.M_DIA),
    # call 8h30: 7h30 seria depois de call - 1h15 (7h15)
    (brt(22, 15), brt(27, 8, 30), brt(26, 8), brt(27, 7, 15), regra.M_VESPERA, regra.M_DIA_TETO),
    # exatamente 2 dias depois de marcada: vespera existe
    (brt(25, 20), brt(27, 15), brt(26, 8), brt(27, 8), regra.M_VESPERA, regra.M_DIA),
    # marcada hoje pra amanha: sem vespera
    (brt(26, 10), brt(27, 15), None, brt(27, 8), regra.M_SEM_VESPERA_AMANHA, regra.M_DIA),
    # marcada as 23h pra amanha: continua sem vespera (dia de calendario)
    (brt(26, 23), brt(27, 9), None, brt(27, 7, 30), regra.M_SEM_VESPERA_AMANHA, regra.M_DIA_CEDO),
    # mesma dia, cedo: o do dia ainda sai
    (brt(27, 7), brt(27, 15), None, brt(27, 8), regra.M_SEM_VESPERA_HOJE, regra.M_DIA),
    # mesmo dia, o horario ja passou: pulado "marcada no mesmo dia"
    (brt(27, 9), brt(27, 15), None, None, regra.M_SEM_VESPERA_HOJE, regra.M_MESMO_DIA),
    # call 8h: o do dia nao cabe entre 7h e 1h15 antes (6h45)
    (brt(22, 15), brt(27, 8), brt(26, 8), None, regra.M_VESPERA, regra.M_CEDO_DEMAIS),
]


@pytest.mark.parametrize("criado,call,vespera,dia,m_vespera,m_dia", CASOS)
def test_tabela(criado, call, vespera, dia, m_vespera, m_dia):
    p = _plano(criado, call)
    assert p["vespera"].previsto_para == vespera
    assert p["vespera"].estado == ("pendente" if vespera else "pulado")
    assert p["vespera"].motivo == m_vespera
    assert p["dia"].previsto_para == dia
    assert p["dia"].estado == ("pendente" if dia else "pulado")
    assert p["dia"].motivo == m_dia


def test_backfill_com_horario_ja_passado_nasce_pulado():
    # call marcada ha uma semana, backfill rodando na propria vespera as 9h
    p = _plano(brt(20, 10), brt(27, 15), agora=brt(26, 9))
    assert p["vespera"].estado == "pulado" and p["vespera"].motivo == regra.M_PASSOU
    assert p["dia"].estado == "pendente" and p["dia"].previsto_para == brt(27, 8)


def test_call_que_ja_passou():
    p = _plano(brt(20, 10), brt(26, 15), agora=brt(26, 16))
    assert all(x.estado == "pulado" and x.motivo == regra.M_CALL_PASSOU for x in p.values())


@pytest.mark.parametrize("call,hora", [
    (brt(27, 15), "15h"), (brt(27, 15, 30), "15h30"), (brt(27, 9, 5), "9h05"),
    (datetime(2026, 10, 27, 18, 0, tzinfo=timezone.utc), "15h"),
])
def test_hora_sem_dois_pontos_no_fuso_de_brasilia(call, hora):
    assert regra.formatar_hora(call) == hora


def test_textos_aprovados():
    v = regra.renderizar("vespera", " Maria Souza ", brt(27, 15, 30))
    assert v == (
        "Olá, Maria Souza! Tudo bem?? Só passando pra avisar que o seu diagnóstico comercial "
        "com o nosso especialista é amanhã às 15h30. É só uma mensagem pra relembrar e informar que o nosso especialista "
        "já está com tudo pronto e personalizado pra fazer essa reunião contigo."
    )
    d = regra.renderizar("dia", "Maria Souza", brt(27, 15))
    assert d == (
        "Bom dia, Maria Souza! Passando pra avisar que já está tudo pronto pro seu diagnóstico "
        "comercial com o nosso especialista hoje às 15h. Ele preparou tudo de forma personalizada pra sua "
        "realidade e já está te esperando no horário."
    )
    for texto in (v, d):
        assert ":" not in texto and "—" not in texto
        # nunca perguntar se o lead pode, nunca abrir porta pra desistir
        assert "pode" not in texto.lower() and "remarcar" not in texto.lower()


def test_prazos_e_janela():
    assert regra.prazo("vespera", brt(26, 8), brt(27, 15)) == brt(26, 20)
    assert regra.prazo("dia", brt(27, 8), brt(27, 15)) == brt(27, 12)
    assert regra.dentro_da_janela(brt(26, 7)) and regra.dentro_da_janela(brt(26, 21, 30))
    assert not regra.dentro_da_janela(brt(26, 6, 59)) and not regra.dentro_da_janela(brt(26, 21, 31))


@pytest.mark.parametrize("call, prazo", [
    (brt(27, 15), brt(27, 12)),  # call - 1h = 14h, vale o meio dia
    (brt(27, 21), brt(27, 12)),
    (brt(27, 13), brt(27, 12)),  # empate, 12h
    (brt(27, 12, 30), brt(27, 11, 30)),  # call - 1h vem antes
    (brt(27, 9), brt(27, 8)),
])
def test_prazo_do_dia_e_o_menor_entre_call_menos_1h_e_12h(call, prazo):
    """O texto do dia abre com "Bom dia": atrasado, nunca sai a tarde."""
    assert regra.prazo("dia", brt(27, 7, 30), call) == prazo


def test_prazo_do_dia_usa_o_meio_dia_de_brasilia():
    # call 10h de Brasilia = 13h UTC; o meio dia e o de Brasilia (15h UTC),
    # entao vale call - 1h (9h de Brasilia)
    call = datetime(2026, 10, 27, 13, 0, tzinfo=timezone.utc)
    assert regra.prazo("dia", brt(27, 8), call) == brt(27, 9)
    call = datetime(2026, 10, 27, 20, 0, tzinfo=timezone.utc)  # 17h de Brasilia
    assert regra.prazo("dia", brt(27, 8), call) == datetime(2026, 10, 27, 15, 0, tzinfo=timezone.utc)


def test_dia_nunca_antes_das_7h_nem_depois_de_call_menos_1h15():
    inicio = brt(27, 8, 15)
    for minutos in range(0, 14 * 60, 5):
        call = inicio + timedelta(minutes=minutos)
        dia = _plano(brt(20, 10), call)["dia"]
        if dia.previsto_para is None:
            continue
        local = dia.previsto_para.astimezone(BR)
        assert (local.hour, local.minute) >= (7, 0)
        assert dia.previsto_para <= call - timedelta(hours=1, minutes=15)
