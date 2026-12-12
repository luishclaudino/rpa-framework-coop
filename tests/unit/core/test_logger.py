"""Testes de `core/logger.py`: RF-012 a RF-017, regex de §10.2 e ciclo de vida dos sinks."""

from __future__ import annotations

import importlib.util
import io
import logging
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from freezegun import freeze_time
from loguru import logger as loguru_logger

import rpa_3003
from rpa_3003.core import logger as logger_module
from rpa_3003.core.credentials import MemoryCredentialProvider, get_credential
from rpa_3003.core.exceptions import ConfigError
from rpa_3003.core.logger import (
    DEFAULT_FILE_PREFIX,
    INTERCEPTED_LOGGERS,
    LOG_FORMAT,
    LOG_RETENTION_DAYS,
    LOG_ROTATION,
    UNKNOWN_USER,
    InterceptHandler,
    LoggerFactory,
    cleanup_old_logs,
    clear_secrets,
    get_logger,
    intercept_standard_logging,
    register_secret,
    resolve_user,
    setup_logging,
    shutdown_logging,
)

LOG_LINE_REGEX = re.compile(
    r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] "
    r"\[(TRACE|DEBUG|INFO|SUCCESS|WARNING|ERROR|CRITICAL)\] "
    r"\[[^\[\]]+\.py\] \[\d+\] \[[^\[\]\r\n]+\] .*$"
)
DAY_S = 86_400

ReadLines = Callable[[Path], list[str]]


def _age_file(path: Path, days: float) -> None:
    moment = time.time() - days * DAY_S
    os.utime(path, (moment, moment))


# --- constantes e formato (RF-013) -------------------------------------------------------


def test_constants_follow_the_spec() -> None:
    assert LOG_FORMAT == (
        "[{time:YYYY-MM-DD HH:mm:ss}] [{level}] [{file.name}] [{line}] [{extra[user]}] {message}"
    )
    assert LOG_ROTATION == "00:00"
    assert LOG_RETENTION_DAYS == 180
    assert DEFAULT_FILE_PREFIX == "rpa3003"
    assert UNKNOWN_USER == "desconhecido"
    assert INTERCEPTED_LOGGERS == ("selenium", "urllib3", "pywinauto", "PIL", "pdfminer")


def _load_example_module(tmp_path: Path) -> ModuleType:
    """Cria `exemplo.py` com a chamada de log exatamente na linha 10."""
    lines = [
        '"""Módulo de exemplo."""',
        "",
        "from __future__ import annotations",
        "",
        "from rpa_3003.core.logger import get_logger",
        "",
        "",
        "def emitir() -> None:",
        '    """Registra a mensagem de teste."""',
        '    get_logger().info("teste")',
    ]
    source = tmp_path / "exemplo.py"
    source.write_text("\n".join(lines) + "\n", encoding="utf-8")
    spec = importlib.util.spec_from_file_location("exemplo", source)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_line_has_file_line_and_user_of_the_call(tmp_path: Path, read_log_lines: ReadLines) -> None:
    logs = tmp_path / "logs"
    setup_logging(logs, user="ana", file_prefix="demo", console=False)
    _load_example_module(tmp_path).emitir()
    [line] = read_log_lines(logs)
    pattern = (
        r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] \[INFO\] \[exemplo\.py\] \[10\] \[ana\] teste$"
    )
    assert re.match(pattern, line)


def test_reference_example_of_section_12_7(tmp_path: Path) -> None:
    setup_logging(tmp_path, user="robo01", file_prefix="demo", console=False)
    get_logger().info("linha 1\nlinha 2")
    get_logger(user="ana").warning("outro usuário")
    shutdown_logging()

    [log_file] = list(tmp_path.glob("demo_*.log"))
    lines = log_file.read_text(encoding="utf-8").splitlines()

    assert all(LOG_LINE_REGEX.match(line) for line in lines)
    assert "[INFO] [test_logger.py]" in lines[0]
    assert "[robo01] linha 1\\nlinha 2" in lines[0]
    assert "[WARNING]" in lines[1] and "[ana] outro usuário" in lines[1]


@pytest.mark.parametrize("separator", ["\n", "\r\n", "\r"])
def test_line_breaks_become_literal_backslash_n(
    tmp_path: Path, read_log_lines: ReadLines, separator: str
) -> None:
    setup_logging(tmp_path, user="ana", console=False)
    get_logger().info(f"a{separator}b{separator}c")
    [line] = read_log_lines(tmp_path)
    assert line.endswith("[ana] a\\nb\\nc")


