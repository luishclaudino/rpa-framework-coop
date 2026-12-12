"""Execução do workflow de um projeto RPA, orquestrado explicitamente pelo `main.py`.

O `main.py` do projeto define `orchestrate(context, steps)` e chama cada step de nome livre com
`steps.<nome>.run(context, ...)`, repassando os retornos de um para o outro (P-37). Este módulo
contém o contexto de execução, o carregamento dos steps do ambiente com falha rápida, o objeto
`steps` (Proxy que registra cada step), o `WorkflowRunner` (classificação da falha em código de
saída e chamada do `on_error.py`, P-38), o lock de instância única, o decorator `retry` e
`run_project`, ponto de entrada do `main.py`.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import importlib
import inspect
import json
import os
import platform
import secrets
import socket
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from types import ModuleType, TracebackType
from typing import TYPE_CHECKING, Any, Final, ParamSpec, Protocol, Self, TypeVar, cast

import psutil

from rpa_3003 import __version__
from rpa_3003.core.config import (
    ON_ERROR_STEP,
    STEP_NAME_PATTERN,
    Environment,
    LogLevel,
    ProjectPaths,
    StrPath,
    find_step_names,
    get_settings,
)
from rpa_3003.core.exceptions import (
    BusinessError,
    ConfigError,
    CredentialError,
    ProjectLockedError,
    RPA3003Error,
    RPASystemError,
    StepLoadError,
)
from rpa_3003.core.logger import (
    get_logger,
    intercept_standard_logging,
    resolve_user,
    setup_logging,
    shutdown_logging,
)

if TYPE_CHECKING:
    from loguru import Logger

__all__ = [
    "EXIT_CODES",
    "ExecutionContext",
    "Orchestrator",
    "ProjectLock",
    "RunArguments",
    "RunStatus",
    "Step",
    "Steps",
    "WorkflowResult",
    "WorkflowRunner",
    "classify_error",
    "generate_run_id",
    "load_steps",
    "parse_run_args",
    "retry",
    "run_project",
]

P = ParamSpec("P")
R = TypeVar("R")

_DEFAULT_ORCHESTRATOR_NAME: Final[str] = "orchestrate"
_ENV_CHOICES: Final[tuple[str, ...]] = tuple(env.value for env in Environment)
_LEVEL_CHOICES: Final[tuple[str, ...]] = (
    "TRACE",
    "DEBUG",
    "INFO",
    "SUCCESS",
    "WARNING",
    "ERROR",
    "CRITICAL",
)
_LOCK_CREATE_TIME_TOLERANCE_S: Final[float] = 1.0
_LOCK_READ_ATTEMPTS: Final[int] = 10  # espera por um lock recém-criado, ainda sem conteúdo
_LOCK_READ_DELAY_S: Final[float] = 0.1
_LOCK_REMOVE_ATTEMPTS: Final[int] = 3
_LOCK_REMOVE_DELAY_S: Final[float] = 0.2

log = get_logger()


class RunStatus(StrEnum):
    """Resultado de uma execução do workflow."""

    SUCCESS = "success"  # exit 0
    BUSINESS_ERROR = "business_error"  # exit 3 (BusinessError)
    SYSTEM_ERROR = "system_error"  # exit 1 (qualquer outra exceção)
    CONFIG_ERROR = "config_error"  # exit 4 (ConfigError, CredentialError)
    INTERRUPTED = "interrupted"  # exit 130 (KeyboardInterrupt)


EXIT_CODES: dict[RunStatus, int] = {
    RunStatus.SUCCESS: 0,
    RunStatus.SYSTEM_ERROR: 1,
    RunStatus.BUSINESS_ERROR: 3,
    RunStatus.CONFIG_ERROR: 4,
    RunStatus.INTERRUPTED: 130,
}


@dataclass(slots=True)
class ExecutionContext:
    """Estado compartilhado por todos os steps de uma execução (Context Object)."""

    project_name: str
    env: Environment
    paths: ProjectPaths
    user: str
    run_id: str
    started_at: datetime
    logger: Logger
    extra_args: list[str] = field(default_factory=list)
    shared: dict[str, Any] = field(default_factory=dict)
    status: RunStatus = RunStatus.SUCCESS
    error: BaseException | None = None
    failed_step: str | None = None

    @property
    def is_success(self) -> bool:
        """status == RunStatus.SUCCESS."""
        return self.status is RunStatus.SUCCESS


def _describe_exception(exc: BaseException) -> str:
    """`<Tipo>: <mensagem>` (ou apenas o tipo quando a mensagem é vazia)."""
    text = str(exc)
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def _positional_parameters(module_name: str, run: Callable[..., Any]) -> tuple[int, bool]:
    """(nº de parâmetros posicionais, aceita *args) da função `run` de um step."""
    try:
        parameters = list(inspect.signature(run).parameters.values())
    except (TypeError, ValueError) as exc:
        raise StepLoadError(
            f"Falha ao carregar step '{module_name}': assinatura de 'run' ilegível"
        ) from exc
    positional = sum(
        parameter.kind in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD)
        for parameter in parameters
    )
    has_varargs = any(parameter.kind is parameter.VAR_POSITIONAL for parameter in parameters)
    return positional, has_varargs


def _import_step(env: Environment, name: str, *, on_error: bool = False) -> ModuleType:
    """Importa `workflows.<env>.<nome>` e confere a função `run` (RF-006)."""
    module_name = f"workflows.{env.value}.{name}"
    try:
        module = importlib.import_module(module_name)
    except Exception as exc:
        raise StepLoadError(
            f"Falha ao carregar step '{module_name}': {_describe_exception(exc)}"
        ) from exc
    run = getattr(module, "run", None)
    if not callable(run):
        raise StepLoadError(
            f"Falha ao carregar step '{module_name}': função 'run(context)' não encontrada"
        )
    positional, has_varargs = _positional_parameters(module_name, run)
    if on_error and positional != 1:
        raise StepLoadError(
            f"Falha ao carregar step '{module_name}': função 'run' deve receber "
            "exatamente 1 parâmetro (context)"
        )
    if not on_error and positional == 0 and not has_varargs:
        raise StepLoadError(
            f"Falha ao carregar step '{module_name}': função 'run' deve receber 'context' "
            "como primeiro parâmetro"
        )
    return module


class Step:
    """Proxy de um módulo de step do ambiente selecionado, obtido por `steps.<nome>`.

    `run(...)` repassa os argumentos ao `run` do módulo, devolve o retorno dele e registra
    início, fim e duração no log; os demais atributos são lidos do próprio módulo.
    """

    __slots__ = ("_module", "_name", "_owner")

    def __init__(self, name: str, module: ModuleType, owner: Steps) -> None:
        self._name = name
        self._module = module
        self._owner = owner

    def run(self, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401 - contrato livre de cada step
        """Log INFO 'Iniciando step '<nome>'', chama `run(*args, **kwargs)` do módulo e
        registra INFO 'Step '<nome>' finalizado em <s:.2f>s'; devolve o retorno do módulo sem
        alterá-lo. Exceção (BaseException): marca este step como a origem da exceção (para
        `context.failed_step`) e a propaga, sem log de erro (o runner registra a falha se ela
        sair de `orchestrate`)."""
        logger = self._owner._context.logger
        logger.info("Iniciando step '{}'", self._name)
        started = time.perf_counter()
        try:
            result = self._module.run(*args, **kwargs)
        except BaseException as exc:
            self._owner._record_failure(exc, self._name)
            raise
        logger.info("Step '{}' finalizado em {:.2f}s", self._name, time.perf_counter() - started)
        return result

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401 - atributos arbitrários do módulo
        """Os demais atributos são lidos do próprio módulo (constantes, funções auxiliares)."""
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._module, name)

    def __repr__(self) -> str:
        return f"<Step {self._module.__name__}>"


class Steps:
    """Steps do ambiente selecionado, entregues a `orchestrate(context, steps)`.

    Não tem atributos públicos próprios: todo acesso `steps.<nome>` é um step.
    """

    __slots__ = ("_cache", "_context", "_failures", "_on_error")

    def __init__(
        self,
        context: ExecutionContext,
        modules: Mapping[str, ModuleType],
        on_error: ModuleType | None = None,
    ) -> None:
        self._context = context
        self._cache: dict[str, Step] = {
            name: Step(name, module, self) for name, module in modules.items()
        }
        self._on_error = on_error
        self._failures: list[tuple[BaseException, str]] = []

    def __getattr__(self, name: str) -> Step:
        """Nome iniciado por '_' ou que não casa com STEP_NAME_PATTERN → AttributeError.
        name == ON_ERROR_STEP → ConfigError "'on_error' é chamado automaticamente pelo
        framework; não o chame em main.py". Step pré-carregado por load_steps → seu Step (o
        mesmo objeto a cada acesso); senão importa `workflows.<env>.<nome>` no primeiro acesso,
        com as mesmas verificações de load_steps (StepLoadError)."""
        if name.startswith("_") or not STEP_NAME_PATTERN.fullmatch(name):
            raise AttributeError(name)
        if name == ON_ERROR_STEP:
            raise ConfigError(
                f"'{ON_ERROR_STEP}' é chamado automaticamente pelo framework; "
                "não o chame em main.py"
            )
        step = self._cache.get(name)
        if step is None:
            try:
                module = _import_step(Environment.from_value(self._context.env), name)
            except StepLoadError as exc:
                self._record_failure(exc, name)
                raise
            step = Step(name, module, self)
            self._cache[name] = step
        return step

    def __repr__(self) -> str:
        return f"<Steps env={self._context.env.value} carregados={sorted(self._cache)}>"

    def _record_failure(self, exc: BaseException, step: str) -> None:
        """Registra o step de origem de uma exceção (a primeira marcação prevalece)."""
        if not any(recorded is exc for recorded, _ in self._failures):
            self._failures.append((exc, step))

    def _failed_step_for(self, exc: BaseException) -> str | None:
        """Step de origem de `exc` ou da cadeia __cause__/__context__ (a mais externa primeiro)."""
        seen: set[int] = set()
        current: BaseException | None = exc
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            for recorded, step in self._failures:
                if recorded is current:
                    return step
            current = current.__cause__ or current.__context__
        return None


class Orchestrator(Protocol):
    """Contrato da função `orchestrate(context, steps)` do main.py."""

    def __call__(self, context: ExecutionContext, steps: Steps, /) -> None:
        """Chama os steps na ordem do processo, repassando os dados entre eles."""
        ...


def load_steps(context: ExecutionContext) -> Steps:
    """Falha rápida (RF-006): insere str(context.paths.root) em sys.path[0] (se ausente),
    importlib.invalidate_caches() e, antes de qualquer step rodar, importa
    `workflows.<env>.<nome>` para cada nome de find_step_names(context.paths.main_py) que
    case com STEP_NAME_PATTERN e seja ≠ ON_ERROR_STEP (main.py inexistente → nenhum;
    ConfigError → StepLoadError com a mesma mensagem) e `workflows.<env>.on_error` se
    paths.step_file(env, ON_ERROR_STEP) existir. Qualquer exceção no import, ausência de
    `run` chamável ou assinatura inválida (step: nenhum parâmetro posicional; on_error:
    número de parâmetros ≠ 1) → StepLoadError `Falha ao carregar step '<modulo>': <motivo>`
    (com `from exc`)."""
    paths = context.paths
    env = Environment.from_value(context.env)
    _ensure_import_root(paths.root)
    names: list[str] = []
    if paths.main_py.is_file():
        try:
            names = find_step_names(paths.main_py)
        except ConfigError as exc:
            raise StepLoadError(str(exc)) from exc
    modules = {
        name: _import_step(env, name)
        for name in names
        if name != ON_ERROR_STEP and STEP_NAME_PATTERN.fullmatch(name)
    }
    on_error: ModuleType | None = None
    if paths.step_file(env, ON_ERROR_STEP).is_file():
        on_error = _import_step(env, ON_ERROR_STEP, on_error=True)
    return Steps(context, modules, on_error)


@dataclass(frozen=True, slots=True)
class WorkflowResult:
    """Resultado imutável de `WorkflowRunner.run()`."""

    status: RunStatus
    run_id: str
    env: Environment
    started_at: datetime
    finished_at: datetime
    failed_step: str | None
    error_message: str | None

    @property
    def duration_seconds(self) -> float:
        """Duração total da execução, em segundos."""
        return (self.finished_at - self.started_at).total_seconds()

    @property
    def exit_code(self) -> int:
        """EXIT_CODES[self.status]."""
        return EXIT_CODES[self.status]


def classify_error(exc: BaseException) -> RunStatus:
    """match/case: BusinessError → BUSINESS_ERROR; ConfigError | CredentialError → CONFIG_ERROR;
    KeyboardInterrupt → INTERRUPTED; demais → SYSTEM_ERROR."""
    match exc:
        case BusinessError():
            return RunStatus.BUSINESS_ERROR
        case ConfigError() | CredentialError():
            return RunStatus.CONFIG_ERROR
        case KeyboardInterrupt():
            return RunStatus.INTERRUPTED
        case _:
            return RunStatus.SYSTEM_ERROR


def _ensure_import_root(project_root: Path) -> None:
    """Garante a raiz do projeto em `sys.path[0]`, para `import workflows...` e `global_vars`."""
    root = str(project_root)
    if not sys.path or sys.path[0] != root:
        while root in sys.path:
            sys.path.remove(root)
        sys.path.insert(0, root)
    importlib.invalidate_caches()


class WorkflowRunner:
    """Executa a orquestração do projeto e trata a falha que sair dela (RF-007)."""

    def __init__(self, context: ExecutionContext, orchestrate: Orchestrator, steps: Steps) -> None:
        """`orchestrate` não chamável → ConfigError 'A orquestração deve ser uma função
        orchestrate(context, steps)'."""
        if not callable(orchestrate):
            raise ConfigError("A orquestração deve ser uma função orchestrate(context, steps)")
        self._context = context
        self._orchestrate = orchestrate
        self._steps = steps

    def run(self) -> WorkflowResult:
        """1. Chama orchestrate(context, steps).
        2. Exceção que sai de orchestrate (BaseException, exceto SystemExit com code 0 ou None,
           tratado como sucesso): _register_failure(step, exc), em que `step` é o nome do step
           cujo Step.run lançou a exceção ou outra da cadeia __cause__/__context__ dela (a mais
           externa primeiro) ou, se nenhum, o __name__ da função de orquestração; em seguida
           _run_on_error().
        3. Retorna WorkflowResult com finished_at = datetime.now()."""
        context = self._context
        try:
            self._orchestrate(context, self._steps)
        except SystemExit as exc:
            if exc.code not in (0, None):
                self._fail(exc)
        except BaseException as exc:
            self._fail(exc)
        error = context.error
        return WorkflowResult(
            status=context.status,
            run_id=context.run_id,
            env=context.env,
            started_at=context.started_at,
            finished_at=datetime.now(),
            failed_step=context.failed_step,
            error_message=(str(error) or type(error).__name__) if error is not None else None,
        )

    def _fail(self, exc: BaseException) -> None:
        """Registra a falha no step de origem e chama o on_error."""
        orchestrator_name = getattr(self._orchestrate, "__name__", None)
        if not isinstance(orchestrator_name, str):
            orchestrator_name = _DEFAULT_ORCHESTRATOR_NAME
        step = self._steps._failed_step_for(exc) or orchestrator_name
        self._register_failure(step, exc)
        self._run_on_error()

    def _register_failure(self, step: str, exc: BaseException) -> None:
        """Define context.status = classify_error(exc), context.error, context.failed_step.
        BusinessError → log ERROR 'Erro de negócio no step '<s>': <exc>' (sem traceback);
        KeyboardInterrupt → WARNING 'Execução interrompida pelo usuário no step '<s>'';
        demais → logger.exception('Falha no step '<s>': <Tipo>: <exc>')."""
        context = self._context
        context.status = classify_error(exc)
        context.error = exc
        context.failed_step = step
        logger = context.logger
        if isinstance(exc, BusinessError):
            logger.error("Erro de negócio no step '{}': {}", step, exc)
        elif isinstance(exc, KeyboardInterrupt):
            logger.warning("Execução interrompida pelo usuário no step '{}'", step)
        else:
            logger.opt(exception=exc).error(
                "Falha no step '{}': {}: {}", step, type(exc).__name__, exc
            )

    def _run_on_error(self) -> None:
        """Somente se on_error.py foi carregado: log INFO 'Iniciando step 'on_error'',
        on_error.run(context) e INFO 'Step 'on_error' finalizado em <s:.2f>s'. Qualquer
        exceção (BaseException) → logger.exception('Falha no step 'on_error': <Tipo>: <exc>'),
        sem alterar context.status, context.error nem context.failed_step."""
        on_error = self._steps._on_error
        if on_error is None:
            return
        logger = self._context.logger
        logger.info("Iniciando step '{}'", ON_ERROR_STEP)
        started = time.perf_counter()
        try:
            on_error.run(self._context)
        except BaseException as exc:
            logger.opt(exception=exc).error(
                "Falha no step '{}': {}: {}", ON_ERROR_STEP, type(exc).__name__, exc
            )
            return
        logger.info("Step '{}' finalizado em {:.2f}s", ON_ERROR_STEP, time.perf_counter() - started)


