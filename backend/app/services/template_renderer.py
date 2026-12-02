"""Renderizacao de template de macro_catalogo com dados de uma call.

Placeholders suportados (espelha CLAUDE.md secao 'Placeholders em macro_catalogo.template'):
    {nome_lead}   - lead.nome
    {data_call}   - call.data_hora formatado 'DD/MM' (timezone local)
    {hora_call}   - call.data_hora formatado 'HHhMM' (timezone local)
    {contexto}    - call.contexto
    {funil}       - label do call.funil (ou texto livre se MKT/outro)
    {link_call}   - call.link_call (URL Meet/Zoom). NUNCA renderiza em branco.

Regra critica do CLAUDE.md (risco financeiro real):
- Se o template contem {link_call} e call.link_call e None → raise TemplateRenderError.
  Caller decide: pular geracao ou marcar macro como falhou. Nunca enviar mensagem
  com link em branco.
"""
from __future__ import annotations

from dataclasses import dataclass

from app.models.call import Call
from app.models.lead import Lead


from app.services.funis import nome_do_funil  # noqa: E402

PLACEHOLDER_LINK = "{link_call}"

FUNIL_LABEL = {
    "outbound": "Outbound",
    "social_selling": "Social Selling",
    "recomendacao": "Recomendacao",
    "indicacao": "Indicacao",
    "mkt": "MKT",
    "outro": "Outro",
}


@dataclass(frozen=True)
class TemplateRenderError(Exception):
    """Erro de renderizacao — caller decide o que fazer (skip, falhou, alerta)."""

    motivo: str

    def __str__(self) -> str:
        return self.motivo


def render_macro_template(template: str, call: Call, lead: Lead) -> str:
    """Renderiza um template de macro_catalogo com dados da call e do lead.

    Levanta TemplateRenderError se o template usa {link_call} e a call nao tem
    link cadastrado — protege contra envio com URL em branco.
    """
    template = template or ""

    if PLACEHOLDER_LINK in template and not (call.link_call or "").strip():
        raise TemplateRenderError(
            motivo="template usa {link_call} mas a call nao tem link cadastrado",
        )

    # Formata data/hora no timezone local (TZ vem da env do container)
    data_local = call.data_hora.astimezone()
    data_str = data_local.strftime("%d/%m")
    hora_str = data_local.strftime("%Hh%M")

    # Label de funil: usa texto livre quando MKT/outro tem isso preenchido
    if call.funil in ("mkt", "outro") and call.funil_texto_livre:
        funil_str = call.funil_texto_livre
    else:
        funil_str = nome_do_funil(call, call.funil, FUNIL_LABEL)

    return (
        template
        .replace("{nome_lead}", lead.nome.strip())
        .replace("{data_call}", data_str)
        .replace("{hora_call}", hora_str)
        .replace("{contexto}", call.contexto or "")
        .replace("{funil}", funil_str)
        .replace("{link_call}", (call.link_call or "").strip())
    )
