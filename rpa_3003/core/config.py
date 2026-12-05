"""Ambientes, configuração do framework, caminhos de projeto e validação estrutural.

A configuração **do framework** vem de variáveis de ambiente com prefixo `RPA3003_`
(`FrameworkSettings`, carregada uma única vez por `get_settings`). A configuração **do projeto**
fica exclusivamente no `global_vars.py` de cada projeto (P-15).
"""

from __future__ import annotations

import ast
import functools
import keyword
import os
import re
import sys
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Literal, TypeAlias

from pydantic import ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from rpa_3003.core.exceptions import ConfigError, InvalidProjectNameError, ProjectNotFoundError

__all__ = [
    "ON_ERROR_STEP",
    "PROJECT_NAME_PATTERN",
    "RUNTIME_DIRS",
    "STEPS_PARAMETER",
    "STEP_NAME_PATTERN",
    "Environment",
    "FrameworkSettings",
    "LogLevel",
    "ProjectPaths",
    "StrPath",
    "find_projects",
    "find_step_names",
    "get_settings",
    "reset_settings_cache",
    "resolve_project_root",
    "resolve_projects_dir",
    "validate_project_name",
    "validate_project_structure",
]

# `TypeAlias` (e não `type X = ...`) é a forma contratual do PRD (§7.7.3) e mantém os aliases
# utilizáveis em tempo de execução (pydantic, `cast`).
StrPath: TypeAlias = str | os.PathLike[str]  # noqa: UP040 - forma contratual do PRD
LogLevel: TypeAlias = Literal[  # noqa: UP040 - forma contratual do PRD
    "TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"
]

STEP_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]*$")
ON_ERROR_STEP: Final[str] = "on_error"  # único step de nome fixo (P-38), chamado pelo framework
STEPS_PARAMETER: Final[str] = "steps"  # nome obrigatório do 2º parâmetro de orchestrate (P-37)
PROJECT_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]{2,49}$")
RUNTIME_DIRS: Final[tuple[str, ...]] = ("logs", "data/input", "data/output", "data/temp")

_ENV_PREFIX: Final[str] = "RPA3003_"
_CREDENTIAL_PROVIDERS: Final[tuple[str, ...]] = ("env", "memory", "windows")
_STEP_NAME_RULE: Final[str] = "use letras minúsculas, dígitos e '_', começando por letra"


class Environment(StrEnum):
    """Ambientes de execução de um projeto."""

    DEV = "dev"
    PRD = "prd"

    @classmethod
    def from_value(cls, value: str | Environment) -> Environment:
        """Converte (case-insensitive, com strip). Valor inválido → ConfigError
        `Ambiente inválido: '<valor>'. Valores aceitos: dev, prd`."""
        if isinstance(value, Environment):
            return value
        normalized = str(value).strip().lower()
        for member in cls:
            if member.value == normalized:
                return member
        accepted = ", ".join(member.value for member in cls)
        raise ConfigError(f"Ambiente inválido: '{value}'. Valores aceitos: {accepted}")


class FrameworkSettings(BaseSettings):
    """Configurações do framework lidas de variáveis de ambiente `RPA3003_*`."""

    model_config = SettingsConfigDict(env_prefix="RPA3003_", case_sensitive=False, extra="ignore")

    projects_dir: Path = Path("projects")
    env: Environment | None = None
    log_level: LogLevel = "INFO"
    console_log: bool = True
    stdlib_log_level: LogLevel = "WARNING"
    drivers_dir: Path | None = None
    credential_provider: Literal["windows", "env", "memory"] | None = None
    timezone: str = "America/Sao_Paulo"

    @field_validator("env", mode="before")
    @classmethod
    def _normalize_env(cls, value: Any) -> Any:  # noqa: ANN401 - valor bruto do pydantic
        """Aceita o ambiente sem diferenciar maiúsculas; vazio equivale a não definido."""
        if isinstance(value, str):
            if not value.strip():
                return None
            try:
                return Environment.from_value(value)
            except ConfigError as exc:
                raise ValueError(str(exc)) from exc
        return value

    @field_validator("log_level", "stdlib_log_level", mode="before")
    @classmethod
    def _normalize_level(cls, value: Any) -> Any:  # noqa: ANN401 - valor bruto do pydantic
        """Aceita o nível de log sem diferenciar maiúsculas."""
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("credential_provider", mode="before")
    @classmethod
    def _normalize_provider(cls, value: Any) -> Any:  # noqa: ANN401 - valor bruto do pydantic
        """Normaliza o nome do provider; nome desconhecido gera a mensagem padrão."""
        if not isinstance(value, str):
            return value
        normalized = value.strip().lower()
        if not normalized:
            return None
        if normalized not in _CREDENTIAL_PROVIDERS:
            accepted = ", ".join(_CREDENTIAL_PROVIDERS)
            raise ValueError(
                f"Provider de credenciais inválido: '{value}'. Valores aceitos: {accepted}"
            )
        return normalized

    @field_validator("drivers_dir", mode="before")
    @classmethod
    def _empty_path_is_none(cls, value: Any) -> Any:  # noqa: ANN401 - valor bruto do pydantic
        """Variável definida como texto vazio equivale a não definida."""
        if isinstance(value, str) and not value.strip():
            return None
        return value


