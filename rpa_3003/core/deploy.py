"""Promoção de código `workflows/dev` → `workflows/prd` (RF-055), usada por `rpa3003 deploy`.

O deploy é planejado (comparação por SHA-256), atômico (staging + troca de diretório por
`os.rename`), auditável (log do projeto e `deploy.json`) e reversível (backup da versão anterior
em `.deploy_backups/` e rollback automático). Usa o mesmo lock de `prd` do `run_project`.
Por ADR-01, não importa `rpa_3003.utils`: hash e cópia usam a biblioteca padrão.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import secrets
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Final

from rpa_3003 import __version__
from rpa_3003.core.config import Environment, ProjectPaths, StrPath, validate_project_structure
from rpa_3003.core.exceptions import DeployError, InvalidProjectStructureError
from rpa_3003.core.logger import get_logger, resolve_user
from rpa_3003.core.workflow import ProjectLock

__all__ = [
    "BACKUP_DIR_NAME",
    "BACKUP_KEEP",
    "IGNORED_DIR_NAMES",
    "IGNORED_FILE_PATTERNS",
    "MANIFEST_NAME",
    "PRESERVED_ROOT_FILES",
    "RENAME_RETRIES",
    "RENAME_RETRY_DELAY_S",
    "SOURCE_ENV",
    "TARGET_ENV",
    "ChangeAction",
    "DeployPlan",
    "DeployResult",
    "FileChange",
    "apply_deploy",
    "deploy_project",
    "list_backups",
    "plan_deploy",
    "prune_backups",
]

SOURCE_ENV: Final[Environment] = Environment.DEV
TARGET_ENV: Final[Environment] = Environment.PRD
BACKUP_DIR_NAME: Final[str] = ".deploy_backups"
BACKUP_KEEP: Final[int] = 10
MANIFEST_NAME: Final[str] = "deploy.json"
IGNORED_DIR_NAMES: Final[frozenset[str]] = frozenset(
    {"__pycache__", ".pytest_cache", ".mypy_cache"}
)
IGNORED_FILE_PATTERNS: Final[tuple[str, ...]] = (
    "*.pyc",
    "*.pyo",
    "*.tmp",
    "*.bak",
    "~*",
    "Thumbs.db",
    ".DS_Store",
)
PRESERVED_ROOT_FILES: Final[frozenset[str]] = frozenset({"__init__.py"})
RENAME_RETRIES: Final[int] = 3
RENAME_RETRY_DELAY_S: Final[float] = 0.5

_HASH_CHUNK_SIZE: Final[int] = 1024 * 1024
_BACKUP_PREFIX: Final[str] = f"{TARGET_ENV.value}_"
_BACKUP_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"^{_BACKUP_PREFIX}(\d{{8}}-\d{{6}})(?:_(\d+))?$"
)
_STAGING_PREFIX: Final[str] = f".{TARGET_ENV.value}_staging_"
_DEV_CHANGED_MESSAGE: Final[str] = (
    "workflows/dev foi alterado após o planejamento; execute o deploy novamente"
)

log = get_logger()


class ChangeAction(StrEnum):
    """Classificação de um arquivo no plano de deploy."""

    ADDED = "adicionado"  # existe só em dev → copiado
    MODIFIED = "modificado"  # hash diferente → sobrescrito
    REMOVED = "removido"  # existe só em prd e prune=True → excluído
    KEPT = "mantido"  # existe só em prd e prune=False → preservado
    UNCHANGED = "inalterado"  # hash igual → nada a fazer


_PENDING_ACTIONS: Final[frozenset[ChangeAction]] = frozenset(
    {ChangeAction.ADDED, ChangeAction.MODIFIED, ChangeAction.REMOVED}
)


@dataclass(frozen=True, slots=True)
class FileChange:
    """Alteração planejada para um arquivo (caminho POSIX relativo a `workflows/<env>`)."""

    path: str  # caminho POSIX relativo a workflows/<env>, ex.: "helpers/banco.py"
    action: ChangeAction
    source_sha256: str | None  # None quando não existe em dev
    target_sha256: str | None  # None quando não existe em prd


@dataclass(frozen=True, slots=True)
class DeployPlan:
    """Plano imutável de deploy `dev → prd` (nenhum arquivo é alterado ao gerá-lo)."""

    project_name: str
    project_root: Path
    source_dir: Path
    target_dir: Path
    prune: bool
    changes: tuple[FileChange, ...]  # ordenado por path

    @property
    def has_changes(self) -> bool:
        """True se houver ADDED, MODIFIED ou REMOVED."""
        return any(change.action in _PENDING_ACTIONS for change in self.changes)

    def count(self, action: ChangeAction) -> int:
        """Quantidade de arquivos com a ação informada."""
        return sum(1 for change in self.changes if change.action is action)

    def pending(self) -> tuple[FileChange, ...]:
        """Somente ADDED, MODIFIED e REMOVED."""
        return tuple(change for change in self.changes if change.action in _PENDING_ACTIONS)

    def summary(self) -> str:
        """'adicionados=<n> modificados=<n> removidos=<n> mantidos=<n> inalterados=<n>'."""
        return (
            f"adicionados={self.count(ChangeAction.ADDED)} "
            f"modificados={self.count(ChangeAction.MODIFIED)} "
            f"removidos={self.count(ChangeAction.REMOVED)} "
            f"mantidos={self.count(ChangeAction.KEPT)} "
            f"inalterados={self.count(ChangeAction.UNCHANGED)}"
        )


@dataclass(frozen=True, slots=True)
class DeployResult:
    """Resultado de um deploy (aplicado ou não)."""

    plan: DeployPlan
    applied: bool
    backup_dir: Path | None
    user: str
    started_at: datetime
    finished_at: datetime


def _sha256(path: Path) -> str:
    """SHA-256 do arquivo, lido em blocos de 1 MiB."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def _is_ignored(relative: Path) -> bool:
    """Arquivo fora do escopo do deploy (cache, temporários, `__init__.py` da raiz)."""
    if any(part in IGNORED_DIR_NAMES for part in relative.parts[:-1]):
        return True
    if any(fnmatch.fnmatch(relative.name, pattern) for pattern in IGNORED_FILE_PATTERNS):
        return True
    return len(relative.parts) == 1 and relative.name in PRESERVED_ROOT_FILES


