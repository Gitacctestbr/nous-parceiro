import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from app.schemas.closer import CloserOut
from app.schemas.lead import LeadOut, _normalizar_numero


_TEM_ESQUEMA = re.compile(r"^[a-z][a-z0-9+.\-]*://", re.IGNORECASE)
_LINK_DENTRO = re.compile(r"https?://\S+", re.IGNORECASE)
_ESQUEMA_TORTO = re.compile(r"^(https?)(?::/{0,2}|//)(.+)$", re.IGNORECASE)
_PONTUACAO_FINAL = ".,;:!?)]}>\"'"
# host de verdade tem ponto: "meet.google.com". "a combinar" nao vira link.
_HOST_COM_PONTO = re.compile(r"^https?://[^/?#\s.@]+(\.[^/?#\s.@]+)+([/?#]\S*)?$", re.IGNORECASE)

LINK_INVALIDO = (
    "O link da call não parece um endereço de reunião. "
    "Cole o link do Meet ou do Zoom (ex. meet.google.com/abc-defg-hij) ou deixe em branco."
)


def normalizar_link_call(v):
    """Completa o "https://" quando a pessoa cola so "meet.google.com/abc".

    Regra unica de criar e editar (16/11/2026, pedido do gestor): digitar o
    esquema na mao era atrito em todo cadastro. Link que ja traz esquema
    (http://, https://) fica como veio. Vazio vira None. Tambem salva os
    tropecos comuns: convite inteiro colado (pega so o link de dentro, sem a
    pontuacao do fim da frase), "https:/x" ou "https//x" digitado torto.

    O que NAO parece link (sem ponto no endereco: "a combinar", "zoom", "-")
    volta EXATAMENTE como veio, pra validacao recusar: completar "https://"
    nisso fabricaria um link falso que a macro mandaria pro lead.

    O espelho no front e `normalizarLink` em `frontend/src/lib/formato.ts`:
    mudou aqui, mude la.
    """
    if v is None or not isinstance(v, str):
        return v
    bruto = v.strip()
    if not bruto:
        return None
    dentro = _LINK_DENTRO.search(bruto)
    if dentro:
        candidato = dentro.group(0)
        # So corta pontuacao quando o link veio de DENTRO de uma frase. Link
        # colado sozinho fica inteiro (ha links que terminam em "}" ou ")").
        if candidato != bruto:
            candidato = candidato.rstrip(_PONTUACAO_FINAL)
    else:
        if len(bruto.split()) > 1:
            return bruto
        torto = _ESQUEMA_TORTO.match(bruto)
        if torto:
            candidato = f"{torto.group(1).lower()}://{torto.group(2).lstrip('/')}"
        elif _TEM_ESQUEMA.match(bruto):
            candidato = bruto
        else:
            candidato = "https://" + bruto.lstrip("/")
    return candidato if _HOST_COM_PONTO.match(candidato) else bruto


def validar_link_call(v: str | None) -> None:
    """Levanta ValueError com frase leiga se o link nao e um endereco http(s)."""
    if not v:
        return
    if not _HOST_COM_PONTO.match(v):
        raise ValueError(LINK_INVALIDO)
    try:
        HttpUrl(v)
    except Exception as e:
        raise ValueError(LINK_INVALIDO) from e


from app.schemas.funil import Funil  # noqa: E402
Estado = Literal[
    "cadastrada",
    "grupo_criando",
    "grupo_criado",
    "em_cadencia",
    "confirmada",
    "ambigua",
    "sem_resposta",
    "call_realizada",
    "no_show",
    "cancelada",
]


class LeadInline(BaseModel):
    """Lead inline no payload de criar call. Se numero ja existe no banco,
    o servidor reaproveita; senao cria um novo lead com este nome."""

    nome: str = Field(min_length=1, max_length=120)
    numero_whatsapp: str = Field(min_length=1, max_length=30)

    @field_validator("numero_whatsapp")
    @classmethod
    def _normalizar(cls, v: str) -> str:
        return _normalizar_numero(v)