def _describe_validation_error(exc: ValidationError) -> str:
    """Monta a mensagem de `ConfigError` citando a variável de ambiente de cada campo inválido."""
    parts: list[str] = []
    for error in exc.errors():
        field_name = str(error["loc"][0]) if error["loc"] else "?"
        variable = f"{_ENV_PREFIX}{field_name.upper()}"
        if error["type"] == "value_error" and "error" in error.get("ctx", {}):
            detail = str(error["ctx"]["error"])
        else:
            detail = error["msg"]
        parts.append(f"{variable}: {detail}")
    return "Configuração inválida do framework: " + "; ".join(parts)


@functools.cache
def get_settings() -> FrameworkSettings:
    """Retorna a instância única (decorada com functools.cache). Erro de validação do
    pydantic → ConfigError com o nome da variável inválida."""
    try:
        return FrameworkSettings()
    except ValidationError as exc:
        raise ConfigError(_describe_validation_error(exc)) from exc


def reset_settings_cache() -> None:
    """Limpa o cache de get_settings (uso em testes)."""
    get_settings.cache_clear()


@dataclass(frozen=True, slots=True)
class ProjectPaths:
    """Fonte única dos caminhos absolutos de um projeto (RF-002)."""

    root: Path
    workflows: Path
    logs: Path
    data: Path
    input: Path
    output: Path
    temp: Path
    main_py: Path
    global_vars_py: Path

    @classmethod
    def from_root(cls, root: StrPath) -> ProjectPaths:
        """Monta todos os caminhos absolutos a partir de `Path(root).resolve()`:
        workflows=root/'workflows', logs=root/'logs', data=root/'data',
        input=data/'input', output=data/'output', temp=data/'temp',
        main_py=root/'main.py', global_vars_py=root/'global_vars.py'."""
        base = Path(root).resolve()
        data = base / "data"
        return cls(
            root=base,
            workflows=base / "workflows",
            logs=base / "logs",
            data=data,
            input=data / "input",
            output=data / "output",
            temp=data / "temp",
            main_py=base / "main.py",
            global_vars_py=base / "global_vars.py",
        )

    @property
    def name(self) -> str:
        """Nome do projeto (= root.name)."""
        return self.root.name

    def env_workflow_dir(self, env: Environment) -> Path:
        """workflows/<env>."""
        return self.workflows / Environment.from_value(env).value

    def step_file(self, env: Environment, step: str) -> Path:
        """workflows/<env>/<step>.py; `step` deve casar com STEP_NAME_PATTERN, senão ConfigError
        `Nome de step inválido: '<step>' (use letras minúsculas, dígitos e '_', começando por
        letra)`."""
        if not STEP_NAME_PATTERN.fullmatch(step):
            raise ConfigError(f"Nome de step inválido: '{step}' ({_STEP_NAME_RULE})")
        return self.env_workflow_dir(env) / f"{step}.py"

    def lock_file(self, env: Environment) -> Path:
        """root/'.rpa3003_<env>.lock'."""
        return self.root / f".rpa3003_{Environment.from_value(env).value}.lock"

    def ensure_runtime_dirs(self) -> None:
        """Cria (parents=True, exist_ok=True) os diretórios self.logs, self.input, self.output e
        self.temp (usa os atributos, e não RUNTIME_DIRS, para respeitar caminhos redirecionados
        por rpa_3003.testing)."""
        for directory in (self.logs, self.input, self.output, self.temp):
            directory.mkdir(parents=True, exist_ok=True)


