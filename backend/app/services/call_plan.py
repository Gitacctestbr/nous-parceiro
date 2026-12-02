"""Nucleo de validacao e planejamento de uma call — compartilhado por criar e editar.

Por que este arquivo existe (regra de projeto, 2026-07-31):
    Ate aqui toda a validacao de call morava dentro de `routers/calls.py::criar`.
    Quando nasceu a edicao de call, copiar essas regras pro endpoint novo criaria
    DOIS caminhos que divergem com o tempo: consertar um bug num lugar deixaria o
    outro doente. Entao a regra passou a ser: o router so traduz excecao de
    dominio em HTTP; quem decide o que e valido mora aqui.

    Criar e editar chamam EXATAMENTE as mesmas funcoes. Se o funil exige link,
    exige nos dois. Se a macro esta arquivada, e recusada nos dois.

Contrato de erro:
    Estas funcoes levantam `PlanoInvalido(motivo)`, nunca `HTTPException` — o
    service nao sabe o que e HTTP. O router captura e devolve 422 com o mesmo
    texto leigo de sempre (as mensagens foram movidas palavra por palavra, pra
    nao mudar o que o gestor ja conhece na tela).

Esta fatia NAO escreve nada no banco: so le, valida e devolve o plano resolvido.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.call_macro_selecionada import CallMacroSelecionada
from app.models.closer import Closer
from app.models.funil_config import FunilConfig
from app.models.macro_catalogo import MacroCatalogo
from app.services.macro_planner import (
    calcular_previsto_para,
    plano_da_regra,
    sugerir_macros_para_call,
)


PLACEHOLDER_LINK = "{link_call}"

from app.services.funis import funil_de_origem  # noqa: E402

FUNIS_VALIDOS = ("outbound", "social_selling", "recomendacao", "indicacao", "mkt", "outro")

# Piso anti-rajada. Nenhuma macro pendente pode ficar com previsto_para dentro
# desta janela: o ciclo do dispatcher e de 30s, com pausa anti-ban de 3 a 8s
# entre envios e teto de 5 por ciclo, entao horario "daqui a 2 minutos" na
# pratica significa "agora", e varias macros reprogramadas juntas virariam
# rajada no grupo. 5 minutos e a folga que o gestor consegue perceber e abortar.
MARGEM_MINIMA_MACRO = timedelta(minutes=5)

# Folga minima entre "agora" e a call numa EDICAO. Menos que isso nao sobra
# espaco pra reprogramar macro nenhuma dentro do piso acima.
MARGEM_MINIMA_CALL = timedelta(minutes=10)


class PlanoInvalido(Exception):
    """Regra de negocio violada. O router traduz pra 422 com este texto."""

    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


@dataclass(frozen=True)
class ItemSelecao:
    """Uma macro que vai entrar (ou continuar) na cadencia da call.

    `ancora`/`offset_minutos` (migration 024) e a memoria de COMO o horario foi
    decidido: 'relativa' guarda a distancia ate a call ("3h antes"), entao adiar
    a call reprograma sozinho preservando o ajuste manual do gestor; 'absoluta'
    e um horario de relogio que o gestor travou e nao deve andar sozinho.
    """

    macro: MacroCatalogo
    previsto_para: datetime | None
    ja_enviada_manual: bool
    ancora: str = "relativa"
    offset_minutos: int | None = None
    template_personalizado: str | None = None


def funil_exige_link(db: Session, funil: str) -> bool:
    """True se ALGUMA macro ativa desse funil usa o placeholder {link_call}."""
    rows = db.scalars(
        select(MacroCatalogo.template).where(
            MacroCatalogo.funil == funil,
            MacroCatalogo.ativo.is_(True),
        )
    ).all()
    return any(PLACEHOLDER_LINK in (t or "") for t in rows)


def validar_campos_call(
    db: Session,
    *,
    data_hora: datetime,
    funil: str,
    link_call: str | None,
    closer_id: uuid.UUID | None,
    numero_lead: str,
    margem_minima: timedelta = timedelta(0),
    exigir_closer: bool = True,
    agora: datetime | None = None,
) -> Closer | None:
    """Valida os campos da call e devolve o closer resolvido.

    `margem_minima` e a unica diferenca entre criar e editar: a criacao exige
    so "no futuro" (margem zero, comportamento historico preservado), a edicao
    exige uma folga maior — salvar uma call pra daqui a 2 minutos deixaria o
    reconciliador sem espaco pra reprogramar macro nenhuma.
    """
    agora = agora or datetime.now(timezone.utc)

    if data_hora.tzinfo is None:
        raise PlanoInvalido(
            "data_hora precisa ter fuso horario (ex: 2026-07-20T15:00:00-03:00)"
        )
    if data_hora <= agora + margem_minima:
        if margem_minima:
            minutos = int(margem_minima.total_seconds() // 60)
            raise PlanoInvalido(
                f"A call precisa estar pelo menos {minutos} minutos no futuro. "
                "Com menos que isso nao sobra tempo pra reprogramar as mensagens."
            )
        raise PlanoInvalido("data_hora precisa estar no futuro")

    # Funil de fabrica passa direto; funil criado pela tela (migration 034) e
    # conferido no cadastro. Funil interno (remarcacao, resgate) nunca e origem.
    if funil not in FUNIS_VALIDOS and funil_de_origem(db, funil) is None:
        raise PlanoInvalido(f"funil invalido: {funil}")

    closer: Closer | None = None
    if closer_id is not None:
        closer = db.get(Closer, closer_id)
        if not closer or closer.arquivado_em is not None:
            raise PlanoInvalido("closer_id invalido (nao encontrado ou arquivado)")
        if closer.numero_whatsapp == numero_lead:
            raise PlanoInvalido(
                "O closer e o lead nao podem ter o mesmo numero de WhatsApp."
            )
    elif exigir_closer:
        raise PlanoInvalido("closer_id invalido (nao encontrado ou arquivado)")

    if funil_exige_link(db, funil) and not (link_call or "").strip():
        raise PlanoInvalido(
            "Alguma macro ativa deste funil usa {link_call}. "
            "Cole o link do Meet/Zoom antes de salvar a call."
        )

    cfg = db.get(FunilConfig, funil)
    if not cfg or not (cfg.mensagem_convite_template or "").strip():
        raise PlanoInvalido(
            f"O funil '{funil}' ainda nao tem mensagem de convite "
            "configurada. Configure em Funis antes de cadastrar a call."
        )

    return closer


def resolver_e_validar_selecao(
    db: Session,
    funil: str,
    data_call: datetime,
    selecoes_pedidas: "list | None",
    *,
    auto_se_vazio: bool = True,
    regra_pela_distancia: bool = True,
) -> list[ItemSelecao]:
    """Determina quais macros vao entrar na call + horarios.

    `auto_se_vazio` separa duas intencoes que sao opostas e antes eram tratadas
    igual. Na CRIACAO, lista vazia significa "escolhe por mim" (comportamento
    historico, preservado com True). Na EDICAO, lista vazia significa "nao quero
    NENHUMA mensagem nesta call": auto-sugerir ali reporia a cadencia inteira
    justamente quando o gestor acabou de desmarcar tudo, e ele sairia da tela
    achando que cancelou os envios.

    Se selecoes_pedidas None (ou vazio com auto_se_vazio): sugestao automatica.
    Se vier lista: cada item tem macro_catalogo_id, previsto_para opcional e
    ja_enviada_manual (o gestor ja mandou pelo celular — so registro).
      - previsto_para None → horario da regra pela distancia (posicoes 1 a 6,
        `regra_cadencia`, desde 22/10/2026). Macro que a regra deixa de fora
        fica sem horario, como em producao (b05b29f): a geracao pula com o
        motivo da regra no relatorio (antes era "sem horario definido"). Nada
        de 422 aqui, o integrador manda macros sem horario. Posicao 7+ (ou
        `regra_pela_distancia=False`, caminho da edicao) usa o catalogo.
      - previsto_para preenchido → usa o que veio
      - ja_enviada_manual=True → horario e irrelevante (nunca dispara)
    Valida que TODAS as macros pertencem ao funil + estao ativas.
    """
    if not selecoes_pedidas and not auto_se_vazio:
        return []

    # Caso 1: vazio/None → auto-sugere tudo
    if not selecoes_pedidas:
        _, sugeridas = sugerir_macros_para_call(db, funil, data_call)
        selecoes_pedidas = [
            type("S", (), {
                "macro_catalogo_id": s.macro_catalogo_id,
                "previsto_para": s.previsto_para_estimado,
                "ja_enviada_manual": False,
            })()
            for s in sugeridas if s.sugerido_ativo
        ]
        if not selecoes_pedidas:
            return []

    ids = [s.macro_catalogo_id for s in selecoes_pedidas]
    if len(set(ids)) != len(ids):
        raise PlanoInvalido("macros_selecionadas tem IDs duplicados")

    macros = list(
        db.scalars(select(MacroCatalogo).where(MacroCatalogo.id.in_(ids))).all()
    )
    if len(macros) != len(set(ids)):
        encontrados = {m.id for m in macros}
        faltando = [str(i) for i in ids if i not in encontrados]
        raise PlanoInvalido(f"Macros nao encontradas: {faltando}")

    macro_por_id = {m.id: m for m in macros}
    for m in macros:
        if m.funil != funil:
            raise PlanoInvalido(
                f"Macro '{m.titulo}' pertence ao funil '{m.funil}', nao a '{funil}'"
            )
        if not m.ativo:
            raise PlanoInvalido(
                f"Macro '{m.titulo}' esta arquivada — nao pode ser selecionada"
            )

    # Plano da regra so quando alguma macro veio sem horario (calculado 1 vez)
    plano: dict = {}
    if regra_pela_distancia and any(
        s.previsto_para is None and not getattr(s, "ja_enviada_manual", False)
        for s in selecoes_pedidas
    ):
        plano = plano_da_regra(
            db, data_call,
            [m.posicao for m in db.scalars(
                select(MacroCatalogo).where(
                    MacroCatalogo.funil == funil, MacroCatalogo.ativo.is_(True),
                )
            ).all()],
        )

    resultado: list[ItemSelecao] = []
    for sel in selecoes_pedidas:
        macro = macro_por_id[sel.macro_catalogo_id]
        manual = bool(getattr(sel, "ja_enviada_manual", False))
        previsto = sel.previsto_para
        ancora = (getattr(sel, "ancora", None) or "relativa").strip().lower()
        if ancora not in ("relativa", "absoluta"):
            raise PlanoInvalido(f"ancora invalida: {ancora} (use 'relativa' ou 'absoluta')")
        # Sem fuso a aritmetica com data_call (que sempre tem fuso) levanta
        # TypeError e vira 500. Erro leigo aqui, igual ao da data_hora da call.
        if previsto is not None and previsto.tzinfo is None:
            raise PlanoInvalido(
                f"O horario da macro '{macro.titulo}' precisa ter fuso horario "
                "(ex: 2026-08-03T07:30:00-03:00)."
            )
        if previsto is None and not manual:
            pela_regra = plano.get(macro.posicao)
            if pela_regra is not None and pela_regra.na_regra:
                # Excluida pela regra = previsto None (incluida=False ja vem sem horario)
                previsto = pela_regra.previsto_para
            else:
                previsto = calcular_previsto_para(macro, data_call)
        resultado.append(ItemSelecao(
            macro=macro,
            previsto_para=previsto,
            ja_enviada_manual=manual,
            ancora=ancora,
            offset_minutos=calcular_offset_minutos(data_call, previsto),
            template_personalizado=_texto_proprio(sel, macro),
        ))
    return resultado


def _texto_proprio(sel, macro: MacroCatalogo) -> str | None:
    """Texto proprio da call pra essa macro, ou None quando vale o catalogo.

    Conservador: texto igual ao do catalogo vira None (continua acompanhando
    correcoes do catalogo), e {link_call} so e aceito se o catalogo ja usa
    (a trava de "call sem link" e conferida contra o catalogo do funil).
    """
    texto = (getattr(sel, "texto_personalizado", None) or "").strip()
    if not texto or texto == (macro.template or "").strip():
        return None
    if "{link_call}" in texto and "{link_call}" not in (macro.template or ""):
        raise PlanoInvalido(
            f"O texto proprio da macro '{macro.titulo}' usa {{link_call}}, mas o "
            "texto original dela nao usa. Tire o campo ou edite a macro em Macros."
        )
    import re

    conhecidos = {"{nome_lead}", "{data_call}", "{hora_call}", "{contexto}", "{funil}", "{link_call}"}
    sobrando = sorted(set(re.findall(r"\{[a-z_]+\}", texto)) - conhecidos)
    if sobrando:
        raise PlanoInvalido(
            f"O texto proprio da macro '{macro.titulo}' tem campo que o sistema nao "
            f"preenche ({', '.join(sobrando)}) e ele chegaria assim pro lead. "
            "Use so os campos automaticos da lista."
        )
    return texto


def texto_proprio_do_lembrete(texto: str | None, tipo: str) -> str | None:
    """Texto proprio do lembrete no privado, ou None quando vale o padrao."""
    import re

    from app.services.lembrete_privado import regra as regra_lembrete

    limpo = (texto or "").strip()
    if not limpo or limpo == regra_lembrete.modelo_padrao(tipo).strip():
        return None
    sobrando = sorted(set(re.findall(r"\{[a-z_]+\}", limpo)) - {"{nome}", "{hora}"})
    if sobrando:
        qual = "da vespera" if tipo == "vespera" else "do dia da call"
        raise PlanoInvalido(
            f"O texto do lembrete {qual} tem campo que o sistema nao preenche "
            f"({', '.join(sobrando)}) e ele chegaria assim pro lead. "
            "Nos lembretes so valem {nome} e {hora}."
        )
    return limpo


def validar_horarios_do_cadastro(selecoes_pedidas, data_call: datetime) -> None:
    """Cadastro: horario escolhido a mao nao pode cair DEPOIS da call.

    Mensagem de antes da call saindo com a call ja rolando e erro de digitacao
    (dia errado), nunca intencao. A edicao de call ja barra isso; o cadastro nao.
    """
    for s in selecoes_pedidas or []:
        if getattr(s, "ja_enviada_manual", False) or s.previsto_para is None:
            continue
        if s.previsto_para.tzinfo is not None and s.previsto_para > data_call:
            raise PlanoInvalido(
                "Tem mensagem com horario marcado pra DEPOIS da call. Confira o dia "
                "e a hora de cada mensagem antes de salvar."
            )


def selecao_a_partir_do_banco(
    db: Session, call_id: uuid.UUID, nova_data_hora: datetime,
    *, data_hora_atual: datetime | None = None,
) -> list[ItemSelecao]:
    """Reconstroi a selecao atual da call, reprogramada pra `nova_data_hora`.

    E o caminho de quem edita SEM mandar a lista de macros (mnemosine, API):
    "adia a call em 2 dias" precisa mover a cadencia junto, e e aqui que a
    ancora paga o investimento. Macro 'relativa' anda com a call preservando a
    distancia que o gestor tinha escolhido ("3h antes" continua 3h antes);
    macro 'absoluta' fica no horario de relogio que ele travou.
    """
    linhas = list(
        db.scalars(
            select(CallMacroSelecionada)
            .where(
                CallMacroSelecionada.call_id == call_id,
                CallMacroSelecionada.desmarcada_em.is_(None),
            )
            .order_by(CallMacroSelecionada.posicao_snapshot)
        ).all()
    )
    # Data NAO mudou: a fila REAL manda (16/11/2026). A selecao guarda a
    # estimativa do cadastro, mas a entrada do lead no grupo e o backoff do
    # dispatcher reescrevem so `macro_agendada.previsto_para`. Partir da
    # estimativa velha fazia uma troca de link "reprogramar" mensagem que
    # ninguem tocou, ou bloquear com "horario ja vencido".
    # Data MUDOU: vale a ancora do cadastro, como sempre ("3h antes" continua
    # 3h antes). Andar pela fila ai carregaria pra data nova uma cadencia que
    # a redistribuicao espremeu nos ultimos minutos da data antiga.
    from app.models.macro_agendada import MacroAgendada

    mesma_data = data_hora_atual is not None and nova_data_hora == data_hora_atual
    fila = {
        m.macro_catalogo_id: m.previsto_para
        for m in db.scalars(
            select(MacroAgendada).where(
                MacroAgendada.call_id == call_id, MacroAgendada.estado == "pendente",
            )
        ).all()
    } if mesma_data else {}

    itens: list[ItemSelecao] = []
    for sel in linhas:
        macro = sel.macro
        if macro is None or not macro.ativo:
            continue
        na_fila = fila.get(sel.macro_catalogo_id)
        if na_fila is not None:
            previsto = na_fila
        elif sel.ancora == "absoluta" or sel.offset_minutos is None:
            previsto = sel.previsto_para_estimado
        else:
            previsto = aplicar_offset(nova_data_hora, sel.offset_minutos)
        itens.append(ItemSelecao(
            macro=macro,
            previsto_para=previsto,
            ja_enviada_manual=sel.ja_enviada_manual,
            ancora=sel.ancora,
            offset_minutos=calcular_offset_minutos(nova_data_hora, previsto),
        ))
    return itens


def calcular_offset_minutos(
    data_call: datetime, previsto_para: datetime | None,
) -> int | None:
    """Distancia em minutos entre a macro e a call ("3h antes" = 180).

    Positivo = antes da call. Guardar isso e o que permite adiar a call e
    reprogramar a cadencia inteira sem perder o ajuste manual de horario.
    """
    if previsto_para is None or data_call is None:
        return None
    return int((data_call - previsto_para).total_seconds() // 60)


def aplicar_offset(data_call: datetime, offset_minutos: int | None) -> datetime | None:
    """Inverso de `calcular_offset_minutos`: novo horario da call → novo horario da macro."""
    if offset_minutos is None or data_call is None:
        return None
    return data_call - timedelta(minutes=offset_minutos)
