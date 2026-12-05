"""Motor de scaffold: descobre os templates empacotados e gera projetos de forma transacional.

Cada template é um subdiretório de `rpa_3003/templates/` com um `template.json` (nome, descrição,
versão e diretórios de runtime). Arquivos `.tpl` são renderizados com `string.Template` e
perdem o sufixo; os demais são copiados byte a byte (P-14). O projeto é montado num diretório de
staging irmão do destino e só aparece no destino ao final, com `os.replace`; em erro, nada
permanece (RF-044, RF-052).
"""

from __future__ import annotations

import importlib.resources
import json
import secrets
import shutil
import string
import time
from dataclasses import dataclass
from datetime import datetime
from importlib.resources.abc import Traversable
from pathlib import Path, PurePosixPath
from typing import Any, Final

from rpa_3003 import __version__
from rpa_3003.core.config import (
    StrPath,
    resolve_projects_dir,
    validate_project_name,
)
from rpa_3003.core.exceptions import (
    ConfigError,
    ProjectAlreadyExistsError,
    TemplateNotFoundError,
)
from rpa_3003.core.logger import get_logger, resolve_user

__all__ = [
    "IGNORED_NAMES",
    "MANIFEST_NAME",
    "TEMPLATE_SUFFIX",
    "TemplateInfo",
    "build_template_variables",
    "get_template",
    "list_templates",
    "render_project",
]

TEMPLATE_SUFFIX: Final[str] = ".tpl"
MANIFEST_NAME: Final[str] = "template.json"
IGNORED_NAMES: Final[frozenset[str]] = frozenset({MANIFEST_NAME, "__pycache__", ".DS_Store"})

_TEMPLATES_PACKAGE: Final[str] = "rpa_3003.templates"
_GITKEEP: Final[str] = ".gitkeep"
_TEXT_FIELDS: Final[tuple[str, ...]] = ("name", "description", "version")
_REPLACE_RETRIES: Final[int] = 3
_REPLACE_RETRY_DELAY_S: Final[float] = 0.2

log = get_logger()


@dataclass(frozen=True, slots=True)
class TemplateInfo:
    """Template de projeto descrito pelo seu `template.json`.

    Atributos:
        name: nome do template (igual ao nome do diretório).
        description: descrição exibida por `rpa3003 templates`.
        version: versão do template.
        runtime_dirs: diretórios (POSIX, relativos à raiz do projeto) criados com `.gitkeep`.
        root: diretório do template dentro do pacote (`importlib.resources`).
    """

    name: str
    description: str
    version: str
    runtime_dirs: tuple[str, ...]
    root: Traversable


def _invalid_manifest(directory: str, detail: str) -> ConfigError:
    """Monta o `ConfigError` padrão de manifesto inválido."""
    return ConfigError(f"Manifesto de template inválido: {directory}/{MANIFEST_NAME}: {detail}")


def _runtime_dirs(directory: str, value: Any) -> tuple[str, ...]:  # noqa: ANN401 - JSON bruto
    """Valida `runtime_dirs`: lista de caminhos POSIX relativos, sem '..'."""
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _invalid_manifest(directory, "campo 'runtime_dirs' deve ser uma lista de textos")
    for item in value:
        parts = PurePosixPath(item).parts
        if not item.strip() or item.startswith("/") or ":" in item or ".." in parts:
            raise _invalid_manifest(
                directory, f"caminho inválido em 'runtime_dirs': '{item}' (use caminho relativo)"
            )
    return tuple(value)


