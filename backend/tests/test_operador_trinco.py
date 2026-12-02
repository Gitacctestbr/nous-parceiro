"""Guardas dos DOIS bugs de producao corrigidos em 11/08/2026.

Os dois mandavam mensagem errada pro lead, e nenhum dos dois aparece num teste
de caminho feliz: um so acontece quando o gestor muda de ideia antes de
confirmar, o outro so acontece quando dois webhooks gemeos rodam em threads
simultaneas. Por isso a guarda e ESTRUTURAL (varredura AST do codigo fonte):

    A4a  ficha viva de remarcacao reusada IGNORANDO os parametros novos
         ("remarca pra sexta 10h", depois "remarca pra sabado 15h", e o
         confirmo aplicava SEXTA).
    A6b  `confirmo` duplicado executando a acao DUAS VEZES (regua de
         recuperacao nascendo em dobro, com mensagem duplicada pro lead).

Por que AST e nao teste de banco: esta bateria roda sem nenhum pip instalado
(ver conftest), e o caminho dos dois bugs exige Postgres com duas conexoes.
A guarda aqui nao prova que o trinco funciona, ela prova que ELE CONTINUA NO
LUGAR: quem apagar o cadeado ou o UPDATE condicional sem pensar quebra estes
testes antes de quebrar a operacao.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.conftest import BACKEND_DIR


OPERADOR = BACKEND_DIR / "app" / "services" / "operador"
CORE = OPERADOR / "core.py"
PORTAO = OPERADOR / "portao.py"
REMARCAR = OPERADOR / "acoes_remarcar.py"


def _funcao(arquivo: Path, nome: str) -> tuple[ast.FunctionDef, str]:
    """(no da funcao, codigo fonte dela). Falha nomeando o que sumiu."""
    fonte = arquivo.read_text(encoding="utf-8")
    arvore = ast.parse(fonte)
    for no in ast.walk(arvore):
        if isinstance(no, ast.FunctionDef) and no.name == nome:
            return no, ast.get_source_segment(fonte, no) or ""
    pytest.fail(f"funcao {nome} sumiu de {arquivo.name}")


# ---------------------------------------------------------------------------
# A6b, camada 1: o cadeado do _ja_visto (memoria de UM processo)
# ---------------------------------------------------------------------------


def test_ja_visto_le_e_marca_dentro_do_mesmo_cadeado():
    """Ler `_vistos` e escrever nele sao bytecodes separados.

    Sem o Lock, as duas threads do threadpool leem "nunca vi essa mensagem"
    antes de qualquer uma marcar, e o webhook duplicado passa inteiro.
    """
    no, _ = _funcao(CORE, "_ja_visto")

    withs = [w for w in ast.walk(no) if isinstance(w, ast.With)]
    trecho_travado = [
        (w.lineno, max(getattr(n, "lineno", w.lineno) for n in ast.walk(w)))
        for w in withs
        if any(
            isinstance(item.context_expr, ast.Name)
            and item.context_expr.id == "_LOCK_VISTOS"
            for item in w.items
        )
    ]
    assert trecho_travado, "_ja_visto perdeu o `with _LOCK_VISTOS`"

    escritas = [
        alvo.lineno
        for atrib in ast.walk(no) if isinstance(atrib, ast.Assign)
        for alvo in atrib.targets
        if isinstance(alvo, ast.Subscript)
        and isinstance(alvo.value, ast.Name)
        and alvo.value.id == "_vistos"
    ]
    assert escritas, "_ja_visto nao marca mais a mensagem como vista"
    for linha in escritas:
        assert any(
            inicio <= linha <= fim for inicio, fim in trecho_travado
        ), "a marcacao em _vistos saiu de dentro do cadeado"


# ---------------------------------------------------------------------------
# A6b, camada 2: o trinco de banco (sobrevive a multiplos workers)
# ---------------------------------------------------------------------------


def test_reivindicar_e_um_update_condicional_commitado():
    """O trinco tem que ser UPDATE ... WHERE estado='pendente' + commit.

    Um `if acao.estado == 'pendente'` em Python nao trava nada: as duas
    threads leem o mesmo `pendente` e as duas seguem.
    """
    _, fonte = _funcao(PORTAO, "_reivindicar")
    assert "update(AcaoPendente)" in fonte, "o trinco deixou de ser UPDATE no banco"
    assert 'AcaoPendente.estado == "pendente"' in fonte, "o UPDATE perdeu a condicao de corrida"
    assert "db.commit()" in fonte, "sem commit, a outra thread nunca ve o trinco fechado"
    assert "rowcount" in fonte, "quem ganhou a corrida se decide pelas linhas afetadas"


def test_confirmar_fecha_a_ficha_antes_de_executar():
    """Ordem sagrada: reivindicar, DEPOIS executar.

    Era exatamente o inverso disso que deixava a regua de recuperacao nascer
    duas vezes: o `estado = confirmada` acontecia depois do efeito.
    """
    no, _ = _funcao(PORTAO, "confirmar")

    trinco = [
        c.lineno for c in ast.walk(no)
        if isinstance(c, ast.Call)
        and isinstance(c.func, ast.Name)
        and c.func.id == "_reivindicar"
    ]
    efeito = [
        c.lineno for c in ast.walk(no)
        if isinstance(c, ast.Call)
        and isinstance(c.func, ast.Attribute)
        and c.func.attr == "executar"
    ]
    assert trinco, "confirmar deixou de reivindicar a ficha"
    assert efeito, "confirmar deixou de executar o verbo"
    assert max(trinco) < min(efeito), "o trinco caiu pra DEPOIS do efeito"


# ---------------------------------------------------------------------------
# A4a: ficha viva de remarcacao so vale com os MESMOS parametros
# ---------------------------------------------------------------------------


def test_ficha_viva_de_remarcacao_nunca_e_reusada_no_escuro():
    """Reusar a ficha exige conferir a data; data diferente mata a antiga."""
    no, fonte = _funcao(REMARCAR, "_abrir_ficha_remarcar")
    assert "_mesmos_parametros" in fonte, (
        "a ficha viva voltou a ser reusada sem conferir a data pedida"
    )
    assert "_matar_ficha_antiga" in fonte, (
        "ficha com data velha precisa morrer, senao o codigo antigo ainda executa"
    )

    for retorno in ast.walk(no):
        if not isinstance(retorno, ast.Return):
            continue
        valor = retorno.value
        assert not (
            isinstance(valor, ast.Attribute)
            and valor.attr == "ficha_texto"
        ), (
            "voltou o `return pendente.ficha_texto` cru: reexibicao passa por "
            "portao.texto_ficha_reexibida, que diz quanto tempo ainda resta"
        )


def test_mesmos_parametros_compara_instante_e_nao_string():
    """Fuso e microssegundo fazem a MESMA hora virar duas strings diferentes."""
    _, fonte = _funcao(REMARCAR, "_mesmos_parametros")
    assert "_data_nova_do_payload" in fonte, (
        "a comparacao voltou a ser de texto cru do payload"
    )
