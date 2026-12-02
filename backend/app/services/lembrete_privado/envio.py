"""Envio dos lembretes no PRIVADO: ULTIMO passo do _job_dispatcher.

So age com LEMBRETE_PRIVADO_ATIVO=true. Com o freio ligado nao faz nada.
LEMBRETE_PRIVADO_MODO_TESTE (padrao true) passa por todos os portoes e, no
lugar do WhatsApp, grava 'simulado' (numero da lista de teste sai de verdade).

Canal: o privado do lead, pelo chip do Nous (instancia principal), so texto,
com "digitando" (delay da Evolution) antes. Nunca no grupo.

Portoes, nesta ordem, todos com motivo gravado na linha:
  1. ATIVO e freio desligado (senao nem abre a fila);
  2. call em estado pre-call (senao 'cancelado') e sem envios pausados
     (senao espera);
  3. lead dentro do grupo (`entrou_em`). Senao 'aguardando_entrada' e tenta
     de novo a cada ciclo. O do dia chegou em call - 30min sem entrada:
     'pulado' + alerta. A vespera passou do prazo sem entrada: 'pulado';
  4. chip conectado, cota do chip (`janela_cheia`) e janela 7h a 21h30
     (senao espera, sem gravar);
  5. atraso tolerado (vespera ate 20h do mesmo dia, dia ate o que vier
     primeiro entre call - 1h e 12h, porque o texto abre com "Bom dia"),
     senao 'pulado';
  6. teto do dia (LEMBRETE_PRIVADO_TETO_DIA) e um privado por ciclo, com
     pausa aleatoria de 20 a 60 s entre privados;
  7. numero normalizado (55 + DDD). Invalido = 'falhou' + alerta;
  8. reivindicar a linha (SELECT ... SKIP LOCKED, estado 'enviando' e COMMIT
     antes do WhatsApp) e enviar. 3 tentativas com backoff.

FREIO: erro com cara de restricao (403, forbidden, blocked, not-authorized,
rate-overlimit, restricted, ou 4xx que nao seja validacao) liga o freio de
TODOS os privados e grava alerta. So solta a mao.

Anti-duplicata: processo que cai no meio deixa 'enviando', que NUNCA volta
sozinho pra pendente (a vassoura vira 'falhou' com alerta). Erro ambiguo
(timeout, 5xx, rede caida depois do pedido) tambem nao e repetido.
"""
from __future__ import annotations

import logging
import random
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.call import Call
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lembrete_privado import ESTADOS_ABERTOS, LembretePrivado
from app.models.mensagem import Mensagem
from app.services import log_operacao
from app.services.lembrete_privado import alertas, config, regra, servico
from app.services.numero_whatsapp import NumeroInvalido, normalizar
from app.services.rate_limit import janela_cheia
from app.services.whatsapp import EvolutionClient, StatusInstancia

logger = logging.getLogger("nous.lembrete_privado.envio")

TIPO_ENVIO = "lembrete_privado"  # payload_bruto.tipo da saida gravada em mensagem
MAX_TENTATIVAS = 3
TETO_VISITAS_POR_CICLO = 30
VASSOURA_ENVIANDO = timedelta(minutes=15)
PAUSA_ENTRE_PRIVADOS_S = (20.0, 60.0)
DIGITANDO_MS = (2000, 4000)
# O "digitando" segura a resposta da Evolution pelo tempo do delay: timeout
# folgado pra nao virar erro ambiguo (que nunca e repetido).
TIMEOUT_ENVIO_S = 20.0
SEM_ENTRADA_ANTES_DA_CALL = timedelta(minutes=30)

M_PAUSADA = "envios pausados nesta call"
M_AGUARDANDO = "esperando o lead entrar no grupo"
M_SEM_ENTRADA_DIA = "o lead não entrou no grupo até 30min antes da call"
M_SEM_ENTRADA_VESPERA = "o lead não entrou no grupo a tempo da véspera"
M_ATRASOU = (
    "atrasou e passou do prazo (véspera até 20h, dia até 12h ou 1h antes da call, "
    "o que vier primeiro)"
)
M_TETO = "teto de privados do dia atingido"
M_NUMERO_INVALIDO = "número do lead inválido"
M_SIMULADO = "modo teste, nada saiu de verdade"
M_VAI_TENTAR = "vai tentar de novo"
M_FREIO = "o freio dos privados foi ligado"

