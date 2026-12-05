"""Empacotamento do rpa_3003."""

from __future__ import annotations

import re
from pathlib import Path

from setuptools import find_namespace_packages, setup

ROOT = Path(__file__).parent


def read_version() -> str:
    """Lê __version__ de rpa_3003/__init__.py via regex (sem importar o pacote)."""
    text = (ROOT / "rpa_3003" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__: Final\[str\] = "([^"]+)"', text, re.MULTILINE)
    if match is None:
        raise RuntimeError("Versão não encontrada em rpa_3003/__init__.py")
    return match.group(1)


def read_requirements(name: str) -> list[str]:
    lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith(("#", "-r"))]


setup(
    name="rpa-3003",
    version=read_version(),
    description="Framework RPA padronizado para automações Python em Windows",
    long_description=(ROOT / "README.md").read_text(encoding="utf-8"),
    long_description_content_type="text/markdown",
    python_requires=">=3.12",
    # Namespace: os diretórios do template (sem __init__.py, só arquivos .tpl) entram como
    # pacotes de dados, como o setuptools exige; tests/ e projects/ ficam fora pelo include.
    packages=find_namespace_packages(
        include=["rpa_3003", "rpa_3003.*"], exclude=["*.__pycache__", "*.__pycache__.*"]
    ),
    include_package_data=True,
    package_data={"rpa_3003": ["templates/**/*", "templates/**/.*"]},
    # O glob acima também casaria com os bytecodes de rpa_3003/templates/__pycache__/.
    exclude_package_data={"": ["*.py[cod]"]},
    install_requires=read_requirements("requirements.txt"),
    extras_require={
        "dev": read_requirements("requirements-dev.txt"),
        "ocr": ["pytesseract>=0.3.13"],
        "test": ["pytest>=8.3", "pytest-mock>=3.14"],
    },
    entry_points={"console_scripts": ["rpa3003=rpa_3003.cli:main"]},
    classifiers=[
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Operating System :: Microsoft :: Windows",
    ],
)
