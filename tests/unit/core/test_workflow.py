"""Testes de `core/workflow.py`: RF-005 a RF-011, tabela de §9.4 e `parse_run_args`."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import psutil
import pytest

from rpa_3003.core import workflow as workflow_module
from rpa_3003.core.config import ON_ERROR_STEP, Environment, ProjectPaths
from rpa_3003.core.exceptions import (
    BusinessError,
    ConfigError,
    CredentialError,
    CredentialNotFoundError,
    ProjectLockedError,
    RPASystemError,
    StepLoadError,
)
from rpa_3003.core.logger import get_logger, setup_logging
from rpa_3003.core.workflow import (
    EXIT_CODES,
    ExecutionContext,
    Orchestrator,
    ProjectLock,
    RunArguments,
    RunStatus,
    Steps,
    WorkflowResult,
    WorkflowRunner,
    classify_error,
    generate_run_id,
    load_steps,
    parse_run_args,
    retry,
    run_project,
)

LOG_LINE_REGEX = re.compile(
    r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] "
    r"\[(TRACE|DEBUG|INFO|SUCCESS|WARNING|ERROR|CRITICAL)\] "
    r"\[[^\[\]]+\.py\] \[\d+\] \[[^\[\]\r\n]+\] .*$"
)
RUN_ID_REGEX = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
FAILING_STEP = "processa_dados"

MakeProject = Callable[..., Path]
ReadLines = Callable[[Path], list[str]]
LoadOrchestrate = Callable[[Path], Orchestrator]

MARKER_BODY = "    from pathlib import Path\n    Path(context.paths.root, 'executou.txt').touch()\n"


def _context(root: Path, env: Environment = Environment.DEV) -> ExecutionContext:
    setup_logging(root / "logs", user="ana", console=False)
    return ExecutionContext(
        project_name="demo_proj",
        env=env,
        paths=ProjectPaths.from_root(root),
        user="ana",
        run_id=generate_run_id(),
        started_at=datetime.now(),
        logger=get_logger(),
    )


class Recorder:
    """Steps falsos (módulos em memória) que registram chamadas, argumentos e o estado visto."""

    def __init__(
        self,
        failures: dict[str, BaseException] | None = None,
        returns: dict[str, Any] | None = None,
    ) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.contexts: list[ExecutionContext] = []
        self.seen: dict[str, tuple[RunStatus, str | None, BaseException | None]] = {}
        self.failures = failures or {}
        self.returns = returns or {}

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def module(self, name: str) -> ModuleType:
        def run(context: ExecutionContext, *args: Any) -> Any:
            self.calls.append((name, args))
            self.contexts.append(context)
            self.seen[name] = (context.status, context.failed_step, context.error)
            if name in self.failures:
                raise self.failures[name]
            return self.returns.get(name)

        module = ModuleType(f"workflows.dev.{name}")
        module.run = run  # type: ignore[attr-defined]
        return module

    def steps(
        self,
        context: ExecutionContext,
        names: tuple[str, ...] = ("a", "b", "c"),
        *,
        on_error: bool = True,
    ) -> Steps:
        modules = {name: self.module(name) for name in names}
        return Steps(context, modules, self.module(ON_ERROR_STEP) if on_error else None)


def abc(context: ExecutionContext, steps: Steps) -> None:
    steps.a.run(context)
    steps.b.run(context)
    steps.c.run(context)


def _run(
    tmp_path: Path,
    recorder: Recorder,
    orchestrate: Orchestrator = abc,
    **kwargs: Any,
) -> tuple[WorkflowResult, ExecutionContext]:
    context = _context(tmp_path)
    names = kwargs.pop("names", ("a", "b", "c"))
    steps = recorder.steps(context, names, **kwargs)
    return WorkflowRunner(context, orchestrate, steps).run(), context


def _step_source(body: str, signature: str = "context") -> str:
    return f"from __future__ import annotations\n\n\ndef run({signature}):\n{body}"


def _main_source(body: str) -> str:
    return f"from __future__ import annotations\n\n\ndef orchestrate(context, steps):\n{body}"


def _log_text(root: Path, read_log_lines: ReadLines) -> list[str]:
    return read_log_lines(root / "logs")


# --- tipos básicos -----------------------------------------------------------------------


def test_run_status_values_and_exit_codes() -> None:
    assert [s.value for s in RunStatus] == [
        "success",
        "business_error",
        "system_error",
        "config_error",
        "interrupted",
    ]
    assert EXIT_CODES == {
        RunStatus.SUCCESS: 0,
        RunStatus.SYSTEM_ERROR: 1,
        RunStatus.BUSINESS_ERROR: 3,
        RunStatus.CONFIG_ERROR: 4,
        RunStatus.INTERRUPTED: 130,
    }


def test_execution_context_defaults(tmp_path: Path) -> None:
    context = _context(tmp_path)
    assert context.extra_args == []
    assert context.shared == {}
    assert context.is_success is True
    context.status = RunStatus.BUSINESS_ERROR
    assert context.is_success is False


def test_workflow_result_duration_and_exit_code() -> None:
    start = datetime(2026, 11, 24, 8, 0, 0)
    result = WorkflowResult(
        RunStatus.BUSINESS_ERROR,
        "id",
        Environment.DEV,
        start,
        start + timedelta(seconds=2.5),
        "concilia_lancamentos",
        "Total divergente",
    )
    assert result.duration_seconds == 2.5
    assert result.exit_code == 3


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (BusinessError("x"), RunStatus.BUSINESS_ERROR),
        (ConfigError("x"), RunStatus.CONFIG_ERROR),
        (StepLoadError("x"), RunStatus.CONFIG_ERROR),
        (CredentialError("x"), RunStatus.CONFIG_ERROR),
        (CredentialNotFoundError("x"), RunStatus.CONFIG_ERROR),
        (KeyboardInterrupt(), RunStatus.INTERRUPTED),
        (RPASystemError("x"), RunStatus.SYSTEM_ERROR),
        (ValueError("x"), RunStatus.SYSTEM_ERROR),
        (SystemExit(3), RunStatus.SYSTEM_ERROR),
    ],
)
def test_classify_error(error: BaseException, status: RunStatus) -> None:
    assert classify_error(error) is status


def test_generate_run_id_format() -> None:
    run_id = generate_run_id(datetime(2026, 11, 24, 8, 0, 1))
    assert run_id.startswith("20261124-080001-")
    assert RUN_ID_REGEX.match(run_id)
    assert RUN_ID_REGEX.match(generate_run_id())
    assert generate_run_id() != generate_run_id()


# --- WorkflowRunner, Steps e Step (RF-007, RF-008, RF-009) -------------------------------


def test_runner_requires_callable_orchestrate(tmp_path: Path) -> None:
    context = _context(tmp_path)
    steps = Recorder().steps(context)
    with pytest.raises(ConfigError, match=r"orchestrate\(context, steps\)"):
        WorkflowRunner(context, "orchestrate", steps)  # type: ignore[arg-type]


def test_runner_success_order_same_context_and_logs(
    tmp_path: Path, read_log_lines: ReadLines
) -> None:
    recorder = Recorder()
    result, context = _run(tmp_path, recorder)
    assert recorder.names == ["a", "b", "c"]
    assert all(seen is context for seen in recorder.contexts)
    assert ON_ERROR_STEP not in recorder.seen
    assert result.status is RunStatus.SUCCESS
    assert result.exit_code == 0
    assert result.failed_step is None
    assert result.error_message is None
    assert result.run_id == context.run_id
    assert result.env is Environment.DEV
    assert result.finished_at >= result.started_at
    lines = read_log_lines(tmp_path / "logs")
    for name in ("a", "b", "c"):
        assert any(line.endswith(f"Iniciando step '{name}'") for line in lines)
        assert any(
            re.search(rf"Step '{name}' finalizado em \d+\.\d{{2}}s$", line) for line in lines
        )
    assert all("[workflow.py]" in line for line in lines)


def test_return_values_are_passed_between_steps(tmp_path: Path) -> None:
    registros = [{"id": 1}, {"id": 2}]
    recorder = Recorder(returns={"chama_api": registros, "insere_dados_sistema": 2})
    results: list[Any] = []

    def orchestrate(context: ExecutionContext, steps: Steps) -> None:
        recebidos = steps.chama_api.run(context)
        inseridos = steps.insere_dados_sistema.run(context, recebidos)
        results.append(inseridos)
        steps.envia_notificacao.run(context, inseridos)

    names = ("chama_api", "insere_dados_sistema", "envia_notificacao")
    result, _ = _run(tmp_path, recorder, orchestrate, names=names)
    assert result.status is RunStatus.SUCCESS
    assert recorder.calls[1][0] == "insere_dados_sistema"
    assert recorder.calls[1][1][0] is registros
    assert results == [2]
    assert recorder.calls[2] == ("envia_notificacao", (2,))


def test_step_proxy_passes_keyword_arguments(tmp_path: Path) -> None:
    received: dict[str, Any] = {}

    def run(context: ExecutionContext, *, canal: str) -> str:
        received["canal"] = canal
        return "enviado"

    module = ModuleType("workflows.dev.envia_notificacao")
    module.run = run  # type: ignore[attr-defined]
    context = _context(tmp_path)
    steps = Steps(context, {"envia_notificacao": module})
    assert steps.envia_notificacao.run(context, canal="email") == "enviado"
    assert received == {"canal": "email"}


def test_shared_dict_passes_objects_between_steps(tmp_path: Path) -> None:
    seen: list[Any] = []

    def orchestrate(context: ExecutionContext, steps: Steps) -> None:
        steps.a.run(context)
        seen.append(context.shared["x"])

    def run_a(context: ExecutionContext) -> None:
        context.shared["x"] = 1

    module = ModuleType("workflows.dev.a")
    module.run = run_a  # type: ignore[attr-defined]
    context = _context(tmp_path)
    WorkflowRunner(context, orchestrate, Steps(context, {"a": module})).run()
    assert seen == [1]


def test_step_failure_stops_sequence_and_calls_on_error_once(tmp_path: Path) -> None:
    error = RPASystemError("falhou")
    recorder = Recorder({"b": error})
    result, context = _run(tmp_path, recorder)
    assert recorder.names == ["a", "b", ON_ERROR_STEP]
    assert recorder.seen[ON_ERROR_STEP] == (RunStatus.SYSTEM_ERROR, "b", error)
    assert recorder.contexts[-1] is context
    assert result.status is RunStatus.SYSTEM_ERROR
    assert result.failed_step == "b"
    assert result.error_message == "falhou"


def test_on_error_runs_with_framework_logs(tmp_path: Path, read_log_lines: ReadLines) -> None:
    _run(tmp_path, Recorder({"a": RuntimeError("x")}))
    lines = read_log_lines(tmp_path / "logs")
    assert any(line.endswith("Iniciando step 'on_error'") for line in lines)
    assert any(re.search(r"Step 'on_error' finalizado em \d+\.\d{2}s$", line) for line in lines)


def test_failure_without_on_error_module(tmp_path: Path, read_log_lines: ReadLines) -> None:
    recorder = Recorder({"b": BusinessError("regra")})
    result, _ = _run(tmp_path, recorder, on_error=False)
    assert recorder.names == ["a", "b"]
    assert result.status is RunStatus.BUSINESS_ERROR
    assert result.exit_code == 3
    assert not any("on_error" in line for line in read_log_lines(tmp_path / "logs"))


def test_business_error_is_logged_without_traceback(
    tmp_path: Path, read_log_lines: ReadLines
) -> None:
    error = BusinessError("Total divergente", context={"total": 1520.4, "esperado": 1530.4})
    recorder = Recorder({"b": error})
    result, _ = _run(tmp_path, recorder)
    assert recorder.seen[ON_ERROR_STEP][:2] == (RunStatus.BUSINESS_ERROR, "b")
    assert result.exit_code == 3
    lines = read_log_lines(tmp_path / "logs")
    [line] = [line for line in lines if "Erro de negócio" in line]
    assert "[ERROR]" in line
    assert line.endswith(
        "Erro de negócio no step 'b': Total divergente (total=1520.4, esperado=1530.4)"
    )
    assert not any(line.startswith("Traceback") for line in lines)


def test_system_error_is_logged_with_traceback(tmp_path: Path, read_log_lines: ReadLines) -> None:
    result, _ = _run(tmp_path, Recorder({"b": RPASystemError("Portal indisponível")}))
    assert result.status is RunStatus.SYSTEM_ERROR
    lines = read_log_lines(tmp_path / "logs")
    index = next(i for i, line in enumerate(lines) if "Falha no step" in line)
    assert lines[index].endswith("Falha no step 'b': RPASystemError: Portal indisponível")
    assert lines[index + 1].startswith("Traceback")


def test_on_error_failure_does_not_mask_original_error(
    tmp_path: Path, read_log_lines: ReadLines
) -> None:
    recorder = Recorder({"b": BusinessError("regra"), ON_ERROR_STEP: RuntimeError("quebrou")})
    result, context = _run(tmp_path, recorder)
    assert result.status is RunStatus.BUSINESS_ERROR
    assert result.failed_step == "b"
    assert isinstance(context.error, BusinessError)
    lines = read_log_lines(tmp_path / "logs")
    assert any(
        "[ERROR]" in line and line.endswith("Falha no step 'on_error': RuntimeError: quebrou")
        for line in lines
    )
    assert not any("Step 'on_error' finalizado" in line for line in lines)


def test_keyboard_interrupt_in_on_error_is_contained(tmp_path: Path) -> None:
    recorder = Recorder({"a": RuntimeError("x"), ON_ERROR_STEP: KeyboardInterrupt()})
    result, _ = _run(tmp_path, recorder)
    assert result.status is RunStatus.SYSTEM_ERROR
    assert result.failed_step == "a"


def test_caught_step_exception_is_not_a_failure(tmp_path: Path) -> None:
    recorder = Recorder({"b": RPASystemError("instável")})

    def orchestrate(context: ExecutionContext, steps: Steps) -> None:
        steps.a.run(context)
        try:
            steps.b.run(context)
        except RPASystemError:
            context.logger.warning("Seguindo sem b")
        steps.c.run(context)

    result, _ = _run(tmp_path, recorder, orchestrate)
    assert recorder.names == ["a", "b", "c"]
    assert result.status is RunStatus.SUCCESS
    assert result.failed_step is None


def test_try_finally_runs_final_step_and_keeps_failed_step(tmp_path: Path) -> None:
    recorder = Recorder({"b": BusinessError("regra")})

    def orchestrate(context: ExecutionContext, steps: Steps) -> None:
        try:
            steps.a.run(context)
            steps.b.run(context)
        finally:
            steps.c.run(context)

    result, _ = _run(tmp_path, recorder, orchestrate)
    assert recorder.names == ["a", "b", "c", ON_ERROR_STEP]
    assert result.status is RunStatus.BUSINESS_ERROR
    assert result.failed_step == "b"


def test_error_outside_steps_uses_orchestrator_name(tmp_path: Path) -> None:
    def fluxo(context: ExecutionContext, steps: Steps) -> None:
        steps.a.run(context)
        raise BusinessError("Nenhum registro para processar")

    result, _ = _run(tmp_path, Recorder(), fluxo)
    assert result.status is RunStatus.BUSINESS_ERROR
    assert result.failed_step == "fluxo"


def test_orchestrator_without_name_falls_back_to_orchestrate(tmp_path: Path) -> None:
    class Unnamed:
        def __call__(self, context: ExecutionContext, steps: Steps) -> None:
            raise RuntimeError("sem nome")

    result, _ = _run(tmp_path, Recorder(), Unnamed())
    assert result.failed_step == "orchestrate"


def test_wrapped_step_exception_keeps_step_name(tmp_path: Path) -> None:
    recorder = Recorder({"b": RPASystemError("timeout")})

    def orchestrate(context: ExecutionContext, steps: Steps) -> None:
        try:
            steps.b.run(context)
        except RPASystemError as exc:
            raise BusinessError("Portal recusou o lote") from exc

    result, context = _run(tmp_path, recorder, orchestrate)
    assert result.status is RunStatus.BUSINESS_ERROR
    assert result.failed_step == "b"
    assert isinstance(context.error, BusinessError)


def test_failed_step_lookup_survives_exception_cycles(tmp_path: Path) -> None:
    def orchestrate(context: ExecutionContext, steps: Steps) -> None:
        first = RuntimeError("primeira")
        second = RuntimeError("segunda")
        first.__context__ = second
        second.__context__ = first
        raise first

    result, _ = _run(tmp_path, Recorder(), orchestrate)
    assert result.failed_step == "orchestrate"


def test_keyboard_interrupt_in_step(tmp_path: Path, read_log_lines: ReadLines) -> None:
    recorder = Recorder({"b": KeyboardInterrupt()})
    result, _ = _run(tmp_path, recorder)
    assert recorder.names == ["a", "b", ON_ERROR_STEP]
    assert recorder.seen[ON_ERROR_STEP][0] is RunStatus.INTERRUPTED
    assert result.status is RunStatus.INTERRUPTED
    assert result.exit_code == 130
    assert result.error_message == "KeyboardInterrupt"
    lines = read_log_lines(tmp_path / "logs")
    assert any(
        "[WARNING]" in line and line.endswith("Execução interrompida pelo usuário no step 'b'")
        for line in lines
    )


@pytest.mark.parametrize("code", [0, None])
def test_system_exit_zero_counts_as_success(tmp_path: Path, code: int | None) -> None:
    recorder = Recorder({"b": SystemExit(code)})
    result, _ = _run(tmp_path, recorder)
    assert recorder.names == ["a", "b"]
    assert result.status is RunStatus.SUCCESS


def test_system_exit_non_zero_is_a_failure(tmp_path: Path) -> None:
    recorder = Recorder({"a": SystemExit(3)})
    result, _ = _run(tmp_path, recorder)
    assert recorder.names == ["a", ON_ERROR_STEP]
    assert result.status is RunStatus.SYSTEM_ERROR
    assert result.failed_step == "a"


def test_credential_error_in_step_is_config_error(tmp_path: Path) -> None:
    result, _ = _run(tmp_path, Recorder({"b": CredentialNotFoundError("sem credencial")}))
    assert result.status is RunStatus.CONFIG_ERROR
    assert result.exit_code == 4


def test_on_error_is_reserved_for_the_framework(tmp_path: Path) -> None:
    def orchestrate(context: ExecutionContext, steps: Steps) -> None:
        steps.on_error.run(context)

    recorder = Recorder()
    result, context = _run(tmp_path, recorder, orchestrate)
    assert result.status is RunStatus.CONFIG_ERROR
    assert result.failed_step == "orchestrate"
    assert "chamado automaticamente pelo framework" in str(context.error)
    assert recorder.names == [ON_ERROR_STEP]


def test_steps_attribute_rules(tmp_path: Path) -> None:
    context = _context(tmp_path)
    steps = Recorder().steps(context, ("a",))
    assert steps.a is steps.a
    for name in ("_privado", "Maiusculo", "__deepcopy__"):
        with pytest.raises(AttributeError):
            getattr(steps, name)
    assert not hasattr(steps, "__deepcopy__")
    assert repr(steps) == "<Steps env=dev carregados=['a']>"


def test_step_proxy_reads_module_attributes(tmp_path: Path) -> None:
    module = ModuleType("workflows.dev.calcula")
    module.run = lambda context: None  # type: ignore[attr-defined]
    module.TAXA = 0.1  # type: ignore[attr-defined]
    steps = Steps(_context(tmp_path), {"calcula": module})
    assert steps.calcula.TAXA == 0.1
    with pytest.raises(AttributeError):
        _ = steps.calcula._interno
    with pytest.raises(AttributeError):
        _ = steps.calcula.inexistente
    assert repr(steps.calcula) == "<Step workflows.dev.calcula>"


# --- load_steps (RF-006) -----------------------------------------------------------------


def test_load_steps_preloads_main_py_steps_of_the_selected_env(make_project: MakeProject) -> None:
    root = make_project(files={"workflows/dev/calculos.py": "VALOR = 1\n"})
    steps = load_steps(_context(root))
    assert repr(steps) == (
        "<Steps env=dev carregados=['finaliza_processo', 'prepara_ambiente', 'processa_dados']>"
    )
    assert sys.path[0] == str(root)
    assert "workflows.dev.prepara_ambiente" in sys.modules
    assert "workflows.dev.calculos" not in sys.modules
    assert not any(name.startswith("workflows.prd") for name in sys.modules)


def test_load_steps_moves_existing_root_to_front(make_project: MakeProject) -> None:
    root = make_project()
    sys.path.append(str(root))
    context = _context(root)
    load_steps(context)
    assert sys.path[0] == str(root)
    assert sys.path.count(str(root)) == 1
    load_steps(context)
    assert sys.path.count(str(root)) == 1


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        ("import modulo_inexistente_xyz\n\n\ndef run(context):\n    pass\n", "ModuleNotFoundError"),
        ("def run(context)\n    pass\n", "SyntaxError"),
        ("def executar(context):\n    pass\n", "função 'run(context)' não encontrada"),
        ("run = 42\n", "função 'run(context)' não encontrada"),
        ("def run():\n    pass\n", "deve receber 'context' como primeiro parâmetro"),
        ("def run(*, context):\n    pass\n", "deve receber 'context' como primeiro parâmetro"),
        ("raise RuntimeError('quebrou no import')\n", "RuntimeError: quebrou no import"),
    ],
)
def test_load_steps_failures_raise_step_load_error(
    make_project: MakeProject, source: str, reason: str
) -> None:
    root = make_project(files={"workflows/prd/finaliza_processo.py": source})
    with pytest.raises(StepLoadError) as info:
        load_steps(_context(root, Environment.PRD))
    message = str(info.value)
    assert message.startswith("Falha ao carregar step 'workflows.prd.finaliza_processo': ")
    assert reason in message


@pytest.mark.parametrize(
    "signature", ["context, registros", "context, registros, *, limite=10", "*args"]
)
def test_load_steps_accepts_free_step_signatures(make_project: MakeProject, signature: str) -> None:
    root = make_project(
        files={"workflows/dev/processa_dados.py": _step_source("    pass\n", signature)}
    )
    load_steps(_context(root))


@pytest.mark.parametrize("signature", ["context, extra", ""])
def test_load_steps_on_error_signature(make_project: MakeProject, signature: str) -> None:
    root = make_project(files={"workflows/dev/on_error.py": _step_source("    pass\n", signature)})
    with pytest.raises(StepLoadError, match="exatamente 1 parâmetro \\(context\\)") as info:
        load_steps(_context(root))
    assert "workflows.dev.on_error" in str(info.value)


def test_load_steps_new_step_missing_in_prd(make_project: MakeProject) -> None:
    main = _main_source(
        "    steps.prepara_ambiente.run(context)\n    steps.novo_step.run(context)\n"
    )
    root = make_project(
        files={"main.py": main, "workflows/dev/novo_step.py": _step_source("    pass\n")}
    )
    load_steps(_context(root, Environment.DEV))
    with pytest.raises(StepLoadError, match=r"'workflows\.prd\.novo_step': ModuleNotFoundError"):
        load_steps(_context(root, Environment.PRD))


def test_load_steps_skips_invalid_names_of_main_py(make_project: MakeProject) -> None:
    main = _main_source(
        "    steps.prepara_ambiente.run(context)\n"
        "    steps.on_error.run(context)\n"
        "    steps.Invalido.run(context)\n"
    )
    root = make_project(files={"main.py": main})
    assert repr(load_steps(_context(root))) == "<Steps env=dev carregados=['prepara_ambiente']>"


def test_load_steps_without_main_py_loads_lazily(make_project: MakeProject) -> None:
    root = make_project(files={"main.py": None})
    context = _context(root)
    steps = load_steps(context)
    assert repr(steps) == "<Steps env=dev carregados=[]>"
    steps.processa_dados.run(context)
    assert context.shared["calls"] == ["workflows.dev.processa_dados"]


def test_load_steps_main_py_syntax_error(make_project: MakeProject) -> None:
    root = make_project(files={"main.py": "def orchestrate(context, steps)\n    pass\n"})
    with pytest.raises(StepLoadError, match="erro de sintaxe na linha 1"):
        load_steps(_context(root))


def test_load_steps_unreadable_signature(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_project()

    def broken_signature(obj: object) -> None:
        raise ValueError("sem assinatura")

    monkeypatch.setattr(workflow_module.inspect, "signature", broken_signature)
    with pytest.raises(StepLoadError, match="assinatura de 'run' ilegível"):
        load_steps(_context(root))


def test_lazy_step_failure_is_attributed_to_the_step(make_project: MakeProject) -> None:
    root = make_project()

    def orchestrate(context: ExecutionContext, steps: Steps) -> None:
        getattr(steps, "nao_declarado").run(context)  # noqa: B009 - acesso indireto proposital

    context = _context(root)
    result = WorkflowRunner(context, orchestrate, load_steps(context)).run()
    assert result.status is RunStatus.CONFIG_ERROR
    assert result.failed_step == "nao_declarado"
    assert "workflows.dev.nao_declarado" in (result.error_message or "")


# --- run_project (RF-005, RF-006, RF-008, RF-009) ---------------------------------------


def test_manual_project_runs_and_log_matches_regex(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, read_log_lines: ReadLines
) -> None:
    root = make_project()
    assert run_project(root, load_orchestrate(root), ["--user", "robo01"]) == 0
    [log_file] = list((root / "logs").glob("*.log"))
    assert re.fullmatch(r"demo_proj_\d{4}-\d{2}-\d{2}\.log", log_file.name)
    lines = _log_text(root, read_log_lines)
    assert lines
    assert all(LOG_LINE_REGEX.match(line) for line in lines)
    assert all("[robo01]" in line for line in lines)
    assert not list(root.glob(".rpa3003_*.lock"))


def test_project_with_free_named_steps_data_flow_and_on_error(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, read_log_lines: ReadLines
) -> None:
    main = _main_source(
        "    steps.prepara_ambiente.run(context)\n"
        "    registros = steps.chama_api.run(context)\n"
        "    inseridos = steps.insere_dados_sistema.run(context, registros)\n"
        "    steps.envia_notificacao.run(context, inseridos)\n"
    )
    files = {
        "main.py": main,
        "workflows/dev/chama_api.py": _step_source(
            "    if context.extra_args == ['--falhar']:\n"
            "        from rpa_3003.core.exceptions import BusinessError\n"
            "        raise BusinessError('API sem registros')\n"
            "    return [{'id': 1}, {'id': 2}, {'id': 3}]\n"
        ),
        "workflows/dev/insere_dados_sistema.py": _step_source(
            "    return len(registros)\n", "context, registros"
        ),
        "workflows/dev/envia_notificacao.py": _step_source(
            "    from pathlib import Path\n"
            "    Path(context.paths.output, 'inseridos.txt').write_text(str(inseridos))\n",
            "context, inseridos",
        ),
        "workflows/dev/on_error.py": _step_source(
            "    from pathlib import Path\n"
            "    texto = f'{context.status.value}|{context.failed_step}|{context.error}'\n"
            "    Path(context.paths.output, 'on_error.txt').write_text(texto, encoding='utf-8')\n"
        ),
    }
    root = make_project(files=files)
    output = root / "data" / "output"

    assert run_project(root, load_orchestrate(root), []) == 0
    assert (output / "inseridos.txt").read_text() == "3"
    assert not (output / "on_error.txt").exists()
    lines = _log_text(root, read_log_lines)
    assert all(LOG_LINE_REGEX.match(line) for line in lines)
    started = [line.rsplit(" ", 1)[-1] for line in lines if "Iniciando step" in line]
    assert started == [
        "'prepara_ambiente'",
        "'chama_api'",
        "'insere_dados_sistema'",
        "'envia_notificacao'",
    ]

    assert run_project(root, load_orchestrate(root), ["--", "--falhar"]) == 3
    assert (output / "on_error.txt").read_text(encoding="utf-8") == (
        "business_error|chama_api|API sem registros"
    )
    assert _log_text(root, read_log_lines)[-1].endswith(
        "status=business_error duração=00:00:00 exit_code=3 failed_step=chama_api"
    )


def test_header_and_footer_lines(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, read_log_lines: ReadLines
) -> None:
    root = make_project()
    assert run_project(root, load_orchestrate(root), ["--user", "robo01"]) == 0
    lines = _log_text(root, read_log_lines)
    assert re.search(
        r"\[INFO\] \[workflow\.py\] \[\d+\] \[robo01\] Iniciando execução \| projeto=demo_proj "
        r"env=dev run_id=\d{8}-\d{6}-[0-9a-f]{6}$",
        lines[0],
    )
    assert re.search(
        r"Ambiente de execução \| usuário=robo01 host=\S+ pid=\d+ python=\d+\.\d+\.\d+ "
        r"rpa_3003=1\.0\.0$",
        lines[1],
    )
    assert re.search(
        r"\[INFO\] .*Execução finalizada \| status=success duração=\d{2}:\d{2}:\d{2} "
        r"exit_code=0 failed_step=-$",
        lines[-1],
    )
    assert not any("Argumentos extras" in line for line in lines)


def test_footer_of_failed_run_is_error(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, read_log_lines: ReadLines
) -> None:
    root = make_project(
        files={f"workflows/dev/{FAILING_STEP}.py": _step_source("    raise ValueError('x')\n")}
    )
    assert run_project(root, load_orchestrate(root), []) == 1
    footer = _log_text(root, read_log_lines)[-1]
    assert "[ERROR]" in footer
    assert footer.endswith(
        "status=system_error duração=00:00:00 exit_code=1 failed_step=" + FAILING_STEP
    )


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("    pass\n", 0),
        (
            "    from rpa_3003.core.exceptions import RPASystemError\n"
            "    raise RPASystemError('x')\n",
            1,
        ),
        ("    raise ValueError('x')\n", 1),
        (
            "    from rpa_3003.core.exceptions import BusinessError\n"
            "    raise BusinessError('x')\n",
            3,
        ),
        ("    from rpa_3003.core.exceptions import ConfigError\n    raise ConfigError('x')\n", 4),
        (
            "    from rpa_3003.core.credentials import get_credential\n"
            "    get_credential('rpa3003/demo/dev/inexistente')\n",
            4,
        ),
        ("    raise KeyboardInterrupt\n", 130),
    ],
    ids=["success", "system", "unexpected", "business", "config", "credential", "interrupted"],
)
def test_exit_code_table(
    make_project: MakeProject,
    load_orchestrate: LoadOrchestrate,
    memory_credentials: object,
    body: str,
    expected: int,
) -> None:
    root = make_project(files={f"workflows/dev/{FAILING_STEP}.py": _step_source(body)})
    assert run_project(root, load_orchestrate(root), []) == expected
    assert not list(root.glob(".rpa3003_*.lock"))


def test_default_env_is_dev(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, read_log_lines: ReadLines
) -> None:
    root = make_project()
    assert run_project(root, load_orchestrate(root), []) == 0
    lines = _log_text(root, read_log_lines)
    assert "env=dev" in lines[0]
    assert any(f"Executando workflows.dev.{FAILING_STEP} em dev" in line for line in lines)


def test_cli_env_beats_environment_variable(
    make_project: MakeProject,
    load_orchestrate: LoadOrchestrate,
    monkeypatch: pytest.MonkeyPatch,
    read_log_lines: ReadLines,
) -> None:
    monkeypatch.setenv("RPA3003_ENV", "prd")
    root = make_project()
    assert run_project(root, load_orchestrate(root), ["--env", "dev"]) == 0
    assert "env=dev" in _log_text(root, read_log_lines)[0]


def test_environment_variable_selects_env(
    make_project: MakeProject,
    load_orchestrate: LoadOrchestrate,
    monkeypatch: pytest.MonkeyPatch,
    read_log_lines: ReadLines,
) -> None:
    monkeypatch.setenv("RPA3003_ENV", "PRD")
    root = make_project()
    assert run_project(root, load_orchestrate(root), []) == 0
    assert "env=prd" in _log_text(root, read_log_lines)[0]


def test_env_argument_is_case_insensitive(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate
) -> None:
    root = make_project()
    assert run_project(root, load_orchestrate(root), ["--env", "PRD"]) == 0
    assert not any(name.startswith("workflows.dev") for name in sys.modules)
    assert f"workflows.prd.{FAILING_STEP}" in sys.modules


def test_dev_run_never_imports_prd(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate
) -> None:
    root = make_project()
    assert run_project(root, load_orchestrate(root), ["--env", "dev"]) == 0
    assert not any(name.startswith("workflows.prd") for name in sys.modules)


def test_invalid_env_argument_exits_with_usage_error(
    make_project: MakeProject,
    load_orchestrate: LoadOrchestrate,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = make_project()
    with pytest.raises(SystemExit) as info:
        run_project(root, load_orchestrate(root), ["--env", "hml"])
    assert info.value.code == 2
    assert "dev, prd" in capsys.readouterr().err


def test_main_py_in_subprocess_defaults_to_dev_and_rejects_hml(make_project: MakeProject) -> None:
    root = make_project()
    command = [sys.executable, "-X", "utf8", str(root / "main.py")]
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8", "RPA3003_CONSOLE_LOG": "false"}
    ok = subprocess.run(
        command, cwd=root, env=environment, capture_output=True, text=True, timeout=60
    )
    assert ok.returncode == 0, ok.stderr
    [log_file] = list((root / "logs").glob("*.log"))
    lines = log_file.read_text(encoding="utf-8").splitlines()
    assert "Iniciando execução | projeto=demo_proj env=dev" in lines[0]
    assert any(line.endswith("Iniciando step 'finaliza_processo'") for line in lines)

    bad = subprocess.run(
        [*command, "--env", "hml"],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert bad.returncode == 2
    assert "Valores aceitos: dev, prd" in bad.stderr


def test_invalid_env_variable_returns_4(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RPA3003_ENV", "hml")
    root = make_project()
    assert run_project(root, load_orchestrate(root), []) == 4


def test_runtime_dir_failure_returns_4(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_project()

    def fail(self: ProjectPaths) -> None:
        raise PermissionError("acesso negado")

    monkeypatch.setattr(ProjectPaths, "ensure_runtime_dirs", fail)
    assert run_project(root, load_orchestrate(root), []) == 4


def test_import_error_in_a_prd_step_runs_no_step(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, read_log_lines: ReadLines
) -> None:
    root = make_project(
        files={
            "workflows/prd/prepara_ambiente.py": _step_source(MARKER_BODY),
            "workflows/prd/finaliza_processo.py": "import modulo_inexistente_xyz\n",
            "workflows/prd/on_error.py": _step_source(MARKER_BODY),
        }
    )
    assert run_project(root, load_orchestrate(root), ["--env", "prd"]) == 4
    assert not (root / "executou.txt").exists()
    lines = _log_text(root, read_log_lines)
    assert not any("Iniciando step" in line for line in lines)
    assert any("[ERROR]" in line and "workflows.prd.finaliza_processo" in line for line in lines)
    assert "status=config_error" in lines[-1]


def test_step_not_yet_deployed_blocks_prd_before_any_step(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, read_log_lines: ReadLines
) -> None:
    main = _main_source(
        "    steps.prepara_ambiente.run(context)\n    steps.novo_step.run(context)\n"
    )
    root = make_project(
        files={
            "main.py": main,
            "workflows/dev/novo_step.py": _step_source("    pass\n"),
            "workflows/prd/prepara_ambiente.py": _step_source(MARKER_BODY),
        }
    )
    assert run_project(root, load_orchestrate(root), ["--env", "prd"]) == 4
    assert not (root / "executou.txt").exists()
    lines = _log_text(root, read_log_lines)
    assert not any("Iniciando step" in line for line in lines)
    assert any("[ERROR]" in line and "workflows.prd.novo_step" in line for line in lines)
    assert run_project(root, load_orchestrate(root), ["--env", "dev"]) == 0


def test_extra_args_and_run_id_reach_the_steps(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate
) -> None:
    body = (
        "    import json\n"
        "    from pathlib import Path\n"
        "    data = {'extra': context.extra_args, 'run_id': context.run_id}\n"
        "    destino = Path(context.paths.output, 'ctx.json')\n"
        "    destino.write_text(json.dumps(data), encoding='utf-8')\n"
    )
    root = make_project(files={f"workflows/dev/{FAILING_STEP}.py": _step_source(body)})
    assert run_project(root, load_orchestrate(root), ["--", "--data-ref", "2026-11"]) == 0
    data = json.loads((root / "data" / "output" / "ctx.json").read_text(encoding="utf-8"))
    assert data["extra"] == ["--data-ref", "2026-11"]
    assert RUN_ID_REGEX.match(data["run_id"])


def test_extra_args_are_logged_in_header(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, read_log_lines: ReadLines
) -> None:
    root = make_project()
    assert run_project(root, load_orchestrate(root), ["--", "--data-ref", "2026-11"]) == 0
    assert _log_text(root, read_log_lines)[2].endswith(
        "Argumentos extras | ['--data-ref', '2026-11']"
    )


def test_log_level_argument(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, read_log_lines: ReadLines
) -> None:
    body = "    context.logger.debug('mensagem de debug')\n"
    root = make_project(files={f"workflows/dev/{FAILING_STEP}.py": _step_source(body)})
    orchestrate = load_orchestrate(root)
    assert run_project(root, orchestrate, []) == 0
    assert not any("mensagem de debug" in line for line in _log_text(root, read_log_lines))
    assert run_project(root, orchestrate, ["--log-level", "debug"]) == 0
    assert any("mensagem de debug" in line for line in _log_text(root, read_log_lines))


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RuntimeError("inesperado"), 1),
        (ConfigError("config"), 4),
        (KeyboardInterrupt(), 130),
    ],
)
def test_failures_outside_the_runner(
    make_project: MakeProject,
    load_orchestrate: LoadOrchestrate,
    monkeypatch: pytest.MonkeyPatch,
    error: BaseException,
    expected: int,
) -> None:
    def fail(context: ExecutionContext) -> None:
        raise error

    monkeypatch.setattr(workflow_module, "load_steps", fail)
    root = make_project()
    assert run_project(root, load_orchestrate(root), []) == expected
    assert not list(root.glob(".rpa3003_*.lock"))


def test_non_callable_orchestrate_returns_4(make_project: MakeProject) -> None:
    root = make_project()
    assert run_project(root, None, []) == 4  # type: ignore[arg-type]


# --- ProjectLock (RF-011) ----------------------------------------------------------------


def _write_lock(path: Path, pid: int, create_time: float | None = None) -> None:
    payload: dict[str, Any] = {"pid": pid, "started_at": "2026-11-24T08:00:01", "user": "svc_rpa"}
    if create_time is not None:
        payload["create_time"] = create_time
    path.write_text(json.dumps(payload), encoding="utf-8")


def _dead_pid() -> int:
    pid = 999_999
    while psutil.pid_exists(pid):
        pid += 1
    return pid


def test_lock_with_own_pid_returns_5_and_runs_nothing(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, read_log_lines: ReadLines
) -> None:
    root = make_project(files={"workflows/dev/prepara_ambiente.py": _step_source(MARKER_BODY)})
    lock = root / ".rpa3003_dev.lock"
    _write_lock(lock, os.getpid(), psutil.Process().create_time())
    assert run_project(root, load_orchestrate(root), []) == 5
    assert not (root / "executou.txt").exists()
    assert lock.exists()
    lines = _log_text(root, read_log_lines)
    assert any(
        "[WARNING]" in line
        and line.endswith(f"Projeto já em execução (pid={os.getpid()}, início=2026-11-24T08:00:01)")
        for line in lines
    )
    assert not any("Execução finalizada" in line for line in lines)


def test_stale_lock_is_replaced(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, read_log_lines: ReadLines
) -> None:
    root = make_project()
    lock = root / ".rpa3003_dev.lock"
    _write_lock(lock, _dead_pid())
    assert run_project(root, load_orchestrate(root), []) == 0
    assert not lock.exists()
    assert any("Lock obsoleto removido" in line for line in _log_text(root, read_log_lines))


def test_allow_concurrent_ignores_lock(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate
) -> None:
    root = make_project()
    lock = root / ".rpa3003_dev.lock"
    _write_lock(lock, os.getpid())
    assert run_project(root, load_orchestrate(root), ["--allow-concurrent"]) == 0
    assert lock.exists()


@pytest.mark.parametrize(
    "body",
    [
        "    pass\n",
        "    raise ValueError('x')\n",
        "    raise KeyboardInterrupt\n",
        "    from rpa_3003.core.exceptions import BusinessError\n    raise BusinessError('x')\n",
    ],
)
def test_lock_is_removed_on_any_termination(
    make_project: MakeProject, load_orchestrate: LoadOrchestrate, body: str
) -> None:
    check = (
        "    from pathlib import Path\n"
        "    assert Path(context.paths.root, '.rpa3003_dev.lock').exists()\n"
    )
    root = make_project(
        files={
            "workflows/dev/prepara_ambiente.py": _step_source(check),
            f"workflows/dev/{FAILING_STEP}.py": _step_source(body),
        }
    )
    run_project(root, load_orchestrate(root), [])
    assert not (root / ".rpa3003_dev.lock").exists()


def test_lock_file_content(tmp_path: Path) -> None:
    path = tmp_path / ".rpa3003_prd.lock"
    with ProjectLock(path) as lock:
        assert lock.path == path
        data = json.loads(path.read_text(encoding="utf-8"))
        assert set(data) == {"pid", "create_time", "started_at", "user"}
        assert data["pid"] == os.getpid()
        assert abs(data["create_time"] - psutil.Process().create_time()) < 1
        datetime.fromisoformat(data["started_at"])
    assert not path.exists()


def test_lock_with_live_pid_and_different_create_time_is_stale(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    _write_lock(path, os.getpid(), psutil.Process().create_time() - 3600)
    with ProjectLock(path):
        assert json.loads(path.read_text(encoding="utf-8"))["pid"] == os.getpid()


@pytest.mark.parametrize("content", ["{inválido", "[]", '{"pid": "x"}', '{"pid": true}', ""])
def test_invalid_lock_content_is_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str
) -> None:
    monkeypatch.setattr(workflow_module, "_LOCK_READ_DELAY_S", 0)
    path = tmp_path / "x.lock"
    path.write_text(content, encoding="utf-8")
    with ProjectLock(path):
        assert json.loads(path.read_text(encoding="utf-8"))["pid"] == os.getpid()


def test_plain_pid_lock_of_live_process_blocks(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    path.write_text(str(os.getpid()), encoding="utf-8")
    with pytest.raises(ProjectLockedError, match=rf"pid={os.getpid()}, início=\?"):
        ProjectLock(path).acquire()


def test_lock_owner_access_denied_is_considered_alive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "x.lock"
    _write_lock(path, os.getpid(), 123.0)

    def denied(pid: int) -> None:
        raise psutil.AccessDenied(pid)

    monkeypatch.setattr(workflow_module.psutil, "Process", denied)
    with pytest.raises(ProjectLockedError):
        ProjectLock(path).acquire()


def test_lock_owner_vanished_is_stale(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "x.lock"
    _write_lock(path, os.getpid(), 123.0)

    def vanished(pid: int) -> None:
        raise psutil.NoSuchProcess(pid)

    monkeypatch.setattr(workflow_module.psutil, "Process", vanished)
    lock = ProjectLock(path)
    lock.acquire()
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["create_time"] is None
    lock.release()
    assert not path.exists()


def test_lock_lost_race_after_stale_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "x.lock"
    path.write_text("{inválido", encoding="utf-8")

    def always_exists(*args: object, **kwargs: object) -> int:
        raise FileExistsError(str(path))

    monkeypatch.setattr(workflow_module, "_LOCK_READ_DELAY_S", 0)
    monkeypatch.setattr(workflow_module.os, "open", always_exists)
    with pytest.raises(ProjectLockedError, match=r"pid=\?"):
        ProjectLock(path).acquire()


def test_lock_still_being_written_by_other_process_is_respected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Outro processo criou o arquivo e ainda não gravou o JSON: o lock não é obsoleto."""
    path = tmp_path / "x.lock"
    path.touch()

    def owner_finishes_writing(seconds: float) -> None:
        _write_lock(path, os.getpid(), psutil.Process().create_time())

    monkeypatch.setattr(workflow_module.time, "sleep", owner_finishes_writing)
    with pytest.raises(ProjectLockedError, match=rf"pid={os.getpid()}"):
        ProjectLock(path).acquire()
    assert json.loads(path.read_text(encoding="utf-8"))["user"] == "svc_rpa"


