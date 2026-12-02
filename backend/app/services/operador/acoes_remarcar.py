"""VERBO `remarcar_call`: "remarca a fabiana pra sexta 10h" com ficha e codigo.

Nasceu com a regua de resgate (2026-08-07). O fluxo A ("a fabiana avisou que
nao vem") pausa os envios e espera horarios; quando o lead escolhe um, o
gestor digita "remarca a fabiana pra terca 14h" e ESTE verbo aplica a mudanca:
data nova, cadencia reprogramada, envios religados e degraus antigos da regua
cancelados. Tudo atras do portao: ficha escrita pelo servidor, `confirmo` com
codigo + nome, revalidacao no instante da execucao.

V1 DECLARADO: so DATA E HORA. Mudar funil, lead, macros ou link continua na
tela, e a propria ficha avisa isso. O porteiro so extrai dia e hora do texto,
entao pedido com mais coisa dentro chega aqui como remarcacao pura: a linha de
escopo na ficha e o que impede o gestor de confirmar achando que o resto
tambem mudou.

═══════════════════════════════════════════════════════════════════════════
POR QUE A PREVIA SAI DO ENDPOINT (`previa_edicao`), E NAO DE `montar_plano` na mao
═══════════════════════════════════════════════════════════════════════════

Editar call e "aplicar um plano conferido" (regra de projeto de 31/07), e o
`plano_token` assina MUNDO + EFEITO + CAMPOS. O PATCH remonta o contexto com
`_montar_contexto` e compara tokens: se a ficha montasse o plano por conta
propria (outra formatacao de campos, outra lista de avisos), o token da ficha
NUNCA bateria com o do PATCH e toda confirmacao morreria num 409 falso. Por
isso a previa daqui e a MESMA funcao da tela, chamada como funcao Python
(padrao ja usado por `acoes.marcar_realizada_agora` com o endpoint de
realizada): um caminho so de regra, token identico dos dois lados. Efeito
colateral aceito: a elegibilidade tambem e a da tela (`_checar_elegibilidade`),
entao call em `no_show` ainda nao remarca por aqui nem por la; quando aquele
portao abrir, este verbo herda de graca.

═══════════════════════════════════════════════════════════════════════════
FICHA VIVA: mesmos parametros = mesma ficha, parametros diferentes = FICHA NOVA
═══════════════════════════════════════════════════════════════════════════

Ate 11/08/2026 qualquer pedido de remarcacao pra uma call que ja tinha ficha
aberta devolvia a ficha ANTIGA, com a data antiga dentro. "remarca a fabiana
pra sexta 10h" e depois "remarca a fabiana pra sabado 15h" respondiam o mesmo
codigo, e o `confirmo` aplicava SEXTA: a revalidacao aprovava porque ela
confere o payload da ficha contra o mundo, e o payload nao tinha mudado (quem
mudou de ideia foi o gestor, e ninguem tinha perguntado a ele).

A regra agora e uma so: MESMOS PARAMETROS reusam a ficha (repetir a mesma
frase nao pode gerar codigo novo a cada vez, senao o `confirmo` vira loteria
entre codigos), PARAMETRO DIFERENTE mata a ficha antiga e abre uma nova, com
codigo novo. Cancelar e nao so reescrever o texto porque o codigo antigo
continuaria valido: bastaria ele responder o codigo que ja estava na tela do
celular pra executar a data que ele acabou de descartar.

CONTRATO DO PAYLOAD (quem abre preenche; as tres funcoes leem o MESMO dict):
    call_id          (obrigatorio) str(uuid) da call
    nome_lead        (OBRIGATORIO: `confirmo XXXX fabiana`)
    data_hora_nova   ISO com fuso, a data/hora que o gestor pediu
    plano_token      token da previa montada na hora da ficha
    avisos           codigos dos avisos que a ficha mostrou (viram
                     `avisos_confirmados` no PATCH: o gestor leu na ficha)
    estado_call      FOTO do estado na hora da ficha (trava 7)
    pausa_automatica True quando a pausa dos envios veio do fluxo A: e o que
                     autoriza religar sozinho no pos-sucesso

POS-SUCESSO (mesma sessao, depois do PATCH commitar):
    - religa `envios_pausados_em` SO se a pausa foi automatica do fluxo A;
    - degrau de regua nao terminal vira `cancelada` com motivo "call remarcada"
      (estado, nunca DELETE: historico e sagrado);
    - ficha viva de `enviar_degrau_resgate` desta call morre pelo portao.
    Falha aqui NAO desfaz a remarcacao (ja commitada): o resumo avisa que a
    limpeza ficou pra tela. Falha silenciosa e proibida.

NUNCA levanta, exceto `montar_ficha` com payload errado (contrato do Verbo:
erro de programacao do caller, que ja roda em try/except).
"""
from __future__ import annotations

