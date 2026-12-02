"""Edicao de call agendada: monta o PLANO, e so depois aplica.

A decisao de design central desta feature (2026-07-31):

    Editar uma call nao e um UPDATE. E aplicar um plano que o gestor conferiu.

Por que: a call vive em 3 camadas (call → call_macro_selecionada →
macro_agendada) e a camada que dispara mensagem guarda o texto JA renderizado e
um horario ABSOLUTO. Um UPDATE ingenuo na camada 1 nao propaga nada: as
mensagens pendentes continuam com o texto velho e o horario velho, e o
dispatcher manda do jeito errado, em silencio. Foi exatamente o incidente que
originou o pedido.

Entao o fluxo e sempre:
    1. `montar_plano(...)`  — funcao PURA, nao escreve nada. Devolve, macro a
       macro, o que vai acontecer e por que, em portugues.
    2. o humano le e confirma.
    3. `aplicar_plano(...)` — reconciliacao cirurgica dentro da transacao ja
       travada, remontando o plano do zero pra garantir que o mundo nao mudou.

Invariantes que este modulo garante (nenhum depende de disciplina de quem chama):
    - macro `enviada` ou `enviada_manual` NUNCA e alterada, cancelada ou
      recriada. Mensagem que saiu no WhatsApp e irreversivel.
    - macro `falhou`, `descartada` ou `cancelada` automaticamente NAO ressuscita.
      Este e o defeito do `reset_pendentes` do generator (que faz DELETE fisico
      e recria a partir da selecao): ele ressuscitaria mensagem morta.
    - NENHUM DELETE de dado real. Sair da cadencia e sempre `estado='cancelada'`
      com motivo legivel; desmarcar e `desmarcada_em`.
    - toda pendente resultante fica na faixa (agora + 5min, call.data_hora).
      Fora disso o plano BLOQUEIA e explica, nunca grava em silencio.
    - todo texto pendente fica coerente com o estado FUTURO da call.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.call import Call
from app.models.call_macro_selecionada import CallMacroSelecionada
from app.models.lead import Lead
from app.models.macro_agendada import MacroAgendada
from app.services.call_plan import (
    ItemSelecao,
    MARGEM_MINIMA_MACRO,
    calcular_offset_minutos,
)
from app.services.template_renderer import TemplateRenderError, render_macro_template


# Estados de macro_agendada cujo desfecho JA aconteceu no mundo real: sao
# intocaveis pela edicao, em qualquer caminho.
ESTADOS_JA_SAIU = ("enviada", "enviada_manual")

# Estados que a edicao NAO ressuscita. 'falhou' entra aqui de proposito: o
# caminho legitimo de retry e o botao "enviar agora", que passa pelas guardas
# do dispatcher, nao uma reprogramacao silenciosa.
ESTADOS_ENCERRADOS = ("falhou", "descartada", "cancelada")

# Cortes que o ROBO fez por causa da data ANTIGA da call (lead entrou em cima da
# hora, lead nao entrou em 24h com a call na vespera, call ja tinha passado).
# Quando a data MUDA, o motivo do corte deixou de existir: essas mensagens
# voltam pra fila na data nova, aparecendo na previa como "entra na fila"
# (16/11/2026). Lista FECHADA de proposito: motivo desconhecido nunca
# ressuscita. Cancelamento do gestor, remocao em edicao anterior e 'falhou'
# continuam mortos em qualquer caso.
MOTIVOS_CORTE_AUTOMATICO = (
    "lead_nao_entrou_grupo_24h",
    "regra_distancia_",
    "cortada_pra_caber",
    # lead entrou em cima da hora (modos apertado e crunch da redistribuicao)
    "tempo_insuficiente_",
    "sem_espaco_antes_do_link_",
    "colado_na_call_",
    "call_ja_iniciou_em_",
    "obsoleta: call de",
)


def corte_automatico(m: MacroAgendada) -> bool:
    """True se a macro foi cortada pelo robo por causa da data da call."""
    if m.estado not in ("cancelada", "descartada"):
        return False
    motivo = m.motivo_descarte or ""
    return any(motivo.startswith(p) for p in MOTIVOS_CORTE_AUTOMATICO)


ACOES = (
    "ja_saiu",          # enviada/enviada_manual: aparece, nao muda
    "encerrada",        # falhou/descartada/cancelada: aparece, NAO ressuscita
    "intocada",         # pendente que continua identica
    "reprogramada",     # pendente com horario novo (texto pode ter mudado junto)
    "texto_atualizado",  # pendente so com texto novo
    "nova",             # vai nascer agora
    "cancelada_agora",  # pendente que sai da cadencia
    "registro_manual",  # nasce ja como enviada_manual (o gestor mandou no celular)
    "nao_cabe",         # bloqueio: horario impossivel ou template quebrado
)


# ── projecao do futuro (pra renderizar texto sem tocar o banco) ──────────

@dataclass(frozen=True)
class CallProjetada:
    """Como a call VAI ficar. Duck-type do que o template_renderer le."""

    data_hora: datetime
    funil: str
    funil_texto_livre: str | None
    contexto: str
    link_call: str | None


@dataclass(frozen=True)
class LeadProjetado:
    nome: str


# ── resultado ────────────────────────────────────────────────────────────

@dataclass
class MudancaCampo:
    campo: str
    rotulo: str
    antes: str | None
    depois: str | None


@dataclass
class Aviso:
    codigo: str
    mensagem: str
    exige_confirmacao: bool = True


@dataclass
class ItemPlano:
    macro_catalogo_id: uuid.UUID
    macro_agendada_id: uuid.UUID | None
    titulo: str
    fase: str
    posicao: int
    estado_atual: str | None
    acao: str
    horario_antes: datetime | None = None
    horario_depois: datetime | None = None
    texto_antes: str | None = None
    texto_depois: str | None = None
    motivo: str = ""


@dataclass
class PlanoEdicao:
    campos: list[MudancaCampo] = field(default_factory=list)
    macros: list[ItemPlano] = field(default_factory=list)
    bloqueios: list[str] = field(default_factory=list)
    avisos: list[Aviso] = field(default_factory=list)
    resumo: str = ""
    plano_token: str = ""

    @property
    def pode_salvar(self) -> bool:
        return not self.bloqueios

    @property
    def tem_efeito(self) -> bool:
        """Alguma coisa muda de fato? (evita gravar auditoria de no-op)"""
        if self.campos:
            return True
        return any(
            i.acao in ("reprogramada", "texto_atualizado", "nova", "cancelada_agora", "registro_manual")
            for i in self.macros
        )


# ── montagem do plano (PURA: nao escreve nada) ───────────────────────────

ROTULOS = {
    "lead_nome": "Nome do lead",
    "lead_numero": "WhatsApp do lead",
    "closer_id": "Closer",
    "data_hora": "Data e hora da call",
    "funil": "Funil",
    "funil_texto_livre": "Descrição do funil",
    "contexto": "Contexto",
    "link_call": "Link da call",
    "nome_grupo": "Nome do grupo",
    "observacao": "Observação do lead",
}


def montar_plano(
    db: Session,
    call: Call,
    lead: Lead,
    *,
    futuro: CallProjetada,
    lead_futuro: LeadProjetado,
    selecao_desejada: list[ItemSelecao],
    campos_alterados: list[MudancaCampo],
    avisos: list[Aviso] | None = None,
    agora: datetime | None = None,
) -> PlanoEdicao:
    """Monta o efeito exato da edicao sem escrever NADA no banco.

    `selecao_desejada` ja vem validada pelo `call_plan` (funil bate, macro
    ativa, sem id duplicado) e com o horario resolvido por macro.
    """
    agora = agora or datetime.now(timezone.utc)
    plano = PlanoEdicao(campos=list(campos_alterados), avisos=list(avisos or []))

    agendadas = list(
        db.scalars(
            select(MacroAgendada).where(MacroAgendada.call_id == call.id)
        ).all()
    )
    # Uma pendente no maximo por macro (indice unico parcial da migration 024).
    pendente_por_macro: dict[uuid.UUID, MacroAgendada] = {}
    ja_saiu_por_macro: dict[uuid.UUID, MacroAgendada] = {}
    # Terceiro balde, e o mais importante pra seguranca: macro cujo desfecho ja
    # foi decidido e NAO e envio (o gestor cancelou na mao, a redistribuicao
    # nao coube, o dispatcher descartou por obsolescencia, o envio falhou).
    # Sem este balde, a macro cairia em "nao tem pendente" e a edicao a
    # recriaria como pendente: a mensagem que ele proibiu sairia mesmo assim.
    encerrada_por_macro: dict[uuid.UUID, MacroAgendada] = {}
    # Macro com ALGUM desfecho que nao e corte automatico (cancelada a mao,
    # tirada em edicao, falhou): nunca renasce, mesmo que outra linha da mesma
    # macro tenha sido corte do robo.
    morta_de_vez: set[uuid.UUID] = set()
    data_mudou = not _mesmo_instante(call.data_hora, futuro.data_hora)
    for m in agendadas:
        if m.estado == "pendente":
            pendente_por_macro[m.macro_catalogo_id] = m
        elif m.estado in ESTADOS_JA_SAIU:
            ja_saiu_por_macro[m.macro_catalogo_id] = m
        elif m.estado in ESTADOS_ENCERRADOS:
            encerrada_por_macro[m.macro_catalogo_id] = m
            if not corte_automatico(m):
                morta_de_vez.add(m.macro_catalogo_id)

    desejadas = {item.macro.id: item for item in selecao_desejada}
    # Texto proprio desta call por macro (migration 032): vale no lugar do catalogo.
    proprio = _textos_proprios(db, call.id)

    limite_minimo = agora + MARGEM_MINIMA_MACRO
    editadas_a_mao: list[str] = []
    # O lead ja esta dentro do grupo? Muda duas coisas: boas-vindas nao renasce
    # (ele ja chegou) e mensagem vencida sairia no proximo ciclo.
    from app.models.grupo_whatsapp import GrupoWhatsapp

    grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call.id))
    lead_no_grupo = grupo is not None and grupo.entrou_em is not None
    atrasadas = 0

    for item in selecao_desejada:
        macro = item.macro
        ja_saiu = ja_saiu_por_macro.get(macro.id)
        pendente = pendente_por_macro.get(macro.id)
        encerrada = encerrada_por_macro.get(macro.id)

        # Desfecho ja decidido e nao e envio: a edicao NUNCA ressuscita. Sem
        # pendente viva, isso aqui vira so uma linha explicativa no plano.
        renasce = (
            encerrada is not None
            and data_mudou
            and macro.id not in morta_de_vez
            and not item.ja_enviada_manual
        )
        # Renascer tem que caber SEM risco. Se nao cabe, nao bloqueia a edicao
        # (era a auditoria de 16/11: remarcar pelo operador travava): a
        # mensagem so continua fora, com o porque escrito.
        nao_renasce_porque: str | None = None
        horario_forcado: datetime | None = None
        if renasce and ja_saiu is None and pendente is None:
            primeira = macro.posicao == 1
            if primeira and lead_no_grupo:
                nao_renasce_porque = (
                    "O robô tinha cortado essa boas-vindas e o lead já está no grupo. "
                    "Ela não volta sozinha (sairia fora de hora). Se quiser, mande pela tela da call."
                )
            elif primeira:
                # Convencao da boas-vindas: o horario gravado e so um marcador,
                # ela sai quando o lead entrar (a redistribuicao reposiciona).
                horario_forcado = futuro.data_hora
            elif (
                item.previsto_para is None
                or item.previsto_para <= limite_minimo
                or item.previsto_para > futuro.data_hora
            ):
                nao_renasce_porque = (
                    "O robô tinha cortado essa mensagem pela data antiga, e o horário dela "
                    "não cabe na data nova. Continua fora da fila."
                )
            if nao_renasce_porque:
                renasce = False
        if ja_saiu is None and pendente is None and encerrada is not None and not renasce:
            plano.macros.append(ItemPlano(
                macro_catalogo_id=macro.id,
                macro_agendada_id=encerrada.id,
                titulo=macro.titulo, fase=macro.fase, posicao=macro.posicao,
                estado_atual=encerrada.estado, acao="encerrada",
                horario_antes=encerrada.previsto_para,
                texto_antes=encerrada.texto_renderizado,
                motivo=nao_renasce_porque or _motivo_encerrada(encerrada),
            ))
            continue

        if ja_saiu is not None:
            plano.macros.append(ItemPlano(
                macro_catalogo_id=macro.id,
                macro_agendada_id=ja_saiu.id,
                titulo=macro.titulo, fase=macro.fase, posicao=macro.posicao,
                estado_atual=ja_saiu.estado, acao="ja_saiu",
                horario_antes=ja_saiu.previsto_para,
                horario_depois=ja_saiu.previsto_para,
                texto_antes=ja_saiu.texto_renderizado,
                texto_depois=ja_saiu.texto_renderizado,
                motivo=(
                    "Já foi enviada no grupo. Mensagem que saiu no WhatsApp não "
                    "dá pra desfazer nem reescrever."
                    if ja_saiu.estado == "enviada"
                    else "Registrada como enviada por você no celular. Só histórico."
                ),
            ))
            continue

        # Registro historico do que o gestor mandou na mao: nasce ja resolvido.
        if item.ja_enviada_manual:
            if pendente is not None:
                # Estava programada e virou "eu ja mandei": a pendente sai da fila.
                plano.macros.append(ItemPlano(
                    macro_catalogo_id=macro.id, macro_agendada_id=pendente.id,
                    titulo=macro.titulo, fase=macro.fase, posicao=macro.posicao,
                    estado_atual=pendente.estado, acao="cancelada_agora",
                    horario_antes=pendente.previsto_para,
                    texto_antes=pendente.texto_renderizado,
                    motivo="Você marcou que já mandou essa no celular, então o robô não vai mandar de novo.",
                ))
            else:
                plano.macros.append(ItemPlano(
                    macro_catalogo_id=macro.id, macro_agendada_id=None,
                    titulo=macro.titulo, fase=macro.fase, posicao=macro.posicao,
                    estado_atual=None, acao="registro_manual",
                    motivo="Entra só no histórico da call. O robô nunca vai enviar essa.",
                ))
            continue

        # Texto do futuro
        try:
            texto_novo = render_macro_template(proprio.get(macro.id) or macro.template, futuro, lead_futuro)
        except TemplateRenderError as e:
            plano.macros.append(ItemPlano(
                macro_catalogo_id=macro.id,
                macro_agendada_id=pendente.id if pendente else None,
                titulo=macro.titulo, fase=macro.fase, posicao=macro.posicao,
                estado_atual=pendente.estado if pendente else None,
                acao="nao_cabe",
                horario_antes=pendente.previsto_para if pendente else None,
                texto_antes=pendente.texto_renderizado if pendente else None,
                motivo=f"Não dá pra montar o texto: {e.motivo}",
            ))
            plano.bloqueios.append(
                f"A mensagem '{macro.titulo}' usa o link da call, e a call ficaria sem link."
                if "link_call" in e.motivo
                else f"A mensagem '{macro.titulo}' não pode ser montada: {e.motivo}"
            )
            continue

        novo_horario = horario_forcado or item.previsto_para
        if novo_horario is None:
            plano.macros.append(ItemPlano(
                macro_catalogo_id=macro.id,
                macro_agendada_id=pendente.id if pendente else None,
                titulo=macro.titulo, fase=macro.fase, posicao=macro.posicao,
                estado_atual=pendente.estado if pendente else None,
                acao="nao_cabe", texto_depois=texto_novo,
                motivo="Essa mensagem está sem horário definido.",
            ))
            plano.bloqueios.append(
                f"A mensagem '{macro.titulo}' está sem horário. Escolha um horário ou desmarque ela."
            )
            continue

        # Pendente que ja venceu e NAO esta sendo movida (lead ainda fora do
        # grupo, M2 da antevespera que passou): nao e bloqueio, e o mundo como
        # esta. Fica como esta e a redistribuicao da entrada decide. So
        # bloqueia horario que a edicao esta MUDANDO pro passado (QA 05/11/2026:
        # ate trocar o link ficava impossivel).
        vencida_intocada = (
            pendente is not None
            and pendente.previsto_para is not None
            and _mesmo_instante(pendente.previsto_para, novo_horario)
        )
        # Pendente que JA estava vencida esperando o lead ENTRAR no grupo e
        # continuaria vencida: nao e a edicao que a joga pro passado, entao nao
        # e bloqueio. Fica no horario que ja tinha (o texto ainda e
        # atualizado) e a redistribuicao da entrada decide. Sem isto, remarcar
        # uma call cujo lead ainda nao entrou travava na boas-vindas
        # (16/11/2026). So vale com o lead FORA do grupo: com ele dentro, uma
        # vencida sairia no proximo ciclo, e ai o bloqueio antigo continua
        # forcando a decisao.
        if (
            not vencida_intocada
            and pendente is not None
            and not lead_no_grupo
            and novo_horario <= limite_minimo
            and _vencida(pendente.previsto_para, agora)
        ):
            novo_horario = pendente.previsto_para
            vencida_intocada = True
        if novo_horario <= limite_minimo and not vencida_intocada:
            plano.macros.append(ItemPlano(
                macro_catalogo_id=macro.id,
                macro_agendada_id=pendente.id if pendente else None,
                titulo=macro.titulo, fase=macro.fase, posicao=macro.posicao,
                estado_atual=pendente.estado if pendente else None,
                acao="nao_cabe",
                horario_antes=pendente.previsto_para if pendente else None,
                horario_depois=novo_horario, texto_depois=texto_novo,
                motivo="Esse horário já passou (ou está a menos de 5 minutos daqui).",
            ))
            plano.bloqueios.append(
                f"A mensagem '{macro.titulo}' ficaria com horário já vencido. "
                "Escolha um horário mais pra frente ou desmarque ela."
            )
            continue

        if novo_horario > futuro.data_hora:
            plano.macros.append(ItemPlano(
                macro_catalogo_id=macro.id,
                macro_agendada_id=pendente.id if pendente else None,
                titulo=macro.titulo, fase=macro.fase, posicao=macro.posicao,
                estado_atual=pendente.estado if pendente else None,
                acao="nao_cabe",
                horario_antes=pendente.previsto_para if pendente else None,
                horario_depois=novo_horario, texto_depois=texto_novo,
                motivo="Esse horário é DEPOIS da call.",
            ))
            plano.bloqueios.append(
                f"A mensagem '{macro.titulo}' sairia depois da call. "
                "O robô descartaria ela e o lead nunca receberia."
            )
            continue

        if pendente is None:
            plano.macros.append(ItemPlano(
                macro_catalogo_id=macro.id, macro_agendada_id=None,
                titulo=macro.titulo, fase=macro.fase, posicao=macro.posicao,
                estado_atual=None, acao="nova",
                horario_depois=novo_horario, texto_depois=texto_novo,
                motivo=(
                    "O robô tinha cortado essa mensagem por causa da data antiga. "
                    "Com a data nova ela volta pra fila."
                    if renasce else "Mensagem nova, entra na fila."
                ),
            ))
            continue

        mudou_horario = not _mesmo_instante(pendente.previsto_para, novo_horario)
        mudou_texto = pendente.texto_renderizado != texto_novo
        if mudou_texto and pendente.macro_catalogo_versao == macro.versao:
            # Mesmo catalogo e o texto da fila nao bate com o texto padrao dos
            # dados ATUAIS: alguem editou essa mensagem a mao. A edicao da call
            # reescreve pelo padrao, entao isso precisa de um OK explicito.
            try:
                padrao_atual = render_macro_template(proprio.get(macro.id) or macro.template, call, lead)
            except TemplateRenderError:
                padrao_atual = None
            if padrao_atual is not None and pendente.texto_renderizado != padrao_atual:
                editadas_a_mao.append(macro.titulo)
        atrasada = _vencida(novo_horario, agora)
        if atrasada:
            atrasadas += 1
        if atrasada:
            acao = "texto_atualizado" if mudou_texto else "intocada"
            motivo = (
                (
                    "Está atrasada. Sai logo que os envios voltarem."
                    if call.envios_pausados_em is not None
                    else "Está atrasada. Sai em instantes, no próximo ciclo do robô."
                )
                if lead_no_grupo
                else "Está esperando o lead entrar no grupo. Quando ele entrar, o Nous reorganiza o horário."
            )
        elif not mudou_horario and not mudou_texto:
            acao, motivo = "intocada", "Continua igual."
        elif mudou_horario:
            acao = "reprogramada"
            motivo = (
                "Vai sair em outro horário, com o texto atualizado."
                if mudou_texto else "Vai sair em outro horário."
            )
        else:
            acao, motivo = "texto_atualizado", "Mesmo horário, texto atualizado com os dados novos."

        plano.macros.append(ItemPlano(
            macro_catalogo_id=macro.id, macro_agendada_id=pendente.id,
            titulo=macro.titulo, fase=macro.fase, posicao=macro.posicao,
            estado_atual=pendente.estado, acao=acao,
            horario_antes=pendente.previsto_para, horario_depois=novo_horario,
            texto_antes=pendente.texto_renderizado, texto_depois=texto_novo,
            motivo=motivo,
        ))

    # Pendentes que saem da cadencia (desmarcadas)
    for macro_id, pendente in pendente_por_macro.items():
        if macro_id in desejadas:
            continue
        macro = pendente.macro
        plano.macros.append(ItemPlano(
            macro_catalogo_id=macro_id, macro_agendada_id=pendente.id,
            titulo=macro.titulo if macro else "?",
            fase=macro.fase if macro else "?",
            posicao=macro.posicao if macro else 99,
            estado_atual=pendente.estado, acao="cancelada_agora",
            horario_antes=pendente.previsto_para,
            texto_antes=pendente.texto_renderizado,
            motivo="Você desmarcou essa mensagem. Ela não vai mais sair.",
        ))

    # Enviadas de macros que nao estao mais selecionadas: continuam no historico
    for macro_id, enviada in ja_saiu_por_macro.items():
        if macro_id in desejadas:
            continue
        macro = enviada.macro
        plano.macros.append(ItemPlano(
            macro_catalogo_id=macro_id, macro_agendada_id=enviada.id,
            titulo=macro.titulo if macro else "?",
            fase=macro.fase if macro else "?",
            posicao=macro.posicao if macro else 99,
            estado_atual=enviada.estado, acao="ja_saiu",
            horario_antes=enviada.previsto_para,
            horario_depois=enviada.previsto_para,
            texto_antes=enviada.texto_renderizado,
            texto_depois=enviada.texto_renderizado,
            motivo="Já saiu. Desmarcar agora não apaga o que o lead já recebeu.",
        ))

    if editadas_a_mao:
        nomes = ", ".join(f"'{t}'" for t in editadas_a_mao)
        plano.avisos.append(Aviso(
            codigo="texto_editado_a_mao",
            mensagem=(
                f"Você tinha editado à mão o texto de: {nomes}. Ao salvar, o texto volta "
                "pro padrão da macro com os dados novos. Se quiser o seu texto de volta, "
                "edite a mensagem de novo depois de salvar."
            ),
        ))

    if atrasadas and lead_no_grupo and call.envios_pausados_em is not None:
        plano.avisos.append(Aviso(
            codigo="atrasadas_saem_ao_religar",
            mensagem=(
                f"Esta call tem {atrasadas} mensagem(ns) atrasada(s) por causa da pausa. "
                "Se os envios forem religados, elas saem em seguida, uma atrás da outra. "
                "Cancele antes, na tela da call, as que não fizerem mais sentido."
            ),
        ))

    plano.macros.sort(key=lambda i: (i.horario_depois or i.horario_antes or datetime.max.replace(tzinfo=timezone.utc), i.posicao))
    plano.resumo = _resumir(plano, call, futuro)
    plano.plano_token = calcular_token(db, call, plano)
    return plano


def _textos_proprios(db: Session, call_id) -> dict:
    """macro_catalogo_id -> texto proprio da call (so as selecoes vivas que tem)."""
    linhas = db.execute(
        select(
            CallMacroSelecionada.macro_catalogo_id,
            CallMacroSelecionada.template_personalizado,
        ).where(
            CallMacroSelecionada.call_id == call_id,
            CallMacroSelecionada.desmarcada_em.is_(None),
            CallMacroSelecionada.template_personalizado.is_not(None),
        )
    ).all()
    return {macro_id: texto for macro_id, texto in linhas}


def _vencida(quando: datetime, agora: datetime) -> bool:
    if quando.tzinfo is None:
        quando = quando.replace(tzinfo=timezone.utc)
    return quando <= agora


def _mesmo_instante(a: datetime, b: datetime) -> bool:
    """Compara dois horarios tolerando o sqlite dos testes (sem fuso)."""
    if a.tzinfo is None:
        a = a.replace(tzinfo=timezone.utc)
    if b.tzinfo is None:
        b = b.replace(tzinfo=timezone.utc)
    return a == b


def _motivo_encerrada(m: MacroAgendada) -> str:
    """Explica, em portugues, por que essa mensagem nao volta pra fila sozinha."""
    if m.motivo_descarte == "cancelada_manualmente_pelo_gestor":
        return (
            "Você cancelou essa mensagem. Editar a call não desfaz esse cancelamento: "
            "ela continua fora da fila."
        )
    if m.motivo_descarte == "removida_na_edicao":
        return "Você tirou essa mensagem da cadência numa edição anterior. Continua fora."
    if m.estado == "falhou":
        return (
            "O envio dessa mensagem falhou antes. Ela não é reprogramada sozinha "
            "(pode ter chegado no lead mesmo assim): use o botão de enviar agora, na call, se quiser tentar de novo."
        )
    return (
        f"Essa mensagem já foi encerrada antes ({m.estado}) e não volta pra fila sozinha. "
        f"Motivo registrado: {m.motivo_descarte or 'sem motivo'}."
    )


def _fmt(dt: datetime | None) -> str:
    if dt is None:
        return "sem horário"
    return dt.astimezone().strftime("%d/%m às %Hh%M")


def _resumir(plano: PlanoEdicao, call: Call, futuro: CallProjetada) -> str:
    partes: list[str] = []
    if call.data_hora != futuro.data_hora:
        partes.append(
            f"Você vai mover a call de {_fmt(call.data_hora)} para {_fmt(futuro.data_hora)}."
        )
    outros = [c.rotulo for c in plano.campos if c.campo != "data_hora"]
    if outros:
        partes.append("Muda também: " + ", ".join(outros).lower() + ".")

    contagem: dict[str, int] = {}
    for i in plano.macros:
        contagem[i.acao] = contagem.get(i.acao, 0) + 1

    def frase(n: int, singular: str, plural: str) -> str:
        return f"{n} {singular}" if n == 1 else f"{n} {plural}"

    if contagem.get("ja_saiu"):
        n = contagem["ja_saiu"]
        partes.append(frase(n, "mensagem já saiu e não muda", "mensagens já saíram e não mudam") + ".")
    if contagem.get("reprogramada"):
        n = contagem["reprogramada"]
        partes.append(frase(n, "mensagem vai ser reprogramada", "mensagens vão ser reprogramadas") + ".")
    if contagem.get("texto_atualizado"):
        n = contagem["texto_atualizado"]
        partes.append(frase(n, "mensagem vai ser reescrita", "mensagens vão ser reescritas") + ".")
    if contagem.get("encerrada"):
        n = contagem["encerrada"]
        partes.append(frase(
            n, "mensagem encerrada antes continua fora da fila",
            "mensagens encerradas antes continuam fora da fila",
        ) + ".")
    if contagem.get("nova"):
        n = contagem["nova"]
        partes.append(frase(n, "mensagem nova entra na fila", "mensagens novas entram na fila") + ".")
    if contagem.get("cancelada_agora"):
        n = contagem["cancelada_agora"]
        partes.append(frase(n, "mensagem vai ser cancelada", "mensagens vão ser canceladas") + ".")
    if plano.bloqueios:
        partes.append(f"{len(plano.bloqueios)} problema(s) impedem salvar.")
    if not partes:
        partes.append("Nada muda com essas alterações.")
    return " ".join(partes)


# ── token de efeito ──────────────────────────────────────────────────────

def calcular_token(db: Session, call: Call, plano: PlanoEdicao) -> str:
    """Assina o MUNDO + o EFEITO. Serve a dois propositos ao mesmo tempo.

    Se o mundo mudou entre ver e salvar (o dispatcher enviou uma macro nesse
    meio tempo), a assinatura do mundo muda. Se o payload enviado no PATCH e
    diferente do que foi conferido no preview, a assinatura do efeito muda.
    Nos dois casos o PATCH recusa com 409 e pede pra conferir de novo, que e
    a unica forma de garantir que o gestor aprovou exatamente o que vai valer.
    """
    agendadas = list(
        db.execute(
            select(
                MacroAgendada.id, MacroAgendada.estado, MacroAgendada.previsto_para,
                MacroAgendada.texto_renderizado,
            )
            .where(MacroAgendada.call_id == call.id)
            .order_by(MacroAgendada.id)
        ).all()
    )
    mundo = [
        {
            "id": str(r[0]), "estado": r[1],
            "previsto": r[2].isoformat() if r[2] else None,
            "texto": hashlib.sha1((r[3] or "").encode()).hexdigest()[:12],
        }
        for r in agendadas
    ]
    efeito = [
        {
            "macro": str(i.macro_catalogo_id), "acao": i.acao,
            "quando": i.horario_depois.isoformat() if i.horario_depois else None,
            "texto": hashlib.sha1((i.texto_depois or "").encode()).hexdigest()[:12],
        }
        for i in plano.macros
    ]
    campos = [
        {"campo": c.campo, "depois": c.depois} for c in plano.campos
    ]
    bruto = json.dumps(
        {
            "call": str(call.id),
            "call_updated_at": call.updated_at.isoformat() if call.updated_at else None,
            "mundo": mundo, "efeito": efeito, "campos": campos,
            "bloqueios": plano.bloqueios,
        },
        sort_keys=True, ensure_ascii=False,
    )
    return hashlib.sha256(bruto.encode()).hexdigest()


# ── aplicacao (escreve; chamar SO dentro da transacao ja travada) ────────

def aplicar_plano(
    db: Session,
    call: Call,
    *,
    plano: PlanoEdicao,
    selecao_desejada: list[ItemSelecao],
    futuro: CallProjetada,
    lead_futuro: LeadProjetado,
) -> dict:
    """Aplica o plano por reconciliacao cirurgica. NAO commita (quem chama decide).

    Nunca DELETE, nunca ressuscita, nunca toca o que ja saiu.
    """
    if plano.bloqueios:
        raise ValueError("aplicar_plano chamado com plano bloqueado")

    contagem = {"reprogramadas": 0, "novas": 0, "canceladas": 0, "registros_manuais": 0}

    desejadas = {item.macro.id: item for item in selecao_desejada}

    # 1) call_macro_selecionada: upsert das desejadas, soft-unselect do resto
    existentes_sel = list(
        db.scalars(
            select(CallMacroSelecionada).where(CallMacroSelecionada.call_id == call.id)
        ).all()
    )
    sel_por_macro = {s.macro_catalogo_id: s for s in existentes_sel}

    # A selecao guarda o horario que VALEU no plano, nao o que foi pedido.
    # Pedido que o plano nao usou (mensagem que seguiu encerrada, vencida que
    # ficou onde estava) nao pode virar a ancora da proxima remarcacao: o
    # operador derivaria dali um horario que nunca existiu (auditoria 16/11).
    do_plano = {
        i.macro_catalogo_id: i for i in plano.macros
        if i.acao in ("intocada", "texto_atualizado", "reprogramada", "nova", "encerrada")
    }
    for macro_id, item in desejadas.items():
        sel = sel_por_macro.get(macro_id)
        no_plano = do_plano.get(macro_id)
        manter_ancora = no_plano is not None and no_plano.acao == "encerrada"
        valeu = (
            no_plano.horario_depois
            if no_plano is not None and no_plano.horario_depois is not None
            else item.previsto_para
        )
        offset = calcular_offset_minutos(futuro.data_hora, valeu)
        if sel is None:
            db.add(CallMacroSelecionada(
                call_id=call.id,
                macro_catalogo_id=macro_id,
                posicao_snapshot=item.macro.posicao,
                previsto_para_estimado=None if manter_ancora else valeu,
                ja_enviada_manual=item.ja_enviada_manual,
                ancora=item.ancora,
                offset_minutos=None if manter_ancora else offset,
            ))
        else:
            sel.posicao_snapshot = item.macro.posicao
            if not manter_ancora:
                sel.previsto_para_estimado = valeu
                sel.offset_minutos = offset
            sel.ja_enviada_manual = item.ja_enviada_manual
            sel.ancora = item.ancora
            sel.desmarcada_em = None

    agora = datetime.now(timezone.utc)
    for macro_id, sel in sel_por_macro.items():
        if macro_id not in desejadas and sel.desmarcada_em is None:
            sel.desmarcada_em = agora

    # 2) macro_agendada: uma acao por item do plano
    for item in plano.macros:
        if item.acao in ("ja_saiu", "encerrada", "intocada", "nao_cabe"):
            continue

        if item.acao == "cancelada_agora":
            m = db.get(MacroAgendada, item.macro_agendada_id)
            # Re-checagem DENTRO do lock: se o dispatcher enviou entre o preview
            # e agora, o estado nao e mais 'pendente' e a linha fica intacta.
            if m is not None and m.estado == "pendente":
                m.estado = "cancelada"
                m.motivo_descarte = "removida_na_edicao"
                contagem["canceladas"] += 1
            continue

        if item.acao in ("reprogramada", "texto_atualizado"):
            m = db.get(MacroAgendada, item.macro_agendada_id)
            if m is not None and m.estado == "pendente":
                m.previsto_para = item.horario_depois
                m.texto_renderizado = item.texto_depois
                # Zera o contador de falhas tecnicas: e uma mensagem nova na
                # pratica, nao merece herdar o backoff da anterior.
                m.tentativas_envio = 0
                m.erro_ultimo_envio = None
                contagem["reprogramadas"] += 1
            continue

        sel_item = desejadas.get(item.macro_catalogo_id)
        if sel_item is None:
            continue

        if item.acao == "registro_manual":
            try:
                _sel = sel_por_macro.get(item.macro_catalogo_id)
                _tpl = (_sel.template_personalizado if _sel else None) or sel_item.macro.template
                texto = render_macro_template(_tpl, futuro, lead_futuro)
            except TemplateRenderError:
                texto = sel_item.macro.template
            db.add(MacroAgendada(
                call_id=call.id,
                macro_catalogo_id=item.macro_catalogo_id,
                macro_catalogo_versao=sel_item.macro.versao,
                texto_renderizado=texto,
                previsto_para=agora,
                enviado_em=None,
                estado="enviada_manual",
            ))
            contagem["registros_manuais"] += 1
            continue

        if item.acao == "nova":
            db.add(MacroAgendada(
                call_id=call.id,
                macro_catalogo_id=item.macro_catalogo_id,
                macro_catalogo_versao=sel_item.macro.versao,
                texto_renderizado=item.texto_depois,
                previsto_para=item.horario_depois,
                estado="pendente",
            ))
            contagem["novas"] += 1

    db.flush()
    return contagem


def plano_para_json(plano: PlanoEdicao) -> dict:
    """Serializa o plano pra guardar em call_edicao.plano (JSONB)."""
    return {
        "resumo": plano.resumo,
        "campos": [
            {"campo": c.campo, "rotulo": c.rotulo, "antes": c.antes, "depois": c.depois}
            for c in plano.campos
        ],
        "macros": [
            {
                "macro_catalogo_id": str(i.macro_catalogo_id),
                "macro_agendada_id": str(i.macro_agendada_id) if i.macro_agendada_id else None,
                "titulo": i.titulo,
                "acao": i.acao,
                "estado_atual": i.estado_atual,
                "horario_antes": i.horario_antes.isoformat() if i.horario_antes else None,
                "horario_depois": i.horario_depois.isoformat() if i.horario_depois else None,
                "motivo": i.motivo,
            }
            for i in plano.macros
        ],
        "avisos": [{"codigo": a.codigo, "mensagem": a.mensagem} for a in plano.avisos],
    }
