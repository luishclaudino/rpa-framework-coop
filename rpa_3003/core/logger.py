"""Sistema de logging centralizado do rpa_3003, sobre o `loguru.logger` global.

Formato obrigatório (§10.1): `[YYYY-MM-DD HH:MM:SS] [LEVEL] [nome_script] [linha] [user] mensagem`.
`LoggerFactory` (Singleton) controla os sinks de console e de arquivo; `setup_logging` e
`get_logger` são a interface pública. Mensagens ocupam uma única linha (quebras viram `\\n`
literal) e segredos registrados por `register_secret` são substituídos por `****`, inclusive no
traceback anexado.
"""

from __future__ import annotations

import contextlib
import getpass
import inspect
import logging
import sys
import threading
import time
import traceback
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Final

from loguru import logger

from rpa_3003.core.exceptions import ConfigError

if TYPE_CHECKING:
    from loguru import Logger, Record, RecordException

__all__ = [
    "DEFAULT_FILE_PREFIX",
    "INTERCEPTED_LOGGERS",
    "LOG_FORMAT",
    "LOG_RETENTION_DAYS",
    "LOG_ROTATION",
    "UNKNOWN_USER",
    "InterceptHandler",
    "LoggerFactory",
    "cleanup_old_logs",
    "clear_secrets",
    "get_logger",
    "intercept_standard_logging",
    "register_secret",
    "resolve_user",
    "setup_logging",
    "shutdown_logging",
]

LOG_FORMAT: Final[str] = (
    "[{time:YYYY-MM-DD HH:mm:ss}] [{level}] [{file.name}] [{line}] [{extra[user]}] {message}"
)
LOG_ROTATION: Final[str] = "00:00"
LOG_RETENTION_DAYS: Final[int] = 180
DEFAULT_FILE_PREFIX: Final[str] = "rpa3003"
UNKNOWN_USER: Final[str] = "desconhecido"
INTERCEPTED_LOGGERS: Final[tuple[str, ...]] = (
    "selenium",
    "urllib3",
    "pywinauto",
    "PIL",
    "pdfminer",
)

_SECRET_MIN_LENGTH: Final[int] = 4
_MASK_TEXT: Final[str] = "****"
_SECONDS_PER_DAY: Final[int] = 86_400
_USER_SANITIZER: Final[dict[int, str]] = str.maketrans({"[": "_", "]": "_", "\r": "_", "\n": "_"})
_STDLIB_LEVELS: Final[dict[str, int]] = {
    "TRACE": 5,
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "SUCCESS": 25,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}
_ACCEPTED_LEVELS: Final[str] = ", ".join(_STDLIB_LEVELS)

_secrets: set[str] = set()
_secrets_lock: Final[threading.Lock] = threading.Lock()


def resolve_user(user: str | None = None) -> str:
    """`user` não vazio (após strip) ou getpass.getuser(); em falha (OSError, KeyError,
    ImportError) retorna UNKNOWN_USER. Substitui '[', ']', '\\r', '\\n' por '_'."""
    candidate = (user or "").strip()
    if not candidate:
        try:
            candidate = getpass.getuser().strip()
        except (OSError, KeyError, ImportError):
            candidate = ""
    return (candidate or UNKNOWN_USER).translate(_USER_SANITIZER)


def register_secret(value: str) -> None:
    """Registra segredo para mascaramento (ignora valores com menos de 4 caracteres).
    Armazenamento em set protegido por threading.Lock."""
    if len(value) < _SECRET_MIN_LENGTH:
        return
    with _secrets_lock:
        _secrets.add(value)


def clear_secrets() -> None:
    """Remove todos os segredos registrados (uso em testes)."""
    with _secrets_lock:
        _secrets.clear()


def _mask_secrets(message: str) -> str:
    """Substitui cada segredo registrado por `****` (os mais longos primeiro).

    Cobre também a forma escapada por `repr()`, usada por `KeyError` e listas de argumentos."""
    with _secrets_lock:
        if not _secrets:
            return message
        forms = {form for secret in _secrets for form in (secret, repr(secret)[1:-1])}
    for form in sorted(forms, key=len, reverse=True):
        message = message.replace(form, _MASK_TEXT)
    return message