import logging
import uuid as uuid_mod
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.acao_pendente import AcaoPendente
from app.models.call import Call, ESTADOS_TERMINAIS_NAO_DISPARA
from app.models.lead import Lead
from app.models.tentativa_remarcacao import TentativaRemarcacao
from app.services.log_operacao import registrar as registrar_log
from app.services.operador import portao, resolver
from app.services.operador.portao import Execucao, Verbo, registrar_verbo


logger = logging.getLogger("nous.operador.acoes_remarcar")

BR = ZoneInfo("America/Sao_Paulo")

VERBO_REMARCAR_CALL = "remarcar_call"

# Nome do verbo dos degraus da regua (registrado por `acoes_resgate`). Constante
# repetida DE PROPOSITO, com o mesmo valor do contrato: importar o modulo so
# pra ler a string criaria acoplamento de boot entre os dois verbos.
VERBO_ENVIAR_DEGRAU = "enviar_degrau_resgate"

# Estados de degrau que ainda podem virar mensagem ou cobranca. Sao os que a
# remarcacao mata (a call mudou de data: a regua antiga perdeu o assunto).
ESTADOS_DEGRAU_VIVOS = (
    "aguardando_horarios", "bloqueada", "pendente",
    "aguardando_aprovacao", "aguardando_humano",
)

VALIDADE_FICHA_MIN = 15


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _quando(dt: datetime | None) -> str:
    """`hoje 14h00`, `amanhã 09h30`, `05/08 17h30`. Delegado ao resolver pra
    falar identico as fichas e listas do resto do operador."""
    quando = _aware(dt)
    if quando is None:
        return "sem horário"
    return resolver.Candidato(
        call_id="", lead_id="", nome_lead="", data_hora=quando, estado="",
    ).quando


def _rotulo(estado: str | None) -> str:
    """Estado da call em portugues de gente, sem duplicar o mapa de `acoes`."""
    try:
        from app.services.operador.acoes import ROTULO_ESTADO

        return ROTULO_ESTADO.get((estado or "").strip(), (estado or "?").strip())
    except Exception:
        return (estado or "?").strip()


def _uuid(valor: Any) -> uuid_mod.UUID | None:
    if isinstance(valor, uuid_mod.UUID):
        return valor
    try:
        return uuid_mod.UUID(str(valor))
    except (TypeError, ValueError, AttributeError):
        return None


def _buscar_call(db: Session, payload: dict[str, Any]) -> Call | None:
    call_id = _uuid((payload or {}).get("call_id"))
    if call_id is None:
        return None
    try:
        return db.get(Call, call_id)
    except Exception as e:
        logger.exception("operador.acoes_remarcar.buscar_call_erro erro=%s", e)
        return None