@dataclass(frozen=True, slots=True)
class _LockOwner:
    """Conteúdo de um arquivo de lock existente."""

    pid: int
    create_time: float | None
    started_at: str


def _own_create_time() -> float | None:
    """Horário de criação do processo atual (mitiga a reutilização de PID pelo SO)."""
    try:
        return psutil.Process(os.getpid()).create_time()
    except psutil.Error:
        return None


def _owner_alive(owner: _LockOwner) -> bool:
    """O processo dono do lock ainda está vivo (mesmo PID e mesmo horário de criação)?"""
    if not psutil.pid_exists(owner.pid):
        return False
    if owner.create_time is None:
        return True
    try:
        actual = psutil.Process(owner.pid).create_time()
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:
        return True
    return abs(actual - owner.create_time) <= _LOCK_CREATE_TIME_TOLERANCE_S


class ProjectLock:
    """Lock de instância única (ADR-07).

    Arquivo JSON: {"pid", "create_time", "started_at", "user"}.
    """

    def __init__(self, path: Path, *, enabled: bool = True) -> None:
        self.path: Path = Path(path)
        self.enabled: bool = enabled
        self._acquired = False

    def acquire(self) -> None:
        """os.open(O_CREAT|O_EXCL|O_WRONLY). Se existir: lê o JSON; processo vivo com mesmo
        create_time (tolerância 1 s) → ProjectLockedError `Projeto já em execução (pid=<pid>,
        início=<started_at>)`; caso contrário (ou JSON inválido) remove, registra WARNING
        'Lock obsoleto removido: <path>' e tenta novamente uma vez.

        Um arquivo sem JSON válido pode ser um lock que outro processo acabou de criar e ainda
        não gravou: só é considerado obsoleto se continuar assim por cerca de 1 s."""
        if not self.enabled or self._acquired:
            return
        if self._try_create():
            return
        owner = self._wait_owner()
        if owner is not None and _owner_alive(owner):
            raise self._locked_error(owner)
        if self._remove_stale(owner):
            log.warning("Lock obsoleto removido: {}", self.path)
        if not self._try_create():
            raise self._locked_error(self._wait_owner())

    def release(self) -> None:
        """Remove o arquivo se pertencer ao PID atual; idempotente; nunca lança."""
        if not self.enabled:
            return
        self._acquired = False
        with contextlib.suppress(Exception):
            owner = self._read_owner()
            if owner is not None and owner.pid == os.getpid():
                self.path.unlink(missing_ok=True)

    def __enter__(self) -> Self:
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()

    def _try_create(self) -> bool:
        """Cria o arquivo de forma exclusiva; False se ele já existir."""
        payload = {
            "pid": os.getpid(),
            "create_time": _own_create_time(),
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "user": resolve_user(),
        }
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            return False
        except OSError as exc:
            raise RPASystemError(f"Não foi possível criar o lock {self.path}: {exc}") from exc
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
        except OSError as exc:
            with contextlib.suppress(OSError):
                self.path.unlink()
            raise RPASystemError(f"Não foi possível gravar o lock {self.path}: {exc}") from exc
        self._acquired = True
        return True

    def _wait_owner(self) -> _LockOwner | None:
        """Lê o dono, esperando um lock recém-criado receber o conteúdo; None se o arquivo
        deixar de existir ou continuar inválido."""
        for _ in range(_LOCK_READ_ATTEMPTS):
            owner = self._read_owner()
            if owner is not None or not self.path.exists():
                return owner
            time.sleep(_LOCK_READ_DELAY_S)
        return None

    def _remove_stale(self, judged: _LockOwner | None) -> bool:
        """Remove o lock avaliado como obsoleto; False se ele já não existir.

        O dono é relido logo antes de cada tentativa: se outro processo recuperou o lock
        primeiro, o arquivo já é dele (ProjectLockedError). No Windows, a remoção falha com
        PermissionError enquanto outro processo estiver com o arquivo aberto."""
        for attempt in range(1, _LOCK_REMOVE_ATTEMPTS + 1):
            current = self._read_owner()
            if current != judged and self.path.exists():
                raise self._locked_error(current)
            try:
                self.path.unlink()
                return True
            except FileNotFoundError:
                return False
            except OSError as exc:
                if attempt == _LOCK_REMOVE_ATTEMPTS:
                    raise RPASystemError(
                        f"Não foi possível remover o lock obsoleto {self.path}: {exc}"
                    ) from exc
            time.sleep(_LOCK_REMOVE_DELAY_S)
        return False

    def _read_owner(self) -> _LockOwner | None:
        """Lê o dono do lock; None se o arquivo não existir ou tiver conteúdo inválido."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if isinstance(data, int) and not isinstance(data, bool):
            return _LockOwner(pid=data, create_time=None, started_at="?")
        if not isinstance(data, dict):
            return None
        pid = data.get("pid")
        if not isinstance(pid, int) or isinstance(pid, bool):
            return None
        create_time = data.get("create_time")
        started_at = data.get("started_at")
        return _LockOwner(
            pid=pid,
            create_time=float(create_time) if isinstance(create_time, int | float) else None,
            started_at=str(started_at) if started_at is not None else "?",
        )

    @staticmethod
    def _locked_error(owner: _LockOwner | None) -> ProjectLockedError:
        """Erro padrão de projeto em execução."""
        pid = owner.pid if owner is not None else "?"
        started_at = owner.started_at if owner is not None else "?"
        return ProjectLockedError(f"Projeto já em execução (pid={pid}, início={started_at})")


def retry(
    times: int = 3,
    delay_s: float = 2.0,
    backoff: float = 2.0,
    exceptions: tuple[type[BaseException], ...] = (RPASystemError,),
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Decorator. times ≥ 1 (senão ValueError). Espera delay_s * backoff**(tentativa-1) entre
    tentativas. Log WARNING 'Tentativa <i>/<times> de <func.__qualname__> falhou: <exc>.
    Nova tentativa em <d:.1f>s'. BusinessError é sempre propagada imediatamente.
    Usa functools.wraps."""
    if times < 1:
        raise ValueError(f"retry: 'times' deve ser maior ou igual a 1 (recebido: {times})")

    def decorator(func: Callable[P, R]) -> Callable[P, R]:
        name = getattr(func, "__qualname__", repr(func))

        @functools.wraps(func)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            attempt = 1
            while True:
                try:
                    return func(*args, **kwargs)
                except BusinessError:
                    raise
                except exceptions as exc:
                    if attempt >= times:
                        raise
                    wait_s = delay_s * backoff ** (attempt - 1)
                    log.warning(
                        "Tentativa {}/{} de {} falhou: {}. Nova tentativa em {:.1f}s",
                        attempt,
                        times,
                        name,
                        exc,
                        wait_s,
                    )
                    time.sleep(wait_s)
                    attempt += 1

        return wrapper

    return decorator


