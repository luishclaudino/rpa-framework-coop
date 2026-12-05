"""Fixtures compartilhadas da suíte de testes do framework (§12.5).

`tmp_project` usa o template `example` real (conteúdo de §11.3, entregue na Sprint 5). Os testes
do scaffold e do CLI usam `make_template`, que serve um template mínimo de teste a partir de
`tmp_path` via monkeypatch de `importlib.resources.files` (§12.6).
"""

from __future__ import annotations

import importlib.resources
import importlib.util
import itertools
import json
import os
import sys
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement

from rpa_3003.bots.browser_selenium import DriverBuilder, DriverFactory
from rpa_3003.core.config import reset_settings_cache
from rpa_3003.core.credentials import MemoryCredentialProvider, set_default_provider
from rpa_3003.core.logger import LoggerFactory, clear_secrets, shutdown_logging
from rpa_3003.core.workflow import Orchestrator
from rpa_3003.templates.scaffold import MANIFEST_NAME, render_project

DEFAULT_STEPS = ("prepara_ambiente", "processa_dados", "finaliza_processo")

DEFAULT_STEP_SOURCE = '''"""Step de teste."""

from __future__ import annotations


def run(context):
    context.shared.setdefault("calls", []).append(__name__)
    context.logger.info("Executando {} em {}", __name__, context.env.value)
'''

MAIN_SOURCE = '''"""Orquestrador do projeto de teste."""

from __future__ import annotations

import sys
from pathlib import Path

from rpa_3003.core.workflow import ExecutionContext, Steps, run_project

PROJECT_ROOT: Path = Path(__file__).resolve().parent


def orchestrate(context: ExecutionContext, steps: Steps) -> None:
    steps.prepara_ambiente.run(context)
    steps.processa_dados.run(context)
    steps.finaliza_processo.run(context)


if __name__ == "__main__":
    raise SystemExit(run_project(PROJECT_ROOT, orchestrate, sys.argv[1:]))
'''

TEMPLATES_PACKAGE = "rpa_3003.templates"
TEMPLATE_RUNTIME_DIRS = ("logs", "data/input", "data/output", "data/temp", "tests/fixtures")
TEMPLATE_DESCRIPTION = "Template mínimo de teste"


def _default_template_files() -> dict[str, str | bytes]:
    """Template mínimo que gera um projeto válido (mesmos steps de `make_project`)."""
    files: dict[str, str | bytes] = {
        "README.md.tpl": (
            "# ${project_title}\n\n"
            "Projeto `${project_name}` criado com rpa_3003 ${framework_version} "
            "em ${created_at} por ${author}.\n"
        ),
        "main.py.tpl": MAIN_SOURCE,
        "global_vars.py.tpl": (
            '"""Configuração do projeto ${project_name}."""\n\nPROJECT_NAME = "${project_name}"\n'
        ),
        "workflows/__init__.py.tpl": '"""Workflows do projeto ${project_name}."""\n',
    }
    for env in ("dev", "prd"):
        files[f"workflows/{env}/__init__.py.tpl"] = (
            f'"""Steps {env.upper()} do projeto ${{project_name}}."""\n'
        )
        for step in DEFAULT_STEPS:
            files[f"workflows/{env}/{step}.py.tpl"] = DEFAULT_STEP_SOURCE
    return files


# PID fictício do serviço do driver em `fake_driver`: fora da faixa usada pelo Windows. Mesmo
# assim, os testes que chamam `Browser.quit()` simulam o `psutil` (nunca encerram processos reais).
FAKE_DRIVER_PID = 2_147_483_644
FAKE_PNG = bytes.fromhex("89504e470d0a1a0a") + b"screenshot-falso"

