"""CEREBRO PORTEIRO: o texto livre do gestor vira verbo ou consulta.

Este e o gancho que faltava (`core.registrar_gancho_ia`). Sem ele, tudo que nao
fosse `confirmo`, `cancela`, `trancar nous`, `1` ou `2` morria na frase "Ainda
nao sei responder isso por aqui", e as 1.700 linhas de `consultas.py` e
`redator.py` ficavam inalcancaveis: o operador tinha codigo pronto pra responder
dez perguntas e nao respondia nenhuma.

═══════════════════════════════════════════════════════════════════════════
A REGRA DE SEGURANCA QUE MANDA NESTE ARQUIVO
═══════════════════════════════════════════════════════════════════════════

Este modulo le SO o texto que o gestor digitou. Nunca texto de lead, nunca
campo vindo do banco. E o unico cerebro com poder de acionar acao, entao e o
unico que um lead nao pode alcancar (secao 4 do catalogo
docs/AGENTE-CHIP-B-catalogo.md):

    PORTEIRO (aqui)   le so o gestor. Decide "qual verbo, qual alvo".
    REDATOR (redator) ve dado do banco, inclusive fala de lead, e nao tem
                      nenhuma ferramenta. Injecao nele mente, nunca age.

Por isso a resposta de uma consulta e montada em DOIS passos: o porteiro decide
QUAL consulta rodar (so com o texto dele), a consulta le o banco, e so entao o
redator escreve a prosa. O dado do banco nunca volta pra ca.

═══════════════════════════════════════════════════════════════════════════
POR QUE A CLASSIFICACAO NASCEU POR CODIGO, E POR QUE DEIXOU DE SER SO ISSO
═══════════════════════════════════════════════════════════════════════════

O catalogo pede que `1`, `2`, `confirmo` e `cancela` sejam resolvidos sem IA,
por custo e por velocidade. A classificacao daqui nasceu com o mesmo criterio,
por tres motivos:

  1. o vocabulario e pequeno e conhecido (dez consultas e dois verbos), entao
     palavra chave acerta o catalogo inteiro sem custo nenhum;
  2. decisao deterministica se testa sem chave de API e nao muda de ideia entre
     duas execucoes iguais, que e o que se espera de um portao;
  3. o cerebro que ACIONA acao passa a nao ter nenhuma superficie de prompt.

O QUE A PRODUCAO MOSTROU (11/08/2026): das 9 vezes que o gestor falou com o
operador, 6 respostas tiveram exatamente 611 caracteres, o tamanho exato do
cardapio "Nao sei responder isso ainda". 67% de falha, e nao por falta de
codigo: as dez consultas existiam e nao eram alcancadas, porque nenhuma palavra
chave casava com o jeito que ele escreve. O motivo 1 estava errado sobre o
mundo real.

Entao entrou o TERCEIRO CEREBRO, o INTERPRETE (o modulo vizinho a este): ele traduz
linguagem natural em NOME DE INTENCAO + parametros, e mais nada. Nasce do lado
do PORTEIRO (le SO o texto que o gestor digitou, nunca fala de lead) e NAO
EXECUTA NADA: devolve um nome de um enum fechado, e o codigo daqui valida esse
nome contra os registries reais antes de fazer qualquer coisa com ele.

  IA fora do ar, sem chave, teto de custo estourado, prompt recusado ou
  confianca baixa devolvem None, e o porteiro CAI NAS REGRAS DE PALAVRA CHAVE
  de sempre. Elas nao viraram legado: elas viraram a REDE. Nenhuma pode ser
  apagada, porque sao o que segura o operador de pe quando a Anthropic cai.

Os motivos 2 e 3 continuam valendo onde mais importa: `confirmo`, `cancela`,
`trancar nous` e o `1`/`2` da pergunta pos call nunca passam por IA (palavra de
panico nao pode depender de API de terceiro), e TUDO que muda o mundo continua
passando por ficha + codigo de 4 letras + `confirmo CODIGO` comparado
literalmente, inclusive (e principalmente) quando quem entendeu a frase foi a
IA. A IA segue tambem onde ela ja era boa: o `redator` escreve a prosa a partir
do dict da consulta, sem nenhuma ferramenta na mao.

═══════════════════════════════════════════════════════════════════════════
A ORDEM DA DECISAO (a primeira que casar vence)
═══════════════════════════════════════════════════════════════════════════

    0z. AJUDA             "ajuda", "menu", "o que voce faz": o cardapio de
        (2026-08-11)      capacidades. E o UNICO lugar que ele aparece agora.
    0y. TEXTO COLADO      "[10:32] Fabiana: consigo terca 14h ou quinta 10h":
        (2026-08-11)      conversa copiada do lead NAO aciona os tres passos
                          que executam sem ficha (0a, 0b e 0c). Nao responde
                          nada sozinho, so desliga esses tres (secao abaixo).
    0. REGUA DE RESGATE   0a horarios do closer ("terca 14h ou quinta 10h") ·
       (2026-08-07)       0b "liguei" (fecha o degrau de ligacao, arma a M3) ·
                          0c "a fabiana avisou que nao vem" (fluxo A) ·
                          0d "remarca a fabiana pra sexta 10h" (abre ficha)
    0e. CODIGO SOLTO      ele digitou `KJTP` esquecendo o `confirmo`: avisa,
        (era 3d)          e nao executa nada. Codigo nao e linguagem natural,
                          entao vem antes da IA (e economiza a chamada).
    1. VERBO por nome     "fabiana veio" · "nao compareceu fabiana" ·
                          "a call do fabiana aconteceu". ANTES DA IA desde
                          11/08/2026 (secao abaixo): tres textos do proprio
                          servidor mandam ele responder exatamente assim.
    1b. INTERPRETE (IA)   (nasceu como 0f) traduz a frase dele em intencao.
        (2026-08-11)      Consulta responde; ACAO SO ABRE FICHA, sem excecao
                          (ver secao abaixo). None = a IA nao ajudou, e o
                          fluxo segue na rede de palavra chave.
    2. ACAO DE FASE 2     pausar, reiniciar, adiar: diz que nao faz, sem fingir
    3. CONSULTA           palavra chave contra o catalogo de `consultas.py`
    3a. PERIODO           "minha agenda de amanha" deixa de responder HOJE:
        (2026-08-08)      vira `agenda_do_periodo` (parser em `periodo.py`)
    3b. ALVO NO ENVIO     "o que ja saiu pra carol" vira a ficha da Carol
    3c. FALTA O ALVO      intencao entendida e nome ausente: usa o lead da
                          memoria curta ou pergunta "De quem?" (e guarda)
    4. PENDENCIA          o nome solto que responde o "De quem?" de 3c
    4b. NOME SOLTO        e assim que o rodape do boletim funciona ("responda o
                          nome dele"): vira `estado_da_call`, ou a ULTIMA
                          intencao quando ela e fresca e precisa de alvo
    5. FRASE CURTA        `_texto_nao_entendi()`: diz que nao entendeu, da dois
       (era o cardapio)   exemplos e ensina a pedir "ajuda". O cardapio de 11
                          linhas SO sai no passo 0z, quando ele pede. Aqui a
                          frase que ele usou vai pro `log_operacao`, que e como
                          a proxima rodada descobre o que ainda FALTA.

═══════════════════════════════════════════════════════════════════════════
O QUE O INTERPRETE NAO PODE ATRAVESSAR (2026-08-11)
═══════════════════════════════════════════════════════════════════════════

A IA (passo 1b) fica DEPOIS do bloco 0, do passo 0e e do passo 1 de proposito.
Nao e ordem de chegada, e seguranca e regra de ouro (nunca quebrar o que ja
funciona):

  · bloco 0 (0a e 0b) e passo 1 sao RESPOSTA A UMA PERGUNTA QUE O PROPRIO
    SERVIDOR FEZ, igual ao `1`/`2` da pergunta pos call: o engine da regua
    manda "me responda assim: horarios da fulana: terca 14h ou quinta 10h" e
    "me avise com 'liguei'", e as 08h55 o pedido de veredito manda "responda:
    fabiana veio / fabiana furou" (o mesmo texto sai no rodape do boletim e na
    pergunta pos call com duas calls abertas). O bloco 0 so aciona quando
    EXISTE regua/ligacao esperando, ou seja, o portao e o estado do servidor,
    nao a frase. Deixar a IA na frente disso trocaria um caminho que funciona
    por um palpite: basta o modelo ler "fabiana veio" como `estado_da_call`
    com confianca media pra resposta do veredito virar leitura, e a call do
    dia ficar sem marcacao. Por isso o passo 1 SUBIU pra frente da IA em
    11/08/2026 (antes disso ele ficava atras, e o sequestro acontecia todo dia
    as 08h55). O passo 1 nao rouba nada da IA: quando as tres travas dele
    recusam, ele devolve None e a IA recebe a frase logo em seguida.
  · 0c e 0d sao gatilhos estreitos e ja abrem/registram do jeito certo; a IA
    cobre exatamente as frases que eles NAO pegam ("consegue jogar a call da
    juliana pra quinta 16h" nao comeca com "remarca").
  · 0e e codigo de ficha, nao linguagem natural.

E O CONTRARIO TAMBEM VALE: o bloco 0 precisa da defesa que era SO da IA.
Ate 11/08/2026 esta secao dizia que "horarios da fabiana: terca 14h ou quinta
10h" era recusado pelo pre-filtro do INTERPRETE, e concluia que texto colado
nao chegaria ao bloco 0. Era verdade pra IA e FALSO pro caminho que de fato
executa: o pre-filtro rodava DENTRO do passo da IA, e o passo 0a acontece
antes dele. Colar "[10:32] Fabiana: consigo terca 14h ou quinta 10h" com uma
regua esperando registrava as duas metades VERBATIM, e elas viram o
{opcao_a}/{opcao_b} da M1 QUE VAI PRO LEAD, sem ficha nenhuma. O passo 0y
fechou isso: o mesmo pre-filtro roda agora no TOPO do `_atender`, antes do
bloco 0 (detalhe e limites em `_parece_colado_de_lead`).

E dentro do proprio passo 1b existem mais quatro portoes deterministicos
que PULAM a IA (comentados la): texto com cara de colado do lead, nome solto
respondendo a pergunta "De quem?" (o passo 4 e mais preciso), e ordem de fase 2
("pausa os envios do marcos"), que precisa ouvir "isso eu ainda nao faco" em
vez de receber um relatorio de envios com cara de resposta certa.

═══════════════════════════════════════════════════════════════════════════
ACAO VINDA DA IA: SEMPRE FICHA. E OS TRES CASOS QUE CONTINUAM DIRETOS
═══════════════════════════════════════════════════════════════════════════

Tudo que a IA classifica como ACAO abre FICHA com codigo e espera `confirmo`.
Nao existe atalho: `_acao_da_ia` so sabe chamar `_abrir_ficha` e
`acoes_remarcar.abrir_ficha_remarcar`, e verbo novo que apareca no REGISTRY sem
caminho aqui devolve None (cai na rede) em vez de improvisar.

Os tres caminhos que executam sem ficha (0a horarios, 0b liguei, 0c fluxo A)
continuam como estavam, e isto e decisao consciente, nao esquecimento:

  1. eles NAO EXISTEM pra IA. O filtro de acoes liberadas do INTERPRETE so
     oferece verbo que esteja em `portao.REGISTRY` NESTE INSTANTE, e
     `registrar_horarios`,
     `registrar_ligacao_feita` e `criar_regua_reagendamento` nao sao verbos do
     portao: sao funcoes do engine da regua. Ou seja, nao existe "caminho da
     IA" pra eles atravessar, e a trava nova nao vira teatro.
  2. nenhum dos tres manda mensagem pro LEAD. Registram horario, fecham degrau
     de ligacao e PAUSAM envio. O que chega no lead e sempre o degrau
     (`enviar_degrau_resgate`), que ja e ficha com `confirmo CODIGO nome`.
  3. transformar os tres em ficha e criar tres verbos novos (montar_ficha +
     revalidar + executar) dentro do engine da regua, que e outro arquivo e
     outro lote. No dia em que esses verbos existirem, eles entram sozinhos no
     enum da IA (o catalogo do INTERPRETE ja os descreve) e o caminho novo
     nasce ficha por construcao. Ate la, quem atende e o bloco 0.

═══════════════════════════════════════════════════════════════════════════
A MEMORIA CURTA (2026-08-08), E O QUE ELA NUNCA FAZ
═══════════════════════════════════════════════════════════════════════════

`contexto.py` guarda por 10 minutos o ULTIMO contexto util da conversa:
intencao, termo de lead que ELE digitou, id resolvido pelo sistema e rotulo de
periodo. Serve pra pergunta encadeada ("e o marcos?", "e amanha?").

Ela NAO abre ficha, NAO escolhe verbo, NAO vira `confirmo` e NAO entra em
prompt de IA como instrucao. Tudo que ela destrava sao CONSULTAS de leitura
registradas em `consultas.CONSULTAS`, que por contrato nao mudam o mundo. O
texto que vai pra consulta e SEMPRE texto que o gestor digitou (o de agora,
ou o termo dele guardado na memoria), nunca nome vindo do banco: e o que
mantem o rotulo "PERGUNTA DO GESTOR" honesto no prompt do redator.

O passo 1 existe porque tres textos do sistema mandam o gestor responder
exatamente assim, e ate 06/08/2026 nenhum deles era entendido: o pedido de
veredito das 08h55 (`scheduler/remarcacao`), a saida da pergunta pos call com
duas calls abertas (`iniciativas`) e o rodape do boletim. Sistema que instrui
e nao entende a propria instrucao e o caminho curto pro gestor parar de
confiar no canal.

═══════════════════════════════════════════════════════════════════════════
AS TRES TRAVAS DO PASSO 1 (marcar call pelo nome)
═══════════════════════════════════════════════════════════════════════════

- NADA EXECUTA AQUI. O verbo abre FICHA, com codigo de 4 letras (o `confirmo`
  chega sozinho pelo core). O `1` da pergunta pos call continua sendo a unica
  acao imediata do operador, porque la a pergunta foi escrita pelo servidor.
- SO CALL QUE JA COMECOU. O resolver prefere a call FUTURA quando existem duas
  do mesmo lead (e o que ele quer em 9 de 10 perguntas), e marcar no show de
  uma call que nao aconteceu dispararia 6 cobrancas pra quem nem foi chamado.
- SOBROU PALAVRA QUE NAO E NOME, NAO E ORDEM. "a juliana entrou no grupo" tem
  "entrou" dentro, mas "grupo" nao faz parte do nome dela: isso e pergunta, e
  segue pro passo 2. Sem essa trava, meia duzia de perguntas comuns viraria
  marcacao de call.

AS TRES VALEM TAMBEM PRO CAMINHO DA IA (corrigido em 11/08/2026). As duas
primeiras ja valiam (`_call_ja_iniciada` e o resolver moram num lugar so). A
terceira nao, e a docstring de `_marcar_da_ia` ate ADMITIA isso, apostando que
o `_parece_pergunta` do INTERPRETE cobriria o buraco. Nao cobre: ele so dispara
com "?" ou palavra interrogativa, e "a juliana entrou no grupo" nao tem
nenhum dos dois. A MESMA frase que o passo 1 recusa por `termo_alem_do_nome`
abria ficha pelo caminho da IA, e frase afirmativa de status ("me confirma que
o marcos furou", "acho que a carol nao apareceu") ia junto. Agora `_marcar_da_ia`
le o sinal da frase com o MESMO `_ler_sinal` e aplica o MESMO `_termo_e_so_nome`
antes de abrir qualquer ficha.

NUNCA levanta: o core ja protege, mas erro aqui viraria silencio no WhatsApp.
"""
from __future__ import annotations

