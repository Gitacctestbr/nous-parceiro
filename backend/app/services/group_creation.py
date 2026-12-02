"""Logica de criar grupo no WhatsApp pra uma call.

Centraliza o passo a passo aqui pra ser reusado por:
- BackgroundTask em POST /api/calls (criacao automatica)
- Endpoint POST /api/calls/{id}/criar-grupo (retry manual)
- Eventual job de recovery (re-tentar grupos falhados)

Idempotente: se a call ja tem grupo_whatsapp, retorna o existente sem
chamar a Evolution de novo.
"""
from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.alerta_humano import AlertaHumano
from app.models.call import Call
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.services.entry_flow import executar_entrada
from app.services.log_operacao import registrar
from app.services.scheduler.generator import gerar_macros_agendadas
from app.services.whatsapp import (
    EvolutionClient,
    extrair_invite_code,
    pausa_pacing,
    render_nome_grupo,
)


# Criacao presa em 'grupo_criando' ha mais que isso = processo morreu no meio
# (deploy, crash, kill). Vale pro retry manual e pro zelador do scheduler.
CRIACAO_PRESA_APOS = timedelta(minutes=10)

# Fuso de referencia do teto diario: o dia "vira" a meia-noite de Brasilia,
# mesmo padrao BR de call_status.py e remarcacao.py.
BR = ZoneInfo("America/Sao_Paulo")

# Teto diario de grupos CRIADOS pelo chip (origem='criado_nous'), protecao
# anti-banimento: criar grupos em rajada e padrao classico de bot pro WhatsApp.
# Configuravel via env GRUPOS_CRIADOS_MAX_DIA (0 desliga a criacao automatica
# de proposito; a adocao de grupo existente continua funcionando).
TETO_GRUPOS_DIA_DEFAULT = 4


def _alertar_falha_grupo(db: Session, call: Call, motivo: str, fonte: str) -> None:
    """Alerta humano quando a criacao/adocao de grupo falha (auditoria 2026-07-08:
    a falha em background so gravava call.erro_criacao_grupo — quem nao abrisse
    a tela da call nunca ficava sabendo). Idempotente: 1 alerta aberto por call.
    NUNCA levanta.
    """
    try:
        ja = db.scalar(
            select(AlertaHumano.id).where(
                AlertaHumano.call_id == call.id,
                AlertaHumano.tipo == "falha_criacao_grupo",
                AlertaHumano.resolvido_em.is_(None),
            ).limit(1)
        )
        if ja is not None:
            return
        alerta = AlertaHumano(
            call_id=call.id,
            tipo="falha_criacao_grupo",
            payload={"motivo": motivo, "fonte": fonte},
        )
        db.add(alerta)
        db.commit()
        db.refresh(alerta)
        try:
            from app.services.agente.notificacao import notificar_alerta
            notificar_alerta(alerta.id, db=db)
        except Exception as e:
            logger.exception("group_creation.notificacao_excecao alerta=%s erro=%s", alerta.id, e)
    except Exception as e:
        logger.exception("group_creation.alerta_falha_excecao call=%s erro=%s", call.id, e)


def _gate_criacao(db: Session, call: Call, acao: str) -> str | None:
    """Valida estado da call pra iniciar criacao/adocao. Retorna erro ou None.

    'grupo_criando' NAO passa mais direto (auditoria 2026-07-08: dois cliques
    simultaneos passavam os dois pelo gate e criavam DOIS grupos reais no
    WhatsApp). So retoma se a criacao anterior esta presa ha mais de
    CRIACAO_PRESA_APOS (processo morreu no meio).
    """
    if call.estado == "cadastrada":
        return None
    if call.estado == "grupo_criando":
        ref = call.updated_at or call.created_at
        agora = datetime.now(timezone.utc)
        if ref is not None and (agora - ref) < CRIACAO_PRESA_APOS:
            return (
                f"ja existe uma criacao de grupo em andamento pra esta call "
                f"(iniciada ha menos de {int(CRIACAO_PRESA_APOS.total_seconds() // 60)}min) — aguarde"
            )
        logger.warning(
            "group_creation.retomando_criacao_presa call=%s acao=%s parada_desde=%s",
            call.id, acao, ref.isoformat() if ref else "?",
        )
        return None
    return f"estado invalido pra {acao}: {call.estado}"


