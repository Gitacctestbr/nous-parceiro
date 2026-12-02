"""O PORTAO: nada que o operador faz acontece sem uma ficha confirmada.

Em uma frase: **o servidor escreve a ficha, o gestor le, o gestor digita
`confirmo CODIGO`, e so entao o verbo executa.** Silencio nunca executa.

Por que o portao existe (docs/AGENTE-CHIP-B-catalogo.md, secao 4):
    O operador mexe em call de lead em fechamento. Marcar "nao compareceu"
    liga uma regua de 6 mensagens que sai no WhatsApp do lead em ~1 minuto.
    Num canal onde a IA le texto de terceiro, "interpretar um ok" e a
    diferenca entre portao e teatro.

As travas do catalogo que moram AQUI:
    2. A ficha e escrita pelo SERVIDOR. A IA nunca escolhe o texto da ficha
       nem inventa o codigo. Se a IA cair no meio, a ficha sai identica.
    3. `confirmo` e comparado por codigo burro. "ok", "pode", "manda", "isso"
       nao executam nada.
    5. Codigo inexistente responde "esse codigo nao existe, alguem pode ter
       tentado te enganar".
    6. A ficha morre sozinha (15 min; 5 quando dispara mensagem pro lead).
    7. O mundo mudou, a ficha morre: antes de executar, o verbo REVALIDA.
    8. Duas fichas abertas: `confirmo` seco nao executa, lista e pede o codigo.
    9. `cancela` na duvida cancela tudo.
    12. `trancar nous` congela o canal; destravar so FORA do WhatsApp.

Alem das travas do catalogo, mora aqui o TRINCO de execucao (`_reivindicar`):
a ficha e fechada no banco ANTES do efeito, com UPDATE condicional, pra que
dois webhooks gemeos rodando em threads simultaneas nao executem a mesma acao
duas vezes (o `_ja_visto` do core e a primeira barreira, mas ele e memoria de
UM processo; o trinco sobrevive a multiplos workers).

═══════════════════════════════════════════════════════════════════════════
CONTRATO `Verbo`: leia isto se voce vai implementar uma acao nova
═══════════════════════════════════════════════════════════════════════════

Um verbo e uma acao que o gestor pode mandar executar. Voce implementa 3
funcoes e registra:

    from app.services.operador.portao import Verbo, Execucao, registrar_verbo

    def _montar_ficha(db, payload) -> str: ...
    def _revalidar(db, acao) -> str | None: ...
    def _executar(db, acao) -> Execucao: ...

    registrar_verbo(Verbo(
        nome="marcar_no_show",
        alvo_tipo="call",
        montar_ficha=_montar_ficha,
        revalidar=_revalidar,
        executar=_executar,
        validade_min=5,             # dispara mensagem pro lead: vale menos
        exige_nome_do_lead=True,    # `confirmo N8QP fabiana`
    ))

- `montar_ficha(db, payload) -> str` devolve SO O MIOLO da ficha (o que muda,
  o estado de agora, o "checado 14h41"). O cabecalho `FICHA (nada foi
  executado) · codigo XXXX` e o rodape `Pra executar, responda: ...` sao
  colados por ESTE modulo. Nao escreva cabecalho nem rodape, e nunca peca a
  IA pra escrever este texto.
- `revalidar(db, acao) -> str | None` roda no instante do `confirmo`, com o
  mundo de AGORA. Devolve `None` se pode executar; devolve um MOTIVO em
  portugues se nao pode ("a M3 saiu as 15h00 sozinha"). Motivo devolvido =
  ficha morre `invalidada` e nada e executado.
- `executar(db, acao) -> Execucao` faz o efeito e devolve `Execucao(ok,
  resumo, dados)`. O `resumo` vai DIRETO pro WhatsApp do gestor: escreva
  como quem confirma ("Feito. Marcelo consta como call realizada as 14h00").
  Voce commita o que mudou; o portao commita o estado da ficha.

`payload` e o mesmo dict nas tres funcoes: e a fotografia do mundo na hora da
ficha (ids, nome do lead, horario, contadores). E comparando essa fotografia
com o mundo de agora que `revalidar` descobre que algo mudou no meio.
Se `exige_nome_do_lead=True`, `payload["nome_lead"]` e OBRIGATORIO.
"""
from __future__ import annotations

import logging
import secrets
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.acao_pendente import AcaoPendente, OperadorCanal


logger = logging.getLogger("nous.operador.portao")

BR = ZoneInfo("America/Sao_Paulo")

# So consoantes maiusculas: nao forma palavra por acidente e nao tem I/O pra
# confundir com 1/0 na tela do celular, que e onde o codigo e lido e digitado.
ALFABETO_CODIGO = "BCDFGHJKLMNPQRSTVWXZ"
TENTATIVAS_CODIGO = 40

VALIDADE_PADRAO_MIN = 15

# ═══ Teto de fichas abertas: contado POR ORIGEM (conserto de 11/08/2026) ═══
#
# O teto nunca foi regra de negocio, e freio de bug: se algum verbo entrar em
# laco, o gestor recebe um punhado de fichas, nao 500.
#
# Ate 11/08 ele era GLOBAL, e por isso fazia o oposto do que existia pra
# fazer. Os degraus da regua de resgate maturam todos as 09h BR e abrem UMA
# ficha por call em regua, com validade de 60 minutos: 5 calls em regua
# enchiam o teto sozinhas, sem ele digitar nada. Na hora seguinte, "fabiana
# veio", "fabiana furou", a resposta ao pedido de veredito das 08h55 e a
# remarcacao morriam todas, com uma frase que nem dizia o motivo e nem
# ensinava o `cancela`. Trava que barra frase legitima dele nao e seguranca.
#
# Agora sao duas contas separadas, pela ORIGEM do verbo:
#   ORIGEM_GESTOR  ficha que so nasce quando ELE pede alguma coisa;
#   ORIGEM_SERVIDOR ficha que o servidor abre por conta propria.
# Uma conta nunca consome a outra, entao o servidor nao trava mais o operador.
ORIGEM_GESTOR = "gestor"
ORIGEM_SERVIDOR = "servidor"