import importlib
import logging
import re
import unicodedata
import uuid as uuid_mod
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.acao_pendente import AcaoPendente
from app.models.call import Call
from app.models.tentativa_remarcacao import TentativaRemarcacao
from app.services import log_operacao
from app.services.operador import consultas, contexto, core, portao, redator, resolver


logger = logging.getLogger("nous.operador.porteiro")

BR = ZoneInfo("America/Sao_Paulo")

# Import DEFENSIVO do parser de periodo: ele nasceu no mesmo lote da memoria
# curta, mas em arquivo separado. Se ele faltar num deploy parcial, a agenda de
# outro dia simplesmente nao existe (o passo 3a vira no-op) e o texto livre
# inteiro continua de pe. Derrubar o porteiro por causa de uma feature nova
# seria a pior regressao possivel aqui.
try:
    from app.services.operador import periodo
except Exception:  # pragma: no cover - so acontece com periodo.py ausente/quebrado
    periodo = None  # type: ignore[assignment]
    logger.exception(
        "operador.porteiro.periodo_ausente: agenda de outro dia desligada "
        "(so hoje e semana continuam respondendo)"
    )

# Import DEFENSIVO do TERCEIRO CEREBRO (2026-08-11), pelo mesmo motivo do
# `periodo` acima e com peso maior: o interprete importa `anthropic` e os
# registries no topo. Se qualquer coisa faltar num deploy parcial, o operador
# volta a ser exatamente o que era ontem (regras de palavra chave), em vez de
# nao subir. Cada uso daqui pra baixo checa `interprete is None` antes.
#
# Detalhe pra quem for editar a docstring la em cima: a bateria de testes
# confere que ESTE import e defensivo procurando um `try:` antes da primeira
# mencao ao modulo em minusculo no arquivo. Por isso a docstring escreve
# INTERPRETE em maiuscula. Nao e estilo, e o que mantem o teste honesto.
try:
    from app.services.operador import interprete
except Exception:  # pragma: no cover - deploy parcial ou SDK ausente
    interprete = None  # type: ignore[assignment]
    logger.exception(
        "operador.porteiro.interprete_ausente: linguagem natural DESLIGADA "
        "(so as regras de palavra chave respondem)"
    )


# Nomes registrados por `operador/acoes.py`. Constante local (e nao import do
# modulo la em cima) pelo mesmo motivo de `scheduler/remarcacao`: um erro de
# import em acoes.py nao pode levar junto as dez consultas daqui.
VERBO_MARCAR_REALIZADA = "marcar_realizada"
VERBO_MARCAR_NO_SHOW = "marcar_no_show"
# Registrado por `operador/acoes_remarcar.py`. Constante local pelo mesmo motivo
# das duas acima (import la em cima nao pode derrubar as consultas daqui); o
# import de verdade continua sendo tardio, dentro de `_ficha_remarcar`.
VERBO_REMARCAR_CALL = "remarcar_call"
MODULO_DE_ACOES = "app.services.operador.acoes"

VEIO = "veio"
FUROU = "furou"

# Sinal de presenca: a palavra que decide entre "a call aconteceu" e "o lead
# furou". Lista curta de proposito. Palavra ambigua fica de fora: "chegou"
# parece sinal e quase sempre e pergunta ("a juliana chegou a responder").
SINAIS: dict[str, str] = {
    "veio": VEIO,
    "entrou": VEIO,
    "compareceu": VEIO,
    "apareceu": VEIO,
    "aconteceu": VEIO,
    "rolou": VEIO,
    "realizada": VEIO,
    "realizou": VEIO,
    "furou": FUROU,
    "faltou": FUROU,
    "sumiu": FUROU,
    "noshow": FUROU,
}

# Negacao imediatamente ANTES do sinal inverte a intencao: "nao compareceu"
# e no show, nao presenca. So conta grudada no sinal, pra "nao sei se a fabiana
# veio" nao virar uma marcacao.
NEGACOES = {"nao", "n", "nunca", "nem", "num"}

# Palavras que sobram na frase e nao sao nome de gente. Saem do termo antes da
# busca, senao "fabiana furou hoje" nao acharia ninguem.
PALAVRAS_NEUTRAS = {
    "marcar", "marca", "marque", "anota", "anote", "registra", "registre",
    "me", "diga", "dizer", "favor", "ja", "entao", "que", "ele", "ela",
    "hoje", "ontem", "agora", "mesmo", "sim", "nao", "n", "ai", "la", "enfim",
}

# Vocabulario de PERGUNTA: tudo que aparece numa pergunta dele e nunca e nome
# de gente. Usado em dois lugares, ambos por codigo e de graca:
#
#   `_termo_alvo`      tira essas palavras pra descobrir se SOBROU um nome na
#                      frase ("verificar a data da call de um lead" nao sobra
#                      nada: e ai que nasce o "De quem?").
#   `_parece_so_nome`  impede que "e amanha" ou "quantas" sejam tratados como
#                      nome de lead.
#
# REGRA PRA MEXER AQUI: nada que possa ser primeiro nome de gente entra nesta
# lista. Uma palavra a mais aqui e um lead que deixa de ser encontrado pelo
# nome, que e o caminho mais curto pra ele parar de confiar no canal.
PALAVRAS_DE_PERGUNTA = {
    # interrogativos
    "quem", "qual", "quais", "quando", "onde", "como", "porque", "porq", "pq",
    "cade", "quanto", "quanta", "quantos", "quantas", "sera",
    # pronomes e cola que sobra da normalizacao
    "voce", "vc", "tu", "eu", "nos", "um", "uma", "uns", "umas", "isso", "isto",
    "esse", "essa", "esses", "essas", "este", "esta", "aquele", "aquela",
    "meu", "minha", "meus", "minhas", "seu", "sua", "seus", "suas",
    "dele", "dela", "deles", "delas", "eles", "elas", "algum", "alguma",
    "alguns", "algumas", "nenhum", "nenhuma", "ninguem", "todos", "todas",
    "tudo", "nada", "mais", "menos", "so", "tambem", "ainda", "aqui",
    # verbos de pergunta e de estado
    "sabe", "saber", "consegue", "conseguir", "consigo", "pode", "poderia",
    "da", "dar", "diz", "fala", "falar", "mostra", "mostrar", "ve", "ver",
    "verificar", "verifica", "checar", "checa", "confere", "conferir",
    "olha", "olhar", "informa", "informar", "lembra", "tem", "teve", "ter",
    "tenho", "temos", "ta", "tao", "estao", "foi", "vai", "vem", "era", "sao",
    "ficou", "aconteceu", "rolou", "entrou", "respondeu", "responder",
    "resposta", "recebeu", "receber", "saiu", "sair", "sairam", "enviou",
    "enviado", "enviaram", "falta", "faltam", "faltando", "resta", "sobrou",
    "certo",
    # substantivos do dominio
    "call", "calls", "reuniao", "lead", "leads", "agenda", "data", "hora",
    "horas", "horario", "horarios", "dia", "dias", "status", "ficha", "fichas",
    "estado", "situacao", "grupo", "grupos", "mensagem", "mensagens", "msg",
    "msgs", "macro", "macros", "envio", "envios", "alerta", "alertas",
    "sistema", "funil", "chip", "banco", "prontidao", "diagnostico",
    "historico", "cadencia", "remarcacao", "resgate", "convite", "link",
    "semana", "mes", "proxima", "proximo", "ultima", "ultimo", "passada",
    "passado", "amanha", "anteontem",
}

# A frase do "De quem?", por consulta. Constante escrita a mao, ZERO IA: e a
# resposta mais frequente do dia e a mais barata possivel. Cada uma promete
# exatamente o que a consulta entrega, pra ele saber se vale responder o nome.
PERGUNTA_DE_QUEM: dict[str, str] = {
    "estado_da_call": (
        "Consigo. De quem? Responde só o nome (ex: carol) que eu te digo dia, "
        "hora e como está."
    ),
    "prontidao_do_lead": (
        "Consigo. De quem? Responde só o nome (ex: carol) que eu te digo se "
        "entrou no grupo e se respondeu."
    ),
    "por_que_nao_recebeu": (
        "Consigo. De quem? Responde só o nome (ex: carol) que eu te digo o que "
        "travou."
    ),
}

PERGUNTA_DE_QUEM_PADRAO = "Consigo. De quem? Responde só o nome do lead."

# Palavra chave por consulta, na ordem em que sao testadas (a primeira que
# casar vence). Cada tupla interna e um E: todos os pedacos precisam aparecer.
# A ordem nao e alfabetica, e de especificidade: "oq ja saiu hoje" tem que cair
# em envios_de_hoje, e nao na agenda do dia, so porque tem "hoje" dentro.
REGRAS_CONSULTA: tuple[tuple[str, tuple[tuple[str, ...], ...]], ...] = (
    ("por_que_nao_recebeu", (
        ("pq", "receb"), ("porque", "receb"), ("por que", "receb"),
        ("nao recebeu",), ("n recebeu",), ("nao chegou nada",),
        ("diagnostico",),
    )),
    ("fila_de_remarcacao", (
        ("remarc",), ("recupera",), ("resgate",), ("fila",),
    )),
    ("leads_fora_do_grupo", (
        ("grupo", "nao entrou"), ("grupo", "n entrou"), ("grupo", "fora"),
        ("grupo", "ninguem"), ("fora do grupo",), ("nao entraram",),
        ("quem falta entrar",),
    )),
    ("envios_de_hoje", (
        ("saiu",), ("sairam",), ("saira",), ("sair",), ("saem",), (" sai ",),
        ("envi",), ("mensag",), ("msg",), ("disparo",), ("disparou",),
    )),
    ("saude_do_sistema", (
        ("rodando",), ("no ar",), ("chip",), ("funcionando",), ("sistema",),
        ("saude",), ("online",), ("caiu",), ("travou",),
    )),
    ("alertas_abertos", (
        ("alerta",), ("pegando",), ("problema",), ("errado",), ("critico",),
        ("urgente",), ("pendencia",),
    )),
    ("prontidao_do_lead", (
        ("respond",), ("falou",), ("calad",), ("prontidao",), ("silencio",),
        ("historico",),
    )),
    ("agenda_da_semana", (
        ("semana",),
    )),
    # "agenda" solto fica de fora: "agenda uma call pro joao" e PEDIDO de
    # agendamento (fase 3), e responder a agenda do dia pra ele seria responder
    # outra pergunta.
    ("agenda_de_hoje", (
        ("hoje",), ("hj",), ("minha agenda",), ("agenda de",), ("agenda do dia",),
    )),
    # POR ULTIMO de proposito (2026-08-08): "a data da call" nao pode roubar
    # nenhuma regra acima, e ate 07/08 caia no cardapio de 10 linhas mesmo
    # tendo intencao clara. Caso real do gestor: "Você consegue verificar a
    # data da call de um lead?" nao casava com NADA e virava cardapio. Agora
    # casa `estado_da_call`, que precisa de alvo, e o passo 3c pergunta o nome.
    # Sem palavra solta aqui: "ficha" sozinha, por exemplo, e conversa de
    # portao, nao pergunta de call.
    ("estado_da_call", (
        ("data", "call"), ("horario", "call"), ("que horas", "call"),
        ("hora da call",), ("estado da call",),
        ("como esta a call",), ("como ta a call",),
    )),
)

# Acoes que o catalogo deixou pra fase 2 ou pra "nunca". Reconhecidas de
# proposito: responder "ja sairam 4 mensagens hoje" pra quem pediu "pausa os
# envios do marcos" e pior do que dizer que nao faz.
#
# Casadas SO no COMECO da mensagem, e nao em qualquer posicao. O motivo saiu do
# teste: "pausa os envios do marcos" contem "envi", e pegar a palavra solta em
# qualquer lugar faria o contrario do desejado, roubando perguntas legitimas
# ("os envios do marcos estao pausados?" e pergunta, nao ordem). Ordem se
# reconhece pelo verbo na frente.
INICIOS_ACAO_AINDA_NAO: tuple[str, ...] = (
    "pausa", "pausar", "pause",
    "retoma", "retomar", "volta os envio", "voltar os envio", "libera os envio",
    "reinicia", "reiniciar", "restart",
    "desliga", "desligar", "religa", "religar", "desativa",
    "manda o convite", "manda convite", "reenvia", "manda a macro", "manda macro",
    "agenda uma", "agendar uma", "cria uma call", "criar call", "cadastra uma call",
)

TEXTO_AINDA_NAO = (
    "Isso eu ainda não faço por aqui. Por WhatsApp eu marco call realizada e "
    "não compareceu, e remarco call (data e hora), sempre com ficha e código.\n"
    "Pausar envio, reiniciar chip e cancelar continuam na tela."
)

# Pedido EXPLICITO de ajuda: o unico lugar em que o cardapio de capacidades sai
# (2026-08-11). Match EXATO da mensagem inteira ja normalizada, nunca por
# pedaco: "ajuda" no meio de uma frase e conversa ("me ajuda com a fabiana"),
# nao pedido de menu. Nada aqui pode ser nome de gente.
PEDIDOS_DE_AJUDA: frozenset[str] = frozenset({
    "ajuda", "me ajuda", "ajuda ai", "me ajuda ai", "help", "socorro",
    "menu", "comando", "comandos", "opcoes", "lista de comandos",
    "quais comandos", "quais sao os comandos", "quais os comandos",
    "o que voce faz", "o que vc faz", "oq voce faz", "oq vc faz",
    "que voce faz", "que vc faz", "o que tu faz",
    "o que voce sabe", "o que vc sabe",
    "o que voce sabe fazer", "o que vc sabe fazer", "oq vc sabe fazer",
    "oq voce sabe fazer", "o que vc sabe faze",
    "o que voce pode fazer", "o que vc pode fazer", "oq vc pode fazer",
    "o que voce consegue fazer", "o que vc consegue fazer",
    "o que da pra fazer", "o que da pra pedir", "o que eu posso pedir",
    "o que eu posso te pedir", "como funciona", "como voce funciona",
    "como vc funciona", "como te uso", "como uso isso",
})