def _list_files(env_dir: Path) -> dict[str, Path]:
    """Arquivos gerenciados pelo deploy em `env_dir`, indexados pelo caminho POSIX relativo."""
    if not env_dir.is_dir():
        return {}
    files: dict[str, Path] = {}
    for path in env_dir.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(env_dir)
        if not _is_ignored(relative):
            files[relative.as_posix()] = path
    return files


def plan_deploy(project_root: StrPath, *, prune: bool = False) -> DeployPlan:
    """1. ProjectPaths.from_root; validate_project_structure(root) descartando problemas cujo
       caminho começa com 'workflows/prd/'; restantes → InvalidProjectStructureError
       ('Projeto inválido; deploy cancelado', problems).
    2. Lista arquivos de workflows/dev e workflows/prd (rglob), ignorando IGNORED_DIR_NAMES,
       IGNORED_FILE_PATTERNS (fnmatch) e PRESERVED_ROOT_FILES na raiz de cada ambiente.
    3. Classifica cada caminho pela união dos dois conjuntos, com SHA-256 em blocos de 1 MiB.
    Não altera nenhum arquivo."""
    paths = ProjectPaths.from_root(project_root)
    target_prefix = f"workflows/{TARGET_ENV.value}/"
    problems = [
        problem
        for problem in validate_project_structure(paths.root)
        if not problem.startswith(target_prefix)
    ]
    if problems:
        raise InvalidProjectStructureError("Projeto inválido; deploy cancelado", problems)

    source_dir = paths.env_workflow_dir(SOURCE_ENV)
    target_dir = paths.env_workflow_dir(TARGET_ENV)
    try:
        source_files = _list_files(source_dir)
        target_files = _list_files(target_dir)
        changes: list[FileChange] = []
        for relative in sorted(source_files.keys() | target_files.keys()):
            source = source_files.get(relative)
            target = target_files.get(relative)
            source_hash = _sha256(source) if source is not None else None
            target_hash = _sha256(target) if target is not None else None
            if source_hash is None:
                action = ChangeAction.REMOVED if prune else ChangeAction.KEPT
            elif target_hash is None:
                action = ChangeAction.ADDED
            elif source_hash == target_hash:
                action = ChangeAction.UNCHANGED
            else:
                action = ChangeAction.MODIFIED
            changes.append(FileChange(relative, action, source_hash, target_hash))
    except OSError as exc:
        raise DeployError(f"Falha ao planejar o deploy: {exc}") from exc

    return DeployPlan(
        project_name=paths.name,
        project_root=paths.root,
        source_dir=source_dir,
        target_dir=target_dir,
        prune=prune,
        changes=tuple(changes),
    )