def validate_project_name(name: str) -> str:
    """Valida conforme RF-004; retorna o nome; senão InvalidProjectNameError com a regra violada:
    'deve casar com ^[a-z][a-z0-9_]{2,49}$', 'é palavra reservada do Python' ou
    'conflita com módulo da biblioteca padrão'."""
    if not PROJECT_NAME_PATTERN.fullmatch(name):
        rule = f"deve casar com {PROJECT_NAME_PATTERN.pattern}"
    elif keyword.iskeyword(name):
        rule = "é palavra reservada do Python"
    elif name in sys.stdlib_module_names:
        rule = "conflita com módulo da biblioteca padrão"
    else:
        return name
    raise InvalidProjectNameError(f"Nome de projeto inválido '{name}': {rule}")


def resolve_projects_dir(projects_dir: StrPath | None = None) -> Path:
    """Argumento explícito > get_settings().projects_dir; resolvido para absoluto a partir do
    CWD."""
    chosen = Path(projects_dir) if projects_dir is not None else get_settings().projects_dir
    return chosen.resolve()


def resolve_project_root(name: str, projects_dir: StrPath | None = None) -> Path:
    """Retorna <projects_dir>/<name> absoluto; diretório inexistente → ProjectNotFoundError
    `Projeto '<name>' não encontrado em <projects_dir>`."""
    base = resolve_projects_dir(projects_dir)
    root = base / name
    if not root.is_dir():
        raise ProjectNotFoundError(f"Projeto '{name}' não encontrado em {base}")
    return root


def find_projects(projects_dir: StrPath | None = None) -> list[str]:
    """Nomes (ordenados) dos subdiretórios que contêm main.py; diretório inexistente → []."""
    base = resolve_projects_dir(projects_dir)
    if not base.is_dir():
        return []
    return sorted(
        entry.name for entry in base.iterdir() if entry.is_dir() and (entry / "main.py").is_file()
    )


_REQUIRED_ITEMS: Final[tuple[tuple[str, bool], ...]] = (
    ("workflows/__init__.py", False),
    ("workflows/dev/__init__.py", False),
    ("workflows/prd/__init__.py", False),
    ("logs/", True),
    ("data/", True),
    ("main.py", False),
    ("global_vars.py", False),
)


def _parse_module(path: Path, rel: str) -> tuple[ast.Module | None, str | None]:
    """Lê e analisa um módulo com `ast` (sem importar): (árvore, None) ou (None, problema)."""
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"{rel}: não foi possível ler o arquivo: {exc}"
    try:
        return ast.parse(source, filename=rel), None
    except (SyntaxError, ValueError) as exc:
        line = getattr(exc, "lineno", None) or 1
        detail = getattr(exc, "msg", None) or str(exc)
        return None, f"{rel}: erro de sintaxe na linha {line}: {detail}"


def _step_names_in(tree: ast.Module) -> list[str]:
    """Atributos de `steps.<nome>`, sem repetição, na ordem de aparição (linha, coluna)."""
    accesses = sorted(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == STEPS_PARAMETER
        ),
        key=lambda node: (node.lineno, node.col_offset),
    )
    return list(dict.fromkeys(node.attr for node in accesses))


def find_step_names(main_py: StrPath) -> list[str]:
    """Steps chamados pelo main.py, por análise estática (ast, sem importar): o atributo de
    cada acesso `steps.<nome>` (ast.Attribute sobre ast.Name com id == STEPS_PARAMETER), sem
    repetição, na ordem de aparição no código (linha, coluna). Não valida os nomes.
    Arquivo ilegível → ConfigError '<arquivo>: não foi possível ler o arquivo: <erro>';
    erro de sintaxe → ConfigError '<arquivo>: erro de sintaxe na linha <n>: <msg>'."""
    path = Path(main_py)
    tree, problem = _parse_module(path, str(path))
    if tree is None:
        raise ConfigError(problem or f"{path}: não foi possível analisar o arquivo")
    return _step_names_in(tree)


def _main_py_problems(names: list[str]) -> list[str]:
    """Problemas dos nomes de steps chamados no main.py."""
    if not names:
        return ["main.py: nenhum step chamado (use steps.<nome>.run(context, ...))"]
    problems: list[str] = []
    for name in names:
        if name == ON_ERROR_STEP:
            problems.append(
                f"main.py: '{ON_ERROR_STEP}' é chamado automaticamente pelo framework; "
                "não o chame em main.py"
            )
        elif not STEP_NAME_PATTERN.fullmatch(name):
            problems.append(f"main.py: nome de step inválido '{name}' ({_STEP_NAME_RULE})")
    return problems