def _data_nova_do_payload(payload: dict[str, Any]) -> datetime | None:
    """ISO do payload de volta a datetime aware. Sem fuso nao vale: aritmetica
    de cadencia com datetime ingenuo e a classe de bug que a edicao caça."""
    bruto = str((payload or {}).get("data_hora_nova") or "").strip()
    if not bruto:
        return None
    try:
        data = datetime.fromisoformat(bruto)
    except ValueError:
        return None
    return data if data.tzinfo else None


def _registrar(call_id: Any, resultado: str, detalhe: dict[str, Any]) -> None:
    """Espelho no log operacional (trava 11: toda acao do WhatsApp aparece num
    segundo canal)."""
    registrar_log(
        "sistema", "operador.acao.remarcar_call", alvo=str(call_id)[:120],
        resultado=resultado, detalhe=detalhe,
    )


# ---------------------------------------------------------------------------
# Previa: a MESMA da tela (ver docstring do modulo)
# ---------------------------------------------------------------------------


def _previa(db: Session, call: Call, data_nova: datetime) -> tuple[dict | None, str | None]:
    """(plano da previa, None) ou (None, motivo em portugues).

    Import preguicoso: `routers.calls` puxa meio backend e nao pode entrar no
    import time deste modulo (mesmo padrao de `acoes`).
    """
    from fastapi import HTTPException

    from app.routers.calls import previa_edicao
    from app.schemas.call import CallEdit

    try:
        plano = previa_edicao(call.id, CallEdit(data_hora=data_nova), db)
    except HTTPException as e:
        db.rollback()
        return None, str(getattr(e, "detail", "") or "").strip() or "o sistema recusou"
    except Exception as e:
        db.rollback()
        logger.exception("operador.acoes_remarcar.previa_erro call=%s erro=%s", call.id, e)
        return None, "não consegui montar o plano da remarcação"
    return plano, None


# A mesma linha do ledger que o engine grava ao criar a regua (regua_resgate.
# ACAO_REGUA_CRIADA): o detalhe carrega `pausa_automatica`. Constante repetida
# com o mesmo valor pra nao acoplar o boot dos dois modulos.
ACAO_REGUA_CRIADA = "operador.regua.criada"


def _pausa_automatica_da_regua(db: Session, call: Call) -> bool:
    """A pausa dos envios veio do fluxo A (reagendamento automatico)?

    Mesma derivacao do engine da regua: le a linha ACAO_REGUA_CRIADA do ledger
    (o detalhe carrega `pausa_automatica`). Sem linha, sem certeza: devolve
    False e a pausa fica em pe. Conservador de proposito: religar uma pausa
    que pode ser panico do gestor seria decidir por ele.
    """
    if call.envios_pausados_em is None:
        return False
    try:
        tem_regua = db.scalar(
            select(TentativaRemarcacao.id).where(
                TentativaRemarcacao.call_id == call.id,
                TentativaRemarcacao.tipo_degrau.is_not(None),
            ).limit(1)
        )
    except Exception as e:
        logger.exception("operador.acoes_remarcar.pausa_auto_erro call=%s erro=%s", call.id, e)
        return False
    if tem_regua is None:
        return False
    try:
        from app.models.log_operacao import LogOperacao

        linha = db.scalar(
            select(LogOperacao)
            .where(
                LogOperacao.acao == ACAO_REGUA_CRIADA,
                LogOperacao.alvo == str(call.id),
            )
            .order_by(LogOperacao.ts.desc())
            .limit(1)
        )
    except Exception as e:
        logger.warning("operador.acoes_remarcar.pausa_auto_ledger_erro call=%s erro=%s", call.id, e)
        return False
    detalhe = linha.detalhe if linha is not None and isinstance(linha.detalhe, dict) else {}
    return bool(detalhe.get("pausa_automatica"))