# A resposta padrao de quando NEM a IA NEM as regras entenderam (2026-08-11).
# Substitui o cardapio de 11 linhas, que era 611 caracteres de lista pra quem
# so queria uma resposta. Regra da frase: dizer que nao entendeu, dar exemplo
# do jeito que ELE escreve, e ensinar a pedir o cardapio. Nada de desculpa
# longa, nada de listar capacidade que ele nao pediu.
TEXTO_NAO_ENTENDI = (
    "Não peguei o que você quis dizer. Me fala do seu jeito o que você quer "
    "saber ou fazer, com o nome do lead quando for de alguém.\n"
    'Ex: "oq eu tenho hj", "como tá a call da carol", "a fabiana furou", '
    '"remarca a carol pra sexta 10h".\n'
    'Se quiser a lista inteira do que eu faço, manda "ajuda".'
)


# ---------------------------------------------------------------------------
# Import tardio do modulo de acoes (mesmo padrao de `iniciativas._acoes`)
# ---------------------------------------------------------------------------

_acoes_modulo: Any = None
_acoes_tentado = False


def _acoes() -> Any:
    """Modulo `operador.acoes`, importado na primeira necessidade. Nunca levanta.

    Ele so e usado pra NAO abrir uma ficha que ja nasce condenada. Se o import
    falhar, a ficha abre assim mesmo e o portao revalida no `confirmo`: perde-se
    a mensagem bonita, nunca a trava.
    """
    global _acoes_modulo, _acoes_tentado
    if _acoes_tentado:
        return _acoes_modulo
    _acoes_tentado = True
    try:
        _acoes_modulo = importlib.import_module(MODULO_DE_ACOES)
    except Exception as e:
        _acoes_modulo = None
        logger.exception("operador.porteiro.acoes_import_falhou erro=%s", e)
    return _acoes_modulo


# ---------------------------------------------------------------------------
# 0. Regua de resgate e remarcacao (2026-08-07)
# ---------------------------------------------------------------------------
#
# Quatro sub-passos DETERMINISTICOS, antes de tudo, porque tres textos do
# proprio sistema instruem exatamente estas respostas (pedido de horarios,
# aviso de ligacao, kill switch do inbound), e sistema que instrui e nao
# entende a propria instrucao ja quebrou a confianca uma vez (ver passo 1).
# O engine da regua mora em `scheduler/resgate` e pode nao existir num deploy
# parcial: todo acesso a ele e tardio e defensivo, e sem ele o texto segue o
# fluxo de sempre. NENHUM sub-passo manda mensagem pro lead: quem manda e a
# ficha de degrau (`acoes_resgate`), sempre depois de um `confirmo` (premissa
# inegociavel do gestor, 07/08). Sem os 2 horarios DELE, nao existe ficha
# com {opcao_a}/{opcao_b}: o sistema NUNCA propoe horario sozinho.

# O engine pode morar em dois caminhos (o contrato previa scheduler/resgate;
# a implementacao nasceu em services/regua_resgate). Tenta na ordem e usa o
# primeiro que importar: a API publica e identica nos dois.
MODULOS_RESGATE = (
    "app.services.regua_resgate",
    "app.services.scheduler.resgate",
)

# Gatilhos do fluxo A ("a fabiana avisou que nao vem"): reagendamento imediato
# SEM cobranca. Token exato, nunca raiz: "avisou" e ordem, "aviso" e substantivo.
GATILHOS_AVISOU = {"avisou", "desmarcou", "desistiu"}

# Palavras que sobram numa frase do fluxo A e nao sao nome de gente. Somadas as
# PALAVRAS_NEUTRAS na hora de extrair o nome ("fabiana avisou que nao vai
# conseguir vir" tem que sobrar so "fabiana").
PALAVRAS_FLUXO_A = {
    "que", "vai", "vem", "na", "call", "conseguir", "vir",
    "avisou", "desmarcou", "desistiu",
}

# Gatilhos de remarcacao, SO no inicio da frase (ordem se reconhece pelo verbo
# na frente, mesma regra dos INICIOS_ACAO_AINDA_NAO). "adia"/"adiar" sairam da
# lista de "ainda nao faco": agora fazem.
INICIOS_REMARCAR = ("remarca", "remarcar", "adia", "adiar", "reagenda", "reagendar")
INICIOS_REMARCAR_FRASE = ("muda a call", "mudar a call")
GATILHOS_REMARCAR_TOKENS = {
    "remarca", "remarcar", "adia", "adiar", "reagenda", "reagendar", "muda", "mudar",
}

# Estados de degrau de LIGACAO em que o "liguei" do gestor conta. `bloqueada`
# fica de fora de proposito: ligacao que a regua ainda nem pediu nao se fecha.
ESTADOS_LIGACAO_ABERTA = ("aguardando_humano", "pendente")

_RE_LIGUEI = re.compile(r"^(ja )?liguei\b(.*)$")

# "horarios da fulana: terca 14h ou quinta 10h" (o nome so e exigido com 2+
# reguas abertas ao mesmo tempo).
_RE_PREFIXO_HORARIOS_NOME = re.compile(
    r"^\s*hor[aá]rios?\s+d[aeo]s?\s+(?P<nome>[^:]{1,60}):\s*", re.IGNORECASE
)
_RE_PREFIXO_HORARIOS_SECO = re.compile(r"^\s*hor[aá]rios?\s*:\s*", re.IGNORECASE)

DIAS_SEMANA = {
    "segunda": 0, "terca": 1, "quarta": 2, "quinta": 3,
    "sexta": 4, "sabado": 5, "domingo": 6,
}

# Tokens de data e hora removidos do texto na hora de achar o NOME do lead num
# pedido de remarcacao ("remarca a fabiana pra sexta 10h" tem que sobrar
# "fabiana"). "feira" cobre "sexta-feira", que o normalizar separa em dois.
TOKENS_DATA = {"amanha", "hoje", "as", "dia", "pro", "feira"} | set(DIAS_SEMANA)

_resgate_modulo: Any = None
_resgate_tentado = False


def _resgate() -> Any:
    """Engine da regua de resgate, importado na primeira necessidade. Nunca
    levanta: sem ele, os sub-passos 0a-0c nao existem e o texto segue o fluxo
    de sempre (mesmo padrao de `_acoes`)."""
    global _resgate_modulo, _resgate_tentado
    if _resgate_tentado:
        return _resgate_modulo
    _resgate_tentado = True
    for caminho in MODULOS_RESGATE:
        try:
            _resgate_modulo = importlib.import_module(caminho)
            return _resgate_modulo
        except ImportError:
            continue
        except Exception as e:
            logger.exception(
                "operador.porteiro.resgate_import_falhou modulo=%s erro=%s", caminho, e,
            )
            break
    _resgate_modulo = None
    logger.warning(
        "operador.porteiro.resgate_ausente tentados=%s (regua desativada no porteiro)",
        list(MODULOS_RESGATE),
    )
    return _resgate_modulo


def _ciclo_resgate_inline(db: Session, mod: Any) -> None:
    """Roda um ciclo do engine JA, pra ficha prometida chegar na mesma leva de
    mensagens (o job de 30s faria o mesmo; isto e so antecipacao). Nunca
    levanta: se falhar, o ciclo normal entrega em ate 30s."""
    try:
        mod.processar_ciclo_resgate(db)
    except Exception as e:
        logger.exception("operador.porteiro.ciclo_inline_erro erro=%s", e)


def _flag_regua_ligada(mod: Any) -> bool:
    """Flag NOUS_REGUA_RESGATE + operador ativo, sem nunca levantar. Usada pra
    nao PROMETER ficha que o engine desligado nao vai abrir (a resposta tem
    que dizer a verdade; falha silenciosa e proibida)."""
    try:
        return bool(mod.regua_resgate_ativa())
    except Exception as e:
        logger.exception("operador.porteiro.flag_resgate_erro erro=%s", e)
        return False


def _nome_casa(nome_lead: str, termo: str) -> bool:
    """O termo aponta pra esse nome? Mesmo criterio do resolver (prefixo de
    palavra ou termo contido), aplicado numa lista ja em maos, sem ir de novo
    ao banco."""
    alvo = resolver.normalizar(nome_lead)
    limpo = resolver.normalizar(termo)
    if not alvo or not limpo:
        return False
    if limpo in alvo:
        return True
    partes_alvo = alvo.split(" ")
    return any(
        len(parte) >= 2 and any(p.startswith(parte) for p in partes_alvo)
        for parte in limpo.split(" ")
    )


def _nome_da_call(call: Call) -> str:
    """Nome do lead da call, com defesa contra relacionamento quebrado."""
    try:
        nome = ((call.lead.nome if call.lead else "") or "").strip()
    except Exception:
        nome = ""
    return nome or "lead sem nome"


def _quando_call(call: Call) -> str:
    """`hoje 09h30` etc, no mesmo formato do resolver (as frases do operador
    precisam falar identico entre si)."""
    quando = call.data_hora
    if quando is None:
        return "sem horário"
    if quando.tzinfo is None:
        quando = quando.replace(tzinfo=timezone.utc)
    return resolver.Candidato(
        call_id="", lead_id="", nome_lead="", data_hora=quando, estado="",
    ).quando


def _call_do_candidato(db: Session, escolhido: resolver.Candidato) -> Call | None:
    """A linha da call que o resolver escolheu, ou None se ela sumiu do banco.

    O `call_id` do candidato e string; UUID torto ou linha apagada entre a busca
    e a abertura da ficha viram None, e todo caller responde "achei e sumiu, nao
    executei nada". Um lugar so pros quatro caminhos que abrem ficha.
    """
    try:
        return db.get(Call, uuid_mod.UUID(escolhido.call_id))
    except (ValueError, TypeError):
        return None


def _tem_ancora_de_horario(parte: str) -> bool:
    """A metade parece mesmo dia/hora? Ancoras aceitas: hora (14h, 10h30,
    14:30), data dd/mm, dia da semana, hoje/amanha. Comparacao sem acento e
    minuscula ("Terça" conta), mas a parte devolvida segue a original.
    """
    nfkd = unicodedata.normalize("NFKD", parte or "")
    base = "".join(c for c in nfkd if not unicodedata.combining(c)).lower()
    if re.search(r"\b\d{1,2}h(\d{2})?\b", base):
        return True
    if re.search(r"\b\d{1,2}:\d{2}\b", base):
        return True
    if re.search(r"\b\d{1,2}/\d{1,2}\b", base):
        return True
    if re.search(r"\b(hoje|amanha)\b", base):
        return True
    return any(re.search(rf"\b{nome}\b", base) for nome in DIAS_SEMANA)


def _parsear_horarios(texto: str) -> tuple[str, str] | None:
    """"terca 14h ou quinta 10h" vira ("terca 14h", "quinta 10h").

    Devolve as partes ORIGINAIS (com o acento e a caixa do gestor): elas viram
    o {opcao_a}/{opcao_b} do texto aprovado, e reescrever o que ele digitou
    seria inventar horario. Prefixo "horarios da fulana:" e cortado; separador
    oficial e " ou ", com "/" e ";" de reserva (so quando aparecem UMA vez, pra
    nao picar "12/08 14h"). Exige EXATAMENTE 2 opcoes de 2 a 80 caracteres, e
    CADA metade precisa de uma ancora de dia/hora (_tem_ancora_de_horario):
    sem a ancora, "a fabiana veio ou nao veio?" seria engolido como um par de
    opcoes so por ter " ou " no meio, roubando frases do fluxo normal.
    Qualquer outra coisa devolve None e o texto segue o fluxo normal.
    """
    bruto = (texto or "").strip()
    m = _RE_PREFIXO_HORARIOS_NOME.match(bruto) or _RE_PREFIXO_HORARIOS_SECO.match(bruto)
    if m:
        bruto = bruto[m.end():].strip()
    if not bruto:
        return None
    partes = [p.strip() for p in re.split(r"\s+ou\s+", bruto, flags=re.IGNORECASE)]
    if len(partes) != 2:
        for separador in ("/", ";"):
            if bruto.count(separador) == 1:
                partes = [p.strip() for p in bruto.split(separador)]
                break
    if len(partes) != 2:
        return None
    if not all(2 <= len(p) <= 80 for p in partes):
        return None
    if not all(_tem_ancora_de_horario(p) for p in partes):
        return None
    return partes[0], partes[1]


def _nome_do_prefixo_horarios(texto: str) -> str:
    m = _RE_PREFIXO_HORARIOS_NOME.match((texto or "").strip())
    return m.group("nome").strip() if m else ""


def _parece_colado_de_lead(texto: str) -> bool:
    """Passo 0y: isso tem cara de conversa COPIADA do lead? Nunca levanta.

    O pre-filtro do INTERPRETE ja sabia responder isso (multilinha, texto longo
    demais, marca de transcricao tipo "[10:32] Fabiana:"), mas ele rodava DENTRO
    do passo da IA, e a IA e o unico caminho que NAO executa nada sozinho. Quem
    executa sem ficha e o bloco 0, que acontece antes. Este helper leva a mesma
    defesa pro topo do `_atender`.

    DUAS decisoes que precisam ficar escritas, porque as duas sao o limite entre
    fechar um buraco e criar uma regressao:

      1. O PREFIXO OFICIAL DE HORARIOS E EXCECAO. O proprio servidor instrui
         "me responda assim: horarios da fulana: terca 14h ou quinta 10h", e
         esse "nome:" no comeco da linha e exatamente a assinatura que o
         pre-filtro condena. Rodar o pre-filtro no texto cru barraria a resposta
         que o sistema PEDIU (regressao imediata com 2+ reguas abertas). Entao a
         conferencia roda no MIOLO, depois de cortar o prefixo oficial. Colar
         transcricao dentro do prefixo ("horarios da fabiana: [10:32] Fabiana:
         ...") continua sendo pego, porque a marca segue no miolo.
      2. QUEM ESTE PORTAO DESLIGA SAO SO OS TRES PASSOS QUE EXECUTAM SEM FICHA
         (0a, 0b, 0c). O 0d (remarcar) fica de fora de proposito: ele so ABRE
         FICHA, e ficha ainda exige `confirmo CODIGO` com o mundo revalidado, ou
         seja, texto de terceiro nao consegue mexer em nada por la. Incluir o 0d
         custaria caro e nao compraria seguranca.

    UMA TERCEIRA COISA, escrita porque ela ja foi tentada e reprovada
    (11/08/2026): a ideia obvia de "se `_parsear_horarios(miolo)` devolve um par
    valido, nao condena" ABRE UM BURACO. Colar "[10:32] Fabiana: terca 14h ou
    quinta 10h" da um par valido (as duas metades tem ancora e cabem no limite),
    e o 0a gravaria "[10:32] Fabiana: terca 14h" VERBATIM como a opcao que vai
    pro lead. A regressao do par de horarios foi consertada onde ela nasceu, no
    `interprete._cheira_a_transcricao`: la a hora que ABRE LINHA (carimbo de
    mensagem) deixou de ser confundida com a hora que ele digita no meio da
    frase (opcao de horario). Aqui nao entra excecao nenhuma.

    Sem o INTERPRETE (deploy parcial) devolve False: o bloco 0 volta a ser o que
    era ontem, que e o comportamento que ja rodava em producao. Fechar o bloco 0
    por falta de um modulo opcional seria trocar um risco por um apagao.
    """
    if interprete is None:
        return False
    bruto = (texto or "").strip()
    prefixo = (
        _RE_PREFIXO_HORARIOS_NOME.match(bruto) or _RE_PREFIXO_HORARIOS_SECO.match(bruto)
    )
    miolo = bruto[prefixo.end():].strip() if prefixo else bruto
    if not miolo:
        return False
    try:
        return interprete.pre_filtro(miolo) is not None
    except Exception as e:
        logger.warning("operador.porteiro.pre_filtro_erro erro=%s", e)
        return False


