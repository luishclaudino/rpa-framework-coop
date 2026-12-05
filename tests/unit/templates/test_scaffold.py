"""Testes de `templates/scaffold.py` (RF-044 transacional, RF-051, RF-052).

O motor é testado com o template mínimo de `make_template` (conftest), servido a partir de
`tmp_path` via monkeypatch de `importlib.resources.files`. A seção final verifica o template
`example` empacotado (§11.2, §11.3, RF-051).
"""

from __future__ import annotations

import getpass
import hashlib
import os
import re
import string
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from freezegun import freeze_time

import rpa_3003.templates as templates_package
from rpa_3003 import __version__
from rpa_3003.core.config import reset_settings_cache, validate_project_structure
from rpa_3003.core.exceptions import (
    ConfigError,
    InvalidProjectNameError,
    ProjectAlreadyExistsError,
    TemplateNotFoundError,
)
from rpa_3003.templates import scaffold
from rpa_3003.templates.scaffold import (
    IGNORED_NAMES,
    MANIFEST_NAME,
    TEMPLATE_SUFFIX,
    TemplateInfo,
    build_template_variables,
    get_template,
    list_templates,
    render_project,
)

MakeTemplate = Callable[..., Path]

RUNTIME_DIRS = ("logs", "data/input", "data/output", "data/temp", "tests/fixtures")
PNG_BYTES = bytes.fromhex("89504e470d0a1a0a0000000d49484452") + bytes(range(256)) + b"\r\n\x00"


def _manifest(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "name": "example",
        "description": "Descrição",
        "version": "1.0.0",
        "runtime_dirs": ["logs"],
    }
    data.update(overrides)
    return data


def _generated_files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


@pytest.fixture
def projects_dir(tmp_path: Path) -> Path:
    return tmp_path / "projects"


# --- API pública ------------------------------------------------------------------------


def test_public_api() -> None:
    assert scaffold.__all__ == [
        "IGNORED_NAMES",
        "MANIFEST_NAME",
        "TEMPLATE_SUFFIX",
        "TemplateInfo",
        "build_template_variables",
        "get_template",
        "list_templates",
        "render_project",
    ]
    assert TEMPLATE_SUFFIX == ".tpl"
    assert MANIFEST_NAME == "template.json"
    assert frozenset({"template.json", "__pycache__", ".DS_Store"}) == IGNORED_NAMES


def test_templates_package_reexports_scaffold() -> None:
    assert templates_package.__all__ == [
        "TemplateInfo",
        "build_template_variables",
        "get_template",
        "list_templates",
        "render_project",
    ]
    assert templates_package.render_project is render_project
    assert templates_package.TemplateInfo is TemplateInfo


def test_real_package_lists_only_example() -> None:
    assert [info.name for info in list_templates()] == ["example"]


# --- descoberta de templates ------------------------------------------------------------


def test_list_templates_reads_manifests_sorted_by_name(
    make_template: MakeTemplate, templates_dir: Path
) -> None:
    make_template("zeta", description="Último template")
    make_template("example", description="Projeto de exemplo")
    (templates_dir / "sem_manifesto").mkdir()
    (templates_dir / "__pycache__").mkdir()
    (templates_dir / "solto.txt").write_text("não é template", encoding="utf-8")

    templates = list_templates()

    assert [info.name for info in templates] == ["example", "zeta"]
    example = templates[0]
    assert example.description == "Projeto de exemplo"
    assert example.version == "1.0.0"
    assert example.runtime_dirs == RUNTIME_DIRS
    assert example.root.name == "example"
    assert example.root.is_dir()


def test_list_templates_without_templates(templates_dir: Path) -> None:
    assert list_templates() == []


@pytest.mark.parametrize(
    ("manifest", "fragment"),
    [
        ("{inválido", "template.json: "),
        ("[]", "o conteúdo deve ser um objeto JSON"),
        (_manifest(description=None), "campo 'description' ausente ou vazio"),
        (_manifest(version=""), "campo 'version' ausente ou vazio"),
        (_manifest(name=1), "campo 'name' ausente ou vazio"),
        (_manifest(name="outro"), "campo 'name' ('outro') difere do nome do diretório"),
        (_manifest(runtime_dirs="logs"), "campo 'runtime_dirs' deve ser uma lista de textos"),
        (_manifest(runtime_dirs=None), "campo 'runtime_dirs' deve ser uma lista de textos"),
        (_manifest(runtime_dirs=["../fora"]), "'../fora'"),
        (_manifest(runtime_dirs=["/absoluto"]), "'/absoluto'"),
        (_manifest(runtime_dirs=["C:/absoluto"]), "'C:/absoluto'"),
        (_manifest(runtime_dirs=[" "]), "caminho inválido em 'runtime_dirs'"),
    ],
)
def test_invalid_manifest_raises_config_error(
    make_template: MakeTemplate, manifest: dict[str, object] | str, fragment: str
) -> None:
    make_template(manifest=manifest)
    with pytest.raises(ConfigError) as excinfo:
        list_templates()
    message = str(excinfo.value)
    assert message.startswith("Manifesto de template inválido: example/template.json: ")
    assert fragment in message
    assert excinfo.value.exit_code == 4


