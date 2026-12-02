"""Ciclo de vida dos lembretes no privado, com banco (nada aqui manda WhatsApp).

- criar a call cria os dois lembretes (pendente ou pulado, com motivo). Com
  LEMBRETE_PRIVADO_ATIVO false eles nascem igual, so nao saem;
- editar a data da call refaz o que ainda nao saiu (pendente, aguardando a
  entrada ou pulado), no lugar, guardando o id;
- realizada, no-show e cancelada cancelam os abertos (a realizada e o
  nao-compareceu na hora do clique; o resto o portao 2 do envio pega);
- DELETE de call com lembrete que saiu (ou pode ter saido) da 409; sem isso,
  os lembretes vao junto;
- backfill das calls futuras (listar antes, criar so com aplicar=true), que
  com o envio real ligado tambem reespaca a macro 4 pendente pra 2h depois
  do privado do dia (rodar logo depois de virar MODO_TESTE=false);
- estado, freio e respostas do lead no privado.

Funcoes que so adicionam na sessao NAO commitam (quem chama decide a
transacao). As que sao uma acao inteira (cancelar um, soltar freio, backfill
aplicado) commitam.

Textos de motivo aparecem na tela: sem dois-pontos, sem travessao.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.call import Call
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lembrete_privado import (
    ESTADOS_ABERTOS,
    ESTADOS_QUE_SAIRAM,
    LembretePrivado,
    LembretePrivadoFreio,
)
from app.models.macro_agendada import MacroAgendada
from app.models.macro_catalogo import MacroCatalogo
from app.models.mensagem import Mensagem
from app.services import regra_cadencia
from app.services.lembrete_privado import config, regra
from app.services.regra_cadencia import BR

logger = logging.getLogger("nous.lembrete_privado.servico")

# Estados da call em que o lembrete ainda faz sentido
ESTADOS_PRE_CALL = (
    "cadastrada",
    "grupo_criando",
    "grupo_criado",
    "em_cadencia",
    "confirmada",
    "ambigua",
    "sem_resposta",
)
# O que refazer pode tocar quando a data da call muda (o resto e historico)
ESTADOS_REFAZIVEIS = ("pendente", "aguardando_entrada", "pulado")

JANELA_RESPOSTAS = timedelta(hours=48)

M_CANCELADO_A_MAO = "cancelado à mão"
M_CALL_REALIZADA = "a call foi marcada como realizada"
M_CALL_NO_SHOW = "a call virou no-show"
M_CALL_CANCELADA = "a call foi cancelada"
M_CALL_SUMIU = "a call não existe mais"
M_FREIO_SOLTO = "solto à mão"


class ErroLembrete(Exception):
    def __init__(self, motivo: str):
        super().__init__(motivo)
        self.motivo = motivo


class LembreteNaoEncontrado(ErroLembrete):
    pass


class ConflitoLembrete(ErroLembrete):
    pass


def relogio() -> datetime:
    """Indirecao pros testes congelarem o tempo."""
    return datetime.now(timezone.utc)


def para_utc(dt: datetime | None) -> datetime | None:
    """sqlite devolve datetime sem fuso (gravado em UTC); Postgres devolve com."""
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def motivo_do_estado_da_call(call: Call | None) -> str:
    if call is None:
        return M_CALL_SUMIU
    if call.estado == "call_realizada":
        return M_CALL_REALIZADA
    if call.estado == "no_show":
        return M_CALL_NO_SHOW
    return M_CALL_CANCELADA


# ---------------------------------------------------------------------------
# Leitura
# ---------------------------------------------------------------------------

def lembretes_da_call(db: Session, call_id: uuid.UUID) -> list[LembretePrivado]:
    linhas = list(db.scalars(
        select(LembretePrivado).where(LembretePrivado.call_id == call_id)
    ))
    return sorted(linhas, key=lambda l: regra.TIPOS.index(l.tipo))


def texto_do_lembrete(lembrete: LembretePrivado, call: Call) -> str:
    """O que saiu (ou o que sairia agora, com o nome e a hora atuais da call)."""
    if lembrete.texto_enviado:
        return lembrete.texto_enviado
    nome = call.lead.nome if call.lead else ""
    return regra.renderizar(
        lembrete.tipo, nome, para_utc(call.data_hora), regra.modelo_da_call(call, lembrete.tipo),
    )


def serializar(lembrete: LembretePrivado, call: Call) -> dict:
    return {
        "id": lembrete.id,
        "call_id": lembrete.call_id,
        "tipo": lembrete.tipo,
        "previsto_para": para_utc(lembrete.previsto_para),
        "estado": lembrete.estado,
        "motivo": lembrete.motivo,
        "tentativas": lembrete.tentativas or 0,
        "texto": texto_do_lembrete(lembrete, call),
        # texto cru pra editar (proprio da call ou o padrao), com {nome} e {hora}
        "modelo": regra.modelo_da_call(call, lembrete.tipo) or regra.modelo_padrao(lembrete.tipo),
        "modelo_padrao": regra.modelo_padrao(lembrete.tipo),
        "texto_proprio": bool(regra.modelo_da_call(call, lembrete.tipo)),
        "enviado_em": para_utc(lembrete.enviado_em),
        "criado_em": para_utc(lembrete.criado_em),
        "atualizado_em": para_utc(lembrete.atualizado_em),
    }


# ---------------------------------------------------------------------------
# Ciclo de vida
# ---------------------------------------------------------------------------

def _base_da_call(call: Call, agora: datetime) -> datetime:
    """Quando a call foi marcada (base da regra da vespera)."""
    return para_utc(call.created_at) or agora


def criar_para_call(
    db: Session, call: Call, agora: datetime | None = None,
) -> list[LembretePrivado]:
    """Cria os lembretes que faltam (no maximo 1 por tipo). Nao commita."""
    agora = agora or relogio()
    existentes = {l.tipo for l in lembretes_da_call(db, call.id)}
    novos: list[LembretePrivado] = []
    for p in regra.planejar(
        criado_em=_base_da_call(call, agora),
        data_hora_call=para_utc(call.data_hora),
        agora=agora,
    ):
        if p.tipo in existentes:
            continue
        lembrete = LembretePrivado(
            id=uuid.uuid4(), call_id=call.id, tipo=p.tipo, previsto_para=p.previsto_para,
            estado=p.estado, motivo=p.motivo, tentativas=0, criado_em=agora, atualizado_em=agora,
        )
        db.add(lembrete)
        novos.append(lembrete)
    return novos


def refazer_para_call(db: Session, call: Call, agora: datetime | None = None) -> int:
    """A data da call mudou: refaz o que ainda nao saiu, no lugar. Nao commita.

    Enviado, simulado, enviando, falhou e cancelado ficam como estao
    (historico, ou decisao do gestor). Devolve quantas linhas mudaram.
    """
    agora = agora or relogio()
    existentes = {l.tipo: l for l in lembretes_da_call(db, call.id)}
    mudou = 0
    for p in regra.planejar(
        criado_em=_base_da_call(call, agora),
        data_hora_call=para_utc(call.data_hora),
        agora=agora,
    ):
        lembrete = existentes.get(p.tipo)
        if lembrete is None:
            db.add(LembretePrivado(
                id=uuid.uuid4(), call_id=call.id, tipo=p.tipo, previsto_para=p.previsto_para,
                estado=p.estado, motivo=p.motivo, tentativas=0,
                criado_em=agora, atualizado_em=agora,
            ))
            mudou += 1
            continue
        if lembrete.estado not in ESTADOS_REFAZIVEIS:
            continue
        lembrete.previsto_para = p.previsto_para
        lembrete.estado = p.estado
        lembrete.motivo = p.motivo
        lembrete.tentativas = 0
        lembrete.atualizado_em = agora
        mudou += 1
    return mudou


def cancelar_abertos(
    db: Session, call_id: uuid.UUID, motivo: str, agora: datetime | None = None,
) -> int:
    """Cancela os que ainda podem sair (pendente, aguardando). Nao commita."""
    agora = agora or relogio()
    n = 0
    for lembrete in lembretes_da_call(db, call_id):
        if lembrete.estado in ESTADOS_ABERTOS:
            lembrete.estado = "cancelado"
            lembrete.motivo = motivo
            lembrete.atualizado_em = agora
            n += 1
    return n


def cancelar_um(
    db: Session, call_id: uuid.UUID, tipo: str, agora: datetime | None = None,
) -> LembretePrivado:
    """Botao cancelar da tela. Commita. So o que ainda pode sair."""
    if tipo not in regra.TIPOS:
        raise LembreteNaoEncontrado(f"Tipo de lembrete desconhecido ({tipo})")
    agora = agora or relogio()
    lembrete = db.scalar(
        select(LembretePrivado)
        .where(LembretePrivado.call_id == call_id, LembretePrivado.tipo == tipo)
        .with_for_update()
    )
    if lembrete is None:
        db.rollback()
        raise LembreteNaoEncontrado("Essa call não tem esse lembrete")
    if lembrete.estado not in ESTADOS_ABERTOS:
        db.rollback()
        raise ConflitoLembrete(
            f"Esse lembrete não dá mais pra cancelar (está {lembrete.estado.replace('_', ' ')})"
        )
    lembrete.estado = "cancelado"
    lembrete.motivo = M_CANCELADO_A_MAO
    lembrete.atualizado_em = agora
    db.commit()
    return lembrete


def editar_texto(
    db: Session, call: Call, tipo: str, texto: str | None, agora: datetime | None = None,
) -> LembretePrivado:
    """Troca o texto do lembrete so desta call. Commita. So o que ainda pode sair.

    A linha do lembrete fica travada durante a troca: o envio (que le o texto
    da call na hora) ou ve o texto antigo inteiro ou o novo inteiro, e lembrete
    que ja esta sendo enviado e recusado.
    """
    from app.services.call_plan import texto_proprio_do_lembrete

    if tipo not in regra.TIPOS:
        raise LembreteNaoEncontrado(f"Tipo de lembrete desconhecido ({tipo})")
    agora = agora or relogio()
    lembrete = db.scalar(
        select(LembretePrivado)
        .where(LembretePrivado.call_id == call.id, LembretePrivado.tipo == tipo)
        .with_for_update()
    )
    if lembrete is None:
        db.rollback()
        raise LembreteNaoEncontrado("Essa call não tem esse lembrete")
    if lembrete.estado not in ESTADOS_ABERTOS:
        db.rollback()
        raise ConflitoLembrete(
            f"Esse lembrete não dá mais pra editar (está {lembrete.estado.replace('_', ' ')})"
        )
    try:
        novo = texto_proprio_do_lembrete(texto, tipo)
    except Exception:
        db.rollback()
        raise
    if tipo == "vespera":
        call.lembrete_vespera_texto = novo
    else:
        call.lembrete_dia_texto = novo
    lembrete.atualizado_em = agora
    db.commit()
    return lembrete


def garantir_call_sem_lembrete_enviado(db: Session, call_id: uuid.UUID) -> None:
    """Barra a exclusao de call com lembrete que saiu (ou pode ter saido).

    TRAVA as linhas da call (FOR UPDATE) ate o fim da transacao do DELETE: o
    envio reivindica a linha travada e so grava 'enviando' no commit. Sem a
    trava, um DELETE nesse meio leria 'pendente', passaria e apagaria a linha
    que ja ia sair (o lead recebia e o historico sumia). Com ela, o DELETE
    espera o envio gravar, rele e da 409; e o envio pula (SKIP LOCKED) a linha
    que o DELETE travou primeiro."""
    linhas = list(db.scalars(
        select(LembretePrivado)
        .where(LembretePrivado.call_id == call_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ))
    saiu = next((l.id for l in linhas if l.estado in ESTADOS_QUE_SAIRAM), None)
    if saiu is not None:
        raise ConflitoLembrete(
            "Essa call já tem lembrete no privado enviado ao lead, então não dá pra excluir. "
            "O histórico fica guardado"
        )


def apagar_da_call(db: Session, call_id: uuid.UUID) -> None:
    """Apaga os lembretes da call (so chamar depois da trava acima). Nao commita."""
    db.execute(delete(LembretePrivado).where(LembretePrivado.call_id == call_id))


# ---------------------------------------------------------------------------
# Freio e estado
# ---------------------------------------------------------------------------

def freio(db: Session) -> LembretePrivadoFreio | None:
    return db.get(LembretePrivadoFreio, 1)


def freio_ligado(db: Session) -> bool:
    linha = freio(db)
    return bool(linha and linha.ligado)


def ligar_freio(db: Session, motivo: str, agora: datetime | None = None) -> bool:
    """Liga o freio de TODOS os privados. True = acabou de ligar. Nao commita."""
    agora = agora or relogio()
    linha = freio(db)
    if linha is None:
        linha = LembretePrivadoFreio(id=1, ligado=False, atualizado_em=agora)
        db.add(linha)
    if linha.ligado:
        return False
    linha.ligado, linha.desde, linha.motivo, linha.atualizado_em = True, agora, motivo, agora
    return True


def soltar_freio(db: Session, agora: datetime | None = None) -> LembretePrivadoFreio:
    """So a mao (endpoint + botao). Commita."""
    agora = agora or relogio()
    linha = freio(db)
    if linha is None:
        linha = LembretePrivadoFreio(id=1, ligado=False, atualizado_em=agora)
        db.add(linha)
    elif linha.ligado:
        logger.warning("lembrete_privado.freio_solto motivo_anterior=%s", linha.motivo)
        linha.ligado, linha.desde, linha.motivo = False, None, M_FREIO_SOLTO
        linha.solto_em, linha.atualizado_em = agora, agora
    db.commit()
    return linha


def _inicio_do_dia(agora: datetime) -> datetime:
    local = agora.astimezone(BR)
    return datetime.combine(local.date(), datetime.min.time(), tzinfo=BR).astimezone(timezone.utc)


def enviados_hoje(db: Session, agora: datetime | None = None) -> int:
    agora = agora or relogio()
    return int(db.scalar(
        select(func.count(LembretePrivado.id)).where(
            LembretePrivado.estado == "enviado",
            LembretePrivado.enviado_em >= _inicio_do_dia(agora),
        )
    ) or 0)


def estado(db: Session, agora: datetime | None = None) -> dict:
    linha = freio(db)
    return {
        "ativo": config.ativo(),
        "modo_teste": config.modo_teste(),
        "freio": {
            "ligado": bool(linha and linha.ligado),
            "desde": para_utc(linha.desde) if linha else None,
            "motivo": linha.motivo if linha and linha.ligado else None,
        },
        "enviados_hoje": enviados_hoje(db, agora),
        "teto_dia": config.teto_dia(),
    }


def motivo_de_nao_sair(db: Session) -> str | None:
    """Por que, agora, nenhum privado sairia de verdade (None = sairia)."""
    if not config.ativo():
        return "os lembretes no privado estão desligados (saem quando ligar)"
    if freio_ligado(db):
        return "o freio dos privados está ligado"
    if config.modo_teste():
        return "modo teste ligado, o lembrete só vai ser simulado"
    return None


def horario_privado_dia_no_plano(
    db: Session, data_hora_call: datetime, agora: datetime | None = None,
) -> datetime | None:
    """Pra regra das macros ao MARCAR a call: o horario do privado do dia se
    ele vai sair de verdade (senao None, e a M4 segue a regra sem privado)."""
    agora = agora or relogio()
    if motivo_de_nao_sair(db) is not None:
        return None
    dia = next(
        p for p in regra.planejar(criado_em=agora, data_hora_call=data_hora_call, agora=agora)
        if p.tipo == "dia"
    )
    return dia.previsto_para if dia.estado == "pendente" else None


def horario_privado_dia_da_call(db: Session, call: Call) -> datetime | None:
    """Pra regra das macros numa call que JA existe (entrada do lead, geracao
    das macros): o horario do lembrete do dia se ele ainda vai sair de verdade."""
    if not config.envio_real_ligado():
        return None
    lembrete = db.scalar(
        select(LembretePrivado).where(
            LembretePrivado.call_id == call.id, LembretePrivado.tipo == "dia",
        )
    )
    if lembrete is None or lembrete.estado not in ESTADOS_ABERTOS:
        return None
    if freio_ligado(db):
        return None
    return para_utc(lembrete.previsto_para)


def plano_preview(
    db: Session, data_hora_call: datetime, agora: datetime | None = None,
) -> list[dict]:
    """Os lembretes que uma call NOVA ganharia, com vai_enviar e motivo."""
    agora = agora or relogio()
    porque_nao = motivo_de_nao_sair(db)
    saida = []
    for p in regra.planejar(criado_em=agora, data_hora_call=data_hora_call, agora=agora):
        vai = p.estado == "pendente" and porque_nao is None
        motivo = p.motivo if (p.estado != "pendente" or porque_nao is None) else (
            f"{p.motivo}, mas {porque_nao}"
        )
        saida.append({
            "tipo": p.tipo, "previsto_para": p.previsto_para, "vai_enviar": vai, "motivo": motivo,
            "modelo": regra.modelo_padrao(p.tipo),
        })
    return saida


# ---------------------------------------------------------------------------
# Backfill das calls ja agendadas
# ---------------------------------------------------------------------------

def backfill(db: Session, aplicar: bool, agora: datetime | None = None) -> dict:
    """Calls futuras em estado pre-call e os lembretes que ganhariam (base =
    data em que a call foi marcada). aplicar=True cria os que faltam (no
    maximo 1 por tipo, idempotente). Nunca gera nem apaga macro.

    Com o envio real ligado (ATIVO e fora do modo teste) e o freio solto,
    tambem REESPACA a macro 4 (revisao de 22/10/2026): call criada com o
    envio desligado guardou a M4 na regra antiga (7h30 ou 8h30), e com o
    privado do dia saindo os dois sairiam juntos. A M4 vai pro horario da
    regra (privado do dia + 2h), so pra FRENTE, so em linha `pendente`
    travada; se a regra deixa a M4 de fora (o privado ja leva o tudo
    pronto), ela e cancelada com o motivo. aplicar=False so lista.
    RITO DE DEPLOY: rodar este backfill logo depois de virar MODO_TESTE=false.
    """
    agora = agora or relogio()
    calls = list(db.scalars(
        select(Call).where(
            Call.data_hora > agora,
            Call.estado.in_(ESTADOS_PRE_CALL),
            Call.origem_registro == "nous",
        ).order_by(Call.data_hora.asc())
    ).unique())
    reespacar = config.envio_real_ligado() and not freio_ligado(db)
    itens, a_criar, criados = [], 0, 0
    m4_a_mudar, m4_mudadas = 0, 0
    for call in calls:
        existentes = {l.tipo: l for l in lembretes_da_call(db, call.id)}
        planos = regra.planejar(
            criado_em=_base_da_call(call, agora),
            data_hora_call=para_utc(call.data_hora),
            agora=agora,
        )
        lembretes = []
        for p in planos:
            atual = existentes.get(p.tipo)
            lembretes.append({
                "tipo": p.tipo,
                "previsto_para": p.previsto_para,
                "estado": p.estado,
                "motivo": p.motivo,
                "ja_existia": atual is not None,
                "estado_atual": atual.estado if atual is not None else None,
            })
            if atual is None and p.estado == "pendente":
                a_criar += 1
        if aplicar:
            criados += sum(1 for l in criar_para_call(db, call, agora) if l.estado == "pendente")
        macro_4 = None
        if reespacar:
            privado = _privado_dia_do_backfill(existentes.get("dia"), planos)
            if privado is not None:
                macro_4 = _reespacar_m4(db, call, privado, agora, aplicar)
        if macro_4 is not None and macro_4["acao"] != "manter":
            m4_a_mudar += 1
            m4_mudadas += 1 if macro_4["aplicado"] else 0
        itens.append({
            "call_id": call.id,
            "lead_nome": call.lead.nome if call.lead else "",
            "data_hora": para_utc(call.data_hora),
            "estado_call": call.estado,
            "lembretes": lembretes,
            "macro_4": macro_4,
        })
    if aplicar:
        db.commit()
        logger.info(
            "lembrete_privado.backfill calls=%d criados=%d m4_reespacadas=%d",
            len(calls), criados, m4_mudadas,
        )
    else:
        db.rollback()
    return {
        "aplicar": aplicar,
        "agora": agora,
        "total_calls": len(calls),
        "pendentes_a_criar": a_criar,
        "pendentes_criados": criados,
        "macros_4_a_reespacar": m4_a_mudar,
        "macros_4_reespacadas": m4_mudadas,
        "calls": itens,
    }


def _privado_dia_do_backfill(atual: LembretePrivado | None, planos) -> datetime | None:
    """Horario do privado do dia que vai sair: o lembrete que existe (se ainda
    aberto) ou, se ainda nao existe, o que este backfill cria (pendente).
    Quem chama ja conferiu envio real ligado e freio solto."""
    if atual is not None:
        return para_utc(atual.previsto_para) if atual.estado in ESTADOS_ABERTOS else None
    dia = next(p for p in planos if p.tipo == "dia")
    return dia.previsto_para if dia.estado == "pendente" else None


M4_MOTIVO_ADIAR = "vai pra 2h depois do privado do dia"
M4_MOTIVO_JA_CERTA = "já está no horário da regra ou depois"


def _reespacar_m4(
    db: Session, call: Call, privado: datetime, agora: datetime, aplicar: bool,
) -> dict | None:
    """A macro 4 pendente da call no horario da regra com o privado do dia.
    None = a call nao tem M4 pendente (ou a M4 e a ultima macro, a sagrada).
    Com aplicar=True grava (linha travada, so se ainda `pendente`). Nao commita."""
    from app.services.scheduler.redistribuicao import _slug  # mesmo motivo_descarte da entrada

    vivas = list(db.scalars(
        select(MacroAgendada)
        .join(MacroCatalogo, MacroCatalogo.id == MacroAgendada.macro_catalogo_id)
        .where(MacroAgendada.call_id == call.id, MacroAgendada.estado != "cancelada")
    ))
    posicoes = sorted({m.macro.posicao for m in vivas if m.macro})
    m4 = next(
        (m for m in vivas if m.macro and m.macro.posicao == 4 and m.estado == "pendente"), None,
    )
    if m4 is None or max(posicoes) == 4:
        return None
    grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call.id))
    pela_regra = regra_cadencia.por_posicao(regra_cadencia.planejar(
        agora=agora,
        data_hora_call=para_utc(call.data_hora),
        posicoes=posicoes,
        entrou_em=para_utc(grupo.entrou_em) if grupo is not None else None,
        horario_privado_dia=privado,
    ))[4]
    guardado = para_utc(m4.previsto_para)
    if not pela_regra.incluida:
        acao, novo, motivo = "cancelar", None, pela_regra.motivo
    elif guardado is None or pela_regra.previsto_para > guardado:
        acao, novo, motivo = "adiar", pela_regra.previsto_para, M4_MOTIVO_ADIAR
    else:
        acao, novo, motivo = "manter", guardado, M4_MOTIVO_JA_CERTA
    aplicado = False
    if aplicar and acao != "manter":
        # Trava a linha (o despachante de macros segura a dele durante o envio)
        # e rele: so mexe se continua pendente, e adiar continua sendo pra frente.
        # of=MacroAgendada: a relacao .macro vem por LEFT JOIN e o Postgres
        # recusa FOR UPDATE no lado nulo do join (mesmo cuidado do despachante).
        linha = db.scalar(
            select(MacroAgendada).where(MacroAgendada.id == m4.id)
            .with_for_update(of=MacroAgendada).execution_options(populate_existing=True)
        )
        if linha is not None and linha.estado == "pendente":
            if acao == "cancelar":
                linha.estado = "cancelada"
                linha.motivo_descarte = f"regra_distancia_{_slug(pela_regra.motivo)}"
                aplicado = True
            elif linha.previsto_para is None or novo > para_utc(linha.previsto_para):
                linha.previsto_para = novo
                aplicado = True
    return {
        "macro_agendada_id": m4.id,
        "previsto_para_atual": guardado,
        "previsto_para_novo": novo,
        "acao": acao,
        "motivo": motivo,
        "aplicado": aplicado,
    }


# ---------------------------------------------------------------------------
# Respostas do lead no privado
# ---------------------------------------------------------------------------

_ROTULO_MIDIA = {
    "audio": "(mensagem de áudio)",
    "imagem": "(imagem)",
    "video": "(vídeo)",
    "documento": "(documento)",
}


def respostas(
    db: Session, desde: datetime | None = None, agora: datetime | None = None,
) -> list[dict]:
    """Mensagens recebidas NO PRIVADO de leads com lembrete enviado nas
    ultimas 48h, depois do lembrete (e depois de `desde`, se vier).

    Le a tabela `mensagem`, onde o webhook ja grava a entrada do privado
    (canal 'individual', direcao 'inbound'), casando pelo lead da call.
    """
    agora = agora or relogio()
    limite = agora - JANELA_RESPOSTAS
    if desde is not None:
        limite = max(limite, para_utc(desde))
    enviados = list(db.scalars(
        select(LembretePrivado).where(
            LembretePrivado.estado == "enviado",
            LembretePrivado.enviado_em >= agora - JANELA_RESPOSTAS,
        )
    ))
    if not enviados:
        return []
    # lead -> (call do lembrete mais recente, nome, primeiro envio)
    por_lead: dict = {}
    for lembrete in enviados:
        call = db.get(Call, lembrete.call_id)
        if call is None:
            continue
        enviado_em = para_utc(lembrete.enviado_em)
        atual = por_lead.get(call.lead_id)
        if atual is None:
            nome = call.lead.nome if call.lead else ""
            por_lead[call.lead_id] = [call.id, nome, enviado_em, enviado_em]
        else:
            if enviado_em > atual[3]:
                atual[0], atual[3] = call.id, enviado_em
            atual[2] = min(atual[2], enviado_em)
    msgs = list(db.scalars(
        select(Mensagem)
        .join(Call, Call.id == Mensagem.call_id)
        .where(
            Mensagem.direcao == "inbound",
            Mensagem.canal == "individual",
            Call.lead_id.in_(list(por_lead)),
            Mensagem.recebido_em_nous >= limite,
        )
        .order_by(Mensagem.recebido_em_nous.asc())
    ))
    saida = []
    for msg in msgs:
        call = db.get(Call, msg.call_id)
        call_do_lembrete, nome, primeiro_envio, _ = por_lead[call.lead_id]
        recebido = para_utc(msg.recebido_em_nous)
        if recebido < primeiro_envio:
            continue
        texto = (msg.texto or "").strip() or _ROTULO_MIDIA.get(msg.tipo_midia, "(mensagem sem texto)")
        saida.append({
            "id": msg.id,
            "call_id": call_do_lembrete,
            "lead_nome": nome,
            "texto": texto,
            "recebido_em": recebido,
        })
    return saida