def _rename(source: Path, destination: Path) -> None:
    """`os.rename` com até RENAME_RETRIES tentativas em PermissionError (Windows)."""
    for attempt in range(1, RENAME_RETRIES + 1):
        try:
            os.rename(source, destination)  # noqa: PTH104 - os.rename é o contrato (ADR-13)
        except PermissionError:
            if attempt >= RENAME_RETRIES:
                raise
            time.sleep(RENAME_RETRY_DELAY_S)
        else:
            return


def _verify_sources(plan: DeployPlan) -> None:
    """Confirma que os arquivos de `dev` ainda têm o hash registrado no plano."""
    for change in plan.changes:
        if change.source_sha256 is None:
            continue
        source = plan.source_dir / change.path
        try:
            current = _sha256(source)
        except OSError as exc:
            raise DeployError(_DEV_CHANGED_MESSAGE) from exc
        if current != change.source_sha256:
            raise DeployError(_DEV_CHANGED_MESSAGE)


def _remove_empty_dirs(root: Path) -> None:
    """Remove subpastas vazias de `root` (de baixo para cima), preservando `root`."""
    for directory in sorted(
        (path for path in root.rglob("*") if path.is_dir()),
        key=lambda path: len(path.parts),
        reverse=True,
    ):
        if not any(directory.iterdir()):
            directory.rmdir()


def _build_staging(plan: DeployPlan, staging: Path) -> None:
    """staging = cópia de `prd` + alterações pendentes vindas de `dev`."""
    if plan.target_dir.is_dir():
        shutil.copytree(plan.target_dir, staging, ignore=shutil.ignore_patterns(*IGNORED_DIR_NAMES))
    else:
        staging.mkdir(parents=True)
    for change in plan.pending():
        destination = staging / change.path
        if change.action is ChangeAction.REMOVED:
            destination.unlink(missing_ok=True)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(plan.source_dir / change.path, destination)
        log.info("Deploy: {} {}", change.action.value, change.path)
    _remove_empty_dirs(staging)


def _new_backup_path(project_root: Path, moment: datetime) -> Path:
    """`.deploy_backups/prd_<AAAAMMDD-HHMMSS>`, com sufixo `_2`, `_3`... se já existir."""
    base = project_root / BACKUP_DIR_NAME
    stem = f"{_BACKUP_PREFIX}{moment:%Y%m%d-%H%M%S}"
    candidate = base / stem
    counter = 2
    while candidate.exists():
        candidate = base / f"{stem}_{counter}"
        counter += 1
    return candidate


def _write_manifest(backup_path: Path, plan: DeployPlan, user: str, moment: datetime) -> None:
    """Grava `deploy.json` de forma atômica (arquivo temporário + `os.replace`)."""
    manifest = {
        "deployed_at": moment.isoformat(timespec="seconds"),
        "user": user,
        "framework_version": __version__,
        "prune": plan.prune,
        "changes": [
            {
                "path": change.path,
                "action": change.action.value,
                "source_sha256": change.source_sha256,
                "target_sha256": change.target_sha256,
            }
            for change in plan.changes
        ],
    }
    destination = backup_path / MANIFEST_NAME
    temporary = backup_path / f".{MANIFEST_NAME}.{secrets.token_hex(4)}.tmp"
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, destination)  # noqa: PTH105 - troca atômica (convenção do framework)