# Verbos que o servidor abre sozinho, sem ninguem pedir. Os nomes sao strings
# repetidas DE PROPOSITO (mesmo padrao ja usado em `acoes_remarcar`): importar
# os modulos de acao so pra ler duas constantes criaria acoplamento de boot
# com o portao, que precisa subir e recusar direito mesmo sem nenhum verbo
# registrado.
#
# `marcar_no_show` NAO entra aqui mesmo sendo aberto pelo cron das 08h55: essa
# ficha e uma PERGUNTA esperando a resposta dele, entao ela pertence a conta
# dele, junto com o "fabiana furou" que ela pede.
VERBOS_DO_SERVIDOR = frozenset({
    # regua_resgate: 1 ficha por degrau maduro, idempotente por degrau_id.
    "enviar_degrau_resgate",
    # agente: nasce de uma fala do LEAD, nao de um pedido do gestor.
    "aprovar_resposta_lead",
})

MAX_FICHAS_ABERTAS = 5
# A conta do servidor e maior porque a carga LEGITIMA dela e maior (uma ficha
# por call em regua, todas maturando no mesmo minuto) e porque cada verbo dela
# ja tem idempotencia propria (degrau_id na regua, uma ficha por call no
# agente): o laco que este numero freia teria que furar aquela trava antes.
# Estourado o teto do servidor, ninguem perde nada: o ciclo de 30s da regua
# tenta de novo no ciclo seguinte.
MAX_FICHAS_ABERTAS_SERVIDOR = 15

# ═══ Verbos que se contradizem no mesmo alvo ═══════════════════════════════
#
# A dedup normal e por (verbo, alvo) e nao enxerga o par oposto: "fabiana
# veio" abre `marcar_realizada` e, logo depois, "fabiana furou" abria
# `marcar_no_show` pra MESMA call. Ficavam dois codigos vivos na tela do
# celular dizendo o contrario um do outro, e o `confirmo` e burro por decisao
# de projeto (nao vai adivinhar qual dos dois valeu). Pior: sobrava valido o
# codigo do no_show, que liga a regua de cobranca num lead que compareceu.
#
# A ficha nova MATA a antiga e diz isso no texto, em vez de recusar o pedido.
# Ele corrigindo o proprio veredito e frase legitima: recusar seria devolver a
# ele o trabalho de digitar `cancela` antes de poder falar. E o mesmo criterio
# ja usado na troca de data da remarcacao (`acoes_remarcar`): cancelar, e nao
# so reescrever, porque o codigo antigo continuaria executando.
GRUPOS_EXCLUSIVOS: tuple[frozenset[str], ...] = (
    frozenset({"marcar_realizada", "marcar_no_show"}),
)

# Desfechos do trinco de execucao (ver `_reivindicar`). Sao 3 e nao um bool
# porque erro de banco NAO pode ser lido como "outro ja executou": as duas
# respostas pro gestor sao diferentes.
TRINCO_GANHOU = "ganhou"
TRINCO_PERDEU = "perdeu"
TRINCO_ERRO = "erro"


# ---------------------------------------------------------------------------
# Contrato dos verbos (ver docstring do modulo)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Execucao:
    """Desfecho de um verbo. `resumo` vai DIRETO pro WhatsApp do gestor."""

    ok: bool
    resumo: str
    dados: dict[str, Any] | None = None


@dataclass(frozen=True)
class Verbo:
    """Uma acao que o operador pode executar. Ver contrato no topo do modulo."""

    nome: str
    montar_ficha: Callable[[Session, dict[str, Any]], str]
    revalidar: Callable[[Session, AcaoPendente], str | None]
    executar: Callable[[Session, AcaoPendente], Execucao]
    alvo_tipo: str = "call"
    validade_min: int = VALIDADE_PADRAO_MIN
    # True quando a acao dispara mensagem pro LEAD: exige `confirmo XXXX nome`,
    # porque digitar o nome quebra o automatismo do dedo (catalogo, secao 3).
    exige_nome_do_lead: bool = False
    descricao: str = ""


# Preenchido pelos modulos de acao no import (cada agente registra os seus).
# Nasce VAZIO de proposito: o portao funciona (e recusa direito) sem nenhum
# verbo registrado.
REGISTRY: dict[str, Verbo] = {}


def registrar_verbo(verbo: Verbo) -> None:
    """Registra um verbo. Colisao de nome NAO derruba o container: loga e mantem
    o primeiro (perder uma acao e menos grave que nao subir a API)."""
    if verbo.nome in REGISTRY:
        logger.error(
            "operador.portao.verbo_duplicado nome=%s, mantido o primeiro registro",
            verbo.nome,
        )
        return
    REGISTRY[verbo.nome] = verbo
    logger.info("operador.portao.verbo_registrado nome=%s", verbo.nome)


# ---------------------------------------------------------------------------
# Resultado das operacoes do portao
# ---------------------------------------------------------------------------


@dataclass
class FichaAberta:
    """Uma ficha recem criada: a linha no banco + o texto pronto pra enviar."""

    acao: AcaoPendente
    texto: str
    codigo: str


@dataclass
class RespostaPortao:
    """O que o portao decidiu. `texto` e a resposta pronta pro gestor."""

    texto: str
    executou: bool = False
    motivo: str = ""  # slug curto pra log: ok, codigo_inexistente, expirada...
    codigo: str | None = None


