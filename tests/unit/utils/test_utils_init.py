"""Testes de `utils/__init__.py` (§8.2.1): imports preguiçosos (ADR-10, RNF-002, RNF-003).

As verificações de `sys.modules` rodam em subprocesso, porque o processo do pytest já importou
as dependências pesadas ao coletar os demais testes de `utils`.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

import rpa_3003.utils as utils_package

EXPECTED_MODULES = [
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
]
HEAVY_MODULES = ["PIL", "pypdf", "reportlab", "cryptography", "pdfplumber", "selenium", "cv2"]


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


def test_import_utils_does_not_load_heavy_dependencies() -> None:
    code = (
        "import json, sys\n"
        "import rpa_3003.utils\n"
        f"heavy = {HEAVY_MODULES!r}\n"
        "loaded = sorted(n for n in heavy if n in sys.modules)\n"
        "submodules = sorted(n for n in sys.modules if n.startswith('rpa_3003.utils.'))\n"
        "print(json.dumps({'loaded': loaded, 'submodules': submodules}))\n"
    )
    result = _run_python(code)
    assert result == {"loaded": [], "submodules": []}


def test_submodule_is_imported_on_demand() -> None:
    code = (
        "import json, sys\n"
        "from rpa_3003.utils import json_utils\n"
        "print(json.dumps({'pil': 'PIL' in sys.modules, 'pypdf': 'pypdf' in sys.modules,\n"
        "                  'json_utils': 'rpa_3003.utils.json_utils' in sys.modules}))\n"
    )
    assert _run_python(code) == {"pil": False, "pypdf": False, "json_utils": True}


def test_json_utils_imports_without_pywin32() -> None:
    """RNF-002: `import rpa_3003, rpa_3003.utils.json_utils` funciona sem pywin32."""
    code = (
        "import json, sys\n"
        "for name in ('win32api', 'win32cred', 'win32crypt', 'pywintypes', 'win32com'):\n"
        "    sys.modules[name] = None  # qualquer import desses módulos falharia\n"
        "import rpa_3003, rpa_3003.utils.json_utils\n"
        "print(json.dumps({'ok': rpa_3003.utils.json_utils.dumps([1]) == '[\\n  1\\n]'}))\n"
    )
    assert _run_python(code) == {"ok": True}


def test_all_lists_the_lazy_modules() -> None:
    assert utils_package.__all__ == EXPECTED_MODULES


@pytest.mark.parametrize("name", EXPECTED_MODULES)
def test_getattr_returns_submodule(name: str) -> None:
    module = getattr(utils_package, name)
    assert isinstance(module, ModuleType)
    assert module.__name__ == f"rpa_3003.utils.{name}"
    assert module is sys.modules[f"rpa_3003.utils.{name}"]


def test_unknown_attribute_raises_attribute_error() -> None:
    with pytest.raises(AttributeError, match=r"module 'rpa_3003\.utils' has no attribute 'nada'"):
        _ = utils_package.nada


def test_utils_follow_adr01_layering() -> None:
    """ADR-01: utils importam só `core`, `filesystem_utils` e, no `pdf_utils`, `images_utils`."""
    allowed_utils = {"rpa_3003.utils.filesystem_utils"}
    for name in EXPECTED_MODULES:
        module = getattr(utils_package, name)
        tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
        internal: set[str] = set()
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and node.module.startswith("rpa_3003")
            ):
                if node.module == "rpa_3003.utils":
                    internal.update(f"rpa_3003.utils.{alias.name}" for alias in node.names)
                else:
                    internal.add(node.module)
            elif isinstance(node, ast.Import):
                internal.update(a.name for a in node.names if a.name.startswith("rpa_3003"))
        permitted = allowed_utils | (
            {"rpa_3003.utils.images_utils"} if name == "pdf_utils" else set()
        )
        forbidden = {
            module_name
            for module_name in internal
            if not module_name.startswith("rpa_3003.core.") and module_name not in permitted
        }
        assert forbidden == set(), f"{name} importa {sorted(forbidden)}"


def test_every_module_defines_all_with_existing_symbols() -> None:
    for name in EXPECTED_MODULES:
        module = getattr(utils_package, name)
        missing = [symbol for symbol in module.__all__ if not hasattr(module, symbol)]
        assert missing == [], f"{name}: {missing}"