def _resolver_foto_grupo(call: Call) -> str | None:
    """Decide qual foto usar pra essa call.

    Prioridade. (1) foto custom da call. (2) foto padrao do sistema via env.
    Retorna caminho local existente ou None se nao tem.
    """
    if call.foto_grupo_path:
        p = call.foto_grupo_path
        if os.path.isfile(p):
            return p
        logger.warning("group_creation.foto_custom_nao_existe call=%s path=%s", call.id, p)
    default = (os.getenv("FOTO_GRUPO_DEFAULT_PATH") or "").strip()
    if default and os.path.isfile(default):
        return default
    return None


logger = logging.getLogger("nous.group_creation")


def _teto_grupos_dia() -> int:
    """Le o teto diario de grupos criados do env GRUPOS_CRIADOS_MAX_DIA.

    Parse defensivo: env ausente usa o default; valor invalido ou negativo
    loga warning e usa o default (nunca derruba a criacao por env torto).
    Zero e valido e significa criacao automatica DESLIGADA de proposito
    (a adocao de grupo existente continua sendo o caminho recomendado).
    """
    raw = (os.getenv("GRUPOS_CRIADOS_MAX_DIA") or "").strip()
    if not raw:
        return TETO_GRUPOS_DIA_DEFAULT
    try:
        teto = int(raw)
    except ValueError:
        logger.warning(
            "group_creation.teto_env_invalido valor=%r usando_default=%d",
            raw, TETO_GRUPOS_DIA_DEFAULT,
        )
        return TETO_GRUPOS_DIA_DEFAULT
    if teto < 0:
        logger.warning(
            "group_creation.teto_env_invalido valor=%r (negativo) usando_default=%d",
            raw, TETO_GRUPOS_DIA_DEFAULT,
        )
        return TETO_GRUPOS_DIA_DEFAULT
    return teto


def _grupos_criados_hoje(db: Session) -> int:
    """Conta grupos criados pelo chip (origem='criado_nous') desde a meia-noite
    de Brasilia, em UTC no banco. Grupos adotados e grupos de dias anteriores
    NAO contam: a adocao e leitura/entrada (risco baixo) e fica de fora do teto.
    """
    inicio_dia_br = datetime.now(BR).replace(hour=0, minute=0, second=0, microsecond=0)
    inicio_dia_utc = inicio_dia_br.astimezone(timezone.utc)
    total = db.scalar(
        select(func.count())
        .select_from(GrupoWhatsapp)
        .where(
            GrupoWhatsapp.origem == "criado_nous",
            GrupoWhatsapp.created_at >= inicio_dia_utc,
        )
    )
    return int(total or 0)


def criar_grupo_para_call(
    call_id: uuid.UUID,
    db: Session | None = None,
    client: EvolutionClient | None = None,
) -> dict:
    """Cria o grupo no WhatsApp para a call dada.

    Retorna dict com chaves: ok (bool), grupo_id (UUID|None), erro (str|None).
    NUNCA levanta excecao — erros sempre voltam no campo `erro`.
    """
    own_db = db is None
    if own_db:
        db = SessionLocal()
    client = client or EvolutionClient()

    try:
        return _executar(db, client, call_id)
    finally:
        if own_db:
            db.close()