class MacroSelecionadaInput(BaseModel):
    """Macro escolhida no momento de cadastrar a call, com horario opcional."""

    macro_catalogo_id: uuid.UUID
    previsto_para: datetime | None = Field(
        default=None,
        description=(
            "Quando a macro deve ser disparada. Se None, o servidor usa a sugestao "
            "automatica do macro_planner (offset/janela/heuristica de fase)."
        ),
    )
    ja_enviada_manual: bool = Field(
        default=False,
        description=(
            "O gestor JA mandou essa macro pelo celular dele (grupo criado na "
            "mao antes do cadastro). Entra so como registro historico "
            "(estado enviada_manual) — nunca sera disparada, horario ignorado."
        ),
    )
    texto_personalizado: str | None = Field(
        default=None,
        max_length=4000,
        description=(
            "Texto proprio desta call pra esta macro (aceita os mesmos campos "
            "automaticos do catalogo). Vazio = usa o texto do catalogo."
        ),
    )


class CallCreate(BaseModel):
    lead: LeadInline
    closer_id: uuid.UUID = Field(
        description="ID do closer que vai entrar no grupo junto com o lead. Obrigatorio.",
    )
    data_hora: datetime
    funil: Funil
    funil_texto_livre: str | None = Field(default=None, max_length=200)
    contexto: str = Field(min_length=1)
    link_call: str | None = Field(default=None, max_length=500)
    observacao: str | None = None
    nome_grupo: str | None = Field(
        default=None, max_length=200,
        description="Nome custom do grupo. Aceita {nome_lead}. Se vazio, usa default do sistema.",
    )
    foto_grupo_path: str | None = Field(
        default=None, max_length=400,
        description="Path local da foto (vem do /api/calls/upload-foto-grupo). Se vazio, usa default.",
    )
    lembrete_vespera_texto: str | None = Field(
        default=None, max_length=2000,
        description="Texto proprio do lembrete de vespera no privado ({nome}, {hora}). Vazio = padrao.",
    )
    lembrete_dia_texto: str | None = Field(
        default=None, max_length=2000,
        description="Texto proprio do lembrete do dia no privado ({nome}, {hora}). Vazio = padrao.",
    )
    macros_selecionadas: list[MacroSelecionadaInput] | None = Field(
        default=None,
        description=(
            "Macros que entram na cadencia desta call, com horario por macro. "
            "Se None, o servidor aplica a sugestao automatica completa."
        ),
    )
    grupo_existente_link: str | None = Field(
        default=None, max_length=500,
        description=(
            "Link de convite (chat.whatsapp.com/...) de um grupo JA criado na mao. "
            "Se vier, o Nous adota esse grupo em vez de criar um novo: o chip entra "
            "pelo link e passa a gerenciar as macros. nome_grupo/foto sao ignorados "
            "nesse caso (o grupo ja existe com nome proprio)."
        ),
    )
    grupo_existente_jid: str | None = Field(
        default=None, max_length=80,
        description=(
            "JID de um grupo que o chip JA participa, escolhido no picker "
            "(GET /api/whatsapp/grupos). Alternativa ao grupo_existente_link — "
            "mutuamente exclusivos."
        ),
    )
    grupo_existente_nome: str | None = Field(
        default=None, max_length=120,
        description="Nome do grupo como veio do picker (acompanha grupo_existente_jid).",
    )

    @field_validator("link_call", mode="before")
    @classmethod
    def _completar_link(cls, v):
        return normalizar_link_call(v)

    @model_validator(mode="after")
    def _validar(self):
        if self.funil in ("mkt", "outro") and not self.funil_texto_livre:
            raise ValueError("funil_texto_livre obrigatorio quando funil e 'mkt' ou 'outro'")
        validar_link_call(self.link_call)
        if self.grupo_existente_link and self.grupo_existente_jid:
            raise ValueError(
                "grupo_existente_link e grupo_existente_jid sao mutuamente exclusivos — "
                "escolha o grupo na lista OU cole o link"
            )
        return self


TipoComparecimento = Literal["primeira", "remarcacao"]

ResultadoRetroativo = Literal["realizada_primeira", "realizada_remarcacao", "no_show"]