_main_counter = itertools.count()
_DEFAULT_DRIVER_REGISTRY: dict[str, DriverBuilder] = dict(DriverFactory._registry)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Ignora automaticamente os testes marcados `windows` fora do Windows (§12.1)."""
    if sys.platform == "win32":
        return
    skip_windows = pytest.mark.skip(reason="requer Windows")
    for item in items:
        if "windows" in item.keywords:
            item.add_marker(skip_windows)


def _reset_state() -> None:
    LoggerFactory.instance().reset()
    reset_settings_cache()
    set_default_provider(None)
    clear_secrets()
    DriverFactory._registry.clear()
    DriverFactory._registry.update(_DEFAULT_DRIVER_REGISTRY)
    for name in list(sys.modules):
        if name in ("global_vars", "workflows") or name.startswith("workflows."):
            del sys.modules[name]


@pytest.fixture(autouse=True)
def reset_framework_state() -> Iterator[None]:
    """Antes e depois de cada teste: LoggerFactory.instance().reset(), reset_settings_cache(),
    set_default_provider(None), clear_secrets(), restauração do registro de DriverFactory e
    remoção de módulos 'workflows*' e 'global_vars' de sys.modules."""
    _reset_state()
    yield
    _reset_state()


@pytest.fixture(autouse=True)
def isolate_process_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Remove variáveis `RPA3003_*` herdadas da máquina e restaura `sys.path` ao fim do teste."""
    for name in list(os.environ):
        if name.upper().startswith("RPA3003_"):
            monkeypatch.delenv(name, raising=False)
    saved_path = list(sys.path)
    yield
    sys.path[:] = saved_path


@pytest.fixture
def tmp_project(tmp_path: Path) -> Path:
    """Projeto gerado por render_project('demo_proj', projects_dir=tmp_path)."""
    return render_project("demo_proj", projects_dir=tmp_path)


@pytest.fixture
def templates_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Diretório vazio em `tmp_path` servido como `importlib.resources.files('rpa_3003.templates')`.

    Enquanto a fixture está ativa, os templates empacotados ficam invisíveis para o scaffold.
    """
    base = tmp_path / "templates"
    base.mkdir()
    original_files = importlib.resources.files

    def fake_files(anchor: object) -> object:
        return base if anchor == TEMPLATES_PACKAGE else original_files(anchor)

    monkeypatch.setattr(importlib.resources, "files", fake_files)
    return base


@pytest.fixture
def make_template(templates_dir: Path) -> Callable[..., Path]:
    """Fábrica de template de teste em `templates_dir` (gravado byte a byte, sem conversão de
    fim de linha).

    Por padrão o template gera um projeto válido com os steps de DEFAULT_STEPS. `files` mapeia
    caminhos POSIX relativos ao template para o conteúdo (texto em UTF-8 ou bytes; sobrescreve o
    padrão) ou `None` (remove o arquivo). `manifest` substitui o `template.json` padrão: dict
    (gravado como JSON) ou texto bruto.
    """

    def _make(
        name: str = "example",
        *,
        files: Mapping[str, str | bytes | None] | None = None,
        manifest: Mapping[str, object] | str | None = None,
        description: str = TEMPLATE_DESCRIPTION,
        runtime_dirs: tuple[str, ...] = TEMPLATE_RUNTIME_DIRS,
    ) -> Path:
        root = templates_dir / name
        contents: dict[str, str | bytes | None] = dict(_default_template_files())
        contents.update(files or {})
        if manifest is None:
            manifest = {
                "name": name,
                "description": description,
                "version": "1.0.0",
                "runtime_dirs": list(runtime_dirs),
            }
        contents[MANIFEST_NAME] = manifest if isinstance(manifest, str) else json.dumps(manifest)
        for relative, content in contents.items():
            if content is None:
                continue
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
        return root

    return _make


@pytest.fixture
def memory_credentials() -> MemoryCredentialProvider:
    """Provider em memória registrado como padrão via set_default_provider."""
    provider = MemoryCredentialProvider()
    set_default_provider(provider)
    return provider


def _make_element(**attributes: object) -> MagicMock:
    """`MagicMock(spec=WebElement)` visível e habilitado (passa em `element_to_be_clickable`)."""
    element = MagicMock(spec=WebElement)
    element.is_displayed.return_value = True
    element.is_enabled.return_value = True
    element.get_attribute.return_value = ""
    element.text = ""
    for name, value in attributes.items():
        setattr(element, name, value)
    return element


@pytest.fixture
def fake_driver() -> MagicMock:
    """MagicMock(spec=WebDriver) com service.process.pid definido e find_element configurável.

    Padrões: `find_element` devolve um elemento visível e habilitado (`_make_element`),
    `find_elements` devolve lista vazia, `execute_script` devolve `"complete"` (página
    carregada), `get_screenshot_as_png` devolve bytes PNG e há uma única janela `"janela-1"`.
    O PID do serviço é fictício (`FAKE_DRIVER_PID`).
    """
    driver = MagicMock(spec=WebDriver)
    driver.service = MagicMock(name="service")
    driver.service.process.pid = FAKE_DRIVER_PID
    driver.find_element.return_value = _make_element()
    driver.find_elements.return_value = []
    driver.execute_script.return_value = "complete"
    driver.get_screenshot_as_png.return_value = FAKE_PNG
    driver.window_handles = ["janela-1"]
    driver.current_window_handle = "janela-1"
    driver.current_url = "about:blank"
    driver.title = ""
    return driver


@pytest.fixture
def read_log_lines() -> Callable[[Path], list[str]]:
    """Função que chama shutdown_logging() e retorna as linhas dos arquivos .log de um diretório."""

    def _read(logs_dir: Path) -> list[str]:
        shutdown_logging()
        lines: list[str] = []
        for log_file in sorted(Path(logs_dir).glob("*.log")):
            lines.extend(log_file.read_text(encoding="utf-8").splitlines())
        return lines

    return _read


@pytest.fixture
def sample_pdf(tmp_path: Path) -> Path:
    """PDF de 5 páginas gerado com reportlab, cada página com o texto 'Página <n>'."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    path = tmp_path / "amostra.pdf"
    document = canvas.Canvas(str(path), pagesize=A4)
    for number in range(1, 6):
        document.setFont("Helvetica", 14)
        document.drawString(72, 760, f"Página {number}")
        document.showPage()
    document.save()
    return path


