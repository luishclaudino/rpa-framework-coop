"""Bots do rpa_3003: automação web (Selenium) e automação desktop.

Os símbolos são importados sob demanda (PEP 562): `import rpa_3003.bots` não carrega `selenium`,
`pyautogui`, `pywinauto`, `cv2` nem `PIL` (ADR-10, RNF-003).
"""

from __future__ import annotations

import importlib
from typing import Any, Final

_LAZY_EXPORTS: Final[dict[str, str]] = {
    "Browser": "rpa_3003.bots.browser_selenium",
    "BrowserOptions": "rpa_3003.bots.browser_selenium",
    "BrowserType": "rpa_3003.bots.browser_selenium",
    "DriverFactory": "rpa_3003.bots.browser_selenium",
    "DesktopBot": "rpa_3003.bots.desktop_bot",
    "Match": "rpa_3003.bots.desktop_bot",
}
__all__ = sorted(_LAZY_EXPORTS)


def __getattr__(name: str) -> Any:  # noqa: ANN401 - PEP 562 devolve símbolos heterogêneos
    """Importa sob demanda os símbolos de `_LAZY_EXPORTS` (PEP 562)."""
    if name in _LAZY_EXPORTS:
        return getattr(importlib.import_module(_LAZY_EXPORTS[name]), name)
    raise AttributeError(f"module 'rpa_3003.bots' has no attribute {name!r}")
