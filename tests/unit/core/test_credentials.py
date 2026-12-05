"""Testes de `core/credentials.py`: RF-018 (win32cred simulado), RF-019 e RF-020."""

from __future__ import annotations

import dataclasses
import importlib.util
import os
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from rpa_3003.core import credentials as credentials_module
from rpa_3003.core.config import Environment
from rpa_3003.core.credentials import (
    ERROR_NOT_FOUND,
    TARGET_PREFIX,
    Credential,
    CredentialProvider,
    EnvCredentialProvider,
    MemoryCredentialProvider,
    WindowsCredentialProvider,
    build_target,
    get_credential,
    get_credential_provider,
    set_default_provider,
)
from rpa_3003.core.exceptions import ConfigError, CredentialError, CredentialNotFoundError
from rpa_3003.core.logger import setup_logging

TARGET = "rpa3003/demo/dev/portal"
ReadLines = Callable[[Path], list[str]]


class FakePyWinError(Exception):
    """Imita `pywintypes.error(winerror, funcname, strerror)`."""

    def __init__(self, winerror: int, funcname: str, strerror: str) -> None:
        super().__init__(winerror, funcname, strerror)
        self.winerror = winerror
        self.funcname = funcname
        self.strerror = strerror


@pytest.fixture
def fake_win32(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Instala `win32cred` e `pywintypes` falsos em sys.modules e força `sys.platform`."""
    win32cred = ModuleType("win32cred")
    win32cred.CRED_TYPE_GENERIC = 1  # type: ignore[attr-defined]
    win32cred.CRED_PERSIST_LOCAL_MACHINE = 2  # type: ignore[attr-defined]
    win32cred.CredRead = MagicMock(name="CredRead")  # type: ignore[attr-defined]
    win32cred.CredWrite = MagicMock(name="CredWrite")  # type: ignore[attr-defined]
    win32cred.CredDelete = MagicMock(name="CredDelete")  # type: ignore[attr-defined]
    pywintypes = ModuleType("pywintypes")
    pywintypes.error = FakePyWinError  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "win32cred", win32cred)
    monkeypatch.setitem(sys.modules, "pywintypes", pywintypes)
    monkeypatch.setattr(sys, "platform", "win32")
    return SimpleNamespace(win32cred=win32cred, pywintypes=pywintypes)


# --- Credential --------------------------------------------------------------------------


def test_credential_str_and_repr_are_masked() -> None:
    cred = Credential(TARGET, "ana", "S3nh@Forte")
    assert str(cred) == f"Credential(target='{TARGET}', username='ana', password='****')"
    assert "S3nh@Forte" not in repr(cred)
    assert "ana" in repr(cred)
    assert cred.password == "S3nh@Forte"


def test_credential_is_immutable() -> None:
    cred = Credential(TARGET, "ana", "x")
    with pytest.raises(dataclasses.FrozenInstanceError):
        cred.password = "y"  # type: ignore[misc]


# --- build_target ------------------------------------------------------------------------


def test_build_target_follows_the_convention() -> None:
    assert TARGET_PREFIX == "rpa3003"
    assert build_target("demo", Environment.PRD, "SISTEMA_ALVO") == "rpa3003/demo/prd/sistema_alvo"
    assert build_target("demo", "DEV", "Portal") == "rpa3003/demo/dev/portal"


def test_build_target_rejects_invalid_env() -> None:
    with pytest.raises(ConfigError):
        build_target("demo", "hml", "x")


# --- WindowsCredentialProvider (RF-018) ---------------------------------------------------


def test_windows_get_decodes_utf16_blob(fake_win32: SimpleNamespace) -> None:
    fake_win32.win32cred.CredRead.return_value = {
        "TargetName": TARGET,
        "UserName": "ana",
        "CredentialBlob": "Xyz123!".encode("utf-16-le"),
    }
    cred = WindowsCredentialProvider().get(TARGET)
    assert (cred.target, cred.username, cred.password) == (TARGET, "ana", "Xyz123!")
    fake_win32.win32cred.CredRead.assert_called_once_with(TargetName=TARGET, Type=1)


def test_windows_get_falls_back_to_utf8(fake_win32: SimpleNamespace) -> None:
    fake_win32.win32cred.CredRead.return_value = {
        "UserName": "ana",
        "CredentialBlob": "ção".encode(),  # 5 bytes: UTF-16-LE inválido
    }
    assert WindowsCredentialProvider().get(TARGET).password == "ção"


def test_windows_get_undecodable_blob_raises(fake_win32: SimpleNamespace) -> None:
    fake_win32.win32cred.CredRead.return_value = {
        "UserName": "ana",
        "CredentialBlob": b"\xff\xfe\xff",
    }
    with pytest.raises(CredentialError, match="decodificar"):
        WindowsCredentialProvider().get(TARGET)


def test_windows_get_accepts_str_and_missing_blob(fake_win32: SimpleNamespace) -> None:
    provider = WindowsCredentialProvider()
    fake_win32.win32cred.CredRead.return_value = {"UserName": "ana", "CredentialBlob": "texto"}
    assert provider.get(TARGET).password == "texto"
    fake_win32.win32cred.CredRead.return_value = {"UserName": None, "CredentialBlob": None}
    cred = provider.get(TARGET)
    assert (cred.username, cred.password) == ("", "")


def test_windows_get_not_found_has_target_user_and_instruction(
    fake_win32: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(credentials_module, "resolve_user", lambda user=None: "svc_rpa")
    fake_win32.win32cred.CredRead.side_effect = FakePyWinError(
        ERROR_NOT_FOUND, "CredRead", "Elemento não encontrado."
    )
    with pytest.raises(CredentialNotFoundError) as info:
        WindowsCredentialProvider().get(TARGET)
    message = str(info.value)
    assert TARGET in message
    assert f"rpa3003 cred set {TARGET}" in message
    assert "'svc_rpa'" in message
    assert info.value.exit_code == 4


def test_windows_get_other_error_is_credential_error(fake_win32: SimpleNamespace) -> None:
    fake_win32.win32cred.CredRead.side_effect = FakePyWinError(5, "CredRead", "Acesso negado.")
    with pytest.raises(CredentialError) as info:
        WindowsCredentialProvider().get(TARGET)
    assert not isinstance(info.value, CredentialNotFoundError)
    assert "Acesso negado." in str(info.value)


def test_windows_winerror_read_from_args(fake_win32: SimpleNamespace) -> None:
    error = FakePyWinError(ERROR_NOT_FOUND, "CredRead", "x")
    del error.winerror
    fake_win32.win32cred.CredRead.side_effect = error
    assert WindowsCredentialProvider().exists(TARGET) is False


def test_windows_error_without_code_is_credential_error(fake_win32: SimpleNamespace) -> None:
    error = FakePyWinError(0, "CredRead", "x")
    del error.winerror
    error.args = ("sem código",)
    fake_win32.win32cred.CredRead.side_effect = error
    with pytest.raises(CredentialError):
        WindowsCredentialProvider().get(TARGET)


def test_windows_set_calls_credwrite(fake_win32: SimpleNamespace) -> None:
    WindowsCredentialProvider().set(TARGET, "ana", "Xyz123!")
    fake_win32.win32cred.CredWrite.assert_called_once_with(
        {
            "Type": 1,
            "TargetName": TARGET,
            "UserName": "ana",
            "CredentialBlob": "Xyz123!",
            "Persist": 2,
            "Comment": "Gerenciado por rpa3003",
        },
        0,
    )


def test_windows_set_error_is_credential_error(fake_win32: SimpleNamespace) -> None:
    fake_win32.win32cred.CredWrite.side_effect = FakePyWinError(1312, "CredWrite", "Sessão.")
    with pytest.raises(CredentialError, match="Falha ao gravar"):
        WindowsCredentialProvider().set(TARGET, "ana", "x")


def test_windows_delete(fake_win32: SimpleNamespace) -> None:
    provider = WindowsCredentialProvider()
    provider.delete(TARGET)
    fake_win32.win32cred.CredDelete.assert_called_once_with(TargetName=TARGET, Type=1)
    fake_win32.win32cred.CredDelete.side_effect = FakePyWinError(ERROR_NOT_FOUND, "CredDelete", "")
    with pytest.raises(CredentialNotFoundError):
        provider.delete(TARGET)
    fake_win32.win32cred.CredDelete.side_effect = FakePyWinError(5, "CredDelete", "Negado.")
    with pytest.raises(CredentialError, match="Falha ao remover"):
        provider.delete(TARGET)


def test_windows_exists(fake_win32: SimpleNamespace) -> None:
    provider = WindowsCredentialProvider()
    fake_win32.win32cred.CredRead.return_value = {"UserName": "ana", "CredentialBlob": b""}
    assert provider.exists(TARGET) is True
    fake_win32.win32cred.CredRead.side_effect = FakePyWinError(ERROR_NOT_FOUND, "CredRead", "")
    assert provider.exists(TARGET) is False
    fake_win32.win32cred.CredRead.side_effect = FakePyWinError(5, "CredRead", "Negado.")
    with pytest.raises(CredentialError):
        provider.exists(TARGET)


def test_windows_provider_requires_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(CredentialError) as info:
        WindowsCredentialProvider()
    assert str(info.value) == "WindowsCredentialProvider requer Windows"


def test_windows_provider_without_pywin32(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "win32cred", None)
    with pytest.raises(CredentialError, match="pywin32"):
        WindowsCredentialProvider()


# --- EnvCredentialProvider (RF-020) -------------------------------------------------------


def test_env_names_normalize_the_target() -> None:
    assert EnvCredentialProvider.env_names("rpa3003/demo/dev/portal") == (
        "RPA3003_CRED_RPA3003_DEMO_DEV_PORTAL_USERNAME",
        "RPA3003_CRED_RPA3003_DEMO_DEV_PORTAL_PASSWORD",
    )
    assert EnvCredentialProvider.env_names("a.b-c d")[0] == "RPA3003_CRED_A_B_C_D_USERNAME"


def test_env_provider_reads_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RPA3003_CRED_RPA3003_DEMO_DEV_PORTAL_USERNAME", "ana")
    monkeypatch.setenv("RPA3003_CRED_RPA3003_DEMO_DEV_PORTAL_PASSWORD", "x1y2")
    cred = EnvCredentialProvider().get("rpa3003/demo/dev/portal")
    assert (cred.username, cred.password) == ("ana", "x1y2")


def test_env_provider_missing_variable_is_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RPA3003_CRED_RPA3003_DEMO_DEV_PORTAL_USERNAME", "ana")
    provider = EnvCredentialProvider()
    assert provider.exists(TARGET) is False
    with pytest.raises(CredentialNotFoundError) as info:
        provider.get(TARGET)
    assert TARGET in str(info.value)
    assert "RPA3003_CRED_RPA3003_DEMO_DEV_PORTAL_PASSWORD" in str(info.value)


def test_env_provider_set_and_delete_change_process_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_var, password_var = EnvCredentialProvider.env_names(TARGET)
    monkeypatch.delenv(user_var, raising=False)
    monkeypatch.delenv(password_var, raising=False)
    provider = EnvCredentialProvider()
    provider.set(TARGET, "ana", "x1y2")
    assert os.environ[user_var] == "ana"
    assert provider.exists(TARGET) is True
    provider.delete(TARGET)
    assert user_var not in os.environ
    assert password_var not in os.environ
    with pytest.raises(CredentialNotFoundError):
        provider.delete(TARGET)


# --- MemoryCredentialProvider ------------------------------------------------------------


def test_memory_provider_crud() -> None:
    provider = MemoryCredentialProvider({TARGET: ("ana", "s1")})
    assert provider.get(TARGET).password == "s1"
    provider.set(TARGET, "bia", "s2")
    assert provider.get(TARGET).username == "bia"
    assert provider.exists(TARGET) is True
    provider.delete(TARGET)
    assert provider.exists(TARGET) is False
    with pytest.raises(CredentialNotFoundError, match=TARGET):
        provider.get(TARGET)
    with pytest.raises(CredentialNotFoundError):
        provider.delete(TARGET)


def test_memory_provider_copies_initial_dict() -> None:
    initial = {TARGET: ("ana", "s1")}
    provider = MemoryCredentialProvider(initial)
    provider.delete(TARGET)
    assert TARGET in initial


@pytest.mark.parametrize("factory", [EnvCredentialProvider, MemoryCredentialProvider])
def test_providers_satisfy_the_protocol(factory: Callable[[], CredentialProvider]) -> None:
    assert isinstance(factory(), CredentialProvider)


def test_windows_provider_satisfies_the_protocol(fake_win32: SimpleNamespace) -> None:
    assert isinstance(WindowsCredentialProvider(), CredentialProvider)


# --- get_credential_provider (RF-020) -----------------------------------------------------


def test_provider_from_variable_memory_is_process_singleton(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RPA3003_CREDENTIAL_PROVIDER", "memory")
    first = get_credential_provider()
    assert isinstance(first, MemoryCredentialProvider)
    assert get_credential_provider("memory") is first


def test_provider_by_name() -> None:
    assert isinstance(get_credential_provider("env"), EnvCredentialProvider)
    assert isinstance(get_credential_provider(" ENV "), EnvCredentialProvider)


def test_provider_invalid_name_lists_accepted_values() -> None:
    with pytest.raises(ConfigError) as info:
        get_credential_provider("vault")
    assert str(info.value) == (
        "Provider de credenciais inválido: 'vault'. Valores aceitos: env, memory, windows"
    )


def test_provider_invalid_variable_lists_accepted_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RPA3003_CREDENTIAL_PROVIDER", "vault")
    with pytest.raises(ConfigError, match="Valores aceitos: env, memory, windows"):
        get_credential_provider()


def test_provider_default_outside_windows_is_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    assert isinstance(get_credential_provider(), EnvCredentialProvider)


def test_provider_default_on_windows_is_windows(fake_win32: SimpleNamespace) -> None:
    assert isinstance(get_credential_provider(), WindowsCredentialProvider)


def test_default_provider_has_precedence_and_can_be_cleared() -> None:
    forced = MemoryCredentialProvider()
    set_default_provider(forced)
    assert get_credential_provider() is forced
    assert get_credential_provider("env") is forced
    set_default_provider(None)
    assert isinstance(get_credential_provider("env"), EnvCredentialProvider)


# --- get_credential ----------------------------------------------------------------------


def test_get_credential_logs_user_and_never_the_password(
    tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path, user="ana", console=False)
    provider = MemoryCredentialProvider({TARGET: ("usuario_banco", "S3nh@Forte")})
    cred = get_credential(TARGET, provider=provider)
    assert cred.username == "usuario_banco"
    lines = read_log_lines(tmp_path)
    assert any(
        "[INFO] [credentials.py]" in line
        and line.endswith(f"Credencial obtida: target={TARGET} usuário=usuario_banco")
        for line in lines
    )
    assert all("S3nh@Forte" not in line for line in lines)


def test_get_credential_uses_default_provider(memory_credentials: MemoryCredentialProvider) -> None:
    memory_credentials.set(TARGET, "ana", "s3nh4")
    assert get_credential(TARGET).password == "s3nh4"


@pytest.mark.parametrize(("username", "password"), [("", "s3nh4"), ("ana", "")])
def test_get_credential_rejects_empty_fields(username: str, password: str) -> None:
    provider = MemoryCredentialProvider({TARGET: (username, password)})
    with pytest.raises(CredentialError, match="sem usuário ou senha"):
        get_credential(TARGET, provider=provider)


def test_get_credential_not_found_propagates() -> None:
    with pytest.raises(CredentialNotFoundError):
        get_credential("rpa3003/demo/dev/inexistente", provider=MemoryCredentialProvider())


# --- global_vars.py como ponto único (RF-019) -------------------------------------------
# Usa o global_vars.py gerado pelo template `example` (`tmp_project`).


@pytest.fixture
def global_vars(
    tmp_project: Path,
    memory_credentials: MemoryCredentialProvider,
    monkeypatch: pytest.MonkeyPatch,
) -> ModuleType:
    spec = importlib.util.spec_from_file_location("global_vars", tmp_project / "global_vars.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "global_vars", module)  # exigido pelo @dataclass
    spec.loader.exec_module(module)  # importação sem credenciais cadastradas não falha
    return module


def test_generated_global_vars_exposes_contract(global_vars: ModuleType) -> None:
    assert global_vars.PROJECT_NAME == "demo_proj"
    assert set(global_vars.SETTINGS) == set(Environment)
    assert set(global_vars.CREDENTIAL_TARGETS) == set(Environment)
    for env in Environment:
        assert global_vars.get_settings(env) is global_vars.SETTINGS[env]
        assert global_vars.get_settings(env).use_browser is False


def test_global_vars_reads_credentials_on_demand(
    global_vars: ModuleType, memory_credentials: MemoryCredentialProvider
) -> None:
    memory_credentials.set("rpa3003/demo_proj/prd/sistema_alvo", "usuario", "s3nh4")
    cred = global_vars.get_credential("SISTEMA_ALVO", Environment.PRD)
    assert cred.target == "rpa3003/demo_proj/prd/sistema_alvo"
    assert cred.username == "usuario"


def test_global_vars_unknown_alias_lists_available(
    global_vars: ModuleType, memory_credentials: MemoryCredentialProvider
) -> None:
    with pytest.raises(ConfigError, match="Disponíveis: SISTEMA_ALVO"):
        global_vars.get_credential("INEXISTENTE", Environment.DEV)