def _executar(db: Session, client: EvolutionClient, call_id: uuid.UUID) -> dict:
    # Lock na linha da call: serializa criadores concorrentes (duplo clique,
    # BackgroundTask + retry manual). Sem o lock, os dois passavam pelo gate
    # e criavam DOIS grupos reais no WhatsApp (auditoria 2026-07-08).
    # `of: Call` porque lead/closer sao eager-joined (LEFT JOIN) e o Postgres
    # nao permite FOR UPDATE no lado nullable do join.
    call = db.get(Call, call_id, with_for_update={"of": Call})
    if not call:
        db.rollback()
        return {"ok": False, "grupo_id": None, "erro": "call nao encontrada"}

    # Idempotencia: se ja tem grupo, retorna sem mexer
    existente = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call_id))
    if existente:
        logger.info("group_creation.idempotente call=%s ja tem grupo=%s", call_id, existente.id)
        # Se a call por algum motivo nao esta em estado de grupo criado, conserta
        if call.estado in ("cadastrada", "grupo_criando"):
            call.estado = "grupo_criado"
            call.erro_criacao_grupo = None
        db.commit()  # commit sempre: libera o lock do FOR UPDATE
        registrar("grupo", "criar_grupo", alvo=str(call_id), resultado="skip",
                  detalhe={"motivo": "ja_tinha_grupo"})
        return {"ok": True, "grupo_id": existente.id, "erro": None}

    erro_gate = _gate_criacao(db, call, "criar grupo")
    if erro_gate:
        db.rollback()
        registrar("grupo", "criar_grupo", alvo=str(call_id), resultado="skip",
                  detalhe={"motivo": "gate", "erro": erro_gate[:200]})
        return {"ok": False, "grupo_id": None, "erro": erro_gate}

    # Teto diario de grupos criados pelo chip (protecao anti-banimento).
    # Checado DEPOIS da idempotencia (call que ja tem grupo continua retornando
    # o existente sem consultar teto) e ANTES de marcar 'grupo_criando' e de
    # qualquer chamada Evolution. Cobre os dois callers reais: BackgroundTask
    # do POST /api/calls e o retry manual. A adocao NAO passa por aqui.
    teto = _teto_grupos_dia()
    criados_hoje = _grupos_criados_hoje(db)
    if criados_hoje >= teto:
        # Estado explicito 'cadastrada' cobre tambem a retomada de criacao
        # presa (que chega aqui em 'grupo_criando'). Commit libera o lock.
        call.estado = "cadastrada"
        call.erro_criacao_grupo = (
            f"teto diario de grupos criados pelo chip atingido ({teto}/dia): "
            "crie o grupo manualmente no WhatsApp e conecte pela opcao de "
            "grupo existente. O teto zera a meia-noite (horario de Brasilia)"
        )
        db.commit()
        logger.warning(
            "group_creation.teto_diario_atingido call=%s criados_hoje=%d teto=%d",
            call_id, criados_hoje, teto,
        )
        _alertar_falha_grupo(db, call, call.erro_criacao_grupo, "teto_diario_grupos")
        registrar("grupo", "criar_grupo", alvo=str(call_id), resultado="skip",
                  detalhe={"motivo": "teto_diario", "criados_hoje": criados_hoje, "teto": teto})
        return {"ok": False, "grupo_id": None, "erro": call.erro_criacao_grupo}

    call.estado = "grupo_criando"
    db.commit()

    lead = call.lead  # joined load via relationship em Call.lead
    nome = render_nome_grupo(lead.nome, template_custom=call.nome_grupo)
    participantes = [lead.numero_whatsapp]

    # Closer (opcional no schema, obrigatorio no POST de calls novas) entra junto
    # na criacao do grupo. Se WhatsApp recusar (privacidade), fica fora —
    # closer e conhecido do gestor entao geralmente aceita. Sem fallback
    # de link no privado por enquanto.
    closer = call.closer if call.closer_id else None
    if closer and closer.arquivado_em is None:
        if closer.numero_whatsapp != lead.numero_whatsapp:
            participantes.append(closer.numero_whatsapp)

    resultado = client.create_group(nome_grupo=nome, participantes=participantes)

    if resultado.erro:
        # Volta pro estado anterior e registra erro
        call.estado = "cadastrada"
        call.erro_criacao_grupo = resultado.erro
        db.commit()
        logger.warning("group_creation.falha call=%s erro=%s", call_id, resultado.erro)
        _alertar_falha_grupo(db, call, f"Criacao do grupo falhou: {resultado.erro}", "criar_grupo")
        registrar("grupo", "criar_grupo", alvo=str(call_id), resultado="erro",
                  detalhe={"erro": resultado.erro[:200]})
        return {"ok": False, "grupo_id": None, "erro": resultado.erro}

    grupo = GrupoWhatsapp(
        call_id=call.id,
        group_jid=resultado.group_jid,
        nome_grupo=resultado.nome,
        criado_em_wpp=datetime.now(timezone.utc),
    )
    db.add(grupo)
    call.estado = "grupo_criado"
    call.erro_criacao_grupo = None

    try:
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error("group_creation.commit_fail call=%s erro=%s", call_id, e)
        registrar("grupo", "criar_grupo", alvo=str(call_id), resultado="erro",
                  detalhe={"erro": f"falha ao persistir grupo: {e}"[:200]})
        # Estado fica em 'grupo_criando' — proxima tentativa percebe e
        # vai tentar de novo (o grupo do WhatsApp ja existe la, mas a
        # idempotencia por call_id no banco nao ajuda. Sem retry automatico.)
        return {"ok": False, "grupo_id": None, "erro": f"falha ao persistir grupo: {e}"}

    db.refresh(grupo)

    # Tenta setar foto do grupo. Falha NAO bloqueia o resto — grupo continua
    # existindo, so fica sem foto. Caller pode reagir via UI/retry depois.
    foto_path = _resolver_foto_grupo(call)
    if foto_path:
        # Pausa humanizada entre criar o grupo e mexer na foto: acoes coladas
        # em rajada sao padrao de bot pro WhatsApp. Sem foto NAO pausa aqui
        # (vale so o intervalo unico de pos_participantes, sem empilhar os dois).
        # Roda depois do commit de 'grupo_criado', entao nao segura lock de banco.
        pausa_pacing("pos_criacao", client.mock)
        foto_result = client.set_group_picture(resultado.group_jid, foto_path)
        if not foto_result.sucesso:
            logger.warning(
                "group_creation.foto_falhou call=%s grupo=%s erro=%s",
                call.id, grupo.id, foto_result.erro,
            )

    # Gera macro_agendada pra todas as macros selecionadas da call.
    # Idempotente: se ja existir, retorna sem regerar.
    # Falhas aqui NAO bloqueiam o sucesso do grupo — sao logadas e seguem.
    # ANTES do entry_flow de proposito: se a entrada por addParticipant der
    # certo, marcar_entrada redistribui as macros — e isso exige que elas ja
    # existam (mesma inversao corrigida na adocao, 2026-06-10).
    try:
        rel = gerar_macros_agendadas(call.id, db=db)
        logger.info(
            "group_creation.macros_geradas call=%s geradas=%d puladas=%d",
            call_id, len(rel.geradas), len(rel.puladas),
        )
    except Exception as e:
        logger.exception("group_creation.gerar_macros_erro call=%s erro=%s", call_id, e)

    # Pausa grande antes da primeira acao de participante (o add do lead dentro
    # do entry_flow): e o intervalo que mais separa o fluxo de um script.
    # Nao segura lock de banco (o commit do estado ja saiu la atras).
    pausa_pacing("pos_participantes", client.mock)

    # Apos criar grupo, dispara fluxo de entrada (addParticipant ou fallback link).
    # Reusa a mesma sessao (db) — entry_flow nao fecha sessao que nao abriu.
    # pacing=True liga as pausas humanizadas internas do entry_flow (pos_add_lead
    # e pos_link); o reenvio manual de convite segue com o default False.
    entrada = executar_entrada(call.id, db=db, client=client, pacing=True)
    if not entrada["ok"]:
        # Grupo foi criado, mas entrada falhou. Manter estado 'grupo_criado'
        # e registrar erro em erro_criacao_grupo pra UI mostrar.
        call.erro_criacao_grupo = f"grupo criado, mas entrada do lead falhou: {entrada['erro']}"
        db.commit()
        logger.warning(
            "group_creation.entrada_falhou call=%s grupo=%s erro=%s",
            call_id, grupo.id, entrada["erro"],
        )
        _alertar_falha_grupo(
            db, call,
            f"Grupo criado, mas a entrada do lead falhou: {entrada['erro']}",
            "criar_grupo.entrada",
        )

    # Desfecho de negocio no log operacional (a trilha fina passo a passo ja
    # sai das linhas evolution_api: create_group, set_group_picture etc).
    registrar("grupo", "criar_grupo", alvo=str(call_id), resultado="ok",
              detalhe={"grupo_id": str(grupo.id), "entrada_ok": entrada["ok"]})
    return {"ok": True, "grupo_id": grupo.id, "erro": None}