def _corpo_ficha(
    call: Call, nome: str, data_nova: datetime, plano: dict, pausa_automatica: bool,
    *, codigo_trocado: str = "",
) -> str:
    """Miolo da ficha, escrito por CODIGO (trava 2). O resumo e o dos avisos
    vem do plano da previa: e o mesmo texto que a tela mostraria.

    `codigo_trocado` so vem preenchido quando esta ficha SUBSTITUI outra que
    estava viva pra esta call (o gestor mudou a data antes de confirmar).
    Dizer o codigo morto em cima e o que impede ele de responder o codigo
    antigo por memoria muscular e ficar sem entender por que nao executou.
    """
    linhas = [
        f"Remarcar CALL · {nome} · de {_quando(call.data_hora)} para {_quando(data_nova)}",
    ]
    if codigo_trocado:
        linhas.append(
            f"Isso substitui a ficha {codigo_trocado} (data antiga), que eu cancelei: "
            "só esta vale agora."
        )
    linhas.append(str(plano.get("resumo") or "").strip())
    for aviso in plano.get("avisos") or []:
        mensagem = str((aviso or {}).get("mensagem") or "").strip()
        if mensagem:
            linhas.append(f"ATENÇÃO: {mensagem}")
    linhas.append(
        "Só a data e a hora mudam por aqui: funil, lead, macros e link continuam na tela."
    )
    fecho = "Confirmar aplica exatamente esse plano"
    if pausa_automatica and call.envios_pausados_em is not None:
        fecho += " e religa os envios da call"
    linhas.append(fecho + ".")
    return "\n".join(l for l in linhas if l)


# ---------------------------------------------------------------------------
# Ficha viva desta call: reusar sim, mas so com os MESMOS parametros
# ---------------------------------------------------------------------------


def _fichas_vivas_da_call(db: Session, call: Call) -> list[AcaoPendente]:
    """Fichas de remarcacao ainda pendentes pra ESTA call (normalmente 0 ou 1)."""
    return [
        pendente for pendente in portao.listar_pendentes(db)
        if pendente.verbo == VERBO_REMARCAR_CALL and (pendente.alvo_id or "") == str(call.id)
    ]


def _mesmos_parametros(pendente: AcaoPendente, data_nova: datetime) -> bool:
    """A ficha viva foi aberta com a MESMA data/hora que ele acabou de pedir?

    Comparado como INSTANTE (datetime aware), nunca como string: o mesmo
    horario pode chegar escrito com fuso diferente ou com microssegundos, e ai
    duas strings diferentes significam a mesma coisa.

    Payload sem data legivel conta como parametro DIFERENTE de proposito: sem
    saber o que a ficha antiga vale, reusar seria confirmar no escuro.
    """
    payload = pendente.payload if isinstance(pendente.payload, dict) else {}
    anterior = _data_nova_do_payload(payload)
    return anterior is not None and anterior == data_nova


def _matar_ficha_antiga(db: Session, pendente: AcaoPendente) -> bool:
    """Cancela a ficha viva que ficou com a data velha. True = morreu mesmo.

    False obriga o caller a NAO abrir a ficha nova: duas fichas vivas pra
    mesma call sao dois codigos validos apontando pra datas diferentes, e o
    `confirmo` e burro por decisao de projeto (nao vai adivinhar qual das duas
    o gestor quis).
    """
    try:
        resposta = portao.cancelar(db, pendente.codigo)
    except Exception as e:
        logger.exception(
            "operador.acoes_remarcar.cancelar_antiga_erro codigo=%s erro=%s",
            pendente.codigo, e,
        )
        return False
    if resposta.motivo != "ok":
        # Recusa NAO significa ficha viva: ela pode ter expirado no intervalo
        # de milissegundos entre listar e cancelar. O que importa e o estado
        # final, entao pergunta pro banco em vez de assumir o pior.
        try:
            ja_morreu = pendente.estado != "pendente"
        except Exception:
            ja_morreu = False
        if not ja_morreu:
            logger.error(
                "operador.acoes_remarcar.cancelar_antiga_recusada codigo=%s motivo=%s",
                pendente.codigo, resposta.motivo,
            )
            return False
    logger.info(
        "operador.acoes_remarcar.ficha_trocada codigo_morto=%s alvo=%s",
        pendente.codigo, pendente.alvo_id,
    )
    return True


