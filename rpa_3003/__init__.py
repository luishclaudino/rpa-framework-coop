"""rpa_3003 — framework RPA padronizado para Windows."""

from __future__ import annotations

import importlib
import sys
from typing import Any, Final

if sys.version_info < (3, 12):  # noqa: UP036
    raise RuntimeError("rpa_3003 requer Python 3.12 ou superior")

__version__: Final[str] = "1.0.0"

_LAZY_EXPORTS: Final[dict[str, str]] = {
    "get_logger": "rpa_3003.core.logger",
    "setup_logging": "rpa_3003.core.logger",
    "Environment": "rpa_3003.core.config",
    "ExecutionContext": "rpa_3003.core.workflow",
    "run_project": "rpa_3003.core.workflow",
    "BusinessError": "rpa_3003.core.exceptions",
    "RPASystemError": "rpa_3003.core.exceptions",
}

__all__ = ["__version__", *_LAZY_EXPORTS]


def __getattr__(name: str) -> Any:  # noqa: ANN401 - PEP 562 devolve símbolos heterogêneos
    """Importa sob demanda os símbolos de `_LAZY_EXPORTS` (PEP 562)."""
    if name in _LAZY_EXPORTS:
        return getattr(importlib.import_module(_LAZY_EXPORTS[name]), name)
    raise AttributeError(f"module 'rpa_3003' has no attribute {name!r}")