def _tentar_horarios(db: Session, texto: str, norm: str) -> str | None:
    """Passo 0a: os 2 horarios do closer que uma regua esta esperando.

    So age quando EXISTE regua em `aguardando_horarios` (fora disso, custo de
    um SELECT e nada mais). Pedido de remarcacao ("remarca a fabiana pra terca
    14h ou quinta 10h") tambem tem " ou " dentro e enganaria o parser: por isso
    os gatilhos do passo 0d dao meia-volta aqui na primeira linha.
    """
    primeiro = norm.split(" ", 1)[0] if norm else ""
    if primeiro in INICIOS_REMARCAR or norm.startswith(INICIOS_REMARCAR_FRASE):
        return None
    mod = _resgate()
    if mod is None:
        return None
    fn = getattr(mod, "reguas_aguardando_horarios", None)
    if fn is None:
        return None
    try:
        reguas = list(fn(db))
    except Exception as e:
        logger.exception("operador.porteiro.reguas_erro erro=%s", e)
        return None
    if not reguas:
        return None
    par = _parsear_horarios(texto)
    if par is None:
        return None
    opcao_a, opcao_b = par

    if len(reguas) == 1:
        escolhida = reguas[0]
    else:
        nome_prefixo = _nome_do_prefixo_horarios(texto)
        casadas = [
            (call, degrau) for call, degrau in reguas
            if nome_prefixo and _nome_casa(_nome_da_call(call), nome_prefixo)
        ]
        if len(casadas) == 1:
            escolhida = casadas[0]
        else:
            linhas = "\n".join(
                f"- {_nome_da_call(c)} (call {_quando_call(c)})" for c, _d in reguas
            )
            return (
                f"Tem {len(reguas)} réguas esperando horários e preciso saber "
                f"de qual lead são esses.\n{linhas}\n"
                f"Me responda assim: horários da fulana: {opcao_a} ou {opcao_b}"
            )

    call, _degrau = escolhida
    nome = _nome_da_call(call)
    try:
        r = mod.registrar_horarios(db, call.id, opcao_a, opcao_b)
    except Exception as e:
        logger.exception(
            "operador.porteiro.registrar_horarios_erro call=%s erro=%s", call.id, e,
        )
        return "Tentei registrar os horários e deu erro no meio. Nada foi enviado pro lead."
    if not getattr(r, "ok", False):
        detalhe = (getattr(r, "detalhe", "") or "").strip() or "o motor da régua recusou"
        return f"Não registrei os horários: {detalhe}. Nada foi enviado pro lead."
    logger.info("operador.porteiro.horarios_registrados call=%s", call.id)
    if not _flag_regua_ligada(mod):
        return (
            f"Anotei pra {nome}: {opcao_a} ou {opcao_b}.\n"
            "A régua está desligada agora, então nenhuma ficha sai até ela religar. "
            "Nada foi enviado pro lead."
        )
    _ciclo_resgate_inline(db, mod)
    return (
        f"Anotei pra {nome}: {opcao_a} ou {opcao_b}.\n"
        "A ficha da M1 chega em instantes. Nada sai pro lead sem o seu confirmo."
    )


def _tentar_liguei(db: Session, norm: str) -> str | None:
    """Passo 0b: "liguei" fecha o degrau de LIGACAO e arma a ficha da M3.

    O aviso de ligacao do engine instrui exatamente esta resposta, entao ela
    tem que ser entendida aqui, sem IA. Com 2+ ligacoes pendentes, o nome
    desambigua ("liguei fabiana").
    """
    m = _RE_LIGUEI.match(norm)
    if m is None:
        return None
    mod = _resgate()
    if mod is None:
        return "Não achei nenhuma ligação pendente da régua."
    try:
        abertas = list(db.scalars(
            select(TentativaRemarcacao).where(
                TentativaRemarcacao.tipo_degrau == "ligacao",
                TentativaRemarcacao.estado.in_(ESTADOS_LIGACAO_ABERTA),
            )
        ))
    except Exception as e:
        logger.exception("operador.porteiro.ligacoes_erro erro=%s", e)
        return "Tentei achar a ligação pendente e deu erro no meio. Nada foi registrado."

    termo = resolver.limpar_termo(m.group(2) or "")
    candidatas: list[tuple[Call, str]] = []
    for degrau in abertas:
        try:
            call = db.get(Call, degrau.call_id)
        except Exception:
            call = None
        if call is None:
            continue
        nome = _nome_da_call(call)
        if termo and not _nome_casa(nome, termo):
            continue
        candidatas.append((call, nome))

    if not candidatas:
        if termo and abertas:
            return f"Não achei ligação pendente da régua pra {termo}."
        return "Não achei nenhuma ligação pendente da régua."
    if len(candidatas) > 1:
        linhas = "\n".join(
            f"- {nome} (call {_quando_call(call)})" for call, nome in candidatas
        )
        return (
            f"Tem {len(candidatas)} ligações pendentes da régua, não sei qual você fez.\n"
            f'{linhas}\nMe diga com o nome: "liguei fulana".'
        )

    call, nome = candidatas[0]
    try:
        r = mod.registrar_ligacao_feita(db, call.id)
    except Exception as e:
        logger.exception(
            "operador.porteiro.registrar_ligacao_erro call=%s erro=%s", call.id, e,
        )
        return "Tentei registrar a ligação e deu erro no meio. Nada foi registrado."
    if not getattr(r, "ok", False):
        detalhe = (getattr(r, "detalhe", "") or "").strip() or "o motor da régua recusou"
        return f"Não registrei a ligação: {detalhe}."
    logger.info("operador.porteiro.ligacao_registrada call=%s", call.id)
    hhmm = datetime.now(BR).strftime("%Hh%M")
    if not _flag_regua_ligada(mod):
        return (
            f"Registrado: ligação pra {nome} feita {hhmm}. "
            "A régua está desligada agora, então a ficha da M3 só sai quando ela religar."
        )
    _ciclo_resgate_inline(db, mod)
    return (
        f"Registrado: ligação pra {nome} feita {hhmm}. "
        "Preparando a M3; a ficha chega em instantes."
    )


def _tem_gatilho_fluxo_a(norm: str) -> bool:
    """So a leitura do TEXTO do fluxo A: "a fabiana avisou que nao vem"?

    Separado do `_tentar_fluxo_a` (11/08/2026) porque dois lugares precisam da
    MESMA leitura: quem executa o passo 0c e quem so quer saber se o texto tinha
    forma de comando do bloco 0 (pra nao pular o bloco calado). Puro: nao ve
    banco, nao ve flag, nao tem efeito.
    """
    tokens = norm.split(" ")
    if any(t in GATILHOS_AVISOU for t in tokens):
        return True
    # Bigrama "nao vai"/"nao vem" precedido de algo que possa ser nome. So o
    # PRIMEIRO bigrama conta (era um `break` no codigo original): "nao vai" mais
    # pra frente da frase ja e outra conversa.
    for i, token in enumerate(tokens[:-1]):
        if token == "nao" and tokens[i + 1] in ("vai", "vem"):
            antes = [
                t for t in tokens[:i]
                if t and t not in PALAVRAS_NEUTRAS and t not in PALAVRAS_FLUXO_A
            ]
            return bool(resolver.limpar_termo(" ".join(antes)))
    return False


def _tem_forma_de_bloco0(texto: str, norm: str) -> bool:
    """O texto tem a FORMA de um dos 3 comandos que executam sem ficha?

    Puro de proposito (nenhum SELECT, nenhum efeito): serve pra uma coisa so,
    que e nao pular o bloco 0 CALADO. Quando o portao 0y desliga o bloco e o
    texto tinha forma de comando de la, o gestor precisa ouvir isso; sem esta
    conferencia o fluxo seguia e respondia OUTRA coisa, e ele ficava achando
    que o sistema tinha registrado (bug de silencio pego em 11/08/2026).

    Espelha o desvio do 0a: frase que comeca com verbo de remarcar e do 0d, que
    nem passa por este portao.
    """
    primeiro = norm.split(" ", 1)[0] if norm else ""
    e_remarcacao = primeiro in INICIOS_REMARCAR or norm.startswith(INICIOS_REMARCAR_FRASE)
    if not e_remarcacao and _parsear_horarios(texto) is not None:
        return True
    if _RE_LIGUEI.match(norm):
        return True
    return _tem_gatilho_fluxo_a(norm)


def _tentar_fluxo_a(db: Session, norm: str) -> str | None:
    """Passo 0c: "a fabiana avisou que nao vem" liga o reagendamento SEM cobranca.

    Decisao do gestor (07/08): lead que AVISOU nao leva a regua de resgate,
    leva reagendamento direto (pausa os envios, pede os 2 horarios, M1 gentil).
    So roda com a flag da regua ligada: com ela desligada, tudo como hoje.
    A trava `_termo_e_so_nome` continua valendo: sobrou palavra que nao e nome,
    e pergunta, nao aviso, e segue o fluxo normal.
    """
    if not _tem_gatilho_fluxo_a(norm):
        return None
    tokens = norm.split(" ")

    mod = _resgate()
    if mod is None:
        return None
    try:
        if not mod.regua_resgate_ativa():
            return None
    except Exception as e:
        logger.exception("operador.porteiro.flag_resgate_erro erro=%s", e)
        return None

    sobras = [
        t for t in tokens
        if t and t not in PALAVRAS_NEUTRAS and t not in PALAVRAS_FLUXO_A
    ]
    termo = resolver.limpar_termo(" ".join(sobras))
    if not termo:
        return (
            "Entendi que um lead avisou que não vem, mas não sei quem.\n"
            'Me diga com o nome junto: "fulana avisou que não vem".'
        )

    busca = resolver.resolver_call(db, termo, incluir_passadas=False)
    if busca.vazio or busca.ambiguo:
        return resolver.texto_desambiguacao(busca)
    escolhido = busca.escolhido
    if not _termo_e_so_nome(escolhido.nome_lead, termo):
        logger.info("operador.porteiro.fluxo_a_descartado motivo=termo_alem_do_nome")
        return None

    call = _call_do_candidato(db, escolhido)
    if call is None:
        return "Achei essa call na busca e ela sumiu do banco. Não fiz nada."

    # Corte por call (ordem do gestor, 07/08): call criada ANTES da ativacao
    # da regua segue no protocolo antigo, sem excecao. A flag global ja passou
    # la em cima; aqui e a checagem POR CALL (furo pego pelo revisador na
    # rodada 4: sem isso o fluxo A punha call antiga no protocolo novo).
    try:
        if not mod.regua_aplica_a_call(call):
            return (
                f"A call de {escolhido.nome_lead} ({escolhido.quando}) foi "
                "agendada antes da regua nova, entao ela segue no fluxo "
                "antigo. Se quiser o protocolo novo NESSA call, me diga "
                "explicitamente e eu abro excecao."
            )
    except Exception as e:
        logger.exception("operador.porteiro.fluxo_a_corte_erro call=%s erro=%s", call.id, e)
        return "Nao consegui conferir a data de corte da regua. Nao fiz nada."

    try:
        ja_tem = db.scalar(
            select(TentativaRemarcacao.id)
            .where(TentativaRemarcacao.call_id == call.id)
            .limit(1)
        )
    except Exception as e:
        logger.exception("operador.porteiro.fluxo_a_trinco_erro call=%s erro=%s", call.id, e)
        return "Não consegui conferir a régua dessa call. Não fiz nada."
    if ja_tem is not None:
        return (
            f"A call de {escolhido.nome_lead} ({escolhido.quando}) já tem régua "
            "ou cadência de remarcação criada. Não criei uma segunda."
        )

    try:
        try:
            # A resposta abaixo JA pede os 2 horarios: avisa o engine pra ele
            # nao repetir o pedido no ciclo seguinte.
            r = mod.criar_regua_reagendamento(
                db, call, fonte="porteiro_fluxo_a", pedido_horarios_ja_feito=True,
            )
        except TypeError:
            # Variante do engine sem o parametro: cria do mesmo jeito (o pior
            # caso e um pedido de horarios repetido pro gestor, nunca pro lead).
            r = mod.criar_regua_reagendamento(db, call, fonte="porteiro_fluxo_a")
    except Exception as e:
        logger.exception("operador.porteiro.fluxo_a_erro call=%s erro=%s", call.id, e)
        return "Tentei ligar o reagendamento e deu erro no meio. Nada foi feito."
    if not getattr(r, "ok", False):
        detalhe = (getattr(r, "detalhe", "") or "").strip() or "o motor da régua recusou"
        return f"Não liguei o reagendamento: {detalhe}. Nada foi enviado pro lead."

    logger.info("operador.porteiro.fluxo_a_criado call=%s", call.id)
    return (
        f"Entendi: {escolhido.nome_lead} avisou que não vem na call de "
        f"{escolhido.quando}. Pausei os envios dessa call. Me manda os 2 horários "
        "que o closer tem livres, assim: terça 14h ou quinta 10h, que eu preparo a "
        "mensagem de reagendamento. Nada sai sem você aprovar."
    )


