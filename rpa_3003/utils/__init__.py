"""Utilitários do rpa_3003.

Arquivos, TXT, JSON, CSV, TAR/ZIP, datas, criptografia, e-mail, imagens e PDF. Os submódulos
são importados sob demanda (PEP 562): `import rpa_3003.utils` não carrega `PIL`, `pypdf`,
`reportlab` nem `cryptography` (ADR-10, RNF-003).
"""

from __future__ import annotations

import importlib
from types import ModuleType
from typing import Final

_LAZY_MODULES: Final[frozenset[str]] = frozenset(
    {
        "archive_utils",
        "calendar_utils",
        "crypt_utils",
        "csv_utils",
        "email_utils",
        "filesystem_utils",
        "images_utils",
        "json_utils",
        "pdf_utils",
        "txt_utils",
    }
)
__all__ = sorted(_LAZY_MODULES)


def __getattr__(name: str) -> ModuleType:
    """Permite `from rpa_3003.utils import json_utils` importando o submódulo sob demanda."""
    if name in _LAZY_MODULES:
        return importlib.import_module(f"rpa_3003.utils.{name}")
    raise AttributeError(f"module 'rpa_3003.utils' has no attribute {name!r}")
