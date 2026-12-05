"""Integração do RF-054: empacotamento, instalação e entry point `rpa3003`.

Constrói sdist e wheel com `python -m build` (a wheel sai do sdist, como no PyPI) a partir de uma
cópia da árvore do framework em `tmp_path`, confere o template como *package data*, instala a
wheel num venv limpo e executa o entry point. Marcado `integration`: o build isolado e as
dependências do venv vêm do índice de pacotes (ou do cache do pip).
"""

from __future__ import annotations

import os
import py_compile
import shutil
import subprocess
import sys
import tarfile
import zipfile
from collections.abc import Sequence
from pathlib import Path

import pytest

from rpa_3003 import __version__

pytestmark = pytest.mark.integration

FRAMEWORK_ROOT = Path(__file__).resolve().parents[2]
SOURCE_FILES = (
    "setup.py",
    "pyproject.toml",
    "README.md",
    "requirements.txt",
    "requirements-dev.txt",
    "MANIFEST.in",
)
TEMPLATE_DIR = FRAMEWORK_ROOT / "rpa_3003" / "templates" / "example"
BUILD_TIMEOUT_S = 600
INSTALL_TIMEOUT_S = 900


def _run(
    command: Sequence[str], *, cwd: Path | None = None, timeout: float = BUILD_TIMEOUT_S
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PIP_DISABLE_PIP_VERSION_CHECK": "1"},
        cwd=cwd,
        timeout=timeout,
        check=False,
    )


def _template_files() -> set[str]:
    return {
        path.relative_to(TEMPLATE_DIR).as_posix()
        for path in TEMPLATE_DIR.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }


@pytest.fixture(scope="module")
def dist_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """sdist e wheel de uma cópia da árvore (com bytecode em templates/__pycache__)."""
    source = tmp_path_factory.mktemp("fonte")
    shutil.copytree(
        FRAMEWORK_ROOT / "rpa_3003",
        source / "rpa_3003",
        ignore=shutil.ignore_patterns("*.egg-info"),
    )
    for name in SOURCE_FILES:
        shutil.copy2(FRAMEWORK_ROOT / name, source / name)
    # Garante bytecode junto do template: ele não pode ir para o sdist nem para a wheel.
    py_compile.compile(
        str(source / "rpa_3003" / "templates" / "__init__.py"),
        cfile=str(source / "rpa_3003" / "templates" / "__pycache__" / "__init__.cpython-0.pyc"),
    )
    dist = tmp_path_factory.mktemp("dist")
    completed = _run([sys.executable, "-m", "build", "--outdir", str(dist), str(source)])
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return dist


@pytest.mark.timeout(BUILD_TIMEOUT_S)
def test_wheel_built_from_sdist_ships_template_entry_point_and_python_requires(
    dist_dir: Path,
) -> None:
    [wheel] = dist_dir.glob("rpa_3003-*.whl")
    [sdist] = dist_dir.glob("rpa_3003-*.tar.gz")
    assert wheel.name == f"rpa_3003-{__version__}-py3-none-any.whl"

    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        dist_info = f"rpa_3003-{__version__}.dist-info"
        metadata = archive.read(f"{dist_info}/METADATA").decode("utf-8")
        entry_points = archive.read(f"{dist_info}/entry_points.txt").decode("utf-8")
    prefix = "rpa_3003/templates/example/"
    shipped = {name.removeprefix(prefix) for name in names if name.startswith(prefix)}
    assert shipped == _template_files()
    assert len(shipped) == 19
    assert not [name for name in names if name.endswith((".pyc", ".pyo")) or "__pycache__" in name]
    assert not [name for name in names if name.startswith(("tests/", "projects/"))]
    assert "Requires-Python: >=3.12" in metadata.splitlines()
    assert "rpa3003 = rpa_3003.cli:main" in entry_points.splitlines()

    with tarfile.open(sdist) as archive:
        members = archive.getnames()
    root = f"rpa_3003-{__version__}"
    assert f"{root}/requirements.txt" in members
    assert f"{root}/requirements-dev.txt" in members
    assert not [name for name in members if name.endswith(".pyc") or "__pycache__" in name]


@pytest.mark.timeout(INSTALL_TIMEOUT_S)
def test_pip_install_in_clean_venv_provides_rpa3003_and_example_template(
    dist_dir: Path, tmp_path: Path
) -> None:
    [wheel] = dist_dir.glob("rpa_3003-*.whl")
    venv = tmp_path / "venv"
    created = _run([sys.executable, "-m", "venv", str(venv)])
    assert created.returncode == 0, created.stderr
    scripts = venv / ("Scripts" if sys.platform == "win32" else "bin")
    python = scripts / ("python.exe" if sys.platform == "win32" else "python")

    installed = _run([str(python), "-m", "pip", "install", str(wheel)], timeout=INSTALL_TIMEOUT_S)
    assert installed.returncode == 0, installed.stdout + installed.stderr

    executable = shutil.which("rpa3003", path=str(scripts))
    assert executable is not None
    version = _run([executable, "--version"], cwd=tmp_path)
    assert version.returncode == 0, version.stderr
    assert version.stdout == f"rpa3003 {__version__}\n"
    templates = _run([executable, "templates"], cwd=tmp_path)
    assert templates.returncode == 0, templates.stderr
    assert templates.stdout.startswith("example — ")
    # O pacote vem do site-packages do venv, não da árvore do repositório.
    location = _run([str(python), "-c", "import rpa_3003; print(rpa_3003.__file__)"], cwd=tmp_path)
    assert Path(location.stdout.strip()).is_relative_to(venv)


@pytest.mark.timeout(BUILD_TIMEOUT_S)
def test_pip_refuses_python_3_11_by_python_requires(dist_dir: Path, tmp_path: Path) -> None:
    """O pip recusa a instalação para Python 3.11 (`--python-version` simula o interpretador)."""
    [wheel] = dist_dir.glob("rpa_3003-*.whl")
    completed = _run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--dry-run",
            "--no-deps",
            "--ignore-installed",
            "--only-binary=:all:",
            "--python-version",
            "3.11",
            "--target",
            str(tmp_path / "alvo"),
            str(wheel),
        ]
    )
    assert completed.returncode != 0
    output = completed.stdout + completed.stderr
    assert "requires a different Python" in output
    assert "not in '>=3.12'" in output
