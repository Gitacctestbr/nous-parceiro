"""Identificador de funil. Desde a migration 034 os funis sao cadastro (tabela
funil_config), nao lista fixa: o formato e conferido aqui, a existencia e
conferida no banco (chave estrangeira) e em services/funis.py."""
from typing import Annotated

from pydantic import StringConstraints

Funil = Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,30}$")]