def _check_run_function(path: Path, rel: str, *, on_error: bool) -> str | None:
    """Analisa o `run` de um step (ou do on_error) com `ast` e retorna o problema, se houver."""
    tree, problem = _parse_module(path, rel)
    if tree is None:
        return problem
    run_defs = [
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "run"
    ]
    if not run_defs:
        return f"{rel}: função 'run(context)' não encontrada"
    arguments = run_defs[-1].args
    positional = len(arguments.posonlyargs) + len(arguments.args)
    if on_error:
        if positional != 1:
            return f"{rel}: função 'run' deve receber exatamente 1 parâmetro (context)"
    elif positional == 0 and arguments.vararg is None:
        return f"{rel}: função 'run' deve receber 'context' como primeiro parâmetro"
    return None


def validate_project_structure(root: StrPath, *, env: Environment | None = None) -> list[str]:
    """Valida estrutura (RF-003) sem importar código. Retorna lista de problemas, cada um
    no formato '<caminho_relativo_posix>: <descrição>', nesta ordem:
    1. Itens obrigatórios: '<rel>: ausente' para cada um inexistente entre workflows/__init__.py,
       workflows/dev/__init__.py, workflows/prd/__init__.py, logs/, data/, main.py e
       global_vars.py.
    2. main.py (se existir), com os nomes de find_step_names (main.py ausente, ilegível ou com
       erro de sintaxe → nenhum nome; a etapa 3 verifica só o on_error.py):
      - 'main.py: erro de sintaxe na linha <n>: <msg>' ou 'main.py: não foi possível ler o
        arquivo: <erro>';
      - 'main.py: nenhum step chamado (use steps.<nome>.run(context, ...))';
      - "main.py: nome de step inválido '<nome>' (use letras minúsculas, dígitos e '_',
        começando por letra)";
      - "main.py: 'on_error' é chamado automaticamente pelo framework; não o chame em main.py".
    3. Para cada ambiente validado (`env` ou, se None, dev e prd, nessa ordem) e cada step
       válido de main.py, em workflows/<env>/<nome>.py:
      - '<rel>: ausente';
      - '<rel>: erro de sintaxe na linha <n>: <msg>' (via ast.parse) ou
        '<rel>: não foi possível ler o arquivo: <erro>';
      - "<rel>: função 'run(context)' não encontrada" se não houver `def run` no nível do módulo;
      - "<rel>: função 'run' deve receber 'context' como primeiro parâmetro" se `run` não tiver
        parâmetro posicional (posonlyargs + args vazios e sem *args).
       Em seguida, se workflows/<env>/on_error.py existir: as mesmas verificações de leitura,
       sintaxe e `def run`, e "<rel>: função 'run' deve receber exatamente 1 parâmetro
       (context)" se posonlyargs + args ≠ 1.
    Ignora módulos auxiliares não chamados, .deploy_backups/, workflows/.prd_staging_* e
    tests/ (opcional)."""
    base = Path(root)
    problems: list[str] = []
    for rel, is_dir in _REQUIRED_ITEMS:
        path = base / rel
        if not (path.is_dir() if is_dir else path.is_file()):
            problems.append(f"{rel}: ausente")

    names: list[str] = []
    main_py = base / "main.py"
    if main_py.is_file():
        tree, problem = _parse_module(main_py, "main.py")
        if tree is None:
            problems.append(problem or "main.py: não foi possível analisar o arquivo")
        else:
            names = _step_names_in(tree)
            problems.extend(_main_py_problems(names))
    valid_names = [
        name for name in names if name != ON_ERROR_STEP and STEP_NAME_PATTERN.fullmatch(name)
    ]

    environments = [Environment.from_value(env)] if env is not None else list(Environment)
    for environment in environments:
        for name in valid_names:
            rel = f"workflows/{environment.value}/{name}.py"
            path = base / rel
            if not path.is_file():
                problems.append(f"{rel}: ausente")
                continue
            step_problem = _check_run_function(path, rel, on_error=False)
            if step_problem is not None:
                problems.append(step_problem)
        rel = f"workflows/{environment.value}/{ON_ERROR_STEP}.py"
        path = base / rel
        if path.is_file():
            on_error_problem = _check_run_function(path, rel, on_error=True)
            if on_error_problem is not None:
                problems.append(on_error_problem)
    return problems
