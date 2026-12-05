"""Helpers de teste para projetos RPA (RF-057), consumidos pelo `tests/conftest.py` do template.

Permitem testar funções, módulos auxiliares e steps de um projeto sem tocar nas pastas `logs/` e
`data/` reais, nas credenciais reais ou em sistemas externos. Não importa `pytest` (funciona com
qualquer runner) e importa somente `rpa_3003.core`.
"""

from __future__ import annotations

import dataclasses
import importlib
import os
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any, Final

from rpa_3003.core.config import (
    Environment,
    LogLevel,
    ProjectPaths,
    StrPath,
    reset_settings_cache,
)
from rpa_3003.core.credentials import MemoryCredentialProvider, set_default_provider
from rpa_3003.core.exceptions import StepLoadError
from rpa_3003.core.logger import (
    LoggerFactory,
    clear_secrets,
    get_logger,
    setup_logging,
    shutdown_logging,
)
from rpa_3003.core.workflow import (
    ExecutionContext,
    Orchestrator,
    WorkflowResult,
    WorkflowRunner,
    generate_run_id,
    load_steps,
)

TEST_USER: Final[str] = "teste"

__all__ = [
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

_PROJECT_MODULES: Final[tuple[str, ...]] = ("global_vars", "workflows")


def prepare_project_imports(project_root: StrPath) -> Path:
    """Insere a raiz absoluta do projeto em sys.path[0] (idempotente) e chama
    importlib.invalidate_caches(); permite `import global_vars` e `import workflows.<env>...`.
    Retorna a raiz absoluta."""
    root = Path(project_root).resolve()
    entry = str(root)
    if not sys.path or sys.path[0] != entry:
        while entry in sys.path:
            sys.path.remove(entry)
        sys.path.insert(0, entry)
    importlib.invalidate_caches()
    return root


def env_from_environment(default: Environment = Environment.DEV) -> Environment:
    """Environment.from_value(os.environ['RPA3003_ENV']) se definida e não vazia; senão default."""
    value = os.environ.get("RPA3003_ENV", "")
    if not value.strip():
        return default
    return Environment.from_value(value)


def build_test_context(
    project_root: StrPath,
    *,
    runtime_dir: StrPath,
    env: Environment = Environment.DEV,
    user: str = TEST_USER,
    extra_args: Sequence[str] | None = None,
    shared: Mapping[str, Any] | None = None,
    log_level: LogLevel = "DEBUG",
) -> ExecutionContext:
    """1. prepare_project_imports(project_root).
    2. paths = dataclasses.replace(ProjectPaths.from_root(project_root), logs=rt/'logs',
       data=rt/'data', input=rt/'data'/'input', output=rt/'data'/'output', temp=rt/'data'/'temp'),
       com rt = Path(runtime_dir).resolve(); paths.ensure_runtime_dirs().
    3. setup_logging(paths.logs, user=user, level=log_level, file_prefix=paths.name, console=False).
    4. Retorna ExecutionContext(project_name=paths.name, env=env, paths=paths, user=user,
       run_id=generate_run_id(), started_at=datetime.now(), logger=get_logger(),
       extra_args=list(extra_args or []), shared=dict(shared or {})).
    Nunca grava nas pastas logs/ e data/ reais do projeto."""
    prepare_project_imports(project_root)
    runtime = Path(runtime_dir).resolve()
    data = runtime / "data"
    paths = dataclasses.replace(
        ProjectPaths.from_root(project_root),
        logs=runtime / "logs",
        data=data,
        input=data / "input",
        output=data / "output",
        temp=data / "temp",
    )
    paths.ensure_runtime_dirs()
    setup_logging(paths.logs, user=user, level=log_level, file_prefix=paths.name, console=False)
    return ExecutionContext(
        project_name=paths.name,
        env=Environment.from_value(env),
        paths=paths,
        user=user,
        run_id=generate_run_id(),
        started_at=datetime.now(),
        logger=get_logger(),
        extra_args=list(extra_args or []),
        shared=dict(shared or {}),
    )


def load_step(project_root: StrPath, env: Environment, name: str) -> ModuleType:
    """prepare_project_imports e importlib.import_module(f'workflows.{env}.{name}').
    `name` pode ser um step, o on_error ou qualquer módulo auxiliar do ambiente. Retorna o
    próprio módulo (sem o Proxy `Step`): o teste chama `run(context, ...)` diretamente.
    ImportError → StepLoadError com `from exc`."""
    prepare_project_imports(project_root)
    module_name = f"workflows.{Environment.from_value(env).value}.{name}"
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        raise StepLoadError(
            f"Falha ao carregar step '{module_name}': {type(exc).__name__}: {exc}"
        ) from exc


def run_test_workflow(
    project_root: StrPath,
    orchestrate: Orchestrator,
    *,
    runtime_dir: StrPath,
    env: Environment = Environment.DEV,
    user: str = TEST_USER,
    extra_args: Sequence[str] | None = None,
) -> WorkflowResult:
    """build_test_context(...), steps = load_steps(ctx) e
    WorkflowRunner(ctx, orchestrate, steps).run(). `orchestrate` é a função do main.py do
    projeto (`from main import orchestrate`). Não adquire ProjectLock e não chama
    shutdown_logging (use read_test_logs para ler os logs)."""
    context = build_test_context(
        project_root, runtime_dir=runtime_dir, env=env, user=user, extra_args=extra_args
    )
    return WorkflowRunner(context, orchestrate, load_steps(context)).run()


@contextmanager
def use_memory_credentials(
    initial: Mapping[str, tuple[str, str]] | None = None,
) -> Iterator[MemoryCredentialProvider]:
    """Cria MemoryCredentialProvider(dict(initial or {})), registra com set_default_provider e,
    ao sair (inclusive com exceção), chama set_default_provider(None) e clear_secrets()."""
    provider = MemoryCredentialProvider(dict(initial or {}))
    set_default_provider(provider)
    try:
        yield provider
    finally:
        set_default_provider(None)
        clear_secrets()


def read_test_logs(context: ExecutionContext) -> list[str]:
    """shutdown_logging() e retorna as linhas (UTF-8) de todos os *.log de context.paths.logs,
    em ordem de nome de arquivo."""
    shutdown_logging()
    lines: list[str] = []
    for log_file in sorted(context.paths.logs.glob("*.log")):
        lines.extend(log_file.read_text(encoding="utf-8").splitlines())
    return lines


def reset_test_state() -> None:
    """LoggerFactory.instance().reset(); reset_settings_cache(); set_default_provider(None);
    clear_secrets(); remove de sys.modules 'global_vars', 'workflows' e toda chave iniciada
    por 'workflows.' (evita vazamento de estado entre testes e entre ambientes)."""
    LoggerFactory.instance().reset()
    reset_settings_cache()
    set_default_provider(None)
    clear_secrets()
    for module_name in list(sys.modules):
        if module_name in _PROJECT_MODULES or module_name.startswith("workflows."):
            del sys.modules[module_name]
