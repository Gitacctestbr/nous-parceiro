"""OPERADOR: o chip B deixa de so cutucar e passa a conversar e executar.

Modulo NOVO e ISOLADO de proposito (06/08/2026). O unico ponto onde ele toca
codigo que ja rodava em producao e uma bifurcacao de 10 linhas no
`webhook_processor._processar_messages_upsert`. Se o operador inteiro sumir,
o pipeline de lead continua identico.

Fonte da verdade do comportamento: docs/AGENTE-CHIP-B-catalogo.md.

Mapa dos arquivos
─────────────────
    core.py      entrada. Travas de identidade, grupo, encaminhada, midia,
                 idempotencia, kill switch, e o roteamento SEM IA.
    portao.py    a ficha: `confirmo CODIGO` de 4 letras, validade, revalidacao
                 do mundo, `cancela`, `trancar nous`. Contrato `Verbo` aqui.
    resolver.py  "a call da carol" vira UMA call (ou N, e pede desambiguacao).
    saida.py     a unica porta de saida: `responder()` e `citar()`.
    acoes.py     os verbos que o `confirmo` executa (marcar realizada, marcar
                 no show, aprovar resposta pro lead).
    porteiro.py  o CEREBRO PORTEIRO: le SO o texto do gestor e decide verbo ou
                 consulta. E quem responde tudo que nao e comando fixo.
    consultas.py leitura: pergunta vira DICT (nunca texto pronto).
    redator.py   o CEREBRO REDATOR: dict + pergunta viram a frase do WhatsApp.
    iniciativas.py  as 3 vezes em que o operador fala primeiro.
    ../../models/acao_pendente.py   tabelas `acao_pendente` e `operador_canal`
                                    (migration 027).

Como um agente novo pluga uma capacidade
────────────────────────────────────────
1. ACAO (muda o mundo): implemente as 3 funcoes do contrato `Verbo`
   (ver docstring de portao.py) e chame `portao.registrar_verbo(...)` no
   import do seu modulo. Pra abrir a ficha:

       from app.services.operador import portao, saida
       ficha = portao.abrir_acao(db, "marcar_no_show",
                                 payload={"call_id": ..., "nome_lead": "Fabiana"},
                                 alvo_id=str(call.id))
       saida.responder(ficha.texto, contexto="ficha_no_show")

   O `confirmo` chega sozinho pelo core: voce nao trata mensagem.

2. RESPOSTA A PERGUNTA CURTA (`1`/`2` da pergunta pos call):
   `core.registrar_gancho_pergunta_aberta(fn)`, com
   `fn(db, resposta, texto_bruto) -> str | None`. Devolver None significa
   "nao tinha pergunta minha aberta" e deixa a mensagem seguir pra IA.

3. CEREBRO PORTEIRO (a IA que decide verbo e alvo):
   `core.registrar_gancho_ia(fn)`, com `fn(db, texto_do_gestor) -> str | None`.
   ⚠️ Esse prompt recebe SO o texto que o gestor digitou. Colocar texto de
   lead ali derruba a defesa inteira contra injecao de prompt.

4. TEXTO DE TERCEIRO em qualquer mensagem (fala do lead, pushName, nome de
   grupo): SEMPRE `saida.citar(texto)`. Nunca interpole cru.

Regras que valem pro modulo inteiro
───────────────────────────────────
- Nada aqui levanta excecao: o webhook responde 200 sempre.
- Toda saida passa por `saida.responder()`. Nenhum modulo do operador chama a
  Evolution direto.
- O operador nasce DESLIGADO (`OPERADOR_ATIVO=false`).
"""
import logging

from app.services.operador.core import processar_mensagem_operador


_logger = logging.getLogger("nous.operador")

# ---------------------------------------------------------------------------
# LIGACAO NO BOOT: sem estas duas linhas, o operador sobe pela metade
# ---------------------------------------------------------------------------
#
# `acoes.py` registra os verbos no proprio import, e `porteiro.py` registra o
# gancho de texto livre no proprio import. Ate 06/08/2026 ninguem importava
# nenhum dos dois no boot: `acoes` so entrava por `iniciativas._acoes()`, que
# so roda quando o gestor responde `2` a uma pergunta pos call, e o porteiro
# nao existia. O REGISTRY nascia VAZIO e o comportamento passava a depender da
# ORDEM DOS EVENTOS do dia, que e o pior tipo de bug pra depurar:
#
#   - `scheduler/remarcacao._pedir_veredito_ao_operador` checa o registry
#     DIRETO: sem verbo, a ficha do veredito das 08h55 nunca abria;
#   - `agente/core._encaminhar_para_aprovacao` idem: a resposta pronta pro lead
#     degradava pra "copie e cole" ate alguem responder `2` em algum momento.
#
# try/except porque isto roda no boot da API: um erro de import numa feature
# nova NAO pode derrubar o Nous inteiro (regra de ouro). O pior caso volta a
# ser a degradacao elegante que os dois consumidores ja tratam, agora com um
# `logger.exception` gritando o motivo em vez de silencio.
try:
    from app.services.operador import acoes  # noqa: F401
except Exception:  # pragma: no cover - so acontece com acoes.py quebrado
    _logger.exception(
        "operador.boot.acoes_falhou: nenhum verbo registrado, o `confirmo` nao "
        "executa nada e as fichas caem no aviso em texto puro"
    )

# try proprio (isolado dos demais): se SO acoes_remarcar.py
# quebrar, os verbos de acoes ja estao registrados e o log tem que dizer a
# verdade em vez de gritar "nenhum verbo registrado".
try:
    from app.services.operador import acoes_remarcar  # noqa: F401
except Exception:  # pragma: no cover - so acontece com acoes_remarcar.py quebrado
    _logger.exception(
        "operador.boot.acoes_remarcar_falhou: verbo remarcar_call fora do "
        "REGISTRY, o comando de remarcar do porteiro degrada pro aviso de "
        "fazer na tela"
    )

try:
    from app.services.operador import porteiro  # noqa: F401
except Exception:  # pragma: no cover - so acontece com porteiro.py quebrado
    _logger.exception(
        "operador.boot.porteiro_falhou: texto livre nao vai ser entendido, o "
        "operador responde so `confirmo`, `cancela`, `trancar nous`, `1` e `2`"
    )

__all__ = ["processar_mensagem_operador"]
