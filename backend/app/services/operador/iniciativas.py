"""INICIATIVAS: as tres vezes em que o operador fala PRIMEIRO.

Tudo que este modulo faz e falar sem ser perguntado. Por isso ele e o modulo
mais perigoso do operador: quem fala demais e silenciado, e quem e silenciado
perde junto o aviso que importava (o chip caido as 03h da manha). O catalogo
docs/AGENTE-CHIP-B-catalogo.md, secao 2, limita a TRES iniciativas na v1:

    a) PERGUNTA POS CALL   a call furou? 10 min depois do horario, uma vez so.
    b) BOLETIM 07h30       o dia inteiro em ate 12 linhas, TODOS os dias.
    c) AVISO DE QUEBRA     uma mensagem por INCIDENTE (nao por sintoma), e o
                           fechamento obrigatorio quando normaliza.

Duas travas do aviso de quebra que so existem porque o gestor mandou print
perguntando "o que esta acontecendo aqui?" (12/08/2026), e que qualquer mexida
aqui tem que preservar:

    HORIZONTE   incidente so olha alerta recente (INCIDENTE_JANELA_ALERTA_H).
                Alerta de falha de envio nao morre sozinho; um esquecido de 30
                dias fazia o sistema anunciar "duraram 43670 min".
    PROVA       fechar exige prova de que o mundo melhorou, nunca a lista de
                alertas ter esvaziado (`_recuperacao_comprovada`). Faxina de
                alerta na mao nao e conserto: ali o incidente e ARQUIVADO, com
                outro texto.

O que vale mais que o resto: a pergunta pos call (a)
────────────────────────────────────────────────────
Hoje um no show so e detectado as 08h55 do dia seguinte. Uma call que fura as
14h fica 19 horas sem nenhuma acao de recuperacao. Com a pergunta de 10
minutos, a regua comeca com o lead ainda no celular. A regua ja existe pronta;
o que faltava era o gatilho, e o gatilho e uma pergunta de duas opcoes.

Decisoes do gestor (06/08/2026) que este modulo obedece ao pe da letra
──────────────────────────────────────────────────────────────────────
- Boletim TODOS os dias, inclusive sabado e domingo (o catalogo pedia so dia
  util; ele mudou: prefere o boletim vazio a duvidar se o sistema morreu).
- SEM teto diario de mensagens e SEM silencio noturno. Ele quer ser avisado
  sempre, inclusive de madrugada. Nao existe janela de silencio aqui, e isso
  e deliberado, nao esquecimento.
- Sem veredito da call, o sistema nao manda mais nada pro lead. O boletim diz
  isso com todas as letras no bloco "Pendente de voce".

Como o "1" e o "2" voltam pra ca
────────────────────────────────
O core normaliza a resposta curta ("veio", "entrou", "furou", "faltou"...) em
"1" ou "2" e chama o gancho registrado por este modulo
(`core.registrar_gancho_pergunta_aberta`). Devolver None significa "nunca
perguntei nada dessa call" e a mensagem segue pro cerebro porteiro em vez de
morrer calada. Eu NAO trato mensagem: o roteamento e do core.

    ⚠️ None e reservado pra esse caso. Resposta que chega DEPOIS do prazo tem
    resposta em texto (`_texto_janela_vencida`), porque so eu sei que existia
    uma pergunta minha ali: devolver None nesse caso fazia o sistema fingir que
    nao entendeu o "2" que ele proprio pediu. A janela e o prazo vivem em
    `_prazo_da_resposta`, colados no cron das 08h55.

    "1"  → executa na hora (marcar call realizada). Risco pro lead: ZERO, o
           efeito e PARAR de mandar mensagem. Mesmo assim passa pelo portao
           (ficha + confirmacao automatica no mesmo instante), porque assim a
           acao e exatamente a mesma do caminho manual, com revalidacao do
           mundo (trava 7) e linha de auditoria com o texto do que foi feito.
           Zero regra de negocio duplicada aqui dentro.
    "2"  → NAO executa nada. Abre a FICHA de nao compareceu e devolve o texto
           dela. Essa acao dispara a regua de 6 mensagens pro lead, entao so
           sai com `confirmo CODIGO nome` digitado por ele (validade curta,
           definida pelo verbo).

Idempotencia sem tabela nova
────────────────────────────
Toda iniciativa precisa lembrar o que ja falou, inclusive depois de um restart
do container. Em vez de tabela nova, o ledger e o `log_operacao` (migration
026), com categoria='sistema' e acao='operador.*', o mesmo padrao que a
fundacao ja usa. Consulta sempre limitada por `ts >= corte` (o indice
(categoria, ts) sustenta) e sempre filtrando resultado='ok': mensagem que
FALHOU no envio nao conta como falada, entao ela e tentada de novo enquanto a
janela durar.

Regras do modulo inteiro
────────────────────────
- Nada aqui levanta excecao. Job de scheduler que levanta mata o job.
- Toda saida passa por `saida.responder()`. Nenhuma linha fala com a Evolution.
- Todo texto de terceiro (motivo de alerta com corpo de erro da Evolution
  dentro, por exemplo) passa por `saida.citar()`.
- Se `_ja_registrado` nao conseguir LER o ledger, ele responde "ja falei". Na
  duvida o operador fica calado: repetir aviso e o jeito mais rapido de virar
  ruido ignorado.
- Kill switch: `OPERADOR_ATIVO` (o do operador inteiro) e, opcionalmente,
  `OPERADOR_INICIATIVAS_ATIVO=false` pra calar SO as iniciativas mantendo as
  respostas. `trancar nous` (canal trancado) tambem cala tudo aqui.
"""
from __future__ import annotations

import importlib
import logging
import os
import uuid as uuid_mod
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_
from sqlalchemy import func as sa_func
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.acao_pendente import AcaoPendente
from app.models.alerta_humano import AlertaHumano
from app.models.call import ESTADOS_TERMINAIS_NAO_DISPARA, Call
from app.models.grupo_whatsapp import GrupoWhatsapp
from app.models.lead import Lead
from app.models.log_operacao import LogOperacao
from app.models.macro_agendada import MacroAgendada
from app.models.mensagem import Mensagem
from app.models.tentativa_remarcacao import TentativaRemarcacao
from app.services import chip_monitor, texto_humano
from app.services.log_operacao import registrar as registrar_log
from app.services.operador import core, portao, saida


logger = logging.getLogger("nous.operador.iniciativas")

BR = ZoneInfo("America/Sao_Paulo")


# ---------------------------------------------------------------------------
# Parametros (todos com nome, nenhum numero solto no meio do codigo)
# ---------------------------------------------------------------------------

# (a) pergunta pos call. Janela de 8 a 15 minutos depois do horario da call,
# varrida por um job de 5 em 5 minutos: a janela (7 min) e maior que o
# intervalo (5 min), entao toda call passa por pelo menos uma varredura. Se o
# scheduler perder uma rodada inteira, a call cai fora da janela e vira linha
# do boletim de amanha, exatamente como a mensagem promete.
PERGUNTA_MIN_APOS_MIN = 8
PERGUNTA_MAX_APOS_MIN = 15

# Por quanto tempo um "1"/"2" ainda e entendido como resposta da pergunta.
#
# NAO e um numero de horas, e um INSTANTE: a janela morre as 08h55 BR do dia
# seguinte ao da call, que e exatamente quando o cron `scheduler/remarcacao.py`
# toma a decisao sozinho sobre aquela call (marca `no_show` e abre a ficha
# pedindo o veredito). Colar a morte de um mecanismo no nascimento do outro e o
# que impede os dois unicos defeitos possiveis aqui:
#   - buraco no meio: a resposta dele nao vale mais e ninguem pergunta de novo;
#   - sobreposicao: duas perguntas vivas sobre a MESMA call, e o `2` dele vira
#     loteria entre as duas.
#
# O caso que obrigou a mudanca (12/08/2026): pergunta as 20h13, ele respondeu
# "2" as 05h49 do dia seguinte, 9h36 depois. Com as 6 horas antigas a resposta
# caia no vazio, ele recebia o cardapio do porteiro e o sistema NUNCA dizia que
# a janela tinha fechado: so fingia que nao entendia. Pior: a propria pergunta
# prometia "volta no boletim de amanha" e nao falava de prazo nenhum, entao ele
# respondeu de manha dentro do contrato que a mensagem ofereceu.
#
# Este numero e INDEPENDENTE de `resolver.JANELA_RECEM_PASSADA` (que tambem era
# 6 horas, e a docstring antiga daqui amarrava os dois). Sao perguntas
# diferentes: o do resolver decide qual call aparece PRIMEIRO quando o gestor
# fala um nome ("call de agora" x call antiga), e ordenacao que vale pra todos
# os verbos do porteiro; este aqui decide por quanto tempo UMA pergunta minha
# continua de pe. Amarrar os dois so garantiria que consertar um quebra o outro.
#
# ⚠️ ESPELHO de `main.py` (`CronTrigger(hour=8, minute=55, timezone BR)` do job
# `remarcacao_detectar_no_shows`). Importar de la criaria ciclo de import, entao
# quem mudar o horario do cron muda estes dois numeros junto. O teste
# `tests/test_operador_pergunta_janela.py` le o main.py e fica vermelho se os
# dois horarios se separarem.
CRON_VEREDITO_HORA_BR = 8
CRON_VEREDITO_MINUTO_BR = 55

# Ate onde ler o ledger atras da pergunta que ele esta respondendo. Precisa
# cobrir a janela inteira (ate ~24h) e ainda sobrar folga pra EXPLICAR que ela
# venceu. Passado isso, "1" solto volta a ser assunto do porteiro: explicar uma
# pergunta de tres dias atras sequestraria uma mensagem que quase certamente
# falava de outra coisa.
RESPOSTA_LEITURA_DIAS = 2

# Ate onde olhar pra tras pra saber se eu JA perguntei desta call. Mesmo valor
# do de cima por coincidencia, significado diferente: este protege contra
# perguntar duas vezes, aquele contra responder a pergunta errada.
PERGUNTA_JA_FEITA_DIAS = 2

# (b) boletim
BOLETIM_MAX_LINHAS = 12       # teto duro do catalogo (linhas com conteudo)
BOLETIM_PENDENTE_DIAS = 7     # ate onde olhar pra tras atras de call sem veredito

# (c) incidentes
INCIDENTE_ESPERA_MIN = 10     # consolida sintomas antes de abrir a boca
INCIDENTE_INSISTE_MIN = 30    # insiste UMA vez se continuar quebrado
INCIDENTE_MAX_TENTATIVAS_FECHAMENTO = 5

