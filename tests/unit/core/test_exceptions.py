"""Testes da hierarquia de exceções (§8.1.5): códigos de saída, herança e `__str__`."""

from __future__ import annotations

import pytest

from rpa_3003.core import exceptions as exc_module
from rpa_3003.core.exceptions import (
    ArchiveError,
    BrowserError,
    BrowserNotSupportedError,
    BrowserTimeoutError,
    BusinessError,
    ConfigError,
    CredentialError,
    CredentialNotFoundError,
    CryptoError,
    CsvError,
    DateParseError,
    DeployError,
    DesktopError,
    DownloadTimeoutError,
    DriverInitializationError,
    ElementNotFoundError,
    EmailError,
    FileOperationError,
    ImageNotFoundError,
    ImageProcessingError,
    InvalidProjectNameError,
    InvalidProjectStructureError,
    JsonError,
    PdfError,
    ProjectAlreadyExistsError,
    ProjectLockedError,
    ProjectNotFoundError,
    RPA3003Error,
    RPASystemError,
    StepLoadError,
    TemplateNotFoundError,
    TextFileError,
    UnsafeArchiveError,
    UtilsError,
    WindowNotFoundError,
)

# (classe, classe-mãe, código de saída) conforme a árvore de §8.1.5.
HIERARCHY: list[tuple[type[RPA3003Error], type[Exception], int]] = [
    (RPA3003Error, Exception, 1),
    (ConfigError, RPA3003Error, 4),
    (InvalidProjectNameError, ConfigError, 4),
    (ProjectNotFoundError, ConfigError, 4),
    (ProjectAlreadyExistsError, ConfigError, 4),
    (InvalidProjectStructureError, ConfigError, 4),
    (TemplateNotFoundError, ConfigError, 4),
    (StepLoadError, ConfigError, 4),
    (CredentialError, RPA3003Error, 4),
    (CredentialNotFoundError, CredentialError, 4),
    (ProjectLockedError, RPA3003Error, 5),
    (BusinessError, RPA3003Error, 3),
    (RPASystemError, RPA3003Error, 1),
    (DeployError, RPASystemError, 1),
    (BrowserError, RPASystemError, 1),
    (BrowserNotSupportedError, BrowserError, 1),
    (DriverInitializationError, BrowserError, 1),
    (ElementNotFoundError, BrowserError, 1),
    (BrowserTimeoutError, BrowserError, 1),
    (DownloadTimeoutError, BrowserError, 1),
    (DesktopError, RPASystemError, 1),
    (ImageNotFoundError, DesktopError, 1),
    (WindowNotFoundError, DesktopError, 1),
    (UtilsError, RPASystemError, 1),
    (FileOperationError, UtilsError, 1),
    (TextFileError, UtilsError, 1),
    (JsonError, UtilsError, 1),
    (CsvError, UtilsError, 1),
    (ArchiveError, UtilsError, 1),
    (UnsafeArchiveError, ArchiveError, 1),
    (DateParseError, UtilsError, 1),
    (CryptoError, UtilsError, 1),
    (EmailError, UtilsError, 1),
    (ImageProcessingError, UtilsError, 1),
    (PdfError, UtilsError, 1),
]


@pytest.mark.parametrize(
    ("cls", "parent", "code"), HIERARCHY, ids=lambda v: getattr(v, "__name__", v)
)
def test_exit_code_and_parent_of_each_class(
    cls: type[RPA3003Error], parent: type[Exception], code: int
) -> None:
    assert cls.__bases__ == (parent,)
    assert cls.exit_code == code
    error = (
        cls("mensagem", ["problema"]) if cls is InvalidProjectStructureError else cls("mensagem")
    )
    assert error.exit_code == code


def test_all_exports_exactly_the_hierarchy() -> None:
    assert sorted(exc_module.__all__) == sorted(cls.__name__ for cls, _, _ in HIERARCHY)


@pytest.mark.parametrize("cls", [cls for cls, _, _ in HIERARCHY], ids=lambda c: c.__name__)
def test_every_class_has_one_line_docstring(cls: type[RPA3003Error]) -> None:
    assert cls.__doc__
    assert cls.__doc__.strip()


def test_str_without_context_is_the_message() -> None:
    error = RPASystemError("Portal indisponível")
    assert str(error) == "Portal indisponível"
    assert error.message == "Portal indisponível"
    assert error.context == {}


def test_str_with_context_lists_repr_of_values() -> None:
    error = BusinessError("Total divergente", context={"total": 1520.4, "conta": "001"})
    assert str(error) == "Total divergente (total=1520.4, conta='001')"
    assert error.context == {"total": 1520.4, "conta": "001"}


def test_context_is_copied_from_mapping() -> None:
    original = {"chave": 1}
    error = ConfigError("erro", context=original)
    original["chave"] = 2
    assert error.context == {"chave": 1}


def test_exception_args_contain_only_the_message() -> None:
    error = ConfigError("erro", context={"a": 1})
    assert error.args == ("erro",)


def test_invalid_project_structure_error_keeps_problems() -> None:
    problems = ["main.py: ausente", "logs/: ausente"]
    error = InvalidProjectStructureError("Projeto inválido; deploy cancelado", problems)
    problems.append("outro")
    assert error.problems == ["main.py: ausente", "logs/: ausente"]
    assert error.context == {"problemas": 2}
    assert str(error) == "Projeto inválido; deploy cancelado (problemas=2)"
    assert error.exit_code == 4


def test_business_error_is_not_a_system_error() -> None:
    assert not issubclass(BusinessError, RPASystemError)
    assert not issubclass(RPASystemError, BusinessError)


def test_exceptions_can_be_raised_and_caught_by_base() -> None:
    with pytest.raises(RPA3003Error) as info:
        raise ElementNotFoundError("Elemento ('id', 'x') não encontrado em 30.0s")
    assert isinstance(info.value, BrowserError)
    assert info.value.exit_code == 1