class CallRetroativaCreate(BaseModel):
    """Body do POST /api/calls/retroativa: registrar call que JA aconteceu.

    So historico/metricas: a call nasce DIRETO no estado final, sem grupo,
    sem macros, sem cadencia, sem tentativas de remarcacao. Nada dispara.
    Funcionalidade opcional (decisao 2026-07-11): o gestor usa se quiser
    completar o retrato das metricas; nunca e obrigacao do fluxo.
    """

    lead: LeadInline
    closer_id: uuid.UUID | None = Field(
        default=None,
        description="Closer da call, se lembrar. Opcional no retroativo.",
    )
    data_hora: datetime = Field(description="Quando a call ACONTECEU (precisa estar no passado).")
    funil: Funil
    funil_texto_livre: str | None = Field(default=None, max_length=200)
    contexto: str | None = Field(
        default=None,
        description="Opcional no retroativo — default 'registro retroativo (sem cadencia)'.",
    )
    observacao: str | None = None
    resultado: ResultadoRetroativo = Field(
        description=(
            "Desfecho da call: realizada_primeira (compareceu de primeira), "
            "realizada_remarcacao (faltou e compareceu depois) ou no_show (nunca veio)."
        ),
    )

    @model_validator(mode="after")
    def _validar(self):
        if self.funil in ("mkt", "outro") and not self.funil_texto_livre:
            raise ValueError("funil_texto_livre obrigatorio quando funil e 'mkt' ou 'outro'")
        return self


class MarcarRealizadaInput(BaseModel):
    """Body do PATCH /api/calls/{id}/marcar-realizada.

    Presenca e SEMPRE confirmada manualmente pelo gestor. tipo_comparecimento
    distingue se o lead apareceu na call original (primeira) ou numa remarcacao
    (a call ja tinha virado no_show e foi recuperada).
    """

    tipo_comparecimento: TipoComparecimento


class ConectarGrupoInput(BaseModel):
    """Body do POST /api/calls/{id}/conectar-grupo: adota um grupo ja existente.

    Dois caminhos, exatamente UM deve vir preenchido:
    - `link`: link de convite colado pelo gestor (fluxo original).
    - `group_jid` (+ `nome` opcional): grupo escolhido no picker da lista de
      grupos do chip (GET /api/whatsapp/grupos), desde 2026-07-11.
    """

    link: str | None = Field(
        default=None, min_length=4, max_length=500,
        description="Link de convite do grupo (chat.whatsapp.com/...) ou so o codigo.",
    )
    group_jid: str | None = Field(
        default=None, min_length=4, max_length=80,
        description="JID do grupo escolhido no picker (ex: 12036...@g.us).",
    )
    nome: str | None = Field(
        default=None, max_length=120,
        description="Nome do grupo como veio do picker (so exibicao/registro).",
    )

    @model_validator(mode="after")
    def _exatamente_um(self):
        if bool(self.link) == bool(self.group_jid):
            raise ValueError("informe OU o link de convite OU o grupo escolhido na lista (exatamente um)")
        return self