def test_get_template_returns_info(make_template: MakeTemplate) -> None:
    make_template("example")
    make_template("outro", description="Outro template")
    info = get_template("outro")
    assert info.name == "outro"
    assert info.description == "Outro template"


def test_get_template_unknown_lists_available(make_template: MakeTemplate) -> None:
    make_template("example")
    make_template("outro")
    with pytest.raises(TemplateNotFoundError) as excinfo:
        get_template("inexistente")
    assert (
        str(excinfo.value) == "Template 'inexistente' não encontrado. Disponíveis: example, outro"
    )
    assert excinfo.value.exit_code == 4


def test_get_template_without_any_template(templates_dir: Path) -> None:
    with pytest.raises(TemplateNotFoundError, match=r"Disponíveis: nenhum$"):
        get_template("example")


# --- variáveis ----------------------------------------------------------------------------


@freeze_time("2026-11-24 14:03:10")
def test_build_template_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(getpass, "getuser", lambda: "ana.souza")
    assert build_template_variables("conciliacao_bancaria") == {
        "project_name": "conciliacao_bancaria",
        "project_title": "Conciliacao Bancaria",
        "created_at": "2026-11-24 14:03:10",
        "framework_version": __version__,
        "author": "ana.souza",
    }


# --- renderização -------------------------------------------------------------------------