# Fim do ciclo: o privado de verdade saiu (ou tentou), ou o que trava vale
# pra fila inteira (chip, cota, janela, teto, pausa)
DESFECHOS_QUE_ENCERRAM = {
    "enviado", "simulado", "falhou", "freio", "tentar_de_novo",
    "chip_offline", "janela_cheia", "fora_da_janela", "teto", "pausa",
}

# Memoria do processo: so libera o proximo privado depois desta marca
# (monotonic). Reinicio zera, e o banco ainda segura a pausa minima.
_liberado_em: float | None = None


def limpar_memoria() -> None:
    """So pra testes."""
    global _liberado_em
    _liberado_em = None


@dataclass
class ResultadoCicloLembrete:
    desligado: bool = False
    freado: bool = False
    chip_offline: bool = False
    processados: int = 0
    enviados: int = 0
    simulados: int = 0
    falharam: int = 0
    pulados: int = 0
    cancelados: int = 0
    aguardando: int = 0
    skipados: int = 0
    vassoura: int = 0
    detalhes: list[dict] = field(default_factory=list)


def processar_ciclo_lembrete_privado(
    db: Session | None = None,
    client: EvolutionClient | None = None,
    status: StatusInstancia | None = None,
) -> ResultadoCicloLembrete:
    """1 ciclo dos lembretes no privado. Nunca levanta: erro vira log + alerta."""
    if not config.ativo():
        return ResultadoCicloLembrete(desligado=True)
    own_db = db is None
    if own_db:
        db = SessionLocal()
    try:
        return _executar(db, client, status)
    except Exception as e:  # ultima linha de defesa
        logger.exception("lembrete_privado.ciclo.erro_inesperado erro=%s", e)
        try:
            db.rollback()
        except Exception:
            logger.exception("lembrete_privado.ciclo.rollback_falhou")
        alertas.registrar_falha_do_passo(e)
        return ResultadoCicloLembrete(detalhes=[{"erro_geral": str(e)}])
    finally:
        if own_db:
            db.close()


def _executar(
    db: Session, client: EvolutionClient | None, status: StatusInstancia | None,
) -> ResultadoCicloLembrete:
    r = ResultadoCicloLembrete()
    agora = servico.relogio()
    # 1) freio: para TODOS os privados, sem tocar na fila
    if servico.freio_ligado(db):
        db.rollback()
        r.freado = True
        return r
    r.vassoura = _varrer_enviando_presos(db, agora)
    client = client or EvolutionClient(timeout=TIMEOUT_ENVIO_S)

    ja_vistos: set = set()
    while len(ja_vistos) < TETO_VISITAS_POR_CICLO:
        query = (
            select(LembretePrivado)
            .where(
                LembretePrivado.estado.in_(ESTADOS_ABERTOS),
                LembretePrivado.previsto_para <= agora,
            )
            .order_by(LembretePrivado.previsto_para.asc(), LembretePrivado.tipo.desc())
            .limit(1)
        )
        if ja_vistos:
            query = query.where(LembretePrivado.id.not_in(ja_vistos))
        lembrete = db.scalar(
            query.with_for_update(of=LembretePrivado, skip_locked=True)
            .execution_options(populate_existing=True)
        )
        if lembrete is None:
            db.rollback()
            break
        lembrete_id = lembrete.id
        ja_vistos.add(lembrete_id)
        r.processados += 1
        if status is None:
            status = client.get_instance_state()
        desfecho = _processar_um(db, client, status, lembrete, agora)
        r.detalhes.append({"lembrete_id": str(lembrete_id), "acao": desfecho})
        _contar(r, desfecho)
        if desfecho in DESFECHOS_QUE_ENCERRAM:
            break
    if r.processados or r.vassoura:
        fato = r.enviados or r.simulados or r.falharam or r.pulados or r.cancelados or r.vassoura
        (logger.info if fato else logger.debug)(
            "lembrete_privado.ciclo_fim processados=%d enviados=%d simulados=%d falharam=%d "
            "pulados=%d cancelados=%d aguardando=%d skipados=%d vassoura=%d",
            r.processados, r.enviados, r.simulados, r.falharam, r.pulados, r.cancelados,
            r.aguardando, r.skipados, r.vassoura,
        )
    return r