def recuperar_criacoes_presas(db: Session | None = None) -> int:
    """Zelador: call presa em 'grupo_criando' ha mais de CRIACAO_PRESA_APOS
    volta pra 'cadastrada' + alerta (auditoria 2026-07-08: se o processo
    morria no meio, a call ficava presa PRA SEMPRE — nenhum job olhava).
    Roda no _job_dispatcher. NUNCA levanta.
    """
    own_db = db is None
    if own_db:
        db = SessionLocal()
    try:
        corte = datetime.now(timezone.utc) - CRIACAO_PRESA_APOS
        presas = list(db.scalars(
            select(Call).where(
                Call.estado == "grupo_criando",
                Call.updated_at < corte,
            )
        ))
        for call in presas:
            call.estado = "cadastrada"
            call.erro_criacao_grupo = (
                "criacao do grupo foi interrompida no meio (processo caiu) — "
                "use o botao de criar/conectar grupo de novo"
            )
            db.commit()
            logger.error("group_creation.presa_recuperada call=%s", call.id)
            _alertar_falha_grupo(
                db, call,
                "Criacao de grupo ficou presa e foi resetada — a call precisa "
                "de nova tentativa manual de criar/conectar o grupo.",
                "zelador_grupo_criando",
            )
        if presas:
            registrar("grupo", "zelador_recupera_presa", resultado="ok",
                      detalhe={"presas": len(presas)})
        return len(presas)
    except Exception as e:
        logger.exception("group_creation.zelador.erro erro=%s", e)
        return 0
    finally:
        if own_db:
            db.close()


