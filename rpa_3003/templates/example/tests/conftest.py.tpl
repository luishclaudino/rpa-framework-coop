"""Fixtures de teste do projeto ${project_name}.

Execute com `rpa3003 test ${project_name}` (steps de dev) ou
`rpa3003 test ${project_name} --env prd` (os mesmos testes contra os steps de prd).
Arquivos de entrada para os testes ficam em tests/fixtures/.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest

from rpa_3003.core.config import Environment
from rpa_3003.core.credentials import MemoryCredentialProvider
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.testing import (
    build_test_context,
    env_from_environment,
    load_step,
    prepare_project_imports,
    reset_test_state,
    use_memory_credentials,
)

PROJECT_ROOT: Path = Path(__file__).resolve().parents[1]
FIXTURES_DIR: Path = PROJECT_ROOT / "tests" / "fixtures"

prepare_project_imports(PROJECT_ROOT)  # habilita `import global_vars`, `main` e `workflows...`


@pytest.fixture
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES_DIR


@pytest.fixture
def project_env() -> Environment:
    """Ambiente sob teste: RPA3003_ENV (definido por `rpa3003 test --env`) ou dev."""
    return env_from_environment()


@pytest.fixture
def context(tmp_path: Path, project_env: Environment) -> ExecutionContext:
    """Contexto isolado: logs/ e data/ dentro de tmp_path, nunca nas pastas reais do projeto."""
    return build_test_context(PROJECT_ROOT, runtime_dir=tmp_path, env=project_env)


@pytest.fixture
def step(project_env: Environment) -> Callable[[str], ModuleType]:
    """Importa um step ou módulo auxiliar do ambiente sob teste: step("gera_relatorio")."""
    return lambda name: load_step(PROJECT_ROOT, project_env, name)


@pytest.fixture
def credentials() -> Iterator[MemoryCredentialProvider]:
    """Credenciais em memória; o Gerenciador de Credenciais real nunca é acessado."""
    with use_memory_credentials() as provider:
        yield provider


@pytest.fixture(autouse=True)
def _isolate_framework_state() -> Iterator[None]:
    yield
    reset_test_state()
