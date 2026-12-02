"""Normalizacao e sanidade de numero de WhatsApp (Sessao 2026-07-27).

Contexto (risco financeiro real): a mensagem livre (`mensagem_livre`) manda
texto pra um numero DIGITADO pelo gestor, que pode nem existir no sistema.
Diferente da avulsa, aqui nao ha lead cadastrado servindo de conferencia: o
numero cru e a unica fonte. Numero errado = mensagem pro estranho, e nao ha
"desenviar" no WhatsApp.

Este modulo NAO bloqueia por opiniao: ele normaliza pro formato que a Evolution
espera (E.164 sem '+') e devolve AVISOS legiveis, pra ficha da mnemosine botar
na frente do gestor ANTES do "confirmo". Erro duro so pro que e
inequivocamente invalido (tamanho impossivel, DDD inexistente, digito repetido).

Regra da ambiguidade BR (documentada de proposito):
    10 ou 11 digitos  -> assume Brasil e prefixa 55  (ex 11999990000 -> 5511999990000)
    12 a 15 digitos   -> assume que ja veio com codigo de pais, nao mexe
O numero FINAL normalizado sempre aparece na ficha: a conferencia humana e a
ultima trava.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


# DDDs que existem de verdade no Brasil (Anatel). Um "20" ou "10" digitado por
# engano vira erro duro em vez de virar mensagem pra outra pessoa.
DDDS_VALIDOS = frozenset({
    11, 12, 13, 14, 15, 16, 17, 18, 19,
    21, 22, 24, 27, 28,
    31, 32, 33, 34, 35, 37, 38,
    41, 42, 43, 44, 45, 46, 47, 48, 49,
    51, 53, 54, 55,
    61, 62, 63, 64, 65, 66, 67, 68, 69,
    71, 73, 74, 75, 77, 79,
    81, 82, 83, 84, 85, 86, 87, 88, 89,
    91, 92, 93, 94, 95, 96, 97, 98, 99,
})


class NumeroInvalido(ValueError):
    """Numero que nao da pra corrigir com seguranca: recusar o envio."""


@dataclass
class NumeroNormalizado:
    numero: str                                  # so digitos, pronto pra Evolution
    formatado: str                               # bonito, pra ficha: +55 (11) 99999-0000
    pais: str                                    # "BR" ou "internacional"
    avisos: list[str] = field(default_factory=list)


def _formatar_br(digitos: str) -> str:
    """5511999990000 -> +55 (11) 99999-0000 (ou 8 digitos, sem o 9)."""
    ddd = digitos[2:4]
    resto = digitos[4:]
    if len(resto) == 9:
        return f"+55 ({ddd}) {resto[:5]}-{resto[5:]}"
    if len(resto) == 8:
        return f"+55 ({ddd}) {resto[:4]}-{resto[4:]}"
    return f"+{digitos}"


def normalizar(bruto: str) -> NumeroNormalizado:
    """Limpa, valida e normaliza. Levanta NumeroInvalido no que nao da pra salvar."""
    if not bruto or not bruto.strip():
        raise NumeroInvalido("Numero vazio.")

    digitos = re.sub(r"\D", "", bruto)

    # 00 na frente = prefixo de discagem internacional, nao faz parte do numero
    if digitos.startswith("00"):
        digitos = digitos[2:]

    if not digitos:
        raise NumeroInvalido(f"'{bruto}' nao tem nenhum digito.")
    if len(digitos) < 10:
        raise NumeroInvalido(
            f"'{bruto}' tem so {len(digitos)} digitos. Numero de WhatsApp precisa de "
            "pelo menos 10 (DDD + numero)."
        )
    if len(digitos) > 15:
        raise NumeroInvalido(
            f"'{bruto}' tem {len(digitos)} digitos. O maximo mundial (E.164) e 15."
        )
    if len(set(digitos)) == 1:
        raise NumeroInvalido(f"'{bruto}' e o mesmo digito repetido: nao e numero real.")

    avisos: list[str] = []

    # ── Brasil sem codigo de pais: 10 (fixo) ou 11 (celular) digitos ──────
    if len(digitos) in (10, 11):
        ddd = int(digitos[:2])
        if ddd not in DDDS_VALIDOS:
            raise NumeroInvalido(f"DDD {digitos[:2]} nao existe no Brasil.")
        digitos = "55" + digitos
        avisos.append("Sem codigo de pais: assumi Brasil (+55).")

    # ── Brasil com codigo de pais ────────────────────────────────────────
    if digitos.startswith("55") and len(digitos) in (12, 13):
        ddd = int(digitos[2:4])
        if ddd not in DDDS_VALIDOS:
            raise NumeroInvalido(f"DDD {digitos[2:4]} nao existe no Brasil.")
        assinante = digitos[4:]
        if len(assinante) == 9 and not assinante.startswith("9"):
            raise NumeroInvalido(
                f"Celular de 9 digitos precisa comecar com 9 (veio '{assinante[0]}'). "
                "Confere se nao faltou ou sobrou um digito."
            )
        if len(assinante) == 8:
            avisos.append(
                "So 8 digitos depois do DDD: e numero fixo ou celular antigo (sem o 9). "
                "Se for celular novo, provavelmente falta o 9."
            )
        return NumeroNormalizado(
            numero=digitos, formatado=_formatar_br(digitos), pais="BR", avisos=avisos,
        )

    # ── Fora do Brasil (ou BR com tamanho estranho) ──────────────────────
    if digitos.startswith("55"):
        raise NumeroInvalido(
            f"Comeca com 55 (Brasil) mas tem {len(digitos)} digitos. Brasil tem 12 ou 13 "
            "com o codigo do pais. Confere o numero."
        )
    avisos.append(
        f"Nao parece brasileiro: vou mandar pro numero internacional +{digitos} como veio."
    )
    return NumeroNormalizado(
        numero=digitos, formatado=f"+{digitos}", pais="internacional", avisos=avisos,
    )
