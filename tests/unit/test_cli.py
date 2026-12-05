"""Testes de `cli.py` (RF-044 a RF-050, RF-056, RF-059) e de `__main__.py`.

`subprocess.run` é simulado em `run` e `test` (exceto em dois testes que executam de verdade o
`python -m rpa_3003` e o pytest de um projeto mínimo); prompts usam monkeypatch de
`getpass`/`input`; credenciais usam o provider em memória ou o de variáveis de ambiente.
"""

from __future__ import annotations

import argparse
import builtins
import getpass
import hashlib
import importlib.util
import io
import json
import os
import re
import runpy
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from rpa_3003 import __version__, cli
from rpa_3003.cli import build_parser, main
from rpa_3003.core.config import reset_settings_cache
from rpa_3003.core.credentials import EnvCredentialProvider, MemoryCredentialProvider
from rpa_3003.core.exceptions import DeployError
from rpa_3003.core.logger import LoggerFactory

MakeProject = Callable[..., Path]
MakeTemplate = Callable[..., Path]
ReadLines = Callable[[Path], list[str]]

LOG_LINE_REGEX = re.compile(
    r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] "
    r"\[(TRACE|DEBUG|INFO|SUCCESS|WARNING|ERROR|CRITICAL)\] "
    r"\[[^\[\]]+\.py\] \[\d+\] \[[^\[\]\r\n]+\] .*$"
)

STEP_SOURCE = '''"""Step de teste."""

from __future__ import annotations


def run(context):
    context.logger.info("Executando {}", __name__)
'''

MAIN_WITH_NEW_STEP = '''"""Orquestrador com um step novo, ainda não implantado em prd."""

from __future__ import annotations

import sys
from pathlib import Path

from rpa_3003.core.workflow import ExecutionContext, Steps, run_project

PROJECT_ROOT: Path = Path(__file__).resolve().parent


def orchestrate(context: ExecutionContext, steps: Steps) -> None:
    steps.prepara_ambiente.run(context)
    steps.processa_dados.run(context)
    steps.finaliza_processo.run(context)
    steps.novo_step.run(context)


if __name__ == "__main__":
    raise SystemExit(run_project(PROJECT_ROOT, orchestrate, sys.argv[1:]))
'''

NEW_PROCESSING = '''"""Step alterado em dev."""

from __future__ import annotations


def run(context):
    context.logger.info("versão nova do processamento")
'''

EXPECTED_TREE = [
    "demo_proj/",
    "├── data/",
    "│   ├── input/",
    "│   │   └── .gitkeep",
    "│   ├── output/",
    "│   │   └── .gitkeep",
    "│   └── temp/",
    "│       └── .gitkeep",
    "├── logs/",
    "│   └── .gitkeep",
    "├── tests/",
    "│   └── fixtures/",
    "│       └── .gitkeep",
    "├── workflows/",
    "│   ├── dev/",
    "│   │   ├── __init__.py",
    "│   │   ├── finaliza_processo.py",
    "│   │   ├── prepara_ambiente.py",
    "│   │   └── processa_dados.py",
    "│   ├── prd/",
    "│   │   ├── __init__.py",
    "│   │   ├── finaliza_processo.py",
    "│   │   ├── prepara_ambiente.py",
    "│   │   └── processa_dados.py",
    "│   └── __init__.py",
    "├── global_vars.py",
    "├── main.py",
    "└── README.md",
]

# Árvore do template `example` empacotado (§11.1), na ordem impressa por `create`.
EXAMPLE_TREE = [
    "demo_proj/",
    "├── data/",
    "│   ├── input/",
    "│   │   └── .gitkeep",
    "│   ├── output/",
    "│   │   └── .gitkeep",
    "│   └── temp/",
    "│       └── .gitkeep",
    "├── logs/",
    "│   └── .gitkeep",
    "├── tests/",
    "│   ├── fixtures/",
    "│   │   └── .gitkeep",
    "│   ├── conftest.py",
    "│   ├── pytest.ini",
    "│   ├── test_global_vars.py",
    "│   └── test_steps.py",
    "├── workflows/",
    "│   ├── dev/",
    "│   │   ├── __init__.py",
    "│   │   ├── finaliza_processo.py",
    "│   │   ├── gera_relatorio.py",
    "│   │   ├── on_error.py",
    "│   │   └── prepara_ambiente.py",
    "│   ├── prd/",
    "│   │   ├── __init__.py",
    "│   │   ├── finaliza_processo.py",
    "│   │   ├── gera_relatorio.py",
    "│   │   ├── on_error.py",
    "│   │   └── prepara_ambiente.py",
    "│   └── __init__.py",
    "├── global_vars.py",
    "├── main.py",
    "└── README.md",
]


@dataclass
class FakeRun:
    """Substituto de `subprocess.run` que registra as chamadas."""

    returncode: int = 0
    error: BaseException | None = None
    calls: list[tuple[list[str], dict[str, Any]]] = field(default_factory=list)

    def __call__(self, command: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(command), kwargs))
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(list(command), self.returncode)


class TtyInput(io.StringIO):
    """stdin que se declara interativo."""

    def isatty(self) -> bool:
        return True


@pytest.fixture
def projects_dir(tmp_path: Path) -> Path:
    return tmp_path / "projects"


@pytest.fixture
def project(make_project: MakeProject, projects_dir: Path) -> Path:
    return make_project(projects_dir=projects_dir)


@pytest.fixture
def fake_run(monkeypatch: pytest.MonkeyPatch) -> FakeRun:
    fake = FakeRun()
    monkeypatch.setattr(subprocess, "run", fake)
    return fake


