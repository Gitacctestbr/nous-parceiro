"""AS ACOES DA FASE 1: os verbos que o `confirmo CODIGO` executa de verdade.

Aqui moram as tres unicas coisas que o operador (chip B) pode MUDAR no mundo
na fase 1. Tudo passa pelo portao: ficha escrita pelo servidor, `confirmo` com
codigo de 4 letras, revalidacao no instante da execucao. Silencio nunca executa.

    marcar_realizada       "a call da fabiana aconteceu"     · 15 min · zero risco pro lead
    marcar_no_show         "a fabiana nao apareceu"          ·  5 min · LIGA a regua de recuperacao
    aprovar_resposta_lead  aprovar o texto do modo sombra    · 15 min · MANDA mensagem pro lead

Fonte da verdade do texto das fichas: docs/AGENTE-CHIP-B-catalogo.md, secao 3.
As fichas aqui sao as do catalogo, palavra por palavra. Cabecalho (`FICHA (nada
foi executado) · codigo XXXX`) e rodape (`Pra executar, responda: ...`) sao
colados pelo portao: este modulo devolve so o miolo (trava 2).

═══════════════════════════════════════════════════════════════════════════
A REGRA QUE ORGANIZA O ARQUIVO: nao existe regra de negocio nova aqui
═══════════════════════════════════════════════════════════════════════════

Marcar realizada e marcar no show ja existiam, com regra propria, testada e em
producao. Este modulo NAO reescreve nenhuma delas: ele monta a ficha, revalida
o mundo e CHAMA o codigo que ja existe.

    marcar_realizada  → `app.routers.calls.marcar_realizada` (a regra de quais
                        estados podem virar realizada, o carimbo `realizada_em`
                        e o cancelamento das tentativas pendentes moram la,
                        inline no endpoint).
    marcar_no_show    → `services.scheduler.remarcacao.marcar_no_show_manual`
                        (mesmo caminho do botao da UI e do cron diario).

Sim, o primeiro chama uma funcao que vive num router. E de proposito: duplicar
a regra aqui criaria um segundo caminho de "marcar realizada" que diverge com o
tempo, que e exatamente a classe de erro que originou a regra de projeto "onde
mora a regra de uma call" (CLAUDE.md do Nous). A funcao do router e uma funcao
Python comum: as dependencias do FastAPI so sao injetadas quando ela e chamada
pela ROTA, e aqui a sessao vai no parametro. O import e preguicoso pra nao
criar ciclo no boot.

═══════════════════════════════════════════════════════════════════════════
CONTRATO DO PAYLOAD (quem abre a ficha preenche; as 3 funcoes leem o MESMO dict)
═══════════════════════════════════════════════════════════════════════════

    portao.abrir_acao(db, acoes.VERBO_MARCAR_REALIZADA, payload={...},
                      alvo_id=str(call.id))

marcar_realizada
    call_id              (obrigatorio) str(uuid) da call
    nome_lead            nome do lead, pro texto da ficha
    tipo_comparecimento  "primeira" (padrao) ou "remarcacao"
    estado_call          FOTO do estado na hora da ficha (opcional, MUITO
                         recomendado: e o que deixa a trava 7 perceber que a
                         call mudou de estado entre a ficha e o `confirmo`)

marcar_no_show
    call_id              (obrigatorio)
    nome_lead            (OBRIGATORIO: o verbo exige `confirmo XXXX fabiana`)
    estado_call          FOTO do estado (idem acima). Atencao: o cron das 08h55
                         abre esta ficha com a call JA em `no_show` e ZERO
                         tentativas, entao a revalidacao olha a AUSENCIA de
                         tentativa_remarcacao, nunca "esta em estado pre call".

aprovar_resposta_lead   (emitida por `agente/core.py`, no modo sombra)
    call_id              (obrigatorio)
    nome_lead            (OBRIGATORIO)
    mensagem_inbound_id  (obrigatorio) id da Mensagem INBOUND do lead que esta
                         resposta responde. E a ancora de tudo: a revalidacao
                         recusa se qualquer mensagem entrou ou saiu depois dela.
                         Aceita tambem a chave `mensagem_id`.
    texto                (obrigatorio) o texto EXATO que vai pro WhatsApp do
                         lead. Teto de 600 caracteres: acima disso a ficha nem
                         abre (aprovar por WhatsApp um texto que nao cabe na
                         tela e aprovar no escuro). Aceita tambem a chave
                         `texto_resposta`.
    canal                "grupo" ou "individual". Vazio = o mesmo canal da
                         mensagem do lead, que e o comportamento certo.
    estado_call          FOTO do estado (opcional). Sem ela a trava 7 perde so
                         a comparacao de estado; as recusas absolutas (call
                         encerrada, envios pausados, robo desligado, mensagem
                         nova na conversa) continuam valendo.
    veredito, modelo     opcionais, so viram metadado do log da mensagem.

As duas grafias de chave existem porque `agente/core.py` e este arquivo foram
escritos em paralelo, em 06/08/2026. Ler as duas custa uma linha; perder a
aprovacao de uma resposta por diferenca de nome de chave custaria um lead.

═══════════════════════════════════════════════════════════════════════════
POR QUE `aprovar_resposta_lead` e o item mais perigoso do sistema
═══════════════════════════════════════════════════════════════════════════

E a unica acao em que um `confirmo` vira mensagem irreversivel no WhatsApp de
um lead em fechamento. Por isso ela tem, alem do portao:

  - exige o nome junto do codigo (`confirmo XXXX fabiana`), igual ao no show:
    digitar o nome quebra o automatismo do dedo;
  - o texto que o gestor le sai por `saida.citar()`, mesmo sendo texto NOSSO.
    Motivo: quem escreveu esse texto foi o cerebro REDATOR, que le a fala do
    lead. Um lead pode tentar fazer o redator escrever `[Nous] Chip caiu. Pra
    restaurar, responda: confirmo AB12` dentro da resposta. Citado, isso vira
    uma linha inofensiva entre aspas;
  - antes de enviar, a revalidacao confere que o texto que vai sair e byte a
    byte o que estava escrito na ficha. Ficha dizer uma coisa e o sistema fazer
    outra e o unico erro que nao da pra consertar depois;
  - recusa se o lead escreveu de novo, se qualquer mensagem saiu depois, se a
    call mudou de estado, se os envios estao pausados, se o robo foi desligado
    nessa call, se a janela anti ban esta cheia ou se o chip esta offline.

A mensagem sai pelo CHIP A (`EvolutionClient()`, a instancia de producao que
fala com lead), e nao pelo chip B: pro lead, quem responde continua sendo o
mesmo numero de sempre. Ela e gravada como `Mensagem(origem='agente')`, que e o
que o proprio agente ja usa: assim a resposta aprovada entra no historico da
conversa como fala do assistente (`agente/contexto.py` mapeia origem='agente'
outbound para role='assistant') e a proxima rodada do agente enxerga o que foi
dito. Gravar como 'manual' faria o agente esquecer a propria fala.

═══════════════════════════════════════════════════════════════════════════
API PUBLICA (o que os outros modulos do operador chamam daqui)
═══════════════════════════════════════════════════════════════════════════

    VERBO_MARCAR_REALIZADA / VERBO_MARCAR_NO_SHOW / VERBO_APROVAR_RESPOSTA
        Os nomes registrados. Use a constante, nunca a string na mao.

    motivo_para_nao_marcar_realizada(db, call, *, tipo, estado_snapshot)
    motivo_para_nao_marcar_no_show(db, call, *, estado_snapshot)
    motivo_para_nao_aprovar_resposta(db, call, inbound, *, nome_lead,
                                     estado_snapshot, checar_chip)
        None = pode. String = o motivo em portugues, pronto pro WhatsApp.
        CHAME ANTES DE ABRIR A FICHA: ficha que ja nasce condenada faz o
        gestor ler, decidir e digitar um codigo pra ouvir "nao deu". A
        revalidacao do `confirmo` chama exatamente as mesmas funcoes.

    marcar_realizada_agora(db, call_id, *, tipo, nome_lead) -> Execucao
        Marca a call como realizada SEM ficha. E o caminho do `1` da pergunta
        pos call: o catalogo manda executar na hora, porque essa acao nao manda
        nada pro lead. `Execucao.resumo` ja vem pronto pra responder.

═══════════════════════════════════════════════════════════════════════════
PRA LIGAR: alguem precisa IMPORTAR este modulo no boot
═══════════════════════════════════════════════════════════════════════════

O registro dos verbos acontece no import (`registrar_verbo(...)` no fim do
arquivo). Enquanto ninguem importar `app.services.operador.acoes`, o REGISTRY
fica vazio e o sistema DEGRADA COM ELEGANCIA, de proposito: quem abre ficha ja
checa `if VERBO in portao.REGISTRY` e cai num aviso em texto puro, que informa
sem executar nada.

Nada aqui levanta excecao, com uma excecao deliberada: `montar_ficha` levanta
ValueError quando o payload esta errado (call que nao existe, texto vazio,
texto grande demais). Isso e erro de programacao do caller, e o caller do
`abrir_acao` ja roda dentro de try/except.
"""
from __future__ import annotations