def test_all_levels_are_written_without_padding(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, user="ana", level="TRACE", console=False)
    log = get_logger()
    log.trace("t")
    log.debug("d")
    log.info("i")
    log.success("s")
    log.warning("w")
    log.error("e")
    log.critical("c")
    lines = read_log_lines(tmp_path)
    assert [re.search(r"\] \[([A-Z]+)\] \[", line).group(1) for line in lines] == [  # type: ignore[union-attr]
        "TRACE",
        "DEBUG",
        "INFO",
        "SUCCESS",
        "WARNING",
        "ERROR",
        "CRITICAL",
    ]
    assert all(LOG_LINE_REGEX.match(line) for line in lines)


def test_level_filters_lower_messages(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, level="warning", console=False)
    get_logger().info("descartada")
    get_logger().warning("mantida")
    lines = read_log_lines(tmp_path)
    assert len(lines) == 1
    assert lines[0].endswith("mantida")


def test_exception_traceback_follows_the_line(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, user="ana", console=False)
    try:
        raise ValueError("valor ruim")
    except ValueError:
        get_logger().exception("falhou")
    lines = read_log_lines(tmp_path)
    assert LOG_LINE_REGEX.match(lines[0])
    assert lines[0].endswith("[ana] falhou")
    assert lines[1].startswith("Traceback")
    assert lines[-1] == "ValueError: valor ruim"


def test_utf8_message_is_read_back_identical(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, console=False)
    get_logger().info("ação, coração e informação")
    [log_file] = list(tmp_path.glob("*.log"))
    assert read_log_lines(tmp_path)[0].endswith("ação, coração e informação")
    assert not log_file.read_bytes().startswith(b"\xef\xbb\xbf")


def test_console_uses_the_same_format(capsys: pytest.CaptureFixture[str]) -> None:
    setup_logging(user="robo01", console=True)
    get_logger().info("no console")
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1
    assert LOG_LINE_REGEX.match(err[0])
    assert err[0].endswith("[robo01] no console")


def test_console_false_writes_nothing_to_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    setup_logging(console=False)
    get_logger().info("silêncio")
    assert capsys.readouterr().err == ""


# --- fábrica única (RF-012) --------------------------------------------------------------


def test_instance_is_a_singleton() -> None:
    assert LoggerFactory.instance() is LoggerFactory.instance()


def test_instance_is_thread_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(LoggerFactory, "_instance", None)
    created: list[LoggerFactory] = []
    barrier = threading.Barrier(8)

    def worker() -> None:
        barrier.wait()
        created.append(LoggerFactory.instance())

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len({id(item) for item in created}) == 1


def test_get_logger_returns_the_global_loguru_logger() -> None:
    assert get_logger() is loguru_logger
    assert get_logger(user="   ") is loguru_logger
    assert get_logger(user="ana") is not loguru_logger


def test_setup_logging_twice_does_not_duplicate_handlers(
    tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path, file_prefix="demo")
    setup_logging(tmp_path, file_prefix="demo")
    get_logger().info("uma vez")
    lines = read_log_lines(tmp_path)
    assert sum(line.endswith("uma vez") for line in lines) == 1


def test_bootstrap_is_idempotent(capsys: pytest.CaptureFixture[str]) -> None:
    factory = LoggerFactory.instance()
    factory.bootstrap()
    factory.bootstrap()
    get_logger().info("mensagem")
    assert len(capsys.readouterr().err.splitlines()) == 1
    assert factory.is_configured is False
    assert factory.log_file_pattern is None


def test_configure_exposes_state(tmp_path: Path) -> None:
    factory = LoggerFactory.instance()
    factory.configure(logs_dir=tmp_path, user="robo01", file_prefix="demo", console=False)
    assert factory.is_configured is True
    assert factory.default_user == "robo01"
    assert factory.log_file_pattern == tmp_path / "demo_{time:YYYY-MM-DD}.log"
    factory.configure(console=False)
    assert factory.is_configured is False


