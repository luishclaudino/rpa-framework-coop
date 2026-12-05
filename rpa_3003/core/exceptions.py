"""Hierarquia única de exceções do rpa_3003, com código de saída e contexto estruturado.

Cada classe carrega o código de saída do processo associado à sua categoria (§9.4):
`BusinessError` → 3, `ConfigError`/`CredentialError` → 4, `ProjectLockedError` → 5 e as demais
(`RPASystemError` e descendentes) → 1. Subclasses herdam o `exit_code` da classe-mãe.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, ClassVar

__all__ = [
    "ArchiveError",
    "BrowserError",
    "BrowserNotSupportedError",
    "BrowserTimeoutError",
    "BusinessError",
    "ConfigError",
    "CredentialError",
    "CredentialNotFoundError",
    "CryptoError",
    "CsvError",
    "DateParseError",
    "DeployError",
    "DesktopError",
    "DownloadTimeoutError",
    "DriverInitializationError",
    "ElementNotFoundError",
    "EmailError",
    "FileOperationError",
    "ImageNotFoundError",
    "ImageProcessingError",
    "InvalidProjectNameError",
    "InvalidProjectStructureError",
    "JsonError",
    "PdfError",
    "ProjectAlreadyExistsError",
    "ProjectLockedError",
    "ProjectNotFoundError",
    "RPA3003Error",
    "RPASystemError",
    "StepLoadError",
    "TemplateNotFoundError",
    "TextFileError",
    "UnsafeArchiveError",
    "UtilsError",
    "WindowNotFoundError",
]


class RPA3003Error(Exception):
    """Base de todas as exceções do framework.

    Atributos:
        message: mensagem em português, sem dados sensíveis.
        context: dados estruturados adicionais (nunca senhas).
        exit_code: código de saída do processo associado à categoria.
    """

    exit_code: ClassVar[int] = 1

    def __init__(self, message: str, *, context: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message: str = message
        self.context: dict[str, Any] = dict(context or {})

    def __str__(self) -> str:
        """Retorna `message` ou `message (chave=valor_repr, ...)` quando há contexto."""
        if not self.context:
            return self.message
        details = ", ".join(f"{k}={v!r}" for k, v in self.context.items())
        return f"{self.message} ({details})"


# --- Configuração, estrutura e templates (código 4) -------------------------------------


class ConfigError(RPA3003Error):
    """Erro de configuração, de estrutura de projeto ou de template."""

    exit_code: ClassVar[int] = 4


class InvalidProjectNameError(ConfigError):
    """Nome de projeto fora da regra `^[a-z][a-z0-9_]{2,49}$` ou reservado."""


class ProjectNotFoundError(ConfigError):
    """Projeto inexistente no diretório de projetos."""


class ProjectAlreadyExistsError(ConfigError):
    """Projeto de destino já existe no diretório de projetos."""


class InvalidProjectStructureError(ConfigError):
    """Estrutura de projeto inválida; `problems` lista cada problema encontrado."""

    def __init__(self, message: str, problems: Sequence[str]) -> None:
        super().__init__(message, context={"problemas": len(problems)})
        self.problems: list[str] = list(problems)


class TemplateNotFoundError(ConfigError):
    """Template de projeto inexistente."""


class StepLoadError(ConfigError):
    """Falha ao importar ou validar um step do workflow."""


# --- Credenciais (código 4) -------------------------------------------------------------


class CredentialError(RPA3003Error):
    """Falha ao obter, gravar ou remover uma credencial."""

    exit_code: ClassVar[int] = 4


class CredentialNotFoundError(CredentialError):
    """Credencial inexistente no provider consultado."""


# --- Execução concorrente (código 5) ----------------------------------------------------


class ProjectLockedError(RPA3003Error):
    """Projeto já em execução no mesmo ambiente (lock de instância única ocupado)."""

    exit_code: ClassVar[int] = 5


# --- Negócio (código 3) -----------------------------------------------------------------


class BusinessError(RPA3003Error):
    """Violação de regra de negócio (dados inválidos, item não elegível). Nunca retentada."""

    exit_code: ClassVar[int] = 3


# --- Sistema (código 1) -----------------------------------------------------------------


class RPASystemError(RPA3003Error):
    """Falha técnica recuperável (sistema indisponível, timeout). Retentável por `retry`."""

    exit_code: ClassVar[int] = 1


class DeployError(RPASystemError):
    """Falha na promoção de `workflows/dev` para `workflows/prd`."""


class BrowserError(RPASystemError):
    """Falha na automação de navegador."""


class BrowserNotSupportedError(BrowserError):
    """Tipo de navegador não registrado na `DriverFactory`."""


class DriverInitializationError(BrowserError):
    """Falha ao iniciar o driver do navegador."""


class ElementNotFoundError(BrowserError):
    """Elemento não encontrado na página dentro do tempo limite."""


class BrowserTimeoutError(BrowserError):
    """Tempo limite esgotado aguardando uma condição no navegador."""


class DownloadTimeoutError(BrowserError):
    """Download não concluído dentro do tempo limite."""


class DesktopError(RPASystemError):
    """Falha na automação desktop."""


class ImageNotFoundError(DesktopError):
    """Imagem de referência não encontrada na tela."""


class WindowNotFoundError(DesktopError):
    """Janela não encontrada."""


class UtilsError(RPASystemError):
    """Falha em um módulo utilitário."""


class FileOperationError(UtilsError):
    """Falha em operação de arquivo ou diretório."""


class TextFileError(UtilsError):
    """Falha na leitura ou escrita de arquivo TXT."""


class JsonError(UtilsError):
    """Falha na leitura, escrita ou conversão de JSON."""


class CsvError(UtilsError):
    """Falha na leitura ou escrita de CSV."""


class ArchiveError(UtilsError):
    """Falha ao criar ou extrair arquivo compactado."""


class UnsafeArchiveError(ArchiveError):
    """Arquivo compactado com membro inseguro (path traversal, link ou caminho absoluto)."""


class DateParseError(UtilsError):
    """Falha ao interpretar data ou hora."""


class CryptoError(UtilsError):
    """Falha em operação de criptografia."""


class EmailError(UtilsError):
    """Falha no envio de e-mail."""


class ImageProcessingError(UtilsError):
    """Falha no processamento de imagem."""


class PdfError(UtilsError):
    """Falha na leitura, criação ou edição de PDF."""