def _parsear_data_hora(texto: str) -> datetime | None:
    """"amanha 10h", "sexta 14h30", "12/08 15h" viram datetime de Brasilia.

    Trabalha no texto CRU (o normalizar do resolver come a barra do 12/08),
    apenas minusculo e sem acento. Padroes: hoje/amanha + hora, dia da semana +
    hora (proxima ocorrencia futura), dd/mm + hora. Hora no formato 10h ou
    10h30. Duas ancoras de dia, duas horas, ou zero de qualquer um = None:
    chutar data de call e o tipo de erro que nao tem desfazer barato.
    """
    nfkd = unicodedata.normalize("NFKD", texto or "")
    base = "".join(c for c in nfkd if not unicodedata.combining(c)).lower()
    base = "".join(c if (c.isalnum() or c.isspace() or c == "/") else " " for c in base)
    base = " ".join(base.split())

    horas = re.findall(r"\b(\d{1,2})h(\d{2})?\b", base)
    if len(horas) != 1:
        return None
    hora, minuto = int(horas[0][0]), int(horas[0][1] or 0)
    if hora > 23 or minuto > 59:
        return None

    agora = datetime.now(BR)
    ancoras: list[tuple[str, Any]] = []
    if re.search(r"\bamanha\b", base):
        ancoras.append(("relativo", 1))
    if re.search(r"\bhoje\b", base):
        ancoras.append(("relativo", 0))
    for d, mes in re.findall(r"\b(\d{1,2})/(\d{1,2})\b", base):
        ancoras.append(("data", (int(d), int(mes))))
    dias = {idx for nome, idx in DIAS_SEMANA.items() if re.search(rf"\b{nome}\b", base)}
    for idx in sorted(dias):
        ancoras.append(("semana", idx))
    if len(ancoras) != 1:
        return None

    tipo, valor = ancoras[0]
    if tipo == "relativo":
        dia = agora.date() + timedelta(days=valor)
    elif tipo == "data":
        d, mes = valor
        try:
            dia = agora.date().replace(month=mes, day=d)
        except ValueError:
            return None
    else:
        delta = (valor - agora.weekday()) % 7
        dia = agora.date() + timedelta(days=delta)
        if delta == 0 and (hora, minuto) <= (agora.hour, agora.minute):
            dia += timedelta(days=7)
    try:
        return datetime(dia.year, dia.month, dia.day, hora, minuto, tzinfo=BR)
    except ValueError:
        return None


def _termo_sem_data(tokens: list[str]) -> str:
    """Sobra da frase de remarcacao sem gatilho e sem data/hora: o nome."""
    sobras = []
    for t in tokens:
        if not t or t in TOKENS_DATA or t in GATILHOS_REMARCAR_TOKENS:
            continue
        if re.fullmatch(r"\d{1,2}", t):  # pedacos de "12/08" (o normalizar comeu a barra)
            continue
        if re.fullmatch(r"\d{1,2}h\d{0,2}", t):
            continue
        sobras.append(t)
    return resolver.limpar_termo(" ".join(sobras))


def _tentar_remarcar(db: Session, texto: str, norm: str) -> str | None:
    """Passo 0d: "remarca a fabiana pra sexta 10h" abre a FICHA de remarcar.

    Nada executa aqui: o verbo `remarcar_call` (acoes_remarcar) monta a previa
    com as MESMAS funcoes da tela e abre a ficha; quem aplica e o `confirmo`.
    V1 so muda data e hora, e a ficha declara isso.
    """
    tokens = norm.split(" ")
    primeiro = tokens[0] if tokens else ""
    if primeiro not in INICIOS_REMARCAR and not norm.startswith(INICIOS_REMARCAR_FRASE):
        return None

    termo = _termo_sem_data(tokens)
    if not termo:
        return (
            "Entendi que você quer remarcar uma call, mas não sei de quem.\n"
            'Me diga tipo: "remarca a fulana pra sexta 10h".'
        )
    busca = resolver.resolver_call(db, termo, incluir_passadas=True)
    if busca.vazio or busca.ambiguo:
        return resolver.texto_desambiguacao(busca)
    escolhido = busca.escolhido

    data_nova = _parsear_data_hora(texto)
    if data_nova is None:
        primeiro_nome = escolhido.nome_lead.strip().split(" ")[0]
        return (
            f"Entendi que você quer remarcar a call de {escolhido.nome_lead}, mas "
            f"preciso do dia e hora. Me diga tipo: remarca a {primeiro_nome} pra "
            "sexta 10h, ou 12/08 15h."
        )

    call = _call_do_candidato(db, escolhido)
    if call is None:
        return (
            "Achei essa call na busca e ela sumiu do banco na hora de abrir a ficha. "
            "Não executei nada."
        )
    return _ficha_remarcar(db, call, escolhido.nome_lead, data_nova)


def _ficha_remarcar(
    db: Session, call: Call, nome_lead: str, data_nova: datetime,
) -> str:
    """Abre a ficha de remarcar, com import tardio e defensivo do modulo.

    Um lugar so pros dois caminhos que remarcam (o passo 0d, por palavra chave,
    e o da IA): a previa da remarcacao usa as MESMAS funcoes da tela, e duas
    copias disto acabariam divergindo do que a tela mostra.
    """
    try:
        from app.services.operador import acoes_remarcar
    except Exception as e:
        logger.exception("operador.porteiro.acoes_remarcar_import_falhou erro=%s", e)
        return (
            f"Anotei que você quer remarcar a call de {nome_lead}, mas a "
            "ação de remarcar não está disponível por aqui agora. Faz na tela."
        )
    return acoes_remarcar.abrir_ficha_remarcar(db, call, nome_lead, data_nova)


# ---------------------------------------------------------------------------
# Entrada (o gancho que o core chama)
# ---------------------------------------------------------------------------


def atender(db: Session, texto: str) -> str | None:
    """Gancho do core. Recebe SO o texto que o gestor digitou. NUNCA levanta."""
    try:
        return _atender(db, texto)
    except Exception as e:
        logger.exception("operador.porteiro.erro chars=%d erro=%s", len(texto or ""), e)
        return "Tentei entender isso e deu erro no meio. Nada foi executado."


def _atender(db: Session, texto: str) -> str:
    norm = resolver.normalizar(texto)
    if not norm:
        # So pontuacao ou emoji. Frase curta, nunca o cardapio: ele nao pediu.
        return _texto_nao_entendi()

    # 0z. pedido explicito de ajuda: o UNICO lugar que devolve o cardapio.
    # Deterministico e primeiro de proposito (match exato da mensagem inteira,
    # nao colide com nenhum outro passo) pra que a pergunta "o que voce faz"
    # nunca dependa de API de terceiro pra ser respondida.
    if norm in PEDIDOS_DE_AJUDA:
        logger.info("operador.porteiro.ajuda_pedida")
        return _texto_ajuda()

    # 0y. texto com cara de conversa colada do lead. Custo zero, sem rede e sem
    # banco. Ele NAO responde nada aqui: so desliga os tres sub-passos do bloco
    # 0 que executam SEM ficha, porque sao os unicos em que texto de terceiro
    # vira acao (o 0a chega a gravar as duas metades VERBATIM, e elas viram a
    # mensagem que vai pro LEAD). Quando o texto nao tinha forma de comando do
    # bloco 0, ele segue o fluxo normal e, se ninguem entender, o passo 5 diz o
    # que o codigo viu: chegou com cara de varias mensagens coladas.
    colado_de_lead = _parece_colado_de_lead(texto)

    # 0. regua de resgate e remarcacao (cada sub-passo devolve None quando o
    # texto nao e com ele, e o fluxo segue identico ao de antes)
    if colado_de_lead:
        logger.warning(
            "operador.porteiro.bloco0_pulado motivo=texto_colado chars=%d",
            len(texto or ""),
        )
        # Pular calado era o pior dos dois mundos: o texto tinha forma de "os 2
        # horarios" ou de "liguei", o bloco 0 nao rodava, e algum passo la
        # embaixo respondia OUTRA coisa. Ele saia da conversa achando que ficou
        # registrado. Falha silenciosa e proibida no projeto: quando o portao
        # apaga um comando, ele fala. Nada foi executado ate aqui.
        if _tem_forma_de_bloco0(texto, norm):
            return _texto_nao_entendi(parece_colado=True)
    else:
        resposta = _tentar_horarios(db, texto, norm)
        if resposta:
            return resposta
        resposta = _tentar_liguei(db, norm)
        if resposta:
            return resposta
        resposta = _tentar_fluxo_a(db, norm)
        if resposta:
            return resposta
    # 0d fica FORA do portao 0y de proposito (ele so abre ficha; o porque esta
    # em `_parece_colado_de_lead`).
    resposta = _tentar_remarcar(db, texto, norm)
    if resposta:
        return resposta

    # 0e. ele mandou so o codigo da ficha, esquecendo o `confirmo`. Nao executa,
    # nao abre ficha, nao consome pendencia, nao mexe na memoria: so explica o
    # que falta. Antes da IA (mudou de lugar em 11/08/2026, era o passo 3d):
    # codigo de ficha nao e linguagem natural, e mandar `KJTP` pro modelo seria
    # pagar por uma resposta que o codigo ja sabe dar. Nao ha colisao com nome
    # de gente: `portao.ALFABETO_CODIGO` so tem consoante, e a funcao so responde
    # quando existe ficha VIVA com aquele codigo exato.
    resposta = _codigo_sem_confirmo(db, texto)
    if resposta:
        return resposta

    # 1. verbo por nome. ANTES DA IA (mudou de lugar em 11/08/2026): "fabiana
    # veio" e "fabiana furou" sao a resposta que o proprio servidor pede as
    # 08h55, no rodape do boletim e na pergunta pos call com duas calls abertas.
    # Com a IA na frente bastava o modelo ler isso como `estado_da_call` com
    # confianca media pro veredito do dia virar uma leitura, e a call ficar sem
    # marcacao. As tres travas do passo 1 (ver docstring do modulo) ja separam
    # pergunta de ordem, e quando elas recusam ele devolve None: a IA recebe a
    # frase logo abaixo, sem perder nada do que ela veio resolver.
    resposta, aviso_guardado = _tentar_acao(db, norm)
    if resposta:
        return resposta

    # 1b. INTERPRETE: o terceiro cerebro traduz a frase dele em intencao. O que
    # ele devolve ja veio validado contra os registries reais; ACAO daqui SO
    # ABRE FICHA. None = a IA nao ajudou (fora do ar, teto, confianca baixa,
    # campo reprovado), e o fluxo segue exatamente como era antes dela existir.
    resposta, parece_colado = _tentar_interprete(db, texto, norm)
    if resposta:
        return resposta
    # O 0y e o portao 1 do passo 1b rodam o MESMO helper no MESMO texto, entao
    # os dois ja concordam. O `or` fica por um motivo mecanico, nao teorico: o
    # 1b devolve False em todos os caminhos que nem chegam a conferir (interprete
    # ausente, excecao, portao 2 ou 3), e um False desses nao pode apagar o que
    # o 0y ja tinha visto.
    parece_colado = parece_colado or colado_de_lead

    # 2. acao que ainda nao existe: fala a verdade em vez de responder outra
    # coisa. Antes da consulta porque ordem e ordem: quem digita "pausa os
    # envios do marcos" nao esta perguntando quantas mensagens sairam hoje.
    if norm.startswith(INICIOS_ACAO_AINDA_NAO):
        logger.info("operador.porteiro.acao_fase_2")
        return TEXTO_AINDA_NAO

    # 3. consulta por palavra chave
    nome_consulta = _classificar(norm)

    # Periodo ("amanha", "12/08", "semana que vem") sai UMA vez e serve os
    # passos 3a, 3b e 3c. Custo zero: regex, sem banco e sem IA.
    p = _periodo_do_texto(texto)
    expressao = (getattr(p, "expressao", "") or "") if p is not None else ""
    rotulo = (getattr(p, "rotulo", None) or None) if p is not None else None

    # 3a. o periodo sobrepoe a agenda. Ate 07/08, "minha agenda de amanhã"
    # casava `agenda_de_hoje` pela raiz "agenda de" e respondia o dia ERRADO,
    # que e o pior tipo de resposta: parece certa. "hoje" continua em
    # `agenda_de_hoje` e "essa semana" em `agenda_da_semana`, bit a bit.
    if p is not None and nome_consulta in (None, "agenda_de_hoje", "agenda_da_semana"):
        ja_coberto = (
            (nome_consulta == "agenda_de_hoje" and _periodo_e_hoje(p))
            or (nome_consulta == "agenda_da_semana" and _periodo_e_semana_corrente(p))
        )
        # Sem consulta casada, o periodo so manda quando NAO sobrou nome na
        # frase: "e a carol amanha?" era a ficha da Carol antes deste lote e
        # continua sendo. Dia nenhum ganha de um nome.
        sobrou_nome = nome_consulta is None and bool(_termo_alvo(texto, expressao))
        if not ja_coberto and not sobrou_nome:
            if "agenda_do_periodo" in consultas.CONSULTAS:
                nome_consulta = "agenda_do_periodo"
                logger.info("operador.porteiro.periodo rotulo=%s", rotulo or "?")
            else:
                # Lote pela metade (o parser existe, a consulta nao): grita, e
                # a agenda de hoje segue respondendo como sempre.
                logger.error("operador.porteiro.consulta_inexistente nome=agenda_do_periodo")

    # 3b. "o que ja saiu pra carol" e pergunta de UM lead, nao do dia inteiro:
    # a ficha dele traz macros enviadas, pendentes e a proxima. So troca quando
    # o nome resolve pra UMA call; "o que ainda falta sair hoje" nao tem alvo e
    # segue global, identico a hoje.
    lead_termo: str | None = None
    lead_call_id: str | None = None
    if nome_consulta == "envios_de_hoje":
        alvo = _termo_alvo(texto, expressao)
        if alvo:
            busca = resolver.resolver_call(db, alvo, incluir_passadas=True)
            if busca.unico:
                nome_consulta = "estado_da_call"
                lead_termo, lead_call_id = alvo, busca.escolhido.call_id
                logger.info("operador.porteiro.envios_por_lead vira=estado_da_call")

    # 3c. entendi a intencao e falta SO o nome. Antes de perguntar, tenta o
    # lead da memoria curta (10 min). MEMORIA NAO AUTORIZA ACAO: tudo aqui e
    # consulta de leitura, e o texto que vai pra ela e sempre texto DELE.
    consulta_alvo = consultas.CONSULTAS.get(nome_consulta) if nome_consulta else None
    if consulta_alvo is not None and consulta_alvo.precisa_alvo and not lead_termo:
        alvo = _termo_alvo(texto, expressao)
        if alvo:
            lead_termo = alvo
        else:
            ctx = contexto.ler()
            if ctx and ctx.ultima_intencao and ctx.ultimo_lead_termo:
                busca = resolver.resolver_call(db, ctx.ultimo_lead_termo, incluir_passadas=True)
                if busca.unico:
                    logger.info(
                        "operador.porteiro.alvo_por_memoria intencao=%s", nome_consulta,
                    )
                    return _responder_consulta(
                        db, nome_consulta, ctx.ultimo_lead_termo,
                        lead_termo=ctx.ultimo_lead_termo,
                        lead_call_id=busca.escolhido.call_id,
                        periodo_rotulo=rotulo,
                    )
            contexto.guardar_pendencia(
                contexto.CHAVE_UNICA, nome_consulta, periodo_rotulo=rotulo,
            )
            logger.info("operador.porteiro.pendencia_gravada intencao=%s", nome_consulta)
            return _pergunta_de_quem(nome_consulta)

    if nome_consulta:
        return _responder_consulta(
            db, nome_consulta, texto,
            lead_termo=lead_termo, lead_call_id=lead_call_id, periodo_rotulo=rotulo,
        )

    # (o antigo passo 3d, "codigo sem confirmo", subiu pro passo 0e: ele precisa
    # acontecer ANTES da IA. Nada foi apagado, so mudou de lugar.)

    # 4. o nome solto que responde o "De quem?" do passo 3c.
    if _parece_so_nome(texto):
        ctx = contexto.ler()
        pendente = ctx.intencao_pendente if ctx else None
        pendente_valido = (
            pendente in consultas.CONSULTAS
            and consultas.CONSULTAS[pendente].precisa_alvo
        ) if pendente else False
        if pendente_valido:
            busca = resolver.resolver_call(db, texto, incluir_passadas=True)
            if busca.vazio or busca.ambiguo:
                # Ele so errou o nome: a intencao continua valendo, a pendencia
                # NAO e consumida.
                return resolver.texto_desambiguacao(busca)
            contexto.consumir_pendencia()
            logger.info("operador.porteiro.pendencia_resolvida intencao=%s", pendente)
            return _responder_consulta(
                db, pendente, texto,
                lead_termo=resolver.limpar_termo(texto),
                lead_call_id=busca.escolhido.call_id,
            )

    # 4b. nome solto (o rodape do boletim: "responda o nome dele"). Sem memoria
    # fresca o comportamento e o de sempre: `estado_da_call`.
    if resolver.limpar_termo(texto):
        busca = resolver.resolver_call(db, texto)
        if not busca.vazio:
            ctx = contexto.ler()
            alvo_consulta = "estado_da_call"
            if (
                _parece_so_nome(texto)
                and ctx
                and ctx.ultima_intencao in consultas.CONSULTAS
                and consultas.CONSULTAS[ctx.ultima_intencao].precisa_alvo
            ):
                # "e o marcos?" logo depois de "a carol entrou no grupo?"
                # responde PRONTIDAO do Marcos. Continua sendo leitura.
                alvo_consulta = ctx.ultima_intencao
            return _responder_consulta(
                db, alvo_consulta, texto,
                lead_termo=resolver.limpar_termo(texto),
                lead_call_id=busca.escolhido.call_id if busca.unico else None,
            )

    # 5. o que sobrou. `aviso_guardado` e o "nao achei call de X" do passo 1,
    # que informa mais que qualquer frase generica.
    #
    # Desde 11/08/2026 isto NAO e mais o cardapio de 11 linhas: 6 das 9 ultimas
    # conversas dele terminaram nele, sempre com os mesmos 611 caracteres. A
    # resposta virou uma frase curta que admite que nao entendeu e ensina a
    # pedir o cardapio ("ajuda"), que e o passo 0z.
    #
    # A frase vai pro ledger que ja existe (`log_operacao`, migration 026, 45
    # dias de retencao): e assim que a proxima rodada sabe o que FALTA, em vez
    # de listar o que ja existe. `categoria` so aceita "sistema" e `resultado`
    # vira "skip" porque nada foi executado.
    ctx = contexto.ler()
    log_operacao.registrar(
        "sistema", "operador.nao_entendi",
        resultado="skip",
        detalhe={
            "frase": (texto or "")[:300],
            "ultima_intencao": ctx.ultima_intencao if ctx else None,
            "tinha_periodo": bool(p),
            "periodo_rotulo": ctx.ultimo_periodo_rotulo if ctx else None,
            "tinha_pendencia": bool(ctx and ctx.intencao_pendente),
            "ia_no_ar": _ia_no_ar(),
            "parece_colado": parece_colado,
        },
    )
    contexto.esquecer()
    logger.info(
        "operador.porteiro.nao_entendi chars=%d ia_no_ar=%s",
        len(texto or ""), _ia_no_ar(),
    )
    return _texto_nao_entendi(aviso_guardado, parece_colado=parece_colado)


