"""Geracao de macro_agendada a partir de call_macro_selecionada.

Quando uma call esta com grupo criado, este service le todas as macros
selecionadas pela UI e gera as macro_agendada correspondentes — com:
- texto renderizado a partir do template (placeholders preenchidos)
- previsto_para definitivo (vem do call_macro_selecionada.previsto_para_estimado,
  que pode ter sido editado pelo gestor na UI)
- estado=pendente

Idempotencia:
- Se a call ja tem QUALQUER macro_agendada (mesmo falhou/cancelada), nao
  regenera automaticamente. Pra forcar regeneracao, caller passa
  reset_pendentes=True (deleta pendentes antes de gerar).
- Regeracao com o lead ja no grupo (grupo.entrou_em preenchido) reancora a
  cadencia via redistribuir_apos_entrada: as pendentes renascem com o
  previsto_para original (no passado, apos o cancelamento da vespera) e o
  dispatcher despejaria tudo em rajada.

Macros que nao geram macro_agendada (pulagem):
- Macro sem previsto_para definido (nem na selecao nem no calculo). Desde
  22/10/2026 a selecao sem horario das posicoes 1 a 6 pega o horario da regra
  pela distancia (`regra_cadencia`); so e pulada quando a regra a deixa de
  fora, com o motivo dela no relatorio.
- Template falha na renderizacao ({link_call} sem link)
- Macro do catalogo arquivada entre a selecao e a geracao
Cada pulagem volta em RelatorioGeracao.puladas com motivo.

Esta fatia NAO envia mensagens — so escreve macro_agendada no banco.
Dispatcher (proxima sub-fatia 5b) e quem dispara.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.call import Call
from app.models.call_macro_selecionada import CallMacroSelecionada
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.macro_agendada import MacroAgendada
from app.models.macro_catalogo import MacroCatalogo
from app.services.scheduler.redistribuicao import redistribuir_apos_entrada
from app.services.template_renderer import TemplateRenderError, render_macro_template


logger = logging.getLogger("nous.scheduler.generator")


@dataclass
class MacroPulada:
    macro_catalogo_id: uuid.UUID
    titulo: str
    motivo: str


@dataclass
class RelatorioGeracao:
    call_id: uuid.UUID
    geradas: list[uuid.UUID] = field(default_factory=list)
    puladas: list[MacroPulada] = field(default_factory=list)
    ja_existiam: bool = False
    erro: str | None = None


def gerar_macros_agendadas(
    call_id: uuid.UUID,
    db: Session | None = None,
    *,
    reset_pendentes: bool = False,
) -> RelatorioGeracao:
    """Gera macro_agendada pra todas as macros selecionadas da call.

    reset_pendentes=True: apaga macro_agendada com estado=pendente antes
    de gerar. Util quando gestor editou a selecao depois da primeira geracao.
    Macros enviadas/falhou/cancelada NUNCA sao apagadas (historico sagrado).
    """
    own_db = db is None
    if own_db:
        db = SessionLocal()
    try:
        return _executar(db, call_id, reset_pendentes=reset_pendentes)
    finally:
        if own_db:
            db.close()


def _executar(db: Session, call_id: uuid.UUID, *, reset_pendentes: bool) -> RelatorioGeracao:
    rel = RelatorioGeracao(call_id=call_id)

    call = db.get(Call, call_id)
    if not call:
        rel.erro = "call nao encontrada"
        return rel

    existentes = list(
        db.scalars(
            select(MacroAgendada).where(MacroAgendada.call_id == call_id)
        ).all()
    )

    if existentes and not reset_pendentes:
        rel.ja_existiam = True
        rel.geradas = [m.id for m in existentes if m.estado == "pendente"]
        logger.info(
            "generator.idempotente call=%s ja_tem=%d (skip)", call_id, len(existentes),
        )
        return rel

    # Texto editado a mao por macro (regeracao preserva, QA 05/11/2026): a
    # pendente antiga vira 'cancelada' (nunca DELETE: historico sagrado) e,
    # quando o texto dela difere do que o catalogo renderizaria, a nova herda
    # esse texto (foi o gestor que mudou, ex. endereco do escritorio).
    texto_editado: dict = {}
    if reset_pendentes and existentes:
        n_reset = 0
        for m in existentes:
            if m.estado != "pendente":
                continue
            texto_editado[m.macro_catalogo_id] = (m.texto_renderizado, m.macro_catalogo_versao)
            m.estado = "cancelada"
            m.motivo_descarte = "regerada: substituida por uma macro nova"
            n_reset += 1
        db.flush()
        logger.info("generator.reset_pendentes call=%s canceladas=%d", call_id, n_reset)

    # Macros com desfecho JA RESOLVIDO sobrevivem ao reset (que apaga so as
    # pendentes) — sem este set, a regeracao recriaria como pendente uma macro
    # ja enviada (mensagem DUPLICADA no grupo) ou cancelada pelo gestor no
    # botao "Cancelar" (mensagem que ele proibiu sairia mesmo assim; revisao
    # adversarial 2026-07-11). 'falhou' fica FORA de proposito: regerar e o
    # caminho legitimo de retry. 'cancelada' por outros motivos (redistribuicao,
    # timeout de entrada) tambem fica fora — so a cancelada explicitamente pelo
    # humano e sagrada.
    ja_resolvidas = {
        m.macro_catalogo_id
        for m in existentes
        if m.estado in ("enviada_manual", "enviada")
        or (m.estado == "cancelada" and m.motivo_descarte == "cancelada_manualmente_pelo_gestor")
    }

    # desmarcada_em IS NULL (migration 024): macro que o gestor tirou da
    # cadencia numa edicao NAO volta a nascer quando o grupo for criado. A linha
    # continua no banco (a escolha e historico), mas nao gera envio.
    selecoes = list(
        db.scalars(
            select(CallMacroSelecionada)
            .where(
                CallMacroSelecionada.call_id == call_id,
                CallMacroSelecionada.desmarcada_em.is_(None),
            )
            .order_by(CallMacroSelecionada.posicao_snapshot)
        ).all()
    )

    if not selecoes:
        logger.info("generator.sem_selecoes call=%s — nada a gerar", call_id)
        return rel

    lead = call.lead
    plano_cache: dict = {}

    for sel in selecoes:
        macro = db.get(MacroCatalogo, sel.macro_catalogo_id)
        if not macro:
            rel.puladas.append(MacroPulada(
                macro_catalogo_id=sel.macro_catalogo_id,
                titulo="?",
                motivo="macro do catalogo nao existe mais",
            ))
            continue

        if not macro.ativo:
            rel.puladas.append(MacroPulada(
                macro_catalogo_id=macro.id,
                titulo=macro.titulo,
                motivo="macro foi arquivada apos a selecao",
            ))
            continue

        if macro.id in ja_resolvidas:
            # Desfecho ja resolvido nesta call (enviada, enviada_manual ou
            # cancelada pelo gestor): NAO recriar pendente. Vai no relatorio
            # pra ficar visivel na UI, nunca silencioso.
            rel.puladas.append(MacroPulada(
                macro_catalogo_id=macro.id,
                titulo=macro.titulo,
                motivo="ja resolvida nesta call (enviada ou cancelada por voce) — nao regerada",
            ))
            continue

        if sel.ja_enviada_manual:
            # Registro historico: o gestor ja mandou essa macro pelo celular
            # dele ANTES de cadastrar a call. Nasce em 'enviada_manual' —
            # invisivel ao dispatcher (que filtra estado='pendente'), nunca
            # transiciona, nunca dispara. previsto_para recebe "agora" so
            # porque a coluna e NOT NULL; enviado_em fica NULL (honesto: nao
            # sabemos quando ele mandou).
            try:
                texto = render_macro_template(getattr(sel, "template_personalizado", None) or macro.template, call, lead)
            except TemplateRenderError:
                # Render falhou (ex: {link_call} sem link)? Nao importa: essa
                # linha jamais sera enviada — o template cru na timeline vale
                # mais que apagar a macro da historia da call.
                texto = macro.template
            ag = MacroAgendada(
                call_id=call.id,
                macro_catalogo_id=macro.id,
                macro_catalogo_versao=macro.versao,
                texto_renderizado=texto,
                previsto_para=datetime.now(timezone.utc),
                enviado_em=None,
                estado="enviada_manual",
            )
            db.add(ag)
            db.flush()
            rel.geradas.append(ag.id)
            continue

        previsto = sel.previsto_para_estimado
        if not previsto:
            previsto, motivo_regra = _horario_pela_regra(db, call, macro, selecoes, plano_cache)
            if not previsto:
                motivo = motivo_regra or "sem horario definido, abra a call e configure"
                logger.info(
                    "generator.pulada_sem_horario call=%s posicao=%s motivo=%s",
                    call_id, macro.posicao, motivo,
                )
                rel.puladas.append(MacroPulada(
                    macro_catalogo_id=macro.id,
                    titulo=macro.titulo,
                    motivo=motivo,
                ))
                continue

        try:
            # Texto proprio desta call (migration 032) vence o do catalogo.
            texto = render_macro_template(getattr(sel, "template_personalizado", None) or macro.template, call, lead)
        except TemplateRenderError as e:
            rel.puladas.append(MacroPulada(
                macro_catalogo_id=macro.id,
                titulo=macro.titulo,
                motivo=f"erro de template: {e.motivo}",
            ))
            continue
        anterior = texto_editado.get(macro.id)
        # So preserva se o CATALOGO nao mudou de versao desde a pendente antiga:
        # template corrigido em /macros + "Re-gerar" tem que aplicar o texto novo.
        if anterior is not None and anterior[1] == macro.versao and anterior[0] != texto:
            logger.info(
                "generator.texto_editado_preservado call=%s posicao=%s", call_id, macro.posicao,
            )
            texto = anterior[0]

        ag = MacroAgendada(
            call_id=call.id,
            macro_catalogo_id=macro.id,
            macro_catalogo_versao=macro.versao,
            texto_renderizado=texto,
            previsto_para=previsto,
            estado="pendente",
        )
        db.add(ag)
        db.flush()
        rel.geradas.append(ag.id)

    db.commit()
    logger.info(
        "generator.ok call=%s geradas=%d puladas=%d",
        call_id, len(rel.geradas), len(rel.puladas),
    )
    if reset_pendentes:
        _reancorar_se_lead_no_grupo(db, call_id)
    return rel


def _horario_pela_regra(
    db: Session, call: Call, macro: MacroCatalogo, selecoes: list, cache: dict,
) -> tuple[datetime | None, str | None]:
    """Horario da regra pela distancia pra uma selecao que veio sem horario.

    O plano e calculado 1 vez por geracao (cache), com a entrada real do lead
    se ele ja entrou. Fora da regra (posicao 7+) devolve (None, None) e vale a
    pulagem de sempre."""
    from app.services import regra_cadencia

    if "plano" not in cache:
        grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call.id))
        privado = None
        try:
            from app.services.lembrete_privado.servico import horario_privado_dia_da_call

            privado = horario_privado_dia_da_call(db, call)
        except Exception as e:
            logger.warning("generator.privado_do_dia_indisponivel call=%s erro=%s", call.id, e)
        cache["plano"] = regra_cadencia.por_posicao(regra_cadencia.planejar(
            agora=datetime.now(timezone.utc),
            data_hora_call=regra_cadencia.como_utc(call.data_hora),
            posicoes=[s.posicao_snapshot for s in selecoes],
            entrou_em=regra_cadencia.como_utc(grupo.entrou_em) if grupo is not None else None,
            horario_privado_dia=privado,
        ))
    pela_regra = cache["plano"].get(macro.posicao)
    if pela_regra is None or not pela_regra.na_regra:
        return None, None
    if not pela_regra.incluida:
        return None, f"a regra deixou de fora ({pela_regra.motivo})"
    return pela_regra.previsto_para, None


def _reancorar_se_lead_no_grupo(db: Session, call_id: uuid.UUID) -> None:
    """Regerar com o lead ja dentro: as pendentes renascem com o horario
    original (ja no passado apos o cancelamento da vespera) e o dispatcher
    despejaria tudo em rajada. Reancora como na entrada: so toca pendente e
    cancela o que nao cabe ate a call (fica visivel na fila da tela).
    Sem reset e o caminho da criacao do grupo, que ja chama marcar_entrada."""
    grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call_id))
    if grupo is None or grupo.entrou_em is None:
        return
    r = redistribuir_apos_entrada(call_id, db)
    logger.info(
        "generator.reancorada call=%s modo=%s reagendadas=%d canceladas=%d",
        call_id, r.modo, r.reagendadas, r.canceladas,
    )
