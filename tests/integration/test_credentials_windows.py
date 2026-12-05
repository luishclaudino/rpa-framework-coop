"""Integração do RF-018 com o Gerenciador de Credenciais real do Windows (`cmdkey`).

Os testes criam credenciais genéricas de teste na conta do usuário atual e as removem ao final.
Nenhum teste sobrescreve uma credencial existente: se o target do critério de aceitação já
estiver cadastrado, o teste é ignorado; os demais usam targets com sufixo aleatório.
"""

from __future__ import annotations

import secrets
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from rpa_3003.core.credentials import (
    WindowsCredentialProvider,
    get_credential,
    get_credential_provider,
)
from rpa_3003.core.exceptions import CredentialNotFoundError
from rpa_3003.core.logger import get_logger, setup_logging, shutdown_logging

pytestmark = [pytest.mark.integration, pytest.mark.windows]

# Critério de aceitação do RF-018 (valores literais).
CMDKEY_TARGET = "rpa3003/demo/dev/portal"
CMDKEY_USERNAME = "ana"
CMDKEY_PASSWORD = "Xyz123!"
CMDKEY_TIMEOUT_S = 30


def _cmdkey(*args: str) -> subprocess.CompletedProcess[str]:
    """Executa o `cmdkey.exe` do Windows (saída na página de código OEM do console)."""
    return subprocess.run(
        ["cmdkey", *args],
        capture_output=True,
        text=True,
        encoding="oem",
        errors="replace",
        timeout=CMDKEY_TIMEOUT_S,
        check=False,
    )


def _random_target(alias: str) -> str:
    return f"rpa3003/teste_integracao_{secrets.token_hex(4)}/dev/{alias}"


@pytest.fixture
def provider() -> WindowsCredentialProvider:
    return WindowsCredentialProvider()


@pytest.fixture
def cmdkey_credential(provider: WindowsCredentialProvider) -> Iterator[str]:
    """Cadastra o target do RF-018 com `cmdkey /generic` e o remove ao final."""
    if provider.exists(CMDKEY_TARGET):
        pytest.skip(
            f"'{CMDKEY_TARGET}' já existe no Gerenciador de Credenciais; o teste não a sobrescreve"
        )
    created = _cmdkey(
        f"/generic:{CMDKEY_TARGET}", f"/user:{CMDKEY_USERNAME}", f"/pass:{CMDKEY_PASSWORD}"
    )
    assert created.returncode == 0, created.stdout + created.stderr
    try:
        yield CMDKEY_TARGET
    finally:
        _cmdkey(f"/delete:{CMDKEY_TARGET}")
        assert not provider.exists(CMDKEY_TARGET)


@pytest.fixture
def scratch_target(provider: WindowsCredentialProvider) -> Iterator[str]:
    """Target aleatório inexistente; removido ao final se o teste o tiver criado."""
    target = _random_target("portal")
    assert not provider.exists(target)
    try:
        yield target
    finally:
        if provider.exists(target):
            _cmdkey(f"/delete:{target}")


def test_get_credential_reads_generic_credential_created_by_cmdkey(
    cmdkey_credential: str, tmp_path: Path
) -> None:
    setup_logging(tmp_path, user="robo01", file_prefix="cred", console=False)
    assert isinstance(get_credential_provider(), WindowsCredentialProvider)

    credential = get_credential(cmdkey_credential)
    get_logger().info("Senha digitada no portal: {}", credential.password)
    shutdown_logging()

    assert credential.target == CMDKEY_TARGET
    assert credential.username == CMDKEY_USERNAME
    assert credential.password == CMDKEY_PASSWORD
    assert CMDKEY_PASSWORD not in repr(credential)
    assert CMDKEY_PASSWORD not in str(credential)
    [log_file] = tmp_path.glob("cred_*.log")
    log_text = log_file.read_text(encoding="utf-8")
    assert CMDKEY_PASSWORD not in log_text
    lines = log_text.splitlines()
    assert any(
        "[INFO] [credentials.py]" in line
        and line.endswith(f"[robo01] Credencial obtida: target={CMDKEY_TARGET} usuário=ana")
        for line in lines
    )
    assert any(line.endswith("[robo01] Senha digitada no portal: ****") for line in lines)


def test_missing_target_raises_not_found_with_cred_set_instruction(
    scratch_target: str,
) -> None:
    with pytest.raises(CredentialNotFoundError) as caught:
        get_credential(scratch_target)
    message = str(caught.value)
    assert f"Credencial '{scratch_target}' não encontrada" in message
    assert f"rpa3003 cred set {scratch_target}" in message
    assert caught.value.exit_code == 4


def test_windows_provider_set_get_delete_round_trip(
    provider: WindowsCredentialProvider, scratch_target: str
) -> None:
    password = "Çhave#Ünicode-2026"  # senha de teste descartável
    provider.set(scratch_target, "robo_servico", password)

    listed = _cmdkey(f"/list:{scratch_target}")
    assert listed.returncode == 0, listed.stdout
    assert scratch_target in listed.stdout
    assert provider.exists(scratch_target)
    credential = provider.get(scratch_target)
    assert (credential.username, credential.password) == ("robo_servico", password)

    provider.delete(scratch_target)
    assert not provider.exists(scratch_target)
    with pytest.raises(CredentialNotFoundError):
        provider.delete(scratch_target)
