"""Testes de `core/deploy.py` (RF-055): plano, aplicação, backup, lock e rollback."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import pytest

from rpa_3003.core import deploy as deploy_module
from rpa_3003.core.deploy import (
    BACKUP_DIR_NAME,
    BACKUP_KEEP,
    MANIFEST_NAME,
    ChangeAction,
    DeployPlan,
    FileChange,
    apply_deploy,
    deploy_project,
    list_backups,
    plan_deploy,
    prune_backups,
)
from rpa_3003.core.exceptions import DeployError, InvalidProjectStructureError, ProjectLockedError
from rpa_3003.core.logger import setup_logging
from rpa_3003.core.workflow import Orchestrator, run_project

MakeProject = Callable[..., Path]
ReadLines = Callable[[Path], list[str]]

NEW_EXECUTE = '''"""Step alterado em dev."""

from __future__ import annotations


def run(context):
    context.logger.info("versão nova do processamento")
'''


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _snapshot(directory: Path) -> dict[str, str]:
    return {
        path.relative_to(directory).as_posix(): _sha(path)
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def _actions(plan: DeployPlan) -> dict[str, ChangeAction]:
    return {change.path: change.action for change in plan.changes}


@pytest.fixture
def project(make_project: MakeProject) -> Path:
    return make_project()


def _modify_dev(root: Path) -> None:
    (root / "workflows" / "dev" / "processa_dados.py").write_text(NEW_EXECUTE, encoding="utf-8")
    (root / "workflows" / "dev" / "helpers.py").write_text("VALOR = 1\n", encoding="utf-8")


# --- plano -------------------------------------------------------------------------------


def test_fresh_project_has_no_changes(project: Path) -> None:
    plan = plan_deploy(project)
    assert plan.has_changes is False
    assert plan.pending() == ()
    assert set(_actions(plan).values()) == {ChangeAction.UNCHANGED}
    assert plan.project_name == "demo_proj"
    assert plan.project_root == project.resolve()
    assert plan.source_dir == project.resolve() / "workflows" / "dev"
    assert plan.target_dir == project.resolve() / "workflows" / "prd"


def test_project_created_from_example_template_has_no_changes(tmp_project: Path) -> None:
    plan = plan_deploy(tmp_project)
    assert plan.has_changes is False
    assert set(_actions(plan)) == {
        "prepara_ambiente.py",
        "gera_relatorio.py",
        "finaliza_processo.py",
        "on_error.py",
    }


def test_deploy_never_touches_project_tests_dir(tmp_project: Path) -> None:
    def digests() -> dict[str, str]:
        files = [*sorted((tmp_project / "tests").rglob("*")), tmp_project / "main.py"]
        files.append(tmp_project / "global_vars.py")
        return {
            path.relative_to(tmp_project).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in files
            if path.is_file()
        }

    before = digests()
    step = tmp_project / "workflows" / "dev" / "gera_relatorio.py"
    step.write_text(step.read_text(encoding="utf-8") + "\n# alterado em dev\n", encoding="utf-8")
    result = apply_deploy(plan_deploy(tmp_project), backup=False)
    assert result.applied is True
    assert result.plan.count(ChangeAction.MODIFIED) == 1
    assert digests() == before
    assert "tests/test_steps.py" in before


def test_plan_classifies_modified_added_and_unchanged(project: Path) -> None:
    _modify_dev(project)
    plan = plan_deploy(project)
    assert _actions(plan) == {
        "helpers.py": ChangeAction.ADDED,
        "processa_dados.py": ChangeAction.MODIFIED,
        "prepara_ambiente.py": ChangeAction.UNCHANGED,
        "finaliza_processo.py": ChangeAction.UNCHANGED,
    }
    assert [change.path for change in plan.changes] == sorted(_actions(plan))
    added = next(change for change in plan.changes if change.path == "helpers.py")
    assert added.target_sha256 is None
    assert added.source_sha256 == _sha(project / "workflows" / "dev" / "helpers.py")
    assert plan.has_changes is True
    assert plan.summary() == "adicionados=1 modificados=1 removidos=0 mantidos=0 inalterados=2"


def test_prd_only_file_is_kept_or_removed(project: Path) -> None:
    legacy = project / "workflows" / "prd" / "legado.py"
    legacy.write_text("X = 1\n", encoding="utf-8")
    kept = plan_deploy(project)
    assert _actions(kept)["legado.py"] is ChangeAction.KEPT
    assert kept.has_changes is False
    pruned = plan_deploy(project, prune=True)
    change = next(change for change in pruned.changes if change.path == "legado.py")
    assert change.action is ChangeAction.REMOVED
    assert change.source_sha256 is None
    assert pruned.has_changes is True

    _modify_dev(project)
    apply_deploy(plan_deploy(project), backup=False)
    assert legacy.exists()
    apply_deploy(plan_deploy(project, prune=True), backup=False)
    assert not legacy.exists()


def test_ignored_files_and_root_init_are_not_planned(project: Path) -> None:
    dev = project / "workflows" / "dev"
    for relative in (
        "__pycache__/prepara_ambiente.cpython-312.pyc",
        "helpers/__pycache__/x.pyc",
        ".pytest_cache/v",
        "rascunho.tmp",
        "copia.bak",
        "~$planilha.py",
        "Thumbs.db",
        ".DS_Store",
        "modulo.pyo",
    ):
        path = dev / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    (dev / "helpers" / "__init__.py").write_text("", encoding="utf-8")
    plan = plan_deploy(project)
    assert sorted(_actions(plan)) == [
        "finaliza_processo.py",
        "helpers/__init__.py",
        "prepara_ambiente.py",
        "processa_dados.py",
    ]
    assert "__init__.py" not in _actions(plan)


def test_dev_syntax_error_cancels_plan(project: Path) -> None:
    before = _snapshot(project / "workflows" / "prd")
    (project / "workflows" / "dev" / "prepara_ambiente.py").write_text(
        "def run(c)\n", encoding="utf-8"
    )
    with pytest.raises(InvalidProjectStructureError) as info:
        plan_deploy(project)
    assert str(info.value).startswith("Projeto inválido; deploy cancelado")
    assert any("erro de sintaxe" in problem for problem in info.value.problems)
    assert _snapshot(project / "workflows" / "prd") == before


def test_prd_only_problems_do_not_block_plan(make_project: MakeProject) -> None:
    root = make_project(files={"workflows/prd/processa_dados.py": None})
    plan = plan_deploy(root)
    assert _actions(plan)["processa_dados.py"] is ChangeAction.ADDED


def test_plan_hash_failure_is_deploy_error(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(path: Path) -> str:
        raise PermissionError("bloqueado")

    monkeypatch.setattr(deploy_module, "_sha256", broken)
    with pytest.raises(DeployError, match="Falha ao planejar o deploy"):
        plan_deploy(project)


def test_plan_helpers_count_and_pending() -> None:
    changes = (
        FileChange("a.py", ChangeAction.ADDED, "1", None),
        FileChange("b.py", ChangeAction.KEPT, None, "2"),
        FileChange("c.py", ChangeAction.REMOVED, None, "3"),
        FileChange("d.py", ChangeAction.UNCHANGED, "4", "4"),
    )
    plan = DeployPlan("p", Path("p"), Path("p/d"), Path("p/r"), True, changes)
    assert plan.count(ChangeAction.KEPT) == 1
    assert [c.path for c in plan.pending()] == ["a.py", "c.py"]
    assert plan.summary() == "adicionados=1 modificados=0 removidos=1 mantidos=1 inalterados=1"
    assert ChangeAction.ADDED.value == "adicionado"


# --- aplicação ---------------------------------------------------------------------------


def test_apply_copies_dev_and_preserves_prd_init(project: Path) -> None:
    prd_init = project / "workflows" / "prd" / "__init__.py"
    init_before = prd_init.read_text(encoding="utf-8")
    _modify_dev(project)
    (project / "workflows" / "dev" / "sub" / "banco.py").parent.mkdir()
    (project / "workflows" / "dev" / "sub" / "banco.py").write_text("B = 2\n", encoding="utf-8")
    result = apply_deploy(plan_deploy(project), user="ana")
    assert result.applied is True
    assert result.user == "ana"
    assert result.finished_at >= result.started_at
    dev = _snapshot(project / "workflows" / "dev")
    prd = _snapshot(project / "workflows" / "prd")
    del dev["__init__.py"], prd["__init__.py"]
    assert prd == dev
    assert prd_init.read_text(encoding="utf-8") == init_before
    assert not list((project / "workflows").glob(".prd_staging_*"))


def test_backup_contains_previous_prd_and_manifest(project: Path) -> None:
    before = _snapshot(project / "workflows" / "prd")
    _modify_dev(project)
    plan = plan_deploy(project)
    result = apply_deploy(plan, user="ana")
    assert result.backup_dir is not None
    assert result.backup_dir.parent == project.resolve() / BACKUP_DIR_NAME
    assert result.backup_dir.name.startswith("prd_")
    snapshot = _snapshot(result.backup_dir)
    manifest = json.loads((result.backup_dir / MANIFEST_NAME).read_text(encoding="utf-8"))
    del snapshot[MANIFEST_NAME]
    assert snapshot == before
    assert set(manifest) == {"deployed_at", "user", "framework_version", "prune", "changes"}
    assert manifest["user"] == "ana"
    assert manifest["framework_version"] == "1.0.0"
    assert manifest["prune"] is False
    datetime.fromisoformat(manifest["deployed_at"])
    assert {c["path"]: c["action"] for c in manifest["changes"]}["helpers.py"] == "adicionado"
    assert set(manifest["changes"][0]) == {"path", "action", "source_sha256", "target_sha256"}


def test_no_backup_leaves_nothing_behind(project: Path) -> None:
    _modify_dev(project)
    result = apply_deploy(plan_deploy(project), backup=False)
    assert result.backup_dir is None
    assert list_backups(project) == []


def test_only_ten_most_recent_backups_are_kept(project: Path) -> None:
    base = project / BACKUP_DIR_NAME
    for day in range(1, 13):
        (base / f"prd_202601{day:02d}-080000").mkdir(parents=True)
    _modify_dev(project)
    result = apply_deploy(plan_deploy(project))
    backups = list_backups(project)
    assert len(backups) == BACKUP_KEEP
    assert backups[0] == result.backup_dir
    assert not (base / "prd_20260101-080000").exists()
    assert not (base / "prd_20260102-080000").exists()
    assert not (base / "prd_20260103-080000").exists()
    assert (base / "prd_20260104-080000").exists()


def test_apply_without_pending_changes_touches_nothing(project: Path) -> None:
    lock = project / ".rpa3003_prd.lock"
    lock.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    result = apply_deploy(plan_deploy(project))
    assert result.applied is False
    assert result.backup_dir is None
    assert not (project / BACKUP_DIR_NAME).exists()


def test_active_prd_lock_blocks_deploy(project: Path) -> None:
    _modify_dev(project)
    before = _snapshot(project / "workflows" / "prd")
    (project / ".rpa3003_prd.lock").write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    with pytest.raises(ProjectLockedError):
        apply_deploy(plan_deploy(project))
    assert _snapshot(project / "workflows" / "prd") == before


def test_prd_run_during_deploy_returns_5(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    load_orchestrate: Callable[[Path], Orchestrator],
) -> None:
    _modify_dev(project)
    codes: list[int] = []
    original_copy = shutil.copy2
    orchestrate = load_orchestrate(project)

    def copy_and_run(source: Path, destination: Path) -> object:
        codes.append(run_project(project, orchestrate, ["--env", "prd"]))
        return original_copy(source, destination)

    monkeypatch.setattr(deploy_module.shutil, "copy2", copy_and_run)
    apply_deploy(plan_deploy(project), backup=False)
    assert codes and set(codes) == {5}


def test_dev_changed_after_planning(project: Path) -> None:
    _modify_dev(project)
    plan = plan_deploy(project)
    before = _snapshot(project / "workflows" / "prd")
    (project / "workflows" / "dev" / "prepara_ambiente.py").write_text(
        NEW_EXECUTE, encoding="utf-8"
    )
    with pytest.raises(DeployError) as info:
        apply_deploy(plan)
    assert str(info.value).startswith("workflows/dev foi alterado após o planejamento")
    assert _snapshot(project / "workflows" / "prd") == before


def test_dev_file_removed_after_planning(project: Path) -> None:
    _modify_dev(project)
    plan = plan_deploy(project)
    (project / "workflows" / "dev" / "helpers.py").unlink()
    with pytest.raises(DeployError, match="workflows/dev foi alterado"):
        apply_deploy(plan)


def test_rename_failure_restores_backup(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deploy_module, "RENAME_RETRY_DELAY_S", 0)
    before = _snapshot(project / "workflows" / "prd")
    _modify_dev(project)
    original_rename = os.rename
    attempts: list[str] = []

    def failing_rename(source: Path, destination: Path) -> None:
        if ".prd_staging_" in Path(source).name:
            attempts.append(str(source))
            raise PermissionError("arquivo em uso")
        original_rename(source, destination)

    monkeypatch.setattr(deploy_module.os, "rename", failing_rename)
    with pytest.raises(DeployError) as info:
        apply_deploy(plan_deploy(project))
    assert str(info.value).startswith("Falha no deploy; workflows/prd restaurado:")
    assert isinstance(info.value.__cause__, PermissionError)
    assert len(attempts) == deploy_module.RENAME_RETRIES
    assert _snapshot(project / "workflows" / "prd") == before
    assert not list((project / "workflows").glob(".prd_staging_*"))
    assert list_backups(project) == []


def test_transient_rename_failure_is_retried(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(deploy_module, "RENAME_RETRY_DELAY_S", 0)
    _modify_dev(project)
    original_rename = os.rename
    failures = {"count": 0}

    def flaky_rename(source: Path, destination: Path) -> None:
        if failures["count"] == 0:
            failures["count"] += 1
            raise PermissionError("antivírus")
        original_rename(source, destination)

    monkeypatch.setattr(deploy_module.os, "rename", flaky_rename)
    assert apply_deploy(plan_deploy(project)).applied is True


def test_invalid_structure_after_swap_rolls_back(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _snapshot(project / "workflows" / "prd")
    _modify_dev(project)
    plan = plan_deploy(project)
    monkeypatch.setattr(
        deploy_module, "validate_project_structure", lambda root: ["main.py: ausente"]
    )
    with pytest.raises(
        DeployError, match=re.escape("estrutura inválida após a troca: main.py: ausente")
    ):
        apply_deploy(plan)
    assert _snapshot(project / "workflows" / "prd") == before


@pytest.mark.parametrize(
    ("rename_call", "after"),
    [
        pytest.param(1, True, id="prd-ja-movido-para-o-backup"),
        pytest.param(2, False, id="entre-os-dois-renames"),
        pytest.param(2, True, id="prd-novo-ja-no-lugar"),
    ],
)
def test_interruption_during_swap_restores_prd(
    project: Path, monkeypatch: pytest.MonkeyPatch, rename_call: int, after: bool
) -> None:
    """Ctrl+C em qualquer ponto da troca não pode deixar o projeto sem `workflows/prd`."""
    before = _snapshot(project / "workflows" / "prd")
    _modify_dev(project)
    plan = plan_deploy(project)
    original_rename = os.rename
    calls = {"count": 0}

    def interrupted_rename(source: Path, destination: Path) -> None:
        calls["count"] += 1
        if calls["count"] != rename_call:
            original_rename(source, destination)
            return
        if after:
            original_rename(source, destination)
        raise KeyboardInterrupt

    monkeypatch.setattr(deploy_module.os, "rename", interrupted_rename)
    with pytest.raises(KeyboardInterrupt):
        apply_deploy(plan)
    assert _snapshot(project / "workflows" / "prd") == before
    assert list_backups(project) == []
    assert not list((project / "workflows").glob(".prd_staging_*"))
    assert not list(project.glob(".rpa3003_*.lock"))


def test_prd_still_in_place_is_never_removed_by_the_rollback(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sem backup, o `prd` em disco é o original, mesmo que o staging tenha sumido."""
    monkeypatch.setattr(deploy_module, "RENAME_RETRY_DELAY_S", 0)
    before = _snapshot(project / "workflows" / "prd")
    _modify_dev(project)

    def blocked_rename(source: Path, destination: Path) -> None:
        for staging in (project / "workflows").glob(".prd_staging_*"):
            shutil.rmtree(staging)
        raise PermissionError("arquivo em uso")

    monkeypatch.setattr(deploy_module.os, "rename", blocked_rename)
    with pytest.raises(DeployError, match="workflows/prd restaurado"):
        apply_deploy(plan_deploy(project))
    assert _snapshot(project / "workflows" / "prd") == before


