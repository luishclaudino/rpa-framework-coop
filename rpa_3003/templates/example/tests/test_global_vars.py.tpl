"""Testes de configuração do projeto ${project_name}."""
from __future__ import annotations

import pytest

import global_vars
from rpa_3003.core.config import Environment
from rpa_3003.core.credentials import MemoryCredentialProvider
from rpa_3003.core.exceptions import ConfigError


@pytest.mark.parametrize("env", list(Environment))
def test_settings_defined_for_every_env(env: Environment) -> None:
    assert global_vars.get_settings(env).default_timeout_s > 0


@pytest.mark.parametrize("env", list(Environment))
def test_credential_targets_follow_convention(env: Environment) -> None:
    for alias, target in global_vars.CREDENTIAL_TARGETS[env].items():
        assert target == f"rpa3003/{global_vars.PROJECT_NAME}/{env}/{alias.lower()}"


def test_get_credential_uses_target_of_env(credentials: MemoryCredentialProvider) -> None:
    target = global_vars.CREDENTIAL_TARGETS[Environment.DEV]["SISTEMA_ALVO"]
    credentials.set(target, "usuario_teste", "senha_teste")
    assert global_vars.get_credential("SISTEMA_ALVO", Environment.DEV).username == "usuario_teste"


def test_unknown_alias_raises_config_error() -> None:
    with pytest.raises(ConfigError):
        global_vars.get_credential("INEXISTENTE", Environment.DEV)