@freeze_time("2026-11-24 14:03:10")
def test_render_project_renders_tpl_files_and_returns_absolute_root(
    make_template: MakeTemplate, projects_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(getpass, "getuser", lambda: "ana.souza")
    make_template()

    root = render_project("demo_proj", projects_dir=projects_dir)

    assert root == (projects_dir / "demo_proj").resolve()
    assert root.is_absolute()
    assert (root / "main.py").is_file()
    assert not list(root.rglob(f"*{TEMPLATE_SUFFIX}"))
    assert (root / "global_vars.py").read_text(encoding="utf-8") == (
        '"""Configuração do projeto demo_proj."""\n\nPROJECT_NAME = "demo_proj"\n'
    )
    assert (root / "README.md").read_text(encoding="utf-8") == (
        "# Demo Proj\n\nProjeto `demo_proj` criado com rpa_3003 "
        f"{__version__} em 2026-11-24 14:03:10 por ana.souza.\n"
    )
    assert (root / "workflows" / "prd" / "__init__.py").read_text(encoding="utf-8") == (
        '"""Steps PRD do projeto demo_proj."""\n'
    )


def test_rendered_project_is_valid_and_has_runtime_dirs(
    make_template: MakeTemplate, projects_dir: Path
) -> None:
    make_template()
    root = render_project("demo_proj", projects_dir=projects_dir)
    for runtime_dir in RUNTIME_DIRS:
        gitkeep = root / runtime_dir / ".gitkeep"
        assert gitkeep.is_file()
        assert gitkeep.read_bytes() == b""
    assert validate_project_structure(root) == []


def test_no_generated_file_contains_placeholder(
    make_template: MakeTemplate, projects_dir: Path
) -> None:
    make_template(files={"preco.txt.tpl": "Custo de ${project_name}: $$10\n"})
    root = render_project("demo_proj", projects_dir=projects_dir)
    generated = _generated_files(root)
    assert generated
    assert [path for path, data in generated.items() if b"${" in data] == []
    assert generated["preco.txt"] == b"Custo de demo_proj: $10\n"


def test_binary_and_plain_files_are_copied_byte_for_byte(
    make_template: MakeTemplate, projects_dir: Path
) -> None:
    plain = b"Texto com ${project_name} literal\r\n"
    make_template(files={"logo.png": PNG_BYTES, "docs/notas.txt": plain})
    root = render_project("demo_proj", projects_dir=projects_dir)
    assert (
        hashlib.sha256((root / "logo.png").read_bytes()).hexdigest()
        == hashlib.sha256(PNG_BYTES).hexdigest()
    )
    assert (root / "docs" / "notas.txt").read_bytes() == plain


def test_rendered_files_are_utf8_without_bom_and_lf(
    make_template: MakeTemplate, projects_dir: Path
) -> None:
    make_template(
        files={
            "acentos.txt.tpl": "\ufeffAção em ${project_name}\r\nlinha 2\rlinha 3\r\n",
            "main.py.tpl": "import sys\r\n\r\n\r\ndef orchestrate(context, steps):\r\n"
            "    steps.prepara_ambiente.run(context)\r\n",
        }
    )
    root = render_project("demo_proj", projects_dir=projects_dir)
    assert (root / "acentos.txt").read_bytes() == "Ação em demo_proj\nlinha 2\nlinha 3\n".encode()
    for relative, data in _generated_files(root).items():
        if relative == "logo.png":
            continue
        assert not data.startswith(b"\xef\xbb\xbf"), relative
        assert b"\r" not in data, relative


def test_ignored_names_are_not_copied(make_template: MakeTemplate, projects_dir: Path) -> None:
    make_template(
        files={
            "__pycache__/modulo.cpython-312.pyc": b"\x00\x01",
            "workflows/dev/__pycache__/step.cpython-312.pyc": b"\x00\x01",
            ".DS_Store": b"\x00",
            "workflows/.DS_Store": b"\x00",
        }
    )
    root = render_project("demo_proj", projects_dir=projects_dir)
    names = {path.name for path in root.rglob("*")}
    assert names.isdisjoint(IGNORED_NAMES)


def test_missing_variable_raises_config_error_and_leaves_nothing(
    make_template: MakeTemplate, projects_dir: Path
) -> None:
    make_template(files={"workflows/dev/quebrado.py.tpl": "VALOR = '${variavel_inexistente}'\n"})
    with pytest.raises(ConfigError) as excinfo:
        render_project("demo_proj", projects_dir=projects_dir)
    assert "variavel_inexistente" in str(excinfo.value)
    assert str(excinfo.value) == (
        "Variável de template ausente: variavel_inexistente em workflows/dev/quebrado.py.tpl"
    )
    assert list(projects_dir.iterdir()) == []


def test_invalid_placeholder_raises_config_error(
    make_template: MakeTemplate, projects_dir: Path
) -> None:
    make_template(files={"preco.txt.tpl": "Preço: $ 10\n"})
    with pytest.raises(ConfigError, match=r"^Placeholder inválido em preco\.txt\.tpl: "):
        render_project("demo_proj", projects_dir=projects_dir)
    assert list(projects_dir.iterdir()) == []


def test_template_not_in_utf8_raises_config_error(
    make_template: MakeTemplate, projects_dir: Path
) -> None:
    make_template(files={"latin1.txt.tpl": "Ação".encode("latin-1")})
    with pytest.raises(ConfigError, match=r"codificação inválida \(esperado UTF-8\): latin1"):
        render_project("demo_proj", projects_dir=projects_dir)
    assert list(projects_dir.iterdir()) == []


# --- transação ----------------------------------------------------------------------------


def test_failure_on_fifth_file_removes_staging(
    make_template: MakeTemplate, projects_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_template()
    original_write = Path.write_bytes
    calls = {"n": 0}

    def failing_write(self: Path, data: bytes) -> int:
        calls["n"] += 1
        if calls["n"] == 5:
            raise OSError(28, "Sem espaço em disco (simulado)")
        return original_write(self, data)

    monkeypatch.setattr(Path, "write_bytes", failing_write)
    with pytest.raises(ConfigError) as excinfo:
        render_project("demo_proj", projects_dir=projects_dir)

    assert calls["n"] == 5
    assert str(excinfo.value).startswith("Falha ao criar projeto: ")
    assert "Sem espaço em disco (simulado)" in str(excinfo.value)
    assert isinstance(excinfo.value.__cause__, OSError)
    assert list(projects_dir.iterdir()) == []


def test_keyboard_interrupt_removes_staging(
    make_template: MakeTemplate, projects_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_template()

    def interrupted_write(self: Path, data: bytes) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "write_bytes", interrupted_write)
    with pytest.raises(KeyboardInterrupt):
        render_project("demo_proj", projects_dir=projects_dir)
    assert list(projects_dir.iterdir()) == []


def test_project_appears_only_through_replace_of_sibling_staging(
    make_template: MakeTemplate, projects_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_template()
    original_replace = os.replace
    calls: list[tuple[Path, Path]] = []

    def spy_replace(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> None:
        staging, destination = Path(source), Path(target)
        assert (staging / "main.py").is_file()
        assert (staging / "logs" / ".gitkeep").is_file()
        assert not destination.exists()
        calls.append((staging, destination))
        original_replace(source, target)

    monkeypatch.setattr(os, "replace", spy_replace)
    root = render_project("demo_proj", projects_dir=projects_dir)

    [(staging, destination)] = calls
    assert destination == root
    assert staging.parent == root.parent
    assert re.fullmatch(r"\.demo_proj\.tmp-[0-9a-f]{8}", staging.name)
    assert not staging.exists()


def test_replace_retries_permission_error(
    make_template: MakeTemplate, projects_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_template()
    original_replace = os.replace
    attempts: list[int] = []
    sleeps: list[float] = []

    def flaky_replace(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> None:
        attempts.append(1)
        if len(attempts) < 3:
            raise PermissionError(13, "Acesso negado (antivírus simulado)")
        original_replace(source, target)

    monkeypatch.setattr(os, "replace", flaky_replace)
    monkeypatch.setattr(time, "sleep", sleeps.append)
    root = render_project("demo_proj", projects_dir=projects_dir)

    assert len(attempts) == 3
    assert sleeps == [0.2, 0.2]
    assert (root / "main.py").is_file()


def test_persistent_permission_error_becomes_config_error(
    make_template: MakeTemplate, projects_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_template()
    attempts: list[int] = []

    def locked_replace(source: str | os.PathLike[str], target: str | os.PathLike[str]) -> None:
        attempts.append(1)
        raise PermissionError(13, "Acesso negado (simulado)")

    monkeypatch.setattr(os, "replace", locked_replace)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    with pytest.raises(ConfigError, match=r"^Falha ao criar projeto: "):
        render_project("demo_proj", projects_dir=projects_dir)
    assert len(attempts) == 3
    assert list(projects_dir.iterdir()) == []


def test_existing_project_raises_without_touching_it(
    make_template: MakeTemplate, projects_dir: Path
) -> None:
    make_template()
    existing = projects_dir / "demo_proj"
    existing.mkdir(parents=True)
    (existing / "manter.txt").write_text("conteúdo original", encoding="utf-8")

    with pytest.raises(ProjectAlreadyExistsError) as excinfo:
        render_project("demo_proj", projects_dir=projects_dir)

    assert str(excinfo.value) == f"Projeto 'demo_proj' já existe em {projects_dir.resolve()}"
    assert excinfo.value.exit_code == 4
    assert [path.name for path in projects_dir.iterdir()] == ["demo_proj"]
    assert (existing / "manter.txt").read_text(encoding="utf-8") == "conteúdo original"


@pytest.mark.parametrize("name", ["Demo", "ab", "1projeto", "class", "json", "meu-projeto"])
def test_invalid_name_raises_before_creating_anything(
    make_template: MakeTemplate, projects_dir: Path, name: str
) -> None:
    make_template()
    with pytest.raises(InvalidProjectNameError):
        render_project(name, projects_dir=projects_dir)
    assert not projects_dir.exists()


def test_unknown_template_raises_before_creating_anything(
    make_template: MakeTemplate, projects_dir: Path
) -> None:
    make_template()
    with pytest.raises(TemplateNotFoundError, match="Disponíveis: example"):
        render_project("demo_proj", template="inexistente", projects_dir=projects_dir)
    assert not projects_dir.exists()


def test_render_project_with_other_template(
    make_template: MakeTemplate, projects_dir: Path
) -> None:
    make_template()
    make_template("minimo", files={"extra.txt.tpl": "${project_title}\n"}, runtime_dirs=("logs",))
    root = render_project("demo_proj", template="minimo", projects_dir=projects_dir)
    assert (root / "extra.txt").read_text(encoding="utf-8") == "Demo Proj\n"
    assert (root / "logs" / ".gitkeep").is_file()
    assert not (root / "data").exists()


# --- diretório de projetos ----------------------------------------------------------------


def test_projects_dir_comes_from_environment(
    make_template: MakeTemplate, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_template()
    monkeypatch.setenv("RPA3003_PROJECTS_DIR", str(tmp_path / "outros"))
    reset_settings_cache()
    root = render_project("demo_proj")
    assert root == (tmp_path / "outros" / "demo_proj").resolve()


def test_projects_dir_defaults_to_projects_in_cwd(
    make_template: MakeTemplate, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    make_template()
    work_dir = tmp_path / "trabalho"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)
    root = render_project("demo_proj")
    assert root == (work_dir / "projects" / "demo_proj").resolve()


# --- template example empacotado (RF-051, §11.2, §11.3) ----------------------------------

EXAMPLE_ROOT = Path(templates_package.__file__).parent / "example"
EXAMPLE_DESCRIPTION = (
    "Projeto RPA de exemplo com workflows dev/prd, relatório JSON e navegador opcional"
)
EXAMPLE_VARIABLES = frozenset(
    {"project_name", "project_title", "created_at", "framework_version", "author"}
)
EXAMPLE_STEP_FILES = (
    "prepara_ambiente.py.tpl",
    "gera_relatorio.py.tpl",
    "finaliza_processo.py.tpl",
    "on_error.py.tpl",
)


def _example_tpl_files() -> dict[str, str]:
    return {
        path.relative_to(EXAMPLE_ROOT).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(EXAMPLE_ROOT.rglob(f"*{TEMPLATE_SUFFIX}"))
    }


def test_example_manifest_matches_section_11_3() -> None:
    info = get_template("example")
    assert info.description == EXAMPLE_DESCRIPTION
    assert info.version == "1.0.0"
    assert info.runtime_dirs == RUNTIME_DIRS


def test_example_uses_only_braced_known_placeholders() -> None:
    files = _example_tpl_files()
    assert len(files) == 18
    used: set[str] = set()
    for relative, text in files.items():
        for match in string.Template.pattern.finditer(text):
            assert match.group("named") is None, relative  # só ${var} (§11.2)
            assert match.group("invalid") is None, relative  # '$' literal só como '$$'
            if match.group("braced") is not None:
                used.add(match.group("braced"))
    assert used == EXAMPLE_VARIABLES


def test_example_prd_steps_are_byte_identical_to_dev() -> None:
    workflows = EXAMPLE_ROOT / "workflows"
    for name in EXAMPLE_STEP_FILES:
        assert (workflows / "prd" / name).read_bytes() == (workflows / "dev" / name).read_bytes()
    dev_init = (workflows / "dev" / "__init__.py.tpl").read_text(encoding="utf-8")
    prd_init = (workflows / "prd" / "__init__.py.tpl").read_text(encoding="utf-8")
    assert "(DEV)" in dev_init
    assert "(PRD)" in prd_init


@freeze_time("2026-11-24 14:03:10")
def test_example_renders_every_placeholder(
    projects_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(getpass, "getuser", lambda: "ana.souza")
    root = render_project("demo_proj", projects_dir=projects_dir)

    generated = _generated_files(root)
    assert [path for path, data in generated.items() if b"${" in data] == []
    assert not [path for path in generated if path.endswith(TEMPLATE_SUFFIX)]
    assert MANIFEST_NAME not in {Path(path).name for path in generated}
    main_py = (root / "main.py").read_text(encoding="utf-8")
    assert main_py.startswith('"""Orquestrador do projeto demo_proj.\n')
    assert f"Gerado por rpa_3003 {__version__} em 2026-11-24 14:03:10 por ana.souza." in main_py
    global_vars = (root / "global_vars.py").read_text(encoding="utf-8")
    assert 'PROJECT_NAME: Final[str] = "demo_proj"' in global_vars
    assert 'PROJECT_TITLE: Final[str] = "Demo Proj"' in global_vars


def test_example_readme_has_project_name_and_run_commands(tmp_project: Path) -> None:
    readme = (tmp_project / "README.md").read_text(encoding="utf-8")
    assert readme.startswith("# Demo Proj\n")
    assert "Projeto RPA `demo_proj`" in readme
    assert "`rpa3003 run demo_proj --env dev`" in readme
    assert "`rpa3003 run demo_proj --env prd`" in readme
    assert "rpa3003/demo_proj/prd/sistema_alvo" in readme


def test_example_generates_utf8_lf_files_and_valid_project(tmp_project: Path) -> None:
    for relative, data in _generated_files(tmp_project).items():
        data.decode("utf-8")
        assert not data.startswith(b"\xef\xbb\xbf"), relative
        assert b"\r" not in data, relative
    for runtime_dir in RUNTIME_DIRS:
        assert (tmp_project / runtime_dir / ".gitkeep").read_bytes() == b""
    assert validate_project_structure(tmp_project) == []