def test_stale_lock_replaced_by_other_process_is_not_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dois processos veem o mesmo lock obsoleto: quem chega depois respeita o lock novo."""
    path = tmp_path / "x.lock"
    _write_lock(path, _dead_pid())
    original = workflow_module._owner_alive

    def other_process_recovers_first(owner: workflow_module._LockOwner) -> bool:
        alive = original(owner)
        _write_lock(path, os.getpid(), psutil.Process().create_time())
        return alive

    monkeypatch.setattr(workflow_module, "_owner_alive", other_process_recovers_first)
    with pytest.raises(ProjectLockedError, match=rf"pid={os.getpid()}"):
        ProjectLock(path).acquire()
    assert json.loads(path.read_text(encoding="utf-8"))["user"] == "svc_rpa"


def test_stale_lock_in_use_by_the_process_that_recovers_it_is_locked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No Windows, remover um arquivo aberto por outro processo lança PermissionError."""
    path = tmp_path / "x.lock"
    _write_lock(path, _dead_pid())

    def in_use(self: Path, missing_ok: bool = False) -> None:
        _write_lock(path, os.getpid(), psutil.Process().create_time())
        raise PermissionError(13, "arquivo em uso", str(self))

    monkeypatch.setattr(workflow_module, "_LOCK_REMOVE_DELAY_S", 0)
    monkeypatch.setattr(Path, "unlink", in_use)
    with pytest.raises(ProjectLockedError, match=rf"pid={os.getpid()}"):
        ProjectLock(path).acquire()


