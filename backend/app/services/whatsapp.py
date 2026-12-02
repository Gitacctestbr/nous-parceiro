"""Cliente HTTP da Evolution API + modo mock pra dev local.

Princípios protegidos (ver skill nous-whatsapp + CLAUDE.md):
- O chip é o ativo mais critico operacionalmente — banimento derruba o sistema
- Toda chamada loga: endpoint, status HTTP, latencia, erro (inclusive na tabela
  log_operacao, categoria evolution_api, via _log_evo)
- Mock SO explicito (EVOLUTION_MOCK=true ou mock_forcado=True). Credencial
  faltando sem mock = modo DEGRADADO: nenhum envio, toda operacao retorna
  erro degradado_sem_credencial (o sistema nunca finge que enviou)
- Erros de rede NUNCA derrubam quem chama: retornam StatusInstancia com erro
"""
from __future__ import annotations

import logging
import os
import random
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Literal

import httpx


# Template do nome do grupo no WhatsApp. {nome_lead} e substituido em runtime.
# Decidido com gestor em 2026-05-19.
TEMPLATE_NOME_GRUPO = "🔵 {nome_lead} - Consultoria"


logger = logging.getLogger("nous.whatsapp")


# Estados que a Evolution API retorna no campo 'state':
#   open          → conectado e pronto pra enviar
#   close         → desconectado (chip caiu, banido, ou nunca pareou)
#   connecting    → tentando reconectar (transiente)
#   refused       → instancia recusou a conexao
EvolutionState = Literal["open", "close", "connecting", "refused", "desconhecido"]


@dataclass(frozen=True)
class StatusInstancia:
    """Snapshot do estado da instancia Evolution naquele momento."""

    state: EvolutionState
    conectado: bool
    mock: bool
    erro: str | None
    detalhe: str | None = None  # info extra (ex: numero pareado, instancia ID)


@dataclass(frozen=True)
class GrupoCriado:
    """Resultado de criar grupo na Evolution.

    Sucesso: group_jid preenchido, erro=None.
    Falha:   group_jid=None, erro descreve o problema (sem stack trace cru).
    """

    group_jid: str | None
    nome: str
    mock: bool
    erro: str | None
    detalhe: str | None = None


@dataclass(frozen=True)
class AddParticipantResult:
    """Resultado de tentar adicionar um numero ao grupo.

    sucesso=True: numero adicionado com sucesso (entrou direto no grupo).
    sucesso=False, recusado=True: WhatsApp recusou (privacidade do lead) — caller deve cair no fallback.
    sucesso=False, recusado=False: erro tecnico (rede, auth, etc) — caller deve alertar.
    """

    sucesso: bool
    recusado: bool  # True quando o erro foi "WhatsApp recusou", nao erro tecnico
    mock: bool
    erro: str | None
    detalhe: str | None = None


@dataclass(frozen=True)
class InviteLinkResult:
    link: str | None
    mock: bool
    erro: str | None


@dataclass(frozen=True)
class MensagemEnviada:
    wa_message_id: str | None
    mock: bool
    erro: str | None
    detalhe: str | None = None


@dataclass(frozen=True)
class RestartResult:
    """Resultado de reiniciar a instancia na Evolution (POST /instance/restart).

    E a acao que recuperou o chip no incidente de 2026-07-06 (preso em
    'connecting' por 1,5 dia). Sucesso = request aceito; a reconexao em si e
    assincrona — conferir depois via get_instance_state.
    """

    sucesso: bool
    mock: bool
    erro: str | None
    detalhe: str | None = None


@dataclass(frozen=True)
class ConexaoResult:
    """Resultado de pedir uma sessao de conexao na Evolution (GET /instance/connect).

    Nasceu do incidente 2026-07-10: o chip caiu ao criar grupo e o gestor
    precisava reconectar (ou parear OUTRO numero) sem depender do Claude nem de
    mexer no servidor. Alimenta a tela de Conexao do WhatsApp.

    - qr_base64: data URI (image/png) do QR pra escanear em Aparelhos Conectados.
    - qr_code:   string crua do QR (fallback tecnico, raramente usada na UI).
    - pairing_code: codigo de 8 chars pra 'Conectar com numero de telefone'
      (quando o operador digita o numero — mais comodo no celular).
    - ja_conectado: True quando a instancia ja estava 'open' (nada a parear).
    """

    qr_base64: str | None
    qr_code: str | None
    pairing_code: str | None
    ja_conectado: bool
    mock: bool
    erro: str | None
    detalhe: str | None = None


@dataclass(frozen=True)
class LogoutResult:
    """Resultado de encerrar a sessao atual (DELETE /instance/logout).

    Diferente do restart (que REUSA a sessao salva): o logout DESCONECTA o
    numero atual de proposito, pra parear outro. Usado no 'trocar de numero'
    quando o chip antigo foi bloqueado/banido. Acao destrutiva — a UI confirma.
    """

    sucesso: bool
    mock: bool
    erro: str | None
    detalhe: str | None = None


@dataclass(frozen=True)
class FotoGrupoResult:
    """Resultado de setar foto do grupo. Falha aqui nao deve bloquear o
    fluxo principal — grupo continua existindo, so sem foto."""

    sucesso: bool
    mock: bool
    erro: str | None
    detalhe: str | None = None


@dataclass(frozen=True)
class GrupoParticipantes:
    """Snapshot dos membros de um grupo retornado pela Evolution.

    `numeros` traz apenas digitos (ex: '55119XXXXXXXX'), normalizado a partir
    de `phoneNumber` (formato '<numero>@s.whatsapp.net') ou do `id` quando
    necessario. Usado pra detectar se o lead ja entrou no grupo (fallback
    quando o webhook group-participants.update nao chega).
    """

    numeros: list[str]
    mock: bool
    erro: str | None
    detalhe: str | None = None


@dataclass(frozen=True)
class GrupoPorConvite:
    """Resultado de resolver um codigo de convite num grupo existente
    (GET /group/inviteInfo). Usado pra 'adotar' grupos criados na mao.

    Sucesso: group_jid preenchido. nome traz o subject atual do grupo.
    Falha:   group_jid=None, erro descreve o problema.
    """

    group_jid: str | None
    nome: str | None
    mock: bool
    erro: str | None
    detalhe: str | None = None


@dataclass(frozen=True)
class EntrarConviteResult:
    """Resultado de entrar num grupo via codigo de convite
    (GET /group/acceptInviteCode).

    sucesso=True: o chip entrou agora OU ja era membro (idempotente).
    sucesso=False: erro tecnico/restricao — caller decide alertar.
    ja_era_membro=True quando o WhatsApp respondeu que o chip ja participa.
    """

    sucesso: bool
    ja_era_membro: bool
    group_jid: str | None
    mock: bool
    erro: str | None
    detalhe: str | None = None


@dataclass(frozen=True)
class GrupoDoChip:
    """Um grupo de WhatsApp que o chip participa (item do fetchAllGroups).

    Alimenta o picker de "conectar grupo existente": o gestor escolhe o
    grupo numa lista (nome + foto) em vez de cacar o link de convite.
    """

    group_jid: str
    nome: str
    participantes: int | None
    foto_url: str | None


@dataclass(frozen=True)
class GruposDoChip:
    """Resultado de listar os grupos do chip (GET /group/fetchAllGroups).

    Sucesso: grupos preenchidos (pode ser lista vazia — chip sem grupos).
    Falha:   grupos=[], erro descreve o problema em linguagem leiga.
    """

    grupos: list[GrupoDoChip]
    mock: bool
    erro: str | None
    detalhe: str | None = None


@dataclass(frozen=True)
class InfoGrupo:
    """Metadados de UM grupo (GET /group/findGroupInfos), 22/10/2026.

    Alimenta o "conferir grupo" (nome, foto e se o chip e admin). `admins`
    traz so digitos (de quem o WhatsApp marca como admin ou superadmin);
    participante em @lid nao tem telefone e fica de fora.
    """

    nome: str | None
    foto_url: str | None
    admins: list[str]
    mock: bool
    erro: str | None
    detalhe: str | None = None


@dataclass(frozen=True)
class AssuntoGrupoResult:
    """Resultado de trocar o nome do grupo (POST /group/updateGroupSubject)."""

    sucesso: bool
    mock: bool
    erro: str | None
    detalhe: str | None = None


def extrair_invite_code(link_ou_codigo: str) -> str | None:
    """Extrai o codigo de convite de um link de grupo do WhatsApp.

    Aceita as formas que o gestor pode colar:
      - https://chat.whatsapp.com/ABCD1234efgh
      - chat.whatsapp.com/ABCD1234efgh
      - ABCD1234efgh (so o codigo)
    Ignora query string e barra final. Retorna None se nao parecer um codigo.
    """
    if not link_ou_codigo:
        return None
    txt = link_ou_codigo.strip()
    # Tira query string / fragmento
    txt = txt.split("?", 1)[0].split("#", 1)[0].strip()
    # Se veio URL, pega o que vem depois do dominio
    marcador = "chat.whatsapp.com/"
    if marcador in txt:
        txt = txt.split(marcador, 1)[1]
    # Tira barras sobrando
    txt = txt.strip("/").strip()
    if not txt:
        return None
    # Codigo de convite do WhatsApp e alfanumerico (sem espacos nem barras)
    if "/" in txt or " " in txt:
        return None
    return txt