# HORIZONTE do incidente: alerta mais velho que isto nao entra na conta.
#
# O defeito que isto conserta (print do gestor, 12/08/2026): "As falhas de
# envio pararam as 10h40. Duraram 43670 min." 43670 min sao 30 dias, e nunca
# houve incidente de 30 dias. O que houve foi um alerta de 13/07 que ficou
# ABERTO: `falha_envio_*` nao morre sozinho (so some quando um humano resolve
# na tela), e por isso 102 deles se acumularam desde maio. Como o incidente
# nascia do `min(created_at)` de TODOS os abertos, o mais velho da pilha
# envenenava a duracao pra sempre.
#
# Um alerta de ontem nao e sintoma do que esta quebrado agora. 24h e a mesma
# ordem de grandeza do corte de 7 dias que `agente/notificacao.py` usa no retry
# de alerta nao notificado, e larga o suficiente pra cobrir uma noite inteira
# de falha sem que o incidente se parta em dois.
INCIDENTE_JANELA_ALERTA_H = 24

# Alerta que o SISTEMA fecha sozinho quando o mundo melhora nao precisa de
# horizonte: se ele esta aberto, o problema e agora. O `chip_desconectado`
# nasce um por queda e o proprio `chip_monitor` resolve no instante em que o
# chip volta. Aplicar o horizonte nele seria um buraco: uma queda de 30 horas
# sairia da janela e o incidente morreria calado no meio da queda.
TIPOS_QUE_MORREM_SOZINHOS = ("chip_desconectado",)

# Quanto tempo esperar por PROVA de que voltou, depois que os sintomas somem da
# lista, antes de arquivar o incidente. Ver `_recuperacao_comprovada`: lista
# vazia nao e prova de conserto (em 10/08 o gestor resolveu 102 alertas na mao
# e o sistema anunciou que "as falhas pararam" 5 minutos depois, sem nada ter
# parado). Uma hora e folga suficiente pra um envio de verdade acontecer e
# provar o conserto.
INCIDENTE_ESPERA_PROVA_MIN = 60

# Quantos nomes de lead cabem numa linha de fila atrasada antes de virar
# "e mais N". Tres e o que se le de relance no celular.
MAX_NOMES_NA_LINHA = 3

# Estados que, PELO ESTADO, nao geram pergunta nem aparecem como pendencia.
#
# ⚠️ `no_show` esta na lista, mas `no_show` NAO prova mais que houve veredito.
# Desde 06/08/2026 o cron das 08h55 marca `no_show` COM ZERO tentativa de
# remarcacao justamente pra dizer "marquei a metrica e estou esperando voce"
# (`scheduler/remarcacao.py`, veredito obrigatorio). Quem separa call resolvida
# de call esperando ele e a EXISTENCIA de linha em `tentativa_remarcacao`, e
# nao o estado: e isso que `_sem_veredito` e `_condicao_aguardando_veredito`
# fazem aqui, o mesmo criterio de `acoes.motivo_para_nao_marcar_no_show` e do
# `PATCH /calls/{id}/marcar-nao-compareceu`.
#
# Ler `no_show` como veredito dado (o que este arquivo fazia ate 06/08) apagava
# do boletim exatamente a call que depende dele, pra sempre: a regua de
# recuperacao nunca ligava e ninguem era avisado. Quem mexer nestas duas tuplas
# passa antes por `_sem_veredito`, senao o buraco volta calado.
ESTADOS_COM_VEREDITO = ("call_realizada", "no_show")  # vocabulario, NAO criterio
ESTADOS_SEM_PERGUNTA = ("call_realizada", "no_show", "cancelada")

# Ledger no log_operacao (categoria='sistema').
ACAO_PERGUNTA = "operador.pergunta_pos_call"
ACAO_RESPOSTA = "operador.pergunta_pos_call.resposta"
ACAO_BOLETIM = "operador.boletim"
ACAO_INCIDENTE = "operador.incidente"

# Verbo do portao usado pela resposta `2`. Nomes em ordem de preferencia: o
# primeiro registrado no REGISTRY vence. Nao e uma constante unica porque o
# verbo nasce em OUTRO modulo (`operador/acoes.py`), e perder a acao por
# diferenca de nome seria pior que conferir duas chaves.
VERBOS_NO_SHOW = ("marcar_no_show", "marcar_nao_compareceu", "no_show")

# Modulo que registra os verbos e expoe `marcar_realizada_agora`. Import
# TARDIO e tolerante de proposito: se ele nao existir ou quebrar, o operador
# continua de pe e recusa com uma frase honesta em vez de fingir que executou,
# e o boot da API nao vai junto (regra de ouro: nunca quebrar o que funciona).
MODULO_DE_ACOES = "app.services.operador.acoes"

DIAS_SEMANA = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")

# Tipos de alerta agrupados por INCIDENTE. A consolidacao vive aqui: o gestor
# recebe uma mensagem por causa, nunca uma por sintoma.
GRUPOS_INCIDENTE: dict[str, tuple[str, ...]] = {
    "chip": ("chip_desconectado",),
    "envios": (
        "falha_envio_macro",
        "falha_envio_remarcacao",
        "falha_envio_lembrete",
        "falha_criacao_grupo",
    ),
}
TIPOS_DE_INCIDENTE = tuple(t for tipos in GRUPOS_INCIDENTE.values() for t in tipos)