def _rollback(target_dir: Path, backup_path: Path, *, had_target: bool) -> None:
    """Desfaz a troca: remove o `prd` novo e devolve o backup ao lugar de `prd`.

    O ponto em que a troca parou é lido do disco, e não de variáveis: um Ctrl+C pode chegar
    entre o rename e a atribuição seguinte. Se havia um `prd` e o backup não existe, a versão
    anterior ainda está no lugar e nada é removido."""
    moved = backup_path.exists()
    if target_dir.exists() and (moved or not had_target):
        shutil.rmtree(target_dir)
    if moved:
        _rename(backup_path, target_dir)


def apply_deploy(plan: DeployPlan, *, backup: bool = True, user: str | None = None) -> DeployResult:
    """Sem alterações pendentes → DeployResult(applied=False, backup_dir=None) sem tocar no disco.
    Caso contrário, dentro de `with ProjectLock(paths.lock_file(TARGET_ENV))`:
    1. Log INFO 'Deploy iniciado | projeto=<p> origem=dev destino=prd usuário=<u>'.
    2. Recalcula o SHA-256 dos arquivos de origem do plano; divergência → DeployError
       ('workflows/dev foi alterado após o planejamento; execute o deploy novamente').
    3. staging = workflows/.prd_staging_<token_hex(4)>: shutil.copytree(prd, staging);
       aplica ADDED/MODIFIED com shutil.copy2 (criando subpastas) e REMOVED com unlink;
       remove subpastas vazias; log INFO 'Deploy: <ação> <caminho>' por arquivo.
    4. backup_path = <raiz>/.deploy_backups/prd_<AAAAMMDD-HHMMSS> (sufixo _2, _3 se existir).
       os.rename(prd, backup_path) e os.rename(staging, prd), cada um com até RENAME_RETRIES
       tentativas em PermissionError (intervalo RENAME_RETRY_DELAY_S).
    5. validate_project_structure(root) após a troca; qualquer problema → rollback.
    6. Rollback (falha nos passos 4 a 5): remove prd parcial, renomeia backup_path de volta para
       prd, remove staging e lança DeployError('Falha no deploy; workflows/prd restaurado: <erro>')
       com `from exc`. Ctrl+C e SystemExit também fazem rollback, mas seguem sem conversão.
    7. Sucesso: grava backup_path/deploy.json ({'deployed_at', 'user', 'framework_version',
       'prune', 'changes': [{'path', 'action', 'source_sha256', 'target_sha256'}]}); se
       backup=False remove backup_path; prune_backups(root); log INFO 'Deploy concluído | ...'.
    O staging é sempre removido ao final (finally)."""
    user_name = resolve_user(user)
    started_at = datetime.now()
    if not plan.has_changes:
        return DeployResult(plan, False, None, user_name, started_at, datetime.now())

    paths = ProjectPaths.from_root(plan.project_root)
    target_dir = plan.target_dir
    staging = paths.workflows / f"{_STAGING_PREFIX}{secrets.token_hex(4)}"
    kept_backup: Path | None = None
    with ProjectLock(paths.lock_file(TARGET_ENV)):
        log.info(
            "Deploy iniciado | projeto={} origem={} destino={} usuário={}",
            plan.project_name,
            SOURCE_ENV.value,
            TARGET_ENV.value,
            user_name,
        )
        try:
            _verify_sources(plan)
            try:
                _build_staging(plan, staging)
            except OSError as exc:
                raise DeployError(f"Falha ao preparar o deploy: {exc}") from exc

            backup_path = _new_backup_path(paths.root, started_at)
            had_target = target_dir.exists()
            try:
                backup_path.parent.mkdir(parents=True, exist_ok=True)
                if had_target:
                    _rename(target_dir, backup_path)
                _rename(staging, target_dir)
                problems = validate_project_structure(paths.root)
                if problems:
                    raise DeployError("estrutura inválida após a troca: " + "; ".join(problems))
            except BaseException as exc:
                try:
                    _rollback(target_dir, backup_path, had_target=had_target)
                except OSError as rollback_exc:
                    raise DeployError(
                        "Falha no deploy e na restauração automática de workflows/prd; "
                        f"restaure manualmente a partir de {backup_path}: {rollback_exc}"
                    ) from exc
                if not isinstance(exc, Exception):  # Ctrl+C ou SystemExit
                    log.warning("Deploy interrompido; workflows/prd restaurado")
                    raise
                raise DeployError(f"Falha no deploy; workflows/prd restaurado: {exc}") from exc

            backup_path.mkdir(parents=True, exist_ok=True)  # sem prd anterior, só o deploy.json
            try:
                _write_manifest(backup_path, plan, user_name, started_at)
            except OSError as exc:
                log.warning("Não foi possível gravar {} em {}: {}", MANIFEST_NAME, backup_path, exc)
            kept_backup = backup_path
            if not backup:
                shutil.rmtree(backup_path, ignore_errors=True)
                kept_backup = None
            prune_backups(paths.root)
            log.info(
                "Deploy concluído | adicionados={} modificados={} removidos={} mantidos={} "
                "backup={}",
                plan.count(ChangeAction.ADDED),
                plan.count(ChangeAction.MODIFIED),
                plan.count(ChangeAction.REMOVED),
                plan.count(ChangeAction.KEPT),
                kept_backup if kept_backup is not None else "-",
            )
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
    return DeployResult(plan, True, kept_backup, user_name, started_at, datetime.now())