def test_interruption_during_validation_restores_prd(
    project: Path, monkeypatch: pytest.MonkeyPatch, read_log_lines: ReadLines
) -> None:
    setup_logging(project / "logs", console=False)
    before = _snapshot(project / "workflows" / "prd")
    _modify_dev(project)
    plan = plan_deploy(project)

    def interrupted(root: Path) -> list[str]:
        raise KeyboardInterrupt

    monkeypatch.setattr(deploy_module, "validate_project_structure", interrupted)
    with pytest.raises(KeyboardInterrupt):
        apply_deploy(plan)
    assert _snapshot(project / "workflows" / "prd") == before
    assert list_backups(project) == []
    lines = read_log_lines(project / "logs")
    assert any("[WARNING]" in x and "workflows/prd restaurado" in x for x in lines)


def test_unexpected_error_after_swap_rolls_back(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _snapshot(project / "workflows" / "prd")
    _modify_dev(project)
    plan = plan_deploy(project)

    def broken(root: Path) -> list[str]:
        raise RecursionError("main.py aninhado demais")

    monkeypatch.setattr(deploy_module, "validate_project_structure", broken)
    with pytest.raises(DeployError, match="workflows/prd restaurado") as info:
        apply_deploy(plan)
    assert isinstance(info.value.__cause__, RecursionError)
    assert _snapshot(project / "workflows" / "prd") == before


def test_missing_prd_dir_is_rolled_back_when_init_absent(make_project: MakeProject) -> None:
    root = make_project()
    shutil.rmtree(root / "workflows" / "prd")
    plan = plan_deploy(root)
    assert {change.action for change in plan.changes} == {ChangeAction.ADDED}
    with pytest.raises(DeployError, match=re.escape("workflows/prd/__init__.py: ausente")):
        apply_deploy(plan)
    assert not (root / "workflows" / "prd").exists()


def test_missing_prd_dir_without_backup_source(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_project()
    shutil.rmtree(root / "workflows" / "prd")
    plan = plan_deploy(root)
    monkeypatch.setattr(deploy_module, "validate_project_structure", lambda root: [])
    result = apply_deploy(plan)
    assert result.backup_dir is not None
    assert [p.name for p in result.backup_dir.iterdir()] == [MANIFEST_NAME]
    assert (root / "workflows" / "prd" / "processa_dados.py").exists()


def test_rollback_failure_points_to_backup(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(deploy_module, "RENAME_RETRY_DELAY_S", 0)
    _modify_dev(project)
    original_rename = os.rename

    def failing_rename(source: Path, destination: Path) -> None:
        if ".prd_staging_" in Path(source).name or BACKUP_DIR_NAME in str(source):
            raise PermissionError("arquivo em uso")
        original_rename(source, destination)

    monkeypatch.setattr(deploy_module.os, "rename", failing_rename)
    with pytest.raises(DeployError) as info:
        apply_deploy(plan_deploy(project))
    assert "restaure manualmente a partir de" in str(info.value)
    assert len(list_backups(project)) == 1


def test_staging_failure_leaves_prd_untouched(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _snapshot(project / "workflows" / "prd")
    _modify_dev(project)

    def broken_copy(source: Path, destination: Path) -> None:
        raise OSError("disco cheio")

    monkeypatch.setattr(deploy_module.shutil, "copy2", broken_copy)
    with pytest.raises(DeployError, match="Falha ao preparar o deploy: disco cheio"):
        apply_deploy(plan_deploy(project))
    assert _snapshot(project / "workflows" / "prd") == before
    assert not list((project / "workflows").glob(".prd_staging_*"))


def test_removed_file_in_subfolder_removes_empty_folder(project: Path) -> None:
    folder = project / "workflows" / "prd" / "antigo"
    folder.mkdir()
    (folder / "x.py").write_text("X = 1\n", encoding="utf-8")
    plan = plan_deploy(project, prune=True)
    assert _actions(plan)["antigo/x.py"] is ChangeAction.REMOVED
    apply_deploy(plan, backup=False)
    assert not folder.exists()


def test_manifest_failure_is_only_a_warning(
    project: Path, monkeypatch: pytest.MonkeyPatch, read_log_lines: ReadLines
) -> None:
    setup_logging(project / "logs", console=False)
    _modify_dev(project)

    def broken(*args: object, **kwargs: object) -> None:
        raise OSError("sem espaço")

    monkeypatch.setattr(deploy_module, "_write_manifest", broken)
    assert apply_deploy(plan_deploy(project)).applied is True
    assert any(
        "[WARNING]" in line and "Não foi possível gravar deploy.json" in line
        for line in read_log_lines(project / "logs")
    )


def test_deploy_log_lines(project: Path, read_log_lines: ReadLines) -> None:
    setup_logging(project / "logs", user="ana", file_prefix="demo_proj", console=False)
    _modify_dev(project)
    result = apply_deploy(plan_deploy(project), user="ana")
    lines = read_log_lines(project / "logs")
    assert any(
        line.endswith("Deploy iniciado | projeto=demo_proj origem=dev destino=prd usuário=ana")
        for line in lines
    )
    assert any(line.endswith("Deploy: adicionado helpers.py") for line in lines)
    assert any(line.endswith("Deploy: modificado processa_dados.py") for line in lines)
    assert not any("Deploy: inalterado" in line for line in lines)
    assert any(
        line.endswith(
            "Deploy concluído | adicionados=1 modificados=1 removidos=0 mantidos=0 "
            f"backup={result.backup_dir}"
        )
        for line in lines
    )


def test_deploy_log_without_backup(project: Path, read_log_lines: ReadLines) -> None:
    setup_logging(project / "logs", console=False)
    _modify_dev(project)
    apply_deploy(plan_deploy(project), backup=False)
    assert any(
        line.endswith("removidos=0 mantidos=0 backup=-")
        for line in read_log_lines(project / "logs")
    )


# --- deploy_project ----------------------------------------------------------------------


def test_deploy_project_dry_run_changes_nothing(project: Path) -> None:
    _modify_dev(project)
    before = _snapshot(project / "workflows" / "prd")
    result = deploy_project(project, dry_run=True)
    assert result.applied is False
    assert result.plan.has_changes is True
    assert _snapshot(project / "workflows" / "prd") == before
    assert not (project / BACKUP_DIR_NAME).exists()


def test_deploy_project_without_changes(project: Path) -> None:
    calls: list[DeployPlan] = []
    result = deploy_project(project, confirm=lambda plan: calls.append(plan) or True)
    assert result.applied is False
    assert calls == []


def test_deploy_project_cancelled(project: Path, read_log_lines: ReadLines) -> None:
    setup_logging(project / "logs", console=False)
    _modify_dev(project)
    before = _snapshot(project / "workflows" / "prd")
    result = deploy_project(project, confirm=lambda plan: False, user="ana")
    assert result.applied is False
    assert result.user == "ana"
    assert _snapshot(project / "workflows" / "prd") == before
    assert any(
        line.endswith("Deploy cancelado pelo usuário") for line in read_log_lines(project / "logs")
    )


def test_deploy_project_confirmed(project: Path) -> None:
    _modify_dev(project)
    result = deploy_project(
        project, confirm=lambda plan: plan.has_changes, prune=True, backup=False
    )
    assert result.applied is True
    assert result.plan.prune is True
    assert result.backup_dir is None
    assert (project / "workflows" / "prd" / "helpers.py").exists()


# --- backups -----------------------------------------------------------------------------


def test_list_backups_order_and_missing_dir(project: Path) -> None:
    assert list_backups(project) == []
    base = project / BACKUP_DIR_NAME
    names = [
        "prd_20261124-080000",
        "prd_20261124-080000_2",
        "prd_20261124-080000_10",
        "prd_20261125-070000",
        "prd_manual",
    ]
    for name in names:
        (base / name).mkdir(parents=True)
    (base / "outro").mkdir()
    (base / "prd_arquivo.txt").write_text("x", encoding="utf-8")
    assert [p.name for p in list_backups(project)] == [
        "prd_manual",
        "prd_20261125-070000",
        "prd_20261124-080000_10",
        "prd_20261124-080000_2",
        "prd_20261124-080000",
    ]


def test_new_backup_path_adds_suffix(tmp_path: Path) -> None:
    moment = datetime(2026, 11, 24, 8, 0, 0)
    first = deploy_module._new_backup_path(tmp_path, moment)
    assert first == tmp_path / BACKUP_DIR_NAME / "prd_20261124-080000"
    first.mkdir(parents=True)
    second = deploy_module._new_backup_path(tmp_path, moment)
    assert second.name == "prd_20261124-080000_2"
    second.mkdir()
    assert deploy_module._new_backup_path(tmp_path, moment).name == "prd_20261124-080000_3"


def test_prune_backups_warns_on_failure(
    project: Path, monkeypatch: pytest.MonkeyPatch, read_log_lines: ReadLines
) -> None:
    setup_logging(project / "logs", console=False)
    base = project / BACKUP_DIR_NAME
    for day in range(1, 5):
        (base / f"prd_202601{day:02d}-000000").mkdir(parents=True)
    original_rmtree = shutil.rmtree

    def selective_rmtree(path: Path, *args: object, **kwargs: object) -> None:
        if Path(path).name == "prd_20260101-000000":
            raise PermissionError("em uso")
        original_rmtree(path)

    monkeypatch.setattr(deploy_module.shutil, "rmtree", selective_rmtree)
    assert prune_backups(project, keep=2) == 1
    assert sorted(p.name for p in base.iterdir()) == [
        "prd_20260101-000000",
        "prd_20260103-000000",
        "prd_20260104-000000",
    ]
    assert any(
        "[WARNING]" in line and "Não foi possível remover o backup" in line
        for line in read_log_lines(project / "logs")
    )
    assert prune_backups(project, keep=-1) == 2