def test_stale_lock_that_cannot_be_removed_is_system_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sem permissão para remover (ex.: lock de outra conta), o erro não é 'já em execução'."""
    path = tmp_path / "x.lock"
    _write_lock(path, _dead_pid())

    def denied(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError(13, "acesso negado", str(self))

    monkeypatch.setattr(workflow_module, "_LOCK_REMOVE_DELAY_S", 0)
    monkeypatch.setattr(Path, "unlink", denied)
    with pytest.raises(RPASystemError, match="Não foi possível remover o lock obsoleto"):
        ProjectLock(path).acquire()
    assert path.exists()


def test_lock_released_while_being_evaluated_is_acquired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read_log_lines: ReadLines
) -> None:
    """O dono termina entre a criação recusada e a leitura: não havia lock obsoleto."""
    setup_logging(tmp_path / "logs", console=False)
    path = tmp_path / "x.lock"
    path.touch()
    monkeypatch.setattr(workflow_module.time, "sleep", lambda seconds: path.unlink())
    with ProjectLock(path):
        assert json.loads(path.read_text(encoding="utf-8"))["pid"] == os.getpid()
    assert not any("Lock obsoleto" in line for line in read_log_lines(tmp_path / "logs"))


def test_lock_creation_os_error_is_system_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(*args: object, **kwargs: object) -> int:
        raise PermissionError("acesso negado")

    monkeypatch.setattr(workflow_module.os, "open", denied)
    with pytest.raises(RPASystemError, match="Não foi possível criar o lock"):
        ProjectLock(tmp_path / "x.lock").acquire()


def test_lock_write_failure_removes_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "x.lock"

    def broken_dump(*args: object, **kwargs: object) -> None:
        raise OSError("disco cheio")

    monkeypatch.setattr(workflow_module.json, "dump", broken_dump)
    with pytest.raises(RPASystemError, match="Não foi possível gravar o lock"):
        ProjectLock(path).acquire()
    assert not path.exists()


def test_release_keeps_lock_of_other_process_and_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    lock = ProjectLock(path)
    lock.acquire()
    lock.acquire()  # já adquirido: nada muda
    _write_lock(path, os.getpid() + 1)
    lock.release()
    assert path.exists()
    lock.release()
    path.unlink()
    lock.release()


def test_disabled_lock_does_nothing(tmp_path: Path) -> None:
    path = tmp_path / "x.lock"
    _write_lock(path, os.getpid())
    with ProjectLock(path, enabled=False) as lock:
        assert lock.enabled is False
    assert path.exists()


def test_own_create_time_failure_is_tolerated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(pid: int) -> None:
        raise psutil.Error()

    monkeypatch.setattr(workflow_module.psutil, "Process", failing)
    path = tmp_path / "x.lock"
    with ProjectLock(path):
        assert json.loads(path.read_text(encoding="utf-8"))["create_time"] is None


# --- retry (RF-010) ----------------------------------------------------------------------


def test_retry_recovers_after_two_failures(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path, console=False)
    attempts: list[int] = []

    @retry(times=3, delay_s=0)
    def flaky() -> str:
        attempts.append(1)
        if len(attempts) < 3:
            raise RPASystemError("instável")
        return "ok"

    assert flaky() == "ok"
    warnings = [line for line in read_log_lines(tmp_path) if "[WARNING]" in line]
    assert len(warnings) == 2
    assert "Tentativa 1/3" in warnings[0]
    assert "Tentativa 2/3" in warnings[1]
    assert warnings[0].endswith(
        "Tentativa 1/3 de test_retry_recovers_after_two_failures.<locals>.flaky falhou: "
        "instável. Nova tentativa em 0.0s"
    )


def test_retry_never_retries_business_error() -> None:
    calls: list[int] = []

    @retry(times=3, delay_s=0, exceptions=(Exception,))
    def business() -> None:
        calls.append(1)
        raise BusinessError("regra")

    with pytest.raises(BusinessError):
        business()
    assert calls == [1]


def test_retry_propagates_last_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(workflow_module.time, "sleep", sleeps.append)
    calls: list[int] = []

    @retry(times=3, delay_s=1.0, backoff=2.0)
    def always_fails() -> None:
        calls.append(len(calls) + 1)
        raise RPASystemError(f"falha {len(calls)}")

    with pytest.raises(RPASystemError, match="falha 3"):
        always_fails()
    assert calls == [1, 2, 3]
    assert sleeps == [1.0, 2.0]


def test_retry_ignores_unlisted_exceptions() -> None:
    calls: list[int] = []

    @retry(times=3, delay_s=0)
    def other() -> None:
        calls.append(1)
        raise ValueError("não listada")

    with pytest.raises(ValueError, match="não listada"):
        other()
    assert calls == [1]


def test_retry_preserves_metadata_and_arguments() -> None:
    @retry(times=1)
    def soma(a: int, b: int = 0) -> int:
        """Soma dois números."""
        return a + b

    assert soma(1, b=2) == 3
    assert soma.__name__ == "soma"
    assert soma.__doc__ == "Soma dois números."


@pytest.mark.parametrize("times", [0, -1])
def test_retry_requires_at_least_one_attempt(times: int) -> None:
    with pytest.raises(ValueError, match="'times' deve ser maior ou igual a 1"):
        retry(times=times)


# --- parse_run_args ----------------------------------------------------------------------


def test_parse_run_args_defaults() -> None:
    assert parse_run_args([]) == RunArguments(
        env=None, user=None, log_level=None, allow_concurrent=False, extra_args=[]
    )


def test_parse_run_args_all_options_and_separator() -> None:
    args = parse_run_args(
        [
            "--env",
            "PRD",
            "--user",
            "robo01",
            "--log-level",
            "debug",
            "--allow-concurrent",
            "--",
            "--data-ref",
            "2026-11",
            "--",
            "x",
        ]
    )
    assert args.env is Environment.PRD
    assert args.user == "robo01"
    assert args.log_level == "DEBUG"
    assert args.allow_concurrent is True
    assert args.extra_args == ["--data-ref", "2026-11", "--", "x"]


def test_parse_run_args_uses_sys_argv(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["main.py", "--env", "dev"])
    assert parse_run_args().env is Environment.DEV


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--env", "hml"], "Ambiente inválido: 'hml'. Valores aceitos: dev, prd"),
        (["--log-level", "verbose"], "Nível de log inválido: 'verbose'"),
        (["--desconhecida"], "unrecognized arguments"),
    ],
)
def test_parse_run_args_usage_errors(
    argv: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as info:
        parse_run_args(argv)
    assert info.value.code == 2
    err = capsys.readouterr().err
    assert message in err
    assert "main.py" in err


def test_format_duration() -> None:
    assert workflow_module._format_duration(0.4) == "00:00:00"
    assert workflow_module._format_duration(3725.9) == "01:02:05"
    assert workflow_module._format_duration(-1) == "00:00:00"