def deploy_project(
    project_root: StrPath,
    *,
    prune: bool = False,
    backup: bool = True,
    dry_run: bool = False,
    user: str | None = None,
    confirm: Callable[[DeployPlan], bool] | None = None,
) -> DeployResult:
    """Fachada usada pelo CLI: plan_deploy → se dry_run ou sem alterações, retorna applied=False →
    se `confirm` informado e retornar False, retorna applied=False (log INFO 'Deploy cancelado
    pelo usuário') → apply_deploy. Não configura sinks de log (responsabilidade do chamador)."""
    started_at = datetime.now()
    user_name = resolve_user(user)
    plan = plan_deploy(project_root, prune=prune)
    if dry_run or not plan.has_changes:
        return DeployResult(plan, False, None, user_name, started_at, datetime.now())
    if confirm is not None and not confirm(plan):
        log.info("Deploy cancelado pelo usuário")
        return DeployResult(plan, False, None, user_name, started_at, datetime.now())
    return apply_deploy(plan, backup=backup, user=user)


def _backup_sort_key(path: Path) -> tuple[str, int, str]:
    """Ordena backups pelo horário do nome e, no mesmo segundo, pelo sufixo numérico."""
    match = _BACKUP_NAME_PATTERN.match(path.name)
    if match is None:
        return (path.name, 0, path.name)
    return (match.group(1), int(match.group(2) or 1), path.name)


def list_backups(project_root: StrPath) -> list[Path]:
    """Diretórios 'prd_*' de .deploy_backups, do mais recente para o mais antigo (pelo nome)."""
    base = Path(project_root).resolve() / BACKUP_DIR_NAME
    if not base.is_dir():
        return []
    backups = [path for path in base.glob(f"{_BACKUP_PREFIX}*") if path.is_dir()]
    return sorted(backups, key=_backup_sort_key, reverse=True)


def prune_backups(project_root: StrPath, keep: int = BACKUP_KEEP) -> int:
    """Remove os backups além dos `keep` mais recentes; retorna a quantidade removida;
    erros de remoção viram WARNING."""
    removed = 0
    for backup_dir in list_backups(project_root)[max(keep, 0) :]:
        try:
            shutil.rmtree(backup_dir)
        except OSError as exc:
            log.warning("Não foi possível remover o backup {}: {}", backup_dir, exc)
            continue
        removed += 1
    return removed