def render_nome_grupo(nome_lead: str, template_custom: str | None = None) -> str:
    """Renderiza o nome do grupo.

    - Se template_custom vier preenchido, usa ele (com substituicao de {nome_lead}
      se presente). Permite gestor personalizar por call em /calls/nova.
    - Se vazio/None, cai no template oficial TEMPLATE_NOME_GRUPO.
    """
    nome = (nome_lead or "").strip()
    template = (template_custom or "").strip() or TEMPLATE_NOME_GRUPO
    # .format levanta KeyError em placeholders extras (ex: {data_call}); usar replace
    # garante que outros placeholders ficam literais sem quebrar.
    return template.replace("{nome_lead}", nome).strip()


def _mock_group_jid() -> str:
    """JID de grupo realista pra mock — formato `<numero>@g.us` que a Evolution usa."""
    return f"mock{uuid.uuid4().hex[:16]}@g.us"


def _truthy(v: str | None) -> bool:
    return (v or "").strip().lower() in {"1", "true", "yes", "sim", "on"}


ERRO_CHIP_SEM_CONEXAO = (
    "chip do WhatsApp sem conexao (sessao caida) — nao e problema do link ou do "
    "grupo; reconecte o chip e tente de novo"
)

# Erro do modo DEGRADADO: faltou credencial essencial da Evolution e ninguem
# pediu mock explicito. Os dispatchers casam por `envio.erro` truthy (falha
# tecnica generica, com retry/backoff/alerta), nao pelo conteudo da string;
# o literal existe pra diagnostico legivel no log e no /health.
ERRO_DEGRADADO = "degradado_sem_credencial"

# O critical de degradado dispara UMA vez por processo: o cliente e instanciado
# a cada ciclo de 30s e logar sempre viraria ruido que esconde o resto.
_degradado_ja_logado = False

# ---------------------------------------------------------------------------
# Pacing humanizado da criacao de grupo (anti-banimento).
# Acoes coladas em rajada (criar grupo, foto, add, link, convite em <2s) sao
# padrao classico de bot pro WhatsApp. Cada etapa dorme um intervalo aleatorio
# ANTES da proxima chamada. Vive aqui (e nao em group_creation/entry_flow)
# porque este modulo nao importa outros services: zero risco de ciclo, ja que
# group_creation e entry_flow importam daqui.
#
# Ranges por etapa sao decisao de produto estavel e ficam como constante
# (mesmo padrao de DELAY_MIN_S/DELAY_MAX_S do dispatcher); o par de env
# PACING_GRUPO_MIN_S/PACING_GRUPO_MAX_S e so o botao de emergencia global.
PACING_ETAPAS: dict[str, tuple[float, float]] = {
    # entre o create_group e o set_group_picture (so roda quando ha foto)
    "pos_criacao": (2.0, 4.0),
    # entre a foto (ou o create, sem foto) e a primeira acao de participante
    # (o add do lead no entry_flow): o intervalo que mais separa de um script
    "pos_participantes": (8.0, 12.0),
    # dentro do entry_flow, entre o add_participant recusado e o get_invite_link
    "pos_add_lead": (4.0, 6.0),
    # entre o get_invite_link e o send_text do convite
    "pos_link": (2.0, 4.0),
}


def _range_pacing_env() -> tuple[float, float] | None:
    """Le o override global PACING_GRUPO_MIN_S/PACING_GRUPO_MAX_S.

    So vale quando os DOIS estao setados e validos (floats, 0 < min <= max):
    esse range unico substitui TODAS as etapas (valvula de escape sem deploy).
    Valor invalido loga warning e cai nos defaults por etapa do dict.
    """
    raw_min = (os.getenv("PACING_GRUPO_MIN_S") or "").strip()
    raw_max = (os.getenv("PACING_GRUPO_MAX_S") or "").strip()
    if not raw_min or not raw_max:
        return None
    try:
        v_min = float(raw_min)
        v_max = float(raw_max)
    except ValueError:
        logger.warning(
            "whatsapp.pacing.env_invalido min=%r max=%r (nao sao numeros): usando defaults por etapa",
            raw_min, raw_max,
        )
        return None
    if not (0 < v_min <= v_max):
        logger.warning(
            "whatsapp.pacing.env_invalido min=%r max=%r (exige 0 < min <= max): usando defaults por etapa",
            raw_min, raw_max,
        )
        return None
    return (v_min, v_max)


def pausa_pacing(etapa: str, mock: bool) -> None:
    """Dorme um intervalo aleatorio humanizado antes da proxima acao da etapa.

    mock=True nao pausa (dev local e testes seguem instantaneos). Etapa
    desconhecida loga warning e nao dorme (falha visivel, nunca silenciosa).
    NUNCA levanta.
    """
    if mock:
        logger.debug("whatsapp.pacing.mock_sem_pausa etapa=%s", etapa)
        return
    faixa = _range_pacing_env()
    if faixa is None:
        faixa = PACING_ETAPAS.get(etapa)
    if faixa is None:
        logger.warning("whatsapp.pacing.etapa_desconhecida etapa=%r (sem pausa)", etapa)
        return
    pausa = random.uniform(faixa[0], faixa[1])
    logger.info("whatsapp.pacing etapa=%s pausa=%.1fs", etapa, pausa)
    time.sleep(pausa)


# fetchAllGroups e sabidamente lento na Evolution v2 (varre todos os grupos do
# chip). Medido em prod 2026-07-11: ~30s cravados com o chip real (nao e cache
# frio, e o WhatsApp buscando metadados grupo a grupo). Timeout proprio bem
# folgado — usado SO em listar_grupos(), acao humana com loading na UI e o
# link de convite como plano B; nunca roda dentro de job.
TIMEOUT_FETCH_GRUPOS_S = 75.0

# Cache da lista de grupos, por processo. Cada abertura do picker repetia a
# varredura inteira (~30 s) e a Evolution respondia com rajada de
# rate-overlimit: risco pro numero. Lista com ate 10 min de idade e tolerada
# porque a adocao revalida a membership antes de usar o JID; o botao
# "recarregar" passa forcar=True. Resultado com erro nunca entra. O lock
# garante UMA varredura em voo: quem chega durante os 30 s espera e recebe o
# resultado dela. O cliente nasce a cada request, por isso o cache e do modulo.
CACHE_GRUPOS_TTL_S = 600.0
_cache_grupos: tuple[float, GruposDoChip] | None = None
_cache_grupos_lock = threading.Lock()


def _erro_conexao_fechada(status_code: int, body: str) -> str | None:
    """Detecta quando um erro da Evolution e na verdade 'chip sem conexao'.

    Incidente 2026-07-06: com a sessao caida a Evolution devolve 428/500 com
    'Connection Closed' no corpo, e o codigo antigo traduzia isso como 'link
    de convite invalido' ou 'Evolution caiu' — mensagens enganosas que fizeram
    o gestor cacar problema no lugar errado. Aqui a causa real vira mensagem
    explicita, igual em todos os endpoints.
    """
    corpo = (body or "").lower()
    if status_code == 428 or "connection closed" in corpo or "precondition required" in corpo:
        return ERRO_CHIP_SEM_CONEXAO
    return None


