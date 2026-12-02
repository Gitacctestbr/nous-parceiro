"""Teste de BOOT: todo modulo de app/services e app/routers importa limpo.

Motivacao (2026-08-06): um ImportError de dependencia cruzada quase foi pro ar.
Um modulo que nao importa derruba o boot inteiro do backend (FastAPI nem sobe),
e nada pegava isso antes do deploy.

Duas camadas, do mais forte pro sempre-disponivel:

1) IMPORT REAL (test_importa_modulo): importa cada modulo via importlib e
   falha com o NOME do modulo quebrado. Exige as dependencias pip do app
   (sqlalchemy, fastapi, httpx, anthropic); sem elas, skip documentado.

2) FALLBACK AST (test_varredura_ast_imports): roda SEMPRE, so com stdlib.
   Resolve todo `from app.X import Y` (e `import app.X`) do codigo e confere
   que Y existe em X (nome definido no modulo ou submodulo do pacote).
   Pega o erro classico de dependencia cruzada (nome que nao existe mais no
   modulo importado) mesmo num Python sem nenhum pip instalado.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

from tests.conftest import BACKEND_DIR, pip_faltando


APP_DIR = BACKEND_DIR / "app"

# Dependencias pip que o import real dos services+routers exige.
DEPS_IMPORT_REAL = ("sqlalchemy", "fastapi", "httpx", "anthropic")


def _deps_reais_faltando() -> list[str]:
    faltando = pip_faltando(*DEPS_IMPORT_REAL)
    # python-multipart e exigido pelos routers com UploadFile/Form; o modulo
    # importavel mudou de nome entre versoes (multipart -> python_multipart).
    if pip_faltando("python_multipart") and pip_faltando("multipart"):
        faltando.append("python-multipart")
    return faltando


def _modulos_em(*subpastas: str) -> list[str]:
    """Lista os modulos python (dotted) dentro das subpastas de app/."""
    modulos: set[str] = set()
    for sub in subpastas:
        base = APP_DIR / sub
        for arquivo in sorted(base.rglob("*.py")):
            if "__pycache__" in arquivo.parts:
                continue
            rel = arquivo.relative_to(BACKEND_DIR).with_suffix("")
            partes = list(rel.parts)
            if partes[-1] == "__init__":
                partes = partes[:-1]
            modulos.add(".".join(partes))
    return sorted(modulos)


MODULOS_BOOT = _modulos_em("services", "routers")


def test_descoberta_encontrou_modulos():
    # Sanidade da propria bateria: se a descoberta voltar vazia, os testes
    # de import passariam sem testar nada (falha silenciosa, proibida).
    assert len(MODULOS_BOOT) >= 20, MODULOS_BOOT
    assert "app.services.whatsapp" in MODULOS_BOOT
    assert "app.routers.calls" in MODULOS_BOOT


@pytest.mark.skipif(
    bool(_deps_reais_faltando()),
    reason=(
        "dependencias pip ausentes: "
        + ", ".join(_deps_reais_faltando())
        + ": fallback sem pip: test_varredura_ast_imports roda sempre"
    ),
)
@pytest.mark.parametrize("modulo", MODULOS_BOOT)
def test_importa_modulo(modulo: str):
    """Boot real: o modulo importa sem explodir. Falha nomeia o modulo."""
    try:
        importlib.import_module(modulo)
    except Exception as e:  # qualquer erro de import e defeito de boot
        pytest.fail(
            f"MODULO QUEBRADO NO BOOT: {modulo} -> {type(e).__name__}: {e}"
        )


# ===========================================================================
# Fallback AST: roda sempre, sem nenhuma dependencia pip
# ===========================================================================

def _nomes_definidos(tree: ast.Module) -> tuple[set[str], bool]:
    """Nomes vinculados no nivel de modulo (inclui blocos if/try/for/with).

    Nao desce em def/class (nome local nao e importavel); o proprio nome da
    def/class conta. Retorna (nomes, tem_import_estrela).
    """
    nomes: set[str] = set()
    tem_star = False

    def coleta_alvo(alvo: ast.expr) -> None:
        if isinstance(alvo, ast.Name):
            nomes.add(alvo.id)
        elif isinstance(alvo, (ast.Tuple, ast.List)):
            for el in alvo.elts:
                coleta_alvo(el)
        elif isinstance(alvo, ast.Starred):
            coleta_alvo(alvo.value)

    def visita(corpo: list[ast.stmt]) -> None:
        nonlocal tem_star
        for no in corpo:
            if isinstance(no, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                nomes.add(no.name)
            elif isinstance(no, ast.Assign):
                for alvo in no.targets:
                    coleta_alvo(alvo)
            elif isinstance(no, (ast.AnnAssign, ast.AugAssign)):
                coleta_alvo(no.target)
            elif isinstance(no, ast.Import):
                for alias in no.names:
                    nomes.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(no, ast.ImportFrom):
                for alias in no.names:
                    if alias.name == "*":
                        tem_star = True
                    else:
                        nomes.add(alias.asname or alias.name)
            elif isinstance(no, (ast.If,)):
                visita(no.body)
                visita(no.orelse)
            elif isinstance(no, (ast.For, ast.AsyncFor, ast.While)):
                if isinstance(no, (ast.For, ast.AsyncFor)):
                    coleta_alvo(no.target)
                visita(no.body)
                visita(no.orelse)
            elif isinstance(no, (ast.With, ast.AsyncWith)):
                for item in no.items:
                    if item.optional_vars is not None:
                        coleta_alvo(item.optional_vars)
                visita(no.body)
            elif isinstance(no, ast.Try) or isinstance(no, getattr(ast, "TryStar", ())):
                visita(no.body)
                for handler in no.handlers:
                    if handler.name:
                        nomes.add(handler.name)
                    visita(handler.body)
                visita(no.orelse)
                visita(no.finalbody)

    visita(tree.body)
    return nomes, tem_star


def _resolver_modulo(dotted: str) -> Path | None:
    """Resolve 'app.x.y' pro arquivo .py correspondente (ou __init__ do pacote)."""
    base = BACKEND_DIR.joinpath(*dotted.split("."))
    if (base / "__init__.py").is_file():
        return base / "__init__.py"
    arquivo = base.with_suffix(".py")
    if arquivo.is_file():
        return arquivo
    return None


def _eh_submodulo(pacote_init: Path, nome: str) -> bool:
    """True se `nome` e submodulo do pacote cujo __init__.py e pacote_init."""
    if pacote_init.name != "__init__.py":
        return False
    pasta = pacote_init.parent
    return (pasta / f"{nome}.py").is_file() or (pasta / nome / "__init__.py").is_file()


def _dotted_do_arquivo(arquivo: Path) -> str:
    rel = arquivo.relative_to(BACKEND_DIR).with_suffix("")
    partes = list(rel.parts)
    if partes[-1] == "__init__":
        partes = partes[:-1]
    return ".".join(partes)


def test_varredura_ast_imports():
    """Fallback sem pip: todo `from app.X import Y` do codigo resolve.

    Varre TODOS os .py de app/ (services, routers, models, schemas, webhooks,
    main, database): boot do FastAPI passa por todos eles.
    """
    erros: list[str] = []
    conferidos = 0
    cache_nomes: dict[Path, tuple[set[str], bool]] = {}

    def nomes_do(arquivo: Path) -> tuple[set[str], bool]:
        if arquivo not in cache_nomes:
            tree = ast.parse(arquivo.read_text(encoding="utf-8"))
            cache_nomes[arquivo] = _nomes_definidos(tree)
        return cache_nomes[arquivo]

    for arquivo in sorted(APP_DIR.rglob("*.py")):
        if "__pycache__" in arquivo.parts:
            continue
        origem = arquivo.relative_to(BACKEND_DIR)
        try:
            tree = ast.parse(arquivo.read_text(encoding="utf-8"))
        except SyntaxError as e:
            erros.append(f"{origem}: SyntaxError: {e}")
            continue

        pacote_origem = _dotted_do_arquivo(arquivo)
        if arquivo.name != "__init__.py":
            pacote_origem = ".".join(pacote_origem.split(".")[:-1])

        for no in ast.walk(tree):
            if isinstance(no, ast.Import):
                # `import app.x.y`: confere que o modulo existe
                for alias in no.names:
                    if alias.name == "app" or alias.name.startswith("app."):
                        conferidos += 1
                        if _resolver_modulo(alias.name) is None:
                            erros.append(
                                f"{origem}:{no.lineno}: import {alias.name} "
                                ": modulo inexistente"
                            )
                continue
            if not isinstance(no, ast.ImportFrom):
                continue

            # Resolve o alvo (absoluto app.* ou relativo dentro de app/)
            if no.level == 0:
                if not (no.module == "app" or (no.module or "").startswith("app.")):
                    continue
                alvo_dotted = no.module
            else:
                base = pacote_origem.split(".")
                # level=1 fica no pacote atual; cada nivel extra sobe um
                sobe = no.level - 1
                if sobe >= len(base):
                    erros.append(f"{origem}:{no.lineno}: import relativo sobe demais")
                    continue
                base = base[: len(base) - sobe] if sobe else base
                alvo_dotted = ".".join(base + (no.module.split(".") if no.module else []))
                if not alvo_dotted.startswith("app"):
                    continue

            arquivo_alvo = _resolver_modulo(alvo_dotted)
            if arquivo_alvo is None:
                erros.append(
                    f"{origem}:{no.lineno}: from {alvo_dotted} import ... "
                    ": modulo inexistente"
                )
                continue

            nomes, tem_star = nomes_do(arquivo_alvo)
            for alias in no.names:
                if alias.name == "*":
                    continue
                conferidos += 1
                if alias.name in nomes:
                    continue
                if _eh_submodulo(arquivo_alvo, alias.name):
                    continue
                if tem_star:
                    continue  # nao da pra afirmar sem executar: nao acusa
                erros.append(
                    f"{origem}:{no.lineno}: from {alvo_dotted} import {alias.name} "
                    f": '{alias.name}' nao existe em {alvo_dotted}"
                )

    assert not erros, (
        f"{len(erros)} import(s) quebrado(s) detectado(s) pela varredura AST:\n"
        + "\n".join(erros)
    )
    # Sanidade: a varredura precisa ter conferido um volume real de imports.
    assert conferidos >= 50, (
        f"varredura AST conferiu so {conferidos} imports: scanner quebrado?"
    )