def generate_run_id(now: datetime | None = None) -> str:
    """'<AAAAMMDD>-<HHMMSS>-<6 hex>' (secrets.token_hex(3))."""
    moment = now if now is not None else datetime.now()
    return f"{moment:%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"


@dataclass(frozen=True, slots=True)
class RunArguments:
    """Argumentos de `main.py` / `rpa3003 run` já interpretados."""

    env: Environment | None
    user: str | None
    log_level: LogLevel | None
    allow_concurrent: bool
    extra_args: list[str]


def _env_argument(value: str) -> str:
    """Tipo do argparse para `--env`: case-insensitive, com mensagem em português."""
    normalized = value.strip().lower()
    if normalized not in _ENV_CHOICES:
        accepted = ", ".join(_ENV_CHOICES)
        raise argparse.ArgumentTypeError(
            f"Ambiente inválido: '{value}'. Valores aceitos: {accepted}"
        )
    return normalized


def _level_argument(value: str) -> str:
    """Tipo do argparse para `--log-level`: case-insensitive, com mensagem em português."""
    normalized = value.strip().upper()
    if normalized not in _LEVEL_CHOICES:
        accepted = ", ".join(_LEVEL_CHOICES)
        raise argparse.ArgumentTypeError(
            f"Nível de log inválido: '{value}'. Valores aceitos: {accepted}"
        )
    return normalized