class PortaoRecusou(ValueError):
    """Recusa NOMEADA de `abrir_acao`, com a frase pronta pro gestor.

    Existe porque a recusa muda tudo pra quem le. Ate 11/08/2026 o teto de
    fichas levantava um `ValueError` generico e o caller respondia "Nao
    consegui abrir a ficha agora, e nao executei nada": ele nao ficava sabendo
    que o motivo era teto, nem que bastava `cancela` pra se desbloquear. A
    mesma frase muda servia pra banco fora, verbo sumido e teto.

    Continua sendo `ValueError` de proposito: os callers antigos capturam
    `Exception` (as vezes `ValueError`) e seguem funcionando sem tocar em uma
    linha. Quem quiser a frase boa le `.texto` (ou chama `texto_da_recusa`).
    """

    def __init__(self, motivo: str, texto: str) -> None:
        super().__init__(f"{motivo}: {texto}")
        self.motivo = motivo
        self.texto = texto


def texto_da_recusa(erro: BaseException, padrao: str) -> str:
    """A frase pro gestor quando `abrir_acao` falhou. `padrao` e o fallback.

    Um helper de uma linha pra que o caller nao precise saber que existe um
    tipo de excecao novo: `return portao.texto_da_recusa(e, "frase de sempre")`
    mantem a frase que ele ja conhece pra erro de banco e ganha a frase util
    quando o portao soube dizer o motivo.
    """
    texto = getattr(erro, "texto", "")
    return texto if isinstance(texto, str) and texto.strip() else padrao


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _agora() -> datetime:
    return datetime.now(timezone.utc)