@pytest.fixture
def load_orchestrate() -> Callable[[Path], Orchestrator]:
    """Função que importa o `main.py` de um projeto (com nome de módulo único, sem executar o
    bloco `__main__`) e retorna a sua função `orchestrate`."""

    def _load(root: Path) -> Orchestrator:
        name = f"_rpa3003_test_main_{next(_main_counter)}"
        spec = importlib.util.spec_from_file_location(name, Path(root) / "main.py")
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        orchestrate: Orchestrator = module.orchestrate
        return orchestrate

    return _load


@pytest.fixture
def make_project(tmp_path: Path) -> Callable[..., Path]:
    """Fábrica de projeto mínimo criado manualmente (sem scaffold), com os steps de
    DEFAULT_STEPS chamados em ordem pelo `orchestrate` do `main.py` (sem `on_error.py`).

    `files` mapeia caminhos POSIX relativos à raiz para o conteúdo do arquivo (sobrescreve o
    padrão) ou `None` (remove o arquivo). Os steps padrão são idênticos em dev e prd.
    """

    def _make(
        name: str = "demo_proj",
        *,
        projects_dir: Path | None = None,
        files: Mapping[str, str | None] | None = None,
    ) -> Path:
        root = (projects_dir or tmp_path / "projects") / name
        contents: dict[str, str | None] = {
            "main.py": MAIN_SOURCE,
            "global_vars.py": f'"""Configuração do projeto {name}."""\n\nPROJECT_NAME = "{name}"\n',
            "workflows/__init__.py": f'"""Workflows do projeto {name}."""\n',
        }
        for env in ("dev", "prd"):
            contents[f"workflows/{env}/__init__.py"] = f'"""Steps {env.upper()} de {name}."""\n'
            for step in DEFAULT_STEPS:
                contents[f"workflows/{env}/{step}.py"] = DEFAULT_STEP_SOURCE
        contents.update(files or {})
        for relative, content in contents.items():
            if content is None:
                continue
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        for directory in ("logs", "data/input", "data/output", "data/temp"):
            (root / directory).mkdir(parents=True, exist_ok=True)
        return root

    return _make