# ---------------------------------------------------------------------------
# 1. Verbo por nome
# ---------------------------------------------------------------------------


def _tentar_acao(db: Session, norm: str) -> tuple[str | None, str | None]:
    """(resposta pronta, aviso guardado pro fim). Ambos None = nao era acao.

    O "aviso guardado" existe pra nao sequestrar pergunta: "algum lead nao
    entrou no grupo" tem sinal de presenca dentro ("entrou"), mas nao aponta pra
    lead nenhum. Nesse caso a mensagem segue pra classificacao de consulta, e o
    "nao achei call de X" so e usado se nada mais casar.
    """
    sinal = _ler_sinal(norm)
    if sinal is None:
        return None, None
    intencao, termo = sinal
    rotulo = "como realizada" if intencao == VEIO else "como não compareceu"

    if not termo:
        return (
            f"Entendi que você quer marcar uma call {rotulo}, mas não sei de quem.\n"
            'Me diga com o nome junto: "fulano veio" ou "fulano furou".'
        ), None

    busca = resolver.resolver_call(db, termo, incluir_passadas=True)
    if busca.vazio:
        return None, resolver.texto_desambiguacao(busca)

    escolhido, recusa = _call_ja_iniciada(busca, rotulo)
    if escolhido is None:
        return recusa, None

    if not _termo_e_so_nome(escolhido.nome_lead, termo):
        # Sobrou palavra que nao e nome: isso e pergunta, nao ordem.
        logger.info("operador.porteiro.sinal_descartado motivo=termo_alem_do_nome")
        return None, None

    call = _call_do_candidato(db, escolhido)
    if call is None:
        return (
            "Achei essa call na busca e ela sumiu do banco na hora de abrir a ficha. "
            "Não executei nada."
        ), None
    return _abrir_ficha(db, call, escolhido.nome_lead, intencao), None


def _call_ja_iniciada(
    busca: resolver.Busca, rotulo: str,
) -> tuple[resolver.Candidato | None, str | None]:
    """A UNICA call ja iniciada da busca, ou (None, frase de recusa).

    Mora num lugar so porque e REGRA DE PRODUTO, nao detalhe de um caminho:
    marcar no show de uma call que ainda nao aconteceu dispara 6 cobrancas pra
    quem nem foi chamado. Vale igual pra quem chegou por palavra chave
    (`_tentar_acao`) e pra quem chegou pela IA (`_acao_da_ia`): duas copias
    disso divergiriam, e a que divergir manda mensagem errada pro lead.

    Chamar so com busca NAO vazia (o caller decide o que fazer com o zero: o
    passo 1 guarda o aviso pro fim, o caminho da IA responde na hora).
    """
    agora = datetime.now(timezone.utc)
    ja_comecaram = [c for c in busca.candidatos if c.data_hora <= agora]
    if not ja_comecaram:
        proxima = busca.candidatos[0]
        return None, (
            f"A call de {proxima.nome_lead} é {proxima.quando}, ainda não começou. "
            f"Não marco {rotulo} uma call que não aconteceu."
        )
    if len(ja_comecaram) > 1:
        return None, resolver.texto_desambiguacao(
            resolver.Busca(termo=busca.termo, candidatos=ja_comecaram)
        )
    return ja_comecaram[0], None


def _ler_sinal(norm: str) -> tuple[str, str] | None:
    """Acha o sinal de presenca e devolve (intencao, termo com o nome)."""
    tokens = norm.replace("no show", "noshow").split(" ")
    for i, token in enumerate(tokens):
        intencao = SINAIS.get(token)
        if intencao is None:
            continue
        negado = i > 0 and tokens[i - 1] in NEGACOES
        if negado:
            intencao = FUROU
            resto = tokens[: i - 1] + tokens[i + 1:]
        else:
            resto = tokens[:i] + tokens[i + 1:]
        termo = resolver.limpar_termo(
            " ".join(p for p in resto if p not in PALAVRAS_NEUTRAS)
        )
        return intencao, termo
    return None


def _termo_e_so_nome(nome_lead: str, termo: str) -> bool:
    """True quando TODA palavra do termo faz parte do nome do lead.

    A trava contra transformar pergunta em ordem. Mesmo criterio de casamento do
    resolver (prefixo de palavra), aplicado palavra a palavra em vez de na
    frase inteira: la basta UMA palavra casar, e e isso que deixa "juliana
    grupo" achar a Juliana.
    """
    alvo = resolver.normalizar(nome_lead).split(" ")
    for palavra in termo.split(" "):
        if not palavra:
            continue
        if not any(p.startswith(palavra) or palavra.startswith(p) for p in alvo if p):
            return False
    return True


def _abrir_ficha(db: Session, call: Call, nome_lead: str, intencao: str) -> str:
    """Abre a FICHA do verbo. Nada executa aqui: quem executa e o `confirmo`."""
    verbo = VERBO_MARCAR_REALIZADA if intencao == VEIO else VERBO_MARCAR_NO_SHOW
    rotulo = "call realizada" if intencao == VEIO else "não compareceu"

    if verbo not in portao.REGISTRY:
        logger.error(
            "operador.porteiro.verbo_ausente verbo=%s registrados=%s",
            verbo, sorted(portao.REGISTRY),
        )
        return (
            f"Anotei o que você disse sobre {nome_lead}, mas a ação de marcar {rotulo} "
            "não está disponível por aqui agora. Marque na tela."
        )

    motivo = _motivo_para_nao(db, call, verbo)
    if motivo:
        return f"Não abri ficha nenhuma e não executei nada: {motivo}."

    viva = _ficha_viva(db, verbo, str(call.id))
    if viva is not None:
        # Ficha repetida nao vira ficha nova: duas fichas vivas pro mesmo alvo
        # transformariam o `confirmo` em loteria.
        return viva.ficha_texto

    try:
        ficha = portao.abrir_acao(
            db, verbo,
            payload={
                "call_id": str(call.id),
                "nome_lead": nome_lead,
                "estado_call": call.estado,
                "origem": "porteiro_comando_por_nome",
            },
            alvo_id=str(call.id),
        )
    except Exception as e:
        logger.exception("operador.porteiro.abrir_ficha_erro call=%s erro=%s", call.id, e)
        # Quando o portao SOUBE dizer por que recusou (teto de fichas cheio,
        # ficha oposta viva), a frase dele ensina como se desbloquear
        # (`cancela`). A frase muda de antes deixava ele preso as 08h55, na
        # janela entre a pergunta de veredito e os degraus da regua: "fabiana
        # veio" parava de funcionar sem motivo visivel. Erro de banco ou verbo
        # sumido continua caindo na frase de sempre.
        return portao.texto_da_recusa(
            e,
            "Não consegui abrir a ficha agora, e não executei nada. "
            "Se for urgente, marque na tela.",
        )

    logger.info(
        "operador.porteiro.ficha_aberta verbo=%s codigo=%s call=%s",
        verbo, ficha.codigo, call.id,
    )
    return ficha.texto


def _motivo_para_nao(db: Session, call: Call, verbo: str) -> str | None:
    """Pergunta pro modulo de acoes se a ficha ja nasceria condenada.

    A regra de negocio nao mora aqui: quem responde e a MESMA funcao que a
    revalidacao do `confirmo` chama. Modulo ausente devolve None de proposito:
    sem ele o portao ainda revalida na hora de executar.
    """
    modulo = _acoes()
    if modulo is None:
        return None
    nome_fn = (
        "motivo_para_nao_marcar_realizada" if verbo == VERBO_MARCAR_REALIZADA
        else "motivo_para_nao_marcar_no_show"
    )
    fn = getattr(modulo, nome_fn, None)
    if fn is None:
        return None
    try:
        return fn(db, call)
    except Exception as e:
        logger.exception("operador.porteiro.motivo_erro call=%s erro=%s", call.id, e)
        return None


def _ficha_viva(db: Session, verbo: str, alvo_id: str) -> AcaoPendente | None:
    """Ficha pendente do mesmo verbo pro mesmo alvo, se existir."""
    try:
        for acao in portao.listar_pendentes(db):
            if acao.verbo == verbo and (acao.alvo_id or "") == alvo_id:
                return acao
    except Exception as e:
        logger.exception("operador.porteiro.ficha_viva_erro erro=%s", e)
    return None


# ---------------------------------------------------------------------------
# 2. Consulta por palavra chave
# ---------------------------------------------------------------------------


def _tem(padded: str, pedaco: str) -> bool:
    """Pedaco curto casa como palavra inteira; o resto casa como raiz.

    "pq" so vale como palavra (senao casaria dentro de qualquer coisa), enquanto
    "remarc" precisa casar no meio pra pegar remarcação, remarcar e remarcado.
    """
    if len(pedaco) <= 2 and " " not in pedaco:
        return f" {pedaco} " in padded
    return pedaco in padded


def _classificar(norm: str) -> str | None:
    """Nome da consulta que responde essa pergunta, ou None."""
    padded = f" {norm} "
    for nome, conjuntos in REGRAS_CONSULTA:
        for conjunto in conjuntos:
            if all(_tem(padded, pedaco) for pedaco in conjunto):
                if nome not in consultas.CONSULTAS:
                    # Consulta renomeada e regra esquecida pra tras: nao pode
                    # virar "nao entendi" calado.
                    logger.error("operador.porteiro.consulta_inexistente nome=%s", nome)
                    return None
                return nome
    return None