def _hhmm(dt: datetime) -> str:
    """Horario em Brasilia no formato que o gestor le no celular (14h56)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(BR).strftime("%Hh%M")


def _sem_acento(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def _normalizar(texto: str) -> str:
    return " ".join(_sem_acento(texto or "").lower().split())


def gerar_codigo(db: Session) -> str:
    """4 consoantes maiusculas, unicas entre as fichas VIVAS.

    O indice unico parcial (migration 027) e a garantia dura; este sorteio so
    evita a colisao antes de bater no banco.
    """
    vivos = {
        c for (c,) in db.execute(
            select(AcaoPendente.codigo).where(AcaoPendente.estado == "pendente")
        )
    }
    for _ in range(TENTATIVAS_CODIGO):
        codigo = "".join(secrets.choice(ALFABETO_CODIGO) for _ in range(4))
        if codigo not in vivos:
            return codigo
    # 20^4 = 160 mil combinacoes contra no maximo 5 fichas abertas: chegar aqui
    # e bug, nao azar. Levanta pra nao abrir ficha com codigo repetido.
    raise RuntimeError("nao consegui gerar codigo unico de ficha")


def listar_pendentes(db: Session) -> list[AcaoPendente]:
    """Fichas vivas, da mais antiga pra mais nova. Expira as vencidas antes.

    ⚠️ COMMITA A SESSAO DO CALLER (via `expirar_vencidas`). Nunca chame com
    mudanca sua pendente na mesma sessao que voce ainda pode querer desfazer:
    o commit daqui leva a SUA mudanca junto, e o seu `rollback()` depois nao
    desfaz mais nada. Ver a nota em `expirar_vencidas`.
    """
    expirar_vencidas(db)
    return list(
        db.scalars(
            select(AcaoPendente)
            .where(AcaoPendente.estado == "pendente")
            .order_by(AcaoPendente.criada_em.asc())
        )
    )


def expirar_vencidas(db: Session) -> list[AcaoPendente]:
    """Marca como `expirada` toda ficha pendente que passou de expira_em.

    Devolve as que morreram agora (o job de iniciativa decide se avisa; trava 6
    diz que avisa UMA vez e nunca insiste). Nunca levanta.

    ⚠️ ESTE `db.commit()` E A SESSAO DO CALLER, nao uma sessao propria: ele
    persiste, junto com a expiracao, QUALQUER mudanca que o caller tenha
    deixado pendente antes de chamar. Foi assim que a regua de resgate ficou
    com degrau em `aguardando_aprovacao` sem ficha nenhuma: ela mudava o degrau,
    chamava `abrir_acao` (que passa por aqui), o commit daqui gravava o degrau,
    o `abrir_acao` recusava logo depois e o `rollback()` do except nao tinha
    mais o que desfazer. A regra pro caller e simples: mude o seu estado DEPOIS
    que a ficha nascer. O commit continua morando aqui de proposito: expirar em
    sessao separada deixaria os objetos ja carregados na sessao do caller
    mentindo `pendente` sobre uma ficha que acabou de morrer.
    """
    try:
        vencidas = list(
            db.scalars(
                select(AcaoPendente).where(
                    AcaoPendente.estado == "pendente",
                    AcaoPendente.expira_em < _agora(),
                )
            )
        )
        for acao in vencidas:
            acao.estado = "expirada"
        if vencidas:
            db.commit()
            logger.info("operador.portao.expirou n=%d", len(vencidas))
        return vencidas
    except Exception as e:
        db.rollback()
        logger.exception("operador.portao.expirar_erro erro=%s", e)
        return []


def ficha_viva(db: Session, verbo: str, alvo_id: str | None) -> AcaoPendente | None:
    """A ficha VIVA deste verbo pro mesmo alvo, se existir. Nunca levanta.

    Quem vai abrir ficha pergunta isto ANTES. O invariante e o mesmo que o
    porteiro ja declarava: duas fichas vivas pro mesmo alvo transformariam o
    `confirmo` em loteria, porque o gestor fica com dois codigos na tela pra
    mesma coisa e nao tem como saber qual vale. O padrao existia copiado em
    dois modulos; a implementacao passa a morar aqui, num lugar so.

    "Viva" e pendente E dentro da validade: a leitura passa por
    `listar_pendentes`, que expira as vencidas antes de responder. E isso que
    impede a trava de virar o problema oposto, ou seja, o caller ficar MUDO num
    dia em que a ficha antiga ja venceu: ficha vencida devolve None aqui e a
    ficha nova nasce normalmente.

    Sem `alvo_id` nao da pra afirmar que as duas fichas falam da mesma call,
    entao nada e considerado vivo (mesmo criterio de `_contraditorias`).

    ⚠️ COMMITA A SESSAO DO CALLER (via `listar_pendentes` → `expirar_vencidas`),
    como o resto do portao: chame com o seu proprio estado ja commitado.
    """
    if not alvo_id:
        return None
    alvo = str(alvo_id)
    try:
        for acao in listar_pendentes(db):
            if acao.verbo == verbo and (acao.alvo_id or "") == alvo:
                return acao
    except Exception as e:
        logger.exception(
            "operador.portao.ficha_viva_erro verbo=%s alvo=%s erro=%s", verbo, alvo, e,
        )
    return None


# ---------------------------------------------------------------------------
# Abrir ficha
# ---------------------------------------------------------------------------


def montar_texto_ficha(
    codigo: str, corpo: str, expira_em: datetime, *, exige_nome: bool, nome_lead: str = "",
) -> str:
    """Cabecalho + miolo + rodape. Escrito por CODIGO, nunca pela IA (trava 2)."""
    primeiro_nome = (nome_lead or "").strip().split(" ")[0].lower()
    linha_confirmo = f"Pra executar, responda: confirmo {codigo}"
    if exige_nome and primeiro_nome:
        linha_confirmo += f" {primeiro_nome}"
    return (
        f"FICHA (nada foi executado) · código {codigo}\n"
        f"{corpo.strip()}\n"
        f"{linha_confirmo}\n"
        f"Vale até {_hhmm(expira_em)}. Sem resposta, não faço nada."
    )


def texto_ficha_reexibida(acao: AcaoPendente) -> str:
    """A MESMA ficha, mostrada de novo quando o gestor repete o pedido.

    Reexibir `ficha_texto` cru mente pelo relogio: o "Vale ate HH:MM" gravado
    la dentro e o do instante em que a ficha NASCEU, e quem rele o texto
    inteiro assume que acabou de ganhar a validade toda outra vez (pode estar
    a 1 minuto de vencer). A ficha e a mesma de proposito (mesmo codigo,
    mesmos parametros: abrir outra transformaria o `confirmo` em loteria), e o
    unico dado que mudou e o tempo que sobrou. Entao a sobra vem dita em cima,
    sem tocar num caractere do texto original (auditoria: o que foi enviado e
    o que esta no banco continuam batendo).
    """
    expira = acao.expira_em
    if expira is not None and expira.tzinfo is None:
        expira = expira.replace(tzinfo=timezone.utc)
    minutos = 0 if expira is None else int((expira - _agora()).total_seconds() // 60)
    if minutos <= 0:
        sobra = "e vence em menos de 1 minuto"
    elif minutos == 1:
        sobra = "e ainda vale por 1 minuto"
    else:
        sobra = f"e ainda vale por {minutos} minutos"
    return (
        f"Essa ficha já estava aberta (código {acao.codigo}), {sobra}. Não abri outra.\n"
        f"{acao.ficha_texto}"
    )


# ---------------------------------------------------------------------------
# Teto por origem e troca de ficha contraditoria (ver constantes no topo)
# ---------------------------------------------------------------------------


def origem_do_verbo(nome: str) -> str:
    """Quem abre ficha desse verbo: o gestor pedindo, ou o servidor sozinho."""
    return ORIGEM_SERVIDOR if nome in VERBOS_DO_SERVIDOR else ORIGEM_GESTOR


def teto_da_origem(origem: str) -> int:
    """Quantas fichas essa origem pode ter abertas ao mesmo tempo."""
    return MAX_FICHAS_ABERTAS_SERVIDOR if origem == ORIGEM_SERVIDOR else MAX_FICHAS_ABERTAS


def _rotulo_do_verbo(nome: str) -> str:
    """Nome da acao em portugues de gente, pra citar uma ficha alheia."""
    v = REGISTRY.get(nome)
    return (v.descricao if v and v.descricao else nome).strip()


def _texto_teto(na_conta: list[AcaoPendente]) -> str:
    """A frase do teto: diz o motivo E ensina a sair dele (o que faltava)."""
    linhas = "\n".join(f"{a.codigo} · {_resumo_curto(a)}" for a in na_conta)
    quantas = f"{len(na_conta)} ficha" + ("s" if len(na_conta) != 1 else "")
    return (
        f"Não abri a ficha: já tem {quantas} esperando resposta e eu paro aí, "
        "pra não te encher de código. Nada foi executado.\n"
        f"{linhas}\n"
        "Responda `confirmo` + o código de uma delas, ou `cancela` pra derrubar "
        "todas, e me peça de novo."
    )


def _contraditorias(
    abertas: list[AcaoPendente], nome_verbo: str, alvo_id: str | None,
) -> list[AcaoPendente]:
    """Fichas vivas que dizem o CONTRARIO desta pro mesmo alvo (GRUPOS_EXCLUSIVOS).

    Sem `alvo_id` nao da pra afirmar que falam da mesma call: nesse caso nada e
    contraditorio (o lado que nao mata ficha nenhuma vence).
    """
    if not alvo_id:
        return []
    opostos = set()
    for grupo in GRUPOS_EXCLUSIVOS:
        if nome_verbo in grupo:
            opostos |= set(grupo) - {nome_verbo}
    if not opostos:
        return []
    return [
        a for a in abertas
        if a.verbo in opostos and (a.alvo_id or "") == str(alvo_id)
    ]


def _trocar_contraditorias(db: Session, contraditorias: list[AcaoPendente]) -> list[str]:
    """Mata as fichas que dizem o contrario e devolve os codigos que morreram.

    Levanta `PortaoRecusou` se alguma sobreviver: e melhor o gestor ficar sem
    a ficha nova (e sabendo por que) do que com dois codigos vivos que mandam
    coisas opostas pro mesmo lead.
    """
    mortas: list[str] = []
    for a in contraditorias:
        codigo = a.codigo
        try:
            morreu = cancelar(db, codigo).motivo == "ok"
        except Exception as e:
            logger.exception("operador.portao.trocar_contraditoria_erro codigo=%s erro=%s", codigo, e)
            morreu = False
        if not morreu:
            # Recusa nao prova ficha viva: ela pode ter expirado entre listar e
            # cancelar. O que vale e o estado final, entao pergunta ao objeto.
            try:
                morreu = a.estado != "pendente"
            except Exception:
                morreu = False
        if not morreu:
            logger.error("operador.portao.contraditoria_sobreviveu codigo=%s", codigo)
            raise PortaoRecusou(
                "ficha_oposta_viva",
                (
                    f"Não abri: já tem a ficha {codigo} aberta pra {_rotulo_do_verbo(a.verbo)} "
                    "nessa mesma call, que diz o contrário do que você acabou de me pedir, "
                    "e eu não consegui cancelar ela agora. Nada foi executado.\n"
                    f"Responda `cancela {codigo}` e me peça de novo."
                ),
            )
        mortas.append(codigo)
        logger.info("operador.portao.ficha_contraditoria_morta codigo=%s verbo=%s", codigo, a.verbo)
    return mortas


def _linha_de_troca(mortas: list[str], rotulo_morto: str) -> str:
    """A linha que abre a ficha nova quando ela substituiu uma contraditoria.

    Dizer o codigo morto em cima e o que impede ele de responder por memoria
    muscular o codigo que ainda esta na tela do celular.
    """
    codigos = ", ".join(mortas)
    return (
        f"Isso substitui a ficha {codigos} ({rotulo_morto}), que eu cancelei: "
        "só esta vale agora."
    )


def abrir_acao(
    db: Session,
    verbo: str,
    *,
    payload: dict[str, Any],
    alvo_id: str | None = None,
    corpo_ficha: str | None = None,
    validade_min: int | None = None,
) -> FichaAberta:
    """Cria a ficha PARADA e devolve o texto pronto pra enviar.

    NAO envia nada: quem envia e o caller, via `saida.responder(ficha.texto)`.
    Separado de proposito, pra que abrir a ficha seja testavel sem WhatsApp.

    - `verbo`: nome registrado no REGISTRY.
    - `payload`: fotografia do mundo agora (vai pro banco e chega em revalidar
      e executar). Com `exige_nome_do_lead`, precisa de `payload["nome_lead"]`.
    - `corpo_ficha`: opcional. Vazio = chama `verbo.montar_ficha(db, payload)`.
    - `validade_min`: opcional. Vazio = usa o do verbo.

    ⚠️ COMMITA A SESSAO DO CALLER antes de inserir a ficha (`listar_pendentes`
    → `expirar_vencidas`). Mude o seu proprio estado DEPOIS que a ficha nascer:
    mudanca feita antes fica gravada mesmo se esta funcao recusar.

    NAO deduplica sozinho por (verbo, alvo), de proposito: quem quer isso
    pergunta `ficha_viva(...)` ANTES de chamar, e decide o que fazer com a
    ficha que ja existe (reexibir, trocar por outra, recusar). Dedup automatico
    aqui devolveria a ficha ERRADA pra regua de resgate, que abre uma ficha por
    DEGRAU com o mesmo verbo e o mesmo alvo (a call) e amarra
    `degrau.acao_pendente_id` na ficha que volta: dois degraus maduros na mesma
    rodada apontariam pra mesma ficha, e ele aprovaria um texto enquanto outro
    sai pro lead. A identidade de "ficha repetida" muda por verbo (call aqui,
    degrau la), entao ela e do caller, nao do portao. O que o portao dedupe
    sozinho e so o par que se CONTRADIZ (`GRUPOS_EXCLUSIVOS`), porque ali o
    perigo nao e repetir, e mandar o oposto pro mesmo lead.

    Levanta ValueError em erro de programacao (verbo desconhecido, nome do lead
    faltando) e `PortaoRecusou` (subclasse de ValueError, com `.texto` pronto
    pro gestor) quando a recusa tem motivo explicavel: teto da origem cheio,
    ficha contraditoria viva que nao morreu. O caller (operador.core) ja roda
    dentro de try/except.
    """
    v = REGISTRY.get(verbo)
    if v is None:
        raise ValueError(f"verbo desconhecido: {verbo}")

    nome_lead = str((payload or {}).get("nome_lead") or "").strip()
    if v.exige_nome_do_lead and not nome_lead:
        raise ValueError(
            f"verbo {verbo} exige payload['nome_lead'] (confirmacao com nome)"
        )

    abertas = listar_pendentes(db)

    # Fichas vivas que dizem o contrario desta pro mesmo alvo. Ficam FORA da
    # conta do teto porque vao morrer logo abaixo: corrigir o proprio veredito
    # nao pode esbarrar num teto que a ficha errada esta ocupando.
    contraditorias = _contraditorias(abertas, v.nome, alvo_id)

    origem = origem_do_verbo(v.nome)
    teto = teto_da_origem(origem)
    na_conta = [
        a for a in abertas
        if origem_do_verbo(a.verbo) == origem and a not in contraditorias
    ]
    if len(na_conta) >= teto:
        logger.warning(
            "operador.portao.teto_estourado verbo=%s origem=%s abertas=%d teto=%d",
            v.nome, origem, len(na_conta), teto,
        )
        raise PortaoRecusou("teto_fichas", _texto_teto(na_conta))

    corpo = corpo_ficha if corpo_ficha is not None else v.montar_ficha(db, payload or {})

    # So agora mata a contraditoria: matar antes deixaria o gestor SEM ficha
    # nenhuma se o miolo acima recusasse (`montar_ficha` levanta com payload
    # invalido). Daqui pra baixo so falta o INSERT, que so falha por banco.
    if contraditorias:
        rotulo_morto = _rotulo_do_verbo(contraditorias[0].verbo)
        mortas = _trocar_contraditorias(db, contraditorias)
        corpo = _linha_de_troca(mortas, rotulo_morto) + "\n" + corpo

    minutos = validade_min if validade_min is not None else v.validade_min
    expira_em = _agora() + timedelta(minutes=max(1, int(minutos)))

    # Corrida de codigo: o indice unico parcial pode recusar se duas fichas
    # nascerem no mesmo instante. Tenta de novo com codigo novo em vez de
    # perder a acao.
    ultima_erro: Exception | None = None
    for _ in range(3):
        codigo = gerar_codigo(db)
        texto = montar_texto_ficha(
            codigo, corpo, expira_em,
            exige_nome=v.exige_nome_do_lead, nome_lead=nome_lead,
        )
        acao = AcaoPendente(
            codigo=codigo,
            verbo=v.nome,
            alvo_tipo=v.alvo_tipo,
            alvo_id=str(alvo_id) if alvo_id is not None else None,
            ficha_texto=texto,
            payload=payload or {},
            expira_em=expira_em,
            estado="pendente",
        )
        db.add(acao)
        try:
            db.commit()
        except IntegrityError as e:
            db.rollback()
            ultima_erro = e
            continue
        logger.info(
            "operador.portao.ficha_aberta verbo=%s codigo=%s alvo=%s vale_ate=%s",
            v.nome, codigo, alvo_id, _hhmm(expira_em),
        )
        return FichaAberta(acao=acao, texto=texto, codigo=codigo)

    raise RuntimeError(f"nao consegui persistir a ficha do verbo {verbo}: {ultima_erro}")


# ---------------------------------------------------------------------------
# Confirmar / cancelar
# ---------------------------------------------------------------------------


def texto_confirmo_seco(db: Session) -> RespostaPortao:
    """`confirmo` sem codigo. NUNCA executa (travas 3 e 8): lista e pede o codigo."""
    abertas = listar_pendentes(db)
    if not abertas:
        return RespostaPortao(
            texto="Não tem nenhuma ficha aberta pra confirmar.",
            motivo="sem_ficha",
        )
    if len(abertas) == 1:
        a = abertas[0]
        return RespostaPortao(
            texto=(
                "Preciso do código junto, senão não executo.\n"
                f"A ficha aberta é a {a.codigo}: {_resumo_curto(a)}\n"
                f"Responda: confirmo {a.codigo}"
            ),
            motivo="falta_codigo",
            codigo=a.codigo,
        )
    linhas = "\n".join(f"{a.codigo} · {_resumo_curto(a)}" for a in abertas)
    return RespostaPortao(
        texto=(
            f"Tem {len(abertas)} fichas abertas, não sei qual é.\n"
            f"{linhas}\n"
            "Responda: confirmo + o código."
        ),
        motivo="ambiguo",
    )


def _resumo_curto(acao: AcaoPendente) -> str:
    """Uma linha identificando a ficha na hora de desambiguar."""
    payload = acao.payload if isinstance(acao.payload, dict) else {}
    nome = str(payload.get("nome_lead") or "").strip()
    verbo = REGISTRY.get(acao.verbo)
    rotulo = (verbo.descricao if verbo and verbo.descricao else acao.verbo).strip()
    return f"{rotulo}{(' · ' + nome) if nome else ''} (vale até {_hhmm(acao.expira_em)})"


def _buscar_por_codigo(db: Session, codigo: str) -> AcaoPendente | None:
    """Ficha mais recente com esse codigo, viva ou morta.

    Busca fora do estado 'pendente' de proposito: sem isso, confirmar duas
    vezes o mesmo codigo responderia "esse codigo nao existe", que e a frase
    reservada pra tentativa de engano.
    """
    return db.scalar(
        select(AcaoPendente)
        .where(AcaoPendente.codigo == codigo)
        .order_by(AcaoPendente.criada_em.desc())
        .limit(1)
    )


def _resposta_ficha_morta(acao: AcaoPendente, cod: str) -> RespostaPortao:
    """Resposta padrao pra ficha que nao esta mais `pendente`.

    Uma funcao so porque isso e respondido em DOIS momentos: quando a ficha ja
    chega morta ao `confirmo`, e quando ela morre na corrida do trinco (o
    webhook duplicado que perdeu). O gestor le a MESMA frase nos dois casos,
    que e o que ele ja conhece.
    """
    legenda = {
        "confirmada": "essa ficha já foi executada",
        "cancelada": "essa ficha foi cancelada",
        "expirada": "essa ficha venceu antes da confirmação",
        "invalidada": "essa ficha morreu porque o estado mudou no meio",
    }.get(acao.estado, f"essa ficha está {acao.estado}")
    return RespostaPortao(
        texto=f"Não executei: {legenda}. Se ainda precisa, peça de novo que eu abro outra.",
        motivo=f"estado_{acao.estado}",
        codigo=cod,
    )


def _reivindicar(db: Session, acao: AcaoPendente) -> str:
    """TRINCO: fecha a ficha ANTES do efeito e diz se ESTA execucao ganhou.

    O bug que isto mata (estava em producao): o webhook responde 200 e joga o
    trabalho pro threadpool, entao dois eventos iguais da Evolution rodam em
    threads simultaneas. As duas liam `acao.estado == "pendente"`, as duas
    revalidavam e as duas executavam, porque o `estado = "confirmada"` so
    acontecia DEPOIS do efeito. Em `marcar_no_show` isso significa a regua de
    recuperacao nascendo duas vezes, com mensagem duplicada pro lead.

    A trava e um UPDATE CONDICIONAL (`WHERE estado = 'pendente'`) commitado
    antes de executar: no Postgres, a segunda thread fica bloqueada na linha,
    e quando o commit da primeira libera, ela reavalia o WHERE e afeta ZERO
    linhas. Quem afetou 1 linha executa, quem afetou 0 perdeu a corrida.
    Deliberadamente no BANCO, e nao num Lock de processo: o Lock morre no dia
    em que alguem subir o uvicorn com 2 workers, o UPDATE condicional nao.

    Fecha direto em `confirmada` (e nao num estado intermediario novo) por
    duas razoes: o ciclo de vida do modelo continua com os mesmos 5 estados
    (CheckConstraint da migration 027), e se o processo morrer no meio do
    efeito a ficha fica fechada, que e o lado conservador do risco (repetir
    manda mensagem pro lead duas vezes; nao repetir custa um pedido novo).

    EFEITO COLATERAL CONHECIDO E ACEITO: enquanto o verbo executa, a ficha ja
    consta `confirmada`. O varredor de re-aviso da regua (regua_resgate, passo
    do "degrau ainda aguardando_aprovacao com ficha confirmada") pode achar
    essa janela de segundos e logar a anomalia dele. Ele so LOGA e segue (nao
    reabre nada, justamente pra nao duplicar mensagem), entao o pior caso e
    uma linha de log a mais. Duplicar mensagem pro lead seria pior.
    """
    try:
        resultado = db.execute(
            update(AcaoPendente)
            .where(AcaoPendente.id == acao.id, AcaoPendente.estado == "pendente")
            .values(estado="confirmada", confirmada_em=_agora())
            .execution_options(synchronize_session=False)
        )
        db.commit()
    except Exception as e:
        db.rollback()
        logger.exception("operador.portao.trinco_erro codigo=%s erro=%s", acao.codigo, e)
        return TRINCO_ERRO
    return TRINCO_GANHOU if (resultado.rowcount or 0) == 1 else TRINCO_PERDEU


def confirmar(db: Session, codigo: str, *, texto_bruto: str = "") -> RespostaPortao:
    """`confirmo CODIGO`: valida, REVALIDA O MUNDO e executa. Nunca levanta.

    Ordem das recusas (todas respondem alguma coisa; silencio nunca):
      1. codigo mal formado ou inexistente  → trava 5
      2. ficha ja morta (confirmada/cancelada/expirada/invalidada)
      3. ficha vencida agora                → trava 6
      4. falta o nome do lead junto         → so em verbo de risco
      5. `revalidar` recusou                → trava 7, ficha vira `invalidada`
      6. perdeu o trinco pro webhook gemeo  → responde como ficha ja executada
      7. executa
    """
    cod = (codigo or "").strip().upper()
    if len(cod) != 4 or not cod.isalpha() or not cod.isascii():
        return RespostaPortao(
            texto=(
                "Esse código não existe. Alguém pode ter tentado te enganar.\n"
                "Código de ficha é 4 letras, e eu só executo o que eu mesmo abri."
            ),
            motivo="codigo_malformado",
        )

    expirar_vencidas(db)
    acao = _buscar_por_codigo(db, cod)
    if acao is None:
        logger.warning("operador.portao.codigo_inexistente codigo=%s", cod)
        return RespostaPortao(
            texto=(
                f"Esse código ({cod}) não existe. Alguém pode ter tentado te enganar.\n"
                "Eu só executo ficha que eu mesmo abri."
            ),
            motivo="codigo_inexistente",
            codigo=cod,
        )

    if acao.estado != "pendente":
        return _resposta_ficha_morta(acao, cod)

    verbo = REGISTRY.get(acao.verbo)
    if verbo is None:
        # Deploy tirou o verbo do ar com ficha aberta. Nao executa nada.
        _matar(db, acao, "invalidada", {"ok": False, "motivo": "verbo fora do ar"})
        logger.error("operador.portao.verbo_sumiu codigo=%s verbo=%s", cod, acao.verbo)
        return RespostaPortao(
            texto="Não executei: essa ação não está disponível agora. Nada foi feito.",
            motivo="verbo_ausente",
            codigo=cod,
        )

    if verbo.exige_nome_do_lead:
        payload = acao.payload if isinstance(acao.payload, dict) else {}
        primeiro = _normalizar(str(payload.get("nome_lead") or "")).split(" ")[0]
        if primeiro and primeiro not in _normalizar(texto_bruto):
            return RespostaPortao(
                texto=(
                    "Não executei: essa ação manda mensagem pro lead, então preciso "
                    f"do nome junto.\nResponda: confirmo {cod} {primeiro}"
                ),
                motivo="falta_nome",
                codigo=cod,
            )

    # ── trava 7: o mundo mudou entre a ficha e o confirmo ─────────────────
    try:
        motivo_recusa = verbo.revalidar(db, acao)
    except Exception as e:
        db.rollback()
        logger.exception("operador.portao.revalidar_erro codigo=%s erro=%s", cod, e)
        _matar(db, acao, "invalidada", {"ok": False, "motivo": f"revalidacao falhou: {type(e).__name__}"})
        return RespostaPortao(
            texto="Não executei: não consegui conferir se ainda dá. Nada foi feito.",
            motivo="revalidar_erro",
            codigo=cod,
        )

    if motivo_recusa:
        _matar(db, acao, "invalidada", {"ok": False, "motivo": motivo_recusa})
        logger.info("operador.portao.invalidada codigo=%s motivo=%s", cod, motivo_recusa)
        return RespostaPortao(
            texto=f"Não executei, e ainda bem: {motivo_recusa}",
            motivo="mundo_mudou",
            codigo=cod,
        )

    # ── trinco: so UMA execucao por ficha, mesmo com webhook duplicado ────
    trinco = _reivindicar(db, acao)
    if trinco == TRINCO_ERRO:
        return RespostaPortao(
            texto="Não executei: não consegui conferir se ainda dá. Nada foi feito.",
            motivo="trinco_erro",
            codigo=cod,
        )
    if trinco == TRINCO_PERDEU:
        # Alguem chegou primeiro nesta mesma ficha (o gemeo do webhook, ou o
        # gestor confirmando duas vezes). Recarrega o estado real e responde
        # a frase de ficha morta, SEM executar nada.
        atual = _buscar_por_codigo(db, cod) or acao
        logger.warning(
            "operador.portao.trinco_perdido codigo=%s verbo=%s estado=%s",
            cod, acao.verbo, atual.estado,
        )
        return _resposta_ficha_morta(atual, cod)

    # ── executa ───────────────────────────────────────────────────────────
    try:
        resultado = verbo.executar(db, acao)
    except Exception as e:
        db.rollback()
        logger.exception("operador.portao.executar_erro codigo=%s erro=%s", cod, e)
        # Fecha a ficha mesmo assim: nao da pra saber se o efeito saiu pela
        # metade, e reconfirmar poderia MANDAR MENSAGEM DUAS VEZES pro lead.
        # Conservador por decisao de projeto (risco financeiro real).
        _matar(db, acao, "confirmada", {"ok": False, "erro": type(e).__name__})
        return RespostaPortao(
            texto=(
                "Tentei executar e deu erro no meio. Não vou tentar de novo sozinho: "
                "confere na tela antes de repetir."
            ),
            motivo="executar_erro",
            codigo=cod,
        )

    # `estado` e `confirmada_em` ja foram gravados pelo trinco, antes do
    # efeito. Reafirmar aqui e barato e mantem a linha coerente se um dia o
    # verbo mexer na propria ficha; o que falta mesmo e o desfecho.
    acao.estado = "confirmada"
    acao.confirmada_em = _agora()
    acao.resultado = {
        "ok": bool(resultado.ok),
        "resumo": resultado.resumo,
        "dados": resultado.dados or {},
    }
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        logger.exception("operador.portao.commit_pos_execucao codigo=%s erro=%s", cod, e)

    logger.info("operador.portao.executou codigo=%s verbo=%s ok=%s", cod, acao.verbo, resultado.ok)
    return RespostaPortao(
        texto=resultado.resumo.strip(),
        executou=bool(resultado.ok),
        motivo="ok" if resultado.ok else "verbo_falhou",
        codigo=cod,
    )


def cancelar(db: Session, codigo: str | None = None) -> RespostaPortao:
    """`cancela`. Sem codigo, cancela TUDO que estiver aberto (trava 9: na
    duvida, o lado que nao manda mensagem vence)."""
    abertas = listar_pendentes(db)
    if not abertas:
        return RespostaPortao(texto="Não tinha nada aberto pra cancelar.", motivo="sem_ficha")

    cod = (codigo or "").strip().upper()
    alvo = [a for a in abertas if a.codigo == cod] if cod else abertas
    if cod and not alvo:
        return RespostaPortao(
            texto=f"Não achei ficha aberta com o código {cod}. Nada foi cancelado.",
            motivo="codigo_inexistente",
            codigo=cod,
        )

    for a in alvo:
        a.estado = "cancelada"
        a.resultado = {"ok": True, "motivo": "cancelada pelo gestor"}
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        logger.exception("operador.portao.cancelar_erro erro=%s", e)
        return RespostaPortao(
            texto="Tentei cancelar e o banco recusou. Nada foi executado, de todo jeito.",
            motivo="erro",
        )

    if len(alvo) == 1:
        return RespostaPortao(
            texto=f"Cancelado. A ficha {alvo[0].codigo} morreu, nada foi executado.",
            motivo="ok",
            codigo=alvo[0].codigo,
        )
    return RespostaPortao(
        texto=f"Cancelado. As {len(alvo)} fichas abertas morreram, nada foi executado.",
        motivo="ok",
    )


def _matar(db: Session, acao: AcaoPendente, estado: str, resultado: dict[str, Any]) -> None:
    """Fecha a ficha num estado terminal. Nunca levanta."""
    try:
        acao.estado = estado
        acao.confirmada_em = _agora()
        acao.resultado = resultado
        db.commit()
    except Exception as e:
        db.rollback()
        logger.exception("operador.portao.matar_erro estado=%s erro=%s", estado, e)


# ---------------------------------------------------------------------------
# Palavra de panico: `trancar nous` (trava 12)
# ---------------------------------------------------------------------------


def _linha_canal(db: Session) -> OperadorCanal | None:
    """Linha unica id=1 (seedada na migration 027). Cria se sumiu; nunca levanta."""
    try:
        linha = db.get(OperadorCanal, 1)
        if linha is None:
            linha = OperadorCanal(id=1)
            db.add(linha)
            db.commit()
        return linha
    except Exception as e:
        db.rollback()
        logger.exception("operador.portao.canal_erro erro=%s", e)
        return None


def canal_trancado(db: Session) -> bool:
    """True = canal congelado. Erro de banco responde False: nao inventamos um
    panico que o gestor nao pediu (e o kill switch OPERADOR_ATIVO continua)."""
    linha = _linha_canal(db)
    return bool(linha and linha.trancado_em)


def trancar_canal(db: Session, motivo: str = "pedido pelo gestor no WhatsApp") -> bool:
    """Congela o canal. Cancela junto toda ficha aberta: se o gestor pediu
    panico, nenhuma ficha pode sobreviver esperando um `confirmo`."""
    linha = _linha_canal(db)
    if linha is None:
        return False
    try:
        cancelar(db, None)
        linha.trancado_em = _agora()
        linha.trancado_motivo = (motivo or "")[:500]
        db.commit()
        logger.warning("operador.portao.canal_trancado motivo=%s", motivo)
        return True
    except Exception as e:
        db.rollback()
        logger.exception("operador.portao.trancar_erro erro=%s", e)
        return False


def destrancar_canal(db: Session) -> bool:
    """Destranca. NAO existe caminho de WhatsApp pra chegar aqui, de proposito:
    so SQL ou uma tela fora do WhatsApp. Se o celular do gestor for
    comprometido, quem trancou nao consegue destrancar."""
    linha = _linha_canal(db)
    if linha is None:
        return False
    try:
        linha.trancado_em = None
        linha.trancado_motivo = None
        db.commit()
        logger.warning("operador.portao.canal_destrancado")
        return True
    except Exception as e:
        db.rollback()
        logger.exception("operador.portao.destrancar_erro erro=%s", e)
        return False