def test_only_logger_module_imports_stdlib_logging() -> None:
    package = Path(rpa_3003.__file__).parent
    pattern = re.compile(r"^\s*(import logging|from logging)\b", re.MULTILINE)
    offenders = [
        path.relative_to(package).as_posix()
        for path in package.rglob("*.py")
        if pattern.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == ["core/logger.py"]


def test_reset_removes_sinks(tmp_path: Path) -> None:
    setup_logging(tmp_path, console=False)
    get_logger().info("antes")
    shutdown_logging()
    LoggerFactory.instance().reset()
    get_logger().info("depois")
    shutdown_logging()
    [log_file] = list(tmp_path.glob("*.log"))
    content = log_file.read_text(encoding="utf-8")
    assert "antes" in content
    assert "depois" not in content


def test_shutdown_flushes_the_enqueue_queue(tmp_path: Path) -> None:
    setup_logging(tmp_path, console=False)
    for index in range(500):
        get_logger().info("mensagem {}", index)
    shutdown_logging()
    [log_file] = list(tmp_path.glob("*.log"))
    lines = log_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 500
    assert lines[-1].endswith("mensagem 499")


def test_invalid_levels_raise_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Nível de log inválido: 'VERBOSE'"):
        setup_logging(tmp_path, level="VERBOSE")
    with pytest.raises(ConfigError, match="Valores aceitos: TRACE, DEBUG"):
        LoggerFactory.instance().configure(stdlib_level="nada")
    with pytest.raises(ConfigError, match="Nível de log inválido"):
        intercept_standard_logging("nada")


def test_logs_dir_creation_failure_raises_config_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail_mkdir(self: Path, *args: object, **kwargs: object) -> None:
        raise PermissionError("acesso negado")

    monkeypatch.setattr(Path, "mkdir", fail_mkdir)
    with pytest.raises(ConfigError, match="Não foi possível criar o diretório de logs"):
        setup_logging(tmp_path / "logs")


class _FakeStream(io.StringIO):
    """Stream de console que registra as chamadas de `reconfigure`."""

    def __init__(self, *, fail: bool = False) -> None:
        super().__init__()
        self.reconfigure_calls: list[dict[str, str]] = []
        self.fail = fail

    def reconfigure(self, **kwargs: str) -> None:
        self.reconfigure_calls.append(kwargs)
        if self.fail:
            raise ValueError("não suportado")


def test_prepare_process_reconfigures_streams_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    stdout = _FakeStream()
    stderr = _FakeStream(fail=True)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    LoggerFactory.instance().bootstrap()
    get_logger().info("depois da reconfiguração")
    assert stdout.reconfigure_calls == [{"encoding": "utf-8", "errors": "replace"}]
    assert stderr.reconfigure_calls == [{"encoding": "utf-8", "errors": "replace"}]
    assert "depois da reconfiguração" in stderr.getvalue()


def test_prepare_process_skips_reconfigure_outside_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    stderr = _FakeStream()
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "stderr", stderr)
    LoggerFactory.instance().bootstrap()
    assert stderr.reconfigure_calls == []


def test_bootstrap_without_console_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stderr", None)
    LoggerFactory.instance().bootstrap()
    get_logger().info("sem console")  # não deve falhar sem sys.stderr (pythonw)


# --- usuário (RF-014) --------------------------------------------------------------------


def test_default_user_comes_from_getpass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read_log_lines: ReadLines
) -> None:
    monkeypatch.setattr(logger_module.getpass, "getuser", lambda: "joao.silva")
    setup_logging(tmp_path, console=False)
    get_logger().info("x")
    assert "[joao.silva] x" in read_log_lines(tmp_path)[0]


def test_default_and_bound_users(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, user="robo01", console=False)
    get_logger().info("x")
    get_logger(user="ana").info("y")
    lines = read_log_lines(tmp_path)
    assert lines[0].endswith("[robo01] x")
    assert lines[1].endswith("[ana] y")


def test_module_level_logger_follows_later_default_user(
    tmp_path: Path, read_log_lines: ReadLines
) -> None:
    module_logger = get_logger()  # obtido antes, como `log = get_logger()` no import
    setup_logging(tmp_path, user="svc_rpa", console=False)
    module_logger.info("herdou")
    assert read_log_lines(tmp_path)[0].endswith("[svc_rpa] herdou")