class GrupoOut(BaseModel):
    """Snapshot do grupo de WhatsApp associado a call (None se ainda nao criado)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    group_jid: str | None
    nome_grupo: str
    link_convite_grupo: str | None
    metodo_entrada: str | None
    origem: str = "criado_nous"
    tentativas_convite: int
    entrou_em: datetime | None
    criado_em_wpp: datetime | None
    created_at: datetime


class MacroSelecionadaOut(BaseModel):
    """Macro que foi marcada pra entrar nessa call (read da call_macro_selecionada)."""

    id: uuid.UUID  # id da call_macro_selecionada (nao da macro)
    macro_catalogo_id: uuid.UUID
    codigo: str
    titulo: str
    fase: str
    posicao_snapshot: int
    previsto_para_estimado: datetime | None
    ja_enviada_manual: bool = False
    ancora: Literal["relativa", "absoluta"] = "relativa"
    offset_minutos: int | None = None


class MacroSugeridaOut(BaseModel):
    """Macro candidata exibida na UI no momento de cadastrar a call."""

    macro_catalogo_id: uuid.UUID
    codigo: str
    titulo: str
    fase: str
    posicao: int
    template: str
    previsto_para_estimado: datetime | None
    sugerido_ativo: bool
    motivo_sugestao: str


class MacrosSugeridasResposta(BaseModel):
    """Resposta do GET /api/calls/macros-sugeridas."""

    janela_temporal: str  # "5+_dias" | "2-4_dias" | "1_dia" | "mesmo_dia" | "passado"
    aviso: str
    macros: list[MacroSugeridaOut]


class MacroAgendadaOut(BaseModel):
    """Item da fila de disparo — uma macro pronta pra ser enviada."""

    id: uuid.UUID
    macro_catalogo_id: uuid.UUID
    titulo: str
    fase: str
    texto_renderizado: str
    previsto_para: datetime
    estado: str  # pendente | enviada | falhou | descartada | cancelada | aguardando_decisao_humana | enviada_manual
    enviado_em: datetime | None
    tentativas_envio: int
    erro_ultimo_envio: str | None
    corte_automatico: bool = Field(
        default=False,
        description=(
            "True quando o robo cortou essa mensagem por causa da data da call "
            "(nao foi o gestor). Remarcar a call traz ela de volta pra fila."
        ),
    )


class MacroPuladaOut(BaseModel):
    macro_catalogo_id: uuid.UUID
    titulo: str
    motivo: str


class RelatorioGeracaoOut(BaseModel):
    call_id: uuid.UUID
    geradas: int
    puladas: list[MacroPuladaOut]
    ja_existiam: bool
    erro: str | None = None


class MacroAgendadaPatch(BaseModel):
    """Edicao parcial de macro_agendada: horario e/ou texto desta call.

    `texto_renderizado` (2026-08-12) permite adaptar UMA call sem tocar no
    catalogo do funil. Caso de origem: call presencial no meio de um funil
    online — o endereco do escritorio nao pode vazar pros proximos leads.
    Ambos os campos sao opcionais, mas pelo menos um tem que vir.
    """

    previsto_para: datetime | None = None
    texto_renderizado: str | None = Field(default=None, min_length=1, max_length=4096)


class StatusMensagens(BaseModel):
    """Status do canal de mensagens agendadas pra essa call."""

    pendentes: int
    proxima_em: datetime | None
    proxima_titulo: str | None
    aguardando_entrada_grupo: bool
    pausada: bool
    resumo: str


class StatusAgente(BaseModel):
    """Status do agente Claude pra essa call (responde inbound automaticamente?)."""

    estado: Literal[
        "ativo",
        "desativado_por_call",
        "desativado_global",
        "shadow_mode",
        "envios_pausados",
    ]
    resumo: str


class StatusReagendamento(BaseModel):
    """Status da cadencia automatica de remarcacao apos no_show."""

    estado: Literal["ativo", "inativo", "em_andamento"]
    resumo: str
    quando_pode_disparar: datetime | None = None
    tentativas_total: int = 0
    tentativas_enviadas: int = 0


class StatusEnviosOut(BaseModel):
    """Painel consolidado de status pra UI de detalhe da call."""

    mensagens: StatusMensagens
    agente: StatusAgente
    reagendamento: StatusReagendamento


class CallOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    lead: LeadOut
    closer: CloserOut | None = None
    data_hora: datetime
    funil: Funil
    funil_texto_livre: str | None
    contexto: str
    link_call: str | None
    nome_grupo: str | None = None
    foto_grupo_path: str | None = None
    estado: Estado
    tipo_comparecimento: TipoComparecimento | None = None
    grupo: GrupoOut | None = None
    erro_criacao_grupo: str | None = None
    envios_pausados_em: datetime | None = None
    agente_desativado_em: datetime | None = None
    macros_selecionadas: list[MacroSelecionadaOut] = []
    origem_registro: Literal["nous", "retroativo"] = "nous"
    realizada_em: datetime | None = None
    no_show_em: datetime | None = None
    created_at: datetime
    updated_at: datetime


# ── Edicao de call agendada (2026-07-31) ─────────────────────────────────

class LeadEditInline(BaseModel):
    """Dados do lead dentro do payload de edicao da call.

    Nao existe PATCH /api/leads/{id} de proposito: a semantica aqui e "editar o
    lead DESTA call", e so por essa porta da pra avisar que o lead pode estar em
    outras calls (o registro e compartilhado por numero).
    """

    nome: str | None = Field(default=None, min_length=1, max_length=120)
    numero_whatsapp: str | None = Field(default=None, min_length=1, max_length=30)

    @field_validator("numero_whatsapp")
    @classmethod
    def _normalizar(cls, v: str | None) -> str | None:
        return _normalizar_numero(v) if v else v


class MacroSelecionadaEdit(BaseModel):
    """Macro na edicao: horario resolvido pela UI + como ancorar esse horario."""

    macro_catalogo_id: uuid.UUID
    previsto_para: datetime | None = None
    ja_enviada_manual: bool = False
    ancora: Literal["relativa", "absoluta"] = Field(
        default="relativa",
        description=(
            "'relativa' = o horario acompanha a call quando ela for adiada "
            "(guarda a distancia, ex 3h antes). 'absoluta' = horario travado."
        ),
    )


class CallEdit(BaseModel):
    """Campos editaveis de uma call agendada. Tudo opcional: so vem o que muda.

    `model_fields_set` distingue "nao veio" de "veio nulo" — necessario pra
    conseguir LIMPAR link_call/nome_grupo sem que a ausencia do campo apague.
    """

    lead: LeadEditInline | None = None
    closer_id: uuid.UUID | None = None
    data_hora: datetime | None = None
    funil: Funil | None = None
    funil_texto_livre: str | None = Field(default=None, max_length=200)
    contexto: str | None = Field(default=None, min_length=1)
    link_call: str | None = Field(default=None, max_length=500)
    observacao: str | None = None
    nome_grupo: str | None = Field(default=None, max_length=200)
    macros_selecionadas: list[MacroSelecionadaEdit] | None = Field(
        default=None,
        description=(
            "Selecao completa que deve valer DEPOIS da edicao. Macro ausente "
            "da lista sai da cadencia. Se nao vier, o servidor mantem a selecao "
            "atual e so reprograma os horarios pela ancora."
        ),
    )

    @field_validator("link_call", mode="before")
    @classmethod
    def _completar_link(cls, v):
        return normalizar_link_call(v)

    @model_validator(mode="after")
    def _validar(self):
        validar_link_call(self.link_call)
        return self


class CallEditAplicar(CallEdit):
    """Payload do PATCH: o mesmo da previa, mais a confirmacao do que foi lido."""

    plano_token: str = Field(
        min_length=8,
        description="Token devolvido pela previa. Garante que voce esta salvando o plano que leu.",
    )
    avisos_confirmados: list[str] = Field(
        default_factory=list,
        description="Codigos dos avisos de risco que o humano marcou como lidos.",
    )
    motivo: str | None = Field(default=None, max_length=500)
    origem: Literal["ui", "mnemosine", "api", "operador"] = "ui"
    retomar_envios: bool = Field(
        default=False,
        description=(
            "Religa os envios da call (se estiverem pausados) na MESMA transacao "
            "da edicao. Default False: quem nao pede, nao religa."
        ),
    )


class MudancaCampoOut(BaseModel):
    campo: str
    rotulo: str
    antes: str | None = None
    depois: str | None = None


class AvisoOut(BaseModel):
    codigo: str
    mensagem: str
    exige_confirmacao: bool = True


class ItemPlanoOut(BaseModel):
    macro_catalogo_id: uuid.UUID
    macro_agendada_id: uuid.UUID | None = None
    titulo: str
    fase: str
    posicao: int
    estado_atual: str | None = None
    acao: str
    horario_antes: datetime | None = None
    horario_depois: datetime | None = None
    texto_antes: str | None = None
    texto_depois: str | None = None
    motivo: str = ""


class PlanoEdicaoOut(BaseModel):
    """O que vai acontecer se essa edicao for salva. Nada foi escrito ainda."""

    pode_salvar: bool
    tem_efeito: bool
    resumo: str
    bloqueios: list[str] = []
    avisos: list[AvisoOut] = []
    campos: list[MudancaCampoOut] = []
    macros: list[ItemPlanoOut] = []
    plano_token: str


class CallEditResultado(BaseModel):
    """Resposta do PATCH: a call ja atualizada + o que foi aplicado."""

    call: CallOut
    plano: PlanoEdicaoOut
    aplicado: dict


class CallEdicaoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    call_id: uuid.UUID
    origem: str
    motivo: str | None = None
    resumo: str
    campos: dict
    plano: dict
    created_at: datetime


# ── Mensagem avulsa (texto/horario do gestor via mnemosine) ─────────────

class MensagemAvulsaCreate(BaseModel):
    """Body do POST /api/calls/{id}/mensagem-avulsa.

    O gestor escolhe o TEXTO e o HORARIO. `quando` = 'agora' (dispara no
    proximo ciclo, respeitando rate-limit) ou um ISO 8601 COM fuso.
    `canal` = grupo (grupo da call) ou individual (PV do lead).
    """

    texto: str = Field(min_length=1, max_length=4096)
    canal: Literal["grupo", "individual"] = "grupo"
    quando: str = Field(default="agora", description="'agora' ou ISO 8601 com fuso, ex 2026-07-15T16:00:00-03:00")


class MensagemAvulsaOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    call_id: uuid.UUID
    canal: Literal["grupo", "individual"]
    texto: str
    previsto_para: datetime
    estado: Literal["pendente", "enviada", "falhou", "cancelada"]
    enviado_em: datetime | None = None
    tentativas_envio: int = 0
    erro_ultimo_envio: str | None = None
    criado_por: str | None = None
    created_at: datetime