# ---------------------------------------------------------------------------
# Abrir a ficha (chamada pelo porteiro)
# ---------------------------------------------------------------------------


def abrir_ficha_remarcar(
    db: Session, call: Call, nome_lead: str, data_nova: datetime,
) -> str:
    """Monta a previa e abre a ficha. Devolve SEMPRE um texto pronto pro
    gestor (ficha ou recusa). Nunca levanta."""
    try:
        return _abrir_ficha_remarcar(db, call, nome_lead, data_nova)
    except Exception as e:
        db.rollback()
        logger.exception(
            "operador.acoes_remarcar.abrir_erro call=%s erro=%s", call.id, e,
        )
        return (
            "Não consegui montar a ficha da remarcação, e não executei nada. "
            "Se for urgente, remarca na tela."
        )


def _abrir_ficha_remarcar(
    db: Session, call: Call, nome_lead: str, data_nova: datetime,
) -> str:
    nome = (nome_lead or "").strip() or "lead sem nome"

    if VERBO_REMARCAR_CALL not in portao.REGISTRY:
        logger.error(
            "operador.acoes_remarcar.verbo_ausente registrados=%s",
            sorted(portao.REGISTRY),
        )
        return (
            f"Anotei que você quer remarcar a call de {nome}, mas a ação de "
            "remarcar não está disponível por aqui agora. Faz na tela."
        )

    # Ficha viva desta call: reusa SO se os parametros forem os mesmos.
    try:
        vivas = _fichas_vivas_da_call(db, call)
    except Exception as e:
        logger.exception("operador.acoes_remarcar.ficha_viva_erro erro=%s", e)
        vivas = []

    for pendente in vivas:
        if _mesmos_parametros(pendente, data_nova):
            # Repetir a MESMA frase nao pode gerar codigo novo a cada vez (era
            # o proposito original desta reutilizacao): duas fichas vivas pro
            # mesmo alvo transformariam o `confirmo` em loteria.
            return portao.texto_ficha_reexibida(pendente)

    # A PREVIA VEM ANTES DE MATAR A FICHA ANTIGA (conserto de 11/08/2026).
    # Ate aqui a ordem era: mata a antiga, depois monta a previa. Uma previa
    # recusada ou um bloqueio pra data nova (as duas coisas mais provaveis que
    # existem neste caminho: horario que nao cabe na cadencia, call em estado
    # nao elegivel) deixavam o gestor SEM ficha nenhuma, tendo perdido a que
    # ja estava valida na tela dele. Agora a antiga so morre depois que a nova
    # esta garantida: daqui pra baixo so falta o INSERT da ficha.
    plano, motivo = _previa(db, call, data_nova)
    if motivo:
        return f"Não dá pra remarcar por aqui: {motivo} Faz na tela."
    bloqueios = plano.get("bloqueios") or []
    if bloqueios:
        return "Não dá pra remarcar por aqui: " + " ".join(bloqueios) + " Faz na tela."

    pausa_automatica = _pausa_automatica_da_regua(db, call)

    codigo_trocado = ""
    for pendente in vivas:
        if not _matar_ficha_antiga(db, pendente):
            return (
                f"Já tem a ficha {pendente.codigo} aberta pra remarcar a call de {nome}, "
                "com OUTRA data, e eu não consegui cancelar ela agora. Não abri ficha "
                f"nova e não executei nada.\nResponda `cancela {pendente.codigo}` e me "
                "peça a remarcação de novo."
            )
        codigo_trocado = pendente.codigo

    corpo = _corpo_ficha(
        call, nome, data_nova, plano, pausa_automatica, codigo_trocado=codigo_trocado,
    )
    payload = {
        "call_id": str(call.id),
        "nome_lead": nome,
        "data_hora_nova": data_nova.isoformat(),
        "plano_token": str(plano.get("plano_token") or ""),
        "avisos": [str((a or {}).get("codigo") or "") for a in (plano.get("avisos") or [])],
        "estado_call": call.estado,
        "pausa_automatica": pausa_automatica,
    }
    try:
        ficha = portao.abrir_acao(
            db, VERBO_REMARCAR_CALL, payload=payload, alvo_id=str(call.id), corpo_ficha=corpo,
        )
    except portao.PortaoRecusou as e:
        # Recusa com motivo (teto de fichas): devolve a frase do portao, que
        # diz o motivo e ensina a sair dele, no lugar do "nao consegui abrir a
        # ficha agora" mudo do except la de baixo. Se a antiga ja tinha morrido,
        # ele precisa saber disso tambem: senao fica esperando um codigo que
        # nao existe mais.
        logger.warning(
            "operador.acoes_remarcar.recusa_portao call=%s motivo=%s", call.id, e.motivo,
        )
        aviso = (
            f"Cancelei a ficha {codigo_trocado} (data antiga) antes disso, então ela "
            "também não vale mais.\n" if codigo_trocado else ""
        )
        return aviso + e.texto
    logger.info(
        "operador.acoes_remarcar.ficha_aberta codigo=%s call=%s data_nova=%s trocou=%s",
        ficha.codigo, call.id, data_nova.isoformat(), codigo_trocado or "-",
    )
    return ficha.texto