def _contar(r: ResultadoCicloLembrete, desfecho: str) -> None:
    if desfecho == "enviado":
        r.enviados += 1
    elif desfecho == "simulado":
        r.simulados += 1
    elif desfecho in ("falhou", "freio", "tentar_de_novo"):
        r.falharam += 1
    elif desfecho == "pulado":
        r.pulados += 1
    elif desfecho == "cancelado":
        r.cancelados += 1
    elif desfecho == "aguardando":
        r.aguardando += 1
    elif desfecho == "chip_offline":
        r.chip_offline = True
        r.skipados += 1
    else:
        r.skipados += 1


def _processar_um(
    db: Session,
    client: EvolutionClient,
    status: StatusInstancia | None,
    lembrete: LembretePrivado,
    agora: datetime,
) -> str:
    """Portoes 2 a 8 de 1 lembrete (travado pelo SELECT FOR UPDATE)."""
    call = db.get(Call, lembrete.call_id)
    # 2) call pre-call e sem pausa
    if call is None or call.estado not in servico.ESTADOS_PRE_CALL:
        return _fechar(db, lembrete, "cancelado", servico.motivo_do_estado_da_call(call), agora)
    if call.envios_pausados_em is not None:
        return _anotar(db, lembrete, M_PAUSADA, agora, "skip_pausada")
    data_call = servico.para_utc(call.data_hora)

    # 3) lead dentro do grupo
    grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call.id))
    if grupo is None or grupo.entrou_em is None:
        if lembrete.tipo == "dia" and agora >= data_call - SEM_ENTRADA_ANTES_DA_CALL:
            hora = regra.formatar_hora(data_call)
            return _fechar(
                db, lembrete, "pulado", M_SEM_ENTRADA_DIA, agora,
                alerta=(
                    "outro",
                    "O lembrete do dia no privado não saiu porque o lead ainda não entrou "
                    f"no grupo. A call é às {hora}",
                    {"evento": "lead_fora_do_grupo", "tipo_lembrete": lembrete.tipo},
                ),
            )
        prazo = regra.prazo(lembrete.tipo, servico.para_utc(lembrete.previsto_para), data_call)
        if lembrete.tipo == "vespera" and agora > prazo:
            return _fechar(db, lembrete, "pulado", M_SEM_ENTRADA_VESPERA, agora)
        if lembrete.estado != "aguardando_entrada" or lembrete.motivo != M_AGUARDANDO:
            lembrete.estado, lembrete.motivo, lembrete.atualizado_em = (
                "aguardando_entrada", M_AGUARDANDO, agora,
            )
            db.commit()
        else:
            db.rollback()
        return "aguardando"

    # 4) chip, cota e janela (espera sem gravar: vale pra fila toda)
    if status is None or not status.conectado:
        db.rollback()
        return "chip_offline"
    if janela_cheia():
        db.rollback()
        return "janela_cheia"
    if not regra.dentro_da_janela(agora):
        db.rollback()
        return "fora_da_janela"

    # 5) atraso tolerado
    if agora > regra.prazo(lembrete.tipo, servico.para_utc(lembrete.previsto_para), data_call):
        return _fechar(db, lembrete, "pulado", M_ATRASOU, agora)

    # 6) teto do dia e pausa entre privados (so conta o que saiu de verdade)
    if servico.enviados_hoje(db, agora) >= config.teto_dia():
        return _anotar(db, lembrete, M_TETO, agora, "teto")
    if not _pausa_cumprida(db, agora):
        db.rollback()
        return "pausa"

    # 7) numero
    lead = call.lead
    try:
        numero = normalizar(lead.numero_whatsapp if lead else "").numero
    except NumeroInvalido:
        return _fechar(
            db, lembrete, "falhou", M_NUMERO_INVALIDO, agora,
            alerta=(
                "falha_envio_lembrete",
                "O lembrete no privado não saiu porque o número do lead está inválido. "
                "Confira o número na call",
                {"tipo_lembrete": lembrete.tipo},
            ),
        )

    # 8) texto na hora, modo teste, reivindicar e enviar
    texto = regra.renderizar(lembrete.tipo, lead.nome, data_call, regra.modelo_da_call(call, lembrete.tipo))
    if config.modo_teste() and numero not in config.numeros_liberados_no_teste():
        lembrete.estado, lembrete.enviado_em, lembrete.texto_enviado = "simulado", agora, texto
        lembrete.motivo, lembrete.atualizado_em = M_SIMULADO, agora
        db.commit()
        log_operacao.registrar(
            "scheduler", "lembrete_privado_simulado", alvo=str(call.id),
            detalhe={"tipo": lembrete.tipo},
        )
        return "simulado"
    lembrete.estado = "enviando"
    lembrete.tentativas = (lembrete.tentativas or 0) + 1
    lembrete.texto_enviado, lembrete.atualizado_em = texto, agora
    ids = (lembrete.id, call.id, lembrete.tipo)
    db.commit()
    return _enviar(db, client, ids, numero, texto)