# ---------------------------------------------------------------------------
# Helpers de tempo e texto
# ---------------------------------------------------------------------------


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in {"1", "true", "yes", "sim", "on"}


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _utc(dt: datetime | None) -> datetime | None:
    """Carimbo sempre com fuso. Banco antigo pode devolver naive; assume UTC."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _hhmm(dt: datetime) -> str:
    """`09h30`, sempre com minuto: e a forma da agenda."""
    return (_utc(dt) or dt).astimezone(BR).strftime("%Hh%M")


def _hora_curta(dt: datetime) -> str:
    """`14h` quando e hora cheia, `14h30` quando nao e (jeito que ele fala)."""
    local = (_utc(dt) or dt).astimezone(BR)
    return local.strftime("%Hh%M") if local.minute else local.strftime("%Hh")


def _quando_relativo(dt: datetime, hoje: date) -> str:
    """`de hoje 14h`, `de ontem 14h`, `de 04/08 09h30`."""
    local = (_utc(dt) or dt).astimezone(BR)
    dia = local.date()
    if dia == hoje:
        return f"de hoje {_hora_curta(dt)}"
    if dia == hoje - timedelta(days=1):
        return f"de ontem {_hora_curta(dt)}"
    return f"de {local.strftime('%d/%m')} {_hora_curta(dt)}"


def _janela_do_dia(dia: date) -> tuple[datetime, datetime]:
    """Comeco e fim (exclusivo) do dia de Brasilia, em UTC."""
    inicio = datetime.combine(dia, time(0, 0), tzinfo=BR)
    return inicio.astimezone(timezone.utc), (inicio + timedelta(days=1)).astimezone(timezone.utc)


def _nome(texto: str | None) -> str:
    """Nome de lead pronto pra entrar numa frase nossa.

    O nome e cadastrado PELO GESTOR no formulario, entao nao e citacao de
    terceiro e nao leva aspas. Ainda assim passa pela faxina canonica do
    `saida.citar()` (neutraliza `[Nous]`, vira uma linha so, corta o tamanho)
    e so depois tira as aspas: sanitizacao mora num lugar so, e um nome
    esquisito no cadastro nunca consegue simular mensagem do sistema.
    """
    bruto = (texto or "").strip()
    if not bruto:
        return "(lead sem nome)"
    limpo = saida.citar(bruto, limite=60)
    return limpo[1:-1] if limpo.startswith('"') and limpo.endswith('"') else limpo


def _plural(n: int, singular: str, plural: str) -> str:
    return singular if n == 1 else plural


def _falhas(n: int) -> str:
    """`0 falha`, `1 falha`, `3 falhas` (a forma do catalogo, inclusive no zero)."""
    return f"{n} falha" if n <= 1 else f"{n} falhas"


# ---------------------------------------------------------------------------
# Kill switches e ledger
# ---------------------------------------------------------------------------


def _ligado() -> bool:
    """O operador esta ligado E as iniciativas nao foram caladas?

    Duas chaves de proposito: `OPERADOR_ATIVO` liga o operador inteiro;
    `OPERADOR_INICIATIVAS_ATIVO=false` cala SO quem fala primeiro, mantendo as
    respostas a pergunta dele. Serve pro dia em que o boletim incomodar sem
    que o canal precise morrer junto.
    """
    if not core.operador_ativo():
        return False
    return _truthy(os.getenv("OPERADOR_INICIATIVAS_ATIVO") or "true")


def _calado(db: Session) -> bool:
    """`trancar nous` cala tambem quem fala primeiro (trava 12)."""
    try:
        return portao.canal_trancado(db)
    except Exception as e:  # canal ilegivel: nao inventa panico, mas loga
        logger.exception("operador.iniciativas.canal_erro erro=%s", e)
        return False


def _ja_registrado(db: Session, acao: str, alvo: str, desde: datetime) -> bool:
    """Ja falei isso? Ledger em log_operacao, so o que deu certo conta.

    Erro de leitura devolve True (assume que ja falei) DE PROPOSITO: na duvida
    o operador fica calado. Repetir a pergunta pos call ou o boletim e o
    caminho curto pra ele silenciar o contato, e no dia em que silenciar ele
    perde junto o aviso de chip caido.
    """
    try:
        achou = db.scalar(
            select(LogOperacao.id)
            .where(
                LogOperacao.categoria == "sistema",
                LogOperacao.acao == acao,
                LogOperacao.alvo == alvo,
                LogOperacao.resultado == "ok",
                LogOperacao.ts >= desde,
            )
            .limit(1)
        )
        return achou is not None
    except Exception as e:
        logger.exception(
            "operador.iniciativas.ledger_ilegivel acao=%s alvo=%s erro=%s", acao, alvo, e,
        )
        return True


# Modulo de acoes ja resolvido neste processo (None = ainda nao tentei).
_acoes_modulo: Any = None
_acoes_tentado = False


def _acoes() -> Any:
    """Modulo `operador.acoes`, importado na primeira necessidade. Nunca levanta.

    Importar aqui (e nao no topo) e deliberado: um erro de import em acoes.py
    derrubaria o import deste modulo, que main.py carrega no boot, e a API
    inteira ficaria fora do ar por causa de uma feature nova. Assim o pior caso
    e o operador responder que a acao nao esta disponivel.

    Efeito colateral bom: este import e o que REGISTRA os verbos no portao
    (`registrar_verbo` roda no fim de acoes.py).
    """
    global _acoes_modulo, _acoes_tentado
    if _acoes_tentado:
        return _acoes_modulo
    _acoes_tentado = True
    try:
        _acoes_modulo = importlib.import_module(MODULO_DE_ACOES)
        logger.info("operador.iniciativas.acoes_importadas modulo=%s", MODULO_DE_ACOES)
    except Exception as e:
        _acoes_modulo = None
        logger.exception(
            "operador.iniciativas.acoes_import_falhou modulo=%s erro=%s", MODULO_DE_ACOES, e,
        )
    return _acoes_modulo


def _verbo(candidatos: tuple[str, ...]) -> str | None:
    """Primeiro verbo registrado entre os candidatos, ou None (e loga)."""
    for nome in candidatos:
        if nome in portao.REGISTRY:
            return nome
    _acoes()  # o import e o que registra os verbos
    for nome in candidatos:
        if nome in portao.REGISTRY:
            return nome
    logger.error(
        "operador.iniciativas.verbo_ausente candidatos=%s registrados=%s",
        list(candidatos), sorted(portao.REGISTRY),
    )
    return None


# ---------------------------------------------------------------------------
# Veredito: o que separa call RESOLVIDA de call ESPERANDO ele
# ---------------------------------------------------------------------------


def _condicao_aguardando_veredito() -> Any:
    """Condicao SQL: call em `no_show` com ZERO tentativa de remarcacao.

    Essa e a assinatura que o cron das 08h55 deixa quando marca a metrica e
    NAO cobra o lead. Sai como um NOT EXISTS correlacionado com a call da
    consulta de fora, entao nao carrega tentativa nenhuma pra memoria (o
    boletim roda todo dia e nao pode virar `select('*')` de tabela grande).
    """
    return and_(
        Call.estado == "no_show",
        ~select(TentativaRemarcacao.id)
        .where(TentativaRemarcacao.call_id == Call.id)
        .exists(),
    )


def _sem_veredito(db: Session, call: Call) -> bool:
    """A mesma pergunta, pra UMA call ja carregada. Nunca levanta.

    True = ele ainda precisa dizer se o lead veio ou furou.

    Nao filtra `origem_registro` de proposito: os dois callers ja so alcancam
    call nascida no Nous (a pergunta so e feita pra `origem_registro == 'nous'`,
    e o boletim filtra na propria consulta). Call retroativa nasce em `no_show`
    com zero tentativa e responderia True aqui sem estar esperando nada, entao
    quem chamar isto de um lugar novo confere a origem antes.
    """
    if call.estado not in ESTADOS_SEM_PERGUNTA:
        return True
    if call.estado != "no_show":
        return False  # call_realizada / cancelada: resolvida de verdade
    try:
        achou = db.scalar(
            select(TentativaRemarcacao.id)
            .where(TentativaRemarcacao.call_id == call.id)
            .limit(1)
        )
    except Exception as e:
        # Aqui o erro de leitura NAO cala, ao contrario do ledger: dar a call
        # como resolvida sem conseguir provar e exatamente o silencio que este
        # criterio existe pra impedir. O custo de errar pra este lado e uma
        # ficha aberta a mais, e ficha nao executa nada sozinha: a revalidacao
        # do `confirmo` recusa quando a regua ja esta rodando.
        logger.exception(
            "operador.iniciativas.tentativas_ilegiveis call=%s erro=%s", call.id, e,
        )
        return True
    return achou is None


def _payload_da_call(call: Call) -> dict[str, Any]:
    """Fotografia do mundo que viaja com a ficha.

    As chaves sao as do contrato documentado em `operador/acoes.py`:
    `call_id`, `nome_lead` e `estado_call`. O `estado_call` e o que permite a
    trava 7 perceber que a call mudou de estado entre a ficha e o `confirmo`
    (ele responde `2`, alguem marca a call na tela, e o `confirmo` chega dois
    minutos depois: a ficha morre em vez de disparar a régua).
    """
    return {
        "call_id": str(call.id),
        "nome_lead": ((call.lead.nome or "").strip() if call.lead else "") or "lead",
        "estado_call": call.estado,
        "origem": "pergunta_pos_call",
    }


# ===========================================================================
# (a) PERGUNTA POS CALL
# ===========================================================================


def job_pergunta_pos_call() -> dict[str, Any]:
    """Job de 5 em 5 min. NUNCA levanta (job que levanta some do scheduler)."""
    try:
        return _ciclo_pergunta_pos_call()
    except Exception as e:
        logger.exception("operador.iniciativas.pergunta.erro_inesperado erro=%s", e)
        return {"erro": type(e).__name__}


def _ciclo_pergunta_pos_call() -> dict[str, Any]:
    if not _ligado():
        return {"skip": "operador desligado"}

    db = SessionLocal()
    try:
        if _calado(db):
            return {"skip": "canal trancado"}

        agora = _agora()
        inicio = agora - timedelta(minutes=PERGUNTA_MAX_APOS_MIN)
        fim = agora - timedelta(minutes=PERGUNTA_MIN_APOS_MIN)
        candidatas = list(
            db.scalars(
                select(Call)
                .where(
                    Call.data_hora >= inicio,
                    Call.data_hora <= fim,
                    Call.estado.notin_(ESTADOS_SEM_PERGUNTA),
                    # call retroativa e registro historico: nasce no estado
                    # final e nunca teve cadencia. Nao se pergunta dela.
                    Call.origem_registro == "nous",
                )
                .order_by(Call.data_hora.asc())
            )
        )

        perguntadas = 0
        corte_ledger = agora - timedelta(days=PERGUNTA_JA_FEITA_DIAS)
        for call in candidatas:
            if _ja_registrado(db, ACAO_PERGUNTA, str(call.id), corte_ledger):
                continue
            texto = _texto_pergunta(call, agora)
            enviou = saida.responder(texto, contexto="pergunta_pos_call")
            registrar_log(
                "sistema", ACAO_PERGUNTA, alvo=str(call.id),
                resultado="ok" if enviou else "erro",
                detalhe={
                    "lead": _nome(call.lead.nome if call.lead else None),
                    "estado": call.estado,
                    "min_apos": int((agora - (_utc(call.data_hora) or agora)).total_seconds() // 60),
                },
            )
            if enviou:
                perguntadas += 1
            else:
                # Nao marca como falada: enquanto a janela durar, o proximo
                # ciclo tenta de novo (o ledger so conta resultado='ok').
                logger.error(
                    "operador.iniciativas.pergunta_nao_saiu call=%s (tenta no proximo ciclo)",
                    call.id,
                )
        return {"candidatas": len(candidatas), "perguntas": perguntadas}
    finally:
        db.close()


def _texto_pergunta(call: Call, agora: datetime) -> str:
    """Mensagem do catalogo (item 2A), agora com o prazo dito em voz alta.

    O catalogo fechava com "Sem resposta eu nao pergunto de novo. Volta no
    boletim de amanha", que escondia justamente o dado que ele precisava: ate
    quando o 1 e o 2 valem. Em 12/08 ele respondeu "2" as 05h49 pra pergunta
    das 20h13, DENTRO do contrato que essa frase oferece, e caiu no vazio.

    A frase nova diz o prazo real (08h55 do dia seguinte, quando o cron assume)
    e continua prometendo o boletim, que e verdade: call sem veredito aparece no
    bloco "Pendente de voce" das 07h30 e vira ficha as 08h55. Quem mexer aqui
    confere `_prazo_da_resposta`: prometer um prazo diferente do que o codigo
    aceita e o defeito original com outra roupa.

    ORDEM DOS FATOS (correcao de 12/08): o boletim das 07h30 acontece ANTES do
    prazo das 08h55, entao a versao anterior ("depois disso ela entra no
    boletim") invertia a linha do tempo. Ele leria "o boletim so vem depois que
    o 1 e o 2 vencerem", veria a call em "Pendente de voce" as 07h30 e concluiria
    que o prazo ja tinha passado, justamente o engano que essa frase existe pra
    matar. Aqui nao se cita a hora do boletim: quem manda nela e o CronTrigger de
    `app/main.py`, e um numero repetido a mao envelhece calado.
    """
    minutos = max(1, int((agora - (_utc(call.data_hora) or agora)).total_seconds() // 60))
    prazo = _prazo_em_palavras(_prazo_da_resposta(call), agora)
    return (
        f"{saida.PREFIXO_SISTEMA} Call das {_hora_curta(call.data_hora)} "
        f"começou faz {minutos} min\n"
        f"Lead. {_nome(call.lead.nome if call.lead else None)}\n"
        "Responda 1 se ele entrou, 2 se furou.\n"
        f"Não pergunto de novo hoje. O 1 ou o 2 valem até {prazo}: "
        "antes disso ela já aparece como pendente no boletim da manhã, e "
        "passado o prazo eu abro a ficha e te cobro o veredito."
    )


def _prazo_da_resposta(call: Call) -> datetime:
    """Ate quando a minha pergunta sobre ESTA call continua valendo (em UTC).

    Ancorada no dia da CALL, nunca no instante em que perguntei. Quem decide
    sozinho sobre a call e o cron das 08h55, e ele pega toda call com
    `data_hora` anterior ao inicio do dia de hoje em Brasilia: a call do dia D e
    julgada as 08h55 do dia D+1, e e exatamente ali que a minha pergunta tem que
    morrer. Ancorar no horario da PERGUNTA daria o mesmo resultado pras calls
    reais (10h as 19h, medido em 30 dias), mas abriria um buraco de um dia
    inteiro numa call depois da meia-noite: eu venceria as 08h55 da mesma manha
    e o cron so olharia pra ela 24 horas depois.
    """
    dia_da_call = ((_utc(call.data_hora) or _agora()).astimezone(BR)).date()
    prazo = datetime.combine(
        dia_da_call + timedelta(days=1),
        time(CRON_VEREDITO_HORA_BR, CRON_VEREDITO_MINUTO_BR),
        tzinfo=BR,
    )
    return prazo.astimezone(timezone.utc)


def _prazo_em_palavras(prazo: datetime, agora: datetime) -> str:
    """`amanhã 08h55` (ou `hoje 08h55`, ou `13/08 08h55`): a forma da agenda."""
    local = prazo.astimezone(BR)
    hoje = agora.astimezone(BR).date()
    if local.date() == hoje:
        return f"hoje {_hhmm(prazo)}"
    if local.date() == hoje + timedelta(days=1):
        return f"amanhã {_hhmm(prazo)}"
    return f"{local.strftime('%d/%m')} {_hhmm(prazo)}"


# --- a resposta ("1" / "2") volta pelo gancho do core -----------------------


def responder_pergunta_pos_call(db: Session, resposta: str, texto_bruto: str) -> str | None:
    """Gancho do core: `1` ou `2` chegando do WhatsApp do gestor.

    Devolve None SO quando eu nunca perguntei daquela call: aí a mensagem segue
    pro cerebro porteiro em vez de morrer calada. Pergunta minha que existiu e
    venceu tem resposta em texto, nunca None (ver `_tratar_resposta`).
    """
    try:
        return _tratar_resposta(db, resposta)
    except Exception as e:  # o core tambem protege, mas None aqui seria pior
        logger.exception("operador.iniciativas.resposta_erro erro=%s", e)
        return "Tentei tratar sua resposta e deu erro no meio. Nada foi executado."


def _tratar_resposta(db: Session, resposta: str) -> str | None:
    agora = _agora()
    hoje = agora.astimezone(BR).date()
    feitas = _perguntas_registradas(db, agora)
    abertas = [p for p in feitas if p.aberta(agora)]

    if not abertas:
        # Dois silencios que ate 12/08 eram um so, e so um deles esta certo:
        #   - "nunca perguntei nada dessa call" -> None, pra qualquer "1" solto
        #     continuar caindo no cerebro porteiro, que pergunta do que ele
        #     esta falando. Mexer nisso sequestra mensagem que nao e minha;
        #   - "perguntei e a janela venceu" -> TEXTO. Essa informacao so eu
        #     tenho, e devolver None ali fazia o sistema fingir que nao entendia
        #     uma resposta que ele mesmo tinha pedido.
        vencidas = [p for p in feitas if not p.aberta(agora)]
        if vencidas:
            return _texto_janela_vencida(vencidas, hoje)
        return None

    if len(abertas) > 1:
        # Duas calls quase juntas: chutar aqui marcaria no show do lead errado,
        # que dispara 6 cobrancas pra quem compareceu. Nunca chuta (mesma regra
        # do resolver): lista e pede o nome.
        # Com a janela indo ate 08h55 este ramo cai mais vezes (dois vereditos
        # do mesmo dia podem estar de pe ao mesmo tempo), e isso e o desenho,
        # nao um efeito colateral pra "otimizar" chutando a mais recente.
        # A saida sugerida ("fulano veio" / "fulano furou") e ENTENDIDA pelo
        # cerebro porteiro (`operador/porteiro.py`), que acha a call pelo nome e
        # abre a ficha. Antes dele, este era um beco sem saida: o sistema pedia
        # uma resposta que ele proprio nao sabia ler. Quem mexer no texto
        # confere o parser antes.
        linhas = "\n".join(_linha_da_call(p.call, hoje) for p in abertas)
        return (
            f"Tenho {len(abertas)} perguntas abertas e não sei de qual você falou.\n"
            f"{linhas}\n"
            f"{_como_responder_pelo_nome(abertas[0].call)}"
        )

    call = abertas[0].call
    if resposta == "1":
        return _marcar_realizada(db, call)
    return _abrir_ficha_no_show(db, call)


@dataclass(frozen=True)
class _PerguntaFeita:
    """Uma pergunta minha do ledger, ja com a call e o prazo dela do lado."""

    call: Call
    perguntada_em: datetime
    prazo: datetime

    def aberta(self, agora: datetime) -> bool:
        """A resposta dele ainda vale? (o prazo e o cron das 08h55, ver acima)"""
        return agora <= self.prazo


def _perguntas_registradas(db: Session, agora: datetime) -> list[_PerguntaFeita]:
    """Perguntas que fiz nos ultimos dias cujas calls continuam sem veredito.

    A "pergunta" nao e tabela nova: e a linha do ledger somada ao estado atual
    da call. Se o gestor marcou a call na tela no meio do caminho, ela deixa de
    existir sozinha, sem nada pra limpar.

    Quem responde "continua sem veredito?" e `_sem_veredito`, nunca o estado
    puro: uma call que o cron das 08h55 deixou em `no_show` sem tentativa
    nenhuma segue esperando ele, e o `2` dele ainda precisa achar essa call.

    Devolve ABERTAS E VENCIDAS juntas, com o prazo em cada uma: o corte largo
    aqui e o que permite ao caller separar "nunca perguntei" (silencio) de
    "perguntei e a janela fechou" (explicacao). O `ts >= desde` continua
    limitando a varredura do indice (categoria, ts), como todo consumo de ledger
    deste modulo.
    """
    desde = agora - timedelta(days=RESPOSTA_LEITURA_DIAS)
    try:
        linhas = db.execute(
            select(LogOperacao.alvo, LogOperacao.ts)
            .where(
                LogOperacao.categoria == "sistema",
                LogOperacao.acao == ACAO_PERGUNTA,
                LogOperacao.resultado == "ok",
                LogOperacao.ts >= desde,
            )
            .order_by(LogOperacao.ts.desc())
        ).all()
    except Exception as e:
        logger.exception("operador.iniciativas.perguntas_abertas_erro erro=%s", e)
        return []

    vistos: set[str] = set()
    feitas: list[_PerguntaFeita] = []
    for alvo, ts in linhas:
        if not alvo or alvo in vistos:
            continue
        vistos.add(alvo)
        try:
            call = db.get(Call, uuid_mod.UUID(alvo))
        except (ValueError, TypeError):
            continue
        except Exception as e:
            logger.exception("operador.iniciativas.call_ilegivel alvo=%s erro=%s", alvo, e)
            continue
        if call is None or not _sem_veredito(db, call):
            continue
        feitas.append(
            _PerguntaFeita(
                call=call,
                # A linha mais nova do alvo vence (a consulta vem em ts DESC e o
                # `vistos` corta o resto): e a pergunta que ele leu por ultimo.
                perguntada_em=_utc(ts) or agora,
                prazo=_prazo_da_resposta(call),
            )
        )
    feitas.sort(key=lambda p: _utc(p.call.data_hora) or agora, reverse=True)
    return feitas


def _texto_janela_vencida(vencidas: list[_PerguntaFeita], hoje: date) -> str:
    """A frase que faltava: a janela fechou, e este e o caminho que ainda abre.

    Duas coisas obrigatorias aqui, nesta ordem: dizer que NADA foi executado
    (ele acabou de mandar um `2`, e precisa saber que a cobranca nao ligou) e
    oferecer uma saida que o sistema saiba ler de verdade.
    """
    if len(vencidas) == 1:
        p = vencidas[0]
        nome = _nome(p.call.lead.nome if p.call.lead else None)
        return (
            "Sua resposta chegou depois da janela e eu não executei nada.\n"
            f"Perguntei às {_hhmm(p.perguntada_em)} sobre a call "
            f"{_quando_relativo(p.call.data_hora, hoje)} com {nome}.\n"
            f"{_como_responder_pelo_nome(p.call)}"
        )

    linhas = "\n".join(_linha_da_call(p.call, hoje) for p in vencidas)
    return (
        "Sua resposta chegou depois da janela das minhas perguntas e eu não "
        "executei nada.\n"
        f"{linhas}\n"
        f"{_como_responder_pelo_nome(vencidas[0].call)}"
    )


def _linha_da_call(call: Call, hoje: date) -> str:
    """`Fulana · call de ontem 20h`: uma call por linha, com o DIA junto.

    O dia nao e enfeite: a janela vai ate 08h55, entao de madrugada esta lista
    pode misturar a call de ontem com a de hoje, e "call das 20h" sozinho nao
    diria qual e qual.
    """
    return (
        f"{_nome(call.lead.nome if call.lead else None)} · "
        f"call {_quando_relativo(call.data_hora, hoje)}"
    )


def _como_responder_pelo_nome(call: Call) -> str:
    """A saida que o porteiro SABE ler, escrita com o nome do proprio lead.

    `operador/porteiro.py::_ler_sinal` entende "veio" e "furou", e o
    `_termo_e_so_nome` exige que toda palavra do termo esteja no nome
    cadastrado: por isso a sugestao usa o PRIMEIRO nome, que e o pedaco mais
    seguro. Lead sem nome utilizavel (ou com menos de 2 letras, que o
    `resolver._casa` ignora) manda pra tela em vez de sugerir uma frase que o
    sistema nao acharia: nunca oferecer saida que ele nao sabe ler e a regra que
    tirou esta feature do beco em que ela nasceu.
    """
    primeiro = _nome(call.lead.nome if call.lead else None).split(" ")[0].strip()
    if len(primeiro) < 2 or not primeiro[0].isalnum():
        return (
            "Esse lead está sem nome cadastrado, então por aqui eu não acho a call. "
            "Marque na tela."
        )
    return f'Me diga pelo nome: "{primeiro} veio" ou "{primeiro} furou".'


def _marcar_realizada(db: Session, call: Call) -> str:
    """Resposta `1`: executa NA HORA, sem ficha e sem `confirmo`.

    Por que esta e a unica acao do operador sem o rito do codigo de 4 letras:
      - O gestor acabou de responder uma pergunta de DUAS opcoes escrita pelo
        servidor. A intencao dele nao esta sendo interpretada, esta escrita.
      - O efeito e PARAR de mandar mensagem. Nenhum byte sai pro lead. O lado
        que nao manda mensagem sempre vence a ambiguidade (trava 9).
      - Pedir `confirmo` depois de um `1` treinaria o dedo a confirmar sem ler,
        que e exatamente o que o portao existe pra impedir na acao perigosa.

    A regra de negocio NAO mora aqui: quem marca e `acoes.marcar_realizada_agora`,
    que chama o mesmo caminho do botao da tela. O `resumo` que ela devolve vai
    direto pro WhatsApp. O caminho `2`, que MANDA mensagem pro lead, continua
    parando na ficha e esperando `confirmo CODIGO nome`.
    """
    nome = _nome(call.lead.nome if call.lead else None)
    modulo = _acoes()
    executar = getattr(modulo, "marcar_realizada_agora", None) if modulo else None
    if executar is None:
        logger.error("operador.iniciativas.marcar_realizada_indisponivel call=%s", call.id)
        return (
            f"Anotei que {nome} entrou, mas a ação de marcar call realizada não está "
            "disponível por aqui agora. Marque na tela pra parar a cadência."
        )

    r = executar(db, call.id, tipo="primeira", nome_lead=nome)
    registrar_log(
        "sistema", ACAO_RESPOSTA, alvo=str(call.id),
        resultado="ok" if getattr(r, "ok", False) else "erro",
        detalhe={"resposta": "1", "via": "marcar_realizada_agora"},
    )
    return getattr(r, "resumo", "") or "Não consegui marcar essa call. Confere na tela."


def _abrir_ficha_no_show(db: Session, call: Call) -> str:
    """Resposta `2`: NADA executa. Abre a ficha e devolve o texto dela.

    Essa e a acao que liga a regua de recuperacao: a primeira mensagem sai pro
    lead em cerca de um minuto. Por isso ela existe so como ficha, com
    validade curta e confirmacao que exige o nome junto do codigo (quem define
    isso e o verbo, nao este modulo).
    """
    verbo = _verbo(VERBOS_NO_SHOW)
    nome = _nome(call.lead.nome if call.lead else None)
    if verbo is None:
        return (
            f"Anotei que {nome} furou, mas a ação de marcar não compareceu não está "
            "disponível por aqui agora. Marque na tela pra ligar a recuperação."
        )

    # Ficha repetida nao vira ficha nova: se ele responder `2` duas vezes, ele
    # recebe de novo O MESMO codigo, senao ficariam duas fichas vivas pra mesma
    # call e o `confirmo` viraria loteria.
    existente = _ficha_viva(db, verbo, str(call.id))
    if existente is not None:
        return existente.ficha_texto

    try:
        ficha = portao.abrir_acao(
            db, verbo, payload=_payload_da_call(call), alvo_id=str(call.id),
        )
    except Exception as e:
        logger.exception("operador.iniciativas.abrir_no_show_erro call=%s erro=%s", call.id, e)
        # Mesmo motivo do porteiro: a resposta `2` da pergunta pos-call cai aqui,
        # e com o teto cheio ela virava uma frase muda. O portao ja tem a frase
        # que diz o motivo e ensina a sair (`confirmo` numa das abertas ou
        # `cancela`). Erro de banco continua na frase de sempre.
        return portao.texto_da_recusa(
            e,
            "Não consegui abrir a ficha agora, e não executei nada. "
            "Marque na tela se precisar ligar a recuperação.",
        )

    registrar_log(
        "sistema", ACAO_RESPOSTA, alvo=str(call.id), resultado="ok",
        detalhe={"resposta": "2", "verbo": verbo, "codigo": ficha.codigo, "fase": "ficha_aberta"},
    )
    return ficha.texto


def _ficha_viva(db: Session, verbo: str, alvo_id: str) -> AcaoPendente | None:
    """Ficha pendente do mesmo verbo pro mesmo alvo, se existir."""
    try:
        for acao in portao.listar_pendentes(db):
            if acao.verbo == verbo and (acao.alvo_id or "") == alvo_id:
                return acao
    except Exception as e:
        logger.exception("operador.iniciativas.ficha_viva_erro erro=%s", e)
    return None


# ===========================================================================
# (b) BOLETIM DAS 07h30
# ===========================================================================


def job_boletim() -> dict[str, Any]:
    """Cron 07h30 BR, TODOS os dias (decisao do gestor 06/08). Nunca levanta."""
    try:
        return _ciclo_boletim()
    except Exception as e:
        logger.exception("operador.iniciativas.boletim.erro_inesperado erro=%s", e)
        return {"erro": type(e).__name__}


def _ciclo_boletim() -> dict[str, Any]:
    if not _ligado():
        return {"skip": "operador desligado"}

    db = SessionLocal()
    try:
        if _calado(db):
            return {"skip": "canal trancado"}

        hoje = datetime.now(BR).date()
        chave = hoje.isoformat()
        # Um boletim por dia. O ledger sobrevive a restart, entao container que
        # sobe as 07h31 nao gera um segundo boletim.
        if _ja_registrado(db, ACAO_BOLETIM, chave, _agora() - timedelta(days=2)):
            return {"skip": "boletim de hoje ja saiu"}

        texto = montar_boletim(db, hoje)
        enviou = saida.responder(texto, contexto="boletim")
        registrar_log(
            "sistema", ACAO_BOLETIM, alvo=chave, resultado="ok" if enviou else "erro",
            detalhe={"linhas": len([l for l in texto.split("\n") if l.strip()])},
        )
        return {"enviado": enviou, "dia": chave}
    finally:
        db.close()


def montar_boletim(db: Session, hoje: date | None = None) -> str:
    """O dia inteiro em ate 12 linhas de conteudo. Formato do catalogo (2B).

    Regras do formato, todas do catalogo:
      - bloco zerado SOME (nunca imprime "0 alertas": zero nao e noticia);
      - dia vazio tem versao curta de duas linhas, mas SAI (boletim que some e
        indistinguivel de sistema morto);
      - teto de 12 linhas com conteudo, cortando primeiro a lista mais longa.
    """
    hoje = hoje or datetime.now(BR).date()
    ontem = hoje - timedelta(days=1)

    calls_hoje = _calls_do_dia(db, hoje)
    grupos = _grupos_das_calls(db, [c.id for c in calls_hoje])
    pendentes = _calls_sem_veredito(db, hoje)
    enviadas_ontem, falhas_ontem = _numeros_do_dia(db, ontem)
    chip_texto, chip_ok = _chip_linha(db)
    alertas_abertos = _alertas_abertos(db)
    desconhecidos = _desconhecidos(hoje, ontem)

    cabecalho = (
        f"{saida.PREFIXO_SISTEMA} Bom dia. Boletim de "
        f"{DIAS_SEMANA[hoje.weekday()]} {hoje.strftime('%d/%m')}"
    )

    dia_vazio = (
        not calls_hoje and not pendentes and chip_ok and alertas_abertos == 0
        and desconhecidos == 0
    )
    if dia_vazio:
        return (
            f"{cabecalho}\n"
            f"Nenhuma call hoje. Nada pendente. Chip online. "
            f"{_falhas(falhas_ontem)} ontem."
        )

    linhas_calls = [
        f"{_hhmm(c.data_hora)} {_nome(c.lead.nome if c.lead else None)}. "
        f"{_situacao_da_call(c, grupos.get(str(c.id)))}"
        for c in calls_hoje
    ]
    linhas_pend = [
        f"Call {_quando_relativo(c.data_hora, hoje)} com "
        f"{_nome(c.lead.nome if c.lead else None)} sem veredito."
        for c in pendentes
    ]

    # Bloco de numeros: fixo, e o que nunca pode ser cortado.
    numeros = [
        f"Ontem. {enviadas_ontem} {_plural(enviadas_ontem, 'mensagem saiu', 'mensagens sairam')}, "
        f"{_falhas(falhas_ontem)}.",
        chip_texto,
    ]
    if alertas_abertos:
        numeros.append(f"Alertas abertos. {alertas_abertos}")
    if desconhecidos:
        numeros.append(
            f"Números desconhecidos. {desconhecidos} "
            f"{_plural(desconhecidos, 'escreveu', 'escreveram')} e foram descartados"
        )

    # Promessa que o porteiro cumpre: nome solto vira a consulta `estado_da_call`
    # daquele lead (`operador/porteiro.py`, passo 4).
    rodape = "Pra abrir qualquer bloco, responda o nome dele."

    # ── teto de 12 linhas ────────────────────────────────────────────────
    # Fixas: cabecalho + bloco de numeros + rodape (+ o titulo de cada bloco
    # variavel que existir, + a frase final do bloco de pendencias).
    fixas = 1 + len(numeros) + 1
    fixas += 1  # titulo "Calls de hoje. N" ou a linha "Nenhuma call hoje."
    if pendentes:
        fixas += 2  # titulo + "Enquanto não tiver veredito..."
    vagas = max(0, BOLETIM_MAX_LINHAS - fixas)
    # A agenda de hoje ganha as vagas primeiro (e o que ele usa pra tocar o
    # dia); as pendencias ficam com o que sobrar, com pelo menos uma linha.
    reserva = 1 if linhas_pend else 0
    linhas_calls = _cortar(linhas_calls, max(0, vagas - reserva))
    linhas_pend = _cortar(linhas_pend, max(0, vagas - len(linhas_calls)))

    partes: list[str] = [cabecalho, ""]
    if calls_hoje:
        partes.append(f"Calls de hoje. {len(calls_hoje)}")
        partes.extend(linhas_calls)
    else:
        partes.append("Nenhuma call hoje.")
    partes.append("")
    # O TITULO sai mesmo se o corte tiver comido todas as linhas da lista: a
    # contagem ("Pendente de você. 3") e a parte que ele nao pode perder.
    if pendentes:
        partes.append(f"Pendente de você. {len(pendentes)}")
        partes.extend(linhas_pend)
        # Decisao do gestor 06/08: sem veredito, nada sai pro lead.
        partes.append("Enquanto não tiver veredito, nada sai pro lead.")
        partes.append("")
    partes.extend(numeros)
    partes.append("")
    partes.append(rodape)

    texto = "\n".join(partes)
    conteudo = len([l for l in partes if l.strip()])
    if conteudo > BOLETIM_MAX_LINHAS:
        logger.warning(
            "operador.iniciativas.boletim_acima_do_teto linhas=%d teto=%d",
            conteudo, BOLETIM_MAX_LINHAS,
        )
    return texto


def _cortar(itens: list[str], vagas: int) -> list[str]:
    """Encaixa a lista nas vagas, sempre dizendo quantos ficaram de fora.

    Com uma vaga so, o primeiro item ainda sai (e o mais urgente da lista) com
    o resto contado na mesma linha: uma linha que so diz "tem mais" gasta o
    teto sem informar nada.
    """
    if vagas <= 0 or not itens:
        return []
    if len(itens) <= vagas:
        return itens
    if vagas == 1:
        return [f"{itens[0].rstrip('.')}, e mais {len(itens) - 1}."]
    mostrados = itens[: vagas - 1]
    return mostrados + [f"e mais {len(itens) - len(mostrados)}."]


def _calls_do_dia(db: Session, dia: date) -> list[Call]:
    """Agenda do dia (fuso de Brasilia), sem as canceladas."""
    inicio, fim = _janela_do_dia(dia)
    try:
        return list(
            db.scalars(
                select(Call)
                .where(
                    Call.data_hora >= inicio,
                    Call.data_hora < fim,
                    Call.estado != "cancelada",
                    Call.origem_registro == "nous",
                )
                .order_by(Call.data_hora.asc())
            )
        )
    except Exception as e:
        logger.exception("operador.iniciativas.calls_do_dia_erro erro=%s", e)
        return []


def _grupos_das_calls(db: Session, call_ids: list[Any]) -> dict[str, GrupoWhatsapp]:
    """Grupo de cada call numa consulta so (nada de N+1 no boletim)."""
    if not call_ids:
        return {}
    try:
        grupos = db.scalars(
            select(GrupoWhatsapp).where(GrupoWhatsapp.call_id.in_(call_ids))
        )
        return {str(g.call_id): g for g in grupos}
    except Exception as e:
        logger.exception("operador.iniciativas.grupos_erro erro=%s", e)
        return {}


def _situacao_da_call(call: Call, grupo: GrupoWhatsapp | None) -> str:
    """Uma frase curta de prontidao. Fato, nunca estatistica inventada."""
    if call.estado == "call_realizada":
        return "já marcada como realizada"
    if call.estado == "no_show":
        return "marcada como não compareceu"
    if call.envios_pausados_em is not None:
        return "envios pausados por você"
    if grupo is None:
        return "sem grupo ainda"
    if grupo.entrou_em is None:
        return "não entrou no grupo, risco de furo"
    if call.estado == "confirmada":
        return "confirmado"
    if call.estado == "ambigua":
        return "resposta ambígua, confirme na mão"
    if call.estado == "sem_resposta":
        return "sem resposta no grupo, risco de furo"
    return "no grupo, ainda sem confirmar"


def _calls_sem_veredito(db: Session, hoje: date) -> list[Call]:
    """Calls que ja aconteceram e continuam sem veredito (o que so ele resolve).

    Duas formas de estar sem veredito, e a segunda e a que mais importa:
      - estado ainda pre-call: a call passou e ninguem tocou nela;
      - `no_show` com ZERO tentativa: e a marca que o cron das 08h55 deixa
        quando marca a metrica e nao cobra o lead (veredito obrigatorio).

    Sem a segunda metade, justamente a call que o sistema ja travou esperando
    ele sumiria do bloco "Pendente de voce" pra sempre: o cron do dia seguinte
    tambem nao pega (`detectar_no_shows` so olha estado pre-call), a ficha
    vence, e a promessa "Enquanto nao tiver veredito, nada sai pro lead" vira
    uma call parada em silencio. Era o buraco de 06/08.
    """
    inicio_hoje, _ = _janela_do_dia(hoje)
    limite = inicio_hoje - timedelta(days=BOLETIM_PENDENTE_DIAS)
    try:
        return list(
            db.scalars(
                select(Call)
                .where(
                    Call.data_hora < inicio_hoje,
                    Call.data_hora >= limite,
                    or_(
                        Call.estado.notin_(ESTADOS_SEM_PERGUNTA),
                        _condicao_aguardando_veredito(),
                    ),
                    # Call retroativa nasce no estado final e nunca teve
                    # cadencia: ela e `no_show` com zero tentativa por
                    # natureza, e nao esta esperando veredito nenhum.
                    Call.origem_registro == "nous",
                )
                .order_by(Call.data_hora.desc())
            )
        )
    except Exception as e:
        logger.exception("operador.iniciativas.pendentes_erro erro=%s", e)
        return []


def _numeros_do_dia(db: Session, dia: date) -> tuple[int, int]:
    """(mensagens que sairam, falhas definitivas) no dia, fuso de Brasilia.

    Falha = envio que esgotou as tentativas e NAO vai mais ser tentado (macro
    ou tentativa de remarcacao). Retentativa que deu certo depois nao e falha,
    e o gestor nao precisa saber dela.
    """
    inicio, fim = _janela_do_dia(dia)
    enviadas = 0
    falhas = 0
    try:
        enviadas = db.scalar(
            select(sa_func.count(Mensagem.id)).where(
                Mensagem.direcao == "outbound",
                Mensagem.enviado_em_wpp >= inicio,
                Mensagem.enviado_em_wpp < fim,
            )
        ) or 0
    except Exception as e:
        logger.exception("operador.iniciativas.contagem_mensagens_erro erro=%s", e)
    try:
        falhas = (
            db.scalar(
                select(sa_func.count(MacroAgendada.id)).where(
                    MacroAgendada.estado == "falhou",
                    MacroAgendada.updated_at >= inicio,
                    MacroAgendada.updated_at < fim,
                )
            ) or 0
        ) + (
            db.scalar(
                select(sa_func.count(TentativaRemarcacao.id)).where(
                    TentativaRemarcacao.estado == "falhou",
                    TentativaRemarcacao.updated_at >= inicio,
                    TentativaRemarcacao.updated_at < fim,
                )
            ) or 0
        )
    except Exception as e:
        logger.exception("operador.iniciativas.contagem_falhas_erro erro=%s", e)
    return int(enviadas), int(falhas)


def _chip_linha(db: Session) -> tuple[str, bool]:
    """("Chip. online", True) ou ("Chip. fora do ar desde 14h02", False).

    Duas fontes de proposito: o alerta no banco (sobrevive a restart) e o
    estado de memoria do chip_monitor (mais fresco, atualizado a cada 30s).
    Basta uma delas acusar queda pra linha dizer que caiu.
    """
    alerta = None
    try:
        alerta = db.scalar(
            select(AlertaHumano)
            .where(
                AlertaHumano.tipo == "chip_desconectado",
                AlertaHumano.resolvido_em.is_(None),
            )
            .order_by(AlertaHumano.created_at.desc())
            .limit(1)
        )
    except Exception as e:
        logger.exception("operador.iniciativas.chip_alerta_erro erro=%s", e)

    monitor: dict[str, Any] = {}
    try:
        monitor = chip_monitor.get_estado_monitor() or {}
    except Exception as e:
        logger.exception("operador.iniciativas.chip_monitor_erro erro=%s", e)

    desde = _quando_caiu(alerta) or _parse_iso(monitor.get("offline_desde"))
    if alerta is None and desde is None:
        return "Chip. online", True
    if desde is None:
        return "Chip. fora do ar", False
    return f"Chip. fora do ar desde {_hhmm(desde)}", False


def _alertas_abertos(db: Session) -> int:
    try:
        return int(
            db.scalar(
                select(sa_func.count(AlertaHumano.id)).where(
                    AlertaHumano.resolvido_em.is_(None)
                )
            ) or 0
        )
    except Exception as e:
        logger.exception("operador.iniciativas.alertas_erro erro=%s", e)
        return 0


def _desconhecidos(hoje: date, ontem: date) -> int:
    """Numeros nao autorizados que escreveram (trava 1: no maximo 1 aviso/dia).

    Contador de MEMORIA do core: numero desconhecido morre antes de qualquer
    INSERT, entao estranho nunca escreve no banco. Somo ontem + hoje porque o
    boletim das 07h30 fala do dia que passou, e madrugada e dia novo.
    """
    try:
        return core.contador_desconhecidos(ontem.isoformat()) + core.contador_desconhecidos(
            hoje.isoformat()
        )
    except Exception as e:
        logger.exception("operador.iniciativas.desconhecidos_erro erro=%s", e)
        return 0


# ===========================================================================
# (c) AVISO DE QUEBRA (consolidado, com fechamento obrigatorio)
# ===========================================================================


@dataclass
class _Incidente:
    """Um incidente vivo. Estado de memoria, reidratado do ledger no boot."""

    grupo: str
    detectado_em: datetime
    avisado_em: datetime | None = None
    insistido_em: datetime | None = None
    alertas: int = 0
    tentativas_fechamento: int = 0
    # Carimbo do sintoma mais NOVO. E o marco contra o qual a recuperacao e
    # medida: envio que deu certo depois do ultimo erro prova que voltou.
    ultimo_erro_em: datetime | None = None
    # Quando os sintomas sumiram da lista de alertas abertos. Sumir NAO e
    # sinonimo de consertar (pode ter sido faxina manual), entao daqui comeca a
    # contagem da espera pela prova (INCIDENTE_ESPERA_PROVA_MIN).
    sem_sintoma_desde: datetime | None = None


_incidentes: dict[str, _Incidente] = {}
_reidratado = False
# Ate quando as falhas de envio ja foram contadas dentro do incidente do chip.
# Falha de envio durante queda de chip e SINTOMA, nao incidente novo.
_envios_absorvidos_ate: datetime | None = None


def job_incidentes() -> dict[str, Any]:
    """Job de 2 em 2 min: abre, insiste uma vez e fecha. Nunca levanta."""
    try:
        return _ciclo_incidentes()
    except Exception as e:
        logger.exception("operador.iniciativas.incidente.erro_inesperado erro=%s", e)
        return {"erro": type(e).__name__}


def _ciclo_incidentes() -> dict[str, Any]:
    global _envios_absorvidos_ate

    if not _ligado():
        return {"skip": "operador desligado"}

    db = SessionLocal()
    try:
        if _calado(db):
            return {"skip": "canal trancado"}

        _reidratar(db)
        agora = _agora()
        por_grupo = _incidentes_abertos(db, agora)

        # Queda de chip ENGOLE as falhas de envio: enquanto o chip esta fora,
        # toda macro que falha e sintoma da mesma causa. Uma mensagem por
        # incidente, nunca uma por sintoma.
        if "chip" in por_grupo:
            _envios_absorvidos_ate = agora
            por_grupo.pop("envios", None)

        abertos = 0
        fechados = 0
        for grupo, alertas in por_grupo.items():
            if _abrir_ou_insistir(db, grupo, alertas, agora):
                abertos += 1
        for grupo in [g for g in list(_incidentes) if g not in por_grupo]:
            if _fechar(db, grupo, agora):
                fechados += 1

        return {"grupos_abertos": list(por_grupo), "avisados": abertos, "fechados": fechados}
    finally:
        db.close()


def _incidentes_abertos(db: Session, agora: datetime) -> dict[str, list[AlertaHumano]]:
    """Alertas abertos agrupados por CAUSA (chip / envios), SO os recentes.

    O horizonte (`INCIDENTE_JANELA_ALERTA_H`) e o que impede um alerta velho de
    virar o comeco de um incidente de hoje. Alerta de `falha_envio_*` nao morre
    sozinho: ele fica aberto ate um humano resolver na tela, e um esquecido de
    30 dias atras dizia ao sistema que o incidente "comecou ha 30 dias".

    A excecao (`TIPOS_QUE_MORREM_SOZINHOS`) e igualmente importante: o alerta de
    chip se resolve sozinho quando o chip volta, entao ele so esta aberto se o
    problema for agora, e cortar por idade mataria o acompanhamento de uma
    queda longa exatamente no meio dela.
    """
    corte = agora - timedelta(hours=INCIDENTE_JANELA_ALERTA_H)
    try:
        alertas = list(
            db.scalars(
                select(AlertaHumano)
                .where(
                    AlertaHumano.resolvido_em.is_(None),
                    AlertaHumano.tipo.in_(TIPOS_DE_INCIDENTE),
                    or_(
                        AlertaHumano.tipo.in_(TIPOS_QUE_MORREM_SOZINHOS),
                        AlertaHumano.created_at >= corte,
                    ),
                )
                .order_by(AlertaHumano.created_at.asc())
            )
        )
    except Exception as e:
        logger.exception("operador.iniciativas.alertas_incidente_erro erro=%s", e)
        return {}

    por_grupo: dict[str, list[AlertaHumano]] = {}
    for alerta in alertas:
        grupo = _grupo_do_tipo(alerta.tipo)
        if grupo is None:
            continue
        if not _dentro_do_horizonte(alerta, corte, agora):
            continue
        if grupo == "envios" and _envios_absorvidos_ate is not None:
            nascido = _utc(alerta.created_at) or agora
            if nascido <= _envios_absorvidos_ate:
                continue  # ja foi contado no fechamento do incidente do chip
        por_grupo.setdefault(grupo, []).append(alerta)
    return por_grupo


def _grupo_do_tipo(tipo: str) -> str | None:
    for grupo, tipos in GRUPOS_INCIDENTE.items():
        if tipo in tipos:
            return grupo
    return None


def _dentro_do_horizonte(alerta: AlertaHumano, corte: datetime, agora: datetime) -> bool:
    """Este alerta e sintoma de AGORA? A mesma regra que a consulta ja aplica.

    Repetida aqui de proposito, e nao por esquecimento: e a unica linha que
    consegue provar a regra sem um Postgres na frente (o teste do horizonte
    entrega o alerta velho na mao e exige que ele nao entre). Uma consulta
    reescrita amanha sem o corte nao consegue mais reabrir o buraco calada.
    """
    if alerta.tipo in TIPOS_QUE_MORREM_SOZINHOS:
        return True
    return (_utc(alerta.created_at) or agora) >= corte


def _abrir_ou_insistir(
    db: Session, grupo: str, alertas: list[AlertaHumano], agora: datetime,
) -> bool:
    """Abre o incidente depois dos 10 min de consolidacao; insiste UMA vez."""
    nasceu = min((_quando_caiu(a) or _utc(a.created_at) or agora) for a in alertas)
    inc = _incidentes.get(grupo)
    if inc is None:
        inc = _Incidente(grupo=grupo, detectado_em=nasceu)
        _incidentes[grupo] = inc
        logger.warning(
            "operador.iniciativas.incidente_detectado grupo=%s desde=%s alertas=%d",
            grupo, nasceu.isoformat(), len(alertas),
        )
    # O `min` so consegue voltar ate o horizonte (`_incidentes_abertos` nao
    # entrega alerta velho), entao ele deixou de ser a porta pelos 30 dias.
    inc.detectado_em = min(inc.detectado_em, nasceu)
    inc.alertas = len(alertas)
    inc.ultimo_erro_em = max(
        (_quando_caiu(a) or _utc(a.created_at) or agora) for a in alertas
    )
    # Sintoma de volta: a espera pela prova de conserto recomeca do zero.
    inc.sem_sintoma_desde = None

    if inc.avisado_em is None:
        # Espera de 10 min: da tempo dos sintomas chegarem juntos e da
        # recuperacao automatica resolver sozinha (chip volta em 3 min = ele
        # nunca fica sabendo, e esta certo).
        if agora - inc.detectado_em < timedelta(minutes=INCIDENTE_ESPERA_MIN):
            return False
        texto = _texto_abertura(db, grupo, inc, alertas, agora)
        enviou = saida.responder(texto, contexto=f"incidente_{grupo}")
        registrar_log(
            "sistema", ACAO_INCIDENTE, alvo=grupo, resultado="ok" if enviou else "erro",
            detalhe={
                "fase": "abertura",
                "detectado_em": inc.detectado_em.isoformat(),
                "alertas": inc.alertas,
            },
        )
        if enviou:
            inc.avisado_em = agora
        return enviou

    if inc.insistido_em is None and agora - inc.avisado_em >= timedelta(
        minutes=INCIDENTE_INSISTE_MIN
    ):
        minutos = int((agora - inc.detectado_em).total_seconds() // 60)
        texto = (
            f"{saida.PREFIXO_SISTEMA} Continua quebrado. "
            f"{_rotulo_grupo(grupo)} há {texto_humano.duracao(minutos)}.\n"
            f"{_linha_presas(db, agora)}\n"
            "Não insisto mais. Te aviso quando voltar."
        )
        enviou = saida.responder(texto, contexto=f"incidente_{grupo}_insiste")
        registrar_log(
            "sistema", ACAO_INCIDENTE, alvo=grupo, resultado="ok" if enviou else "erro",
            detalhe={"fase": "insistencia", "minutos": minutos},
        )
        if enviou:
            inc.insistido_em = agora
    return False


def _recuperacao_comprovada(
    db: Session, grupo: str, inc: _Incidente, agora: datetime,
) -> bool:
    """O MUNDO melhorou? (nao: "a lista de alertas esvaziou").

    O defeito que isto conserta (10/08/2026): as 10h35 os 102 alertas abertos
    foram resolvidos em lote, pelo endpoint oficial, a pedido do gestor. As
    10h40 o sistema anunciou "as falhas de envio pararam". Nada tinha parado:
    o que parou foi a CONSULTA de encontrar alerta. Anunciar conserto sem
    conserto e a forma mais rapida de o dono deixar de acreditar no canal, e
    ele precisa acreditar no canal as 03h da manha.

    Prova aceita, por causa:
      - chip: o chip esta online (a mesma leitura de duas fontes do boletim,
        alerta no banco + estado do monitor);
      - envios: saiu mensagem DEPOIS do ultimo erro do incidente. Enquanto
        nada sai, ninguem pode dizer que o envio voltou.

    Erro de leitura devolve False: sem prova, nao se anuncia nada.
    """
    if grupo == "chip":
        _, chip_ok = _chip_linha(db)
        return chip_ok

    marco = inc.ultimo_erro_em or inc.detectado_em
    try:
        achou = db.scalar(
            select(Mensagem.id)
            .where(
                Mensagem.direcao == "outbound",
                Mensagem.enviado_em_wpp > marco,
            )
            .limit(1)
        )
    except Exception as e:
        logger.exception("operador.iniciativas.prova_envio_erro grupo=%s erro=%s", grupo, e)
        return False
    return achou is not None


def _fechar(db: Session, grupo: str, agora: datetime) -> bool:
    """Fechamento OBRIGATORIO: quem avisou que quebrou tem que avisar que voltou.

    Aviso de quebra sem fechamento e pior que nao avisar: ele fica o dia
    inteiro sem saber se o sistema voltou, e da proxima vez ignora o aviso.

    Mas fechar exige PROVA (`_recuperacao_comprovada`). Sem prova o incidente
    fica de pe esperando, e depois de `INCIDENTE_ESPERA_PROVA_MIN` e ARQUIVADO
    com um texto que diz a verdade: os alertas sumiram da lista, o conserto nao
    apareceu. Arquivar tambem devolve a chave do grupo, senao um incidente
    zumbi na memoria calaria o proximo aviso de verdade da mesma causa.
    """
    global _envios_absorvidos_ate

    inc = _incidentes.get(grupo)
    if inc is None:
        return False
    if inc.avisado_em is None:
        # Morreu antes dos 10 min de consolidacao: ele nunca soube que quebrou,
        # entao nao existe o que fechar (era exatamente pra isso que a espera
        # de 10 minutos servia).
        _incidentes.pop(grupo, None)
        logger.info("operador.iniciativas.incidente_resolvido_sem_aviso grupo=%s", grupo)
        return False

    if inc.sem_sintoma_desde is None:
        inc.sem_sintoma_desde = agora

    if not _recuperacao_comprovada(db, grupo, inc, agora):
        if agora - inc.sem_sintoma_desde >= timedelta(minutes=INCIDENTE_ESPERA_PROVA_MIN):
            _arquivar(db, grupo, inc, agora)
        return False

    texto = _texto_fechamento(db, grupo, inc, agora)
    enviou = saida.responder(texto, contexto=f"incidente_{grupo}_fim")
    registrar_log(
        "sistema", ACAO_INCIDENTE, alvo=grupo, resultado="ok" if enviou else "erro",
        detalhe={
            "fase": "fechamento" if enviou else "fechamento_falhou",
            "minutos": int((agora - inc.detectado_em).total_seconds() // 60),
        },
    )
    if enviou:
        _incidentes.pop(grupo, None)
        if grupo == "chip":
            # As falhas que ja estavam abertas foram contadas no fechamento:
            # elas nao podem virar um incidente novo no proximo ciclo.
            _envios_absorvidos_ate = agora
        return True

    inc.tentativas_fechamento += 1
    if inc.tentativas_fechamento >= INCIDENTE_MAX_TENTATIVAS_FECHAMENTO:
        _incidentes.pop(grupo, None)
        logger.error(
            "operador.iniciativas.fechamento_desistiu grupo=%s tentativas=%d "
            "(o gestor ficou sem o aviso de que voltou)",
            grupo, inc.tentativas_fechamento,
        )
    return False


def _arquivar(db: Session, grupo: str, inc: _Incidente, agora: datetime) -> None:
    """Encerra um incidente que NAO teve conserto comprovado. Fala uma vez so.

    O caso tipico e faxina administrativa: alguem resolveu os alertas na tela.
    Isso nao e um incidente que acabou, e um incidente que foi arquivado, e o
    texto tem que dizer isso com essas palavras. Prometer "voltou" sem prova e
    exatamente o defeito que originou este caminho.

    A linha `fase='arquivado'` no ledger e o que impede o incidente de
    ressuscitar no proximo restart (`_reidratar` a trata como fechamento).
    """
    minutos = max(1, int((agora - inc.detectado_em).total_seconds() // 60))
    if grupo == "chip":
        assunto = "a queda do chip"
        falta = "o chip ainda não deu sinal de que voltou"
    else:
        assunto = "as falhas de envio"
        falta = "nenhuma mensagem saiu depois do último erro"
    texto = (
        f"{saida.PREFIXO_SISTEMA} Parei de acompanhar {assunto}.\n"
        f"Os alertas saíram da lista (alguém resolveu na mão), mas {falta}, "
        "então eu não posso dizer que voltou a funcionar.\n"
        f"Estava aberto fazia {texto_humano.duracao(minutos)}. "
        "Se quebrar de novo, eu aviso do zero."
    )
    enviou = saida.responder(texto, contexto=f"incidente_{grupo}_arquivado")
    registrar_log(
        "sistema", ACAO_INCIDENTE, alvo=grupo, resultado="ok" if enviou else "erro",
        detalhe={"fase": "arquivado", "minutos": minutos},
    )
    _incidentes.pop(grupo, None)
    logger.warning(
        "operador.iniciativas.incidente_arquivado grupo=%s minutos=%d avisado=%s "
        "(alertas resolvidos sem prova de conserto)",
        grupo, minutos, enviou,
    )


def _texto_abertura(
    db: Session, grupo: str, inc: _Incidente, alertas: list[AlertaHumano], agora: datetime,
) -> str:
    if grupo == "chip":
        linhas = [
            f"{saida.PREFIXO_SISTEMA} Chip caiu às {_hhmm(inc.detectado_em)}",
        ]
        tentativas = _restarts_hoje()
        if tentativas:
            linhas.append(
                f"Já tentei reiniciar {tentativas} "
                f"{_plural(tentativas, 'vez', 'vezes')} hoje, sem sucesso."
            )
        else:
            linhas.append("Ele tenta reconectar sozinho.")
        linhas.append(_linha_presas(db, agora))
        linhas.append("Nada foi perdido. Sai tudo sozinho quando o chip voltar.")
        linhas.append("Te aviso quando voltar.")
        return "\n".join(linhas)

    n = len(alertas)
    ultimo = alertas[-1]
    motivo = (ultimo.payload or {}).get("motivo") if isinstance(ultimo.payload, dict) else None
    # Duas faxinas, nesta ordem e por motivos diferentes: `sem_jargao` tira id e
    # nome de coluna (o motivo nasce de um log, e log e escrito pra
    # programador); `citar` e a trava 5 de sempre (uma linha, sem `[Nous]`
    # falso). Nenhuma das duas toca o motivo salvo no banco.
    return (
        f"{saida.PREFIXO_SISTEMA} {n} {_plural(n, 'envio falhou', 'envios falharam')} "
        f"de vez desde {_hhmm(inc.detectado_em)}\n"
        "O chip está online, então não é queda: é falha de envio.\n"
        f"Último motivo. {saida.citar(texto_humano.sem_jargao(motivo))}\n"
        "Isso não sai sozinho. Confere na tela."
    )


def _texto_fechamento(db: Session, grupo: str, inc: _Incidente, agora: datetime) -> str:
    minutos = max(1, int((agora - inc.detectado_em).total_seconds() // 60))
    enviadas, falhas = _movimento_desde(db, inc.detectado_em, agora)
    quanto = texto_humano.duracao(minutos)

    if grupo == "chip":
        linhas = [
            f"{saida.PREFIXO_SISTEMA} Chip voltou às {_hhmm(agora)}. "
            f"Ficou {quanto} fora.",
            f"Saiu tudo que estava preso: {enviadas} "
            f"{_plural(enviadas, 'mensagem', 'mensagens')}, {_falhas(falhas)}.",
        ]
    else:
        linhas = [
            f"{saida.PREFIXO_SISTEMA} As falhas de envio pararam às {_hhmm(agora)}. "
            f"Duraram {quanto}.",
            f"Nesse intervalo saíram {enviadas} "
            f"{_plural(enviadas, 'mensagem', 'mensagens')} e {_falhas(falhas)} de vez.",
        ]
    atrasada = _linha_fila_atrasada(db, agora)
    if atrasada:
        # Honestidade: "saiu tudo" so pode ser dito quando saiu tudo mesmo.
        linhas.append(atrasada)
    return "\n".join(linhas)


def _linha_fila_atrasada(db: Session, agora: datetime) -> str:
    """"Ainda tem 2 mensagens passadas da hora na fila (Bruna, Adriane)." ou "".

    Devolve string vazia quando nao ha nada atrasado de verdade: e a unica
    forma de "saiu tudo" continuar significando alguma coisa.
    """
    total, nomes = _presas(db, agora)
    if not total:
        return ""
    return (
        f"Ainda tem {total} "
        f"{_plural(total, 'mensagem passada', 'mensagens passadas')} da hora na fila"
        f"{_de_quem(nomes)}."
    )


def _linha_presas(db: Session, agora: datetime) -> str:
    total, nomes = _presas(db, agora)
    if not total:
        return "Nada na fila passou da hora ainda."
    return (
        f"Travado por isso. {total} "
        f"{_plural(total, 'mensagem já passou', 'mensagens já passaram')} da hora"
        f"{_de_quem(nomes)}."
    )


def _de_quem(nomes: list[str]) -> str:
    """` (Bruna, Adriane e mais 2)`, ou vazio quando nao sei de quem e.

    Numero sem dono nao vira acao: "12 mensagens atrasadas" nao diz em quem
    tocar, "atrasadas da Bruna e da Adriane" diz.
    """
    if not nomes:
        return ""
    if len(nomes) <= MAX_NOMES_NA_LINHA:
        return f" ({', '.join(nomes)})"
    mostrados = nomes[:MAX_NOMES_NA_LINHA]
    return f" ({', '.join(mostrados)} e mais {len(nomes) - len(mostrados)})"


def _condicoes_de_fila_viva() -> list[Any]:
    """Filtros que separam fila ATRASADA de fila que nunca vai sair.

    Achado de 12/08/2026: a linha "Ainda tem 12 mensagens passadas da hora na
    fila" contava 16 tentativas de remarcacao de 3 calls com `envios_pausados_em`
    preenchido (uma delas pausada desde 30/07). Envio pausado nao sai NUNCA
    enquanto ninguem retomar, entao aquilo nao era fila atrasada: era um numero
    que so cresce e ensina o dono a ignorar o aviso. Mesma coisa pra call
    terminal (realizada ou cancelada), cuja fila pendente e lixo historico.

    NAO filtra `agente_desativado_em` de proposito: esse botao desliga so o
    agente conversacional; macro, lembrete e remarcacao continuam saindo, entao
    a fila dessas calls esta atrasada de verdade.
    """
    return [
        Call.envios_pausados_em.is_(None),
        Call.estado.notin_(ESTADOS_TERMINAIS_NAO_DISPARA),
    ]


def _presas(db: Session, agora: datetime) -> tuple[int, list[str]]:
    """(quantas, de quem) mensagens pendentes cujo horario ja passou.

    Conta macro + tentativa de remarcacao, sempre pela call viva (ver
    `_condicoes_de_fila_viva`).

    Nao afirma a causa: uma macro pode estar parada esperando o lead entrar no
    grupo, nao o chip. A frase por cima diz "passou da hora", que e fato.
    """
    total = 0
    nomes: list[str] = []
    vistos: set[str] = set()
    for tabela in (MacroAgendada, TentativaRemarcacao):
        try:
            linhas = db.execute(
                select(Lead.nome, sa_func.count(tabela.id))
                .join(Call, Call.id == tabela.call_id)
                .join(Lead, Lead.id == Call.lead_id)
                .where(
                    tabela.estado == "pendente",
                    tabela.previsto_para <= agora,
                    *_condicoes_de_fila_viva(),
                )
                .group_by(Lead.nome)
            ).all()
        except Exception as e:
            logger.exception(
                "operador.iniciativas.presas_erro tabela=%s erro=%s",
                tabela.__name__, e,
            )
            continue
        for nome, quantas in linhas:
            total += int(quantas or 0)
            limpo = _nome(nome)
            if limpo not in vistos:
                vistos.add(limpo)
                nomes.append(limpo)
    return total, nomes


def _movimento_desde(db: Session, inicio: datetime, fim: datetime) -> tuple[int, int]:
    """(mensagens que sairam, falhas definitivas) entre dois instantes."""
    enviadas = 0
    falhas = 0
    try:
        enviadas = int(
            db.scalar(
                select(sa_func.count(Mensagem.id)).where(
                    Mensagem.direcao == "outbound",
                    Mensagem.enviado_em_wpp >= inicio,
                    Mensagem.enviado_em_wpp <= fim,
                )
            ) or 0
        )
        falhas = int(
            db.scalar(
                select(sa_func.count(MacroAgendada.id)).where(
                    MacroAgendada.estado == "falhou",
                    MacroAgendada.updated_at >= inicio,
                    MacroAgendada.updated_at <= fim,
                )
            ) or 0
        )
    except Exception as e:
        logger.exception("operador.iniciativas.movimento_erro erro=%s", e)
    return enviadas, falhas


def _rotulo_grupo(grupo: str) -> str:
    return "Chip fora do ar" if grupo == "chip" else "Envios falhando"


def _restarts_hoje() -> int:
    try:
        return int((chip_monitor.get_estado_monitor() or {}).get("restarts_hoje") or 0)
    except Exception as e:
        logger.exception("operador.iniciativas.restarts_erro erro=%s", e)
        return 0


def _quando_caiu(alerta: AlertaHumano | None) -> datetime | None:
    """Inicio real do problema: `offline_desde` do payload, senao o created_at.

    O alerta de chip nasce 10 minutos DEPOIS da queda (e o desenho do
    chip_monitor). Usar o created_at diria a hora errada pro gestor.
    """
    if alerta is None:
        return None
    payload = alerta.payload if isinstance(alerta.payload, dict) else {}
    return _parse_iso(payload.get("offline_desde")) or _utc(alerta.created_at)


def _parse_iso(valor: Any) -> datetime | None:
    if not isinstance(valor, str) or not valor.strip():
        return None
    try:
        return _utc(datetime.fromisoformat(valor))
    except ValueError:
        return None


def _reidratar(db: Session) -> None:
    """Reconstroi os incidentes vivos a partir do ledger, uma vez por processo.

    Sem isto, um restart do container no meio de uma queda apagaria a memoria
    do incidente e o FECHAMENTO nunca sairia: ele ficaria esperando pra sempre
    um "voltou" que ninguem ia mandar.
    """
    global _reidratado
    if _reidratado:
        return
    _reidratado = True
    try:
        desde = _agora() - timedelta(days=7)
        linhas = db.execute(
            select(LogOperacao.alvo, LogOperacao.ts, LogOperacao.detalhe)
            .where(
                LogOperacao.categoria == "sistema",
                LogOperacao.acao == ACAO_INCIDENTE,
                LogOperacao.resultado == "ok",
                LogOperacao.ts >= desde,
            )
            .order_by(LogOperacao.ts.asc())
        ).all()
    except Exception as e:
        logger.exception("operador.iniciativas.reidratar_erro erro=%s", e)
        return

    for alvo, ts, detalhe in linhas:
        if not alvo:
            continue
        dados = detalhe if isinstance(detalhe, dict) else {}
        fase = dados.get("fase")
        carimbo = _utc(ts) or _agora()
        if fase == "abertura":
            _incidentes[alvo] = _Incidente(
                grupo=alvo,
                detectado_em=_parse_iso(dados.get("detectado_em")) or carimbo,
                avisado_em=carimbo,
                alertas=int(dados.get("alertas") or 0),
            )
        elif fase == "insistencia" and alvo in _incidentes:
            _incidentes[alvo].insistido_em = carimbo
        elif fase in ("fechamento", "arquivado"):
            # Arquivado conta como encerrado: o gestor ja ouviu a ultima
            # palavra sobre esse incidente. Sem esta linha, um restart
            # ressuscitaria o incidente arquivado e ele ouviria tudo de novo.
            _incidentes.pop(alvo, None)

    if _incidentes:
        logger.warning(
            "operador.iniciativas.incidente_reidratado grupos=%s (fechamento continua devido)",
            sorted(_incidentes),
        )


# ---------------------------------------------------------------------------
# Registro do gancho: acontece no IMPORT deste modulo (main.py importa no boot)
# ---------------------------------------------------------------------------

# O core guarda UM gancho de pergunta aberta: quem registra por ultimo vence.
# Se algum dia dois modulos registrarem, o segundo apaga o primeiro EM
# SILENCIO, e o `1` do gestor deixaria de marcar a call sem ninguem perceber.
# Este aviso existe pra que isso apareca no log do boot, nao em producao.
if getattr(core, "_gancho_pergunta_aberta", None) is not None:
    logger.error(
        "operador.iniciativas.gancho_ja_registrado outro modulo registrou a pergunta "
        "aberta antes: o registro das iniciativas vai substituir o dele"
    )
core.registrar_gancho_pergunta_aberta(responder_pergunta_pos_call)
