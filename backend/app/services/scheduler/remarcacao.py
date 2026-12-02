"""Detector de no-show + criador de cadência de remarcação (Fatia 6b.3.b).

O que faz:
    1) Encontra calls que ja passaram (data_hora < inicio de hoje em BR) e que
       ainda estao em estado pre-call (cadastrada/em_cadencia/confirmada).
       Essas viraram `no_show` na pratica — gestor nao clicou no botao verde
       "Lead entrou na call".

    2) Pra cada uma:
       - Muda call.estado = 'no_show'
       - Le macros ativas do funil 'remarcacao' (ordenadas por posicao)
       - Cria UMA tentativa_remarcacao por macro, com previsto_para:
           * D1 (numero_tentativa=1)  -> hoje 09h BR (ou agora+1min se 09h ja passou)
           * D2 (numero_tentativa=2)  -> amanha 09h BR
           * D3 ..                    -> +N dias, sempre 09h BR
       - Cria alerta_humano(tipo='no_show_marcado')
       - Notifica via WhatsApp pro gestor

    3) Idempotente. Se a call ja tem tentativas (qualquer estado), skip.
       Esse e o trinco — rodar o job N vezes no mesmo dia nao multiplica nada.

═══════════════════════════════════════════════════════════════════════════
O VEREDITO PASSOU A SER OBRIGATORIO (decisao do gestor, 06/08/2026)
═══════════════════════════════════════════════════════════════════════════

O problema que isso conserta, em portugues: o cron das 08h55 nao sabe se a
call aconteceu. Ele so sabe que o gestor nao clicou no botao verde. Ate hoje
ele tratava "sem clique" como "furou" e ligava a regua de 6 cobrancas
("tentei te encontrar na nossa call e nao consegui"). Se o lead COMPARECEU e
o clique so nao veio, quem acabou de comprar recebia cobranca de remarcacao.
Erro caro, e do tipo que nao da pra desfazer no WhatsApp.

Com o veredito obrigatorio LIGADO (`OPERADOR_VEREDITO_OBRIGATORIO=true`, ou,
na ausencia dessa env, `OPERADOR_ATIVO=true`, ver `veredito_obrigatorio()`),
o cron:
    - continua marcando `call.estado = 'no_show'` (a METRICA nao muda: quem
      olha o funil ve o mesmo numero de no-show de sempre);
    - continua matando a cadencia PRE-call (macro obsoleta nao pode sair);
    - **NAO cria nenhuma tentativa_remarcacao**, ou seja, NADA sai pro lead;
    - cria o mesmo alerta_humano('no_show_marcado'), agora com
      `payload['aguardando_veredito'] = True`;
    - manda a ficha do veredito pro chip B (operador). Confirmada a ficha, aí
      sim a regua liga, pelo caminho manual que ja existia
      (`marcar_no_show_manual`).

O preco aceito: um lead que furou de verdade espera o gestor responder. O
ganho: nunca mais cobrar quem compareceu.

`OPERADOR_VEREDITO_OBRIGATORIO=false` volta ao comportamento antigo byte a
byte, sem deploy. Com o operador desligado (`OPERADOR_ATIVO=false`, que e como
ele nasce) e a env do veredito nao escrita, o comportamento antigo tambem e o
que vale: exigir veredito num canal que ainda nao existe so deixaria o lead que
furou sem recuperacao nenhuma. O caminho MANUAL (botao "Nao compareceu" na UI,
e a propria ficha confirmada) NUNCA e afetado por nenhuma das duas envs: quando
o humano deu o veredito, a cadencia nasce na hora.

O QUE ISSO OBRIGOU A CONSERTAR EM `routers/calls.py` (feito em 06/08):
`PATCH /calls/{id}/marcar-nao-compareceu` retornava cedo quando a call ja
estava em `no_show`, por assumir "no_show implica tentativas criadas". Isso
deixou de ser verdade no dia em que este arquivo passou a criar no_show COM
ZERO tentativa. Sem o conserto, o botao "Nao compareceu" da tela virava um
no-op silencioso (HTTP 200, nada acontecia) e a call ficava PARA SEMPRE sem as
6 mensagens de recuperacao. O endpoint agora testa "no_show E ja tem tentativa"
e aceita `no_show` na lista de estados marcaveis; `marcar_no_show_manual` ja
era idempotente por conta propria (ele checa `tentativa_remarcacao`, nao o
estado). Se alguem reverter aquele endpoint, a regua morre de novo aqui.

DEPENDENCIA: a ficha usa o verbo `marcar_no_show` do registry do operador
(`services/operador/portao.REGISTRY`), registrado por `operador/acoes.py` no
import que `operador/__init__.py` faz no boot. Se o registry estiver vazio (o
import de acoes falhou e o log gritou), o operador recebe a pergunta em texto,
sem codigo e sem poder de executar, e o alerta segue pelo canal de sempre.
Nada quebra na ausencia dele.

REGUA DE RESGATE (07/08/2026, flag `NOUS_REGUA_RESGATE` + operador ativo):
quando ligada, o veredito confirmado deixa de criar a D1-D6 automatica e passa
a criar os 5 degraus da regua nova (`services/regua_resgate.py`), onde CADA
mensagem vira ficha aprovada pelo gestor antes de sair. O desvio mora em
`_processar_call` (o unico criador de cadencia), entao o caminho manual e o
cron desviam juntos. Flag ausente/false = comportamento byte a byte de antes.

Roda 1x por dia ~08h55 BR (cron job em main.py). Endpoint dev permite disparar
manual: POST /api/dev/remarcacao/detectar-no-shows.

Defensiva. NUNCA levanta excecao — erros viram log + dataclass. Falhas de
WhatsApp NAO interrompem o processamento (alerta fica nao-notificado, vai
pelo retry futuro).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.alerta_humano import AlertaHumano
from app.models.call import Call
from app.models.lead import Lead
from app.models.macro_catalogo import MacroCatalogo
from app.models.tentativa_remarcacao import TentativaRemarcacao
from app.services import texto_humano
from app.services.agente.notificacao import marcar_avisado_por_outro_canal, notificar_alerta


logger = logging.getLogger("nous.scheduler.remarcacao")


BR = ZoneInfo("America/Sao_Paulo")
HORA_TENTATIVA_BR = 9  # 09h Brasilia (definido pelo gestor)

# Nome do verbo (registry do operador) que liga a regua de remarcacao depois do
# `confirmo CODIGO`. Implementado pela tarefa irma; ausente, o cron cai no
# aviso em texto puro (ver `_pedir_veredito_ao_operador`).
VERBO_VEREDITO_NO_SHOW = "marcar_no_show"

# Validade da ficha do veredito, em minutos. O verbo `marcar_no_show` nasce com
# 5 minutos, e 5 minutos estao CERTOS pra ficha que o gestor acabou de pedir:
# ele esta com o celular na mao, esperando a resposta. Esta ficha ele nao pediu.
# Ela chega as 08h55, numa hora que ele nao escolheu, e com 5 minutos morre
# antes de ser lida: ele responde `confirmo XXXX fulano` as 09h20 e ouve que a
# ficha venceu, a regua de recuperacao nao liga, e a call fica em no_show muda.
# O relogio curto nunca foi a trava de seguranca aqui. A trava e o
# `exige_nome_do_lead=True` (digitar o nome quebra o automatismo do dedo) mais a
# revalidacao no `confirmo`, que recusa sozinha se a regua tiver comecado a
# rodar no meio do caminho. Mesmo raciocinio que deu 15 min ao
# `aprovar_resposta_lead` (`operador/acoes.py`).
# Efeito colateral aceito: ficha viva por mais tempo ocupa vaga no teto de 5
# fichas abertas do portao. Num dia de muitos furos, a ficha excedente cai na
# pergunta em texto puro (o `except` de `_pedir_veredito_ao_operador`), que o
# cerebro porteiro entende e que ja era o caminho previsto.
# 60 e um compromisso deliberado: a trava 6 do catalogo pede 5min pra ficha
# que dispara mensagem, mas esta e a pergunta da manha (o gestor pode
# demorar); a execucao revalida o mundo antes de agir, o que cobre a janela.
VALIDADE_FICHA_VEREDITO_MIN = 60

# Estados em que a call AINDA NAO foi resolvida — viraram no_show se a
# data_hora ja passou. Estados terminais (call_realizada, no_show, cancelada)
# NAO entram. `grupo_criando` tambem nao — call ainda esta sendo preparada.
ESTADOS_PRE_CALL = (
    "cadastrada",
    "grupo_criado",
    "em_cadencia",
    "confirmada",
    "ambigua",
    "sem_resposta",
)


@dataclass
class ResultadoRemarcacao:
    detectadas: int = 0
    convertidas_no_show: int = 0
    tentativas_criadas: int = 0
    ja_processadas: int = 0  # call ja tinha tentativas — skip idempotente
    erros: int = 0
    sem_macros_ativas: int = 0  # nao havia macro do funil remarcacao ativa
    # Calls que viraram no_show SEM cadencia, esperando o veredito do gestor
    # (comportamento novo de 06/08). `avisos_operador` = quantas delas o chip B
    # conseguiu entregar (ficha ou pergunta); o resto caiu no alerta de sempre.
    aguardando_veredito: int = 0
    avisos_operador: int = 0
    # Degraus criados pela REGUA DE RESGATE (flag NOUS_REGUA_RESGATE, 07/08):
    # quando ela assume a call furada, `tentativas_criadas` fica 0 e este
    # contador diz quantos degraus nasceram no lugar da D1-D6.
    degraus_resgate: int = 0
    detalhes: list[str] = field(default_factory=list)


def _agora_utc() -> datetime:
    return datetime.now(timezone.utc)


def _truthy(valor: str | None) -> bool:
    return (valor or "").strip().lower() in {"1", "true", "yes", "on", "sim"}


def veredito_obrigatorio() -> bool:
    """True = o cron NAO cobra o lead sem veredito humano. Duas fontes, nesta ordem:

    1. `OPERADOR_VEREDITO_OBRIGATORIO` escrita manda, nos dois sentidos
       (`false` volta ao comportamento antigo byte a byte, sem deploy).
    2. Env ausente ou vazia: a decisao segue o `OPERADOR_ATIVO`, ou seja, so
       exige veredito quando EXISTE canal pra pedir e receber esse veredito.

    O item 2 e o trinco, e ele existe por um motivo concreto: os dois
    interruptores desta feature nasciam em direcoes opostas. `OPERADOR_ATIVO`
    nasce FALSE (o operador so fala quando o gestor ligar) e esta funcao
    devolvia True por omissao. Combinados, o cron das 08h55 marcava `no_show`,
    matava a cadencia pre-call, criava ZERO tentativa e ia pedir o veredito por
    um canal que ainda nao existe (`_pedir_veredito_ao_operador` devolve False
    na primeira linha com o operador desligado). Toda call que furasse perdia as
    6 mensagens de recuperacao ate alguem abrir a tela e clicar "Nao compareceu"
    uma a uma. Regressao de feature viva, e do tipo que custa dinheiro: lead que
    furou e nao e recuperado. Amarradas assim, ligar o operador liga a protecao
    junto, e o deploy deixa de depender de alguem lembrar de editar duas envs no
    mesmo minuto.

    Operador ausente ou quebrado no import conta como canal inexistente, entao o
    lado seguro passa a ser o comportamento antigo, que ao menos recupera o lead
    sozinho. Import preguicoso, como o resto do arquivo faz: o cron diario nunca
    morre por causa do modulo novo.
    """
    raw = os.getenv("OPERADOR_VEREDITO_OBRIGATORIO")
    if raw is not None and raw.strip():
        return _truthy(raw)

    try:
        from app.services.operador import core as operador_core
    except Exception as e:
        logger.warning(
            "remarcacao.veredito_obrigatorio.operador_indisponivel erro=%s "
            "(sem canal pro veredito, a cadencia de remarcacao segue automatica)", e,
        )
        return False
    return operador_core.operador_ativo()


def _quando_br(dt: datetime | None) -> str:
    """`ontem 14h00`, `hoje 09h30` ou `05/08 17h30`: o jeito que ele le no celular.

    A implementacao mora em `services/texto_humano.py` desde 12/08/2026, junto
    com o resto da traducao de maquina pra gente: as duas portas que escrevem
    no WhatsApp dele (o chip B do operador e a cascata de alerta) tem que dizer
    a mesma hora do mesmo jeito, senao a mesma call aparece com dois rostos.
    """
    return texto_humano.quando_br(dt)


def _inicio_de_hoje_br() -> datetime:
    """00h00 de hoje em horario de Brasilia (com tz)."""
    hoje_br = datetime.now(BR).date()
    return datetime.combine(hoje_br, time(0, 0), tzinfo=BR)


# Janela em que a D1 "quente" (agora+1min) pode sair. Fora dela (no_show
# marcado as 23h, por exemplo) a D1 vai pras 09h do dia seguinte e as demais
# andam junto, mantendo 1 cobranca por dia (QA 05/11/2026).
JANELA_D1_QUENTE_BR = (time(8, 0), time(21, 0))


def _previsto_para(numero_tentativa: int, agora: datetime) -> datetime:
    """Calcula horario de envio da N-esima tentativa.

    D1 (n=1). 09h BR de HOJE. Se 09h ja passou, agora+1min (dispatcher pega ja),
              desde que dentro da janela 08h a 21h BR; fora dela, 09h de amanha.
    D2..DN  : 09h BR do dia da D1 + (n-1) dias.
    """
    hoje_br_09h = datetime.combine(
        datetime.now(BR).date(), time(HORA_TENTATIVA_BR, 0), tzinfo=BR,
    )
    d1 = hoje_br_09h
    if d1 < agora:
        candidato = agora + timedelta(minutes=1)
        local = candidato.astimezone(BR)
        if JANELA_D1_QUENTE_BR[0] <= local.time() <= JANELA_D1_QUENTE_BR[1]:
            d1 = candidato
        else:
            d1 = hoje_br_09h + timedelta(days=1)
    if numero_tentativa == 1:
        alvo = d1
    else:
        dia_base = d1.astimezone(BR).date()
        alvo = datetime.combine(dia_base, time(HORA_TENTATIVA_BR, 0), tzinfo=BR) + timedelta(
            days=numero_tentativa - 1,
        )
    # Converte pra UTC pra gravar no banco (TIMESTAMP WITH TIME ZONE armazena utc internamente)
    return alvo.astimezone(timezone.utc)


def cancelar_tentativas_por_call_nova(db: Session, lead_id, call_nova_id) -> int:
    """Lead ganhou call nova: encerra a cobranca D1-D6 pendente/pausada das
    outras calls dele em no_show (QA 05/11/2026). Antes nada tocava a regua
    antiga e o lead remarcado recebia "estou tentando te ligar" e "vou
    encerrar teu atendimento" com a call nova marcada. Cancela, nao apaga.
    Degrau da regua de resgate (tipo_degrau) fica fora: tem dono proprio.
    NAO commita; quem chama decide.
    """
    alvo = list(db.scalars(
        select(TentativaRemarcacao)
        .join(Call, Call.id == TentativaRemarcacao.call_id)
        .where(
            Call.lead_id == lead_id,
            Call.id != call_nova_id,
            Call.estado == "no_show",
            TentativaRemarcacao.estado.in_(("pendente", "pausada")),
            TentativaRemarcacao.tipo_degrau.is_(None),
        )
    ).all())
    for t in alvo:
        t.estado = "cancelada"
        t.erro_ultimo_envio = f"lead remarcado: call nova {call_nova_id}"
    if alvo:
        logger.info(
            "remarcacao.canceladas_por_call_nova lead=%s call_nova=%s qtd=%d",
            lead_id, call_nova_id, len(alvo),
        )
    return len(alvo)


def detectar_no_shows(db: Session | None = None) -> ResultadoRemarcacao:
    """Roda 1x por dia. Detecta no_shows e cria cadencia de remarcacao."""
    own_db = db is None
    if own_db:
        db = SessionLocal()

    resultado = ResultadoRemarcacao()

    try:
        inicio_hoje = _inicio_de_hoje_br()
        agora = _agora_utc()

        # Pega macros ativas do funil remarcacao UMA vez (vale pra todas as calls)
        macros = list(
            db.scalars(
                select(MacroCatalogo)
                .where(
                    MacroCatalogo.funil == "remarcacao",
                    MacroCatalogo.ativo.is_(True),
                )
                .order_by(MacroCatalogo.posicao.asc())
            )
        )
        if not macros:
            logger.warning("remarcacao.sem_macros_ativas — nada a fazer")
            resultado.detalhes.append("nenhuma macro ativa no funil remarcacao")
            return resultado

        if len(macros) > 10:
            # Tabela tentativa_remarcacao tem CHECK numero BETWEEN 1 AND 10
            logger.error(
                "remarcacao.muitas_macros %d ativas — usando apenas as 10 primeiras",
                len(macros),
            )
            macros = macros[:10]

        # Calls candidatas: data_hora < inicio de hoje E ainda em estado pre-call
        candidatas = list(
            db.scalars(
                select(Call).where(
                    Call.data_hora < inicio_hoje,
                    Call.estado.in_(ESTADOS_PRE_CALL),
                )
            )
        )
        resultado.detectadas = len(candidatas)
        logger.info(
            "remarcacao.detectadas=%d limite_data=%s",
            len(candidatas), inicio_hoje.isoformat(),
        )

        # A decisao e lida UMA vez por execucao: ninguem quer metade das calls
        # do dia com cadencia e a outra metade sem, porque a env mudou no meio.
        criar_tentativas = not veredito_obrigatorio()
        if not criar_tentativas:
            logger.info(
                "remarcacao.veredito_obrigatorio=on: no_show marcado so pra metrica, "
                "nenhuma cobranca sai pro lead sem o veredito do gestor",
            )

        for call in candidatas:
            try:
                _processar_call(
                    db, call, macros, agora, resultado,
                    criar_tentativas=criar_tentativas,
                )
            except Exception as e:  # defesa por-call — uma falha nao mata as outras
                resultado.erros += 1
                logger.exception(
                    "remarcacao.erro_processar_call call=%s erro=%s",
                    call.id, e,
                )
                try:
                    db.rollback()
                except Exception:
                    pass

        logger.info(
            "remarcacao.fim detectadas=%d converted=%d tentativas=%d ja_proc=%d "
            "erros=%d aguardando_veredito=%d avisos_operador=%d",
            resultado.detectadas, resultado.convertidas_no_show,
            resultado.tentativas_criadas, resultado.ja_processadas,
            resultado.erros, resultado.aguardando_veredito,
            resultado.avisos_operador,
        )
        return resultado

    except Exception as e:
        logger.exception("remarcacao.erro_top_level erro=%s", e)
        resultado.erros += 1
        resultado.detalhes.append(f"erro top-level: {type(e).__name__}: {e}")
        try:
            db.rollback()
        except Exception:
            pass
        return resultado
    finally:
        if own_db:
            db.close()


def _snapshot_da_ficha(viva) -> str | None:
    """O `estado_call` que viajou dentro da ficha (a fotografia do mundo).

    Ausente devolve None de proposito, e nao uma string vazia: None e o valor
    que a revalidacao entende como "essa ficha nasceu sem snapshot", e os dois
    lados precisam ler o payload do mesmo jeito.
    """
    payload = viva.payload if isinstance(viva.payload, dict) else {}
    return str(payload.get("estado_call") or "") or None


def _ficha_ainda_executaria(db: Session, call: Call, viva) -> bool:
    """A ficha que ja esta na tela dele sobreviveria ao `confirmo` de AGORA?

    Reusar ficha e apostar que o `confirmo` vai passar. A unica forma honesta
    de fazer essa aposta e perguntar pro juiz, entao quem responde aqui nao e
    uma comparacao escrita neste arquivo: e a MESMA funcao que a revalidacao do
    verbo chama no instante do `confirmo`
    (`operador/acoes.motivo_para_nao_marcar_no_show`, usada por
    `_revalidar_marcar_no_show`). None = pode executar, reusar e seguro.
    Motivo = a ficha esta condenada, e reexibir seria entregar um codigo que
    vai ser recusado.

    Payload sem `estado_call` conta como "sem snapshot", nunca como suspeito: a
    revalidacao tambem pula a comparacao nesse caso, e a trava nao pode reprovar
    ficha que o `confirmo` aceitaria.

    Import preguicoso e defensivo, como o resto do arquivo. Nao conseguir
    perguntar responde "nao reuse": trocar o codigo a toa custa uma linha a mais
    na mensagem, reexibir ficha condenada custa o veredito recusado, ou seja, o
    lead que furou sem recuperacao nenhuma.
    """
    try:
        from app.services.operador import acoes as operador_acoes
    except Exception as e:
        logger.warning(
            "remarcacao.veredito.acoes_indisponivel call=%s erro=%s "
            "(sem juiz pra conferir o snapshot, a ficha antiga e substituida)",
            call.id, e,
        )
        return False

    try:
        motivo = operador_acoes.motivo_para_nao_marcar_no_show(
            db, call, estado_snapshot=_snapshot_da_ficha(viva),
        )
    except Exception as e:
        logger.exception(
            "remarcacao.veredito.conferencia_erro call=%s codigo=%s erro=%s",
            call.id, viva.codigo, e,
        )
        return False

    if motivo:
        logger.info(
            "remarcacao.veredito.ficha_condenada call=%s codigo=%s motivo=%s",
            call.id, viva.codigo, motivo,
        )
    return motivo is None


def _matar_ficha_condenada(db: Session, viva) -> bool:
    """Cancela a ficha cujo snapshot envelheceu. True = morreu mesmo.

    Gemea de `operador/acoes_remarcar._matar_ficha_antiga`, e de proposito: o
    desenho ("mesmos parametros = mesma ficha; parametros diferentes = mata a
    antiga e abre a nova") ja tinha sido decidido la, e duas travas do mesmo
    invariante que se comportam diferente e o comeco da proxima surpresa.

    False obriga o caller a NAO abrir a ficha nova: duas fichas vivas pra mesma
    call sao dois codigos validos pro mesmo furo, e o `confirmo` e burro por
    decisao de projeto (nao vai adivinhar qual deles o gestor quis).
    """
    try:
        from app.services.operador import portao
        resposta = portao.cancelar(db, viva.codigo)
    except Exception as e:
        logger.exception(
            "remarcacao.veredito.cancelar_condenada_erro codigo=%s erro=%s",
            viva.codigo, e,
        )
        return False

    if resposta.motivo != "ok":
        # Recusa NAO significa ficha viva: ela pode ter expirado nos
        # milissegundos entre listar e cancelar. O que importa e o estado final,
        # entao pergunta pro objeto em vez de assumir o pior.
        try:
            ja_morreu = viva.estado != "pendente"
        except Exception:
            ja_morreu = False
        if not ja_morreu:
            logger.error(
                "remarcacao.veredito.cancelar_condenada_recusado codigo=%s motivo=%s",
                viva.codigo, resposta.motivo,
            )
            return False

    logger.info(
        "remarcacao.veredito.ficha_trocada codigo_morto=%s alvo=%s",
        viva.codigo, viva.alvo_id,
    )
    return True


def _pedir_veredito_ao_operador(db: Session, call: Call, alerta: AlertaHumano) -> bool:
    """Manda pro chip B a ficha do veredito. True = o gestor foi avisado por ali.

    Devolver False nao e falha: e o sinal pro caller usar o canal de alerta de
    sempre (`notificar_alerta`), pra que o aviso NUNCA se perca. Acontece com o
    operador desligado, canal trancado, sem numero configurado ou Evolution fora.

    UMA ficha viva por call, nunca duas: se o veredito ja tiver sido pedido por
    outro caminho (a resposta `2` da pergunta pos-call, o "nao compareceu
    fulano" do porteiro) e a ficha daquele pedido ainda estiver de pe, esta
    funcao decide entre REEXIBIR aquela e SUBSTITUIR aquela, conferindo se o
    snapshot dela ainda bate com o mundo. Detalhe e motivo no comentario da
    trava, la embaixo.

    Import preguicoso de proposito: o operador e modulo novo e isolado, e o cron
    diario nao pode morrer por causa dele. NUNCA levanta.
    """
    try:
        from app.services.operador import core as operador_core
        from app.services.operador import portao, saida
    except Exception as e:  # modulo ausente ou quebrado: cron segue vivo
        logger.warning("remarcacao.operador_indisponivel call=%s erro=%s", call.id, e)
        return False

    try:
        if not operador_core.operador_ativo():
            return False
        if portao.canal_trancado(db):
            logger.info("remarcacao.veredito.canal_trancado call=%s", call.id)
            return False

        lead = db.get(Lead, call.lead_id) if call.lead_id else None
        nome = ((lead.nome if lead else "") or "").strip() or "lead sem nome"
        primeiro = nome.split(" ")[0].lower()
        quando = _quando_br(call.data_hora)

        # Ficha de verdade so existe se o verbo estiver registrado. Sem ele, a
        # pergunta vai em texto puro: informa, e nao executa nada.
        ficha_texto: str | None = None
        reusou_ficha = False
        ja_havia_ficha = False
        codigo_trocado = ""
        codigo_travado = ""
        if VERBO_VEREDITO_NO_SHOW in portao.REGISTRY:
            # ── UMA ficha viva por call, e SO se ela ainda executa ───────────
            # O veredito pode ter chegado ANTES do cron, e chega mesmo: a
            # pergunta pos-call aceita o `2` ate as 08h55 do dia seguinte
            # (`operador/iniciativas.py`) e o porteiro entende "nao compareceu
            # fulano" a qualquer hora. Os dois abrem ESTE verbo pra ESTA call.
            # Sem a pergunta abaixo, o cron abria uma SEGUNDA ficha pra mesma
            # coisa: dois codigos na tela do celular pro mesmo furo, e o
            # invariante que o porteiro ja declarava (duas fichas vivas pro
            # mesmo alvo transformam o `confirmo` em loteria) ia pro lixo.
            #
            # Reusar, porem, so e correto quando o MUNDO NAO MUDOU desde que a
            # ficha foi montada. A ficha carrega um snapshot (`estado_call`) e a
            # revalidacao do `confirmo` compara esse snapshot com a realidade:
            # se nao bater, ela RECUSA. E o cron muda o mundo bem aqui, poucos
            # milissegundos antes (`_processar_call` faz `call.estado =
            # 'no_show'` e commita ANTES de chamar esta funcao). Reexibir uma
            # ficha aberta as 08h52, quando a call ainda estava `confirmada`,
            # seria entregar as 08h55 um codigo que as 08h56 vai ser recusado:
            # a trava pioraria justamente o caso que ela existe pra consertar.
            #
            # A conferencia olha o estado de AGORA, o de DEPOIS da mudanca do
            # cron, e nao o de antes. E deliberado: esta pergunta e uma previsao
            # do que a revalidacao vai decidir no `confirmo`, e a revalidacao
            # roda no mundo de depois. Conferir contra o estado anterior
            # aprovaria exatamente a ficha condenada. Refrescar o snapshot dela
            # por dentro tambem esta fora de questao: o payload e a fotografia
            # do instante em que a ficha foi escrita, e reescrever a fotografia
            # faria a ficha alegar um estado que ele nunca viu (e desalinharia o
            # que foi enviado do que esta no banco, que a auditoria compara).
            #
            # Entao: snapshot que ainda bate = MESMA ficha, mesmo codigo (e o
            # que impede uma enxurrada de codigo caso esta funcao seja chamada
            # de novo pra mesma call). Snapshot velho = mata a antiga e abre a
            # nova, avisando na mensagem que o codigo mudou. Mesmo desenho de
            # `operador/acoes_remarcar` (mesmos parametros = mesma ficha;
            # parametros diferentes = troca).
            #
            # Ficha VENCIDA nao conta como viva (`portao.ficha_viva` expira as
            # vencidas antes de responder), entao esta trava nunca deixa o cron
            # mudo no dia em que a ficha antiga ja morreu: ali a ficha nova
            # nasce igual a sempre.
            viva = portao.ficha_viva(db, VERBO_VEREDITO_NO_SHOW, str(call.id))
            ja_havia_ficha = viva is not None
            if viva is not None and _ficha_ainda_executaria(db, call, viva):
                # A MESMA ficha, com o tempo que sobrou recalculado por cima:
                # reexibir `ficha_texto` cru mentiria no "Vale ate HH:MM", que e
                # o do instante em que ela nasceu.
                ficha_texto = portao.texto_ficha_reexibida(viva)
                reusou_ficha = True
                logger.info(
                    "remarcacao.veredito.ficha_reusada call=%s codigo=%s",
                    call.id, viva.codigo,
                )
            elif viva is not None:
                # A antiga morre ANTES da nova nascer, ao contrario do que
                # `acoes_remarcar` faz. La a ficha antiga era boa (so estava com
                # a data velha), e perde-la sem ganhar outra deixaria o gestor
                # pior do que estava. Aqui ela ja esta condenada: confirmar ela
                # nao executa nada. Matar primeiro ainda libera a vaga dela no
                # teto de fichas abertas, o que so aumenta a chance de a nova
                # nascer. E se mesmo assim a nova nao nascer, a mensagem cai na
                # pergunta em texto puro logo abaixo, que o porteiro entende e
                # que abre ficha nova quando ele responder.
                if _matar_ficha_condenada(db, viva):
                    codigo_trocado = viva.codigo
                else:
                    codigo_travado = viva.codigo

            if ficha_texto is None and not codigo_travado:
                try:
                    ficha = portao.abrir_acao(
                        db,
                        VERBO_VEREDITO_NO_SHOW,
                        payload={
                            "call_id": str(call.id),
                            "nome_lead": nome,
                            "origem": "cron_0855_sem_veredito",
                            # A call JA esta em no_show e com ZERO tentativas:
                            # quem revalidar esse verbo precisa olhar a ausencia
                            # de tentativa_remarcacao, nao o estado pre-call.
                            "estado_call": call.estado,
                            "tentativas_criadas": 0,
                            "alerta_id": str(alerta.id),
                            "data_hora_call": (
                                call.data_hora.isoformat() if call.data_hora else None
                            ),
                        },
                        alvo_id=str(call.id),
                        # Explicito de proposito: sem isto ela nasceria com os 5
                        # minutos do verbo e venceria antes de ele ler (ver
                        # VALIDADE_FICHA_VEREDITO_MIN).
                        validade_min=VALIDADE_FICHA_VEREDITO_MIN,
                    )
                    ficha_texto = ficha.texto
                except Exception as e:
                    # Teto de fichas abertas, colisao de codigo, banco fora: cai
                    # na pergunta em texto em vez de perder o aviso.
                    logger.warning(
                        "remarcacao.veredito.ficha_falhou call=%s erro=%s", call.id, e,
                    )

                if ficha_texto and codigo_trocado:
                    # O codigo velho continua na tela do celular dele, e memoria
                    # muscular responde o que esta na tela. Dizer qual morreu, e
                    # por que, vem ANTES da ficha nova.
                    ficha_texto = (
                        f"O código mudou: cancelei a ficha {codigo_trocado}, que foi "
                        "aberta antes de eu marcar o não compareceu e seria recusada "
                        "no confirmo. Vale só esta:\n"
                        f"{ficha_texto}"
                    )

        # O cabecalho so pode ser escrito DEPOIS de saber se ja havia ficha: a
        # frase "passou sem veredito" desmentiria quem ja respondeu `2` as 07h e
        # esta apenas devendo o `confirmo`. Dizer a ele que ele nao fez o que
        # ele fez e o caminho curto pra ele parar de confiar no canal. Vale pros
        # dois desfechos com ficha antiga (reuso e troca): nos dois ele deu o
        # veredito, so o codigo e que pode ter mudado.
        abertura = (
            f"A call de {quando} com {nome} continua esperando o seu confirmo."
            if ja_havia_ficha
            else f"A call de {quando} com {nome} passou sem veredito."
        )
        cabecalho = (
            f"{saida.PREFIXO_SISTEMA} {abertura}\n"
            "Marquei como não compareceu só pra métrica. NÃO saiu nada pro lead "
            "e a régua de remarcação continua desligada."
        )

        if codigo_travado:
            # A ficha antiga esta condenada E nao morreu. Abrir a nova aqui
            # deixaria dois codigos vivos pra mesma call (loteria), entao a
            # mensagem faz o que o `acoes_remarcar` faz no mesmo beco: conta o
            # que aconteceu e ensina a sair, com uma frase que o porteiro
            # entende na volta.
            enviou = saida.responder(
                f"{cabecalho}\n"
                f"A ficha {codigo_travado} continua aberta, mas ela é anterior a essa "
                "marcação e o confirmo dela seria recusado. Não consegui cancelar ela "
                "agora e não abri outra, pra você não ficar com dois códigos pra mesma "
                "call.\n"
                f"Responda `cancela {codigo_travado}` e me diga: não compareceu "
                f"{primeiro} (aí eu abro a ficha nova e a régua liga).",
                contexto="veredito_no_show_ficha_travada",
            )
        elif ficha_texto:
            enviou = saida.responder(
                f"{cabecalho}\n{ficha_texto}", contexto="veredito_no_show_ficha",
            )
        else:
            # As duas frases sugeridas aqui sao ENTENDIDAS pelo operador: o
            # cerebro porteiro (`operador/porteiro.py`) le "<nome> veio" e
            # "nao compareceu <nome>", acha a call pelo nome e abre a ficha.
            # Isso e requisito, nao detalhe: instruir uma resposta que o
            # sistema nao entende, no exato momento da decisao que importa, e o
            # caminho mais curto pro gestor parar de confiar no canal. Quem
            # mexer no texto confere o parser antes.
            enviou = saida.responder(
                f"{cabecalho}\n"
                f"Se ele furou mesmo, me diga: não compareceu {primeiro} "
                "(aí eu abro a ficha e a régua liga).\n"
                f"Se ele compareceu, me diga: {primeiro} veio.",
                contexto="veredito_no_show_pergunta",
            )

        logger.info(
            "remarcacao.veredito.pedido call=%s ficha=%s reusada=%s trocada=%s "
            "travada=%s entregue=%s",
            call.id, bool(ficha_texto), reusou_ficha, codigo_trocado or "-",
            codigo_travado or "-", enviou,
        )
        return bool(enviou)
    except Exception as e:
        logger.exception("remarcacao.veredito.erro call=%s erro=%s", call.id, e)
        try:
            db.rollback()
        except Exception:
            pass
        return False


def _processar_call(
    db: Session,
    call: Call,
    macros: list[MacroCatalogo],
    agora: datetime,
    resultado: ResultadoRemarcacao,
    fonte: str = "detectar_no_shows",
    criar_tentativas: bool = True,
) -> None:
    """Converte 1 call em no_show + cria N tentativas. Idempotente.

    `fonte` distingue o gatilho: 'detectar_no_shows' (cron diario) ou
    'marcacao_manual_gestor' (botao "Nao compareceu" na UI). Muda apenas o
    texto do alerta — o efeito no banco e identico.

    `criar_tentativas=False` e o modo "veredito obrigatorio" (06/08/2026): a
    call vira no_show pra metrica, a cadencia pre-call morre, mas NENHUMA
    mensagem e programada pro lead: em vez disso o gestor recebe a ficha do
    veredito no chip B. So o cron passa False; todo caminho manual continua
    criando a cadencia na hora.
    """
    # Checa idempotencia
    existente = db.scalar(
        select(TentativaRemarcacao)
        .where(TentativaRemarcacao.call_id == call.id)
        .limit(1)
    )
    if existente is not None:
        resultado.ja_processadas += 1
        resultado.detalhes.append(
            f"call {call.id} ja tinha tentativa(s) (ex: {existente.id}) — skip"
        )
        return

    # Lead ja remarcou (QA 05/11/2026): a call nova nasceu ANTES de o cron
    # marcar esta. No_show so pra metrica, cadencia pre-call morre, mas NENHUMA
    # cobranca: cobrar quem ja tem call marcada e o incidente do dashboard.
    call_nova = db.scalar(
        select(Call).where(
            Call.lead_id == call.lead_id,
            Call.id != call.id,
            Call.data_hora > agora,
            Call.estado.in_(ESTADOS_PRE_CALL),
        ).order_by(Call.data_hora.asc()).limit(1)
    )
    lead_remarcado = call_nova is not None
    if lead_remarcado:
        criar_tentativas = False

    # Muda estado da call
    call.estado = "no_show"
    # Carimbo de transicao (migration 021): preserva o primeiro. Cobre o cron
    # diario E a marcacao manual do gestor (que delega pra ca).
    call.no_show_em = call.no_show_em or agora

    # Cadencia pre-call morre AQUI, na conversao (fix incidente 2026-07-06):
    # macros e lembretes pendentes sao encerrados de imediato, sem depender do
    # dispatcher encontra-los depois — com o chip offline eles ficariam
    # 'pendente' e disparariam mensagens obsoletas na reconexao ("sua call e
    # hoje" dias depois da call), em cima da cadencia de remarcacao.
    from app.models.lembrete_convite import LembreteConvite
    from app.models.macro_agendada import MacroAgendada

    macros_pendentes = list(db.scalars(
        select(MacroAgendada).where(
            MacroAgendada.call_id == call.id,
            MacroAgendada.estado == "pendente",
        )
    ))
    for m in macros_pendentes:
        m.estado = "descartada"
        m.motivo_descarte = "call virou no_show — cadencia de remarcacao assume"
    lembretes_pendentes = list(db.scalars(
        select(LembreteConvite).where(
            LembreteConvite.call_id == call.id,
            LembreteConvite.estado.in_(("pendente", "pausado")),
        )
    ))
    for lem in lembretes_pendentes:
        lem.estado = "cancelado"
        lem.erro_ultimo_envio = "cancelado: call virou no_show"
    if macros_pendentes or lembretes_pendentes:
        logger.info(
            "remarcacao.cadencia_precall_encerrada call=%s macros=%d lembretes=%d",
            call.id, len(macros_pendentes), len(lembretes_pendentes),
        )

    # Cria 1 tentativa por macro. Com `criar_tentativas=False` esta lista fica
    # VAZIA de proposito: e o unico lugar onde o cron podia mandar mensagem pro
    # lead sem veredito humano.
    novas: list[TentativaRemarcacao] = []
    if criar_tentativas:
        for n, macro in enumerate(macros, start=1):
            t = TentativaRemarcacao(
                call_id=call.id,
                numero_tentativa=n,
                previsto_para=_previsto_para(n, agora),
                estado="pendente",
            )
            db.add(t)
            novas.append(t)

    # ── o MOTIVO e texto pra pessoa, nao pra log ─────────────────────────────
    # Este campo termina no WhatsApp do gestor (`agente/notificacao` monta a
    # linha "Motivo. ..."), e ele e leigo em codigo e le no celular. Ate 12/08
    # a frase comecava com `call <uuid>` e citava `data_hora` e `no_show`, e ele
    # perguntou, com razao, "o que esta acontecendo aqui?". O id nao se perde:
    # o alerta tem a coluna `call_id` e a tela mostra a call inteira.
    origem_humana = (
        "Você marcou como não compareceu"
        if fonte == "marcacao_manual_gestor"
        else "A call passou da hora e ninguém marcou o que aconteceu"
    )
    if lead_remarcado:
        motivo = (
            f"{origem_humana}. Marquei como não compareceu só pra métrica: o lead "
            f"já tem call nova marcada para {_quando_br(call_nova.data_hora)}, "
            "então nenhuma cobrança saiu."
        )
    elif not criar_tentativas:
        motivo = (
            f"{origem_humana}. Marquei como não compareceu só pra métrica. "
            "Nada saiu pro lead: a régua de remarcação só liga quando você "
            "disser se ele veio ou furou."
        )
    else:
        motivo = (
            f"{origem_humana}. Programei {len(macros)} "
            f"{'mensagem' if len(macros) == 1 else 'mensagens'} de remarcação."
        )

    # Cria alerta avisando o humano que essa call virou no_show
    payload_alerta = {
        "motivo": motivo,
        "fonte": fonte,
        "tentativas_criadas": len(novas),
        "aguardando_veredito": (not criar_tentativas) and not lead_remarcado,
        "lead_remarcado_em": call_nova.id.__str__() if lead_remarcado else None,
        "data_hora_call": call.data_hora.isoformat() if call.data_hora else None,
    }
    alerta = AlertaHumano(
        call_id=call.id,
        tipo="no_show_marcado",
        payload=payload_alerta,
    )
    db.add(alerta)
    db.commit()
    db.refresh(alerta)

    resultado.convertidas_no_show += 1
    resultado.tentativas_criadas += len(novas)
    if True:
        resultado.detalhes.append(
            f"call {call.id} -> no_show, {len(novas)} tentativas criadas, "
            f"alerta {alerta.id}"
            + ("" if criar_tentativas else " (aguardando veredito, nada saiu pro lead)")
        )

    # Sem veredito: a ficha vai pelo chip B. Se ela nao for entregue, o alerta
    # segue pelo canal de sempre: o gestor nunca fica sem saber.
    avisou_pelo_operador = False
    if not criar_tentativas and not lead_remarcado:
        resultado.aguardando_veredito += 1
        avisou_pelo_operador = _pedir_veredito_ao_operador(db, call, alerta)
        if avisou_pelo_operador:
            resultado.avisos_operador += 1

    if avisou_pelo_operador:
        # A ficha ja contou o fato E trouxe o codigo pra ele agir. Carimbar o
        # alerta aqui e o que impede a SEGUNDA mensagem no mesmo minuto: sem o
        # carimbo, `renotificar_pendentes` (ciclo de 30s, varre alerta com
        # notificado_em NULL) pescava este alerta e repetia tudo com outras
        # palavras. Uma mensagem por CAUSA, nunca uma por sintoma.
        marcar_avisado_por_outro_canal(db, alerta, canal="ficha_veredito_operador")
        return

    # Notifica o gestor (defensiva — falha aqui nao impede o resto)
    try:
        r = notificar_alerta(alerta.id, db=db)
        if r.status not in ("enviado", "ja_notificado"):
            logger.warning(
                "remarcacao.notificacao_falhou alerta=%s status=%s detalhe=%s",
                alerta.id, r.status, r.detalhe,
            )
    except Exception as e:
        logger.exception(
            "remarcacao.notificacao_excecao alerta=%s erro=%s",
            alerta.id, e,
        )


def marcar_no_show_manual(
    call: Call,
    db: Session,
) -> ResultadoRemarcacao:
    """Converte UMA call especifica em no_show + cria cadencia de remarcacao.

    Caminho MANUAL: o gestor clicou "Nao compareceu" na UI (sem esperar o cron
    diario). Reusa exatamente o mesmo _processar_call do cron, entao a cadencia
    criada e identica. Idempotente: se a call ja tem tentativas, nao duplica.

    Pressupoe que o caller (endpoint) ja validou que a call esta em estado
    pre-call. NUNCA levanta excecao — erros viram log + resultado.erros.
    """
    resultado = ResultadoRemarcacao()
    try:
        macros = list(
            db.scalars(
                select(MacroCatalogo)
                .where(
                    MacroCatalogo.funil == "remarcacao",
                    MacroCatalogo.ativo.is_(True),
                )
                .order_by(MacroCatalogo.posicao.asc())
            )
        )
        resultado.detectadas = 1

        sem_cadencia = not macros

        if sem_cadencia:
            # Sem cadencia configurada: ainda assim o lead NAO compareceu, entao a
            # call vira no_show (so nao ha tentativas pra criar). Idempotente.
            resultado.sem_macros_ativas = 1
            resultado.detalhes.append(
                "nenhuma macro ativa no funil remarcacao — no_show sem cadencia"
            )
            if call.estado != "no_show":
                call.estado = "no_show"
                call.no_show_em = call.no_show_em or _agora_utc()
                resultado.convertidas_no_show += 1
                db.commit()
            return resultado

        if len(macros) > 10:
            macros = macros[:10]

        _processar_call(
            db, call, macros, _agora_utc(), resultado,
            fonte="marcacao_manual_gestor",
        )
        return resultado
    except Exception as e:
        resultado.erros += 1
        resultado.detalhes.append(f"erro: {type(e).__name__}: {e}")
        logger.exception("remarcacao.marcar_no_show_manual.erro call=%s erro=%s", call.id, e)
        try:
            db.rollback()
        except Exception:
            pass
        return resultado