def adotar_grupo_existente(
    call_id: uuid.UUID,
    link_convite: str,
    db: Session | None = None,
    client: EvolutionClient | None = None,
) -> dict:
    """Conecta uma call a um grupo de WhatsApp que JA existe (criado na mao).

    Caminho paralelo ao criar_grupo_para_call (2026-05-27): em vez do Nous criar
    o grupo, o gestor cria, copia o link de convite e cola aqui. O chip entra
    pelo link e a call passa a ser gerenciada pela MESMA maquinaria (gate de
    entrada, polling 30s, redistribuicao, timeout 24h).

    Diferente do fluxo classico, NAO executa entry_flow (nao tenta adicionar o
    lead nem mandar link no privado): o grupo e do gestor, quem coloca o lead
    e ele. O Nous so observa via polling se o lead entrou.

    Idempotente por call_id. NUNCA levanta excecao — erros voltam em `erro`.
    """
    own_db = db is None
    if own_db:
        db = SessionLocal()
    client = client or EvolutionClient()

    try:
        return _executar_adocao(db, client, call_id, link_convite)
    finally:
        if own_db:
            db.close()


def _executar_adocao(
    db: Session, client: EvolutionClient, call_id: uuid.UUID, link_convite: str,
) -> dict:
    # Mesmo lock anti-concorrencia do criar_grupo (ver _executar)
    call = db.get(Call, call_id, with_for_update={"of": Call})
    if not call:
        db.rollback()
        return {"ok": False, "grupo_id": None, "erro": "call nao encontrada"}

    # Idempotencia: se ja tem grupo (criado ou adotado), nao mexe
    existente = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call_id))
    if existente:
        logger.info("group_creation.adocao.idempotente call=%s ja tem grupo=%s", call_id, existente.id)
        if call.estado in ("cadastrada", "grupo_criando"):
            call.estado = "grupo_criado"
            call.erro_criacao_grupo = None
        db.commit()
        registrar("grupo", "adotar_grupo", alvo=str(call_id), resultado="skip",
                  detalhe={"motivo": "ja_tinha_grupo"})
        return {"ok": True, "grupo_id": existente.id, "erro": None}

    erro_gate = _gate_criacao(db, call, "conectar grupo")
    if erro_gate:
        db.rollback()
        registrar("grupo", "adotar_grupo", alvo=str(call_id), resultado="skip",
                  detalhe={"motivo": "gate", "erro": erro_gate[:200]})
        return {"ok": False, "grupo_id": None, "erro": erro_gate}

    code = extrair_invite_code(link_convite)
    if not code:
        call.erro_criacao_grupo = "link de convite invalido — cole o link no formato chat.whatsapp.com/..."
        db.commit()
        registrar("grupo", "adotar_grupo", alvo=str(call_id), resultado="erro",
                  detalhe={"erro": "link de convite invalido"})
        return {"ok": False, "grupo_id": None, "erro": call.erro_criacao_grupo}

    call.estado = "grupo_criando"
    db.commit()

    # Passo 1: descobre jid + nome do grupo a partir do link
    info = client.resolver_grupo_por_convite(code)
    if info.erro or not info.group_jid:
        call.estado = "cadastrada"
        call.erro_criacao_grupo = info.erro or "nao consegui ler o grupo pelo link"
        db.commit()
        logger.warning("group_creation.adocao.invite_info_falhou call=%s erro=%s", call_id, info.erro)
        _alertar_falha_grupo(db, call, f"Adocao de grupo falhou ao ler o link: {call.erro_criacao_grupo}", "adotar_grupo")
        registrar("grupo", "adotar_grupo", alvo=str(call_id), resultado="erro",
                  detalhe={"erro": call.erro_criacao_grupo[:200]})
        return {"ok": False, "grupo_id": None, "erro": call.erro_criacao_grupo}

    # Passo 2: chip entra no grupo pelo link (idempotente se ja for membro)
    entrada = client.entrar_via_convite(code)
    if not entrada.sucesso:
        call.estado = "cadastrada"
        call.erro_criacao_grupo = f"o chip nao conseguiu entrar no grupo: {entrada.erro}"
        db.commit()
        logger.warning("group_creation.adocao.accept_falhou call=%s erro=%s", call_id, entrada.erro)
        _alertar_falha_grupo(db, call, call.erro_criacao_grupo, "adotar_grupo")
        registrar("grupo", "adotar_grupo", alvo=str(call_id), resultado="erro",
                  detalhe={"erro": call.erro_criacao_grupo[:200]})
        return {"ok": False, "grupo_id": None, "erro": call.erro_criacao_grupo}

    # Passos 3-5 compartilhados com a adocao por JID
    nome = (info.nome or "").strip() or render_nome_grupo(call.lead.nome, template_custom=call.nome_grupo)
    resultado = _finalizar_adocao(db, client, call, info.group_jid, nome)
    if resultado["ok"]:
        logger.info(
            "group_creation.adocao.ok call=%s grupo=%s jid=%s ja_era_membro=%s",
            call_id, resultado["grupo_id"], info.group_jid, entrada.ja_era_membro,
        )
        registrar("grupo", "adotar_grupo", alvo=str(call_id), resultado="ok",
                  detalhe={"grupo_id": str(resultado["grupo_id"])})
    else:
        # Cobre os desfechos de _finalizar_adocao (conflito de grupo em uso,
        # falha de commit) sem tocar na funcao compartilhada.
        registrar("grupo", "adotar_grupo", alvo=str(call_id), resultado="erro",
                  detalhe={"erro": str(resultado["erro"])[:200]})
    return resultado