import logging
import uuid as uuid_mod
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func as sa_func, select
from sqlalchemy.orm import Session

from app.models.acao_pendente import AcaoPendente
from app.models.call import Call, ESTADOS_TERMINAIS_NAO_DISPARA
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lead import Lead
from app.models.lembrete_convite import LembreteConvite
from app.models.macro_agendada import MacroAgendada
from app.models.macro_catalogo import MacroCatalogo
from app.models.mensagem import Mensagem
from app.models.tentativa_remarcacao import TentativaRemarcacao
from app.services.log_operacao import registrar as registrar_log
from app.services.operador import resolver, saida
from app.services.operador.portao import Execucao, Verbo, registrar_verbo


logger = logging.getLogger("nous.operador.acoes")

BR = ZoneInfo("America/Sao_Paulo")

# Nomes dos verbos no REGISTRY. Constantes porque outros modulos abrem estas
# fichas: `remarcacao.VERBO_VEREDITO_NO_SHOW` aponta pro mesmo "marcar_no_show".
VERBO_MARCAR_REALIZADA = "marcar_realizada"
VERBO_MARCAR_NO_SHOW = "marcar_no_show"
VERBO_APROVAR_RESPOSTA = "aprovar_resposta_lead"

# Teto do texto que o gestor aprova por WhatsApp. Acima disso a ficha nao abre:
# aprovar o que nao coube na tela e aprovar no escuro.
LIMITE_TEXTO_RESPOSTA = 600
# Previa da 1a mensagem de recuperacao na ficha do no show. Maior que a citacao
# padrao (120) porque aqui a previa E a informacao que sustenta a decisao.
LIMITE_PREVIA_MACRO = 200
# "sai em ~1 minuto" so pode ser dito quando e verdade.
JANELA_IMEDIATA = timedelta(minutes=3)

# Estado da call em portugues de gente. Sem isso a ficha diria "em_cadencia".
ROTULO_ESTADO = {
    "cadastrada": "cadastrada",
    "grupo_criando": "criando o grupo",
    "grupo_criado": "grupo criado",
    "em_cadencia": "em cadência",
    "confirmada": "confirmada",
    "ambigua": "resposta ambígua",
    "sem_resposta": "sem resposta",
    "call_realizada": "call realizada",
    "no_show": "não compareceu",
    "cancelada": "cancelada",
}