@pytest.fixture
def cli_run(projects_dir: Path) -> Callable[..., int]:
    """Chama `main` com `--projects-dir` antes dos argumentos extras (após `--`)."""

    def _run(*args: str, extras: Sequence[str] | None = None) -> int:
        argv = [*args, "--projects-dir", str(projects_dir)]
        if extras is not None:
            argv += ["--", *extras]
        return main(argv)

    return _run


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[str]]:
    """Programa as respostas de `input()` e devolve a lista de prompts exibidos."""

    def _program(*replies: str | type[BaseException]) -> list[str]:
        prompts: list[str] = []
        pending: Iterator[str | type[BaseException]] = iter(replies)

        def fake_input(prompt: str = "") -> str:
            prompts.append(prompt)
            reply = next(pending)
            if isinstance(reply, type):
                raise reply
            return reply

        monkeypatch.setattr(builtins, "input", fake_input)
        return prompts

    return _program


def _snapshot(directory: Path) -> dict[str, str]:
    return {
        path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def _change_dev(root: Path) -> None:
    (root / "workflows" / "dev" / "processa_dados.py").write_text(NEW_PROCESSING, encoding="utf-8")
    (root / "workflows" / "dev" / "helpers.py").write_text("VALOR = 1\n", encoding="utf-8")


def _project_log(root: Path, read_log_lines: ReadLines) -> list[str]:
    return read_log_lines(root / "logs")


# --- parser, versão e ajuda (RF-050) ------------------------------------------------------


def test_public_api() -> None:
    assert cli.__all__ == ["build_parser", "main"]


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert capsys.readouterr().out == f"rpa3003 {__version__}\n"
    assert __version__ == "1.0.0"


def test_python_m_rpa_3003_version_in_subprocess() -> None:
    completed = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "rpa_3003", "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert completed.returncode == 0
    assert completed.stdout == "rpa3003 1.0.0\n"


def test_dunder_main_calls_cli(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["rpa3003", "--version"])
    monkeypatch.delitem(sys.modules, "rpa_3003.__main__", raising=False)
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("rpa_3003", run_name="__main__")
    assert excinfo.value.code == 0
    assert capsys.readouterr().out == "rpa3003 1.0.0\n"


def test_main_reads_sys_argv_when_argv_is_none(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["rpa3003", "--version"])
    assert main() == 0
    assert "rpa3003 1.0.0" in capsys.readouterr().out


def test_no_command_prints_help_to_stderr_and_returns_2(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main([]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "usage: rpa3003" in captured.err
    assert "Framework RPA rpa_3003" in captured.err
    for command in ("create", "run", "deploy", "test", "list", "validate", "templates", "cred"):
        assert command in captured.err


def test_unknown_command_returns_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["inexistente"]) == 2
    assert "inexistente" in capsys.readouterr().err


def test_cred_without_subcommand_prints_its_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["cred"]) == 2
    err = capsys.readouterr().err
    assert "usage: rpa3003 cred" in err
    for action in ("set", "check", "delete"):
        assert action in err


@pytest.mark.parametrize("argv", [["--help"], ["run", "--help"], ["cred", "set", "-h"]])
def test_help_returns_0(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(argv) == 0
    assert "mostra esta ajuda e sai" in capsys.readouterr().out


def test_parser_definition() -> None:
    parser = build_parser()
    assert parser.prog == "rpa3003"
    assert parser.description == "Framework RPA rpa_3003"
    handlers = {
        ("create", "x"): cli._cmd_create,
        ("run", "x"): cli._cmd_run,
        ("deploy", "x"): cli._cmd_deploy,
        ("test", "x"): cli._cmd_test,
        ("list",): cli._cmd_list,
        ("validate", "x"): cli._cmd_validate,
        ("templates",): cli._cmd_templates,
        ("cred", "set", "t", "--username", "u"): cli._cmd_cred_set,
        ("cred", "check", "t"): cli._cmd_cred_check,
        ("cred", "delete", "t"): cli._cmd_cred_delete,
    }
    for argv, handler in handlers.items():
        assert parser.parse_args(list(argv)).handler is handler, argv


def test_run_parser_defaults() -> None:
    args = build_parser().parse_args(["run", "x"])
    assert args.env is None
    assert args.user is None
    assert args.log_level is None
    assert args.allow_concurrent is False
    assert args.projects_dir is None
    test_args = build_parser().parse_args(["test", "x"])
    assert test_args.env == "dev"
    create_args = build_parser().parse_args(["create", "x"])
    assert create_args.template == "example"


def test_options_are_not_abbreviated(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "x", "--allow"]) == 2
    assert "--allow" in capsys.readouterr().err


def test_extra_args_only_for_run_and_test(
    project: Path, cli_run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli_run("validate", "demo_proj", extras=["x"]) == 2
    assert "argumentos após '--' são aceitos apenas pelos comandos run e test" in (
        capsys.readouterr().err
    )


def test_main_bootstraps_console_logger(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    original = LoggerFactory.bootstrap

    def spy(self: LoggerFactory) -> None:
        calls.append("bootstrap")
        original(self)

    monkeypatch.setattr(LoggerFactory, "bootstrap", spy)
    main(["--version"])
    assert calls == ["bootstrap"]
    assert LoggerFactory.instance().is_configured is False


def test_import_cli_does_not_load_heavy_modules() -> None:
    heavy = ["selenium", "cv2", "pyautogui", "pdfplumber", "reportlab", "PIL", "pypdf"]
    code = (
        "import sys, rpa_3003.cli; "
        f"print([name for name in {heavy!r} + ['cryptography'] if name in sys.modules])"
    )
    completed = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "[]"


# --- erros genéricos (RF-050) ------------------------------------------------------------


def test_framework_error_prints_message_and_uses_exit_code(
    projects_dir: Path, cli_run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli_run("validate", "inexistente") == 4
    err = capsys.readouterr().err
    assert err == f"Erro: Projeto 'inexistente' não encontrado em {projects_dir.resolve()}\n"


def test_keyboard_interrupt_returns_130(
    project: Path,
    fake_run: FakeRun,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_run.error = KeyboardInterrupt()
    assert cli_run("run", "demo_proj") == 130
    assert "Operação cancelada pelo usuário." in capsys.readouterr().err


def test_unexpected_exception_returns_1_and_logs_traceback(
    project: Path,
    fake_run: FakeRun,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_run.error = RuntimeError("falha inesperada simulada")
    assert cli_run("run", "demo_proj") == 1
    err = capsys.readouterr().err
    assert "Erro inesperado no comando run: falha inesperada simulada" in err
    assert "Traceback" in err
    assert "RuntimeError" in err


# --- create (RF-044) ----------------------------------------------------------------------


def test_create_prints_path_tree_and_next_step(
    make_template: MakeTemplate,
    projects_dir: Path,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_template()
    assert cli_run("create", "demo_proj") == 0
    root = (projects_dir / "demo_proj").resolve()
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"Projeto 'demo_proj' criado em {root}"
    assert lines[1:-1] == EXPECTED_TREE
    assert lines[-1] == "Próximo passo: rpa3003 run demo_proj --env dev"
    assert (root / "main.py").is_file()


def test_create_and_validate(
    make_template: MakeTemplate, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_template()
    assert main(["create", "demo_proj", "--projects-dir", str(tmp_path)]) == 0
    assert main(["validate", "demo_proj", "--projects-dir", str(tmp_path)]) == 0
    assert "válido" in capsys.readouterr().out


def test_create_without_template_uses_packaged_example(
    projects_dir: Path, cli_run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli_run("create", "demo_proj") == 0
    root = (projects_dir / "demo_proj").resolve()
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"Projeto 'demo_proj' criado em {root}"
    assert lines[1:-1] == EXAMPLE_TREE
    assert lines[-1] == "Próximo passo: rpa3003 run demo_proj --env dev"
    assert cli_run("validate", "demo_proj") == 0
    assert capsys.readouterr().out == "Projeto 'demo_proj' válido.\n"


def test_create_render_error_on_fifth_file_leaves_nothing(
    make_template: MakeTemplate,
    projects_dir: Path,
    cli_run: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_template()
    original_write = Path.write_bytes
    calls = {"n": 0}

    def failing_write(self: Path, data: bytes) -> int:
        calls["n"] += 1
        if calls["n"] == 5:
            raise OSError(5, "Erro de renderização simulado")
        return original_write(self, data)

    monkeypatch.setattr(Path, "write_bytes", failing_write)
    assert cli_run("create", "demo_proj") == 4
    assert not (projects_dir / "demo_proj").exists()
    assert list(projects_dir.iterdir()) == []
    assert capsys.readouterr().err.startswith("Erro: Falha ao criar projeto: ")


def test_create_unknown_template_lists_available(
    make_template: MakeTemplate,
    projects_dir: Path,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_template()
    make_template("minimo")
    assert cli_run("create", "demo_proj", "--template", "inexistente") == 4
    assert capsys.readouterr().err == (
        "Erro: Template 'inexistente' não encontrado. Disponíveis: example, minimo\n"
    )
    assert not projects_dir.exists()


def test_create_with_other_template(
    make_template: MakeTemplate, projects_dir: Path, cli_run: Callable[..., int]
) -> None:
    make_template()
    make_template("minimo", files={"extra.txt.tpl": "${project_title}\n"})
    assert cli_run("create", "demo_proj", "--template", "minimo") == 0
    assert (projects_dir / "demo_proj" / "extra.txt").read_text(encoding="utf-8") == "Demo Proj\n"


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("Demo", "Erro: Nome de projeto inválido 'Demo': deve casar com"),
        ("class", "é palavra reservada do Python"),
        ("json", "conflita com módulo da biblioteca padrão"),
    ],
)
def test_create_invalid_name_returns_4(
    make_template: MakeTemplate,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
    name: str,
    message: str,
) -> None:
    make_template()
    assert cli_run("create", name) == 4
    assert message in capsys.readouterr().err


def test_create_existing_project_returns_4(
    make_template: MakeTemplate,
    project: Path,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_template()
    before = _snapshot(project)
    assert cli_run("create", "demo_proj") == 4
    assert "Erro: Projeto 'demo_proj' já existe em" in capsys.readouterr().err
    assert _snapshot(project) == before


def test_create_projects_dir_precedence(
    make_template: MakeTemplate, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_template()
    work_dir = tmp_path / "trabalho"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)
    assert main(["create", "proj_cwd"]) == 0
    assert (work_dir / "projects" / "proj_cwd" / "main.py").is_file()

    monkeypatch.setenv("RPA3003_PROJECTS_DIR", str(tmp_path / "pela_env"))
    reset_settings_cache()
    assert main(["create", "proj_env"]) == 0
    assert (tmp_path / "pela_env" / "proj_env" / "main.py").is_file()

    assert main(["create", "proj_cli", "--projects-dir", str(tmp_path / "pelo_cli")]) == 0
    assert (tmp_path / "pelo_cli" / "proj_cli" / "main.py").is_file()
    assert not (tmp_path / "pela_env" / "proj_cli").exists()


# --- run (RF-045) -------------------------------------------------------------------------


def test_run_prd_passes_exact_command_cwd_and_env(
    project: Path,
    fake_run: FakeRun,
    cli_run: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RPA3003_TESTE_HERDADA", "sim")
    assert cli_run("run", "demo_proj", "--env", "prd") == 0
    [(command, kwargs)] = fake_run.calls
    root = project.resolve()
    assert command == [sys.executable, "-X", "utf8", str(root / "main.py"), "--env", "prd"]
    assert kwargs["cwd"] == root
    assert kwargs["env"]["PYTHONIOENCODING"] == "utf-8"
    assert kwargs["env"]["RPA3003_TESTE_HERDADA"] == "sim"
    assert "capture_output" not in kwargs
    assert "stdout" not in kwargs


def test_run_forwards_only_informed_flags_and_extras(
    project: Path, fake_run: FakeRun, cli_run: Callable[..., int]
) -> None:
    exit_code = cli_run(
        "run",
        "demo_proj",
        "--env",
        "DEV",
        "--user",
        "robo01",
        "--log-level",
        "debug",
        "--allow-concurrent",
        extras=["--data-ref", "2026-11"],
    )
    assert exit_code == 0
    [(command, _)] = fake_run.calls
    assert command[4:] == [
        "--env",
        "dev",
        "--user",
        "robo01",
        "--log-level",
        "DEBUG",
        "--allow-concurrent",
        "--",
        "--data-ref",
        "2026-11",
    ]


def test_run_without_flags_passes_only_main_py(
    project: Path, fake_run: FakeRun, cli_run: Callable[..., int]
) -> None:
    assert cli_run("run", "demo_proj") == 0
    [(command, _)] = fake_run.calls
    assert command == [sys.executable, "-X", "utf8", str(project.resolve() / "main.py")]


@pytest.mark.parametrize("returncode", [0, 1, 2, 3, 4, 5, 130])
def test_run_returns_subprocess_exit_code(
    project: Path, fake_run: FakeRun, cli_run: Callable[..., int], returncode: int
) -> None:
    fake_run.returncode = returncode
    assert cli_run("run", "demo_proj") == returncode


def test_run_invalid_project_returns_4_without_subprocess(
    make_project: MakeProject,
    projects_dir: Path,
    fake_run: FakeRun,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_project(
        projects_dir=projects_dir,
        files={"global_vars.py": None, "workflows/dev/processa_dados.py": None},
    )
    assert cli_run("run", "demo_proj") == 4
    assert fake_run.calls == []
    assert capsys.readouterr().err.splitlines() == [
        "Projeto 'demo_proj' inválido:",
        "- global_vars.py: ausente",
        "- workflows/dev/processa_dados.py: ausente",
    ]


def test_run_validates_only_the_effective_env(
    make_project: MakeProject,
    projects_dir: Path,
    fake_run: FakeRun,
    cli_run: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_project(
        projects_dir=projects_dir,
        files={"main.py": MAIN_WITH_NEW_STEP, "workflows/dev/novo_step.py": STEP_SOURCE},
    )
    assert cli_run("run", "demo_proj") == 0
    assert cli_run("run", "demo_proj", "--env", "dev") == 0
    assert len(fake_run.calls) == 2

    assert cli_run("run", "demo_proj", "--env", "prd") == 4
    assert "- workflows/prd/novo_step.py: ausente" in capsys.readouterr().err

    monkeypatch.setenv("RPA3003_ENV", "prd")
    reset_settings_cache()
    assert cli_run("run", "demo_proj") == 4
    assert len(fake_run.calls) == 2


def test_run_unknown_project_returns_4(
    projects_dir: Path,
    fake_run: FakeRun,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli_run("run", "inexistente") == 4
    assert fake_run.calls == []
    assert "Erro: Projeto 'inexistente' não encontrado" in capsys.readouterr().err


def test_run_invalid_env_argument_returns_2(
    project: Path,
    fake_run: FakeRun,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli_run("run", "demo_proj", "--env", "hml") == 2
    assert "Ambiente inválido: 'hml'. Valores aceitos: dev, prd" in capsys.readouterr().err
    assert fake_run.calls == []


def test_run_invalid_log_level_returns_2(
    project: Path,
    fake_run: FakeRun,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli_run("run", "demo_proj", "--log-level", "verboso") == 2
    assert "Nível de log inválido: 'verboso'" in capsys.readouterr().err


def test_run_invalid_env_variable_returns_4(
    project: Path,
    fake_run: FakeRun,
    cli_run: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("RPA3003_ENV", "hml")
    assert cli_run("run", "demo_proj") == 4
    assert "Erro: Configuração inválida do framework: RPA3003_ENV" in capsys.readouterr().err
    assert fake_run.calls == []


# --- deploy (RF-056) ----------------------------------------------------------------------


def test_deploy_without_changes(
    project: Path, cli_run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli_run("deploy", "demo_proj") == 0
    assert capsys.readouterr().out == (
        "Nenhuma alteração para implantar: workflows/prd já está igual a workflows/dev.\n"
    )


def test_deploy_dry_run_prints_plan_and_changes_nothing(
    project: Path, cli_run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    _change_dev(project)
    (project / "workflows" / "prd" / "legado.py").write_text("ANTIGO = 1\n", encoding="utf-8")
    prd = project / "workflows" / "prd"
    before = _snapshot(prd)

    assert cli_run("deploy", "demo_proj", "--dry-run") == 0

    assert capsys.readouterr().out.splitlines() == [
        "Plano de deploy dev → prd do projeto 'demo_proj':",
        "  + helpers.py",
        "  = legado.py (somente em prd; use --prune para remover)",
        "  ~ processa_dados.py",
        "adicionados=1 modificados=1 removidos=0 mantidos=1 inalterados=2",
        "Simulação (--dry-run): nenhuma alteração aplicada.",
    ]
    assert _snapshot(prd) == before
    assert not (project / ".deploy_backups").exists()


def test_deploy_prune_marks_prd_only_files_as_removed(
    project: Path, cli_run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "workflows" / "prd" / "legado.py").write_text("ANTIGO = 1\n", encoding="utf-8")
    assert cli_run("deploy", "demo_proj", "--dry-run", "--prune") == 0
    out = capsys.readouterr().out
    assert "  - legado.py\n" in out
    assert "removidos=1 mantidos=0" in out


def test_deploy_non_interactive_without_yes_returns_2(
    project: Path,
    cli_run: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _change_dev(project)
    before = _snapshot(project / "workflows" / "prd")
    monkeypatch.setattr(sys, "stdin", io.StringIO("s\n"))
    assert cli_run("deploy", "demo_proj") == 2
    assert capsys.readouterr().err == (
        "Erro: confirmação necessária; use --yes em execuções não interativas\n"
    )
    assert _snapshot(project / "workflows" / "prd") == before


def test_deploy_without_stdin_returns_2(
    project: Path, cli_run: Callable[..., int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _change_dev(project)
    monkeypatch.setattr(sys, "stdin", None)
    assert cli_run("deploy", "demo_proj") == 2


@pytest.mark.parametrize("reply", ["n", "N", "", "sim", EOFError])
def test_deploy_answer_other_than_s_cancels(
    project: Path,
    cli_run: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    answers: Callable[..., list[str]],
    read_log_lines: ReadLines,
    capsys: pytest.CaptureFixture[str],
    reply: str | type[BaseException],
) -> None:
    _change_dev(project)
    before = _snapshot(project / "workflows" / "prd")
    monkeypatch.setattr(sys, "stdin", TtyInput())
    prompts = answers(reply)

    assert cli_run("deploy", "demo_proj") == 0

    assert prompts == ["Aplicar 2 alteração(ões) em workflows/prd do projeto 'demo_proj'? [s/N]: "]
    assert capsys.readouterr().out.splitlines()[-1] == "Deploy cancelado."
    assert _snapshot(project / "workflows" / "prd") == before
    assert any(
        "Deploy cancelado pelo usuário" in line for line in _project_log(project, read_log_lines)
    )


@pytest.mark.parametrize("reply", ["s", "S", " s "])
def test_deploy_confirmed_applies(
    project: Path,
    cli_run: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    answers: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
    reply: str,
) -> None:
    _change_dev(project)
    monkeypatch.setattr(sys, "stdin", TtyInput())
    answers(reply)

    assert cli_run("deploy", "demo_proj") == 0

    dev = _snapshot(project / "workflows" / "dev")
    prd = _snapshot(project / "workflows" / "prd")
    assert prd["processa_dados.py"] == dev["processa_dados.py"]
    assert prd["helpers.py"] == dev["helpers.py"]
    assert (
        capsys.readouterr()
        .out.splitlines()[-1]
        .startswith(
            "Deploy concluído: adicionados=1 modificados=1 removidos=0 mantidos=0 inalterados=2. "
            "Backup: "
        )
    )


def test_deploy_yes_applies_without_prompt_and_audits(
    project: Path,
    cli_run: Callable[..., int],
    answers: Callable[..., list[str]],
    read_log_lines: ReadLines,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _change_dev(project)
    prompts = answers()

    assert cli_run("deploy", "demo_proj", "--yes", "--user", "ana") == 0

    assert prompts == []
    [backup] = list((project.resolve() / ".deploy_backups").iterdir())
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == (
        "Deploy concluído: adicionados=1 modificados=1 removidos=0 mantidos=0 inalterados=2. "
        f"Backup: {backup}"
    )
    manifest = json.loads((backup / "deploy.json").read_text(encoding="utf-8"))
    assert manifest["user"] == "ana"

    [log_file] = list((project / "logs").glob("demo_proj_*.log"))
    assert log_file.name == f"demo_proj_{date.today():%Y-%m-%d}.log"
    lines = _project_log(project, read_log_lines)
    assert lines
    assert all(LOG_LINE_REGEX.match(line) for line in lines)
    assert any(
        "[ana] Deploy iniciado | projeto=demo_proj origem=dev destino=prd usuário=ana" in line
        for line in lines
    )
    assert any("Deploy: modificado processa_dados.py" in line for line in lines)
    assert any("Deploy: adicionado helpers.py" in line for line in lines)
    assert any("Deploy concluído | adicionados=1 modificados=1" in line for line in lines)


def test_deploy_no_backup(
    project: Path, cli_run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    _change_dev(project)
    assert cli_run("deploy", "demo_proj", "--yes", "--no-backup") == 0
    assert capsys.readouterr().out.splitlines()[-1].endswith(". Backup: não gerado (--no-backup)")
    backups = project / ".deploy_backups"
    assert not backups.exists() or list(backups.iterdir()) == []


def test_deploy_prune_removes_prd_only_file(project: Path, cli_run: Callable[..., int]) -> None:
    legado = project / "workflows" / "prd" / "legado.py"
    legado.write_text("ANTIGO = 1\n", encoding="utf-8")
    assert cli_run("deploy", "demo_proj", "--yes", "--prune") == 0
    assert not legado.exists()


def test_deploy_unknown_project_returns_4(
    projects_dir: Path, cli_run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli_run("deploy", "inexistente", "--yes") == 4
    assert "Erro: Projeto 'inexistente' não encontrado" in capsys.readouterr().err


def test_deploy_invalid_dev_returns_4_and_lists_problems(
    project: Path, cli_run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "workflows" / "dev" / "processa_dados.py").write_text(
        "def run(context:\n", encoding="utf-8"
    )
    before = _snapshot(project / "workflows" / "prd")
    assert cli_run("deploy", "demo_proj", "--yes") == 4
    err = capsys.readouterr().err.splitlines()
    assert err[0].startswith("Erro: Projeto inválido; deploy cancelado")
    assert err[1].startswith("- workflows/dev/processa_dados.py: erro de sintaxe na linha")
    assert _snapshot(project / "workflows" / "prd") == before


def test_deploy_with_prd_running_returns_5(
    project: Path, cli_run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    _change_dev(project)
    before = _snapshot(project / "workflows" / "prd")
    (project / ".rpa3003_prd.lock").write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    assert cli_run("deploy", "demo_proj", "--yes") == 5
    assert capsys.readouterr().err.startswith("Erro: ")
    assert _snapshot(project / "workflows" / "prd") == before


def test_deploy_error_returns_1(
    project: Path,
    cli_run: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _change_dev(project)

    def failing_apply(*args: object, **kwargs: object) -> None:
        raise DeployError("Falha no deploy; workflows/prd restaurado: falha simulada")

    monkeypatch.setattr(cli, "apply_deploy", failing_apply)
    assert cli_run("deploy", "demo_proj", "--yes") == 1
    assert capsys.readouterr().err == (
        "Erro: Falha no deploy; workflows/prd restaurado: falha simulada\n"
    )


# --- test (RF-059) ------------------------------------------------------------------------


@pytest.fixture
def project_with_tests(project: Path) -> Path:
    tests_dir = project / "tests"
    tests_dir.mkdir()
    (tests_dir / "pytest.ini").write_text("[pytest]\ntestpaths = .\n", encoding="utf-8")
    (tests_dir / "test_steps.py").write_text(
        "import os\n\n\n"
        "def test_ambiente():\n"
        "    assert os.environ['RPA3003_ENV'] == 'prd'\n\n\n"
        "def test_outro():\n"
        "    assert True\n",
        encoding="utf-8",
    )
    return project


def test_test_builds_pytest_command_with_env(
    project_with_tests: Path,
    fake_run: FakeRun,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli_run("test", "demo_proj", "--env", "prd", extras=["-k", "relatorio"]) == 0
    [(command, kwargs)] = fake_run.calls
    root = project_with_tests.resolve()
    assert command == [
        sys.executable,
        "-X",
        "utf8",
        "-m",
        "pytest",
        str(root / "tests"),
        "-k",
        "relatorio",
    ]
    assert kwargs["cwd"] == root
    assert kwargs["env"]["RPA3003_ENV"] == "prd"
    assert kwargs["env"]["PYTHONIOENCODING"] == "utf-8"
    assert capsys.readouterr().out == "Executando testes do projeto 'demo_proj' (env=prd)\n"


def test_test_defaults_to_dev(
    project_with_tests: Path, fake_run: FakeRun, cli_run: Callable[..., int]
) -> None:
    assert cli_run("test", "demo_proj") == 0
    [(command, kwargs)] = fake_run.calls
    assert command[-1] == str(project_with_tests.resolve() / "tests")
    assert kwargs["env"]["RPA3003_ENV"] == "dev"


@pytest.mark.parametrize(
    "extras",
    [
        ["tests/test_steps.py::test_ambiente"],
        ["tests/test_steps.py::test_ambiente", "-vv"],
        ["-x", "tests/test_steps.py"],
        ["tests"],
    ],
)
def test_test_with_selected_targets_omits_tests_dir(
    project_with_tests: Path, fake_run: FakeRun, cli_run: Callable[..., int], extras: list[str]
) -> None:
    assert cli_run("test", "demo_proj", extras=extras) == 0
    [(command, _)] = fake_run.calls
    assert command == [sys.executable, "-X", "utf8", "-m", "pytest", *extras]


@pytest.mark.parametrize(
    "extras",
    [
        ["-m", "integration"],
        ["-k", "tests"],
        ["-W", "ignore::DeprecationWarning"],
        ["--deselect", "tests/test_steps.py::test_outro"],
        ["-x", "-vv"],
        ["tests/inexistente.py"],
        ["--tb=short"],
    ],
)
def test_test_with_options_only_keeps_tests_dir(
    project_with_tests: Path, fake_run: FakeRun, cli_run: Callable[..., int], extras: list[str]
) -> None:
    assert cli_run("test", "demo_proj", extras=extras) == 0
    [(command, _)] = fake_run.calls
    tests_dir = str(project_with_tests.resolve() / "tests")
    assert command == [sys.executable, "-X", "utf8", "-m", "pytest", tests_dir, *extras]


@pytest.mark.parametrize("returncode", [0, 1, 2, 5])
def test_test_returns_pytest_exit_code(
    project_with_tests: Path, fake_run: FakeRun, cli_run: Callable[..., int], returncode: int
) -> None:
    fake_run.returncode = returncode
    assert cli_run("test", "demo_proj") == returncode


def test_test_without_tests_dir_returns_4(
    project: Path,
    fake_run: FakeRun,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli_run("test", "demo_proj") == 4
    assert capsys.readouterr().err == "Projeto 'demo_proj' não possui a pasta tests/\n"
    assert fake_run.calls == []


def test_test_without_pytest_returns_4(
    project_with_tests: Path,
    fake_run: FakeRun,
    cli_run: Callable[..., int],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    original_find_spec = importlib.util.find_spec

    def fake_find_spec(name: str, package: str | None = None) -> object:
        return None if name == "pytest" else original_find_spec(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", fake_find_spec)
    assert cli_run("test", "demo_proj") == 4
    assert capsys.readouterr().err == (
        'Erro: pytest não instalado. Instale com: pip install "rpa-3003[test]"\n'
    )
    assert fake_run.calls == []


def test_test_unknown_project_returns_4(
    projects_dir: Path, fake_run: FakeRun, cli_run: Callable[..., int]
) -> None:
    assert cli_run("test", "inexistente") == 4
    assert fake_run.calls == []


def test_test_runs_only_the_selected_test_with_real_pytest(
    project_with_tests: Path, cli_run: Callable[..., int], capfd: pytest.CaptureFixture[str]
) -> None:
    assert cli_run("test", "demo_proj", "--env", "prd") == 0
    out = capfd.readouterr().out
    assert "2 passed" in out
    assert "configfile: pytest.ini" in out or "pytest.ini" in out

    assert (
        cli_run("test", "demo_proj", "--env", "prd", extras=["tests/test_steps.py::test_ambiente"])
        == 0
    )
    assert "1 passed" in capfd.readouterr().out

    assert cli_run("test", "demo_proj", "--env", "dev", extras=["-q"]) == 1
    assert "1 failed, 1 passed" in capfd.readouterr().out


# --- list (RF-046) ------------------------------------------------------------------------


def test_list_shows_only_directories_with_main_py(
    make_project: MakeProject,
    projects_dir: Path,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_project("beta_proj", projects_dir=projects_dir)
    make_project("alpha_proj", projects_dir=projects_dir)
    (projects_dir / "sem_main").mkdir()
    (projects_dir / "arquivo.txt").write_text("x", encoding="utf-8")
    assert cli_run("list") == 0
    assert capsys.readouterr().out.splitlines() == [
        "NOME        STATUS",
        "alpha_proj  válido",
        "beta_proj   válido",
    ]


def test_list_shows_invalid_projects_with_problem_count(
    make_project: MakeProject,
    projects_dir: Path,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_project("abc", projects_dir=projects_dir)
    make_project(
        "projeto_quebrado",
        projects_dir=projects_dir,
        files={"global_vars.py": None, "workflows/prd/processa_dados.py": None},
    )
    assert cli_run("list") == 0
    assert capsys.readouterr().out.splitlines() == [
        "NOME              STATUS",
        "abc               válido",
        "projeto_quebrado  inválido (2 problemas)",
    ]


@pytest.mark.parametrize("create_dir", [False, True])
def test_list_without_projects(
    projects_dir: Path,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
    create_dir: bool,
) -> None:
    if create_dir:
        projects_dir.mkdir()
    assert cli_run("list") == 0
    assert capsys.readouterr().out == f"Nenhum projeto encontrado em {projects_dir.resolve()}\n"


# --- validate (RF-047) --------------------------------------------------------------------


def test_validate_valid_project(
    project: Path, cli_run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli_run("validate", "demo_proj") == 0
    assert capsys.readouterr().out == "Projeto 'demo_proj' válido.\n"


def test_validate_invalid_project_lists_each_problem(
    make_project: MakeProject,
    projects_dir: Path,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_project(projects_dir=projects_dir, files={"global_vars.py": None})
    (projects_dir / "demo_proj" / "logs").rmdir()
    assert cli_run("validate", "demo_proj") == 4
    assert capsys.readouterr().out.splitlines() == [
        "Projeto 'demo_proj' inválido:",
        "- logs/: ausente",
        "- global_vars.py: ausente",
    ]


def test_validate_step_only_in_dev(
    make_project: MakeProject,
    projects_dir: Path,
    cli_run: Callable[..., int],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_project(
        projects_dir=projects_dir,
        files={"main.py": MAIN_WITH_NEW_STEP, "workflows/dev/novo_step.py": STEP_SOURCE},
    )
    assert cli_run("validate", "demo_proj") == 4
    assert "- workflows/prd/novo_step.py: ausente" in capsys.readouterr().out
    assert cli_run("validate", "demo_proj", "--env", "dev") == 0
    assert capsys.readouterr().out == "Projeto 'demo_proj' válido.\n"
    assert cli_run("validate", "demo_proj", "--env", "prd") == 4


def test_validate_project_without_tests_dir_is_valid(
    project: Path, cli_run: Callable[..., int]
) -> None:
    assert not (project / "tests").exists()
    assert cli_run("validate", "demo_proj") == 0


# --- templates (RF-048) -------------------------------------------------------------------


def test_templates_lists_name_description_and_version(
    make_template: MakeTemplate, capsys: pytest.CaptureFixture[str]
) -> None:
    make_template(description="Projeto RPA de exemplo com workflows dev/prd")
    make_template("minimo", description="Template mínimo")
    assert main(["templates"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "example — Projeto RPA de exemplo com workflows dev/prd (v1.0.0)",
        "minimo — Template mínimo (v1.0.0)",
    ]


def test_templates_lists_packaged_example(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["templates"]) == 0
    assert capsys.readouterr().out == (
        "example — Projeto RPA de exemplo com workflows dev/prd, relatório JSON e navegador "
        "opcional (v1.0.0)\n"
    )


def test_templates_without_templates(
    templates_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["templates"]) == 0
    assert capsys.readouterr().out == "Nenhum template disponível.\n"


def test_templates_with_invalid_manifest_returns_4(
    make_template: MakeTemplate, capsys: pytest.CaptureFixture[str]
) -> None:
    make_template(manifest="{inválido")
    assert main(["templates"]) == 4
    assert capsys.readouterr().err.startswith("Erro: Manifesto de template inválido")


# --- cred (RF-021, RF-049) ----------------------------------------------------------------


@pytest.fixture
def typed_passwords(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[str]]:
    """Programa as respostas de `getpass.getpass` e devolve os prompts exibidos."""

    def _program(*passwords: str) -> list[str]:
        prompts: list[str] = []
        pending = iter(passwords)

        def fake_getpass(prompt: str = "Password: ", stream: object = None) -> str:
            prompts.append(prompt)
            return next(pending)

        monkeypatch.setattr(getpass, "getpass", fake_getpass)
        return prompts

    return _program


def test_cred_set_then_check(
    memory_credentials: MemoryCredentialProvider,
    typed_passwords: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    prompts = typed_passwords("Xyz123!", "Xyz123!")
    assert main(["cred", "set", "alvo", "--username", "ana"]) == 0
    assert prompts == ["Senha: ", "Confirme a senha: "]
    assert memory_credentials.get("alvo").password == "Xyz123!"

    assert main(["cred", "check", "alvo"]) == 0
    captured = capsys.readouterr()
    assert captured.out.splitlines() == [
        "Credencial 'alvo' gravada para o usuário 'ana'",
        "Credencial encontrada: usuário=ana",
    ]
    assert "Xyz123!" not in captured.out + captured.err


def test_cred_set_passwords_do_not_match(
    memory_credentials: MemoryCredentialProvider,
    typed_passwords: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    typed_passwords("Xyz123!", "outra")
    assert main(["cred", "set", "alvo", "--username", "ana"]) == 4
    assert capsys.readouterr().err == "Erro: As senhas não conferem\n"
    assert not memory_credentials.exists("alvo")


def test_cred_set_empty_password(
    memory_credentials: MemoryCredentialProvider,
    typed_passwords: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    prompts = typed_passwords("")
    assert main(["cred", "set", "alvo", "--username", "ana"]) == 4
    assert prompts == ["Senha: "]
    assert capsys.readouterr().err == "Erro: A senha não pode ser vazia\n"
    assert not memory_credentials.exists("alvo")


def test_cred_set_empty_username(
    memory_credentials: MemoryCredentialProvider, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["cred", "set", "alvo", "--username", " "]) == 4
    assert capsys.readouterr().err == "Erro: O usuário não pode ser vazio\n"


def test_cred_set_password_from_stdin(
    memory_credentials: MemoryCredentialProvider,
    typed_passwords: Callable[..., list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prompts = typed_passwords()
    monkeypatch.setattr(sys, "stdin", io.StringIO("Senha com espaço \r\nsegunda linha\n"))
    assert main(["cred", "set", "alvo", "--username", "ana", "--password-stdin"]) == 0
    assert prompts == []
    assert memory_credentials.get("alvo").password == "Senha com espaço "


@pytest.mark.parametrize("stdin", [io.StringIO(""), io.StringIO("\n"), None])
def test_cred_set_empty_stdin_password(
    memory_credentials: MemoryCredentialProvider,
    monkeypatch: pytest.MonkeyPatch,
    stdin: io.StringIO | None,
) -> None:
    monkeypatch.setattr(sys, "stdin", stdin)
    assert main(["cred", "set", "alvo", "--username", "ana", "--password-stdin"]) == 4
    assert not memory_credentials.exists("alvo")


def test_cred_parser_has_no_password_option(capsys: pytest.CaptureFixture[str]) -> None:
    parser = build_parser()
    commands = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    cred = commands.choices["cred"]
    cred_actions = next(a for a in cred._actions if isinstance(a, argparse._SubParsersAction))
    for name, subparser in cred_actions.choices.items():
        options = {option for action in subparser._actions for option in action.option_strings}
        assert "--password" not in options, name
    assert main(["cred", "set", "alvo", "--username", "ana", "--password", "x"]) == 2
    assert main(["cred", "set", "alvo", "--username", "ana", "--password"]) == 2


def test_cred_check_missing_returns_4(
    memory_credentials: MemoryCredentialProvider, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["cred", "check", "inexistente"]) == 4
    assert capsys.readouterr().err == (
        "Erro: Credencial 'inexistente' não encontrada no provider em memória\n"
    )


@pytest.mark.parametrize("reply", ["n", "", "sim", EOFError])
def test_cred_delete_without_yes_cancels(
    memory_credentials: MemoryCredentialProvider,
    answers: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
    reply: str | type[BaseException],
) -> None:
    memory_credentials.set("alvo", "ana", "Xyz123!")
    prompts = answers(reply)
    assert main(["cred", "delete", "alvo"]) == 0
    assert prompts == ["Remover a credencial 'alvo'? [s/N]: "]
    assert capsys.readouterr().out == "Operação cancelada.\n"
    assert memory_credentials.exists("alvo")


def test_cred_delete_confirmed(
    memory_credentials: MemoryCredentialProvider,
    answers: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    memory_credentials.set("alvo", "ana", "Xyz123!")
    answers("s")
    assert main(["cred", "delete", "alvo"]) == 0
    assert capsys.readouterr().out == "Credencial 'alvo' removida\n"
    assert not memory_credentials.exists("alvo")


def test_cred_delete_with_yes_does_not_prompt(
    memory_credentials: MemoryCredentialProvider, answers: Callable[..., list[str]]
) -> None:
    memory_credentials.set("alvo", "ana", "Xyz123!")
    prompts = answers()
    assert main(["cred", "delete", "alvo", "--yes"]) == 0
    assert prompts == []
    assert not memory_credentials.exists("alvo")


def test_cred_delete_missing_returns_4(
    memory_credentials: MemoryCredentialProvider, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["cred", "delete", "inexistente", "--yes"]) == 4
    assert capsys.readouterr().err.startswith("Erro: Credencial 'inexistente' não encontrada")


def test_cred_provider_option_selects_provider(
    typed_passwords: Callable[..., list[str]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for name in EnvCredentialProvider.env_names("rpa3003/demo/dev/portal"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    typed_passwords("x1y2z3", "x1y2z3")

    assert (
        main(["cred", "set", "rpa3003/demo/dev/portal", "--username", "ana", "--provider", "env"])
        == 0
    )
    assert os.environ["RPA3003_CRED_RPA3003_DEMO_DEV_PORTAL_USERNAME"] == "ana"
    assert os.environ["RPA3003_CRED_RPA3003_DEMO_DEV_PORTAL_PASSWORD"] == "x1y2z3"
    assert main(["cred", "check", "rpa3003/demo/dev/portal", "--provider", "ENV"]) == 0
    assert "Credencial encontrada: usuário=ana" in capsys.readouterr().out
    assert main(["cred", "delete", "rpa3003/demo/dev/portal", "--provider", "env", "--yes"]) == 0
    assert "RPA3003_CRED_RPA3003_DEMO_DEV_PORTAL_USERNAME" not in os.environ


def test_cred_invalid_provider_returns_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["cred", "check", "alvo", "--provider", "vault"]) == 2
    assert "Provider de credenciais inválido: 'vault'" in capsys.readouterr().err