# ---------------------------------------------------------------------------
# Contrato Verbo: montar_ficha / revalidar / executar
# ---------------------------------------------------------------------------


def _ficha_remarcar(db: Session, payload: dict[str, Any]) -> str:
    """Rede de seguranca do contrato Verbo (o caminho normal passa o corpo
    pronto em `corpo_ficha`, montado junto com o token da previa)."""
    call = _buscar_call(db, payload)
    if call is None:
        raise ValueError(
            f"call_id invalido ou call inexistente: {(payload or {}).get('call_id')!r}"
        )
    data_nova = _data_nova_do_payload(payload)
    if data_nova is None:
        raise ValueError("remarcar_call exige payload['data_hora_nova'] em ISO com fuso")
    plano, motivo = _previa(db, call, data_nova)
    if motivo:
        raise ValueError(f"nao da pra remarcar: {motivo}")
    if plano.get("bloqueios"):
        raise ValueError("nao da pra remarcar: " + " ".join(plano["bloqueios"]))
    return _corpo_ficha(
        call, str((payload or {}).get("nome_lead") or "lead sem nome"),
        data_nova, plano, bool((payload or {}).get("pausa_automatica")),
    )


def _revalidar(db: Session, acao: AcaoPendente) -> str | None:
    """Trava 7: remonta a previa com os MESMOS parametros e compara o token."""
    payload = acao.payload if isinstance(acao.payload, dict) else {}

    call = _buscar_call(db, payload)
    if call is None:
        return "não achei mais essa call no banco"
    if call.estado in ESTADOS_TERMINAIS_NAO_DISPARA:
        return f"essa call está {_rotulo(call.estado)} agora, não tem mais o que remarcar"
    snapshot = str(payload.get("estado_call") or "") or None
    if snapshot and snapshot != call.estado:
        return (
            f"o estado da call mudou depois que eu abri a ficha "
            f"(era {_rotulo(snapshot)}, agora está {_rotulo(call.estado)})"
        )

    data_nova = _data_nova_do_payload(payload)
    if data_nova is None:
        return "a ficha ficou sem a data nova, então não tenho o que aplicar"

    plano, motivo = _previa(db, call, data_nova)
    if motivo:
        return motivo
    if plano.get("bloqueios"):
        return " ".join(plano["bloqueios"])
    if str(plano.get("plano_token") or "") != str(payload.get("plano_token") or ""):
        return (
            "a programação dessa call mudou depois da ficha (uma mensagem saiu "
            "ou alguém editou). Pede de novo que eu recalculo"
        )
    return None