def adotar_grupo_por_jid(
    call_id: uuid.UUID,
    group_jid: str,
    nome: str | None = None,
    db: Session | None = None,
    client: EvolutionClient | None = None,
) -> dict:
    """Conecta uma call a um grupo que o chip JA participa, escolhido no picker.

    Caminho irmao do adotar_grupo_existente (2026-07-11): em vez de colar o
    link de convite, o gestor escolhe o grupo na lista dos grupos do chip
    (GET /api/whatsapp/grupos). Como o chip ja esta dentro, nao ha inviteInfo
    nem acceptInvite — validamos a membership consultando os participantes e
    aproveitamos essa mesma consulta pra detectar se o lead ja entrou.

    Igual a adocao por link: NAO executa entry_flow; o Nous so observa.
    Idempotente por call_id. NUNCA levanta excecao — erros voltam em `erro`.
    """
    own_db = db is None
    if own_db:
        db = SessionLocal()
    client = client or EvolutionClient()

    try:
        return _executar_adocao_por_jid(db, client, call_id, group_jid, nome)
    finally:
        if own_db:
            db.close()


def _executar_adocao_por_jid(
    db: Session, client: EvolutionClient, call_id: uuid.UUID,
    group_jid: str, nome: str | None,
) -> dict:
    # Mesmo lock anti-concorrencia do criar_grupo (ver _executar)
    call = db.get(Call, call_id, with_for_update={"of": Call})
    if not call:
        db.rollback()
        return {"ok": False, "grupo_id": None, "erro": "call nao encontrada"}

    # Idempotencia: se ja tem grupo (criado ou adotado), nao mexe
    existente = db.scalar(select(GrupoWhatsapp).where(GrupoWhatsapp.call_id == call_id))
    if existente:
        logger.info("group_creation.adocao_jid.idempotente call=%s ja tem grupo=%s", call_id, existente.id)
        if call.estado in ("cadastrada", "grupo_criando"):
            call.estado = "grupo_criado"
            call.erro_criacao_grupo = None
        db.commit()
        registrar("grupo", "adotar_grupo_jid", alvo=str(call_id), resultado="skip",
                  detalhe={"motivo": "ja_tinha_grupo"})
        return {"ok": True, "grupo_id": existente.id, "erro": None}

    erro_gate = _gate_criacao(db, call, "conectar grupo")
    if erro_gate:
        db.rollback()
        registrar("grupo", "adotar_grupo_jid", alvo=str(call_id), resultado="skip",
                  detalhe={"motivo": "gate", "erro": erro_gate[:200]})
        return {"ok": False, "grupo_id": None, "erro": erro_gate}

    jid = (group_jid or "").strip()
    if "@g.us" not in jid:
        call.erro_criacao_grupo = "identificador de grupo invalido — escolha o grupo na lista de novo"
        db.commit()
        registrar("grupo", "adotar_grupo_jid", alvo=str(call_id), resultado="erro",
                  detalhe={"erro": "identificador de grupo invalido"})
        return {"ok": False, "grupo_id": None, "erro": call.erro_criacao_grupo}

    call.estado = "grupo_criando"
    db.commit()

    # Passo 1: valida que o chip realmente participa do grupo (a lista do picker
    # pode estar velha, ou o chip pode ter sido removido). A mesma consulta
    # serve depois pra detectar se o lead ja esta dentro.
    parts = client.get_group_participants(jid)
    if parts.erro:
        call.estado = "cadastrada"
        call.erro_criacao_grupo = (
            "nao consegui confirmar o chip dentro desse grupo "
            f"({parts.erro}) — use o link de convite como alternativa"
        )
        db.commit()
        logger.warning("group_creation.adocao_jid.participants_falhou call=%s erro=%s", call_id, parts.erro)
        _alertar_falha_grupo(db, call, call.erro_criacao_grupo, "adotar_grupo_jid")
        registrar("grupo", "adotar_grupo_jid", alvo=str(call_id), resultado="erro",
                  detalhe={"erro": call.erro_criacao_grupo[:200]})
        return {"ok": False, "grupo_id": None, "erro": call.erro_criacao_grupo}

    nome_final = (nome or "").strip() or render_nome_grupo(call.lead.nome, template_custom=call.nome_grupo)
    resultado = _finalizar_adocao(db, client, call, jid, nome_final, parts_ja_consultados=parts)
    if resultado["ok"]:
        logger.info(
            "group_creation.adocao_jid.ok call=%s grupo=%s jid=%s",
            call_id, resultado["grupo_id"], jid,
        )
        registrar("grupo", "adotar_grupo_jid", alvo=str(call_id), resultado="ok",
                  detalhe={"grupo_id": str(resultado["grupo_id"])})
    else:
        # Cobre os desfechos de _finalizar_adocao (conflito de grupo em uso,
        # falha de commit) sem tocar na funcao compartilhada.
        registrar("grupo", "adotar_grupo_jid", alvo=str(call_id), resultado="erro",
                  detalhe={"erro": str(resultado["erro"])[:200]})
    return resultado


