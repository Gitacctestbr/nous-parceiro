"""Triggers determinísticos de escalonamento do agente (Fatia 6b.2.b).

Antes de gastar token chamando o Claude, passamos a mensagem inbound por
heurísticas baratas que decidem "isso AQUI o agente nem pode tentar — pede
humano":

- midia_nao_texto : a mensagem não é texto (áudio, imagem, figurinha, doc...).
                    Agente é texto-only. Sempre escala.
- pediu_humano    : lead pediu explicitamente falar com humano ou desconfiou
                    de bot. Política do projeto: nunca insistir.
- objecao         : surgiu objeção sobre preço/produto/valor/condições/garantia.
                    Decisão de produto → humano fecha. Agente jamais argumenta.
- link_suspeito   : URL que não bate com domínios "amigos" conhecidos
                    (whatsapp/meet/zoom/calendly/etc). Phishing/spam costumam
                    cair aqui — humano decide.

Função é pura (não toca banco, não chama API) — barata de testar.

Cap de turnos (6 mensagens do agente sem confirmação) NÃO mora aqui — é
contagem em sessão, vive em core.py. Aqui só olhamos UMA mensagem isolada.

Match é case-insensitive, com bordas de palavra (\\b) pra evitar falsos
positivos tipo "carro" disparando "caro". Acentos preservados — em PT-BR o
lead acentua quase sempre nas palavras críticas; o lookup é em texto bruto.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal


TipoEscalonamento = Literal[
    "midia_nao_texto",
    "pediu_humano",
    "objecao",
    "link_suspeito",
]


@dataclass(frozen=True)
class ResultadoTrigger:
    escalonar: bool
    tipo: TipoEscalonamento | None
    motivo: str  # frase curta humana-legível pra logar/alertar
    trecho: str | None = None  # parte do texto que casou (debug)


# ---------------------------------------------------------------------------
# Listas de gatilhos
# ---------------------------------------------------------------------------

# Objeções sobre preço, produto, condições. Cobertura sobe COM cuidado —
# falso positivo aqui = alerta à toa pro gestor (custo baixo). Falso
# negativo = agente argumenta preço (custo alto, política violada).
PALAVRAS_OBJECAO = (
    # preço
    r"pre[çc]o", r"caro", r"valor", r"custa", r"custo", r"quanto custa",
    r"quanto [eé]", r"quanto fica", r"mensalidade", r"parcel[a-z]*",
    r"desconto", r"promo[çc][aã]o", r"investimento",
    # condições / pagamento
    r"condi[çc][õo]es", r"forma de pagamento", r"prazo", r"boleto", r"pix",
    r"cart[aã]o",
    # produto / material
    r"material", r"conte[uú]do", r"do que se trata", r"como funciona",
    r"o que [eé] isso", r"o que vou aprender", r"o que inclui",
    # garantia / reembolso
    r"garantia", r"reembolso", r"devolu[çc][aã]o", r"vale a pena", r"compensa",
    r"funciona mesmo",
)

# Pedido de humano (ou suspeita de bot). Cuidado: o agente FINGE ser humano,
# então "fala com humano de verdade", "isso é robô?", "respondendo automático"
# disparam imediato.
PALAVRAS_PEDIU_HUMANO = (
    r"falar com humano", r"falar com pessoa", r"falar com algu[eé]m",
    r"atendente", r"gerente", r"supervisor", r"respons[aá]vel",
    r"isso [eé] (um )?(bot|rob[oô])", r"voc[eê] [eé] (um )?(bot|rob[oô])",
    r"isso [eé] autom[aá]tico", r"resposta autom[aá]tica",
    r"chat\s*bot", r"intelig[eê]ncia artificial", r"chat\s*gpt",
)

# Domínios "amigos" — qualquer outra URL escala.
DOMINIOS_AMIGOS = (
    "whatsapp.com",
    "wa.me",
    "chat.whatsapp.com",
    "meet.google.com",
    "zoom.us",
    "calendly.com",
    "youtube.com",
    "youtu.be",
    "instagram.com",
)

# Regex de URL — captura http(s)://… e domínios bare tipo "site.com/algo".
RE_URL = re.compile(
    r"\b(?:https?://|www\.)[^\s]+|\b[a-z0-9-]+\.[a-z]{2,}(?:/[^\s]*)?",
    re.IGNORECASE,
)


def _compilar(palavras: tuple[str, ...]) -> re.Pattern[str]:
    """Compila lista de palavras-chave num único regex com bordas de palavra."""
    # \b funciona razoavelmente com acentos em Python 3 (re considera \w UTF-8).
    return re.compile(r"\b(?:" + "|".join(palavras) + r")\b", re.IGNORECASE)


_RE_OBJECAO = _compilar(PALAVRAS_OBJECAO)
_RE_PEDIU_HUMANO = _compilar(PALAVRAS_PEDIU_HUMANO)


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------


def detectar_escalonamento(
    texto: str | None,
    tipo_midia: str = "texto",
) -> ResultadoTrigger:
    """Decide se a mensagem inbound DEVE escalar antes mesmo de chegar no Claude.

    Ordem de avaliação (mais grave / mais técnico primeiro — quando uma
    mensagem dispara mais de um, o tipo mais alto ganha):

    1. tipo_midia != 'texto'        → midia_nao_texto
    2. (vazio / sem texto)          → no-op (agente trata como ignorável)
    3. match em pediu_humano        → pediu_humano
    4. URL fora de domínios amigos  → link_suspeito  (vem antes de objeção:
                                       "promoção https://bit.ly/x" é spam, não
                                       objeção sobre preço)
    5. match em objecao             → objecao
    6. nada bateu                   → escalonar=False
    """
    if tipo_midia and tipo_midia != "texto":
        return ResultadoTrigger(
            escalonar=True,
            tipo="midia_nao_texto",
            motivo=f"midia {tipo_midia} — agente é texto-only",
        )

    if not texto or not texto.strip():
        return ResultadoTrigger(
            escalonar=False, tipo=None, motivo="texto vazio",
        )

    m = _RE_PEDIU_HUMANO.search(texto)
    if m:
        return ResultadoTrigger(
            escalonar=True, tipo="pediu_humano",
            motivo="lead pediu humano ou desconfiou de bot",
            trecho=m.group(0),
        )

    url_suspeita = _detectar_url_suspeita(texto)
    if url_suspeita:
        return ResultadoTrigger(
            escalonar=True, tipo="link_suspeito",
            motivo="URL fora dos domínios amigos",
            trecho=url_suspeita,
        )

    m = _RE_OBJECAO.search(texto)
    if m:
        return ResultadoTrigger(
            escalonar=True, tipo="objecao",
            motivo="objeção sobre preço/produto/condições/garantia",
            trecho=m.group(0),
        )

    return ResultadoTrigger(escalonar=False, tipo=None, motivo="ok — agente pode responder")


def _detectar_url_suspeita(texto: str) -> str | None:
    """Retorna a primeira URL que NÃO seja de domínio amigo, ou None."""
    for match in RE_URL.finditer(texto):
        url = match.group(0).lower()
        # Strip leading 'http(s)://' / 'www.' pra comparar domínio
        nu = url
        for prefixo in ("https://", "http://", "www."):
            if nu.startswith(prefixo):
                nu = nu[len(prefixo):]
        dominio = nu.split("/", 1)[0]
        if not any(dominio == d or dominio.endswith("." + d) for d in DOMINIOS_AMIGOS):
            return match.group(0)
    return None
