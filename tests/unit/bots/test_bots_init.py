"""Testes de `bots/__init__.py` (§8.3.0): imports preguiçosos (ADR-10, RNF-003) e camadas (ADR-01).

As verificações de `sys.modules` rodam em subprocesso, porque o processo do pytest já importou
selenium e PIL ao coletar os demais testes de `bots`.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

import rpa_3003.bots as bots_package

EXPECTED_EXPORTS = {
    "Browser": "rpa_3003.bots.browser_selenium",
    "BrowserOptions": "rpa_3003.bots.browser_selenium",
    "BrowserType": "rpa_3003.bots.browser_selenium",
    "DriverFactory": "rpa_3003.bots.browser_selenium",
    "DesktopBot": "rpa_3003.bots.desktop_bot",
    "Match": "rpa_3003.bots.desktop_bot",
}
HEAVY_MODULES = ["selenium", "pyautogui", "pywinauto", "pyperclip", "cv2", "PIL", "psutil"]
BOT_MODULES = ["browser_selenium", "desktop_bot"]


def _run_python(code: str) -> dict[str, object]:
    completed = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    result: dict[str, object] = json.loads(completed.stdout.strip().splitlines()[-1])
    return result


def _loaded(*imports: str) -> dict[str, object]:
    code = (
        "import json, sys\n"
        + "".join(f"{statement}\n" for statement in imports)
        + f"heavy = {HEAVY_MODULES!r}\n"
        "print(json.dumps({\n"
        "    'heavy': sorted(n for n in heavy if n in sys.modules),\n"
        "    'bots': sorted(n for n in sys.modules if n.startswith('rpa_3003.bots.')),\n"
        "}))\n"
    )
    return _run_python(code)


def test_import_bots_does_not_load_heavy_dependencies() -> None:
    assert _loaded("import rpa_3003.bots") == {"heavy": [], "bots": []}


def test_browser_is_imported_on_demand_without_desktop_dependencies() -> None:
    result = _loaded("from rpa_3003.bots import Browser")
    assert result["bots"] == ["rpa_3003.bots.browser_selenium"]
    assert "selenium" in result["heavy"]  # type: ignore[operator]
    for name in ("pyautogui", "pywinauto", "pyperclip", "cv2"):
        assert name not in result["heavy"]  # type: ignore[operator]


def test_desktop_bot_module_defers_pyautogui_and_pywinauto() -> None:
    """ADR-10: `pyautogui` e `pywinauto` só são importados no `__init__` do `DesktopBot`."""
    result = _loaded("from rpa_3003.bots import DesktopBot, Match")
    assert result["bots"] == ["rpa_3003.bots.desktop_bot"]
    for name in ("pyautogui", "pywinauto", "pyperclip", "selenium"):
        assert name not in result["heavy"]  # type: ignore[operator]


def test_all_lists_the_lazy_exports() -> None:
    assert bots_package.__all__ == sorted(EXPECTED_EXPORTS)


@pytest.mark.parametrize(("name", "module"), sorted(EXPECTED_EXPORTS.items()))
def test_getattr_returns_symbol(name: str, module: str) -> None:
    symbol = getattr(bots_package, name)
    assert symbol is getattr(sys.modules[module], name)


def test_unknown_attribute_raises_attribute_error() -> None:
    with pytest.raises(AttributeError, match=r"module 'rpa_3003\.bots' has no attribute 'nada'"):
        _ = bots_package.nada


def _internal_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("rpa_3003"):
            if node.module in ("rpa_3003.utils", "rpa_3003.bots"):
                found.update(f"{node.module}.{alias.name}" for alias in node.names)
            else:
                found.add(node.module)
        elif isinstance(node, ast.Import):
            found.update(a.name for a in node.names if a.name.startswith("rpa_3003"))
    return found


@pytest.mark.parametrize("name", BOT_MODULES)
def test_bots_follow_adr01_layering(name: str) -> None:
    """ADR-01: `bots` importa apenas `core` e `utils` (nunca outro bot, templates ou cli)."""
    path = Path(bots_package.__file__).with_name(f"{name}.py")
    forbidden = {
        module
        for module in _internal_imports(path)
        if not module.startswith(("rpa_3003.core.", "rpa_3003.utils."))
    }
    assert forbidden == set()


@pytest.mark.parametrize("name", BOT_MODULES)
def test_every_module_defines_all_with_existing_symbols(name: str) -> None:
    module = __import__(f"rpa_3003.bots.{name}", fromlist=["__all__"])
    assert [symbol for symbol in module.__all__ if not hasattr(module, symbol)] == []