def test_user_with_brackets_is_sanitized(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, user="a]b", console=False)
    get_logger().info("x")
    get_logger(user="c[d\ne").info("y")
    lines = read_log_lines(tmp_path)
    assert "[a_b] x" in lines[0]
    assert "[c_d_e] y" in lines[1]


def test_directly_bound_invalid_user_is_fixed_by_patcher(
    tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path, user="robo01", console=False)
    loguru_logger.bind(user="").info("vazio")
    loguru_logger.bind(user=" x]y ").info("sujo")
    lines = read_log_lines(tmp_path)
    assert lines[0].endswith("[robo01] vazio")
    assert lines[1].endswith("[x_y] sujo")


@pytest.mark.parametrize(
    ("value", "expected"),
    [("ana", "ana"), ("  ana  ", "ana"), ("a]b", "a_b"), ("[x]", "_x_"), ("l1\r\nl2", "l1__l2")],
)
def test_resolve_user_explicit(value: str, expected: str) -> None:
    assert resolve_user(value) == expected


@pytest.mark.parametrize("value", [None, "", "   "])
def test_resolve_user_falls_back_to_getpass(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    monkeypatch.setattr(logger_module.getpass, "getuser", lambda: "svc_rpa")
    assert resolve_user(value) == "svc_rpa"


@pytest.mark.parametrize("error", [OSError("sem usuário"), KeyError("USER"), ImportError("pwd")])
def test_resolve_user_unknown_when_getpass_fails(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def fail() -> str:
        raise error

    monkeypatch.setattr(logger_module.getpass, "getuser", fail)
    assert resolve_user() == UNKNOWN_USER


def test_resolve_user_unknown_when_getpass_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(logger_module.getpass, "getuser", lambda: "  ")
    assert resolve_user() == UNKNOWN_USER


# --- arquivo, rotação e retenção (RF-015) ------------------------------------------------


def test_file_sink_arguments(tmp_path: Path, mocker: pytest.MockFixture) -> None:
    spy = mocker.spy(loguru_logger, "add")
    setup_logging(tmp_path, file_prefix="demo_proj", console=False)
    [call] = [c for c in spy.call_args_list if str(c.args[0]).endswith(".log")]
    assert call.args[0] == str(tmp_path / "demo_proj_{time:YYYY-MM-DD}.log")
    assert call.kwargs["format"] == LOG_FORMAT
    assert call.kwargs["rotation"] == "00:00"
    assert call.kwargs["encoding"] == "utf-8"
    assert call.kwargs["enqueue"] is True
    assert callable(call.kwargs["retention"])
    assert call.kwargs["diagnose"] is False
    assert call.kwargs["catch"] is True
    assert call.kwargs["backtrace"] is True


def test_console_sink_does_not_expose_variables(mocker: pytest.MockFixture) -> None:
    spy = mocker.spy(loguru_logger, "add")
    setup_logging(console=True)
    [call] = spy.call_args_list
    assert call.args[0] is sys.stderr
    assert call.kwargs["format"] == LOG_FORMAT
    assert call.kwargs["diagnose"] is False
    assert call.kwargs["colorize"] is None


def test_file_name_uses_the_execution_date(tmp_path: Path) -> None:
    with freeze_time("2026-11-24 10:00:00"):
        setup_logging(tmp_path, file_prefix="demo_proj", console=False)
        get_logger().info("x")
        shutdown_logging()
    assert [p.name for p in tmp_path.iterdir()] == ["demo_proj_2026-11-24.log"]


def test_cleanup_removes_only_files_older_than_retention(tmp_path: Path) -> None:
    old = tmp_path / "demo_2026-01-01.log"
    recent = tmp_path / "demo_2026-06-01.log"
    other = tmp_path / "antigo.txt"
    folder = tmp_path / "pasta.log"
    for path in (old, recent, other):
        path.write_text("x", encoding="utf-8")
    folder.mkdir()
    _age_file(old, 181)
    _age_file(recent, 179)
    _age_file(other, 400)
    _age_file(folder, 400)
    assert cleanup_old_logs(tmp_path) == 1
    assert not old.exists()
    assert recent.exists()
    assert other.exists()
    assert folder.exists()


def test_cleanup_with_custom_retention_and_pattern(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("x", encoding="utf-8")
    _age_file(target, 10)
    assert cleanup_old_logs(tmp_path, retention_days=5, pattern="*.txt") == 1


def test_cleanup_of_missing_directory_returns_zero(tmp_path: Path) -> None:
    assert cleanup_old_logs(tmp_path / "nao_existe") == 0


def test_cleanup_locked_file_logs_warning_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read_log_lines: ReadLines
) -> None:
    audit = tmp_path / "audit"
    logs = tmp_path / "logs"
    logs.mkdir()
    locked = logs / "demo_2025-01-01.log"
    removable = logs / "demo_2025-01-02.log"
    for path in (locked, removable):
        path.write_text("x", encoding="utf-8")
        _age_file(path, 200)
    setup_logging(audit, console=False)
    original_unlink = Path.unlink

    def fake_unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name == locked.name:
            raise PermissionError("arquivo em uso por outro processo")
        original_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", fake_unlink)
    assert cleanup_old_logs(logs) == 1
    assert locked.exists()
    assert not removable.exists()
    [warning] = [line for line in read_log_lines(audit) if "[WARNING]" in line]
    assert "Não foi possível remover o log antigo" in warning
    assert locked.name in warning


def test_configure_runs_cleanup_on_startup(tmp_path: Path) -> None:
    old = tmp_path / "demo_2025-01-01.log"
    old.write_text("x", encoding="utf-8")
    _age_file(old, 365)
    setup_logging(tmp_path, file_prefix="demo", console=False)
    assert not old.exists()


def test_safe_retention_removes_old_and_never_raises(tmp_path: Path) -> None:
    old = tmp_path / "a.log"
    recent = tmp_path / "b.log"
    for path in (old, recent):
        path.write_text("x", encoding="utf-8")
    _age_file(old, LOG_RETENTION_DAYS + 1)
    logger_module._safe_retention([str(old), str(recent), str(tmp_path / "inexistente.log")])
    assert not old.exists()
    assert recent.exists()


# --- interceptação do logging padrão (RF-016) -------------------------------------------


def test_stdlib_warning_is_redirected_with_origin(
    tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path, user="ana", console=False)
    logging.getLogger("selenium").warning("w")
    logging.getLogger("selenium").info("i")
    lines = read_log_lines(tmp_path)
    assert len(lines) == 1
    assert LOG_LINE_REGEX.match(lines[0])
    assert re.search(r"\[WARNING\] \[test_logger\.py\] \[\d+\] \[ana\] w$", lines[0])


def test_intercepted_loggers_get_the_configured_level(tmp_path: Path) -> None:
    setup_logging(tmp_path, console=False)
    for name in INTERCEPTED_LOGGERS:
        assert logging.getLogger(name).level == logging.WARNING
    intercept_standard_logging("DEBUG", loggers=("selenium",))
    assert logging.getLogger("selenium").level == logging.DEBUG
    assert any(isinstance(h, InterceptHandler) for h in logging.getLogger().handlers)


def test_stdlib_exception_and_custom_level(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, level="DEBUG", console=False)
    other = logging.getLogger("biblioteca.qualquer")
    other.log(15, "nível numérico")
    try:
        raise RuntimeError("erro de biblioteca")
    except RuntimeError:
        other.exception("com traceback")
    lines = read_log_lines(tmp_path)
    assert "[DEBUG]" in lines[0] and lines[0].endswith("nível numérico")
    assert "[ERROR]" in lines[1] and lines[1].endswith("com traceback")
    assert lines[2].startswith("Traceback")
    assert all(LOG_LINE_REGEX.match(line) for line in (lines[0], lines[1]))


def test_reset_removes_intercept_handler(tmp_path: Path) -> None:
    setup_logging(tmp_path, console=False)
    LoggerFactory.instance().reset()
    assert not any(isinstance(h, InterceptHandler) for h in logging.getLogger().handlers)
    assert logging.getLogger("selenium").level == logging.NOTSET


# --- mascaramento de segredos (RF-017) ---------------------------------------------------


def test_credential_password_is_masked(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, console=False)
    provider = MemoryCredentialProvider({"rpa3003/demo/dev/portal": ("ana", "S3nh@Forte")})
    cred = get_credential("rpa3003/demo/dev/portal", provider=provider)
    get_logger().info(f"senha={cred.password}")
    content = "\n".join(read_log_lines(tmp_path))
    assert "senha=****" in content
    assert "S3nh@Forte" not in content
    assert "S3nh@Forte" not in repr(cred)
    assert "S3nh@Forte" not in str(cred)


def _fail_login(password: str) -> None:
    try:
        raise ConnectionError(f"401 para ana:{password}")
    except ConnectionError as exc:
        raise RuntimeError(f"login recusado com {password}") from exc


def test_secret_in_exception_is_masked_in_traceback(
    tmp_path: Path, read_log_lines: ReadLines, capsys: pytest.CaptureFixture[str]
) -> None:
    setup_logging(tmp_path, user="ana", console=True)
    password = "S3nh@Forte"
    register_secret(password)
    try:
        _fail_login(password)
    except RuntimeError as exc:
        get_logger().opt(exception=exc).error("Falha no step 'login': {}", exc)
    lines = read_log_lines(tmp_path)
    assert lines[0].endswith("[ana] Falha no step 'login': login recusado com ****")
    assert lines[1] == "Traceback (most recent call last):"
    assert "ConnectionError: 401 para ana:****" in lines  # a causa encadeada também é mascarada
    assert "The above exception was the direct cause of the following exception:" in lines
    assert any("in _fail_login" in line for line in lines)  # o diagnóstico continua útil
    assert lines[-1] == "RuntimeError: login recusado com ****"
    assert password not in "\n".join(lines) + capsys.readouterr().err


def test_secret_escaped_by_repr_is_masked_in_traceback(
    tmp_path: Path, read_log_lines: ReadLines
) -> None:
    """`KeyError` e listas de argumentos exibem `repr(senha)`, que escapa a barra invertida."""
    setup_logging(tmp_path, console=False)
    password = "dom\\S3nha"
    register_secret(password)
    try:
        raise KeyError(password)
    except KeyError:
        get_logger().exception("falhou")
    lines = read_log_lines(tmp_path)
    assert lines[-1] == "KeyError: '****'"


def test_secret_in_stdlib_logging_traceback_is_masked(
    tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path, console=False)
    password = "S3nh@Forte"
    register_secret(password)
    try:
        raise RuntimeError(f"proxy http://ana:{password}@proxy")
    except RuntimeError:
        logging.getLogger("urllib3").exception("erro de proxy")
    lines = read_log_lines(tmp_path)
    assert lines[-1] == "RuntimeError: proxy http://ana:****@proxy"


def test_traceback_without_secret_keeps_the_native_format(tmp_path: Path) -> None:
    """Sem segredo exposto, o traceback continua com o loguru (inclusive em outros sinks)."""
    setup_logging(tmp_path, console=False)
    register_secret("S3nh@Forte")
    records: list[Any] = []
    handler = loguru_logger.add(lambda message: records.append(message.record))
    try:
        raise ValueError("valor ruim")
    except ValueError:
        get_logger().exception("falhou")
    finally:
        loguru_logger.remove(handler)
    assert records[0]["message"] == "falhou"
    assert isinstance(records[0]["exception"].value, ValueError)


def test_exception_option_outside_except_block(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, console=False)
    register_secret("S3nh@Forte")
    get_logger().opt(exception=True).error("sem exceção ativa")
    assert read_log_lines(tmp_path)[0].endswith("sem exceção ativa")


def test_short_secrets_are_ignored(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, console=False)
    register_secret("abc")
    get_logger().info("abc")
    assert read_log_lines(tmp_path)[0].endswith("] abc")


def test_longer_secrets_are_masked_first(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, console=False)
    register_secret("abcd")
    register_secret("abcdef")
    get_logger().info("v=abcdef w=abcd")
    assert read_log_lines(tmp_path)[0].endswith("v=**** w=****")


def test_masking_applies_to_formatted_arguments(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, console=False)
    register_secret("Xyz123!")
    get_logger(user="ana").info("login {} {}", "usuario", "Xyz123!")
    assert read_log_lines(tmp_path)[0].endswith("login usuario ****")


def test_clear_secrets_stops_masking(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, console=False)
    register_secret("segredo1")
    clear_secrets()
    get_logger().info("segredo1")
    assert read_log_lines(tmp_path)[0].endswith("segredo1")


def test_reset_clears_secrets(tmp_path: Path, read_log_lines: ReadLines) -> None:
    register_secret("segredo2")
    LoggerFactory.instance().reset()
    setup_logging(tmp_path, console=False)
    get_logger().info("segredo2")
    assert read_log_lines(tmp_path)[0].endswith("segredo2")