def _responder_consulta(
    db: Session,
    nome: str,
    texto: str,
    *,
    lead_termo: str | None = None,
    lead_call_id: str | None = None,
    periodo_rotulo: str | None = None,
    termo_consulta: str | None = None,
    orcamento_s: float = 0.0,
) -> str:
    """Consulta le o banco, redator escreve. O dado nunca volta pro porteiro.

    E o UNICO ponto que grava a memoria curta. Um ponto so, em vez de doze
    `lembrar` espalhados pelos returns, e o que garante que a memoria sempre
    reflete a ultima resposta que saiu de verdade.

    `texto` e sempre o que o GESTOR digitou (o de agora ou o termo dele que
    estava guardado): e ele que vira o rotulo "PERGUNTA DO GESTOR" no prompt do
    redator. `lead_call_id` e o unico campo vindo do banco, e ele so entra na
    memoria como telemetria de log. Nome de lead do banco NAO entra nem na
    memoria nem no prompt do porteiro.

    `termo_consulta` (2026-08-11) separa duas coisas que antes eram a mesma
    string: a PERGUNTA (que vai pro redator) e o TERMO DE BUSCA que a consulta
    usa pra achar o lead. O caminho da IA precisa disso porque ele ja sabe qual
    pedaco da frase nomeia o lead ("fabiana" dentro de "e a call da fabiana ta
    de pe?"), e passar a frase inteira faria a consulta procurar de novo, pior.
    Vazio = comportamento identico ao de antes (a frase inteira).

    `orcamento_s` e quanto do orcamento da mensagem o INTERPRETE ja gastou. O
    redator e o SEGUNDO cerebro na mesma mensagem; se o primeiro demorou demais,
    a resposta sai formatada por codigo em vez de pendurar o gestor olhando pro
    celular. Zero = sem limite (todos os caminhos antigos).

    (O `contexto=` do `redigir` la embaixo e outra coisa: e o rotulo de log do
    redator, sem relacao com o modulo `contexto`.)
    """
    dados = consultas.executar(db, nome, termo_consulta if termo_consulta else texto)
    logger.info(
        "operador.porteiro.consulta nome=%s erro=%s call=%s periodo=%s",
        nome, bool(dados.get("erro")) if isinstance(dados, dict) else "?",
        lead_call_id or "-", periodo_rotulo or "-",
    )
    contexto.lembrar(
        intencao=nome,
        lead_termo=lead_termo,
        lead_call_id=lead_call_id,
        periodo_rotulo=periodo_rotulo,
    )
    sem_ia = _estourou_orcamento(orcamento_s)
    if sem_ia and isinstance(dados, dict) and not dados.get("erro"):
        # `_fallback` e privado de proposito (e a saida feia do redator), e por
        # isso o acesso e defensivo: se ele sumir num refactor, o pior que
        # acontece e a resposta voltar a passar pela IA, que era o de antes.
        formatar = getattr(redator, "_fallback", None)
        if callable(formatar):
            try:
                logger.warning(
                    "operador.porteiro.sem_orcamento_redator nome=%s gasto=%.1fs",
                    nome, orcamento_s,
                )
                return formatar(dados)
            except Exception as e:
                logger.exception("operador.porteiro.fallback_redator_erro erro=%s", e)
    return redator.redigir(dados, texto, contexto=f"porteiro:{nome}")


# ---------------------------------------------------------------------------
# 1b. O INTERPRETE (2026-08-11, nasceu como 0f): linguagem natural vira intencao
# ---------------------------------------------------------------------------
#
# Regra que manda nesta secao inteira: a IA NAO EXECUTA. Ela devolve um NOME
# ja validado contra os registries reais, e o codigo daqui decide o que fazer
# com ele. Consulta responde; ACAO SO ABRE FICHA, e a ficha continua exigindo
# `confirmo CODIGO` comparado literalmente, com revalidacao do mundo na hora de
# executar. Qualquer erro deste bloco devolve None e o texto segue pela rede de
# palavra chave: o operador nunca fica mudo por causa da IA.


def _ia_no_ar() -> bool:
    """False quando o interprete nao existe ou falhou nos ultimos minutos."""
    if interprete is None:
        return False
    try:
        return not interprete.houve_falha_recente()
    except Exception as e:  # telemetria nunca derruba resposta
        logger.warning("operador.porteiro.ia_estado_erro erro=%s", e)
        return False


def _estourou_orcamento(gasto_s: float) -> bool:
    """O interprete ja gastou o tempo que a mensagem inteira tinha?

    So faz sentido no caminho da IA (nos outros o gasto e zero e isto e sempre
    False). Serve pra nao pendurar o gestor em DOIS cerebros lentos na mesma
    mensagem: se o primeiro demorou, o segundo (o redator) e pulado e a resposta
    sai formatada por codigo.
    """
    if not gasto_s or interprete is None:
        return False
    try:
        return not interprete.sobrou_orcamento(gasto_s)
    except Exception as e:
        logger.warning("operador.porteiro.orcamento_erro erro=%s", e)
        return False


def _tentar_interprete(db: Session, texto: str, norm: str) -> tuple[str | None, bool]:
    """(resposta pronta, o texto tem cara de colado do lead). NUNCA levanta.

    None na primeira posicao significa sempre a mesma coisa pro `_atender`:
    siga pelas regras de palavra chave, exatamente como antes desta feature
    existir. E o que mantem o operador de pe quando a Anthropic cai.

    O segundo campo so viaja ate o passo 5, pra que a frase final seja honesta
    ("isso parece mensagem de outra pessoa") em vez de generica.
    """
    if interprete is None:
        return None, False

    try:
        # ── Portao 1: texto colado de lead nao vira ordem. ───────────────────
        # Custo zero e sem rede. Quando ele bate, a IA NAO e chamada e o texto
        # segue pelas regras antigas (que e o comportamento de ontem, e o unico
        # que nao regride nada). O que muda e o fim da linha: se ninguem
        # entender, a resposta diz que aquilo parece mensagem de terceiro.
        #
        # Este NAO e mais o unico lugar que roda o pre-filtro (11/08/2026): o
        # passo 0y roda ele no topo do `_atender`, porque quem executa sem ficha
        # e o bloco 0 e ele acontece antes daqui.
        #
        # Os dois passos usam o MESMO helper de proposito. Ate 11/08/2026 este
        # aqui conferia o texto CRU e o 0y conferia o miolo, e a diferenca entre
        # os dois nao era seguranca a mais: era so o prefixo oficial de horarios
        # ("horarios da fabiana:") batendo na regra do nome-dois-pontos. Com a
        # regua fechada, a frase que o servidor ENSINOU virava "isso parece
        # colagem" no passo 5. Uma regra, um lugar.
        if _parece_colado_de_lead(texto):
            logger.info("operador.porteiro.ia_pulada motivo=pre_filtro")
            return None, True

        # ── Portao 2: nome solto respondendo o "De quem?" do passo 3c. ───────
        # O passo 4 sabe QUAL intencao esta pendurada e consome a pendencia; a
        # IA nao recebe esse campo (de proposito) e responderia outra pergunta,
        # deixando a pendencia viva. Deterministico ganha, e de graca.
        ctx = contexto.ler()
        if ctx is not None and ctx.intencao_pendente and _parece_so_nome(texto):
            logger.info("operador.porteiro.ia_pulada motivo=pendencia_aberta")
            return None, False

        # ── Portao 3: ordem que o sistema ainda NAO faz. ─────────────────────
        # "pausa os envios do marcos" precisa ouvir "isso eu ainda nao faco"
        # (passo 2). Sem este portao, a IA poderia devolver `envios_de_hoje` e
        # ele receberia um relatorio com cara de resposta certa no lugar da
        # verdade. Ordem se reconhece pelo verbo na frente, mesma regra de
        # INICIOS_ACAO_AINDA_NAO.
        if norm.startswith(INICIOS_ACAO_AINDA_NAO):
            logger.info("operador.porteiro.ia_pulada motivo=acao_fase_2")
            return None, False

        intencao = interprete.interpretar(db, texto)
    except Exception as e:
        logger.exception("operador.porteiro.interprete_erro erro=%s", e)
        return None, False

    if intencao is None:
        logger.info("operador.porteiro.ia_sem_intencao ia_no_ar=%s", _ia_no_ar())
        return None, False

    try:
        # `resposta_pronta` primeiro, SEMPRE: e o codigo que ja escreveu o que
        # dizer (ficha aberta esperando confirmo, acao ambigua, falta dia e
        # hora). Olhar `tipo` antes disso executaria o que o interprete acabou
        # de recusar.
        if intencao.resposta_pronta:
            logger.info(
                "operador.porteiro.ia_esclarecimento motivo=%s", intencao.parafrase or "?",
            )
            return intencao.resposta_pronta, False
        if intencao.tipo == "consulta":
            return _consulta_da_ia(db, intencao, texto), False
        if intencao.tipo == "acao":
            # `norm` viaja junto porque a terceira trava do passo 1 le a FRASE
            # inteira, nao o campo `lead` que o modelo extraiu (ver
            # `_marcar_da_ia`).
            return _acao_da_ia(db, intencao, norm), False
        logger.error("operador.porteiro.ia_tipo_desconhecido tipo=%r", intencao.tipo)
        return None, False
    except Exception as e:
        # Falhar aqui NAO pode virar a frase generica de erro do `atender`: a
        # rede de palavra chave ainda nao teve a vez dela.
        logger.exception("operador.porteiro.ia_execucao_erro erro=%s", e)
        return None, False


def _lead_da_ia(
    db: Session, intencao: Any, *, incluir_passadas: bool = True,
) -> tuple[resolver.Busca | None, str, str]:
    """(busca, termo que ELE digitou, termo que resolveu). Nunca levanta.

    Dois termos porque eles tem donos diferentes:

      · `intencao.lead` e copia literal do texto DELE (o interprete reprova
        qualquer palavra que ele nao tenha digitado). E o unico que pode entrar
        na memoria curta e no rotulo "PERGUNTA DO GESTOR" do redator.
      · `intencao.lead_do_catalogo` e um primeiro nome da lista fechada que o
        SERVIDOR mandou no prompt, e existe pra um caso so: consertar a
        digitacao dele ("fabianna" nao casa com "Fabiana" no resolver, que nao
        usa distancia de edicao de proposito). Ele so entra como CHAVE DE
        BUSCA, e so depois de o termo dele nao achar nada.
    """
    termo = (intencao.lead or "").strip()
    busca = (
        resolver.resolver_call(db, termo, incluir_passadas=incluir_passadas)
        if termo else None
    )
    if busca is not None and not busca.vazio:
        return busca, termo, termo

    do_catalogo = (getattr(intencao, "lead_do_catalogo", None) or "").strip()
    if do_catalogo:
        tentativa = resolver.resolver_call(db, do_catalogo, incluir_passadas=incluir_passadas)
        if not tentativa.vazio:
            logger.info("operador.porteiro.ia_lead_por_catalogo termo_dele=%r", termo[:40])
            return tentativa, termo, do_catalogo
    return busca, termo, termo


def _consulta_da_ia(db: Session, intencao: Any, texto: str) -> str | None:
    """Consulta entendida pela IA. Leitura pura: nada aqui muda o mundo."""
    nome = intencao.intencao
    consulta = consultas.CONSULTAS.get(nome)
    if consulta is None:
        # O interprete valida contra o registry antes de devolver, entao chegar
        # aqui e sinal de deploy pela metade. Grita e cai na rede.
        logger.error("operador.porteiro.ia_consulta_inexistente nome=%s", nome)
        return None

    p = _periodo_do_texto(texto)
    rotulo = (getattr(p, "rotulo", None) or None) if p is not None else None

    termo_consulta: str | None = None
    lead_termo: str | None = None
    lead_call_id: str | None = None

    if consulta.precisa_alvo:
        busca, termo_dele, termo_busca = _lead_da_ia(db, intencao)
        if not termo_busca:
            # Rede de dentro da rede: o modelo entendeu a pergunta e esqueceu de
            # copiar o nome, mas o nome pode estar na frase. So aproveita quando
            # resolve pra UMA call; com 0 ou N, perguntar "De quem?" continua
            # sendo a resposta mais honesta (e a mais curta).
            alvo = _termo_alvo(texto)
            if alvo:
                tentativa = resolver.resolver_call(db, alvo, incluir_passadas=True)
                if tentativa.unico:
                    logger.info("operador.porteiro.ia_alvo_por_codigo intencao=%s", nome)
                    busca, termo_dele, termo_busca = tentativa, alvo, alvo
        if not termo_busca:
            # Ele nao disse de quem, e nem a memoria curta tinha alvo (o
            # interprete ja tenta o termo guardado antes de devolver). Mesmo
            # caminho do passo 3c: guarda a pendencia e pergunta "De quem?",
            # pra que o proximo nome solto caia certo no passo 4.
            contexto.guardar_pendencia(
                contexto.CHAVE_UNICA, nome, periodo_rotulo=rotulo,
            )
            logger.info("operador.porteiro.ia_pendencia_gravada intencao=%s", nome)
            return _pergunta_de_quem(nome)
        if busca is None:
            busca = resolver.Busca(termo=termo_busca, candidatos=[])
        if busca.vazio or busca.ambiguo:
            # Regra 0/1/N do resolver: com 0 ou N ele NAO escolhe. Chutar aqui
            # e responder a ficha do lead errado com cara de certeza.
            return resolver.texto_desambiguacao(busca)
        termo_consulta = termo_busca
        lead_termo = termo_dele or None
        lead_call_id = busca.escolhido.call_id
    elif nome == "agenda_do_periodo" and p is None and intencao.periodo:
        # O modelo entendeu que ele falou de OUTRO dia, mas o parser nao leu a
        # frase inteira. Tenta o trecho de tempo que ELE digitou (o interprete
        # ja conferiu palavra por palavra que aquilo esta no texto dele). Sem
        # isto, a consulta responderia "nao entendi de que dia voce esta
        # falando" com o dia escrito na frase.
        termo_consulta = intencao.periodo

    logger.info(
        "operador.porteiro.ia_consulta nome=%s confianca=%s alvo=%s",
        nome, intencao.confianca, lead_call_id or "-",
    )
    return _responder_consulta(
        db, nome, texto,
        lead_termo=lead_termo,
        lead_call_id=lead_call_id,
        periodo_rotulo=rotulo,
        termo_consulta=termo_consulta,
        orcamento_s=intencao.gasto_s,
    )


def _acao_da_ia(db: Session, intencao: Any, norm: str) -> str | None:
    """Acao entendida pela IA. SEMPRE ficha, sem excecao e sem atalho.

    Este e o roteador: cada verbo tem um caminho escrito a mao, e verbo sem
    caminho devolve None de proposito (fail closed). Improvisar uma ficha com
    payload adivinhado seria pior do que nao entender, porque ficha errada com
    cara de certa e o que faz ele parar de ler antes de confirmar.
    """
    nome = intencao.intencao
    if nome not in portao.REGISTRY:
        # O interprete ja confere isto; repetido aqui porque entre a validacao
        # dele e esta linha existe um deploy possivel.
        logger.error("operador.porteiro.ia_verbo_ausente verbo=%s", nome)
        return None

    if nome in (VERBO_MARCAR_REALIZADA, VERBO_MARCAR_NO_SHOW):
        return _marcar_da_ia(db, intencao, nome, norm)
    if nome == VERBO_REMARCAR_CALL:
        return _remarcar_da_ia(db, intencao)

    # Chega aqui no dia em que um verbo novo for registrado no portao e entrar
    # sozinho no enum do interprete (por exemplo os tres da regua de resgate).
    # Ate ele ganhar caminho proprio aqui, quem atende esses textos e a rede
    # deterministica do bloco 0, que ja faz a coisa certa.
    logger.error("operador.porteiro.ia_acao_sem_caminho verbo=%s", nome)
    return None