def _enviar(db: Session, client: EvolutionClient, ids: tuple, numero: str, texto: str) -> str:
    global _liberado_em
    lembrete_id, call_id, tipo = ids
    saida = client.send_text(numero, texto, delay_ms=random.randint(*DIGITANDO_MS))
    agora = servico.relogio()
    db.rollback()
    lembrete = _travar(db, lembrete_id)
    if saida.erro:
        return _tratar_falha(db, lembrete, saida.erro, agora)

    msg = Mensagem(
        id=uuid.uuid4(), call_id=call_id, direcao="outbound", canal="individual",
        wa_message_id=saida.wa_message_id,
        remetente_jid=(client.instance_name or "nous") + "@s.whatsapp.net",
        texto=texto, tipo_midia="texto", origem="sistema", enviado_em_wpp=agora,
        payload_bruto={
            "tipo": TIPO_ENVIO, "lembrete_id": str(lembrete_id), "tipo_lembrete": tipo,
            "mock": saida.mock, "detalhe": saida.detalhe,
        },
    )
    mensagem_id = msg.id
    db.add(msg)
    try:
        db.flush()
    except IntegrityError as e:
        # O lembrete SAIU; so a linha do historico nao coube (wa_id repetido).
        db.rollback()
        mensagem_id = None
        logger.error("lembrete_privado.mensagem_nao_gravada lembrete=%s erro=%s", lembrete_id, e)
        lembrete = _travar(db, lembrete_id)
    lembrete.estado, lembrete.enviado_em = "enviado", agora
    lembrete.wa_message_id, lembrete.mensagem_id = saida.wa_message_id, mensagem_id
    lembrete.motivo, lembrete.atualizado_em = None, agora
    db.commit()
    _liberado_em = time.monotonic() + random.uniform(*PAUSA_ENTRE_PRIVADOS_S)
    log_operacao.registrar(
        "scheduler", "lembrete_privado_enviado", alvo=str(call_id),
        detalhe={"tipo": tipo, "wa_id": saida.wa_message_id, "mock": saida.mock},
    )
    logger.info(
        "lembrete_privado.enviado call=%s tipo=%s wa_id=%s", call_id, tipo, saida.wa_message_id,
    )
    return "enviado"


def _travar(db: Session, lembrete_id) -> LembretePrivado:
    return db.scalar(
        select(LembretePrivado).where(LembretePrivado.id == lembrete_id)
        .with_for_update().execution_options(populate_existing=True)
    )