def _texto_aplicado(aplicado: dict[str, Any]) -> str:
    """`{"reprogramadas": 3, ...}` vira "3 reprogramadas" em portugues."""
    rotulos = (
        ("reprogramadas", "reprogramadas"),
        ("novas", "novas"),
        ("canceladas", "canceladas"),
        ("registros_manuais", "registros manuais"),
    )
    partes = [
        f"{int(aplicado.get(chave) or 0)} {rotulo}"
        for chave, rotulo in rotulos
        if aplicado.get(chave)
    ]
    return ", ".join(partes) if partes else "nenhuma mensagem precisou mudar"


def _executar(db: Session, acao: AcaoPendente) -> Execucao:
    """Aplica a edicao pelo MESMO endpoint da tela e faz o pos-sucesso da regua."""
    payload = acao.payload if isinstance(acao.payload, dict) else {}
    call = _buscar_call(db, payload)
    if call is None:
        return Execucao(ok=False, resumo="Não achei essa call no banco. Não mudei nada.")

    lead = db.get(Lead, call.lead_id) if call.lead_id else None
    nome = (
        str(payload.get("nome_lead") or "").strip()
        or ((lead.nome if lead else "") or "").strip()
        or "lead sem nome"
    )
    data_nova = _data_nova_do_payload(payload)
    if data_nova is None:
        return Execucao(ok=False, resumo="Fiquei sem a data nova da ficha. Não mudei nada.")
    quando_nova = _quando(data_nova)

    from fastapi import HTTPException

    from app.routers.calls import editar_call as endpoint_editar
    from app.schemas.call import CallEditAplicar

    try:
        payload_api = CallEditAplicar(
            data_hora=data_nova,
            plano_token=str(payload.get("plano_token") or ""),
            avisos_confirmados=[str(c) for c in (payload.get("avisos") or []) if c],
            origem="operador",
            motivo="remarcada pelo operador (ficha confirmada no WhatsApp)",
        )
    except Exception as e:
        # Schema sem a origem 'operador' = deploy fora de ordem (migration 029
        # e models precisam entrar ANTES). Nao executa nada.
        db.rollback()
        logger.exception("operador.acoes_remarcar.payload_api_erro call=%s erro=%s", call.id, e)
        _registrar(call.id, "erro", {"passo": "payload_api", "erro": type(e).__name__})
        return Execucao(
            ok=False,
            resumo="Não consegui montar o pedido de edição. Nada foi alterado: remarca na tela.",
        )

    try:
        resultado = endpoint_editar(call.id, payload_api, db)
    except HTTPException as e:
        db.rollback()
        detalhe = str(getattr(e, "detail", "") or "").strip() or "o sistema recusou"
        logger.warning(
            "operador.acoes_remarcar.recusada call=%s detalhe=%s", call.id, detalhe,
        )
        _registrar(call.id, "erro", {"passo": "editar_call", "detalhe": detalhe[:300]})
        return Execucao(ok=False, resumo=f"Não remarquei: {detalhe}")
    except Exception as e:
        db.rollback()
        logger.exception("operador.acoes_remarcar.erro call=%s erro=%s", call.id, e)
        _registrar(call.id, "erro", {"passo": "editar_call", "erro": type(e).__name__})
        return Execucao(
            ok=False,
            resumo=(
                "Tentei remarcar e deu erro no meio. Não vou repetir sozinho: "
                "confere na tela antes de pedir de novo."
            ),
        )

    aplicado = resultado.get("aplicado") if isinstance(resultado, dict) else {}
    aplicado = aplicado if isinstance(aplicado, dict) else {}

    # ── pos-sucesso: religar envios + matar a regua antiga (mesma sessao) ──
    religou = False
    degraus_cancelados = 0
    fichas_mortas = 0
    try:
        call_fresca = db.get(Call, _uuid(payload.get("call_id")))
        if (
            call_fresca is not None
            and bool(payload.get("pausa_automatica"))
            and call_fresca.envios_pausados_em is not None
        ):
            call_fresca.envios_pausados_em = None
            religou = True
        if call_fresca is not None:
            degraus = list(db.scalars(
                select(TentativaRemarcacao).where(
                    TentativaRemarcacao.call_id == call_fresca.id,
                    TentativaRemarcacao.tipo_degrau.is_not(None),
                    TentativaRemarcacao.estado.in_(ESTADOS_DEGRAU_VIVOS),
                )
            ))
            for degrau in degraus:
                degrau.estado = "cancelada"
                degrau.erro_ultimo_envio = "call remarcada"
            degraus_cancelados = len(degraus)
        for pendente in portao.listar_pendentes(db):
            if pendente.verbo != VERBO_ENVIAR_DEGRAU:
                continue
            p = pendente.payload if isinstance(pendente.payload, dict) else {}
            if str(p.get("call_id") or "") == str(payload.get("call_id") or ""):
                portao.cancelar(db, pendente.codigo)
                fichas_mortas += 1
        db.commit()
    except Exception as e:
        db.rollback()
        logger.exception(
            "operador.acoes_remarcar.pos_edicao_erro call=%s erro=%s",
            payload.get("call_id"), e,
        )
        _registrar(
            payload.get("call_id"), "erro",
            {"passo": "pos_edicao", "erro": type(e).__name__, "aplicado": aplicado},
        )
        # A remarcacao JA foi aplicada e commitada pelo endpoint: mentir aqui
        # seria pior. O gestor precisa saber que a limpeza ficou pra tela.
        return Execucao(
            ok=True,
            resumo=(
                f"A call de {nome} foi remarcada pra {quando_nova}, mas não consegui "
                "religar os envios nem cancelar os degraus antigos da régua: confere na tela."
            ),
            dados={"call_id": str(payload.get("call_id")), "pos_edicao": "falhou"},
        )

    logger.info(
        "operador.acoes_remarcar.ok call=%s data_nova=%s religou=%s degraus=%d fichas=%d",
        payload.get("call_id"), data_nova.isoformat(), religou,
        degraus_cancelados, fichas_mortas,
    )
    _registrar(
        payload.get("call_id"), "ok",
        {
            "data_nova": data_nova.isoformat(), "aplicado": aplicado,
            "religou_envios": religou, "degraus_cancelados": degraus_cancelados,
            "fichas_degrau_mortas": fichas_mortas,
        },
    )

    resumo = (
        f"Feito. A call de {nome} agora é {quando_nova}. "
        f"A cadência foi reprogramada ({_texto_aplicado(aplicado)})"
    )
    if religou:
        resumo += " e os envios estão religados"
    resumo += "."
    if degraus_cancelados:
        resumo += f"\nDegraus antigos da régua: cancelados ({degraus_cancelados})."
    return Execucao(
        ok=True,
        resumo=resumo,
        dados={
            "call_id": str(payload.get("call_id")),
            "aplicado": aplicado,
            "religou_envios": religou,
            "degraus_cancelados": degraus_cancelados,
        },
    )


# ---------------------------------------------------------------------------
# Registro no REGISTRY do portao (acontece no import deste modulo)
# ---------------------------------------------------------------------------

registrar_verbo(Verbo(
    nome=VERBO_REMARCAR_CALL,
    alvo_tipo="call",
    montar_ficha=_ficha_remarcar,
    revalidar=_revalidar,
    executar=_executar,
    # 15 minutos: nao dispara mensagem pro lead (so reprograma a cadencia), mas
    # exige o nome junto porque mexe na agenda de um lead em fechamento.
    validade_min=VALIDADE_FICHA_MIN,
    exige_nome_do_lead=True,
    descricao="remarcar a call (data e hora)",
))