def _masked_traceback(exception: RecordException) -> str | None:
    """Traceback com os segredos mascarados; None se ele não expõe nenhum segredo."""
    if exception.value is None or not _secrets:
        return None
    text = "".join(traceback.format_exception(*exception))
    shown = text
    if exception.traceback is not None:
        # O loguru (backtrace=True) exibe também os frames acima do ponto de captura.
        shown += "".join(traceback.format_stack(exception.traceback.tb_frame))
    if _mask_secrets(shown) == shown:
        return None
    return _mask_secrets(text).rstrip("\n")


def cleanup_old_logs(
    logs_dir: Path, retention_days: int = LOG_RETENTION_DAYS, pattern: str = "*.log"
) -> int:
    """Remove arquivos `pattern` em logs_dir com st_mtime < agora - retention_days.
    PermissionError/OSError por arquivo: registra WARNING e continua. Retorna a quantidade
    removida."""
    directory = Path(logs_dir)
    if not directory.is_dir():
        return 0
    cutoff = time.time() - retention_days * _SECONDS_PER_DAY
    removed = 0
    for path in sorted(directory.glob(pattern)):
        try:
            if not path.is_file() or path.stat().st_mtime >= cutoff:
                continue
            path.unlink()
        except OSError as exc:
            log.warning("Não foi possível remover o log antigo {}: {}", path, exc)
            continue
        removed += 1
    return removed


class InterceptHandler(logging.Handler):
    """Redireciona registros do `logging` padrão ao loguru preservando nível e origem
    (algoritmo oficial da documentação do loguru: localizar o frame fora de logging/__init__.py
    e usar logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage()))."""

    def emit(self, record: logging.LogRecord) -> None:
        """Encaminha o registro ao loguru com o nível e a origem (arquivo e linha) do chamador.

        Níveis numéricos sem nome no loguru (ex.: 15) usam o nível padrão imediatamente inferior,
        para que a linha continue conforme a regex oficial (§10.2).
        """
        level = _loguru_level_name(record)
        frame = inspect.currentframe()
        depth = 0
        while frame is not None:
            filename = frame.f_code.co_filename
            is_logging = filename == logging.__file__
            is_frozen = "importlib" in filename and "_bootstrap" in filename
            if depth > 0 and not (is_logging or is_frozen):
                break
            frame = frame.f_back
            depth += 1

        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def _loguru_level_name(record: logging.LogRecord) -> str:
    """Nome do nível loguru equivalente ao registro do `logging` padrão."""
    try:
        return logger.level(record.levelname).name
    except ValueError:
        pass
    name = "TRACE"
    for level_name, number in _STDLIB_LEVELS.items():  # em ordem crescente de severidade
        if record.levelno >= number:
            name = level_name
    return name


def _stdlib_level(level: str) -> int:
    """Converte um nome de nível (loguru) para o número equivalente do `logging` padrão."""
    name = str(level).strip().upper()
    if name not in _STDLIB_LEVELS:
        raise ConfigError(f"Nível de log inválido: '{level}'. Valores aceitos: {_ACCEPTED_LEVELS}")
    return _STDLIB_LEVELS[name]


def _remove_intercept_handlers() -> None:
    """Desfaz `intercept_standard_logging` (uso em `LoggerFactory.reset`)."""
    root = logging.getLogger()
    intercepting = [handler for handler in root.handlers if isinstance(handler, InterceptHandler)]
    if not intercepting:
        return
    for handler in intercepting:
        root.removeHandler(handler)
    root.setLevel(logging.WARNING)
    for name in INTERCEPTED_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)


