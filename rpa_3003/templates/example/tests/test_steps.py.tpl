"""Testes dos steps do projeto ${project_name} no ambiente sob teste (padrão: dev)."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import ModuleType

from main import orchestrate
from rpa_3003.core.config import Environment
from rpa_3003.core.workflow import ExecutionContext, RunStatus
from rpa_3003.testing import run_test_workflow
from rpa_3003.utils import json_utils


def test_gera_relatorio_returns_report(context: ExecutionContext, tmp_path: Path,
                                       step: Callable[[str], ModuleType]) -> None:
    step("prepara_ambiente").run(context)
    report_path: Path = step("gera_relatorio").run(context)

    report = json_utils.read_json(report_path)
    assert report["total"] == 60
    assert report["ambiente"] == context.env.value
    assert report_path.is_relative_to(tmp_path)


def test_full_workflow_succeeds(project_root: Path, project_env: Environment,
                                tmp_path: Path) -> None:
    result = run_test_workflow(project_root, orchestrate, runtime_dir=tmp_path, env=project_env)
    assert result.status is RunStatus.SUCCESS
    assert result.exit_code == 0