def _tratar_falha(db: Session, lembrete: LembretePrivado, erro: str, agora: datetime) -> str:
    legivel = alertas.erro_legivel(erro)
    lembrete.atualizado_em = agora
    if alertas.eh_restricao(erro):
        lembrete.estado, lembrete.motivo = "falhou", f"{legivel}. {M_FREIO}"
        servico.ligar_freio(
            db, f"O WhatsApp deu sinal de restrição num privado ({legivel})", agora,
        )
        alerta = alertas.criar(
            db, agora=agora, tipo="outro", call_id=lembrete.call_id,
            motivo=(
                "Freio dos lembretes no privado LIGADO. O WhatsApp deu sinal de restrição "
                f"({legivel}). Nenhum privado sai até você soltar o freio na tela"
            ),
            extra={"evento": "freio_ligado", "tipo_lembrete": lembrete.tipo, "erro": erro[:200]},
        )
        db.commit()
        logger.error(
            "lembrete_privado.freio_ligado call=%s tipo=%s erro=%s",
            lembrete.call_id, lembrete.tipo, erro,
        )
        log_operacao.registrar(
            "scheduler", "lembrete_privado_freio", alvo=str(lembrete.call_id), resultado="erro",
            detalhe={"tipo": lembrete.tipo, "erro": erro[:200]},
        )
        alertas.notificar(db, alerta.id)
        return "freio"
    if alertas.erro_ambiguo(erro) or (lembrete.tentativas or 0) >= MAX_TENTATIVAS:
        return _fechar(
            db, lembrete, "falhou", legivel, agora,
            alerta=(
                "falha_envio_lembrete",
                f"O lembrete no privado não saiu. {legivel}",
                {"tipo_lembrete": lembrete.tipo, "erro": erro[:200]},
            ),
            resultado="erro",
        )
    lembrete.estado = "pendente"
    lembrete.previsto_para = agora + timedelta(minutes=2 * (lembrete.tentativas or 1))
    lembrete.motivo = f"{legivel}, {M_VAI_TENTAR}"
    db.commit()
    logger.warning(
        "lembrete_privado.tentativa_falhou call=%s tipo=%s tentativa=%s erro=%s",
        lembrete.call_id, lembrete.tipo, lembrete.tentativas, erro,
    )
    return "tentar_de_novo"


def _pausa_cumprida(db: Session, agora: datetime) -> bool:
    if _liberado_em is not None and time.monotonic() < _liberado_em:
        return False
    ultimo = servico.para_utc(db.scalar(
        select(func.max(LembretePrivado.enviado_em)).where(LembretePrivado.estado == "enviado")
    ))
    return ultimo is None or agora - ultimo >= timedelta(seconds=PAUSA_ENTRE_PRIVADOS_S[0])


def _anotar(db: Session, lembrete: LembretePrivado, motivo: str, agora: datetime, desfecho: str) -> str:
    """Espera, deixando o porque na linha (so grava quando o motivo muda)."""
    if lembrete.motivo != motivo:
        lembrete.motivo, lembrete.atualizado_em = motivo, agora
        db.commit()
    else:
        db.rollback()
    return desfecho


def _fechar(
    db: Session,
    lembrete: LembretePrivado,
    estado: str,
    motivo: str,
    agora: datetime,
    *,
    alerta: tuple | None = None,
    resultado: str = "skip",
) -> str:
    """Desfecho definitivo da linha (pulado, cancelado, falhou), com motivo e,
    se pedir, alerta pro gestor. Commita."""
    lembrete.estado, lembrete.motivo, lembrete.atualizado_em = estado, motivo, agora
    novo_alerta = None
    if alerta is not None:
        tipo_alerta, texto_alerta, extra = alerta
        novo_alerta = alertas.criar(
            db, agora=agora, tipo=tipo_alerta, call_id=lembrete.call_id,
            motivo=texto_alerta, extra=extra,
        )
    db.commit()
    log_operacao.registrar(
        "scheduler", f"lembrete_privado_{estado}", alvo=str(lembrete.call_id),
        resultado=resultado, detalhe={"tipo": lembrete.tipo, "motivo": motivo},
    )
    if novo_alerta is not None:
        alertas.notificar(db, novo_alerta.id)
    return estado


def _varrer_enviando_presos(db: Session, agora: datetime) -> int:
    """'enviando' parado ha mais de 15 min = processo caiu no meio do envio.
    Vira 'falhou' (nunca reenvia) e o gestor e avisado."""
    presos = list(db.scalars(
        select(LembretePrivado)
        .where(
            LembretePrivado.estado == "enviando",
            LembretePrivado.atualizado_em < agora - VASSOURA_ENVIANDO,
        )
        .with_for_update(skip_locked=True)
    ))
    if not presos:
        db.rollback()
        return 0
    for lembrete in presos:
        logger.error("lembrete_privado.enviando_preso call=%s tipo=%s", lembrete.call_id, lembrete.tipo)
        _fechar(
            db, lembrete, "falhou", alertas.ERRO_SEM_CONFIRMACAO, agora,
            alerta=(
                "falha_envio_lembrete",
                f"O lembrete no privado travou no meio do envio. {alertas.ERRO_SEM_CONFIRMACAO}",
                {"tipo_lembrete": lembrete.tipo},
            ),
            resultado="erro",
        )
    return len(presos)