class LoggerFactory:
    """Singleton que controla os sinks do `loguru.logger` global."""

    _instance: ClassVar[LoggerFactory | None] = None
    _instance_lock: ClassVar[threading.Lock] = threading.Lock()

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._handler_ids: list[int] = []
        self._bootstrapped = False
        self._process_prepared = False
        self._default_user = resolve_user()
        self._log_file_pattern: Path | None = None

    @classmethod
    def instance(cls) -> LoggerFactory:
        """Retorna (criando se necessário) a instância única; thread-safe (threading.Lock)."""
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    @property
    def is_configured(self) -> bool:
        """True após configure() com logs_dir (sink de arquivo ativo)."""
        return self._log_file_pattern is not None

    @property
    def default_user(self) -> str:
        """Usuário aplicado aos registros que não informam `user` explicitamente."""
        return self._default_user

    @property
    def log_file_pattern(self) -> Path | None:
        """Caminho-modelo do sink de arquivo (<logs_dir>/<prefix>_{time:YYYY-MM-DD}.log) ou None."""
        return self._log_file_pattern

    def bootstrap(self) -> None:
        """Idempotente. Na primeira chamada: remove o handler padrão do loguru (id 0),
        reconfigura stdout/stderr para UTF-8 em Windows, chama
        logger.configure(extra={'user': resolve_user()}, patcher=_patch_record) e adiciona
        o sink de console (sys.stderr, LOG_FORMAT, nível INFO, colorize=None)."""
        with self._lock:
            if self._bootstrapped:
                return
            self._prepare_process()
            self._default_user = resolve_user()
            logger.configure(extra={"user": self._default_user}, patcher=_patch_record)
            self._add_console("INFO")
            self._bootstrapped = True

    def configure(
        self,
        *,
        logs_dir: Path | None = None,
        user: str | None = None,
        level: str = "INFO",
        file_prefix: str = DEFAULT_FILE_PREFIX,
        console: bool = True,
        stdlib_level: str = "WARNING",
    ) -> None:
        """Remove os sinks adicionados anteriormente por esta fábrica e recria:
        - default_user = resolve_user(user); logger.configure(extra={'user': default_user},
          patcher=_patch_record);
        - console (se console=True): sys.stderr, LOG_FORMAT, level;
        - arquivo (se logs_dir): mkdir; cleanup_old_logs(logs_dir); logger.add(
            logs_dir / f'{file_prefix}_{{time:YYYY-MM-DD}}.log', format=LOG_FORMAT, level=level,
            rotation=LOG_ROTATION, retention=_safe_retention, encoding='utf-8',
            enqueue=True, backtrace=True, diagnose=False, catch=True);
        - intercept_standard_logging(stdlib_level)."""
        level_name = self._validate_level(level)
        _stdlib_level(stdlib_level)
        with self._lock:
            self._prepare_process()
            self._remove_handlers()
            self._log_file_pattern = None
            self._default_user = resolve_user(user)
            logger.configure(extra={"user": self._default_user}, patcher=_patch_record)
            self._bootstrapped = True
            if console:
                self._add_console(level_name)
            if logs_dir is not None:
                self._add_file_sink(Path(logs_dir), file_prefix, level_name)
        intercept_standard_logging(stdlib_level)

    def get_logger(self, user: str | None = None) -> Logger:
        """bootstrap(); user None/vazio → loguru.logger (usa o usuário padrão);
        senão logger.bind(user=resolve_user(user))."""
        self.bootstrap()
        if user is None or not user.strip():
            return logger
        return logger.bind(user=resolve_user(user))

    def shutdown(self) -> None:
        """logger.complete() (esvazia a fila do enqueue)."""
        logger.complete()

    def reset(self) -> None:
        """Remove todos os sinks da fábrica, limpa segredos e volta ao estado inicial (testes)."""
        with self._lock:
            self._remove_handlers()
            clear_secrets()
            _remove_intercept_handlers()
            # `patcher=None` não remove o patcher no loguru; ele permanece instalado, o que é
            # inofensivo (só normaliza mensagem e usuário) e é reinstalado no próximo bootstrap.
            logger.configure(extra={})
            self._log_file_pattern = None
            self._bootstrapped = False
            self._process_prepared = False
            self._default_user = resolve_user()

    # --- auxiliares internos ------------------------------------------------------------

    def _prepare_process(self) -> None:
        """Remove o handler padrão do loguru e reconfigura o console para UTF-8 (uma vez)."""
        if self._process_prepared:
            return
        with contextlib.suppress(ValueError):
            logger.remove(0)
        if sys.platform == "win32":
            for stream in (sys.stdout, sys.stderr):
                reconfigure = getattr(stream, "reconfigure", None)
                if callable(reconfigure):
                    with contextlib.suppress(Exception):
                        reconfigure(encoding="utf-8", errors="replace")
        self._process_prepared = True

    def _add_console(self, level: str) -> None:
        """Adiciona o sink de console (stderr); ignorado quando não há console (pythonw)."""
        if sys.stderr is None:
            return
        handler_id = logger.add(
            sys.stderr,
            format=LOG_FORMAT,
            level=level,
            colorize=None,
            backtrace=True,
            diagnose=False,
        )
        self._handler_ids.append(handler_id)

    def _add_file_sink(self, logs_dir: Path, file_prefix: str, level: str) -> None:
        """Adiciona o sink de arquivo diário com rotação, retenção e fila assíncrona."""
        try:
            logs_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ConfigError(
                f"Não foi possível criar o diretório de logs {logs_dir}: {exc}"
            ) from exc
        cleanup_old_logs(logs_dir)
        pattern = logs_dir / f"{file_prefix}_{{time:YYYY-MM-DD}}.log"
        handler_id = logger.add(
            str(pattern),
            format=LOG_FORMAT,
            level=level,
            rotation=LOG_ROTATION,
            retention=_safe_retention,
            encoding="utf-8",
            enqueue=True,
            backtrace=True,
            diagnose=False,
            catch=True,
        )
        self._handler_ids.append(handler_id)
        self._log_file_pattern = pattern

    def _remove_handlers(self) -> None:
        """Remove os sinks adicionados por esta fábrica (esvaziando as filas pendentes)."""
        for handler_id in self._handler_ids:
            with contextlib.suppress(ValueError):
                logger.remove(handler_id)
        self._handler_ids.clear()

    @staticmethod
    def _validate_level(level: str) -> str:
        """Normaliza o nível para maiúsculas e confirma que o loguru o conhece."""
        name = str(level).strip().upper()
        try:
            logger.level(name)
        except ValueError as exc:
            raise ConfigError(
                f"Nível de log inválido: '{level}'. Valores aceitos: {_ACCEPTED_LEVELS}"
            ) from exc
        return name


