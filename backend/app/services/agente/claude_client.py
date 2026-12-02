"""Wrapper minimal do SDK Anthropic pro agente (Fatia 6b.2.d).

Princípios:
- Prompt cache: playbook + dados da call ficam num bloco system com
  `cache_control={"type":"ephemeral"}`. Custo cai ~10x em hits de cache.
- Tool use forçado: 2 ferramentas (`responder`, `escalar`) com
  `tool_choice={"type":"any"}` — Claude NÃO retorna texto livre, sempre
  estrutura. Mais robusto que JSON parsing.
- NUNCA levanta exceção em chamada externa. Erro vira dataclass.
- Sem retry agressivo aqui — o caller decide (rate limit / token shortage).

Modelo via env CLAUDE_MODEL_FAST (default claude-haiku-4-5-20251001).
Chave via ANTHROPIC_API_KEY.
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import anthropic


logger = logging.getLogger("nous.agente.claude")


_PLAYBOOK_PATH = Path(__file__).parent / "playbook.md"


VEREDITOS_VALIDOS = ("confirmado", "ambiguo", "nao_confirmado", "cumprimento")
TIPOS_ESCALAR_VALIDOS = (
    "objecao", "pediu_humano", "reagendamento_pediu_horario", "outro",
)
MOTIVOS_PAUSA_CONVITE = (
    "entra_depois",   # lead disse que vai entrar mais tarde / quando puder
    "link_problema",  # lead disse que o link nao abre / nao funciona
    "outro",
)


TOOLS: list[dict[str, Any]] = [
    {
        "name": "responder",
        "description": (
            "Use quando você for responder o lead pelo WhatsApp. "
            "O texto vai EXATAMENTE como está. Seja curto, no tom gestor."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "texto": {
                    "type": "string",
                    "description": "Mensagem pra enviar ao lead. Máx ~280 caracteres.",
                },
                "veredito": {
                    "type": "string",
                    "enum": list(VEREDITOS_VALIDOS),
                    "description": (
                        "Sua leitura do estado da conversa após esta resposta. "
                        "Use 'cumprimento' se o lead só mandou oi e ainda não falou da call."
                    ),
                },
            },
            "required": ["texto", "veredito"],
        },
    },
    {
        "name": "escalar",
        "description": (
            "Use quando você NÃO deve responder e o humano precisa entrar. "
            "Casos: objeção sobre preço/produto/garantia, lead pediu humano, "
            "lead suspeitou de bot, lead quer remarcar e pediu horário, "
            "situação fora do seu escopo."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "tipo": {
                    "type": "string",
                    "enum": list(TIPOS_ESCALAR_VALIDOS),
                },
                "motivo": {
                    "type": "string",
                    "description": "Frase curta explicando por que escalou (vai pro alerta).",
                },
            },
            "required": ["tipo", "motivo"],
        },
    },
    {
        "name": "responder_e_pausar_convite",
        "description": (
            "Use APENAS quando o sistema disser no contexto que esta call tem "
            "lembretes de convite pendentes E o lead disser que vai entrar no "
            "grupo depois OU que está com problema no link. Você responde "
            "tranquilizando o lead E o sistema pausa os lembretes futuros. "
            "Não use essa ferramenta se não houver lembretes pendentes."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "texto": {
                    "type": "string",
                    "description": "Mensagem curta tranquilizando o lead (ex: 'Sem problema, te aguardo.').",
                },
                "motivo_pausa": {
                    "type": "string",
                    "enum": list(MOTIVOS_PAUSA_CONVITE),
                    "description": "entra_depois | link_problema | outro",
                },
            },
            "required": ["texto", "motivo_pausa"],
        },
    },
]


@dataclass
class DecisaoClaude:
    """Resultado parseado da chamada Claude."""

    tool: Literal["responder", "escalar", "responder_e_pausar_convite", "erro"]
    # responder:
    texto: str | None = None
    veredito: str | None = None
    # escalar:
    tipo_escalar: str | None = None
    motivo_escalar: str | None = None
    # responder_e_pausar_convite:
    motivo_pausa: str | None = None
    # meta:
    modelo: str | None = None
    tokens_input: int = 0
    tokens_output: int = 0
    tokens_cache_creation: int = 0
    tokens_cache_read: int = 0
    stop_reason: str | None = None
    erro: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


def _carregar_playbook() -> str:
    try:
        texto = _PLAYBOOK_PATH.read_text(encoding="utf-8")
        # Nome com que o agente se apresenta pro lead (env AGENTE_NOME).
        nome = (os.getenv("AGENTE_NOME") or "").strip() or "Alex"
        return texto.replace("{{NOME_SDR}}", nome)
    except OSError as e:
        logger.error("agente.playbook_nao_carregou path=%s erro=%s", _PLAYBOOK_PATH, e)
        return "(playbook não disponível)"


def _modelo() -> str:
    return (os.getenv("CLAUDE_MODEL_FAST") or "").strip() or "claude-haiku-4-5-20251001"


def decidir_resposta(
    dados_call: str,
    historico: list[dict[str, str]],
    tem_lembretes_pendentes: bool = False,
) -> DecisaoClaude:
    """Chama Claude e parseia decisão.

    Args:
        dados_call: bloco textual com nome do lead, data, link etc.
        historico: lista de mensagens no formato Anthropic.
        tem_lembretes_pendentes: se False, a ferramenta `responder_e_pausar_convite`
            é REMOVIDA da lista — Claude só pode escolher responder ou escalar.
            Evita que ele use a tool de pausa em cenarios nao aplicaveis (call
            ja em fluxo normal apos lead entrar no grupo).
    """
    api_key = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
    if not api_key:
        return DecisaoClaude(tool="erro", erro="ANTHROPIC_API_KEY ausente")

    if not historico or historico[-1].get("role") != "user":
        return DecisaoClaude(
            tool="erro",
            erro=f"historico invalido — ultima msg deve ser role=user, veio {historico[-1].get('role') if historico else 'vazio'}",
        )

    playbook = _carregar_playbook()
    modelo = _modelo()

    # System em DOIS blocos. Apenas o segundo (dados_call) tem cache_control —
    # cache breakpoint sempre cacheia TUDO antes dele (tools + bloco system 1
    # + bloco system 2). Resultado. 1 unico breakpoint no fim do system cacheia
    # ~3500 tokens (tools + playbook + dados_call), bem acima do minimo 2048 do
    # Haiku 4.5. Dentro da mesma call, todos os turnos batem o mesmo cache.
    system_blocks = [
        {"type": "text", "text": playbook},
        {
            "type": "text",
            "text": dados_call,
            "cache_control": {"type": "ephemeral"},
        },
    ]

    client = anthropic.Anthropic(api_key=api_key)

    # Filtra tools conforme contexto. Sem lembretes pendentes, remove
    # `responder_e_pausar_convite` pra Claude nao chamar indevidamente.
    if tem_lembretes_pendentes:
        tools_efetivas = TOOLS
    else:
        tools_efetivas = [t for t in TOOLS if t["name"] != "responder_e_pausar_convite"]

    try:
        resp = client.messages.create(
            model=modelo,
            max_tokens=400,
            system=system_blocks,
            tools=tools_efetivas,
            tool_choice={"type": "any"},
            messages=historico,
        )
    except anthropic.APIError as e:
        logger.error("agente.claude.api_error tipo=%s erro=%s", type(e).__name__, e)
        return DecisaoClaude(
            tool="erro", erro=f"{type(e).__name__}: {e}", modelo=modelo,
        )
    except Exception as e:
        logger.exception("agente.claude.erro_inesperado erro=%s", e)
        return DecisaoClaude(tool="erro", erro=f"{type(e).__name__}: {e}", modelo=modelo)

    return _parsear_resposta(resp, modelo)


def _parsear_resposta(resp: Any, modelo: str) -> DecisaoClaude:
    """Extrai tool_use da resposta Anthropic."""
    usage = getattr(resp, "usage", None)
    tokens_in = getattr(usage, "input_tokens", 0) if usage else 0
    tokens_out = getattr(usage, "output_tokens", 0) if usage else 0
    tokens_cc = getattr(usage, "cache_creation_input_tokens", 0) if usage else 0
    tokens_cr = getattr(usage, "cache_read_input_tokens", 0) if usage else 0
    stop = getattr(resp, "stop_reason", None)
    raw_dump: dict[str, Any] = {}
    try:
        raw_dump = resp.model_dump()
    except Exception:
        pass

    base = DecisaoClaude(
        tool="erro",
        modelo=modelo,
        tokens_input=tokens_in,
        tokens_output=tokens_out,
        tokens_cache_creation=tokens_cc,
        tokens_cache_read=tokens_cr,
        stop_reason=stop,
        raw=raw_dump,
    )

    content = getattr(resp, "content", None) or []
    for block in content:
        btype = getattr(block, "type", None)
        if btype != "tool_use":
            continue
        nome = getattr(block, "name", None)
        args = getattr(block, "input", None) or {}
        if nome == "responder":
            texto = (args.get("texto") or "").strip()
            veredito = (args.get("veredito") or "").strip()
            if not texto:
                base.erro = "responder sem texto"
                return base
            if veredito not in VEREDITOS_VALIDOS:
                veredito = "ambiguo"  # tolerância — não bota fé em valor errado
            base.tool = "responder"
            base.texto = texto
            base.veredito = veredito
            base.erro = None
            return base
        if nome == "escalar":
            tipo = (args.get("tipo") or "").strip()
            motivo = (args.get("motivo") or "").strip() or "sem motivo informado"
            if tipo not in TIPOS_ESCALAR_VALIDOS:
                tipo = "outro"
            base.tool = "escalar"
            base.tipo_escalar = tipo
            base.motivo_escalar = motivo
            base.erro = None
            return base
        if nome == "responder_e_pausar_convite":
            texto = (args.get("texto") or "").strip()
            motivo_pausa = (args.get("motivo_pausa") or "").strip()
            if motivo_pausa not in MOTIVOS_PAUSA_CONVITE:
                motivo_pausa = "outro"
            if not texto:
                base.erro = "responder_e_pausar_convite sem texto"
                return base
            base.tool = "responder_e_pausar_convite"
            base.texto = texto
            base.motivo_pausa = motivo_pausa
            base.erro = None
            return base

    base.erro = f"nenhuma tool_use válida na resposta (stop_reason={stop})"
    return base