def _marcar_da_ia(db: Session, intencao: Any, verbo: str, norm: str) -> str | None:
    """`marcar_realizada` / `marcar_no_show` vindos da IA: abre a MESMA ficha.

    Passa pelas TRES travas do passo 1, porque elas sao regra de produto e nao
    detalhe do caminho: o resolver decide 0/1/N, `_call_ja_iniciada` recusa call
    que ainda nao aconteceu e `_termo_e_so_nome` separa pergunta de ordem.

    A terceira era a que faltava, e ate 11/08/2026 esta docstring dizia que ela
    nao se aplicava aqui, apostando que o `_parece_pergunta` do INTERPRETE
    cobriria. Nao cobre: ele so dispara com "?" ou palavra interrogativa, e "a
    juliana entrou no grupo" nao tem nenhum dos dois. Resultado medido: a MESMA
    frase que o passo 1 recusa por `termo_alem_do_nome` abria ficha por aqui, e
    frase afirmativa de status ("me confirma que o marcos furou", "acho que a
    carol nao apareceu") ia junto.

    A trava nao pode ser aplicada em `intencao.lead`: o modelo extrai so o nome
    ("juliana"), entao ali ela passaria sempre e viraria teatro. Quem carrega a
    prova e a FRASE, e por isso `norm` chega ate aqui: `_ler_sinal` monta o
    mesmo termo que o passo 1 montaria ("juliana grupo") e a trava julga esse.

    Frase SEM sinal de presenca nenhum ("marca a call da fabiana como
    realizada", que so a IA entende) segue em frente: nao ha termo do passo 1
    pra julgar, e recusar por falta de prova mataria justamente o que a IA veio
    resolver.

    Trava acionada devolve None, exatamente como `_tentar_acao` faz na mesma
    situacao (e nao um texto proprio): duas copias da mesma decisao acabariam
    divergindo, e a rede de palavra chave ja da a resposta certa pra esse tipo
    de frase, que e a ficha de LEITURA do lead ("a juliana entrou no grupo"
    responde a call da Juliana, no passo 4b). Pergunta merece resposta, nao
    ficha.

    CUSTO ACEITO, pra ninguem "consertar" isso sem saber o que perde: ordem de
    verdade com palavra sobrando junto do sinal para tambem ("poe a call da
    fabiana como nao realizada" sobra "poe"). Ele nao fica sem resposta (recebe
    a ficha de leitura da call, e "fabiana veio" resolve na linha seguinte), e o
    lado errado desse erro custa 6 cobrancas no WhatsApp de quem compareceu.
    Afrouxar a trava tirando as PALAVRAS_DE_PERGUNTA do termo NAO e saida:
    "grupo" mora nessa lista, e "a juliana entrou no grupo" voltaria a abrir
    ficha, que e exatamente o buraco que esta trava fechou.
    """
    sinal = VEIO if verbo == VERBO_MARCAR_REALIZADA else FUROU
    rotulo = "como realizada" if sinal == VEIO else "como não compareceu"

    busca, _termo_dele, termo_busca = _lead_da_ia(db, intencao)
    if not termo_busca:
        return (
            f"Entendi que você quer marcar uma call {rotulo}, mas não sei de quem.\n"
            'Me diga com o nome junto: "fulano veio" ou "fulano furou".'
        )
    if busca is None or busca.vazio:
        return resolver.texto_desambiguacao(
            busca if busca is not None else resolver.Busca(termo=termo_busca, candidatos=[])
        )

    escolhido, recusa = _call_ja_iniciada(busca, rotulo)
    if escolhido is None:
        return recusa

    # A terceira trava do passo 1, aplicada sobre a frase inteira (ver docstring).
    lido = _ler_sinal(norm)
    if lido is not None:
        _intencao_lida, termo_da_frase = lido
        if termo_da_frase and not _termo_e_so_nome(escolhido.nome_lead, termo_da_frase):
            logger.info(
                "operador.porteiro.ia_marcar_descartado motivo=termo_alem_do_nome verbo=%s",
                verbo,
            )
            return None

    call = _call_do_candidato(db, escolhido)
    if call is None:
        return (
            "Achei essa call na busca e ela sumiu do banco na hora de abrir a ficha. "
            "Não executei nada."
        )
    logger.info("operador.porteiro.ia_acao verbo=%s call=%s", verbo, call.id)
    return _abrir_ficha(db, call, escolhido.nome_lead, sinal)


def _remarcar_da_ia(db: Session, intencao: Any) -> str | None:
    """`remarcar_call` vindo da IA: mesma ficha do passo 0d, mesma previa.

    A data ja chegou conferida em dobro: o interprete so aceita ISO com fuso de
    Brasilia, no futuro, em horario de gente, E cruzada com o parser
    deterministico daqui (`_parsear_data_hora`) sempre que ele consegue ler a
    frase. Divergiu, a intencao nem chega neste ponto.
    """
    busca, _termo_dele, termo_busca = _lead_da_ia(db, intencao)
    if not termo_busca:
        return (
            "Entendi que você quer remarcar uma call, mas não sei de quem.\n"
            'Me diga tipo: "remarca a fulana pra sexta 10h".'
        )
    if busca is None:
        busca = resolver.Busca(termo=termo_busca, candidatos=[])
    if busca.vazio or busca.ambiguo:
        return resolver.texto_desambiguacao(busca)
    escolhido = busca.escolhido

    data_nova = intencao.data_hora
    if data_nova is None:
        # Cinto e suspensorio: o interprete ja devolve `resposta_pronta` quando
        # a data nao passa. Se um dia esse caminho mudar, aqui NAO abre ficha.
        primeiro_nome = escolhido.nome_lead.strip().split(" ")[0]
        return (
            f"Entendi que você quer remarcar a call de {escolhido.nome_lead}, mas "
            f"preciso do dia e hora. Me diga tipo: remarca a {primeiro_nome} pra "
            "sexta 10h, ou 12/08 15h."
        )

    call = _call_do_candidato(db, escolhido)
    if call is None:
        return (
            "Achei essa call na busca e ela sumiu do banco na hora de abrir a ficha. "
            "Não executei nada."
        )
    logger.info("operador.porteiro.ia_acao verbo=%s call=%s", VERBO_REMARCAR_CALL, call.id)
    return _ficha_remarcar(db, call, escolhido.nome_lead, data_nova)


# ---------------------------------------------------------------------------
# Ajuda e "nao entendi" (2026-08-11): o cardapio deixou de ser resposta padrao
# ---------------------------------------------------------------------------


def _texto_ajuda() -> str:
    """O cardapio de capacidades, SO quando ele pede (passo 0z).

    Montado do registry de `consultas`, nunca escrito a mao: lista a mao
    envelhece na primeira consulta nova e passa a mentir sobre o sistema. Zero
    IA: e a pergunta que mais precisa ser respondida mesmo com a API fora.
    """
    linhas = [f"· {descricao}" for _, descricao in consultas.catalogo() if descricao]
    acoes = (
        "E eu faço, sempre com ficha e código pra você confirmar: marcar call "
        "realizada, marcar não compareceu e remarcar call (data e hora)."
    )
    exemplo = (
        'Pode falar do seu jeito, tipo: "oq eu tenho hj", "a fabiana furou", '
        '"remarca a carol pra sexta 10h".'
    )
    if not linhas:
        # Registry vazio e deploy quebrado, nao "sistema sem capacidade": nao
        # dava pra prometer consulta nenhuma sem mentir.
        logger.error("operador.porteiro.catalogo_vazio")
        return f"{acoes}\n{exemplo}"
    return "Por aqui eu sei dizer:\n" + "\n".join(linhas) + f"\n{acoes}\n{exemplo}"


def _texto_nao_entendi(aviso: str | None = None, *, parece_colado: bool = False) -> str:
    """A resposta de quando nem a IA nem as regras entenderam (passo 5).

    Tres camadas, da mais informativa pra menos:
      1. texto com carimbo de colagem: diz o que o codigo viu (o FORMATO), sem
         acusar ninguem de colar fala de terceiro, porque o filtro nao sabe a
         origem de uma frase e errar acusando e o pior desfecho possivel;
      2. `aviso` do passo 1 ("nao achei call de X"): fala do caso dele;
      3. a frase curta padrao, com exemplos e o convite pra pedir "ajuda".

    E, colada no fim, a nota de degradacao QUANDO a IA falhou nos ultimos
    minutos. Falha silenciosa e proibida no projeto: sem essa linha ele acha
    que o sistema ficou burro, e e assim que se perde a confianca no canal.
    """
    if parece_colado and interprete is not None:
        base = getattr(interprete, "TEXTO_PARECE_COLAGEM", "") or TEXTO_NAO_ENTENDI
    else:
        base = (aviso or "").strip() or TEXTO_NAO_ENTENDI

    nota = ""
    if interprete is not None:
        try:
            nota = interprete.nota_de_degradacao() or ""
        except Exception as e:
            logger.warning("operador.porteiro.nota_degradacao_erro erro=%s", e)
    return f"{base}\n{nota}" if nota else base


# ---------------------------------------------------------------------------
# 3a-3c. Periodo, alvo e "De quem?" (2026-08-08)
# ---------------------------------------------------------------------------


def _periodo_do_texto(texto: str) -> Any:
    """`periodo.interpretar` com cinto e suspensorio. None = sem periodo.

    O parser e funcao pura de outro arquivo do mesmo lote: se ele faltar ou
    levantar, a resposta que existia antes dele continua saindo.
    """
    if periodo is None:
        return None
    try:
        return periodo.interpretar(texto)
    except Exception as e:
        logger.exception("operador.porteiro.periodo_erro erro=%s", e)
        return None


def _periodo_e_hoje(p: Any) -> bool:
    """True = `agenda_de_hoje` ja responde esse periodo (nao precisa trocar).

    Na duvida devolve True: manter a consulta de hoje e o comportamento de
    ontem, e comportamento de ontem nunca e regressao.
    """
    try:
        return bool(periodo.e_hoje(p))
    except Exception as e:
        logger.exception("operador.porteiro.periodo_e_hoje_erro erro=%s", e)
        return True


def _periodo_e_semana_corrente(p: Any) -> bool:
    """True = `agenda_da_semana` ja responde. Mesma regra conservadora acima."""
    try:
        return bool(periodo.e_semana_corrente(p))
    except Exception as e:
        logger.exception("operador.porteiro.periodo_e_semana_erro erro=%s", e)
        return True


def _termo_alvo(texto: str, expressao: str = "") -> str:
    """O que sobrou da frase e PODE ser nome de lead. Vazio = ele nao disse quem.

    Tira, nesta ordem: o pedaco de texto que o parser de periodo consumiu
    ("amanha", "12/08"), o vocabulario de pergunta, as palavras neutras, os
    tokens com digito (hora e data que sobraram) e, por fim, as palavras de
    cola do resolver ("a call da").
    """
    fora = set(resolver.normalizar(expressao).split(" ")) if expressao else set()
    sobras = [
        t for t in resolver.normalizar(texto).split(" ")
        if t
        and t not in fora
        and t not in PALAVRAS_DE_PERGUNTA
        and t not in PALAVRAS_NEUTRAS
        and not any(c.isdigit() for c in t)
    ]
    return resolver.limpar_termo(" ".join(sobras))


def _parece_so_nome(texto: str) -> bool:
    """A mensagem inteira e so um nome de gente ("carol", "ana carolina")?

    Criterio deliberadamente apertado: 1 a 3 palavras, cada uma com 2+ letras,
    nenhum digito, nada de vocabulario de pergunta e no maximo 40 caracteres
    crus. Frase que passa disso pode ser pergunta, e responder a ficha de
    alguem no lugar de uma pergunta e pior do que dizer que nao entendeu.
    """
    cru = (texto or "").strip()
    if not cru or len(cru) > 40:
        return False
    tokens = [t for t in resolver.limpar_termo(cru).split(" ") if t]
    if not 1 <= len(tokens) <= 3:
        return False
    for t in tokens:
        if len(t) < 2 or not t.isalpha():
            return False
        if t in PALAVRAS_DE_PERGUNTA or t in PALAVRAS_NEUTRAS:
            return False
    return True


def _pergunta_de_quem(nome_consulta: str) -> str:
    """A frase do "De quem?" dessa intencao. Consulta sem frase mapeada GRITA."""
    frase = PERGUNTA_DE_QUEM.get(nome_consulta)
    if frase:
        return frase
    logger.error(
        "operador.porteiro.pergunta_de_quem_ausente intencao=%s", nome_consulta,
    )
    return PERGUNTA_DE_QUEM_PADRAO


def _codigo_sem_confirmo(db: Session, texto: str) -> str | None:
    """Ele digitou so o codigo da ficha ("KJTP") e esqueceu o `confirmo`.

    Colisao com nome de gente nao existe na pratica: `portao.ALFABETO_CODIGO`
    so tem consoante, entao todo codigo e 4 letras SEM vogal. Mesmo assim a
    guarda e explicita, e so entra aqui quando existe ficha VIVA com aquele
    codigo. Nao executa, nao abre ficha, nao consome pendencia, nao mexe na
    memoria: `confirmo` continua sendo a unica porta de execucao.
    """
    cru = (texto or "").strip()
    if len(cru) != 4 or not cru.isalpha() or not cru.isascii():
        return None
    alvo = cru.upper()
    try:
        pendentes = list(portao.listar_pendentes(db))
    except Exception as e:
        logger.exception("operador.porteiro.pendentes_erro erro=%s", e)
        return None
    for acao in pendentes:
        if (acao.codigo or "").upper() == alvo:
            logger.info("operador.porteiro.codigo_sem_confirmo codigo=%s", alvo)
            return (
                f"Esse é o código da ficha {alvo}, mas código sozinho não executa nada.\n"
                f"Pra executar, responda: confirmo {alvo}"
            )
    return None


# O import e o que liga o porteiro: sem esta linha rodando no boot, o core cai
# em "Ainda nao sei responder isso por aqui" pra qualquer texto livre.
core.registrar_gancho_ia(atender)
