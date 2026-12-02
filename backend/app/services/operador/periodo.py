"""PARSER DE PERIODO: "amanha", "terca que vem", "12/08", "esse mes" viram datas.

Por que existe:
    O operador so sabia responder a agenda de HOJE. "minha agenda de amanha"
    caia na mesma consulta de hoje (a regra casa a raiz "agenda de") e ele
    respondia o dia ERRADO com cara de certeza. Errar o dia da call e barato
    de escrever e caro de descobrir: o gestor se organiza pelo que o sistema
    respondeu. Este modulo transforma o jeito que ele fala em um intervalo
    explicito, ou diz None e ninguem chuta.

O que ele NAO e:
    Nao e consulta, nao toca banco, nao loga negocio, nao importa NADA de
    `app.*`. E uma funcao pura: texto entra, intervalo sai. Duas consequencias
    de proposito:

      1. testavel sem pip e sem banco (o teste carrega o arquivo por caminho);
      2. nunca pode virar caminho de acao, porque nao tem com o que agir.

    O preco e uma duplicacao consciente: `_janela` repete as 2 linhas do
    `consultas._limites_do_dia`. Importar de la traria SQLAlchemy junto e
    mataria as duas propriedades acima. Duas linhas e o cambio justo.

Como casa (a regra que evita contar o mesmo pedaco duas vezes):
    Trabalha no texto minusculo e sem acento, PRESERVANDO a barra (senao
    "12/08" vira "12 08" e a data morre). Percorre os padroes do MAIS
    ESPECIFICO pro mais generico e CONSOME o trecho casado: "depois de
    amanha" nunca conta tambem como "amanha", "segunda que vem" nunca conta
    tambem como "segunda", "12/08" nunca conta tambem como "dia 12".

Regra conservadora (mesma linha do `_parsear_data_hora` das acoes):
    DUAS expressoes de periodo diferentes na mesma frase devolvem None.
    "hoje e amanha" nao vira nem hoje nem amanha: vira "nao entendi de que
    dia voce esta falando". Chutar dia de call e erro sem desfazer barato.

DESEMPATE, escrito porque nao e obvio:
    - dia da semana SEM "que vem": proxima ocorrencia contando HOJE como
      delta 0. "quinta" numa quinta e hoje. Responder o dia de hoje quando
      ele disse o nome do dia de hoje nunca e mentira; pular 7 dias seria
      surpresa.
    - dia da semana COM "que vem": segunda da semana corrente + 7 dias +
      indice do dia. Por isso "segunda que vem" e "segunda" coincidem numa
      quinta, e "quinta que vem" (20/08) nao coincide com "quinta" (13/08).
    - "dia 12": sempre o mes corrente, passado ou futuro. Dia que nao existe
      no mes devolve None.
    - dd/mm casa ANTES de "dia N" e consome os digitos.
    - numero solto NUNCA e data: sem "dia" na frente e sem barra, nao conta.
      "14h" nao e periodo.
    - nome de mes assume o ANO CORRENTE, inclusive mes ja terminado (ele
      pergunta do passado direto). O rotulo mostra o mes, entao um engano
      fica visivel na propria resposta.

DESVIO DELIBERADO, "março" so com cedilha:
    O contrato pedia janeiro..dezembro como nome solto. "marco" sem cedilha
    e nome de gente (Marco, e o vizinho de "Marcos", que e lead de exemplo do
    proprio operador). Se "marco" virasse mes, perguntar "e o marco?" pararia
    de abrir a ficha do lead e passaria a responder a agenda de março: uma
    regressao no caminho mais usado do sistema. Entao: "março" com cedilha e
    mes; "marco" sem cedilha nao e periodo nenhum e segue o fluxo de nome.
    Os outros 11 meses nao colidem com nome de gente e ficam como o contrato
    pediu.

COMO CHAMAR (o import e `from app.services.operador import periodo`; escrito
aqui em linha, e nao num bloco de codigo, porque a varredura que prova a
independencia deste modulo olha toda linha comecada por "from "/"import ", e
uma linha de exemplo dentro da docstring nao pode fazer o teste acusar uma
dependencia que nao existe)

    p = periodo.interpretar("minha agenda de amanhã")
    if p is not None:
        calls = _calls_entre(db, p.inicio, p.fim)   # [inicio, fim), ja em UTC

    periodo.e_hoje(p)              # o pedido ja e coberto por agenda_de_hoje?
    periodo.e_semana_corrente(p)   # ... e por agenda_da_semana?

`agora` e injetavel em todas as funcoes publicas (default: agora em Brasilia).
E o que torna a tabela de expressoes testavel sem congelar relogio.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo


BR = ZoneInfo("America/Sao_Paulo")

# Nomes pro rotulo (o que o humano le). Indexados por date.weekday().
NOMES_DIA_SEMANA = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")

# Indexados por mes - 1.
NOMES_MES = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)

# Como o dia da semana chega escrito (ja sem acento), na ordem de weekday().
_DIAS_NORMALIZADOS = ("segunda", "terca", "quarta", "quinta", "sexta", "sabado", "domingo")

# Como o mes chega escrito (ja sem acento), na ordem do calendario.
_MESES_NORMALIZADOS = (
    "janeiro", "fevereiro", "marco", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)

_ALT_DIAS = "|".join(_DIAS_NORMALIZADOS)
_ALT_MESES = "|".join(_MESES_NORMALIZADOS)

# Sentinela: "casou a regex, mas isto nao e periodo; ignore e siga". Diferente
# de None, que significa "e periodo e esta INVALIDO, aborte tudo".
_PULAR: Any = object()


@dataclass(frozen=True)
class Periodo:
    """Um pedaco de tempo pedido em portugues, ja resolvido em UTC.

    `inicio` e INCLUSIVO e `fim` e EXCLUSIVO, de proposito: e exatamente a
    forma que `consultas._calls_entre(db, inicio, fim)` ja consome hoje
    (`>= inicio, < fim`), entao a consulta nova nao precisa de aritmetica
    propria pra nao perder a call das 23h59.
    """

    tipo: str          # "dia" | "intervalo"
    rotulo: str        # pro humano: "amanhã", "terça 18/08", "semana que vem"
    inicio: datetime   # aware, UTC, INCLUSIVO
    fim: datetime      # aware, UTC, EXCLUSIVO
    dias: int          # 1 = dia unico
    expressao: str     # o pedaco de texto que casou (pro termo alvo e pro log)


# ---------------------------------------------------------------------------
# Helpers puros
# ---------------------------------------------------------------------------


def _agora_br(agora: Optional[datetime] = None) -> datetime:
    """Agora em Brasilia. Datetime ingenuo recebido e tratado COMO Brasilia."""
    if agora is None:
        return datetime.now(BR)
    if agora.tzinfo is None:
        return agora.replace(tzinfo=BR)
    return agora.astimezone(BR)


def _janela(primeiro: date, seguinte: date) -> tuple:
    """[00h00 do primeiro dia, 00h00 do dia `seguinte`), em UTC.

    Duplica `consultas._limites_do_dia` de proposito (ver docstring do modulo):
    o preco de este arquivo nao depender de nada.
    """
    inicio = datetime.combine(primeiro, time.min, tzinfo=BR).astimezone(timezone.utc)
    fim = datetime.combine(seguinte, time.min, tzinfo=BR).astimezone(timezone.utc)
    return inicio, fim


def _periodo(primeiro: date, seguinte: date, rotulo: str, expressao: str) -> Periodo:
    """Monta o Periodo a partir de duas datas de Brasilia (fim exclusivo)."""
    inicio, fim = _janela(primeiro, seguinte)
    dias = (seguinte - primeiro).days
    return Periodo(
        tipo="dia" if dias == 1 else "intervalo",
        rotulo=rotulo,
        inicio=inicio,
        fim=fim,
        dias=dias,
        expressao=expressao,
    )


def _um_dia(dia: date, rotulo: str, expressao: str) -> Periodo:
    return _periodo(dia, dia + timedelta(days=1), rotulo, expressao)


def _primeiro_do_mes(ano: int, mes: int) -> date:
    return date(ano, mes, 1)


def _mes_seguinte(ano: int, mes: int) -> tuple:
    return (ano + 1, 1) if mes == 12 else (ano, mes + 1)


def _mes_anterior(ano: int, mes: int) -> tuple:
    return (ano - 1, 12) if mes == 1 else (ano, mes - 1)


def _mes_inteiro(ano: int, mes: int, expressao: str) -> Periodo:
    ano_fim, mes_fim = _mes_seguinte(ano, mes)
    return _periodo(
        _primeiro_do_mes(ano, mes),
        _primeiro_do_mes(ano_fim, mes_fim),
        NOMES_MES[mes - 1],
        expressao,
    )


def _segunda_da_semana(dia: date) -> date:
    return dia - timedelta(days=dia.weekday())


def _semana(segunda: date, rotulo: str, expressao: str) -> Periodo:
    return _periodo(segunda, segunda + timedelta(days=7), rotulo, expressao)


def _normalizar(texto: str) -> str:
    """Minusculo, sem acento, sem pontuacao, espaco unico, MAS com a barra viva."""
    nfkd = unicodedata.normalize("NFKD", texto or "")
    limpo = "".join(c for c in nfkd if not unicodedata.combining(c)).lower()
    limpo = "".join(c if (c.isalnum() or c.isspace() or c == "/") else " " for c in limpo)
    return " ".join(limpo.split())


def _data_valida(ano: int, mes: int, dia: int) -> Optional[date]:
    try:
        return date(ano, mes, dia)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Handlers: cada um recebe o match, o hoje de Brasilia e o texto cru
# ---------------------------------------------------------------------------
#
# Contrato do retorno:
#   Periodo  -> casou e resolveu
#   None     -> casou, mas a data nao existe ("dia 32"): interpretar aborta
#   _PULAR   -> a regex casou algo que nao e periodo: ignora e segue a frase


def _h_relativo(dias_offset: int, rotulo: str):
    def handler(m, hoje: date, bruto: str):
        return _um_dia(hoje + timedelta(days=dias_offset), rotulo, m.group(0))
    return handler


def _h_data_barra(m, hoje: date, bruto: str):
    dia = int(m.group("dia"))
    mes = int(m.group("mes"))
    bruto_ano = m.group("ano")
    ano = hoje.year
    if bruto_ano:
        ano = int(bruto_ano)
        if ano < 100:
            ano += 2000
    alvo = _data_valida(ano, mes, dia)
    if alvo is None:
        return None
    return _um_dia(alvo, alvo.strftime("%d/%m"), m.group(0))


def _h_dia_do_mes(m, hoje: date, bruto: str):
    alvo = _data_valida(hoje.year, hoje.month, int(m.group("dia")))
    if alvo is None:
        return None
    return _um_dia(alvo, f"dia {alvo.strftime('%d/%m')}", m.group(0))


def _h_dia_semana_que_vem(m, hoje: date, bruto: str):
    """Segunda da semana corrente + 7 dias + indice do dia pedido."""
    indice = _DIAS_NORMALIZADOS.index(m.group("dia"))
    alvo = _segunda_da_semana(hoje) + timedelta(days=7 + indice)
    rotulo = f"{NOMES_DIA_SEMANA[indice]} que vem {alvo.strftime('%d/%m')}"
    return _um_dia(alvo, rotulo, m.group(0))


def _h_dia_semana(m, hoje: date, bruto: str):
    """Proxima ocorrencia, contando HOJE como delta 0 (ver docstring do modulo)."""
    indice = _DIAS_NORMALIZADOS.index(m.group("dia"))
    alvo = hoje + timedelta(days=(indice - hoje.weekday()) % 7)
    rotulo = f"{NOMES_DIA_SEMANA[indice]} {alvo.strftime('%d/%m')}"
    return _um_dia(alvo, rotulo, m.group(0))


def _h_semana(offset_semanas: int, rotulo: str):
    def handler(m, hoje: date, bruto: str):
        segunda = _segunda_da_semana(hoje) + timedelta(days=7 * offset_semanas)
        return _semana(segunda, rotulo, m.group(0))
    return handler


def _h_mes_relativo(offset_meses: int):
    def handler(m, hoje: date, bruto: str):
        ano, mes = hoje.year, hoje.month
        if offset_meses > 0:
            ano, mes = _mes_seguinte(ano, mes)
        elif offset_meses < 0:
            ano, mes = _mes_anterior(ano, mes)
        return _mes_inteiro(ano, mes, m.group(0))
    return handler


def _h_nome_do_mes(m, hoje: date, bruto: str):
    mes = _MESES_NORMALIZADOS.index(m.group("mes")) + 1
    if mes == 3 and "março" not in bruto:
        # Desvio deliberado (ver docstring do modulo): "marco" sem cedilha e
        # nome de gente, e roubar "e o marco?" da ficha do lead seria uma
        # regressao no caminho mais usado do operador.
        return _PULAR
    return _mes_inteiro(hoje.year, mes, m.group(0))


# ---------------------------------------------------------------------------
# Padroes, DO MAIS ESPECIFICO PRO MAIS GENERICO
# ---------------------------------------------------------------------------
#
# A ordem e semantica, nao estetica: o primeiro que casa CONSOME o trecho, e o
# que vem depois nao enxerga mais aqueles caracteres. Mexer na ordem muda o
# resultado (mover "amanha" pra cima quebra "depois de amanha").

_PADROES: tuple = (
    # 1. dia relativo, do mais longo pro mais curto
    (re.compile(r"\bdepois de amanha\b"), _h_relativo(2, "depois de amanhã")),
    (re.compile(r"\banteontem\b"), _h_relativo(-2, "anteontem")),
    (re.compile(r"\b(?:hoje|hj)\b"), _h_relativo(0, "hoje")),
    (re.compile(r"\bamanha\b"), _h_relativo(1, "amanhã")),
    (re.compile(r"\bontem\b"), _h_relativo(-1, "ontem")),

    # 2. data explicita. dd/mm vem antes de "dia N" e come os digitos, pra
    # "12/08" nunca virar tambem "dia 12".
    (
        re.compile(r"\b(?P<dia>\d{1,2})/(?P<mes>\d{1,2})(?:/(?P<ano>\d{2,4}))?\b"),
        _h_data_barra,
    ),
    (re.compile(r"\bdia\s+(?P<dia>\d{1,2})\b"), _h_dia_do_mes),

    # 3. dia da semana COM marcador de proxima ("que vem" / "proxima")
    (
        re.compile(
            r"\b(?P<dia>" + _ALT_DIAS + r")(?:\s+feira)?\s+(?:que vem|que ja vem)\b"
        ),
        _h_dia_semana_que_vem,
    ),
    (
        re.compile(
            r"\bproxim[ao]\s+(?P<dia>" + _ALT_DIAS + r")(?:\s+feira)?\b"
        ),
        _h_dia_semana_que_vem,
    ),

    # 4. semana
    (
        re.compile(r"\b(?:semana que vem|proxima semana|semana seguinte)\b"),
        _h_semana(1, "semana que vem"),
    ),
    (re.compile(r"\bsemana passada\b"), _h_semana(-1, "semana passada")),
    (
        re.compile(r"\b(?:essa|esta|nessa|nesta) semana\b"),
        _h_semana(0, "essa semana"),
    ),

    # 5. mes relativo (o rotulo sai do nome do mes, nao da expressao: "esse
    # mes" respondido como "agosto" deixa qualquer engano visivel na resposta)
    (re.compile(r"\b(?:mes que vem|proximo mes)\b"), _h_mes_relativo(1)),
    (re.compile(r"\bmes passado\b"), _h_mes_relativo(-1)),
    (re.compile(r"\b(?:esse|este|nesse|neste) mes\b"), _h_mes_relativo(0)),

    # 6. nome do mes (ano corrente), com ou sem preposicao
    (
        re.compile(r"\b(?:em\s+|no mes de\s+|mes de\s+)?(?P<mes>" + _ALT_MESES + r")\b"),
        _h_nome_do_mes,
    ),

    # 7. dia da semana solto, por ultimo: e o padrao mais generico dos dias
    (
        re.compile(r"\b(?P<dia>" + _ALT_DIAS + r")(?:\s+feira)?\b"),
        _h_dia_semana,
    ),
)


# ---------------------------------------------------------------------------
# API publica
# ---------------------------------------------------------------------------


def interpretar(texto: str, agora: Optional[datetime] = None) -> Optional[Periodo]:
    """De que dia (ou intervalo) ele esta falando? None quando nao da pra saber.

    Devolve None em quatro casos, todos deliberados:
      1. nenhuma expressao de periodo na frase;
      2. duas expressoes DIFERENTES ("hoje e amanha"): nao se chuta dia de call;
      3. data que nao existe ("dia 32", "32/08");
      4. texto vazio.

    Nunca levanta: qualquer erro interno vira None, e quem chama trata igual a
    "nao entendi de que dia voce esta falando".
    """
    try:
        return _interpretar(texto, agora)
    except Exception:
        # Funcao pura sem logger de negocio (ver docstring do modulo): o
        # caller e quem sabe dizer "nao entendi de que dia voce esta falando".
        return None


def _interpretar(texto: str, agora: Optional[datetime]) -> Optional[Periodo]:
    norm = _normalizar(texto)
    if not norm:
        return None

    hoje = _agora_br(agora).date()
    # NFC preserva a cedilha: e como "março" se distingue de "marco".
    bruto = unicodedata.normalize("NFC", texto or "").lower()

    consumido = [False] * len(norm)
    achados: list = []

    for regex, handler in _PADROES:
        for m in regex.finditer(norm):
            ini, fim = m.span()
            if any(consumido[ini:fim]):
                continue
            resolvido = handler(m, hoje, bruto)
            if resolvido is _PULAR:
                continue
            if resolvido is None:
                return None                      # data invalida: nao chuta
            for i in range(ini, fim):
                consumido[i] = True
            achados.append(resolvido)
            if len(_janelas_distintas(achados)) > 1:
                return None                      # duas datas na frase: nao chuta

    return achados[0] if achados else None


def _janelas_distintas(achados: list) -> set:
    """Quantos intervalos DIFERENTES sairam da frase.

    "hoje" e "quinta" numa quinta apontam pro mesmo dia: e uma so, nao duas.
    O que derruba a interpretacao e pedir dois dias diferentes de uma vez.
    """
    return {(p.inicio, p.fim) for p in achados}


def e_hoje(p: Optional[Periodo], agora: Optional[datetime] = None) -> bool:
    """O periodo e exatamente o dia de hoje? (ja coberto por `agenda_de_hoje`)"""
    if p is None or p.dias != 1:
        return False
    return p.inicio.astimezone(BR).date() == _agora_br(agora).date()


def e_semana_corrente(p: Optional[Periodo], agora: Optional[datetime] = None) -> bool:
    """O periodo e a semana corrente inteira? (ja coberto por `agenda_da_semana`)

    Casa a MESMA janela que `agenda_da_semana` usa: segunda a domingo da
    semana de hoje. Um intervalo de 7 dias comecando em outro dia (nao existe
    hoje no parser, mas pode existir amanha) nao conta como coberto.
    """
    if p is None or p.dias != 7:
        return False
    hoje = _agora_br(agora).date()
    return p.inicio.astimezone(BR).date() == _segunda_da_semana(hoje)
