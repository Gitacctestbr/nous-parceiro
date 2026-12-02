"""Configuracao compartilhada da bateria de testes do Nous.

Regras que este arquivo protege (rodar: cd backend && python3 -m pytest -q):

- NENHUM teste toca banco real, Evolution real ou VPS. DATABASE_URL e forcado
  pra sqlite em memoria ANTES de qualquer import de app.* (create_engine nao
  abre conexao; nenhum teste abre sessao de banco).
- EVOLUTION_MOCK entra como 'true' por padrao: se algum import acidental
  instanciar EvolutionClient, ele nasce mock (nunca HTTP real). Os testes de
  modo degradado removem a flag explicitamente via monkeypatch.
- Credenciais da Evolution, do canal de alerta, do chip B e da IA sao LIMPAS
  do ambiente do processo de teste: mesmo que o shell tenha exportado algo do
  .env, teste nunca enxerga credencial nem liga operador/regua sem querer.
- Dependencias pip podem faltar no Python local (ex: sqlalchemy so existe no
  container). Cada arquivo de teste que importa app.* chama `exigir_pip(...)`
  no topo: falta de pip vira SKIP documentado; erro de import do proprio app
  (dependencia cruzada quebrada) vira FALHA visivel, nunca skip. O que nao
  depende de pip (varredura AST do boot, rate_limit) roda SEMPRE.
"""
from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest


BACKEND_DIR = Path(__file__).resolve().parent.parent

# Garante `import app` mesmo se o pytest for invocado de fora do backend/
# (o pytest.ini ja cobre o caso normal via pythonpath=.).
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# --- Sanitizacao do ambiente ANTES de qualquer import de app.* -------------
# app/database.py exige DATABASE_URL no import e cria engine (sem conectar).
# sqlite em memoria garante que nem por acidente um teste fala com Postgres.
os.environ["DATABASE_URL"] = "sqlite://"

# Mock explicito por padrao: qualquer EvolutionClient() nascido durante import
# vira mock (zero HTTP). Testes de modo degradado removem via monkeypatch.
os.environ["EVOLUTION_MOCK"] = "true"

# Credencial real NUNCA entra no processo de teste.
for _var in (
    "EVOLUTION_API_URL",
    "EVOLUTION_API_KEY",
    "EVOLUTION_INSTANCE_NAME",
    "ALERT_WHATSAPP_NUMBER",
    # Webhook de alerta, chip B, Claude, operador e regua: teste que alcance
    # qualquer um deles faria rede real (ou ligaria o operador) com o .env
    # carregado no shell.
    "ALERT_WEBHOOK_URL",
    "ALERT_EVOLUTION_INSTANCE",
    "ANTHROPIC_API_KEY",
    "OPERADOR_NUMERO",
    "NOUS_REGUA_RESGATE",
    "OPERADOR_ATIVO",
    # Envs de tuning: cada teste seta o que precisa; default limpo.
    "PACING_GRUPO_MIN_S",
    "PACING_GRUPO_MAX_S",
    "CHIP_MAX_MSG_POR_MIN",
):
    os.environ.pop(_var, None)


def pip_faltando(*modulos: str) -> list[str]:
    """Retorna quais dependencias pip NAO existem neste Python."""
    return [m for m in modulos if importlib.util.find_spec(m) is None]


def exigir_pip(*modulos: str) -> None:
    """Chamar no TOPO do arquivo de teste, antes de importar app.*.

    Falta de dependencia pip = skip do arquivo inteiro, com instrucao clara.
    Importante: NAO engole ImportError do proprio app: se o app.* quebrar
    depois deste guard, o teste FALHA (e exatamente o bug de boot que a
    bateria existe pra pegar).
    """
    faltando = pip_faltando(*modulos)
    if faltando:
        pytest.skip(
            "dependencias pip ausentes neste Python: "
            + ", ".join(faltando)
            + ": rode dentro do container (python 3.12 + requirements.txt) ou "
            "num venv com requirements.txt; a cobertura minima de boot continua "
            "garantida pela varredura AST em tests/test_boot.py, que roda sempre.",
            allow_module_level=True,
        )
