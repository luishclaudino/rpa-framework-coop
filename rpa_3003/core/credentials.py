"""Obtenção, gravação, verificação e exclusão de credenciais (Strategy `CredentialProvider`).

O provider padrão em Windows é o Gerenciador de Credenciais do Windows (credenciais genéricas,
`CRED_TYPE_GENERIC`, via `pywin32`). `EnvCredentialProvider` lê variáveis de ambiente e
`MemoryCredentialProvider` serve a testes. O target segue `rpa3003/<projeto>/<env>/<alias>`.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from types import ModuleType
from typing import Final, Protocol, runtime_checkable

from rpa_3003.core.config import Environment, get_settings
from rpa_3003.core.exceptions import ConfigError, CredentialError, CredentialNotFoundError
from rpa_3003.core.logger import get_logger, register_secret, resolve_user

__all__ = [
    "ERROR_NOT_FOUND",
    "TARGET_PREFIX",
    "Credential",
    "CredentialProvider",
    "EnvCredentialProvider",
    "MemoryCredentialProvider",
    "WindowsCredentialProvider",
    "build_target",
    "get_credential",
    "get_credential_provider",
    "set_default_provider",
]

ERROR_NOT_FOUND: Final[int] = 1168  # winerror do CredRead para credencial inexistente
TARGET_PREFIX: Final[str] = "rpa3003"

_ENV_CRED_PREFIX: Final[str] = "RPA3003_CRED_"
_NON_ALNUM: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9]")
_WINDOWS_COMMENT: Final[str] = "Gerenciado por rpa3003"

log = get_logger()


@dataclass(frozen=True, slots=True)
class Credential:
    """Credencial obtida de um provider; a senha nunca aparece em `repr` nem em `str`."""

    target: str
    username: str
    password: str = field(repr=False)

    def __str__(self) -> str:
        """Credential(target='...', username='...', password='****')."""
        return f"Credential(target={self.target!r}, username={self.username!r}, password='****')"


@runtime_checkable
class CredentialProvider(Protocol):
    """Contrato de um backend de credenciais (Windows, variáveis de ambiente, memória...)."""

    def get(self, target: str) -> Credential:
        """Retorna a credencial do target; inexistente → CredentialNotFoundError."""
        ...

    def set(self, target: str, username: str, password: str) -> None:
        """Grava (ou substitui) a credencial do target."""
        ...

    def delete(self, target: str) -> None:
        """Remove a credencial do target; inexistente → CredentialNotFoundError."""
        ...

    def exists(self, target: str) -> bool:
        """Indica se há credencial cadastrada para o target."""
        ...


def _windows_not_found(target: str) -> CredentialNotFoundError:
    """Monta a mensagem padrão de credencial ausente no Gerenciador de Credenciais."""
    return CredentialNotFoundError(
        f"Credencial '{target}' não encontrada no Gerenciador de Credenciais do Windows do "
        f"usuário '{resolve_user()}'. Cadastre com: rpa3003 cred set {target}"
    )


def _winerror(exc: BaseException) -> int | None:
    """Extrai o código `winerror` de um `pywintypes.error`."""
    code = getattr(exc, "winerror", None)
    if isinstance(code, int):
        return code
    if exc.args and isinstance(exc.args[0], int):
        return exc.args[0]
    return None


def _decode_blob(target: str, blob: bytes | str | None) -> str:
    """Decodifica o `CredentialBlob` como UTF-16-LE, com alternativa UTF-8."""
    if blob is None:
        return ""
    if isinstance(blob, str):
        return blob
    try:
        return blob.decode("utf-16-le")
    except UnicodeDecodeError:
        pass
    try:
        return blob.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CredentialError(
            f"Não foi possível decodificar a senha da credencial '{target}'"
        ) from exc


class WindowsCredentialProvider:
    """Credenciais genéricas do Gerenciador de Credenciais do Windows.

    get: win32cred.CredRead(TargetName=target, Type=CRED_TYPE_GENERIC); blob decodificado
         UTF-16-LE (fallback UTF-8); pywintypes.error com winerror 1168 → CredentialNotFoundError
         `Credencial '<target>' não encontrada no Gerenciador de Credenciais do Windows do usuário
         '<usuário>'. Cadastre com: rpa3003 cred set <target>`; outros erros → CredentialError.
    set: CredWrite({'Type': CRED_TYPE_GENERIC, 'TargetName': target, 'UserName': username,
         'CredentialBlob': password, 'Persist': CRED_PERSIST_LOCAL_MACHINE,
         'Comment': 'Gerenciado por rpa3003'}, 0).
    delete: CredDelete(TargetName=target, Type=CRED_TYPE_GENERIC); inexistente →
            CredentialNotFoundError.
    Instanciar fora de Windows → CredentialError('WindowsCredentialProvider requer Windows').
    """

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise CredentialError("WindowsCredentialProvider requer Windows")
        self._win32cred, self._pywintypes = self._load_modules()

    @staticmethod
    def _load_modules() -> tuple[ModuleType, ModuleType]:
        """Importa `win32cred` e `pywintypes` sob demanda (dependências exclusivas de Windows)."""
        try:
            import pywintypes
            import win32cred
        except ImportError as exc:
            raise CredentialError(
                "Dependência 'pywin32' não instalada; instale com: pip install pywin32"
            ) from exc
        return win32cred, pywintypes

    def _read(self, target: str) -> dict[str, object]:
        """Executa o `CredRead`, convertendo os erros do Windows em exceções do framework."""
        try:
            raw = self._win32cred.CredRead(
                TargetName=target, Type=self._win32cred.CRED_TYPE_GENERIC
            )
        except self._pywintypes.error as exc:
            if _winerror(exc) == ERROR_NOT_FOUND:
                raise _windows_not_found(target) from exc
            raise CredentialError(
                f"Falha ao ler a credencial '{target}' do Gerenciador de Credenciais do Windows: "
                f"{getattr(exc, 'strerror', exc)}"
            ) from exc
        return dict(raw)

    def get(self, target: str) -> Credential:
        """Lê a credencial genérica `target` do Gerenciador de Credenciais do Windows."""
        raw = self._read(target)
        username = raw.get("UserName")
        blob = raw.get("CredentialBlob")
        password = _decode_blob(target, blob if isinstance(blob, bytes | str) else None)
        return Credential(
            target=target,
            username=username if isinstance(username, str) else "",
            password=password,
        )

    def set(self, target: str, username: str, password: str) -> None:
        """Grava a credencial genérica com persistência `CRED_PERSIST_LOCAL_MACHINE`."""
        credential = {
            "Type": self._win32cred.CRED_TYPE_GENERIC,
            "TargetName": target,
            "UserName": username,
            "CredentialBlob": password,
            "Persist": self._win32cred.CRED_PERSIST_LOCAL_MACHINE,
            "Comment": _WINDOWS_COMMENT,
        }
        try:
            self._win32cred.CredWrite(credential, 0)
        except self._pywintypes.error as exc:
            raise CredentialError(
                f"Falha ao gravar a credencial '{target}' no Gerenciador de Credenciais do "
                f"Windows: {getattr(exc, 'strerror', exc)}"
            ) from exc

    def delete(self, target: str) -> None:
        """Remove a credencial genérica `target`."""
        try:
            self._win32cred.CredDelete(TargetName=target, Type=self._win32cred.CRED_TYPE_GENERIC)
        except self._pywintypes.error as exc:
            if _winerror(exc) == ERROR_NOT_FOUND:
                raise _windows_not_found(target) from exc
            raise CredentialError(
                f"Falha ao remover a credencial '{target}' do Gerenciador de Credenciais do "
                f"Windows: {getattr(exc, 'strerror', exc)}"
            ) from exc

    def exists(self, target: str) -> bool:
        """Indica se a credencial genérica `target` está cadastrada."""
        try:
            self._read(target)
        except CredentialNotFoundError:
            return False
        return True


class EnvCredentialProvider:
    """Lê RPA3003_CRED_<NORM>_USERNAME e RPA3003_CRED_<NORM>_PASSWORD, onde
    NORM = re.sub(r'[^A-Za-z0-9]', '_', target).upper(). set/delete alteram os.environ
    do processo atual."""

    @staticmethod
    def env_names(target: str) -> tuple[str, str]:
        """Nomes das variáveis de usuário e senha do target."""
        normalized = _NON_ALNUM.sub("_", target).upper()
        return (
            f"{_ENV_CRED_PREFIX}{normalized}_USERNAME",
            f"{_ENV_CRED_PREFIX}{normalized}_PASSWORD",
        )

    def get(self, target: str) -> Credential:
        """Lê usuário e senha das variáveis de ambiente do target."""
        user_var, password_var = self.env_names(target)
        username = os.environ.get(user_var)
        password = os.environ.get(password_var)
        if username is None or password is None:
            raise CredentialNotFoundError(
                f"Credencial '{target}' não encontrada nas variáveis de ambiente "
                f"{user_var} e {password_var}"
            )
        return Credential(target=target, username=username, password=password)

    def set(self, target: str, username: str, password: str) -> None:
        """Define as variáveis de ambiente do target no processo atual."""
        user_var, password_var = self.env_names(target)
        os.environ[user_var] = username
        os.environ[password_var] = password

    def delete(self, target: str) -> None:
        """Remove as variáveis de ambiente do target no processo atual."""
        if not self.exists(target):
            user_var, password_var = self.env_names(target)
            raise CredentialNotFoundError(
                f"Credencial '{target}' não encontrada nas variáveis de ambiente "
                f"{user_var} e {password_var}"
            )
        for name in self.env_names(target):
            os.environ.pop(name, None)

    def exists(self, target: str) -> bool:
        """Indica se as duas variáveis de ambiente do target estão definidas."""
        return all(name in os.environ for name in self.env_names(target))


class MemoryCredentialProvider:
    """Armazena em dicionário interno (testes)."""

    def __init__(self, initial: dict[str, tuple[str, str]] | None = None) -> None:
        self._store: dict[str, tuple[str, str]] = dict(initial or {})

    def get(self, target: str) -> Credential:
        """Retorna a credencial armazenada para o target."""
        if target not in self._store:
            raise CredentialNotFoundError(
                f"Credencial '{target}' não encontrada no provider em memória"
            )
        username, password = self._store[target]
        return Credential(target=target, username=username, password=password)

    def set(self, target: str, username: str, password: str) -> None:
        """Armazena (ou substitui) a credencial do target."""
        self._store[target] = (username, password)

    def delete(self, target: str) -> None:
        """Remove a credencial do target."""
        if target not in self._store:
            raise CredentialNotFoundError(
                f"Credencial '{target}' não encontrada no provider em memória"
            )
        del self._store[target]

    def exists(self, target: str) -> bool:
        """Indica se há credencial armazenada para o target."""
        return target in self._store


_default_provider: CredentialProvider | None = None
_memory_provider: MemoryCredentialProvider | None = None


def _shared_memory_provider() -> MemoryCredentialProvider:
    """Instância única por processo do provider em memória."""
    global _memory_provider  # instância única por processo (contrato)
    if _memory_provider is None:
        _memory_provider = MemoryCredentialProvider()
    return _memory_provider


_PROVIDERS: Final[dict[str, Callable[[], CredentialProvider]]] = {
    "env": EnvCredentialProvider,
    "memory": _shared_memory_provider,
    "windows": WindowsCredentialProvider,
}


def build_target(project: str, env: Environment | str, alias: str) -> str:
    """'rpa3003/<project>/<env>/<alias.lower()>'."""
    return f"{TARGET_PREFIX}/{project}/{Environment.from_value(env).value}/{alias.lower()}"


def get_credential_provider(name: str | None = None) -> CredentialProvider:
    """Ordem: provider definido por set_default_provider > `name` > settings.credential_provider >
    'windows' se sys.platform == 'win32' senão 'env'. Nome desconhecido → ConfigError
    `Provider de credenciais inválido: '<nome>'. Valores aceitos: env, memory, windows`.
    'memory' retorna uma instância única por processo."""
    if _default_provider is not None:
        return _default_provider
    chosen = name if name is not None else get_settings().credential_provider
    if chosen is None:
        chosen = "windows" if sys.platform == "win32" else "env"
    factory = _PROVIDERS.get(chosen.strip().lower())
    if factory is None:
        accepted = ", ".join(sorted(_PROVIDERS))
        raise ConfigError(
            f"Provider de credenciais inválido: '{chosen}'. Valores aceitos: {accepted}"
        )
    return factory()


def set_default_provider(provider: CredentialProvider | None) -> None:
    """Força o provider padrão do processo (None restaura a resolução automática)."""
    global _default_provider  # provider padrão do processo (contrato)
    _default_provider = provider


def get_credential(target: str, *, provider: CredentialProvider | None = None) -> Credential:
    """Obtém a credencial; username ou password vazio → CredentialError; chama
    register_secret(password); registra INFO 'Credencial obtida: target=<t> usuário=<u>'."""
    source = provider if provider is not None else get_credential_provider()
    credential = source.get(target)
    if not credential.username or not credential.password:
        raise CredentialError(f"Credencial '{target}' sem usuário ou senha cadastrados")
    register_secret(credential.password)
    log.info("Credencial obtida: target={} usuário={}", target, credential.username)
    return credential
