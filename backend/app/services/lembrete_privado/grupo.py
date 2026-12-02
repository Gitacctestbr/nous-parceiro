"""Conferir (e corrigir) o nome e a foto do grupo da call (decisao de 22/10/2026).

O gestor cria o grupo no celular e manda o link. O Nous adota, confere o nome
e a foto e corrige o que faltar:
    nome ok  = comeca com 🔵, termina com "- Consultoria" e contem o
               primeiro nome do lead (sem diferenca de maiuscula ou acento);
    foto ok  = o grupo tem foto (None quando nao deu pra consultar);
    corrigir = so com aplicar=true E o chip admin do grupo. Troca o nome (se
               errado) e poe a foto padrao (se nao tem), via Evolution.

A foto padrao e a mesma da criacao de grupo (env FOTO_GRUPO_DEFAULT_PATH).
Textos de `acoes` aparecem na tela: sem dois-pontos, sem travessao.
"""
from __future__ import annotations

import logging
import os
import re
import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.call import Call
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.services import log_operacao
from app.services.whatsapp import (
    ERRO_CHIP_SEM_CONEXAO,
    ERRO_DEGRADADO,
    EvolutionClient,
    extrair_invite_code,
    pausa_pacing,
    render_nome_grupo,
)

logger = logging.getLogger("nous.lembrete_privado.grupo")

PREFIXO = "🔵"
SUFIXO = "- Consultoria"


class GrupoIndisponivel(Exception):
    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


def _erro_curto(bruto: str | None) -> str:
    """Erro cru da Evolution numa frase curta, sem dois-pontos (vai pra tela)."""
    b = (bruto or "").strip().lower()
    if b.startswith("timeout"):
        return "o WhatsApp não respondeu a tempo"
    if b == ERRO_CHIP_SEM_CONEXAO.lower() or "sem conexao" in b:
        return "o chip do WhatsApp está desconectado"
    if ERRO_DEGRADADO in b:
        return "o Nous está sem a credencial do WhatsApp"
    codigo = re.match(r"http (\d{3})", b)
    if codigo:
        return f"o WhatsApp recusou, código {codigo.group(1)}"
    if "invalido" in b or "expirado" in b:
        return "link de convite inválido ou expirado"
    return "falha no WhatsApp"


def _sem_acento(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", texto or "") if unicodedata.category(c) != "Mn"
    ).casefold()


def primeiro_nome(nome: str) -> str:
    partes = (nome or "").strip().split()
    return partes[0] if partes else ""


def nome_esperado(nome_lead: str) -> str:
    return render_nome_grupo(primeiro_nome(nome_lead))


def nome_ok(nome_atual: str | None, nome_lead: str) -> bool:
    atual = (nome_atual or "").strip()
    primeiro = primeiro_nome(nome_lead)
    return (
        atual.startswith(PREFIXO)
        and atual.endswith(SUFIXO)
        and bool(primeiro)
        and _sem_acento(primeiro) in _sem_acento(atual)
    )


def foto_padrao() -> str | None:
    caminho = (os.getenv("FOTO_GRUPO_DEFAULT_PATH") or "").strip()
    return caminho if caminho and os.path.isfile(caminho) else None


def _chip_admin(client: EvolutionClient, admins: list[str]) -> bool | None:
    """True/False se deu pra saber o numero do chip; None se nao deu."""
    from app.services.group_membership import numeros_batem

    numero = client.get_numero_conectado()
    if not numero:
        return None
    return any(numeros_batem(a, numero) or numeros_batem(numero, a) for a in admins)


