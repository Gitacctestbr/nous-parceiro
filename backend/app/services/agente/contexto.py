"""Constrói o contexto que o Claude recebe pra responder (Fatia 6b.2.d).

Duas saídas principais:

- `montar_dados_call(call)` → string curta com dados objetivos da call que
  o agente PRECISA saber pra não inventar (nome do lead, data/hora, funil,
  link da call). Vai no system prompt, depois do playbook.

- `montar_historico(call, db, limite)` → lista de mensagens no formato
  Anthropic (`{"role": "user"|"assistant", "content": "..."}`) com até N
  mensagens recentes. Outbound (qualquer origem) vira `assistant`; inbound
  vira `user`. Mensagens com origem='macro'/'sistema' têm prefixo "[macro]"
  ou "[sistema]" pra Claude entender que NÃO foi ele que mandou (vai evitar
  confusão de tom).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.call import Call
from app.models.lead import Lead
from app.models.mensagem import Mensagem


@dataclass
class HistoricoItem:
    role: str  # "user" | "assistant"
    content: str


def montar_dados_call(
    call: Call,
    lead: Lead,
    lembretes_pendentes: int = 0,
) -> str:
    """Bloco de fatos da call — vai no system prompt depois do playbook.

    Mantemos curto e objetivo. Linhas faltando (link nulo, contexto vazio)
    ficam fora pra Claude não tentar preencher.

    Se lembretes_pendentes>0, sinaliza pra Claude que pode usar a ferramenta
    `responder_e_pausar_convite` caso o lead diga que vai entrar depois ou
    que está com problema no link.
    """
    linhas: list[str] = ["## Dados desta call específica"]
    linhas.append(f"- Nome do lead: {lead.nome}")
    primeiro_nome = lead.nome.split()[0] if lead.nome else ""
    if primeiro_nome and primeiro_nome.lower() != lead.nome.lower():
        linhas.append(f"- Primeiro nome (use no cumprimento): {primeiro_nome}")
    if call.data_hora:
        linhas.append(
            f"- Data/hora da call: {call.data_hora.strftime('%d/%m/%Y %Hh%M')} (horário Brasília)"
        )
    if call.funil:
        funil_label = call.funil_texto_livre or call.funil
        linhas.append(f"- Origem (funil): {funil_label}")
    if call.contexto:
        linhas.append(f"- Contexto do agendamento: {call.contexto}")
    if call.link_call:
        linhas.append(f"- Link da call: {call.link_call}")
    linhas.append(f"- Estado atual da call: {call.estado}")
    if lembretes_pendentes > 0:
        linhas.append(
            f"- ATENÇÃO. Esta call está em modo 'aguardando lead entrar no grupo' "
            f"({lembretes_pendentes} lembrete(s) de convite pendente(s)). "
            f"Se o lead disser que vai entrar mais tarde, que vai entrar quando puder, "
            f"que o link não funciona ou que está com problema pra entrar, "
            f"use a ferramenta `responder_e_pausar_convite`. Caso ele apenas confirme "
            f"que vai estar na call ou cumprimente, siga o fluxo normal de `responder`."
        )
    return "\n".join(linhas)


def montar_historico(
    call_id: uuid.UUID,
    db: Session,
    limite: int = 30,
    excluir_mensagem_id: uuid.UUID | None = None,
) -> list[HistoricoItem]:
    """Últimas N mensagens da call em ordem cronológica.

    A última mensagem inbound é a que o agente está respondendo agora — por
    padrão NÃO incluímos ela no histórico (vai como 'user' message separada
    em quem chama). Use `excluir_mensagem_id` pra omitir a inbound atual.

    Regras de role:
    - direcao='inbound'                       → role='user'
    - direcao='outbound' origem='agente'      → role='assistant'
    - direcao='outbound' origem in (macro,
      sistema, manual)                        → role='assistant' COM prefixo
      explicando a origem, pra Claude saber que essa mensagem NÃO foi dele
      (ele não responde no estilo de macro).
    """
    q = (
        select(Mensagem)
        .where(Mensagem.call_id == call_id)
        .order_by(Mensagem.enviado_em_wpp.desc())
        .limit(limite + (1 if excluir_mensagem_id else 0))
    )
    msgs = list(db.scalars(q))
    msgs.reverse()  # cronológica

    historico: list[HistoricoItem] = []
    for m in msgs:
        if excluir_mensagem_id and m.id == excluir_mensagem_id:
            continue
        if m.direcao == "inbound":
            role = "user"
            content = (m.texto or "").strip() or f"[mídia: {m.tipo_midia}]"
        else:  # outbound
            role = "assistant"
            prefixo = ""
            if m.origem == "macro":
                prefixo = "[macro automática programada] "
            elif m.origem == "sistema":
                prefixo = "[mensagem do sistema] "
            elif m.origem == "manual":
                prefixo = "[mensagem manual do humano] "
            content = prefixo + (m.texto or "").strip()
        historico.append(HistoricoItem(role=role, content=content))

    return historico


def contar_turnos_agente(call_id: uuid.UUID, db: Session) -> int:
    """Quantas mensagens origem='agente' já saíram nesta call.

    Base do cap de turnos (default 6).
    """
    from sqlalchemy import func
    return db.scalar(
        select(func.count(Mensagem.id))
        .where(Mensagem.call_id == call_id, Mensagem.origem == "agente")
    ) or 0