def _load_manifest(entry: Traversable) -> TemplateInfo:
    """Lê e valida o `template.json` de um diretório de template."""
    try:
        data = json.loads((entry / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise _invalid_manifest(entry.name, str(exc)) from exc
    if not isinstance(data, dict):
        raise _invalid_manifest(entry.name, "o conteúdo deve ser um objeto JSON")
    for field_name in _TEXT_FIELDS:
        if not isinstance(data.get(field_name), str) or not data[field_name].strip():
            raise _invalid_manifest(
                entry.name, f"campo '{field_name}' ausente ou vazio (esperado texto)"
            )
    if data["name"] != entry.name:
        raise _invalid_manifest(
            entry.name, f"campo 'name' ('{data['name']}') difere do nome do diretório"
        )
    return TemplateInfo(
        name=data["name"],
        description=data["description"],
        version=data["version"],
        runtime_dirs=_runtime_dirs(entry.name, data.get("runtime_dirs")),
        root=entry,
    )


def list_templates() -> list[TemplateInfo]:
    """Subdiretórios de importlib.resources.files('rpa_3003.templates') que contêm template.json,
    ordenados por nome. Manifesto inválido → ConfigError."""
    package = importlib.resources.files(_TEMPLATES_PACKAGE)
    templates = [
        _load_manifest(entry)
        for entry in package.iterdir()
        if entry.is_dir() and (entry / MANIFEST_NAME).is_file()
    ]
    return sorted(templates, key=lambda info: info.name)


def get_template(name: str) -> TemplateInfo:
    """Inexistente → TemplateNotFoundError `Template '<n>' não encontrado. Disponíveis: <lista>`.

    A lista traz os nomes separados por vírgula (ou `nenhum`, se não houver templates)."""
    templates = list_templates()
    for info in templates:
        if info.name == name:
            return info
    available = ", ".join(info.name for info in templates) or "nenhum"
    raise TemplateNotFoundError(f"Template '{name}' não encontrado. Disponíveis: {available}")


def build_template_variables(project_name: str) -> dict[str, str]:
    """{'project_name': nome, 'project_title': nome.replace('_', ' ').title(),
    'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    'framework_version': rpa_3003.__version__, 'author': resolve_user()}."""
    return {
        "project_name": project_name,
        "project_title": project_name.replace("_", " ").title(),
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "framework_version": __version__,
        "author": resolve_user(),
    }


def _render_text(entry: Traversable, relative: str, variables: dict[str, str]) -> bytes:
    """Renderiza um `.tpl`: UTF-8 (BOM descartado), fim de linha `\\n` e `${variavel}`."""
    try:
        text = entry.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ConfigError(
            f"Template com codificação inválida (esperado UTF-8): {relative}"
        ) from exc
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    try:
        rendered = string.Template(text).substitute(variables)
    except KeyError as exc:
        raise ConfigError(f"Variável de template ausente: {exc.args[0]} em {relative}") from exc
    except ValueError as exc:
        raise ConfigError(f"Placeholder inválido em {relative}: {exc}") from exc
    return rendered.encode("utf-8")


def _render_tree(
    source: Traversable, destination: Path, variables: dict[str, str], prefix: str = ""
) -> None:
    """Percorre o template (ordem alfabética) gravando cada arquivo em `destination`."""
    destination.mkdir(parents=True, exist_ok=True)
    for entry in sorted(source.iterdir(), key=lambda item: item.name):
        if entry.name in IGNORED_NAMES:
            continue
        relative = f"{prefix}{entry.name}"
        if entry.is_dir():
            _render_tree(entry, destination / entry.name, variables, f"{relative}/")
        elif entry.name.endswith(TEMPLATE_SUFFIX):
            target = destination / entry.name.removesuffix(TEMPLATE_SUFFIX)
            target.write_bytes(_render_text(entry, relative, variables))
        else:
            (destination / entry.name).write_bytes(entry.read_bytes())


def _create_runtime_dirs(staging: Path, runtime_dirs: tuple[str, ...]) -> None:
    """Cria cada diretório de runtime com um `.gitkeep` vazio."""
    for runtime_dir in runtime_dirs:
        directory = staging.joinpath(*PurePosixPath(runtime_dir).parts)
        directory.mkdir(parents=True, exist_ok=True)
        gitkeep = directory / _GITKEEP
        if not gitkeep.exists():
            gitkeep.write_bytes(b"")


def _replace(staging: Path, destination: Path) -> None:
    """`os.replace` com até 3 retentativas de 200 ms para `PermissionError` (RNF-004)."""
    for attempt in range(1, _REPLACE_RETRIES + 1):
        try:
            staging.replace(destination)
            return
        except PermissionError:
            if attempt == _REPLACE_RETRIES:
                raise
            time.sleep(_REPLACE_RETRY_DELAY_S)


def render_project(
    project_name: str, *, template: str = "example", projects_dir: StrPath | None = None
) -> Path:
    """1. validate_project_name; 2. destino = resolve_projects_dir(projects_dir) / nome; existente
    → ProjectAlreadyExistsError; 3. staging = destino.parent / f'.{nome}.tmp-<token>';
    4. percorre o template recursivamente: ignora IGNORED_NAMES; '.tpl' → render com
    string.Template.substitute (KeyError → ConfigError 'Variável de template ausente:
    <nome> em <arquivo>'), grava UTF-8 '\\n' sem o sufixo; demais → cópia binária;
    5. cria runtime_dirs com '.gitkeep'; 6. os.replace(staging, destino);
    7. em qualquer erro remove staging; OSError é convertido em ConfigError('Falha ao criar
    projeto: <erro>') e RPA3003Error é relançada. Retorna destino absoluto."""
    name = validate_project_name(project_name)
    projects_root = resolve_projects_dir(projects_dir)
    destination = projects_root / name
    if destination.exists():
        raise ProjectAlreadyExistsError(f"Projeto '{name}' já existe em {projects_root}")
    info = get_template(template)
    variables = build_template_variables(name)
    staging = destination.parent / f".{name}.tmp-{secrets.token_hex(4)}"
    try:
        staging.mkdir(parents=True)
        _render_tree(info.root, staging, variables)
        _create_runtime_dirs(staging, info.runtime_dirs)
        _replace(staging, destination)
    except BaseException as exc:
        shutil.rmtree(staging, ignore_errors=True)
        if isinstance(exc, OSError):
            raise ConfigError(f"Falha ao criar projeto: {exc}") from exc
        raise
    log.debug("Projeto '{}' criado em {} a partir do template '{}'", name, destination, info.name)
    return destination