class EvolutionClient:
    """Cliente fino sobre a Evolution API.

    Lazy: nao abre conexao no construtor. Cada metodo abre/fecha um httpx.Client.
    Pra fatia 1 isso e suficiente; quando virmos volume de envio (fatia 4+),
    a gente revisa pra um cliente persistente com pool.
    """

    def __init__(
        self,
        base_url: str | None = None,
        api_key: str | None = None,
        instance_name: str | None = None,
        mock_forcado: bool | None = None,
        timeout: float = 8.0,
        registrar_na_janela: bool = True,
    ) -> None:
        self.base_url = (base_url or os.getenv("EVOLUTION_API_URL") or "").rstrip("/")
        self.api_key = api_key or os.getenv("EVOLUTION_API_KEY") or ""
        self.instance_name = instance_name or os.getenv("EVOLUTION_INSTANCE_NAME") or ""
        self.timeout = timeout
        # Se True (default, todos os callers atuais), send_text conta o envio
        # na janela global anti-banimento. O cliente da instancia de alerta
        # (chip B) nasce com False: alerta B pra A nao consome a janela do
        # chip principal (decisao do gestor, canal out-of-band).
        self.registrar_na_janela = registrar_na_janela

        if mock_forcado is None:
            mock_env = _truthy(os.getenv("EVOLUTION_MOCK"))
        else:
            mock_env = mock_forcado

        # Mock SO explicito (EVOLUTION_MOCK=true ou mock_forcado=True).
        # Credencial faltando SEM mock explicito = modo DEGRADADO: nenhum envio
        # acontece e toda operacao retorna erro degradado_sem_credencial. Antes,
        # o cliente caia em mock involuntario e MARCAVA mensagem como enviada
        # sem enviar nada (mentir a favor, o pior defeito possivel em prod).
        config_completa = bool(self.base_url and self.api_key and self.instance_name)
        self.mock = mock_env
        self.degradado = (not self.mock) and not config_completa
        if self.degradado:
            global _degradado_ja_logado
            if not _degradado_ja_logado:
                _degradado_ja_logado = True
                logger.critical(
                    "evolution.degradado_sem_credencial base_url=%s api_key=%s instance=%s "
                    "faltou env essencial e EVOLUTION_MOCK nao esta ativo. NENHUM envio "
                    "sera feito e toda operacao retorna erro '%s' ate corrigir o .env "
                    "(mensagens ficam pendentes; a malha de retry e alerta assume).",
                    "ok" if self.base_url else "AUSENTE",
                    "ok" if self.api_key else "AUSENTE",
                    "ok" if self.instance_name else "AUSENTE",
                    ERRO_DEGRADADO,
                )

    @property
    def modo(self) -> str:
        """Flag exposta pro /health: 'mock' | 'degradado' | 'real'."""
        if self.mock:
            return "mock"
        if self.degradado:
            return "degradado"
        return "real"

    def _headers(self) -> dict[str, str]:
        return {"apikey": self.api_key, "Content-Type": "application/json"}

    def _log_evo(
        self,
        acao: str,
        alvo: str | None,
        inicio: float,
        resultado: str,
        detalhe: dict | None = None,
    ) -> None:
        """Registra a chamada HTTP real na tabela log_operacao (categoria
        evolution_api), com latencia medida a partir de `inicio` (monotonic).

        SO o caminho real registra no banco: mock nao faz chamada HTTP nenhuma,
        e o degradado registraria a mesma linha a cada 30s sem informacao nova
        (o critical unico por processo + o /health ja cobrem o diagnostico).

        Import local (mesmo padrao do rate_limit em send_text): importar este
        modulo nao passa a exigir banco configurado. registrar() engole toda
        falha, entao o log jamais afeta o envio.
        """
        from app.services.log_operacao import registrar

        registrar(
            "evolution_api",
            acao,
            alvo=alvo,
            resultado=resultado,
            latencia_ms=int((time.monotonic() - inicio) * 1000),
            detalhe=detalhe,
        )

    def get_instance_state(self) -> StatusInstancia:
        """Retorna estado atual do chip. NUNCA levanta excecao —
        erros viram StatusInstancia(state='desconhecido', erro=...)."""
        if self.degradado:
            # Guard ANTES do mock: sem credencial nao ha o que consultar.
            # conectado=False faz os dispatchers pularem o ciclo (chip_offline)
            # e o chip_monitor entrar na trilha de alerta existente.
            return StatusInstancia(
                state="desconhecido",
                conectado=False,
                mock=False,
                erro=ERRO_DEGRADADO,
            )
        if self.mock:
            logger.debug("evolution.mock state=open (EVOLUTION_MOCK=true)")
            return StatusInstancia(
                state="open",
                conectado=True,
                mock=True,
                erro=None,
                detalhe="mock — sem chip real conectado",
            )

        url = f"{self.base_url}/instance/connectionState/{self.instance_name}"
        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                r = client.get(url, headers=self._headers())
        except httpx.TimeoutException as e:
            logger.warning("evolution.timeout url=%s erro=%s", url, e)
            self._log_evo("connect_state", self.instance_name, inicio, "erro",
                          {"erro": str(e)[:200]})
            return StatusInstancia(
                state="desconhecido",
                conectado=False,
                mock=False,
                erro=f"timeout ao consultar Evolution ({self.timeout}s)",
            )
        except httpx.HTTPError as e:
            logger.error("evolution.network_error url=%s erro=%s", url, e)
            self._log_evo("connect_state", self.instance_name, inicio, "erro",
                          {"erro": str(e)[:200]})
            return StatusInstancia(
                state="desconhecido",
                conectado=False,
                mock=False,
                erro=f"erro de rede: {e}",
            )

        if r.status_code in (401, 403):
            logger.error("evolution.auth_error status=%s body=%s", r.status_code, r.text[:200])
            self._log_evo("connect_state", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return StatusInstancia(
                state="desconhecido",
                conectado=False,
                mock=False,
                erro="api key invalida (401/403)",
            )
        if r.status_code == 404:
            logger.error("evolution.instance_404 instance=%s", self.instance_name)
            self._log_evo("connect_state", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return StatusInstancia(
                state="desconhecido",
                conectado=False,
                mock=False,
                erro=f"instancia '{self.instance_name}' nao encontrada",
            )
        if r.status_code >= 500:
            logger.error("evolution.server_error status=%s body=%s", r.status_code, r.text[:200])
            self._log_evo("connect_state", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return StatusInstancia(
                state="desconhecido",
                conectado=False,
                mock=False,
                erro=f"Evolution caiu (HTTP {r.status_code})",
            )
        if r.status_code != 200:
            logger.error("evolution.unexpected status=%s body=%s", r.status_code, r.text[:200])
            self._log_evo("connect_state", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return StatusInstancia(
                state="desconhecido",
                conectado=False,
                mock=False,
                erro=f"resposta inesperada HTTP {r.status_code}",
            )

        try:
            data = r.json()
        except ValueError:
            self._log_evo("connect_state", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return StatusInstancia(
                state="desconhecido",
                conectado=False,
                mock=False,
                erro="resposta da Evolution nao e JSON valido",
            )

        # Evolution v2 retorna: { "instance": { "instanceName": "...", "state": "open" } }
        inst = data.get("instance") if isinstance(data, dict) else None
        state_raw = (inst or {}).get("state") or (data.get("state") if isinstance(data, dict) else None)
        state_norm: EvolutionState
        if state_raw in ("open", "close", "connecting", "refused"):
            state_norm = state_raw  # type: ignore[assignment]
        else:
            state_norm = "desconhecido"

        self._log_evo("connect_state", self.instance_name, inicio, "ok",
                      {"state": state_norm})
        return StatusInstancia(
            state=state_norm,
            conectado=state_norm == "open",
            mock=False,
            erro=None,
            detalhe=(inst or {}).get("instanceName") if isinstance(inst, dict) else None,
        )

    def create_group(
        self,
        nome_grupo: str,
        participantes: list[str],
        descricao: str | None = None,
    ) -> GrupoCriado:
        """Cria grupo no WhatsApp via Evolution API.

        participantes: lista de numeros em formato so digitos (ex: '55119XXXXXXXX').
        O chip do Nous nao precisa estar na lista — ele e o criador implicito.

        Nunca levanta excecao — falha vira GrupoCriado(erro=...) pro caller decidir
        (retry, alerta, marcar call como falhada, etc).
        """
        if self.degradado:
            return GrupoCriado(None, nome_grupo, False, ERRO_DEGRADADO)
        if self.mock:
            jid = _mock_group_jid()
            logger.info(
                "evolution.mock.create_group nome=%r participantes=%d → jid=%s",
                nome_grupo, len(participantes), jid,
            )
            return GrupoCriado(
                group_jid=jid,
                nome=nome_grupo,
                mock=True,
                erro=None,
                detalhe=f"mock — {len(participantes)} participante(s)",
            )

        if not participantes:
            return GrupoCriado(
                group_jid=None,
                nome=nome_grupo,
                mock=False,
                erro="lista de participantes vazia",
            )

        url = f"{self.base_url}/group/create/{self.instance_name}"
        payload = {
            "subject": nome_grupo,
            "participants": participantes,
        }
        if descricao:
            payload["description"] = descricao

        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                r = client.post(url, headers=self._headers(), json=payload)
        except httpx.TimeoutException as e:
            logger.warning("evolution.create_group.timeout url=%s erro=%s", url, e)
            self._log_evo("create_group", nome_grupo, inicio, "erro", {"erro": str(e)[:200]})
            return GrupoCriado(
                group_jid=None, nome=nome_grupo, mock=False,
                erro=f"timeout ({self.timeout}s)",
            )
        except httpx.HTTPError as e:
            logger.error("evolution.create_group.network url=%s erro=%s", url, e)
            self._log_evo("create_group", nome_grupo, inicio, "erro", {"erro": str(e)[:200]})
            return GrupoCriado(
                group_jid=None, nome=nome_grupo, mock=False, erro=f"erro de rede: {e}",
            )

        if r.status_code in (401, 403):
            self._log_evo("create_group", nome_grupo, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoCriado(
                group_jid=None, nome=nome_grupo, mock=False,
                erro="api key invalida (401/403)",
            )
        if r.status_code == 429:
            self._log_evo("create_group", nome_grupo, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoCriado(
                group_jid=None, nome=nome_grupo, mock=False,
                erro="rate limit (429) — chip em risco, abortar e esperar",
            )
        erro_conexao = _erro_conexao_fechada(r.status_code, r.text)
        if erro_conexao:
            logger.error(
                "evolution.create_group.chip_sem_conexao status=%s body=%s",
                r.status_code, r.text[:200],
            )
            self._log_evo("create_group", nome_grupo, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoCriado(group_jid=None, nome=nome_grupo, mock=False, erro=erro_conexao)
        if r.status_code >= 500:
            logger.error(
                "evolution.create_group.server_error status=%s body=%s",
                r.status_code, r.text[:200],
            )
            self._log_evo("create_group", nome_grupo, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoCriado(
                group_jid=None, nome=nome_grupo, mock=False,
                erro=f"Evolution caiu (HTTP {r.status_code})",
            )
        if r.status_code not in (200, 201):
            self._log_evo("create_group", nome_grupo, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoCriado(
                group_jid=None, nome=nome_grupo, mock=False,
                erro=f"HTTP {r.status_code}: {r.text[:200]}",
            )

        try:
            data = r.json()
        except ValueError:
            self._log_evo("create_group", nome_grupo, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoCriado(
                group_jid=None, nome=nome_grupo, mock=False,
                erro="resposta da Evolution nao e JSON",
            )

        # Evolution v2 retorna varios formatos dependendo do build.
        # Comum: { "id": "<jid>", "subject": "...", ... } OU
        #        { "groupJid": "...", ... } OU aninhado em "group" / "data".
        jid = (
            (isinstance(data, dict) and (data.get("id") or data.get("groupJid")))
            or (isinstance(data, dict) and isinstance(data.get("group"), dict)
                and (data["group"].get("id") or data["group"].get("groupJid")))
            or (isinstance(data, dict) and isinstance(data.get("data"), dict)
                and (data["data"].get("id") or data["data"].get("groupJid")))
        )
        if not jid or not isinstance(jid, str):
            logger.error("evolution.create_group.no_jid payload=%s", str(data)[:300])
            self._log_evo("create_group", nome_grupo, inicio, "erro",
                          {"erro": "resposta sem JID", "body": str(data)[:200]})
            return GrupoCriado(
                group_jid=None, nome=nome_grupo, mock=False,
                erro="Evolution criou grupo mas nao retornou JID — investigar manualmente",
            )

        logger.info(
            "evolution.create_group.ok nome=%r jid=%s participantes=%d",
            nome_grupo, jid, len(participantes),
        )
        self._log_evo("create_group", jid, inicio, "ok",
                      {"participantes": len(participantes)})
        return GrupoCriado(group_jid=jid, nome=nome_grupo, mock=False, erro=None)


    def add_participant(self, group_jid: str, numero: str) -> AddParticipantResult:
        """Tenta adicionar um numero ao grupo via /group/updateParticipant.

        Em mock: sempre sucesso. Em real: trata erros da Evolution v2.
        """
        if self.degradado:
            # recusado=False: e falha TECNICA (credencial ausente), nao recusa
            # do WhatsApp; o caller nao deve cair no fallback de link.
            return AddParticipantResult(False, False, False, ERRO_DEGRADADO)
        if self.mock:
            logger.info("evolution.mock.add_participant group=%s numero=%s ok", group_jid, numero)
            return AddParticipantResult(
                sucesso=True, recusado=False, mock=True, erro=None,
                detalhe="mock — sempre sucesso (forcar fallback nao implementado)",
            )

        url = f"{self.base_url}/group/updateParticipant/{self.instance_name}"
        params = {"groupJid": group_jid}
        payload = {"action": "add", "participants": [numero]}

        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                r = client.post(url, headers=self._headers(), json=payload, params=params)
        except httpx.TimeoutException as e:
            self._log_evo("add_participant", group_jid, inicio, "erro", {"erro": str(e)[:200]})
            return AddParticipantResult(False, False, False, f"timeout ({self.timeout}s)")
        except httpx.HTTPError as e:
            self._log_evo("add_participant", group_jid, inicio, "erro", {"erro": str(e)[:200]})
            return AddParticipantResult(False, False, False, f"erro de rede: {e}")

        if r.status_code in (401, 403):
            self._log_evo("add_participant", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return AddParticipantResult(False, False, False, "api key invalida (401/403)")
        if r.status_code == 429:
            self._log_evo("add_participant", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return AddParticipantResult(False, False, False, "rate limit (429)")
        if r.status_code >= 500:
            self._log_evo("add_participant", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return AddParticipantResult(False, False, False, f"Evolution caiu (HTTP {r.status_code})")
        if r.status_code not in (200, 201):
            self._log_evo("add_participant", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return AddParticipantResult(False, False, False, f"HTTP {r.status_code}: {r.text[:200]}")

        try:
            data = r.json()
        except ValueError:
            self._log_evo("add_participant", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return AddParticipantResult(False, False, False, "resposta nao e JSON")

        # Evolution retorna lista de participants com status individual.
        # Procuramos o status do numero pedido — se 'success' adicionou, qualquer outro
        # (403, "not authorized", "phone privacy") significa que o lead recusou.
        participants = (data.get("participants") if isinstance(data, dict) else None) or []
        for p in participants:
            if not isinstance(p, dict):
                continue
            jid = (p.get("jid") or "") if isinstance(p.get("jid"), str) else ""
            status_code = p.get("status") or p.get("code")
            if numero in jid:
                if str(status_code) in ("200", "success"):
                    logger.info("evolution.add_participant.ok group=%s numero=%s", group_jid, numero)
                    self._log_evo("add_participant", group_jid, inicio, "ok")
                    return AddParticipantResult(True, False, False, None)
                # Codigos comuns de recusa: 403 (privacy), 408, 409
                logger.info("evolution.add_participant.recusado group=%s numero=%s status=%s",
                            group_jid, numero, status_code)
                # Recusa do WhatsApp e desfecho de negocio, nao HTTP ruim; vai
                # como erro com recusado=True pro forbidden ficar reconstruivel.
                self._log_evo("add_participant", group_jid, inicio, "erro",
                              {"recusado": True, "status_participante": str(status_code),
                               "body": str(p)[:200]})
                return AddParticipantResult(
                    False, True, False,
                    f"WhatsApp recusou adicao (status {status_code}) — fallback pra link",
                    detalhe=str(p)[:200],
                )

        # Se nao achou status especifico, assume recusa e cai pra fallback (defensivo)
        self._log_evo("add_participant", group_jid, inicio, "erro",
                      {"recusado": True, "erro": "resposta sem status claro",
                       "body": str(data)[:200]})
        return AddParticipantResult(
            False, True, False, "resposta sem status claro — assumindo recusa",
            detalhe=str(data)[:200],
        )

    def get_invite_link(self, group_jid: str) -> InviteLinkResult:
        """Obtem o link de convite do grupo (formato chat.whatsapp.com/<code>)."""
        if self.degradado:
            return InviteLinkResult(None, False, ERRO_DEGRADADO)
        if self.mock:
            mock_code = uuid.uuid4().hex[:22].upper()
            return InviteLinkResult(
                link=f"https://chat.whatsapp.com/MOCK{mock_code}",
                mock=True,
                erro=None,
            )

        url = f"{self.base_url}/group/inviteCode/{self.instance_name}"
        params = {"groupJid": group_jid}
        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                r = client.get(url, headers=self._headers(), params=params)
        except httpx.TimeoutException as e:
            self._log_evo("get_invite", group_jid, inicio, "erro", {"erro": str(e)[:200]})
            return InviteLinkResult(None, False, f"timeout ({self.timeout}s)")
        except httpx.HTTPError as e:
            self._log_evo("get_invite", group_jid, inicio, "erro", {"erro": str(e)[:200]})
            return InviteLinkResult(None, False, f"erro de rede: {e}")

        if r.status_code != 200:
            self._log_evo("get_invite", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return InviteLinkResult(None, False, f"HTTP {r.status_code}: {r.text[:200]}")

        try:
            data = r.json()
        except ValueError:
            self._log_evo("get_invite", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return InviteLinkResult(None, False, "resposta nao e JSON")

        code = None
        if isinstance(data, dict):
            code = data.get("inviteCode") or data.get("code") or data.get("inviteUrl")
        if not code:
            self._log_evo("get_invite", group_jid, inicio, "erro",
                          {"erro": "sem inviteCode", "body": str(data)[:200]})
            return InviteLinkResult(None, False, "Evolution nao retornou inviteCode")
        self._log_evo("get_invite", group_jid, inicio, "ok")
        if isinstance(code, str) and code.startswith("http"):
            return InviteLinkResult(code, False, None)
        return InviteLinkResult(f"https://chat.whatsapp.com/{code}", False, None)

    def resolver_grupo_por_convite(self, invite_code: str) -> GrupoPorConvite:
        """Descobre o grupo (jid + nome) a partir de um codigo de convite.

        GET /group/inviteInfo/{instance}?inviteCode=<code>. Nao entra no grupo,
        so le os metadados. NUNCA levanta excecao.
        """
        if self.degradado:
            return GrupoPorConvite(None, None, False, ERRO_DEGRADADO)
        if self.mock:
            return GrupoPorConvite(
                group_jid=_mock_group_jid(),
                nome="Grupo mock (inviteInfo)",
                mock=True,
                erro=None,
                detalhe="mock — nao consulta a Evolution",
            )

        url = f"{self.base_url}/group/inviteInfo/{self.instance_name}"
        params = {"inviteCode": invite_code}
        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                r = client.get(url, headers=self._headers(), params=params)
        except httpx.TimeoutException as e:
            self._log_evo("invite_info", invite_code, inicio, "erro", {"erro": str(e)[:200]})
            return GrupoPorConvite(None, None, False, f"timeout ({self.timeout}s)")
        except httpx.HTTPError as e:
            self._log_evo("invite_info", invite_code, inicio, "erro", {"erro": str(e)[:200]})
            return GrupoPorConvite(None, None, False, f"erro de rede: {e}")

        erro_conexao = _erro_conexao_fechada(r.status_code, r.text)
        if erro_conexao:
            # NAO confundir com link ruim: sem sessao a Evolution falha em
            # qualquer consulta de convite, mesmo com o link perfeito.
            logger.error(
                "evolution.invite_info.chip_sem_conexao status=%s body=%s",
                r.status_code, r.text[:200],
            )
            self._log_evo("invite_info", invite_code, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoPorConvite(None, None, False, erro_conexao)
        if r.status_code in (400, 404):
            logger.warning(
                "evolution.invite_info.link_invalido status=%s body=%s",
                r.status_code, r.text[:200],
            )
            self._log_evo("invite_info", invite_code, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoPorConvite(
                None, None, False,
                "link de convite invalido ou expirado — confira se copiou o link certo",
            )
        if r.status_code in (401, 403):
            self._log_evo("invite_info", invite_code, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoPorConvite(None, None, False, "api key invalida (401/403)")
        if r.status_code != 200:
            self._log_evo("invite_info", invite_code, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoPorConvite(None, None, False, f"HTTP {r.status_code}: {r.text[:200]}")

        try:
            data = r.json()
        except ValueError:
            self._log_evo("invite_info", invite_code, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoPorConvite(None, None, False, "resposta da Evolution nao e JSON")

        jid = None
        nome = None
        if isinstance(data, dict):
            jid = data.get("id") or data.get("groupJid")
            nome = data.get("subject") or data.get("subjectOwner")
        if not jid or not isinstance(jid, str):
            logger.error("evolution.invite_info.no_jid payload=%s", str(data)[:300])
            self._log_evo("invite_info", invite_code, inicio, "erro",
                          {"erro": "resposta sem JID", "body": str(data)[:200]})
            return GrupoPorConvite(
                None, None, False,
                "Evolution nao retornou o identificador do grupo — investigar",
            )
        logger.info("evolution.invite_info.ok jid=%s nome=%r", jid, nome)
        self._log_evo("invite_info", invite_code, inicio, "ok")
        return GrupoPorConvite(group_jid=jid, nome=nome, mock=False, erro=None)

    def entrar_via_convite(self, invite_code: str) -> EntrarConviteResult:
        """Faz o chip entrar num grupo pelo codigo de convite.

        GET /group/acceptInviteCode/{instance}?inviteCode=<code>. Idempotente do
        ponto de vista do caller: se o chip ja era membro, devolve sucesso com
        ja_era_membro=True. NUNCA levanta excecao.
        """
        if self.degradado:
            return EntrarConviteResult(False, False, None, False, ERRO_DEGRADADO)
        if self.mock:
            return EntrarConviteResult(
                sucesso=True, ja_era_membro=False, group_jid=_mock_group_jid(),
                mock=True, erro=None, detalhe="mock — nao entra de verdade",
            )

        url = f"{self.base_url}/group/acceptInviteCode/{self.instance_name}"
        params = {"inviteCode": invite_code}
        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                r = client.get(url, headers=self._headers(), params=params)
        except httpx.TimeoutException as e:
            self._log_evo("accept_invite", invite_code, inicio, "erro", {"erro": str(e)[:200]})
            return EntrarConviteResult(False, False, None, False, f"timeout ({self.timeout}s)")
        except httpx.HTTPError as e:
            self._log_evo("accept_invite", invite_code, inicio, "erro", {"erro": str(e)[:200]})
            return EntrarConviteResult(False, False, None, False, f"erro de rede: {e}")

        erro_conexao = _erro_conexao_fechada(r.status_code, r.text)
        if erro_conexao:
            logger.error(
                "evolution.accept_invite.chip_sem_conexao status=%s body=%s",
                r.status_code, r.text[:200],
            )
            self._log_evo("accept_invite", invite_code, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return EntrarConviteResult(False, False, None, False, erro_conexao)

        corpo = (r.text or "").lower()
        # WhatsApp/Evolution sinaliza "ja participa" de varias formas — tratamos
        # como sucesso (o objetivo do caller, o chip dentro do grupo, ja vale).
        if "already" in corpo or "ja particip" in corpo or "already-exists" in corpo:
            self._log_evo("accept_invite", invite_code, inicio, "ok",
                          {"ja_era_membro": True})
            return EntrarConviteResult(
                sucesso=True, ja_era_membro=True, group_jid=None,
                mock=False, erro=None, detalhe="chip ja era membro do grupo",
            )

        if r.status_code in (401, 403):
            self._log_evo("accept_invite", invite_code, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return EntrarConviteResult(
                False, False, None, False,
                "chip sem permissao pra entrar (401/403) — pode ser restricao do WhatsApp",
            )
        if r.status_code == 429:
            self._log_evo("accept_invite", invite_code, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return EntrarConviteResult(
                False, False, None, False,
                "rate limit (429) — chip em risco, esperar antes de tentar de novo",
            )
        if r.status_code not in (200, 201):
            self._log_evo("accept_invite", invite_code, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return EntrarConviteResult(
                False, False, None, False, f"HTTP {r.status_code}: {r.text[:200]}",
            )

        try:
            data = r.json()
        except ValueError:
            data = {}
        jid = None
        if isinstance(data, dict):
            jid = data.get("groupJid") or data.get("id")
        logger.info("evolution.accept_invite.ok jid=%s", jid)
        self._log_evo("accept_invite", invite_code, inicio, "ok")
        return EntrarConviteResult(
            sucesso=True, ja_era_membro=False, group_jid=jid if isinstance(jid, str) else None,
            mock=False, erro=None,
        )

    def send_text(
        self, numero: str, mensagem: str, delay_ms: int | None = None,
    ) -> MensagemEnviada:
        """Envia mensagem de texto pra um numero (chat individual).

        Para enviar em grupo, usar o group_jid no campo numero (Evolution aceita
        ambos no mesmo endpoint POST /message/sendText/{instance}).

        `delay_ms` (opcional, 22/10/2026, lembretes no privado): a Evolution v2
        mostra "digitando" por esse tempo antes de mandar. Sem ele o payload e
        exatamente o de sempre (nenhum caller antigo muda).
        """
        if self.degradado:
            # NUNCA gera wa_message_id fake: o dispatcher trata como falha
            # tecnica (tentativas_envio + backoff + alerta), mensagem fica
            # pendente em vez de "enviada" mentirosa.
            return MensagemEnviada(None, False, ERRO_DEGRADADO)
        if self.mock:
            logger.info("evolution.mock.send_text para=%s texto=%r", numero, mensagem[:60])
            return MensagemEnviada(
                wa_message_id=f"mock-msg-{uuid.uuid4().hex[:16]}",
                mock=True,
                erro=None,
                detalhe="mock — mensagem nao foi enviada de verdade",
            )

        url = f"{self.base_url}/message/sendText/{self.instance_name}"
        payload = {"number": numero, "text": mensagem}
        if delay_ms:
            payload["delay"] = int(delay_ms)

        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                r = client.post(url, headers=self._headers(), json=payload)
        except httpx.TimeoutException as e:
            self._log_evo("send_text", numero, inicio, "erro", {"erro": str(e)[:200]})
            return MensagemEnviada(None, False, f"timeout ({self.timeout}s)")
        except httpx.HTTPError as e:
            self._log_evo("send_text", numero, inicio, "erro", {"erro": str(e)[:200]})
            return MensagemEnviada(None, False, f"erro de rede: {e}")

        if r.status_code == 429:
            self._log_evo("send_text", numero, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return MensagemEnviada(None, False, "rate limit (429) — chip em risco")
        erro_conexao = _erro_conexao_fechada(r.status_code, r.text)
        if erro_conexao:
            logger.error(
                "evolution.send_text.chip_sem_conexao status=%s body=%s",
                r.status_code, r.text[:200],
            )
            self._log_evo("send_text", numero, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return MensagemEnviada(None, False, erro_conexao)
        if r.status_code not in (200, 201):
            self._log_evo("send_text", numero, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return MensagemEnviada(None, False, f"HTTP {r.status_code}: {r.text[:200]}")

        try:
            data = r.json()
        except ValueError:
            self._log_evo("send_text", numero, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return MensagemEnviada(None, False, "resposta nao e JSON")

        # Envio real bem-sucedido: conta na janela global anti-banimento
        # (import local evita ciclo whatsapp -> rate_limit -> nada).
        # Condicional: o chip B de alerta (registrar_na_janela=False) nao
        # consome a janela anti-ban do chip principal (decisao do gestor).
        if self.registrar_na_janela:
            from app.services.rate_limit import registrar_envio
            registrar_envio()

        # Tenta extrair message ID de varios formatos comuns
        wa_id = None
        if isinstance(data, dict):
            key = data.get("key") if isinstance(data.get("key"), dict) else None
            wa_id = (
                (key or {}).get("id") if key else None
            ) or data.get("id") or data.get("messageId")
        self._log_evo("send_text", numero, inicio, "ok")
        return MensagemEnviada(wa_message_id=wa_id, mock=False, erro=None)


    def restart_instance(self) -> RestartResult:
        """Reinicia a instancia na Evolution (POST /instance/restart/{instance}).

        E o 'desliga e liga o modem' que recuperou o chip no incidente de
        2026-07-06: derruba o loop de reconexao travado e forca sessao nova a
        partir das credenciais salvas (sem QR, se a sessao ainda for valida).
        Usado pelo chip_monitor com cooldown e teto diario. NUNCA levanta.
        """
        if self.degradado:
            # Falha rapida sem HTTP: o auto-restart do chip_monitor vira no-op
            # inofensivo enquanto a credencial nao volta.
            return RestartResult(False, False, ERRO_DEGRADADO)
        if self.mock:
            logger.info("evolution.mock.restart_instance instance=%s", self.instance_name)
            return RestartResult(True, True, None, "mock — nada foi reiniciado")

        url = f"{self.base_url}/instance/restart/{self.instance_name}"
        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=25.0) as client:
                # v2.3.7 aceita POST (PUT retorna 404 — verificado no incidente)
                r = client.post(url, headers=self._headers())
        except httpx.TimeoutException as e:
            self._log_evo("restart_instance", self.instance_name, inicio, "erro",
                          {"erro": str(e)[:200]})
            return RestartResult(False, False, "timeout (25s) no restart")
        except httpx.HTTPError as e:
            self._log_evo("restart_instance", self.instance_name, inicio, "erro",
                          {"erro": str(e)[:200]})
            return RestartResult(False, False, f"erro de rede: {e}")

        if r.status_code in (200, 201):
            logger.warning(
                "evolution.restart_instance.ok instance=%s body=%s",
                self.instance_name, r.text[:120],
            )
            self._log_evo("restart_instance", self.instance_name, inicio, "ok")
            return RestartResult(True, False, None, "restart aceito pela Evolution")
        self._log_evo("restart_instance", self.instance_name, inicio, "erro",
                      {"status": r.status_code, "body": r.text[:200]})
        return RestartResult(
            False, False, f"HTTP {r.status_code}: {r.text[:200]}",
        )

    def connect_instance(self, numero: str | None = None) -> ConexaoResult:
        """Pede uma sessao de conexao na Evolution (GET /instance/connect/{instance}).

        - Sem `numero`: retorna QR (base64) pra escanear em Aparelhos Conectados.
        - Com `numero` (so digitos, com DDI, ex '5511999999999'): retorna
          pairing_code de 8 chars pra 'Conectar com numero de telefone'.

        Reusa a instancia existente (mesma credencial/nome); qualquer WhatsApp
        que escanear/parear vira o chip. Se a instancia ja estava 'open',
        retorna ja_conectado=True sem forcar novo pareamento. NUNCA levanta.
        """
        if self.degradado:
            return ConexaoResult(None, None, None, False, False, ERRO_DEGRADADO)
        if self.mock:
            logger.info("evolution.mock.connect_instance numero=%s", numero or "-")
            return ConexaoResult(
                qr_base64=None, qr_code=None, pairing_code=None,
                ja_conectado=True, mock=True, erro=None,
                detalhe="mock — sem chip real; nada pra parear",
            )

        url = f"{self.base_url}/instance/connect/{self.instance_name}"
        params = {"number": numero} if numero else None
        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=20.0) as client:
                r = client.get(url, headers=self._headers(), params=params)
        except httpx.TimeoutException as e:
            self._log_evo("connect_instance", self.instance_name, inicio, "erro",
                          {"erro": str(e)[:200]})
            return ConexaoResult(None, None, None, False, False, "timeout (20s) ao pedir conexao")
        except httpx.HTTPError as e:
            self._log_evo("connect_instance", self.instance_name, inicio, "erro",
                          {"erro": str(e)[:200]})
            return ConexaoResult(None, None, None, False, False, f"erro de rede: {e}")

        if r.status_code in (401, 403):
            self._log_evo("connect_instance", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return ConexaoResult(None, None, None, False, False, "api key invalida (401/403)")
        if r.status_code == 404:
            self._log_evo("connect_instance", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return ConexaoResult(
                None, None, None, False, False,
                f"instancia '{self.instance_name}' nao encontrada na Evolution",
            )
        if r.status_code not in (200, 201):
            self._log_evo("connect_instance", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return ConexaoResult(None, None, None, False, False, f"HTTP {r.status_code}: {r.text[:200]}")

        try:
            data = r.json()
        except ValueError:
            self._log_evo("connect_instance", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return ConexaoResult(None, None, None, False, False, "resposta da Evolution nao e JSON")
        if not isinstance(data, dict):
            self._log_evo("connect_instance", self.instance_name, inicio, "erro",
                          {"erro": "formato inesperado", "body": r.text[:200]})
            return ConexaoResult(None, None, None, False, False, "resposta em formato inesperado")

        # Instancia ja conectada: Evolution devolve bloco 'instance' com state=open.
        inst = data.get("instance") if isinstance(data.get("instance"), dict) else None
        if inst and inst.get("state") == "open":
            self._log_evo("connect_instance", self.instance_name, inicio, "ok",
                          {"ja_conectado": True})
            return ConexaoResult(None, None, None, True, False, None, detalhe="ja conectado")

        # QR pode vir em 'base64' (data URI ou base64 cru) ou aninhado em 'qrcode'.
        qr = data.get("base64") or data.get("qrcode")
        if isinstance(qr, dict):
            qr = qr.get("base64") or qr.get("code")
        code = data.get("code")
        pairing = data.get("pairingCode") or data.get("pairing_code")

        if not qr and not pairing and not code:
            self._log_evo("connect_instance", self.instance_name, inicio, "erro",
                          {"erro": "sem QR nem codigo", "body": str(data)[:200]})
            return ConexaoResult(
                None, None, None, False, False,
                "Evolution nao retornou QR nem codigo — tente 'Reiniciar chip'",
                detalhe=str(data)[:200],
            )
        if isinstance(qr, str) and qr and not qr.startswith("data:"):
            qr = f"data:image/png;base64,{qr}"

        logger.warning(
            "evolution.connect_instance instancia=%s por_numero=%s qr=%s pairing=%s",
            self.instance_name, "sim" if numero else "nao",
            "sim" if qr else "nao", "sim" if pairing else "nao",
        )
        self._log_evo("connect_instance", self.instance_name, inicio, "ok")
        return ConexaoResult(
            qr_base64=qr if isinstance(qr, str) else None,
            qr_code=code if isinstance(code, str) else None,
            pairing_code=pairing if isinstance(pairing, str) else None,
            ja_conectado=False, mock=False, erro=None,
        )

    def logout_instance(self) -> LogoutResult:
        """Encerra a sessao atual (DELETE /instance/logout/{instance}).

        Desconecta o numero pareado de proposito, pra parear OUTRO (troca de
        chip apos banimento). Idempotente: 'ja desconectado' conta como sucesso.
        NUNCA levanta.
        """
        if self.degradado:
            return LogoutResult(False, False, ERRO_DEGRADADO)
        if self.mock:
            logger.info("evolution.mock.logout_instance instance=%s", self.instance_name)
            return LogoutResult(True, True, None, "mock — nada foi desconectado")

        url = f"{self.base_url}/instance/logout/{self.instance_name}"
        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=20.0) as client:
                r = client.delete(url, headers=self._headers())
        except httpx.TimeoutException as e:
            self._log_evo("logout_instance", self.instance_name, inicio, "erro",
                          {"erro": str(e)[:200]})
            return LogoutResult(False, False, "timeout (20s) no logout")
        except httpx.HTTPError as e:
            self._log_evo("logout_instance", self.instance_name, inicio, "erro",
                          {"erro": str(e)[:200]})
            return LogoutResult(False, False, f"erro de rede: {e}")

        if r.status_code in (200, 201):
            logger.warning("evolution.logout_instance.ok instance=%s", self.instance_name)
            self._log_evo("logout_instance", self.instance_name, inicio, "ok")
            return LogoutResult(True, False, None, "sessao encerrada")
        corpo = (r.text or "").lower()
        # Frase CONTIGUA (nao 'not' + 'connect' soltos): senao um 5xx de infra da
        # Evolution ('could not connect to redis') seria lido como sucesso 'ja
        # desconectado' numa operacao destrutiva. So a frase exata conta.
        if "not connected" in corpo or "does not exist" in corpo:
            self._log_evo("logout_instance", self.instance_name, inicio, "ok",
                          {"ja_desconectado": True})
            return LogoutResult(True, False, None, "ja estava desconectado")
        self._log_evo("logout_instance", self.instance_name, inicio, "erro",
                      {"status": r.status_code, "body": r.text[:200]})
        return LogoutResult(False, False, f"HTTP {r.status_code}: {r.text[:200]}")

    def get_numero_conectado(self) -> str | None:
        """Melhor-esforco: numero (so digitos) pareado na instancia, via
        /instance/fetchInstances. Retorna None se indisponivel. NUNCA levanta.

        Usado pra confirmar na tela 'conectou o numero X' depois do pareamento.
        """
        if self.mock or self.degradado or not (self.base_url and self.instance_name):
            return None
        url = f"{self.base_url}/instance/fetchInstances"
        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                r = client.get(url, headers=self._headers(), params={"instanceName": self.instance_name})
            if r.status_code != 200:
                self._log_evo("fetch_instances", self.instance_name, inicio, "erro",
                              {"status": r.status_code, "body": r.text[:200]})
                return None
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            self._log_evo("fetch_instances", self.instance_name, inicio, "erro",
                          {"erro": str(e)[:200]})
            return None

        itens = data if isinstance(data, list) else [data]
        for it in itens:
            if not isinstance(it, dict):
                continue
            inst = it.get("instance") if isinstance(it.get("instance"), dict) else it
            owner = inst.get("ownerJid") or inst.get("owner") or inst.get("number")
            if isinstance(owner, str) and owner:
                digitos = "".join(c for c in owner.split("@", 1)[0] if c.isdigit())
                self._log_evo("fetch_instances", self.instance_name, inicio, "ok")
                return digitos or None
        # HTTP ok mas resposta sem numero pareado: registra como erro pra
        # diagnostico (metodo e melhor-esforco, caller so recebe None).
        self._log_evo("fetch_instances", self.instance_name, inicio, "erro",
                      {"erro": "resposta sem numero pareado"})
        return None

    def get_group_participants(self, group_jid: str) -> GrupoParticipantes:
        """Lista membros atuais do grupo (GET /group/participants/{instance}).

        Usado como fallback do webhook GROUP_PARTICIPANTS_UPDATE — Evolution v2
        nem sempre dispara webhook quando alguem entra via link de convite, mas
        a query de membros sempre reflete o estado atual.

        Retorna numeros normalizados pra string de digitos (sem sufixo @lid /
        @s.whatsapp.net). NUNCA levanta excecao.
        """
        if self.degradado:
            return GrupoParticipantes([], False, ERRO_DEGRADADO)
        if self.mock:
            return GrupoParticipantes(
                numeros=[], mock=True, erro=None,
                detalhe="mock — nao consulta participantes reais",
            )

        url = f"{self.base_url}/group/participants/{self.instance_name}"
        params = {"groupJid": group_jid}
        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                r = client.get(url, headers=self._headers(), params=params)
        except httpx.TimeoutException as e:
            self._log_evo("group_participants", group_jid, inicio, "erro", {"erro": str(e)[:200]})
            return GrupoParticipantes([], False, f"timeout ({self.timeout}s)")
        except httpx.HTTPError as e:
            self._log_evo("group_participants", group_jid, inicio, "erro", {"erro": str(e)[:200]})
            return GrupoParticipantes([], False, f"erro de rede: {e}")

        if r.status_code in (401, 403):
            self._log_evo("group_participants", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoParticipantes([], False, "api key invalida (401/403)")
        if r.status_code == 429:
            self._log_evo("group_participants", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoParticipantes([], False, "rate limit (429)")
        if r.status_code >= 500:
            self._log_evo("group_participants", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoParticipantes([], False, f"Evolution caiu (HTTP {r.status_code})")
        if r.status_code != 200:
            self._log_evo("group_participants", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoParticipantes([], False, f"HTTP {r.status_code}: {r.text[:200]}")

        try:
            data = r.json()
        except ValueError:
            self._log_evo("group_participants", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GrupoParticipantes([], False, "resposta nao e JSON")

        participants_raw = (
            data.get("participants") if isinstance(data, dict) else data
        ) or []
        if not isinstance(participants_raw, list):
            self._log_evo("group_participants", group_jid, inicio, "erro",
                          {"erro": "campo participants em formato inesperado",
                           "body": str(data)[:200]})
            return GrupoParticipantes([], False, "campo participants em formato inesperado")

        numeros: list[str] = []
        for p in participants_raw:
            if not isinstance(p, dict):
                continue
            # Evolution v2 pode retornar 'phoneNumber' (5511...@s.whatsapp.net)
            # ou apenas 'id' (@lid no formato linked id). Preferimos phoneNumber
            # quando vier; senao tenta extrair de id.
            raw = (
                p.get("phoneNumber")
                or p.get("number")
                or p.get("id")
                or ""
            )
            if not isinstance(raw, str):
                continue
            # Extrai prefixo de digitos antes de '@' ou ':'
            cand = raw.split("@", 1)[0].split(":", 1)[0]
            digitos = "".join(c for c in cand if c.isdigit())
            if digitos:
                numeros.append(digitos)

        logger.debug(
            "evolution.get_group_participants.ok group=%s total=%d",
            group_jid, len(numeros),
        )
        self._log_evo("group_participants", group_jid, inicio, "ok",
                      {"participantes": len(numeros)})
        return GrupoParticipantes(numeros=numeros, mock=False, erro=None)

    def listar_grupos(self, forcar: bool = False) -> GruposDoChip:
        """Lista os grupos que o chip participa (GET /group/fetchAllGroups).

        Alimenta o picker de "conectar grupo existente". getParticipants=false
        porque so precisamos de JID/nome/tamanho — a resposta com participantes
        e pesada e lenta. Timeout proprio (TIMEOUT_FETCH_GRUPOS_S) porque o
        endpoint varre todos os grupos do chip. NUNCA levanta excecao.

        So o caminho real passa pelo cache (CACHE_GRUPOS_TTL_S); mock e
        degradado respondem na hora. forcar=True ignora o cache, exceto se uma
        varredura em voo acabou de preenche-lo.
        """
        if self.degradado:
            return GruposDoChip([], False, ERRO_DEGRADADO)
        if self.mock:
            return GruposDoChip(
                grupos=[
                    GrupoDoChip(
                        group_jid=_mock_group_jid(),
                        nome=f"Grupo mock {letra}",
                        participantes=3,
                        foto_url=None,
                    )
                    for letra in ("A", "B", "C")
                ],
                mock=True,
                erro=None,
                detalhe="mock — nao consulta grupos reais",
            )

        global _cache_grupos
        pedido_em = time.monotonic()
        with _cache_grupos_lock:
            if _cache_grupos is not None:
                gravado_em, cacheado = _cache_grupos
                # Gravado depois do pedido = a varredura que este pedido
                # esperou no lock: vale ate com forcar, senao viraria 2a varredura.
                if gravado_em >= pedido_em or (
                    not forcar and time.monotonic() - gravado_em < CACHE_GRUPOS_TTL_S
                ):
                    return cacheado
            res = self._varrer_grupos()
            if res.erro is None:
                _cache_grupos = (time.monotonic(), res)
            return res

    def _varrer_grupos(self) -> GruposDoChip:
        """A chamada HTTP de verdade; so listar_grupos chama (cache na frente)."""
        url = f"{self.base_url}/group/fetchAllGroups/{self.instance_name}"
        params = {"getParticipants": "false"}
        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=TIMEOUT_FETCH_GRUPOS_S) as client:
                r = client.get(url, headers=self._headers(), params=params)
        except httpx.TimeoutException as e:
            self._log_evo("fetch_groups", self.instance_name, inicio, "erro",
                          {"erro": str(e)[:200]})
            return GruposDoChip(
                [], False,
                f"timeout ao listar grupos ({TIMEOUT_FETCH_GRUPOS_S:.0f}s) — "
                "tente de novo ou use o link de convite",
            )
        except httpx.HTTPError as e:
            self._log_evo("fetch_groups", self.instance_name, inicio, "erro",
                          {"erro": str(e)[:200]})
            return GruposDoChip([], False, f"erro de rede: {e}")

        erro_conexao = _erro_conexao_fechada(r.status_code, r.text)
        if erro_conexao:
            logger.error(
                "evolution.fetch_groups.chip_sem_conexao status=%s body=%s",
                r.status_code, r.text[:200],
            )
            self._log_evo("fetch_groups", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GruposDoChip([], False, erro_conexao)
        if r.status_code in (401, 403):
            self._log_evo("fetch_groups", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GruposDoChip([], False, "api key invalida (401/403)")
        if r.status_code == 429:
            self._log_evo("fetch_groups", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GruposDoChip([], False, "rate limit (429)")
        if r.status_code >= 500:
            self._log_evo("fetch_groups", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GruposDoChip([], False, f"Evolution caiu (HTTP {r.status_code})")
        if r.status_code != 200:
            self._log_evo("fetch_groups", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GruposDoChip([], False, f"HTTP {r.status_code}: {r.text[:200]}")

        try:
            data = r.json()
        except ValueError:
            self._log_evo("fetch_groups", self.instance_name, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return GruposDoChip([], False, "resposta da Evolution nao e JSON")

        # Evolution v2 responde lista direta; versoes/forks podem embrulhar em
        # {"groups": [...]}. Parse defensivo pros dois formatos.
        if isinstance(data, list):
            itens = data
        elif isinstance(data, dict):
            itens = data.get("groups") or []
        else:
            itens = []
        if not isinstance(itens, list):
            self._log_evo("fetch_groups", self.instance_name, inicio, "erro",
                          {"erro": "campo de grupos em formato inesperado",
                           "body": str(data)[:200]})
            return GruposDoChip([], False, "campo de grupos em formato inesperado")

        grupos: list[GrupoDoChip] = []
        for g in itens:
            if not isinstance(g, dict):
                continue
            jid = g.get("id") or g.get("groupJid")
            if not isinstance(jid, str) or not jid:
                continue
            nome = g.get("subject") or g.get("name")
            tamanho = g.get("size")
            foto = g.get("pictureUrl")
            grupos.append(
                GrupoDoChip(
                    group_jid=jid,
                    nome=nome if isinstance(nome, str) and nome else "(grupo sem nome)",
                    participantes=tamanho if isinstance(tamanho, int) else None,
                    foto_url=foto if isinstance(foto, str) and foto else None,
                )
            )

        # Ordena por nome — lista estavel no picker
        grupos.sort(key=lambda gr: gr.nome.lower())
        logger.info("evolution.fetch_groups.ok total=%d", len(grupos))
        self._log_evo("fetch_groups", self.instance_name, inicio, "ok",
                      {"grupos": len(grupos)})
        return GruposDoChip(grupos=grupos, mock=False, erro=None)

    def set_group_picture(self, group_jid: str, image_path: str) -> FotoGrupoResult:
        """Define a foto do grupo via Evolution v2 (POST /group/updateGroupPicture).

        image_path: caminho local de arquivo de imagem (png/jpg). Vai como base64.
        Em mock: sempre sucesso simulado.
        """
        if self.degradado:
            return FotoGrupoResult(False, False, ERRO_DEGRADADO)
        if self.mock:
            logger.info("evolution.mock.set_group_picture group=%s path=%s", group_jid, image_path)
            return FotoGrupoResult(
                sucesso=True, mock=True, erro=None,
                detalhe=f"mock — nao tocou na imagem real ({image_path})",
            )

        try:
            with open(image_path, "rb") as f:
                import base64
                b64 = base64.b64encode(f.read()).decode("ascii")
        except OSError as e:
            return FotoGrupoResult(
                sucesso=False, mock=False,
                erro=f"nao consegui ler foto: {e}",
            )

        url = f"{self.base_url}/group/updateGroupPicture/{self.instance_name}"
        params = {"groupJid": group_jid}
        payload = {"image": b64}

        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                r = client.post(url, headers=self._headers(), json=payload, params=params)
        except httpx.TimeoutException as e:
            self._log_evo("set_group_picture", group_jid, inicio, "erro", {"erro": str(e)[:200]})
            return FotoGrupoResult(False, False, f"timeout ({self.timeout}s)")
        except httpx.HTTPError as e:
            self._log_evo("set_group_picture", group_jid, inicio, "erro", {"erro": str(e)[:200]})
            return FotoGrupoResult(False, False, f"erro de rede: {e}")

        if r.status_code in (200, 201):
            logger.info("evolution.set_group_picture.ok group=%s", group_jid)
            self._log_evo("set_group_picture", group_jid, inicio, "ok")
            return FotoGrupoResult(True, False, None, detalhe=r.text[:200])
        self._log_evo("set_group_picture", group_jid, inicio, "erro",
                      {"status": r.status_code, "body": r.text[:200]})
        if r.status_code in (401, 403):
            return FotoGrupoResult(False, False, "api key invalida (401/403)")
        if r.status_code == 429:
            return FotoGrupoResult(False, False, "rate limit (429)")
        if r.status_code >= 500:
            return FotoGrupoResult(False, False, f"Evolution caiu (HTTP {r.status_code})")
        return FotoGrupoResult(False, False, f"HTTP {r.status_code}: {r.text[:200]}")

    def info_grupo(self, group_jid: str) -> InfoGrupo:
        """Nome, foto e admins de um grupo (GET /group/findGroupInfos/{instance}).

        So leitura, nao entra nem mexe no grupo. NUNCA levanta excecao.
        """
        if self.degradado:
            return InfoGrupo(None, None, [], False, ERRO_DEGRADADO)
        if self.mock:
            return InfoGrupo(
                nome=None, foto_url=None, admins=[], mock=True, erro=None,
                detalhe="mock, nao consulta o grupo real",
            )

        url = f"{self.base_url}/group/findGroupInfos/{self.instance_name}"
        params = {"groupJid": group_jid}
        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                r = client.get(url, headers=self._headers(), params=params)
        except httpx.TimeoutException as e:
            self._log_evo("group_info", group_jid, inicio, "erro", {"erro": str(e)[:200]})
            return InfoGrupo(None, None, [], False, f"timeout ({self.timeout}s)")
        except httpx.HTTPError as e:
            self._log_evo("group_info", group_jid, inicio, "erro", {"erro": str(e)[:200]})
            return InfoGrupo(None, None, [], False, f"erro de rede: {e}")

        erro_conexao = _erro_conexao_fechada(r.status_code, r.text)
        if erro_conexao or r.status_code != 200:
            self._log_evo("group_info", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return InfoGrupo(
                None, None, [], False, erro_conexao or f"HTTP {r.status_code}: {r.text[:200]}",
            )
        try:
            data = r.json()
        except ValueError:
            self._log_evo("group_info", group_jid, inicio, "erro",
                          {"status": r.status_code, "body": r.text[:200]})
            return InfoGrupo(None, None, [], False, "resposta nao e JSON")
        if not isinstance(data, dict):
            self._log_evo("group_info", group_jid, inicio, "erro",
                          {"erro": "formato inesperado", "body": str(data)[:200]})
            return InfoGrupo(None, None, [], False, "resposta em formato inesperado")

        nome = data.get("subject") or data.get("name")
        foto = data.get("pictureUrl") or data.get("profilePicUrl")
        admins: list[str] = []
        for p in data.get("participants") or []:
            if not isinstance(p, dict) or p.get("admin") not in ("admin", "superadmin"):
                continue
            raw = p.get("phoneNumber") or p.get("number") or p.get("id") or ""
            if not isinstance(raw, str) or raw.endswith("@lid"):
                continue
            digitos = "".join(c for c in raw.split("@", 1)[0].split(":", 1)[0] if c.isdigit())
            if digitos:
                admins.append(digitos)
        self._log_evo("group_info", group_jid, inicio, "ok", {"admins": len(admins)})
        return InfoGrupo(
            nome=nome if isinstance(nome, str) and nome else None,
            foto_url=foto if isinstance(foto, str) and foto else None,
            admins=admins, mock=False, erro=None,
        )

    def set_group_subject(self, group_jid: str, nome: str) -> AssuntoGrupoResult:
        """Troca o nome do grupo (POST /group/updateGroupSubject/{instance}).
        Em mock: sempre sucesso simulado. NUNCA levanta excecao."""
        if self.degradado:
            return AssuntoGrupoResult(False, False, ERRO_DEGRADADO)
        if self.mock:
            logger.info("evolution.mock.set_group_subject group=%s nome=%r", group_jid, nome)
            return AssuntoGrupoResult(True, True, None, detalhe="mock, nome nao foi trocado")

        url = f"{self.base_url}/group/updateGroupSubject/{self.instance_name}"
        params = {"groupJid": group_jid}
        inicio = time.monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                r = client.post(url, headers=self._headers(), json={"subject": nome}, params=params)
        except httpx.TimeoutException as e:
            self._log_evo("set_group_subject", group_jid, inicio, "erro", {"erro": str(e)[:200]})
            return AssuntoGrupoResult(False, False, f"timeout ({self.timeout}s)")
        except httpx.HTTPError as e:
            self._log_evo("set_group_subject", group_jid, inicio, "erro", {"erro": str(e)[:200]})
            return AssuntoGrupoResult(False, False, f"erro de rede: {e}")
        if r.status_code in (200, 201):
            self._log_evo("set_group_subject", group_jid, inicio, "ok")
            return AssuntoGrupoResult(True, False, None, detalhe=r.text[:200])
        self._log_evo("set_group_subject", group_jid, inicio, "erro",
                      {"status": r.status_code, "body": r.text[:200]})
        erro_conexao = _erro_conexao_fechada(r.status_code, r.text)
        return AssuntoGrupoResult(
            False, False, erro_conexao or f"HTTP {r.status_code}: {r.text[:200]}",
        )


def get_evolution_client() -> EvolutionClient:
    """Factory pra DI em routers."""
    return EvolutionClient()


def nome_instancia_alerta() -> str:
    """Nome da instancia Evolution do chip B de alerta.

    Env ALERT_EVOLUTION_INSTANCE ausente: default 'nous-alerta'.
    Env presente mas VAZIA: retorna '' e funciona como kill switch do canal
    (enviar_alerta_out_of_band pula a instancia de alerta).
    """
    val = os.getenv("ALERT_EVOLUTION_INSTANCE")
    if val is None:
        return "nous-alerta"
    return val.strip()


def get_alert_evolution_client() -> EvolutionClient:
    """Factory do cliente da instancia de alerta (chip B).

    Mesma EVOLUTION_API_URL e EVOLUTION_API_KEY do chip principal (vem do env
    no construtor); muda so o instanceName no path das rotas, exatamente como
    a Evolution v2 espera. Nasce com registrar_na_janela=False: alerta enviado
    pelo chip B nao consome a janela anti-ban do chip principal. Em
    EVOLUTION_MOCK=true este cliente tambem vira mock (dev local seguro).
    """
    return EvolutionClient(
        instance_name=nome_instancia_alerta(),
        registrar_na_janela=False,
    )