def conferir_call(
    db: Session, call_id, *, aplicar: bool, client: EvolutionClient | None = None,
) -> dict:
    """Confere o grupo da call; com aplicar=True corrige o que da. Levanta
    GrupoIndisponivel quando a call nao tem grupo conectado ainda."""
    call = db.get(Call, call_id)
    if call is None:
        raise LookupError("call nao encontrada")
    grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call.id))
    if grupo is None or not grupo.group_jid:
        raise GrupoIndisponivel(
            "A call ainda não tem grupo conectado. Espere o Nous entrar no grupo e confira de novo"
        )
    client = client or EvolutionClient()
    nome_lead = call.lead.nome if call.lead else ""
    esperado = nome_esperado(nome_lead)
    info = client.info_grupo(grupo.group_jid)
    if info.erro:
        return {
            "nome_atual": grupo.nome_grupo,
            "nome_esperado": esperado,
            "nome_ok": nome_ok(grupo.nome_grupo, nome_lead),
            "foto_ok": None,
            "chip_admin": None,
            "acoes": [f"não consegui ler o grupo no WhatsApp ({_erro_curto(info.erro)}), confira de novo"],
        }
    atual = info.nome if info.nome is not None else grupo.nome_grupo
    ok_nome = nome_ok(atual, nome_lead)
    ok_foto = None if info.mock else bool(info.foto_url)
    admin = None if info.mock else _chip_admin(client, info.admins)
    precisa_nome = not ok_nome
    precisa_foto = ok_foto is False
    acoes: list[str] = []
    if not precisa_nome and not precisa_foto:
        acoes.append("nada a corrigir")
    elif not aplicar:
        if precisa_nome:
            acoes.append(f"trocar o nome pra {esperado}")
        if precisa_foto:
            acoes.append(
                "pôr a foto padrão" if foto_padrao()
                else "pôr a foto padrão (arquivo da foto não encontrado no servidor)"
            )
        if admin is False:
            acoes.append("o chip não é admin do grupo, então não dá pra corrigir sozinho")
        elif admin is None and not info.mock:
            acoes.append("não deu pra saber se o chip é admin do grupo")
    elif admin is not True and not info.mock:
        acoes.append(
            "não corrigi nada porque o chip não é admin do grupo" if admin is False
            else "não corrigi nada porque não deu pra saber se o chip é admin do grupo"
        )
    else:
        if precisa_nome:
            r = client.set_group_subject(grupo.group_jid, esperado)
            if r.sucesso:
                grupo.nome_grupo = esperado[:120]
                db.commit()
                atual, ok_nome = esperado, True
                acoes.append(f"nome trocado pra {esperado}")
            else:
                acoes.append(f"não consegui trocar o nome ({_erro_curto(r.erro)})")
        if precisa_foto:
            caminho = foto_padrao()
            if caminho is None:
                acoes.append("não pus a foto porque o arquivo da foto padrão não está no servidor")
            else:
                if precisa_nome:
                    pausa_pacing("pos_criacao", r.mock)
                f = client.set_group_picture(grupo.group_jid, caminho)
                if f.sucesso:
                    ok_foto = True
                    acoes.append("foto padrão colocada")
                else:
                    acoes.append(f"não consegui pôr a foto ({_erro_curto(f.erro)})")
        log_operacao.registrar(
            "grupo", "conferir_grupo_aplicar", alvo=str(call.id),
            detalhe={"acoes": acoes},
        )
    return {
        "nome_atual": atual,
        "nome_esperado": esperado,
        "nome_ok": ok_nome,
        "foto_ok": ok_foto,
        "chip_admin": admin,
        "acoes": acoes,
    }


def conferir_link(link_convite: str, nome_lead: str, client: EvolutionClient | None = None) -> dict:
    """So leitura, ANTES de a call existir: le o nome do grupo pelo convite
    (sem entrar). Foto e admin so dao pra saber depois que o chip entra."""
    codigo = extrair_invite_code(link_convite or "")
    if not codigo:
        raise GrupoIndisponivel("Esse link de convite não parece um link do WhatsApp")
    client = client or EvolutionClient()
    esperado = nome_esperado(nome_lead)
    info = client.resolver_grupo_por_convite(codigo)
    if info.erro:
        raise GrupoIndisponivel(f"Não consegui ler o grupo pelo link ({_erro_curto(info.erro)})")
    ok = None if info.mock else nome_ok(info.nome, nome_lead)
    acoes: list[str] = []
    if ok is False:
        acoes.append(f"trocar o nome pra {esperado} depois que o Nous entrar no grupo")
    elif ok is True:
        acoes.append("nome certo")
    return {
        "nome_atual": None if info.mock else info.nome,
        "nome_esperado": esperado,
        "nome_ok": ok if ok is not None else False,
        "foto_ok": None,
        "chip_admin": None,
        "acoes": acoes or ["não deu pra ler o nome (modo de teste do WhatsApp)"],
    }