def _finalizar_adocao(
    db: Session,
    client: EvolutionClient,
    call: Call,
    group_jid: str,
    nome: str,
    parts_ja_consultados=None,
) -> dict:
    """Passos finais comuns as duas adocoes (por link e por JID).

    Registra o GrupoWhatsapp(origem='adotado'), gera as macros e faz a checagem
    imediata de presenca do lead — NESSA ordem. A ordem macros-antes-da-checagem
    e sagrada: se o lead ja estiver no grupo, marcar_entrada dispara a
    redistribuicao, e ela so re-ancora a boas-vindas pra "agora" se as macros
    ja existirem. Ordem invertida era o bug que deixava a boas-vindas agendada
    pra hora exata da call (2026-06-10).
    """
    # Guard anti-cruzamento (revisao adversarial 2026-07-11): o mesmo grupo de
    # WhatsApp NAO pode ser gerenciado por duas calls vivas ao mesmo tempo —
    # seriam duas cadencias misturadas no mesmo grupo (boas-vindas duplicada,
    # dois links de call) e inbound atribuido a call errada. grupo_whatsapp so
    # tem UNIQUE por call_id, entao o enforcement e aqui, no ponto comum das
    # adocoes por link e por JID.
    from app.models.call import ESTADOS_TERMINAIS_NAO_DISPARA

    conflito = db.scalar(
        select(GrupoWhatsapp)
        .join(Call, Call.id == GrupoWhatsapp.call_id)
        .where(
            GrupoWhatsapp.group_jid == group_jid,
            GrupoWhatsapp.call_id != call.id,
            Call.estado.notin_(ESTADOS_TERMINAIS_NAO_DISPARA),
        )
        .limit(1)
    )
    if conflito is not None:
        call_dona = db.get(Call, conflito.call_id)
        nome_lead_dono = call_dona.lead.nome if call_dona and call_dona.lead else "?"
        call.estado = "cadastrada"
        call.erro_criacao_grupo = (
            f"esse grupo ja esta em uso pela call ativa de {nome_lead_dono} — "
            "escolha outro grupo, ou finalize/cancele a call antiga primeiro"
        )
        db.commit()
        logger.warning(
            "group_creation.adocao.grupo_em_uso call=%s jid=%s call_dona=%s",
            call.id, group_jid, conflito.call_id,
        )
        _alertar_falha_grupo(db, call, call.erro_criacao_grupo, "adotar_grupo_conflito")
        return {"ok": False, "grupo_id": None, "erro": call.erro_criacao_grupo}

    grupo = GrupoWhatsapp(
        call_id=call.id,
        group_jid=group_jid,
        nome_grupo=nome,
        origem="adotado",
        criado_em_wpp=datetime.now(timezone.utc),
    )
    db.add(grupo)
    call.estado = "grupo_criado"
    call.erro_criacao_grupo = None
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error("group_creation.adocao.commit_fail call=%s erro=%s", call.id, e)
        return {"ok": False, "grupo_id": None, "erro": f"falha ao persistir grupo adotado: {e}"}
    db.refresh(grupo)

    # Gera as macros agendadas (ficam seguras pelo gate ate o lead entrar)
    try:
        rel = gerar_macros_agendadas(call.id, db=db)
        logger.info(
            "group_creation.adocao.macros_geradas call=%s geradas=%d puladas=%d",
            call.id, len(rel.geradas), len(rel.puladas),
        )
    except Exception as e:
        logger.exception("group_creation.adocao.gerar_macros_erro call=%s erro=%s", call.id, e)

    # Checagem imediata — se o lead JA esta no grupo, marca entrada na hora
    # (libera as macros + boas-vindas sai ja). Senao, o polling de 30s detecta
    # quando ele entrar. Falha aqui NAO bloqueia: o polling e a rede de seguranca.
    try:
        _detectar_lead_ja_presente(db, client, call, grupo, parts=parts_ja_consultados)
    except Exception as e:
        logger.exception("group_creation.adocao.checagem_imediata_erro call=%s erro=%s", call.id, e)

    return {"ok": True, "grupo_id": grupo.id, "erro": None}


def _detectar_lead_ja_presente(
    db: Session, client: EvolutionClient, call: Call, grupo: GrupoWhatsapp, parts=None,
) -> None:
    """Se o lead ja consta nos participantes do grupo adotado, marca entrada agora.

    `parts` opcional: snapshot de participantes ja consultado pelo caller
    (adocao por JID valida membership com a mesma chamada — evita bater na
    Evolution duas vezes seguidas pro mesmo grupo).
    """
    from app.services.group_membership import marcar_entrada, numeros_batem

    if parts is None:
        parts = client.get_group_participants(grupo.group_jid)
    if parts.erro or not parts.numeros:
        return
    numero_lead = "".join(c for c in (call.lead.numero_whatsapp or "") if c.isdigit())
    if not numero_lead:
        return
    if any(numeros_batem(n, numero_lead) for n in parts.numeros):
        marcar_entrada(call.id, db, fonte="adocao_grupo")