def _build_run_parser() -> argparse.ArgumentParser:
    """Parser de `main.py` (o mesmo contrato de flags de `rpa3003 run`)."""
    parser = argparse.ArgumentParser(
        prog="main.py",
        description="Executa os steps do workflow do projeto no ambiente selecionado.",
    )
    parser.add_argument(
        "--env",
        type=_env_argument,
        choices=_ENV_CHOICES,
        help="ambiente de execução (padrão: RPA3003_ENV ou dev)",
    )
    parser.add_argument("--user", help="usuário registrado no campo [user] do log")
    parser.add_argument(
        "--log-level",
        dest="log_level",
        type=_level_argument,
        choices=_LEVEL_CHOICES,
        help="nível mínimo de log (padrão: RPA3003_LOG_LEVEL ou INFO)",
    )
    parser.add_argument(
        "--allow-concurrent",
        dest="allow_concurrent",
        action="store_true",
        help="permite execuções simultâneas do projeto no mesmo ambiente",
    )
    return parser


def parse_run_args(argv: Sequence[str] | None = None) -> RunArguments:
    """argv é dividido no primeiro '--': a parte anterior é analisada por argparse
    (prog='main.py') com --env {dev,prd} (type=str.lower), --user, --log-level
    {TRACE..CRITICAL} (type=str.upper) e --allow-concurrent; a parte posterior vira extra_args.
    Opção desconhecida → SystemExit(2) do argparse."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if "--" in arguments:
        index = arguments.index("--")
        own, extra = arguments[:index], arguments[index + 1 :]
    else:
        own, extra = arguments, []
    namespace = _build_run_parser().parse_args(own)
    return RunArguments(
        env=Environment(namespace.env) if namespace.env else None,
        user=namespace.user,
        log_level=cast("LogLevel | None", namespace.log_level),
        allow_concurrent=bool(namespace.allow_concurrent),
        extra_args=extra,
    )


def _format_duration(seconds: float) -> str:
    """Duração no formato HH:MM:SS."""
    total = max(int(seconds), 0)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _log_header(context: ExecutionContext) -> None:
    """Cabeçalho da execução (RNF-009)."""
    logger = context.logger
    logger.info(
        "Iniciando execução | projeto={} env={} run_id={}",
        context.project_name,
        context.env.value,
        context.run_id,
    )
    logger.info(
        "Ambiente de execução | usuário={} host={} pid={} python={} rpa_3003={}",
        context.user,
        socket.gethostname(),
        os.getpid(),
        platform.python_version(),
        __version__,
    )
    if context.extra_args:
        logger.info("Argumentos extras | {}", context.extra_args)


def _execute(
    context: ExecutionContext, orchestrate: Orchestrator, allow_concurrent: bool
) -> tuple[RunStatus | None, int]:
    """Lock, carregamento dos steps e execução; retorna (status ou None, código de saída)."""
    logger = context.logger
    paths = context.paths
    try:
        with ProjectLock(paths.lock_file(context.env), enabled=not allow_concurrent):
            steps = load_steps(context)
            result = WorkflowRunner(context, orchestrate, steps).run()
    except ProjectLockedError as exc:
        logger.warning("{}", exc)
        return None, exc.exit_code
    except StepLoadError as exc:
        logger.opt(exception=exc).error("{}", exc)
        return RunStatus.CONFIG_ERROR, exc.exit_code
    except KeyboardInterrupt:
        logger.warning("Execução interrompida pelo usuário")
        return RunStatus.INTERRUPTED, EXIT_CODES[RunStatus.INTERRUPTED]
    except Exception as exc:
        status = classify_error(exc)
        logger.opt(exception=exc).error("Falha na execução: {}", _describe_exception(exc))
        return status, EXIT_CODES[status]
    return result.status, result.exit_code


def run_project(
    project_root: StrPath, orchestrate: Orchestrator, argv: Sequence[str] | None = None
) -> int:
    """Ponto de entrada de main.py. Passos:
    1. paths = ProjectPaths.from_root(project_root); args = parse_run_args(argv).
    2. env = args.env or get_settings().env or Environment.DEV.
    3. paths.ensure_runtime_dirs().
    4. log = setup_logging(paths.logs, user=args.user, level=args.log_level or
       settings.log_level, file_prefix=paths.name, console=settings.console_log).
    5. Cria ExecutionContext (user=resolve_user(args.user), run_id=generate_run_id()).
    6. Cabeçalho (INFO): 'Iniciando execução | projeto=<p> env=<e> run_id=<id>' e
       'Ambiente de execução | usuário=<u> host=<h> pid=<pid> python=<x.y.z> rpa_3003=<v>';
       se houver extra_args: 'Argumentos extras | <lista>'.
    7. with ProjectLock(paths.lock_file(env), enabled=not args.allow_concurrent):
           steps = load_steps(ctx); result = WorkflowRunner(ctx, orchestrate, steps).run()
       ProjectLockedError → WARNING e exit 5; StepLoadError → ERROR e exit 4 (nenhum step
       executado e on_error não chamado).
    8. Rodapé (INFO se sucesso, ERROR caso contrário): 'Execução finalizada | status=<s>
       duração=<HH:MM:SS> exit_code=<n> failed_step=<step ou ->'.
    9. shutdown_logging(); retorna o exit code."""
    paths = ProjectPaths.from_root(project_root)
    args = parse_run_args(argv)
    try:
        settings = get_settings()
        env = args.env or settings.env or Environment.DEV
        paths.ensure_runtime_dirs()
        logger = setup_logging(
            paths.logs,
            user=args.user,
            level=args.log_level or settings.log_level,
            file_prefix=paths.name,
            console=settings.console_log,
        )
        intercept_standard_logging(settings.stdlib_log_level)
    except RPA3003Error as exc:
        log.error("Falha ao preparar a execução do projeto {}: {}", paths.name, exc)
        shutdown_logging()
        return exc.exit_code
    except OSError as exc:
        log.error("Falha ao preparar a execução do projeto {}: {}", paths.name, exc)
        shutdown_logging()
        return EXIT_CODES[RunStatus.CONFIG_ERROR]

    context = ExecutionContext(
        project_name=paths.name,
        env=env,
        paths=paths,
        user=resolve_user(args.user),
        run_id=generate_run_id(),
        started_at=datetime.now(),
        logger=logger,
        extra_args=list(args.extra_args),
    )
    exit_code = EXIT_CODES[RunStatus.SYSTEM_ERROR]
    try:
        _log_header(context)
        status, exit_code = _execute(context, orchestrate, args.allow_concurrent)
        if status is not None:
            duration = _format_duration((datetime.now() - context.started_at).total_seconds())
            logger.log(
                "INFO" if status is RunStatus.SUCCESS else "ERROR",
                "Execução finalizada | status={} duração={} exit_code={} failed_step={}",
                status.value,
                duration,
                exit_code,
                context.failed_step or "-",
            )
    finally:
        shutdown_logging()
    return exit_code
