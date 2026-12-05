"""Testes de performance de RNF-003 (OBJ-02 e OBJ-09).

Mede os quatro tempos do requisito e falha se algum passar do limite: `import rpa_3003` ≤ 1 s,
`rpa3003 create` ≤ 5 s, sobrecarga por chamada de log ≤ 1 ms com `enqueue=True` e inicialização
do runner (antes do primeiro step) ≤ 2 s. Os tempos de processo são medidos em subprocesso, com o
interpretador atual, depois de uma execução de aquecimento (bytecode já compilado).
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import pytest

from rpa_3003.core.logger import get_logger, setup_logging, shutdown_logging
from rpa_3003.templates.scaffold import render_project

pytestmark = [pytest.mark.performance, pytest.mark.windows]

IMPORT_MAX_S = 1.0
CREATE_MAX_S = 5.0
LOG_CALL_MAX_S = 0.001
RUNNER_INIT_MAX_S = 2.0

SUBPROCESS_TIMEOUT_S = 120
IMPORT_SAMPLES = 3
LOG_WARMUP_CALLS = 200
LOG_MEASURED_CALLS = 2_000
# ADR-10/RNF-003: módulos pesados que `import rpa_3003` não pode carregar.
HEAVY_MODULES = (
    "selenium",
    "cv2",
    "pyautogui",
    "pdfplumber",
    "reportlab",
    "PIL",
    "pypdf",
    "cryptography",
)
ORCHESTRATE_DOCSTRING = (
    '    """Chama os steps na ordem do processo, repassando os dados de um para o outro."""\n'
)
FIRST_STEP_PROBE = (
    "    import time\n"
    '    (context.paths.output / "inicio_primeiro_step.txt").write_text(\n'
    '        repr(time.time()), encoding="utf-8"\n'
    "    )\n"
)


def _run(command: Sequence[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        cwd=cwd,
        timeout=SUBPROCESS_TIMEOUT_S,
        check=False,
    )


def _importtime(module: str) -> tuple[float, set[str]]:
    """Executa `python -X importtime -c "import <module>"`.

    Retorna o tempo cumulativo do módulo (s) e os nomes de todos os módulos importados."""
    completed = _run([sys.executable, "-X", "importtime", "-c", f"import {module}"])
    assert completed.returncode == 0, completed.stderr
    cumulative_us: int | None = None
    imported: set[str] = set()
    for line in completed.stderr.splitlines():
        if not line.startswith("import time:"):
            continue
        # "import time: <self us> | <cumulative us> | <módulo indentado>"
        _, cumulative, name = (
            part.strip() for part in line.removeprefix("import time:").split("|", 2)
        )
        if not cumulative.isdigit():  # cabeçalho "self [us] | cumulative | imported package"
            continue
        imported.add(name)
        if name == module:
            cumulative_us = int(cumulative)
    assert cumulative_us is not None, completed.stderr
    return cumulative_us / 1_000_000, imported


def test_import_rpa_3003_takes_at_most_1s_without_heavy_modules() -> None:
    _importtime("rpa_3003")  # aquecimento: bytecode compilado e cache do sistema de arquivos
    samples = [_importtime("rpa_3003") for _ in range(IMPORT_SAMPLES)]
    best = min(seconds for seconds, _ in samples)
    assert best <= IMPORT_MAX_S, f"import rpa_3003 levou {best:.3f}s (limite {IMPORT_MAX_S}s)"
    for _, imported in samples:
        loaded = sorted(
            name
            for name in imported
            for heavy in HEAVY_MODULES
            if name == heavy or name.startswith(f"{heavy}.")
        )
        assert loaded == []


def test_rpa3003_create_takes_at_most_5s(tmp_path: Path) -> None:
    command = [sys.executable, "-X", "utf8", "-m", "rpa_3003", "create"]
    warmup = _run([*command, "aquecimento", "--projects-dir", str(tmp_path)])
    assert warmup.returncode == 0, warmup.stderr

    start = time.perf_counter()
    completed = _run([*command, "perf_proj", "--projects-dir", str(tmp_path)])
    elapsed = time.perf_counter() - start

    assert completed.returncode == 0, completed.stderr
    assert (tmp_path / "perf_proj" / "main.py").is_file()
    assert elapsed <= CREATE_MAX_S, f"rpa3003 create levou {elapsed:.3f}s (limite {CREATE_MAX_S}s)"


def test_log_call_overhead_is_at_most_1ms_with_enqueue(tmp_path: Path) -> None:
    setup_logging(tmp_path, user="perf", file_prefix="perf", console=False)
    log = get_logger()
    for index in range(LOG_WARMUP_CALLS):
        log.info("aquecimento {}", index)

    start = time.perf_counter()
    for index in range(LOG_MEASURED_CALLS):
        log.info("registro de performance {} com acentuação", index)
    per_call = (time.perf_counter() - start) / LOG_MEASURED_CALLS
    shutdown_logging()

    [log_file] = tmp_path.glob("perf_*.log")
    lines = log_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == LOG_WARMUP_CALLS + LOG_MEASURED_CALLS
    assert per_call <= LOG_CALL_MAX_S, (
        f"chamada de log levou {per_call * 1000:.3f}ms (limite {LOG_CALL_MAX_S * 1000}ms)"
    )


def test_runner_initialization_before_first_step_takes_at_most_2s(tmp_path: Path) -> None:
    """Do início do processo `python main.py` até a entrada no primeiro step: inclui a partida
    do interpretador, o `run_project` (logging, lock) e o carregamento de todos os steps do
    template (`load_steps`), portanto é um limite superior do tempo do runner."""
    root = render_project("perf_proj", projects_dir=tmp_path)
    main = root / "main.py"
    source = main.read_text(encoding="utf-8")
    assert source.count(ORCHESTRATE_DOCSTRING) == 1
    main.write_text(
        source.replace(ORCHESTRATE_DOCSTRING, ORCHESTRATE_DOCSTRING + FIRST_STEP_PROBE),
        encoding="utf-8",
    )
    command = [sys.executable, "-X", "utf8", str(main), "--env", "dev"]
    probe = root / "data" / "output" / "inicio_primeiro_step.txt"

    warmup = _run(command, cwd=root)
    assert warmup.returncode == 0, warmup.stderr
    probe.unlink()

    launched = time.time()
    completed = _run(command, cwd=root)
    assert completed.returncode == 0, completed.stderr
    elapsed = float(probe.read_text(encoding="utf-8")) - launched
    assert 0 <= elapsed <= RUNNER_INIT_MAX_S, (
        f"inicialização do runner levou {elapsed:.3f}s (limite {RUNNER_INIT_MAX_S}s)"
    )
