"""Testes de `rpa_3003/testing.py` (RF-057), sobre um projeto mínimo criado em `tmp_path` e
sobre um projeto gerado pelo template `example` (`tmp_project`).
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from rpa_3003 import testing
from rpa_3003.core import workflow as workflow_module
from rpa_3003.core.config import Environment, get_settings
from rpa_3003.core.credentials import (
    EnvCredentialProvider,
    MemoryCredentialProvider,
    get_credential,
    get_credential_provider,
    set_default_provider,
)
from rpa_3003.core.exceptions import ConfigError, StepLoadError
from rpa_3003.core.logger import LoggerFactory, get_logger, register_secret, setup_logging
from rpa_3003.core.workflow import Orchestrator, RunStatus
from rpa_3003.testing import (
    TEST_USER,
    build_test_context,
    env_from_environment,
    load_step,
    prepare_project_imports,
    read_test_logs,
    reset_test_state,
    run_test_workflow,
    use_memory_credentials,
)

LOG_LINE_REGEX = re.compile(
    r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] "
    r"\[(TRACE|DEBUG|INFO|SUCCESS|WARNING|ERROR|CRITICAL)\] "
    r"\[[^\[\]]+\.py\] \[\d+\] \[[^\[\]\r\n]+\] .*$"
)

REPORT_STEP = "processa_dados"
REPORT_SOURCE = '''"""Step que grava um relatório em data/output e devolve o caminho."""

from __future__ import annotations

import json
from pathlib import Path


def run(context):
    destino = Path(context.paths.output, f"relatorio_{context.run_id}.json")
    destino.write_text(json.dumps({"ambiente": context.env.value}), encoding="utf-8")
    context.logger.success("Relatório gerado: {}", destino)
    return destino
'''

MakeProject = Callable[..., Path]
LoadOrchestrate = Callable[[Path], Orchestrator]


@pytest.fixture
def project(make_project: MakeProject) -> Path:
    return make_project(
        files={
            f"workflows/dev/{REPORT_STEP}.py": REPORT_SOURCE,
            f"workflows/prd/{REPORT_STEP}.py": REPORT_SOURCE,
            "workflows/dev/calculos.py": (
                "def aplicar_desconto(valor: float, taxa: float) -> float:\n"
                "    return round(valor * (1 - taxa), 2)\n"
            ),
        }
    )


def _tree(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def test_test_user_constant_and_exports() -> None:
    assert TEST_USER == "teste"
    assert testing.__all__ == [
        "TEST_USER",
        "build_test_context",
        "env_from_environment",
        "load_step",
        "prepare_project_imports",
        "read_test_logs",
        "reset_test_state",
        "run_test_workflow",
        "use_memory_credentials",
    ]


def test_prepare_project_imports_is_idempotent(project: Path) -> None:
    root = prepare_project_imports(project)
    prepare_project_imports(str(project))
    assert root == project.resolve()
    assert sys.path[0] == str(root)
    assert sys.path.count(str(root)) == 1
    import global_vars

    assert global_vars.PROJECT_NAME == "demo_proj"


def test_prepare_project_imports_moves_root_to_front(project: Path) -> None:
    sys.path.append(str(project.resolve()))
    prepare_project_imports(project)
    assert sys.path[0] == str(project.resolve())
    assert sys.path.count(str(project.resolve())) == 1


def test_build_test_context_redirects_runtime_dirs(project: Path, tmp_path: Path) -> None:
    runtime = tmp_path / "rt"
    context = build_test_context(
        project, runtime_dir=runtime, env=Environment.PRD, extra_args=["--x"], shared={"a": 1}
    )
    for directory in (
        context.paths.logs,
        context.paths.data,
        context.paths.input,
        context.paths.output,
        context.paths.temp,
    ):
        assert directory.is_relative_to(runtime.resolve())
        assert directory.is_dir()
    assert context.paths.root == project.resolve()
    assert context.paths.workflows == project.resolve() / "workflows"
    assert context.paths.main_py == project.resolve() / "main.py"
    assert context.paths.global_vars_py == project.resolve() / "global_vars.py"
    assert context.project_name == "demo_proj"
    assert context.env is Environment.PRD
    assert context.user == TEST_USER
    assert context.extra_args == ["--x"]
    assert context.shared == {"a": 1}
    assert context.logger is get_logger()
    assert re.match(r"^\d{8}-\d{6}-[0-9a-f]{6}$", context.run_id)


def test_step_run_with_test_context_never_touches_project_dirs(
    project: Path, tmp_path: Path
) -> None:
    before = (_tree(project / "logs"), _tree(project / "data"))
    context = build_test_context(project, runtime_dir=tmp_path / "rt")
    load_step(project, Environment.DEV, "prepara_ambiente").run(context)
    destino = load_step(project, Environment.DEV, REPORT_STEP).run(context)
    read_test_logs(context)
    assert Path(destino).is_relative_to((tmp_path / "rt").resolve())
    assert (_tree(project / "logs"), _tree(project / "data")) == before


def test_read_test_logs_returns_conformant_lines(project: Path, tmp_path: Path) -> None:
    context = build_test_context(project, runtime_dir=tmp_path / "rt")
    context.logger.debug("debug habilitado no teste")
    load_step(project, Environment.DEV, REPORT_STEP).run(context)
    lines = read_test_logs(context)
    assert lines
    assert all(LOG_LINE_REGEX.match(line) for line in lines)
    assert all(f"[{TEST_USER}]" in line for line in lines)
    assert any("[DEBUG]" in line for line in lines)
    assert any("Relatório gerado" in line for line in lines)


def test_build_test_context_writes_nothing_to_console(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    context = build_test_context(project, runtime_dir=tmp_path / "rt")
    context.logger.info("somente no arquivo")
    read_test_logs(context)
    assert capsys.readouterr().err == ""


def test_load_step_per_env_and_auxiliary_module(project: Path) -> None:
    module = load_step(project, Environment.PRD, REPORT_STEP)
    assert module.__name__ == f"workflows.prd.{REPORT_STEP}"
    assert Path(str(module.__file__)).parent == project.resolve() / "workflows" / "prd"
    calculos = load_step(project, Environment.DEV, "calculos")
    assert calculos.aplicar_desconto(100.0, 0.1) == 90.0


def test_load_step_returns_the_raw_module(make_project: MakeProject) -> None:
    root = make_project(files={"workflows/dev/constantes.py": "VALOR = 1\n"})
    assert load_step(root, Environment.DEV, "constantes").VALOR == 1
    step = load_step(root, Environment.DEV, "prepara_ambiente")
    assert step.__name__ == "workflows.dev.prepara_ambiente"
    assert callable(step.run)


def test_load_step_missing_module_raises_from_import_error(project: Path) -> None:
    with pytest.raises(StepLoadError) as info:
        load_step(project, Environment.DEV, "inexistente")
    assert "workflows.dev.inexistente" in str(info.value)
    assert isinstance(info.value.__cause__, ImportError)


@pytest.mark.parametrize(
    ("value", "expected"), [("prd", Environment.PRD), ("DEV", Environment.DEV)]
)
def test_env_from_environment_reads_variable(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: Environment
) -> None:
    monkeypatch.setenv("RPA3003_ENV", value)
    assert env_from_environment() is expected


def test_env_from_environment_default(monkeypatch: pytest.MonkeyPatch) -> None:
    assert env_from_environment() is Environment.DEV
    assert env_from_environment(Environment.PRD) is Environment.PRD
    monkeypatch.setenv("RPA3003_ENV", "  ")
    assert env_from_environment() is Environment.DEV


def test_env_from_environment_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RPA3003_ENV", "hml")
    with pytest.raises(ConfigError, match="Ambiente inválido: 'hml'"):
        env_from_environment()


def test_use_memory_credentials_inside_and_after(project: Path, tmp_path: Path) -> None:
    with use_memory_credentials({"t": ("u", "s3nh4")}) as provider:
        assert isinstance(provider, MemoryCredentialProvider)
        cred = get_credential("t")
        assert (cred.username, cred.password) == ("u", "s3nh4")
        assert get_credential_provider("env") is provider
    assert isinstance(get_credential_provider("env"), EnvCredentialProvider)
    setup_logging(tmp_path / "logs", console=False)
    get_logger().info("s3nh4")
    LoggerFactory.instance().shutdown()
    [log_file] = list((tmp_path / "logs").glob("*.log"))
    assert "s3nh4" in log_file.read_text(encoding="utf-8")  # segredos limpos ao sair do bloco


def test_use_memory_credentials_restores_on_exception() -> None:
    with pytest.raises(RuntimeError), use_memory_credentials():
        raise RuntimeError("falha no teste")
    assert isinstance(get_credential_provider("env"), EnvCredentialProvider)


def test_run_test_workflow_succeeds_without_lock(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_orchestrate: LoadOrchestrate,
) -> None:
    def forbidden(self: object) -> None:
        raise AssertionError("run_test_workflow não deve adquirir o ProjectLock")

    monkeypatch.setattr(workflow_module.ProjectLock, "acquire", forbidden)
    result = run_test_workflow(
        project, load_orchestrate(project), runtime_dir=tmp_path / "rt", env=Environment.PRD
    )
    assert result.status is RunStatus.SUCCESS
    assert result.exit_code == 0
    assert result.env is Environment.PRD
    assert not list(project.glob(".rpa3003_*.lock"))
    assert list((tmp_path / "rt" / "data" / "output").glob("relatorio_*.json"))
    assert LoggerFactory.instance().is_configured is True  # sem shutdown_logging


def test_run_test_workflow_reports_failures_and_calls_on_error(
    make_project: MakeProject, tmp_path: Path, load_orchestrate: LoadOrchestrate
) -> None:
    failing = "def run(context):\n    raise ValueError('quebrou')\n"
    on_error = (
        "from pathlib import Path\n\n\n"
        "def run(context):\n"
        "    Path(context.paths.output, 'falha.txt').write_text(context.failed_step)\n"
    )
    root = make_project(
        files={f"workflows/dev/{REPORT_STEP}.py": failing, "workflows/dev/on_error.py": on_error}
    )
    result = run_test_workflow(
        root, load_orchestrate(root), runtime_dir=tmp_path / "rt", extra_args=["--a"]
    )
    assert result.status is RunStatus.SYSTEM_ERROR
    assert result.failed_step == REPORT_STEP
    assert (tmp_path / "rt" / "data" / "output" / "falha.txt").read_text() == REPORT_STEP
    assert not (root / "data" / "output" / "falha.txt").exists()


def test_reset_test_state_clears_everything(project: Path, tmp_path: Path) -> None:
    build_test_context(project, runtime_dir=tmp_path / "rt")
    load_step(project, Environment.DEV, "prepara_ambiente")
    import global_vars  # noqa: F401

    settings = get_settings()
    set_default_provider(MemoryCredentialProvider())
    register_secret("segredo_teste")
    reset_test_state()
    assert LoggerFactory.instance().is_configured is False
    assert get_settings() is not settings
    assert isinstance(get_credential_provider("env"), EnvCredentialProvider)
    assert not any(
        name in ("global_vars", "workflows") or name.startswith("workflows.")
        for name in sys.modules
    )
    setup_logging(tmp_path / "audit", console=False)
    get_logger().info("segredo_teste")
    LoggerFactory.instance().shutdown()
    [log_file] = list((tmp_path / "audit").glob("*.log"))
    assert "segredo_teste" in log_file.read_text(encoding="utf-8")


def test_import_does_not_load_pytest() -> None:
    code = "import sys, rpa_3003.testing; print('pytest' in sys.modules)"
    completed = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert completed.stdout.strip() == "False"


# --- projeto recém-criado pelo template `example` (RF-057) --------------------------------


def _snapshot(directory: Path) -> dict[str, bytes]:
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def test_template_gera_relatorio_never_touches_project_dirs(
    tmp_project: Path, tmp_path: Path
) -> None:
    before = (_snapshot(tmp_project / "logs"), _snapshot(tmp_project / "data"))
    context = build_test_context(tmp_project, runtime_dir=tmp_path / "rt")
    load_step(tmp_project, Environment.DEV, "prepara_ambiente").run(context)
    report = load_step(tmp_project, Environment.DEV, "gera_relatorio").run(context)
    lines = read_test_logs(context)
    assert report.is_relative_to((tmp_path / "rt").resolve())
    assert any("Relatório gerado:" in line for line in lines)
    assert (_snapshot(tmp_project / "logs"), _snapshot(tmp_project / "data")) == before


def test_template_load_step_prd_returns_raw_module(tmp_project: Path) -> None:
    module = load_step(tmp_project, Environment.PRD, "gera_relatorio")
    assert module.__name__ == "workflows.prd.gera_relatorio"
    assert (
        Path(module.__file__ or "").resolve()
        == (tmp_project / "workflows" / "prd" / "gera_relatorio.py").resolve()
    )
    assert callable(module.run)


@pytest.mark.parametrize("env", list(Environment))
def test_template_run_test_workflow_succeeds_without_lock(
    tmp_project: Path, tmp_path: Path, env: Environment, load_orchestrate: LoadOrchestrate
) -> None:
    result = run_test_workflow(
        tmp_project, load_orchestrate(tmp_project), runtime_dir=tmp_path / "rt", env=env
    )
    assert result.status is RunStatus.SUCCESS
    assert result.exit_code == 0
    assert not list(tmp_project.glob(".rpa3003_*.lock"))
    assert len(list((tmp_path / "rt" / "data" / "output").glob("relatorio_*.json"))) == 1
    assert _snapshot(tmp_project / "data") == {
        "input/.gitkeep": b"",
        "output/.gitkeep": b"",
        "temp/.gitkeep": b"",
    }