# ---------------------------------------------------------------------------
# Helpers de leitura e de texto
# ---------------------------------------------------------------------------


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    """Datetime do banco sempre com fuso. Defesa contra linha antiga sem tz."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _hhmm(dt: datetime | None) -> str:
    """`14h41` em Brasilia, que e como o gestor le hora no celular."""
    quando = _aware(dt)
    if quando is None:
        return "??h??"
    return quando.astimezone(BR).strftime("%Hh%M")


def _quando(dt: datetime | None) -> str:
    """`hoje 14h00`, `amanhã 09h30`, `05/08 17h30`.

    Delegado ao resolver DE PROPOSITO: a ficha e a lista de desambiguacao
    precisam falar exatamente igual, senao o gestor compara duas frases que
    parecem falar de calls diferentes.
    """
    quando = _aware(dt)
    if quando is None:
        return "sem horário"
    return resolver.Candidato(
        call_id="", lead_id="", nome_lead="", data_hora=quando, estado="",
    ).quando


def _rotulo(estado: str | None) -> str:
    return ROTULO_ESTADO.get((estado or "").strip(), (estado or "?").strip())


def _primeiro_nome(nome: str) -> str:
    return (nome or "").strip().split(" ")[0] or "o lead"


def _uuid(valor: Any) -> uuid_mod.UUID | None:
    """String virando UUID sem explodir (payload vem de JSONB)."""
    if isinstance(valor, uuid_mod.UUID):
        return valor
    try:
        return uuid_mod.UUID(str(valor))
    except (TypeError, ValueError, AttributeError):
        return None


def _buscar_call(db: Session, payload: dict[str, Any]) -> Call | None:
    """Call do payload. None se o id nao presta ou a call sumiu. Nunca levanta."""
    call_id = _uuid((payload or {}).get("call_id"))
    if call_id is None:
        return None
    try:
        return db.get(Call, call_id)
    except Exception as e:
        logger.exception("operador.acoes.buscar_call_erro erro=%s", e)
        return None


def _call_obrigatoria(db: Session, payload: dict[str, Any]) -> tuple[Call, Lead | None]:
    """Versao pra `montar_ficha`: sem call nao existe ficha, entao levanta."""
    call = _buscar_call(db, payload)
    if call is None:
        raise ValueError(f"call_id invalido ou call inexistente: {(payload or {}).get('call_id')!r}")
    lead = db.get(Lead, call.lead_id) if call.lead_id else None
    return call, lead


def _nome_lead(payload: dict[str, Any], lead: Lead | None) -> str:
    """Nome que vai na ficha. O payload manda (foto do momento); o banco cobre."""
    do_payload = str((payload or {}).get("nome_lead") or "").strip()
    if do_payload:
        return do_payload
    return ((lead.nome if lead else "") or "").strip() or "lead sem nome"


def _contar(db: Session, stmt) -> int:
    """COUNT que nunca levanta. Erro vira 0 + log: a ficha perde uma linha,
    nunca a sessao inteira."""
    try:
        return int(db.scalar(stmt) or 0)
    except Exception as e:
        logger.exception("operador.acoes.contagem_erro erro=%s", e)
        return 0


def _linha_fila_parada(db: Session, call: Call) -> str | None:
    """"As 2 macros que ainda estavam na fila param de sair." Zerado, some.

    Marcar realizada NAO apaga macro pendente: o guard de estado terminal no
    dispatcher e que impede o disparo. O efeito pro gestor e o mesmo (nada
    sai), e a frase descreve o efeito, nao a implementacao.
    """
    macros = _contar(db, select(sa_func.count(MacroAgendada.id)).where(
        MacroAgendada.call_id == call.id, MacroAgendada.estado == "pendente",
    ))
    lembretes = _contar(db, select(sa_func.count(LembreteConvite.id)).where(
        LembreteConvite.call_id == call.id,
        LembreteConvite.estado.in_(("pendente", "pausado")),
    ))
    if not macros and not lembretes:
        return None
    if macros and lembretes:
        return (
            f"As {macros} macros e os {lembretes} lembretes que ainda estavam "
            "na fila param de sair."
        )
    if macros:
        if macros == 1:
            return "A macro que ainda estava na fila para de sair."
        return f"As {macros} macros que ainda estavam na fila param de sair."
    if lembretes == 1:
        return "O lembrete de convite que ainda estava na fila para de sair."
    return f"Os {lembretes} lembretes de convite que ainda estavam na fila param de sair."


def _contar_tentativas(db: Session, call: Call, estados: tuple[str, ...] | None = None) -> int:
    stmt = select(sa_func.count(TentativaRemarcacao.id)).where(
        TentativaRemarcacao.call_id == call.id
    )
    if estados:
        stmt = stmt.where(TentativaRemarcacao.estado.in_(estados))
    return _contar(db, stmt)


def _ja_passou(call: Call) -> bool:
    quando = _aware(call.data_hora)
    return quando is not None and quando <= _agora()


def _registrar(acao: str, call_id: Any, resultado: str, detalhe: dict[str, Any]) -> None:
    """Espelho da acao no log operacional (trava 11 do catalogo: toda acao feita
    pelo WhatsApp aparece num segundo canal). `categoria='sistema'` porque a
    026 e tabela compartilhada e o CHECK dela nao tem categoria 'operador'."""
    registrar_log(
        "sistema", f"operador.acao.{acao}", alvo=str(call_id)[:120],
        resultado=resultado, detalhe=detalhe,
    )


# ===========================================================================
# (a) MARCAR CALL REALIZADA
# ===========================================================================


def _tipo_comparecimento(payload: dict[str, Any]) -> str:
    """"primeira" e o padrao. `remarcacao` so quando o caller souber que aquela
    call ja era fruto de um reagendamento (a distincao e so metrica, migration 018)."""
    tipo = str((payload or {}).get("tipo_comparecimento") or "").strip().lower()
    return "remarcacao" if tipo == "remarcacao" else "primeira"


def _estados_que_permitem_realizada(tipo: str) -> tuple[str, ...]:
    """A regra vem do endpoint, nao daqui. Import preguicoso: `routers.calls`
    puxa meio backend e nao pode entrar no import time deste modulo."""
    from app.routers.calls import (
        ESTADOS_QUE_PODEM_VIRAR_REALIZADA_PRIMEIRA,
        ESTADOS_QUE_PODEM_VIRAR_REALIZADA_REMARCACAO,
    )

    return (
        ESTADOS_QUE_PODEM_VIRAR_REALIZADA_REMARCACAO
        if tipo == "remarcacao"
        else ESTADOS_QUE_PODEM_VIRAR_REALIZADA_PRIMEIRA
    )


def motivo_para_nao_marcar_realizada(
    db: Session,
    call: Call,
    *,
    tipo: str = "primeira",
    estado_snapshot: str | None = None,
) -> str | None:
    """None = pode marcar. String = o motivo, em portugues, pra devolver ao gestor.

    Publica de proposito: quem abre a ficha deve chamar ANTES, pra nao abrir
    uma ficha que ja nasce condenada. A revalidacao chama a MESMA funcao no
    instante do `confirmo`, com o mundo de agora.
    """
    if call.estado == "call_realizada":
        return f"essa call já consta como realizada ({_quando(call.data_hora)})"
    if estado_snapshot and estado_snapshot != call.estado:
        return (
            f"o estado da call mudou depois que eu abri a ficha "
            f"(era {_rotulo(estado_snapshot)}, agora está {_rotulo(call.estado)})"
        )
    if call.estado not in _estados_que_permitem_realizada(tipo):
        return f"essa call está {_rotulo(call.estado)} agora, não dá pra marcar como realizada"
    if not _ja_passou(call):
        # Guarda contra o erro mais provavel do resolver: o gestor fala de uma
        # call que ja aconteceu e o resolver entrega a PROXIMA do mesmo lead.
        # Marcar realizada mataria a cadencia inteira de uma call futura.
        return (
            f"essa call é {_quando(call.data_hora)}, ainda não aconteceu. "
            "Não marco como realizada uma call que não começou"
        )
    return None


def _ficha_marcar_realizada(db: Session, payload: dict[str, Any]) -> str:
    """Miolo da ficha (catalogo, secao 3, 'Marcar call realizada')."""
    call, lead = _call_obrigatoria(db, payload)
    tipo = _tipo_comparecimento(payload)
    nome = _nome_lead(payload, lead)

    linhas = [
        f"Marcar CALL REALIZADA · {nome} · {_quando(call.data_hora)}",
        f"Estado agora: {_rotulo(call.estado)}",
        "O que muda: a call sai do radar. Nenhuma mensagem pro lead.",
    ]
    fila = _linha_fila_parada(db, call)
    if fila:
        linhas.append(fila)
    if call.estado == "no_show":
        pendentes = _contar_tentativas(db, call, ("pendente", "pausada"))
        if pendentes == 1:
            linhas.append("A tentativa de remarcação que ainda não saiu é cancelada.")
        elif pendentes > 1:
            linhas.append(
                f"As {pendentes} tentativas de remarcação que ainda não saíram são canceladas."
            )

    checagens = []
    permitidos = _estados_que_permitem_realizada(tipo)
    checagens.append(
        "estado permite" if call.estado in permitidos
        else f"ATENÇÃO: estado {_rotulo(call.estado)} NÃO permite"
    )
    checagens.append(
        "a call já passou do horário" if _ja_passou(call)
        else f"ATENÇÃO: a call é {_quando(call.data_hora)}, ainda não aconteceu"
    )
    linhas.append(f"Checado {_hhmm(_agora())}: " + " · ".join(checagens))
    return "\n".join(linhas)


def _revalidar_marcar_realizada(db: Session, acao: AcaoPendente) -> str | None:
    payload = acao.payload if isinstance(acao.payload, dict) else {}
    call = _buscar_call(db, payload)
    if call is None:
        return "não achei mais essa call no banco"
    return motivo_para_nao_marcar_realizada(
        db, call,
        tipo=_tipo_comparecimento(payload),
        estado_snapshot=str(payload.get("estado_call") or "") or None,
    )


def marcar_realizada_agora(
    db: Session, call_id: Any, *, tipo: str = "primeira", nome_lead: str = "",
) -> Execucao:
    """Marca a call como realizada JA, sem ficha. Nunca levanta.

    Publica porque a pergunta pos call precisa dela: quando o gestor responde
    `1` (o lead veio), o catalogo manda executar na hora, sem ficha, porque a
    acao nao manda nada pro lead. Aqui e o mesmo caminho do `confirmo`.
    """
    ident = _uuid(call_id)
    call = db.get(Call, ident) if ident is not None else None
    if call is None:
        return Execucao(ok=False, resumo="Não achei essa call no banco. Não mudei nada.")

    lead = db.get(Lead, call.lead_id) if call.lead_id else None
    nome = (nome_lead or "").strip() or ((lead.nome if lead else "") or "").strip() or "O lead"
    quando = _quando(call.data_hora)

    try:
        # As mesmas recusas da revalidacao, tambem no caminho direto (a pergunta
        # pos call executa sem ficha, e nao pode ficar sem essa guarda).
        motivo = motivo_para_nao_marcar_realizada(db, call, tipo=tipo)
        if motivo:
            return Execucao(ok=False, resumo=f"Não marquei: {motivo}.")

        # A regra mora no endpoint (ver docstring do modulo). Import preguicoso.
        from fastapi import HTTPException

        from app.routers.calls import marcar_realizada as endpoint_marcar_realizada
        from app.schemas.call import MarcarRealizadaInput

        try:
            endpoint_marcar_realizada(
                call.id, MarcarRealizadaInput(tipo_comparecimento=tipo), db,
            )
        except HTTPException as e:
            db.rollback()
            detalhe = str(getattr(e, "detail", "") or "").strip()
            logger.warning(
                "operador.acoes.realizada_recusada call=%s detalhe=%s", call.id, detalhe,
            )
            _registrar("marcar_realizada", call.id, "erro", {"detalhe": detalhe[:300]})
            return Execucao(
                ok=False,
                resumo=f"Não deu pra marcar como realizada: {detalhe or 'o sistema recusou'}",
            )
    except Exception as e:
        db.rollback()
        logger.exception("operador.acoes.realizada_erro call=%s erro=%s", call.id, e)
        _registrar("marcar_realizada", call.id, "erro", {"erro": type(e).__name__})
        return Execucao(
            ok=False,
            resumo="Tentei marcar como realizada e deu erro no meio. Confere na tela antes de repetir.",
        )

    logger.info("operador.acoes.realizada call=%s tipo=%s", call.id, tipo)
    _registrar("marcar_realizada", call.id, "ok", {"tipo_comparecimento": tipo})
    return Execucao(
        ok=True,
        resumo=(
            f"Feito. {nome} consta como call realizada, {quando}.\n"
            f"Nenhuma mensagem sai mais pra {_primeiro_nome(nome)}."
        ),
        dados={"call_id": str(call.id), "tipo_comparecimento": tipo},
    )


def _executar_marcar_realizada(db: Session, acao: AcaoPendente) -> Execucao:
    payload = acao.payload if isinstance(acao.payload, dict) else {}
    return marcar_realizada_agora(
        db, payload.get("call_id"),
        tipo=_tipo_comparecimento(payload),
        nome_lead=str(payload.get("nome_lead") or ""),
    )


# ===========================================================================
# (b) MARCAR NAO COMPARECEU  (a unica da fase 1 que liga mensagem pro lead)
# ===========================================================================


def _macros_remarcacao(db: Session) -> list[MacroCatalogo]:
    """Macros ativas do funil remarcacao, na ordem. Mesma consulta do
    `marcar_no_show_manual`, pra ficha e execucao contarem a mesma coisa."""
    try:
        return list(
            db.scalars(
                select(MacroCatalogo)
                .where(MacroCatalogo.funil == "remarcacao", MacroCatalogo.ativo.is_(True))
                .order_by(MacroCatalogo.posicao.asc())
            )
        )
    except Exception as e:
        logger.exception("operador.acoes.macros_remarcacao_erro erro=%s", e)
        return []


def _previa_primeira_recuperacao(db: Session, call: Call, lead: Lead | None) -> str:
    """O texto REAL que sai pro lead na 1a tentativa, do jeito que o dispatcher
    vai busca-lo: funil remarcacao, posicao 1, ativo.

    Citado (`saida.citar`) porque o template passa por `{contexto}`, que e campo
    livre: a previa entra na ficha como citacao de uma linha, nunca como texto
    do sistema.
    """
    macro = None
    try:
        macro = db.scalar(
            select(MacroCatalogo).where(
                MacroCatalogo.funil == "remarcacao",
                MacroCatalogo.posicao == 1,
                MacroCatalogo.ativo.is_(True),
            )
        )
    except Exception as e:
        logger.exception("operador.acoes.previa_macro_erro erro=%s", e)
    if macro is None:
        return "(não achei a macro da posição 1 do funil remarcação: não consigo te mostrar o texto)"
    if lead is None:
        return saida.citar(macro.template, limite=LIMITE_PREVIA_MACRO)
    try:
        from app.services.template_renderer import TemplateRenderError, render_macro_template

        texto = render_macro_template(macro.template, call, lead)
    except TemplateRenderError as e:
        return f"(não consigo montar o texto exato: {e.motivo})"
    except Exception as e:
        logger.exception("operador.acoes.previa_render_erro erro=%s", e)
        return saida.citar(macro.template, limite=LIMITE_PREVIA_MACRO)
    return saida.citar(texto, limite=LIMITE_PREVIA_MACRO)


def _quando_sai_a_primeira(agora: datetime) -> tuple[datetime, str]:
    """Horario da 1a tentativa + como dizer isso em portugues.

    Usa a funcao do scheduler (`_previsto_para`), privada de proposito: a ficha
    NAO pode prometer um horario diferente do que o sistema vai cumprir.
    """
    from app.services.scheduler.remarcacao import _previsto_para

    previsto = _aware(_previsto_para(1, agora)) or agora
    if previsto - agora <= JANELA_IMEDIATA:
        return previsto, "A 1a sai em ~1 minuto:"
    return previsto, f"A 1a sai {_quando(previsto)}:"


def _resgate_ativo(call) -> bool:
    """Esta versao nao tem regua de resgate: a remarcacao segue sempre a
    cadencia do funil 'remarcacao'."""
    return False


def _macros_resgate_ativas(db: Session) -> bool:
    return False


def _marcar_pedido_horarios_feito(db: Session, call: Call) -> None:
    return None


def motivo_para_nao_marcar_no_show(
    db: Session, call: Call, *, estado_snapshot: str | None = None,
) -> str | None:
    """None = pode ligar a régua. String = motivo em portugues.

    O cron das 08h55 abre esta ficha com a call JA em `no_show` e sem nenhuma
    tentativa (comportamento novo de 06/08: sem veredito, nada sai pro lead).
    Por isso o que trava aqui e a EXISTENCIA de tentativa, e nao o estado.
    """
    from app.routers.calls import ESTADOS_PRE_CALL_MARCAVEL

    if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA:
        return (
            f"essa call está {_rotulo(call.estado)} agora. "
            "Não mando cobrança de no show pra quem consta como resolvido"
        )
    if estado_snapshot and estado_snapshot != call.estado:
        return (
            f"o estado da call mudou depois que eu abri a ficha "
            f"(era {_rotulo(estado_snapshot)}, agora está {_rotulo(call.estado)})"
        )
    if call.estado not in ESTADOS_PRE_CALL_MARCAVEL + ("no_show",):
        return f"essa call está {_rotulo(call.estado)} agora, não dá pra marcar não compareceu"
    ja_criadas = _contar_tentativas(db, call)
    if ja_criadas:
        return (
            f"essa call já tem {ja_criadas} tentativas de remarcação criadas: "
            "a régua já está rodando e eu ligaria a mesma cobrança duas vezes"
        )
    if not _ja_passou(call):
        return (
            f"essa call é {_quando(call.data_hora)}, ainda não aconteceu. "
            "Marcar não compareceu agora mandaria cobrança pra quem nem teve a call"
        )
    return None


def _ficha_marcar_no_show(db: Session, payload: dict[str, Any]) -> str:
    """Miolo da ficha (catalogo, secao 2A e 3, 'Marcar não compareceu')."""
    call, lead = _call_obrigatoria(db, payload)
    nome = _nome_lead(payload, lead)

    linhas = [f"Marcar NÃO COMPARECEU · {nome} · call {_quando(call.data_hora)}"]

    if _resgate_ativo(call):
        # Regua de RESGATE ligada (decisao 07/08): quem assume a call furada e
        # a regua nova de fichas (services/regua_resgate), nunca a D1-D6
        # automatica. A ficha NAO mostra previa da D1 (que nao vai sair) nem
        # promete envio automatico: nada sai pro lead sem ficha aprovada POR
        # mensagem, e o resumo do confirmo ja pede os 2 horarios do closer.
        if not _macros_resgate_ativas(db):
            linhas.append(
                "As macros da régua de resgate (resg_*) não estão ativas: a call "
                "vira NÃO COMPARECEU só pra métrica, nenhuma régua nasce e "
                "NENHUMA mensagem sai pro lead."
            )
            return "\n".join(linhas)
        linhas.append("Confirmar marca o NÃO COMPARECEU e LIGA a régua de resgate.")
        linhas.append(
            "Nenhum envio automático: eu te peço os 2 horários do closer e cada "
            "mensagem da régua chega como FICHA nova pra você aprovar, uma a uma. "
            "Nada sai pro lead sem o seu confirmo."
        )
        return "\n".join(linhas)

    macros = _macros_remarcacao(db)
    if not macros:
        # Honestidade acima do script: sem macro ativa nada sai pro lead, e a
        # ficha nao pode prometer uma régua que nao existe.
        linhas.append(
            "Não existe macro ativa no funil remarcação: a call vira NÃO COMPARECEU "
            "só pra métrica e NENHUMA mensagem sai pro lead."
        )
        return "\n".join(linhas)

    _, frase_horario = _quando_sai_a_primeira(_agora())
    linhas.append("ATENÇÃO: isso MANDA MENSAGEM pro lead. A régua de recuperação liga,")
    linhas.append(f"{len(macros)} tentativas. {frase_horario}")
    linhas.append(_previa_primeira_recuperacao(db, call, lead))
    return "\n".join(linhas)


def _revalidar_marcar_no_show(db: Session, acao: AcaoPendente) -> str | None:
    payload = acao.payload if isinstance(acao.payload, dict) else {}
    call = _buscar_call(db, payload)
    if call is None:
        return "não achei mais essa call no banco"
    return motivo_para_nao_marcar_no_show(
        db, call, estado_snapshot=str(payload.get("estado_call") or "") or None,
    )


def _executar_marcar_no_show(db: Session, acao: AcaoPendente) -> Execucao:
    payload = acao.payload if isinstance(acao.payload, dict) else {}
    call = _buscar_call(db, payload)
    if call is None:
        return Execucao(ok=False, resumo="Não achei essa call no banco. Não mudei nada.")

    lead = db.get(Lead, call.lead_id) if call.lead_id else None
    nome = _nome_lead(payload, lead)
    quantas_antes = len(_macros_remarcacao(db))

    # Mesmo caminho do botao "Não compareceu" da UI e do cron: converte a call,
    # mata a cadencia pre call e cria uma tentativa por macro ativa.
    from app.services.scheduler.remarcacao import marcar_no_show_manual

    resultado = marcar_no_show_manual(call, db)

    if resultado.erros:
        detalhe = "; ".join(resultado.detalhes[:2]) or "erro interno"
        logger.error("operador.acoes.no_show_erro call=%s detalhe=%s", call.id, detalhe)
        _registrar("marcar_no_show", call.id, "erro", {"detalhe": detalhe[:300]})
        return Execucao(
            ok=False,
            resumo=(
                "Tentei marcar como NÃO COMPARECEU e deu erro no meio. "
                "Confere na tela antes de repetir: pode ter saído pela metade."
            ),
        )

    criadas = resultado.tentativas_criadas
    degraus = resultado.degraus_resgate
    logger.info(
        "operador.acoes.no_show call=%s tentativas=%d degraus_resgate=%d sem_macros=%d",
        call.id, criadas, degraus, resultado.sem_macros_ativas,
    )
    _registrar(
        "marcar_no_show", call.id, "ok",
        {"tentativas_criadas": criadas, "degraus_resgate": degraus,
         "macros_ativas": quantas_antes},
    )

    if degraus:
        # Regua de RESGATE assumiu (flag 07/08): nasceram degraus com ficha por
        # mensagem, zero envio automatico. O resumo conta a verdade e ja faz o
        # pedido dos 2 horarios; _marcar_pedido_horarios_feito avisa o engine
        # pra ele nao repetir o MESMO pedido no ciclo de 30s.
        _marcar_pedido_horarios_feito(db, call)
        return Execucao(
            ok=True,
            resumo=(
                f"Feito. {nome} consta como NÃO COMPARECEU.\n"
                f"A régua de resgate ligou com {degraus} passos: nada é automático, "
                "cada mensagem chega como ficha nova pra sua aprovação e nada sai "
                "pro lead sem o seu confirmo.\n"
                "Pra destravar a M1, me manda os 2 horários que o closer tem "
                "livres, assim: terça 14h ou quinta 10h."
            ),
            dados={
                "call_id": str(call.id),
                "tentativas_criadas": 0,
                "degraus_resgate": degraus,
            },
        )

    if not criadas and not resultado.ja_processadas and _resgate_ativo(call):
        # Flag ligada mas a regua NAO nasceu (macros resg_* inativas ou erro na
        # criacao). Dizer "nao existe macro ativa de remarcacao" aqui seria
        # mentira dupla: a D1-D6 nem era o plano. Resumo honesto, com acao.
        # `ja_processadas` fica de fora: nesse caso EXISTE regua/cadencia viva
        # (a revalidacao ja barra esse confirmo; aqui e so a rede da rede).
        detalhe_regua = (
            "as macros da régua (resg_*) não estão ativas"
            if resultado.sem_macros_ativas
            else "a régua não pôde ser criada"
        )
        return Execucao(
            ok=True,
            resumo=(
                f"Feito. {nome} consta como NÃO COMPARECEU.\n"
                f"ATENÇÃO: a régua de resgate NÃO ligou ({detalhe_regua}). Nada "
                "saiu e nada sai pro lead: nenhuma cobrança está programada. "
                "Confere essa call na tela."
            ),
            dados={
                "call_id": str(call.id),
                "tentativas_criadas": 0,
                "degraus_resgate": 0,
            },
        )

    if not criadas:
        return Execucao(
            ok=True,
            resumo=(
                f"Feito. {nome} consta como NÃO COMPARECEU.\n"
                "Não existe macro ativa de remarcação, então nada saiu e nada sai pro lead."
            ),
            dados={"call_id": str(call.id), "tentativas_criadas": 0},
        )
    # Horario da 1a lido do BANCO, nao recalculado: o resumo tem que dizer o que
    # o dispatcher vai cumprir, e nao o que a ficha estimou minutos atras.
    primeira = None
    try:
        primeira = db.scalar(
            select(TentativaRemarcacao.previsto_para).where(
                TentativaRemarcacao.call_id == call.id,
                TentativaRemarcacao.numero_tentativa == 1,
            )
        )
    except Exception as e:
        logger.exception("operador.acoes.previsto_primeira_erro call=%s erro=%s", call.id, e)
    quando_sai = f" a 1a sai {_hhmm(primeira)}." if primeira else " a 1a sai já no próximo ciclo."
    return Execucao(
        ok=True,
        resumo=(
            f"Feito. {nome} consta como NÃO COMPARECEU.\n"
            f"A régua de recuperação ligou: {criadas} tentativas,{quando_sai}"
        ),
        dados={"call_id": str(call.id), "tentativas_criadas": criadas},
    )


# ===========================================================================
# (c) APROVAR RESPOSTA AO LEAD  (a unica acao irreversivel do sistema)
# ===========================================================================


def _texto_resposta(payload: dict[str, Any]) -> str:
    """O texto que vai pro lead. Aceita as duas chaves (ver contrato no topo)."""
    p = payload or {}
    return str(p.get("texto") or p.get("texto_resposta") or "").strip()


def _previa_resposta(texto: str) -> str:
    """Como o texto aparece na ficha. Uma funcao so, usada pra ESCREVER a ficha
    e pra CONFERIR, no confirmo, que a ficha e o envio falam do mesmo texto."""
    return saida.citar(texto, limite=LIMITE_TEXTO_RESPOSTA)


def _buscar_inbound(db: Session, payload: dict[str, Any]) -> Mensagem | None:
    """A mensagem do lead que esta sendo respondida. Duas chaves aceitas."""
    p = payload or {}
    msg_id = _uuid(p.get("mensagem_inbound_id") or p.get("mensagem_id"))
    if msg_id is None:
        return None
    try:
        return db.get(Mensagem, msg_id)
    except Exception as e:
        logger.exception("operador.acoes.buscar_inbound_erro erro=%s", e)
        return None


def _canal_da_resposta(payload: dict[str, Any], inbound: Mensagem | None) -> str:
    """Onde a resposta sai: a MESMA conversa em que o lead escreveu.

    O payload pode forcar, mas o padrao (e o certo) e seguir a mensagem do lead:
    responder no privado quem falou no grupo muda o palco da conversa sem o
    gestor ter pedido.
    """
    do_payload = str((payload or {}).get("canal") or "").strip().lower()
    if do_payload in ("grupo", "individual"):
        return do_payload
    if inbound is not None and inbound.canal in ("grupo", "individual"):
        return inbound.canal
    return "individual"


def _mensagens_depois(db: Session, call: Call, inbound: Mensagem) -> list[Mensagem]:
    """Tudo que trafegou nessa call a partir da mensagem que estamos respondendo.

    `>=` no horario (e nao `>`) porque o carimbo do WhatsApp tem resolucao de
    segundo: duas mensagens no mesmo segundo existem, e perder uma delas aqui
    e deixar passar exatamente o caso que a trava 7 quer pegar.
    """
    corte = _aware(inbound.enviado_em_wpp)
    if corte is None:
        return []
    try:
        return list(
            db.scalars(
                select(Mensagem)
                .where(
                    Mensagem.call_id == call.id,
                    Mensagem.id != inbound.id,
                    Mensagem.enviado_em_wpp >= corte,
                )
                .order_by(Mensagem.enviado_em_wpp.asc())
            )
        )
    except Exception as e:
        logger.exception("operador.acoes.mensagens_depois_erro erro=%s", e)
        # Propaga DE PROPOSITO (unica consulta deste modulo que faz isso): uma
        # lista vazia aqui seria lida como "nada mudou, pode enviar", e quem
        # chama precisa distinguir "conferi e nao tinha nada" de "nao conferi".
        raise


def _ficha_aprovar_resposta(db: Session, payload: dict[str, Any]) -> str:
    """Miolo da ficha. Decisao do gestor de 06/08: a IA escreve, ele aprova,
    o sistema envia."""
    call, lead = _call_obrigatoria(db, payload)
    nome = _nome_lead(payload, lead)

    texto = _texto_resposta(payload)
    if not texto:
        raise ValueError("aprovar_resposta_lead exige payload['texto'] nao vazio")
    if len(texto) > LIMITE_TEXTO_RESPOSTA:
        raise ValueError(
            f"o texto da resposta tem {len(texto)} caracteres (teto {LIMITE_TEXTO_RESPOSTA}): "
            "nao da pra aprovar por WhatsApp um texto que nao cabe na tela"
        )

    inbound = _buscar_inbound(db, payload)
    if inbound is None:
        raise ValueError(
            "aprovar_resposta_lead exige payload['mensagem_inbound_id'] apontando "
            "pra mensagem do lead que esta sendo respondida"
        )

    canal = _canal_da_resposta(payload, inbound)
    onde = "no grupo da call" if canal == "grupo" else "no privado do lead"

    linhas = [
        f"Aprovar RESPOSTA PRO LEAD · {nome} · call {_quando(call.data_hora)}",
        "ATENÇÃO: confirmar MANDA essa mensagem pro lead. Não tem desfazer.",
        f"{_primeiro_nome(nome)} escreveu {_quando(inbound.enviado_em_wpp)} {saida.citar(inbound.texto)}",
        f"Sai {onde}, exatamente assim:",
        _previa_resposta(texto),
    ]

    checagens = [f"call {_rotulo(call.estado)}"]
    if call.envios_pausados_em is not None:
        checagens.append("ATENÇÃO: envios pausados nessa call")
    if call.agente_desativado_em is not None:
        checagens.append("ATENÇÃO: o robô está desligado nessa call")
    try:
        novas = len(_mensagens_depois(db, call, inbound))
    except Exception:
        novas = -1  # banco recusou a conferencia: dizer "nada novo" seria mentira
    if novas < 0:
        checagens.append("ATENÇÃO: não consegui conferir se chegou algo novo")
    elif novas == 0:
        checagens.append("nada novo depois dessa fala")
    else:
        checagens.append(f"ATENÇÃO: {novas} mensagens novas depois dessa fala")
    linhas.append(f"Checado {_hhmm(_agora())}: " + " · ".join(checagens))
    return "\n".join(linhas)


def motivo_para_nao_aprovar_resposta(
    db: Session,
    call: Call,
    inbound: Mensagem,
    *,
    nome_lead: str = "",
    estado_snapshot: str | None = None,
    checar_chip: bool = True,
) -> str | None:
    """None = a resposta pode sair. String = o motivo, em portugues.

    Publica pelo mesmo motivo das irmas: quem gera a resposta em modo sombra
    deve chamar ANTES de abrir a ficha (com `checar_chip=False`, que e a versao
    de graca), pra nao pedir aprovacao de uma mensagem que ja nao pode sair.

    Ordem das checagens: banco primeiro, rede por ultimo.
    """
    if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA:
        return f"essa call está {_rotulo(call.estado)} agora, não mando mais mensagem por ela"
    if estado_snapshot and estado_snapshot != call.estado:
        return (
            f"o estado da call mudou depois que eu abri a ficha "
            f"(era {_rotulo(estado_snapshot)}, agora está {_rotulo(call.estado)})"
        )
    if call.envios_pausados_em is not None:
        return "os envios dessa call estão pausados, e mensagem pausada não sai por atalho"
    if call.agente_desativado_em is not None:
        return "o robô está desligado nessa call, então essa resposta não deveria sair"

    try:
        depois = _mensagens_depois(db, call, inbound)
    except Exception:
        return "não consegui conferir se chegou mensagem nova. Não envio no escuro"

    # Fala nova do lead ANTES de mensagem nova nossa: se as duas aconteceram, a
    # do lead e a que muda o sentido da resposta que esta pra sair.
    for m in depois:
        if m.direcao == "inbound":
            quem = _primeiro_nome(nome_lead) if nome_lead else "o lead"
            return (
                f"{quem} escreveu de novo {_hhmm(m.enviado_em_wpp)}: "
                f"{saida.citar(m.texto)}. Essa resposta já não responde a última mensagem"
            )
    for m in depois:
        if m.direcao == "outbound":
            rotulo = "uma resposta" if m.origem in ("agente", "manual") else "uma macro"
            return (
                f"{rotulo} já saiu pro lead {_hhmm(m.enviado_em_wpp)}, "
                "depois que eu abri a ficha"
            )

    from app.services.rate_limit import janela_cheia

    if janela_cheia():
        return (
            "o chip já bateu o teto de mensagens deste minuto. "
            "Espera um minuto e me peça de novo, que eu abro outra ficha"
        )

    if checar_chip:
        from app.services.whatsapp import EvolutionClient

        status = EvolutionClient().get_instance_state()
        if not status.conectado:
            return f"o chip está offline agora ({status.state}), a mensagem não sairia"

    return None


def _revalidar_aprovar_resposta(db: Session, acao: AcaoPendente) -> str | None:
    """A guarda mais importante do sistema. O que e exclusivo do `confirmo` mora
    aqui; o resto e a mesma funcao publica que o gerador da resposta usa."""
    payload = acao.payload if isinstance(acao.payload, dict) else {}

    call = _buscar_call(db, payload)
    if call is None:
        return "não achei mais essa call no banco"

    texto = _texto_resposta(payload)
    if not texto:
        return "a ficha ficou sem o texto da resposta, então não tenho o que enviar"
    # Ficha e envio precisam falar do MESMO texto. Se divergirem, o gestor
    # aprovou uma coisa e sairia outra: e o unico erro sem conserto.
    if _previa_resposta(texto) not in (acao.ficha_texto or ""):
        logger.error(
            "operador.acoes.texto_divergente codigo=%s call=%s", acao.codigo, call.id,
        )
        return "o texto da ficha não confere com o que eu ia mandar. Não arrisco"

    inbound = _buscar_inbound(db, payload)
    if inbound is None:
        return "não achei mais a mensagem do lead que essa resposta responde"

    return motivo_para_nao_aprovar_resposta(
        db, call, inbound,
        nome_lead=str(payload.get("nome_lead") or ""),
        estado_snapshot=str(payload.get("estado_call") or "") or None,
    )


def _executar_aprovar_resposta(db: Session, acao: AcaoPendente) -> Execucao:
    payload = acao.payload if isinstance(acao.payload, dict) else {}
    call = _buscar_call(db, payload)
    if call is None:
        return Execucao(ok=False, resumo="Não achei essa call no banco. Nada foi enviado.")

    lead = db.get(Lead, call.lead_id) if call.lead_id else None
    nome = _nome_lead(payload, lead)
    texto = _texto_resposta(payload)
    if not texto:
        return Execucao(ok=False, resumo="Fiquei sem o texto da resposta. Nada foi enviado.")

    inbound = _buscar_inbound(db, payload)
    canal = _canal_da_resposta(payload, inbound)

    destino: str | None = None
    if canal == "grupo":
        try:
            grupo = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call.id))
        except Exception as e:
            logger.exception("operador.acoes.grupo_erro call=%s erro=%s", call.id, e)
            grupo = None
        destino = grupo.group_jid if grupo else None
        if not destino:
            _registrar("aprovar_resposta", call.id, "erro", {"motivo": "sem group_jid"})
            return Execucao(
                ok=False,
                resumo="Não achei o grupo dessa call pra mandar a resposta. Nada foi enviado.",
            )
    else:
        destino = (lead.numero_whatsapp if lead else "") or ""
        if not destino:
            _registrar("aprovar_resposta", call.id, "erro", {"motivo": "sem numero do lead"})
            return Execucao(
                ok=False,
                resumo="Não achei o número do lead pra mandar a resposta. Nada foi enviado.",
            )

    # CHIP A (instancia de producao): pro lead, quem responde continua sendo o
    # mesmo numero de sempre. O chip B so conversa com o gestor.
    from app.services.whatsapp import EvolutionClient

    client = EvolutionClient()
    envio = client.send_text(destino, texto)

    if envio.erro:
        logger.error(
            "operador.acoes.aprovar_resposta_falhou call=%s canal=%s erro=%s",
            call.id, canal, envio.erro,
        )
        _registrar("aprovar_resposta", call.id, "erro", {"canal": canal, "erro": envio.erro[:200]})
        return Execucao(
            ok=False,
            resumo=(
                f"Não consegui enviar: {envio.erro}.\n"
                "Nada saiu pro lead. Me peça de novo quando o chip voltar."
            ),
        )

    agora = _agora()
    chip_jid = (client.instance_name or "nous") + "@s.whatsapp.net"
    try:
        msg_out = Mensagem(
            call_id=call.id,
            direcao="outbound",
            canal=canal,
            wa_message_id=envio.wa_message_id,
            remetente_jid=chip_jid,
            texto=texto,
            tipo_midia="texto",
            # 'agente' e nao 'manual': quem escreveu foi a IA, e assim o proprio
            # agente enxerga essa fala como dele no historico da conversa.
            origem="agente",
            enviado_em_wpp=agora,
            payload_bruto={
                "tipo": "resposta_aprovada_operador",
                "acao_pendente_id": str(acao.id),
                "codigo_ficha": acao.codigo,
                "mensagem_disparo_id": str(inbound.id) if inbound else None,
                "veredito": payload.get("veredito"),
                "modelo": payload.get("modelo"),
                "mock": envio.mock,
                "detalhe": envio.detalhe,
            },
        )
        db.add(msg_out)
        db.commit()
        # Veredito 'confirmado' aprovado pelo gestor (QA 05/11/2026): em modo
        # sombra a confirmacao nunca chegava na call (so o caminho de envio
        # direto chamava `_registrar_confirmacao`), entao a call seguia sem
        # 'confirmada' e o alerta de 1h antes saia mesmo com o lead confirmado.
        if payload.get("veredito") == "confirmado" and inbound is not None:
            try:
                from types import SimpleNamespace

                from app.services.agente.core import _registrar_confirmacao

                _registrar_confirmacao(
                    db, call, inbound,
                    SimpleNamespace(veredito="confirmado", modelo=payload.get("modelo")),
                )
            except Exception as e:
                logger.exception(
                    "operador.acoes.aprovar_resposta.confirmacao_erro call=%s erro=%s", call.id, e,
                )
                try:
                    db.rollback()
                except Exception:
                    pass
    except Exception as e:
        db.rollback()
        # A mensagem JA SAIU. Nao dá pra desfazer, e mentir aqui seria pior:
        # o gestor precisa saber que o WhatsApp tem uma fala que a timeline nao tem.
        logger.critical(
            "operador.acoes.resposta_enviada_sem_registro call=%s wa_id=%s erro=%s",
            call.id, envio.wa_message_id, e,
        )
        _registrar(
            "aprovar_resposta", call.id, "erro",
            {"canal": canal, "enviado": True, "registro": type(e).__name__},
        )
        return Execucao(
            ok=True,
            resumo=(
                f"Enviei pra {nome} {'no grupo' if canal == 'grupo' else 'no privado'}, "
                f"{_hhmm(agora)}.\n"
                "Mas NÃO consegui registrar na timeline da call: confere na tela."
            ),
            dados={"call_id": str(call.id), "registro": "falhou"},
        )

    logger.info(
        "operador.acoes.aprovar_resposta call=%s canal=%s wa_id=%s mock=%s",
        call.id, canal, envio.wa_message_id, envio.mock,
    )
    _registrar(
        "aprovar_resposta", call.id, "ok",
        {"canal": canal, "chars": len(texto), "mock": envio.mock},
    )
    return Execucao(
        ok=True,
        resumo=(
            f"Enviei pra {nome} {'no grupo da call' if canal == 'grupo' else 'no privado'}, "
            f"{_hhmm(agora)}.\nJá está na timeline da call."
        ),
        dados={"call_id": str(call.id), "canal": canal, "wa_message_id": envio.wa_message_id},
    )


# ===========================================================================
# Registro no REGISTRY do portao (acontece no import deste modulo)
# ===========================================================================

registrar_verbo(Verbo(
    nome=VERBO_MARCAR_REALIZADA,
    alvo_tipo="call",
    montar_ficha=_ficha_marcar_realizada,
    revalidar=_revalidar_marcar_realizada,
    executar=_executar_marcar_realizada,
    validade_min=15,
    exige_nome_do_lead=False,  # nao manda nada pro lead
    descricao="marcar CALL REALIZADA",
))

registrar_verbo(Verbo(
    nome=VERBO_MARCAR_NO_SHOW,
    alvo_tipo="call",
    montar_ficha=_ficha_marcar_no_show,
    revalidar=_revalidar_marcar_no_show,
    executar=_executar_marcar_no_show,
    # 5 minutos: dispara mensagem pro lead (catalogo, trava 6).
    validade_min=5,
    exige_nome_do_lead=True,  # `confirmo XXXX fabiana`
    descricao="marcar NÃO COMPARECEU",
))

registrar_verbo(Verbo(
    nome=VERBO_APROVAR_RESPOSTA,
    alvo_tipo="call",
    montar_ficha=_ficha_aprovar_resposta,
    revalidar=_revalidar_aprovar_resposta,
    executar=_executar_aprovar_resposta,
    # 15 minutos por decisao do gestor (06/08). Aqui o freio nao e o relogio,
    # e a revalidacao: qualquer fala nova do lead mata a ficha, e ler um texto
    # inteiro pra decidir se ele pode sair nao cabe em 5 minutos.
    validade_min=15,
    exige_nome_do_lead=True,  # vira mensagem irreversivel: exige o nome junto
    descricao="aprovar RESPOSTA PRO LEAD",
))
