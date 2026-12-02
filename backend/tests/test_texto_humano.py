"""O que o gestor LE: duracao, hora e vocabulario. Guardas do lote de 12/08/2026.

Ele mandou print de duas mensagens do agente e perguntou "todos esses textos
servem pra que??? o que esta acontecendo aqui?":

    "As falhas de envio pararam as 10h40. Duraram 43670 min."
    "Motivo. call 4dcbe4f2-c6b4-4569-8a6d-76fc337dfb1a estava em estado
     pre-call e data_hora ja passou."

Este arquivo e o guarda das tres regras que nasceram dai. Cada teste morre se
alguem desfizer a regra que ele protege:

    43670 min  →  "30 dias"          (duracao)
    UUID        →  some da frase      (sem_jargao)
    UTC cru     →  hora de Brasilia   (quando_br)

Nada aqui toca banco, rede ou pip: e texto puro, e por isso roda sempre.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.services import texto_humano


# ---------------------------------------------------------------------------
# duracao: ninguem fala "43670 min"
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "minutos,esperado",
    [
        (0, "menos de 1 min"),
        (-5, "menos de 1 min"),      # relogio torto nao vira excecao
        (1, "1 min"),
        (59, "59 min"),
        (60, "1h"),
        (90, "1h30"),
        (125, "2h05"),               # minuto com zero a esquerda, senao vira "2h5"
        (1439, "23h59"),
        (1440, "1 dia"),
        (2880, "2 dias"),
        (43670, "30 dias"),          # o numero do print
    ],
)
def test_duracao_fala_como_gente(minutos, esperado):
    assert texto_humano.duracao(minutos) == esperado


def test_duracao_nunca_levanta_com_lixo():
    """Ela e chamada de dentro de job de scheduler: excecao aqui mata o job."""
    assert texto_humano.duracao(None) == "menos de 1 min"
    assert texto_humano.duracao("nao sou numero") == "menos de 1 min"


# ---------------------------------------------------------------------------
# sem_jargao: id, nome de coluna e nome de estado nao sao portugues
# ---------------------------------------------------------------------------


def test_uuid_some_da_mensagem():
    bruto = (
        "call 4dcbe4f2-c6b4-4569-8a6d-76fc337dfb1a estava em estado pré-call "
        "e data_hora ja passou."
    )

    limpo = texto_humano.sem_jargao(bruto)

    assert "4dcbe4f2" not in limpo, "UUID cru no WhatsApp de quem e leigo em codigo"
    assert "data_hora" not in limpo, "nome de coluna do banco vazou pra mensagem"
    assert "call" in limpo, "o rotulo tem que sobreviver: sem ele a frase perde o sujeito"


def test_uuid_solto_sem_rotulo_tambem_some():
    limpo = texto_humano.sem_jargao(
        "falhou no grupo 11111111-2222-3333-4444-555555555555 sem motivo"
    )

    assert "1111" not in limpo
    assert "  " not in limpo, "a remocao deixou espaco duplo"


def test_estado_interno_vira_portugues():
    assert "não compareceu" in texto_humano.sem_jargao("Marcada como no_show.")
    assert "sem resposta do lead" in texto_humano.sem_jargao("Estado atual. sem_resposta.")
    assert "em cadência" in texto_humano.sem_jargao("call em_cadencia")


def test_coluna_desconhecida_pelo_menos_perde_o_underscore():
    """Rede de seguranca: coluna que ninguem traduziu nao pode parecer codigo."""
    assert texto_humano.sem_jargao("o campo coluna_nova_qualquer veio nulo") == (
        "o campo coluna nova qualquer veio nulo"
    )


def test_maiuscula_com_underscore_fica_intacta():
    """`ALERT_WHATSAPP_NUMBER` num erro e informacao, nao jargao a esconder."""
    assert "ALERT_WHATSAPP_NUMBER" in texto_humano.sem_jargao(
        "sem destinatario: ALERT_WHATSAPP_NUMBER vazio"
    )


def test_sem_jargao_aguenta_vazio_e_none():
    assert texto_humano.sem_jargao(None) == ""
    assert texto_humano.sem_jargao("") == ""


# ---------------------------------------------------------------------------
# quando_br: o banco fala UTC, ele le a agenda dele
# ---------------------------------------------------------------------------


def test_hora_sai_no_fuso_de_brasilia():
    """Call das 15h BR e gravada como 18h UTC. Ele confere contra a agenda."""
    quinze_br_em_utc = datetime.now(timezone.utc).replace(
        hour=18, minute=0, second=0, microsecond=0,
    )

    texto = texto_humano.quando_br(quinze_br_em_utc)

    assert "15h00" in texto, f"imprimiu o carimbo UTC cru: {texto}"


def test_ontem_e_hoje_tem_nome():
    agora = datetime.now(timezone.utc)
    assert texto_humano.quando_br(agora).startswith("hoje ")
    assert texto_humano.quando_br(agora - timedelta(days=1)).startswith("ontem ")
    assert texto_humano.quando_br(agora + timedelta(days=1)).startswith("amanhã ")


def test_data_antiga_vira_dia_e_mes():
    antiga = datetime(2026, 8, 4, 12, 30, tzinfo=timezone.utc)

    assert texto_humano.quando_br(antiga).startswith("04/08 ")


def test_sem_data_nao_vira_excecao():
    assert texto_humano.quando_br(None) == "sem horário"