def _patch_record(record: Record) -> None:
    """Patcher global: substitui '\\r\\n', '\\n', '\\r' da mensagem por '\\\\n' literal e cada
    segredo registrado por '****'; garante record['extra'].setdefault('user', default_user).

    Se o traceback da exceção expõe um segredo, ele é anexado já mascarado à mensagem e
    record['exception'] vira None, para que nenhum sink formate o original."""
    message = _mask_secrets(record["message"])
    if "\n" in message or "\r" in message:
        message = message.replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")
    exception = record["exception"]
    masked = _masked_traceback(exception) if exception is not None else None
    if masked is not None:
        message = f"{message}\n{masked}"
        record["exception"] = None
    record["message"] = message

    extra = record["extra"]
    user = extra.get("user")
    if not isinstance(user, str) or not user.strip():
        user = LoggerFactory.instance().default_user
    extra["user"] = user.strip().translate(_USER_SANITIZER)


def _safe_retention(files: list[str]) -> None:
    """Retenção chamada pelo loguru: remove dos `files` os que têm st_mtime mais antigo que
    LOG_RETENTION_DAYS dias; nunca lança exceção."""
    cutoff = time.time() - LOG_RETENTION_DAYS * _SECONDS_PER_DAY
    for name in files:
        with contextlib.suppress(Exception):
            path = Path(name)
            if path.stat().st_mtime < cutoff:
                path.unlink()


def intercept_standard_logging(
    level: str = "WARNING", loggers: Sequence[str] = INTERCEPTED_LOGGERS
) -> None:
    """logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True) e define o
    nível de cada logger de `loggers` como `level`."""
    numeric_level = _stdlib_level(level)
    logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True)
    for name in loggers:
        logging.getLogger(name).setLevel(numeric_level)


def setup_logging(
    logs_dir: Path | None = None,
    *,
    user: str | None = None,
    level: str = "INFO",
    file_prefix: str = DEFAULT_FILE_PREFIX,
    console: bool = True,
) -> Logger:
    """Atalho: LoggerFactory.instance().configure(...) e retorna get_logger()."""
    factory = LoggerFactory.instance()
    factory.configure(
        logs_dir=logs_dir, user=user, level=level, file_prefix=file_prefix, console=console
    )
    return factory.get_logger()


def get_logger(user: str | None = None) -> Logger:
    """Atalho: LoggerFactory.instance().get_logger(user)."""
    return LoggerFactory.instance().get_logger(user)


def shutdown_logging() -> None:
    """Atalho: LoggerFactory.instance().shutdown()."""
    LoggerFactory.instance().shutdown()


log: Logger = get_logger()
