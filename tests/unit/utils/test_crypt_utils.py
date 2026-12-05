"""Testes de `utils/crypt_utils.py` (RF-040); DPAPI real com o marcador `windows`."""

from __future__ import annotations

import base64
import hashlib
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest
from cryptography.fernet import Fernet

from rpa_3003.core.exceptions import CryptoError, FileOperationError
from rpa_3003.utils import crypt_utils, filesystem_utils

FAST_ITERATIONS = 1_000


class _FakePywintypesError(Exception):
    def __init__(self, winerror: int, funcname: str, strerror: str) -> None:
        super().__init__(winerror, funcname, strerror)
        self.strerror = strerror


def _fake_win32(monkeypatch: pytest.MonkeyPatch, **functions: Any) -> list[tuple[Any, ...]]:
    """Instala `win32crypt`/`pywintypes` falsos e devolve as chamadas registradas."""
    calls: list[tuple[Any, ...]] = []
    win32crypt = ModuleType("win32crypt")
    pywintypes = ModuleType("pywintypes")
    pywintypes.error = _FakePywintypesError  # type: ignore[attr-defined]

    def protect(*args: Any) -> bytes:
        calls.append(("protect", *args))
        return b"blob:" + args[0]

    def unprotect(*args: Any) -> tuple[str, bytes]:
        calls.append(("unprotect", *args))
        return ("rpa3003", args[0].removeprefix(b"blob:"))

    win32crypt.CryptProtectData = functions.get("protect", protect)  # type: ignore[attr-defined]
    win32crypt.CryptUnprotectData = functions.get("unprotect", unprotect)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "win32crypt", win32crypt)
    monkeypatch.setitem(sys.modules, "pywintypes", pywintypes)
    monkeypatch.setattr(crypt_utils.sys, "platform", "win32")
    return calls


# --- Fernet -------------------------------------------------------------------------------


def test_encrypt_decrypt_text_round_trip() -> None:
    key = crypt_utils.generate_key()
    token = crypt_utils.encrypt_text("abc", key)
    assert isinstance(token, str) and token.isascii()
    assert crypt_utils.decrypt_text(token, key) == "abc"
    assert crypt_utils.decrypt_text(crypt_utils.encrypt_text("dado sensível", key), key) == (
        "dado sensível"
    )


def test_decrypt_text_with_wrong_key() -> None:
    token = crypt_utils.encrypt_text("abc", crypt_utils.generate_key())
    with pytest.raises(CryptoError) as info:
        crypt_utils.decrypt_text(token, crypt_utils.generate_key())
    assert str(info.value) == "Token inválido ou chave incorreta"
    with pytest.raises(CryptoError, match="Token inválido"):
        crypt_utils.decrypt_text("não é token", crypt_utils.generate_key())


def test_invalid_key_format() -> None:
    with pytest.raises(CryptoError, match="Chave Fernet inválida"):
        crypt_utils.encrypt_text("abc", b"curta")
    with pytest.raises(CryptoError, match="Chave Fernet inválida"):
        crypt_utils.decrypt_bytes(b"x", "texto")  # type: ignore[arg-type]


def test_decrypt_text_non_utf8_payload() -> None:
    key = crypt_utils.generate_key()
    token = crypt_utils.encrypt_bytes(b"\xff\xfe", key).decode("ascii")
    with pytest.raises(CryptoError, match="não é texto UTF-8"):
        crypt_utils.decrypt_text(token, key)


def test_encrypt_decrypt_bytes() -> None:
    key = crypt_utils.generate_key()
    token = crypt_utils.encrypt_bytes(b"\x00\x01binario", key)
    assert Fernet(key).decrypt(token) == b"\x00\x01binario"
    assert crypt_utils.decrypt_bytes(token, key) == b"\x00\x01binario"


# --- Chaves e salt ------------------------------------------------------------------------


def test_derive_key_from_password_is_deterministic() -> None:
    salt = crypt_utils.generate_salt()
    first = crypt_utils.derive_key_from_password("s", salt)
    second = crypt_utils.derive_key_from_password("s", salt)
    assert first == second
    assert len(first) == 44
    assert len(base64.urlsafe_b64decode(first)) == 32
    expected = hashlib.pbkdf2_hmac("sha256", b"s", salt, crypt_utils.PBKDF2_ITERATIONS, 32)
    assert base64.urlsafe_b64decode(first) == expected
    assert crypt_utils.decrypt_text(crypt_utils.encrypt_text("x", first), first) == "x"


def test_derive_key_differs_by_salt_password_and_iterations() -> None:
    salt = b"0123456789abcdef"
    base = crypt_utils.derive_key_from_password("s", salt, iterations=FAST_ITERATIONS)
    assert base != crypt_utils.derive_key_from_password("t", salt, iterations=FAST_ITERATIONS)
    assert base != crypt_utils.derive_key_from_password(
        "s", b"fedcba9876543210", iterations=FAST_ITERATIONS
    )
    assert base != crypt_utils.derive_key_from_password("s", salt, iterations=FAST_ITERATIONS + 1)


def test_derive_key_errors() -> None:
    with pytest.raises(CryptoError, match="salt não pode ser vazio"):
        crypt_utils.derive_key_from_password("s", b"")
    with pytest.raises(CryptoError, match="Parâmetros inválidos"):
        crypt_utils.derive_key_from_password("s", b"salt", iterations=0)


def test_generate_salt_key_and_token() -> None:
    assert len(crypt_utils.generate_salt()) == 16
    assert len(crypt_utils.generate_salt(32)) == 32
    assert crypt_utils.generate_salt() != crypt_utils.generate_salt()
    assert len(crypt_utils.generate_key()) == 44
    token = crypt_utils.generate_token()
    assert len(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))) == 32
    assert crypt_utils.generate_token(8) != crypt_utils.generate_token(8)


# --- Arquivos -----------------------------------------------------------------------------


def test_encrypt_and_decrypt_file(tmp_path: Path) -> None:
    key = crypt_utils.generate_key()
    original = tmp_path / "planilha.xlsx"
    original.write_bytes(b"conteudo \x00 binario" * 100)

    encrypted = crypt_utils.encrypt_file(original, tmp_path / "cifrado" / "planilha.enc", key)
    decrypted = crypt_utils.decrypt_file(encrypted, tmp_path / "plano" / "planilha.xlsx", key)

    assert encrypted.is_absolute() and decrypted.is_absolute()
    assert encrypted.read_bytes() != original.read_bytes()
    assert decrypted.read_bytes() == original.read_bytes()
    with pytest.raises(CryptoError, match="Token inválido"):
        crypt_utils.decrypt_file(encrypted, tmp_path / "x", crypt_utils.generate_key())


def test_file_size_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = crypt_utils.generate_key()
    big = tmp_path / "grande.bin"
    big.write_bytes(b"x" * 101)
    monkeypatch.setattr(crypt_utils, "MAX_FILE_SIZE_BYTES", 100)

    with pytest.raises(CryptoError, match="excede o limite") as info:
        crypt_utils.encrypt_file(big, tmp_path / "out.enc", key)
    assert info.value.context == {"tamanho_bytes": 101}

    exactly = tmp_path / "limite.bin"
    exactly.write_bytes(b"x" * 100)
    token_file = crypt_utils.encrypt_file(exactly, tmp_path / "limite.enc", key)
    assert crypt_utils.decrypt_file(token_file, tmp_path / "volta.bin", key).read_bytes() == (
        b"x" * 100
    )
    token_file.write_bytes(token_file.read_bytes() + b"A" * 16)
    with pytest.raises(CryptoError, match="excede o limite"):
        crypt_utils.decrypt_file(token_file, tmp_path / "volta.bin", key)


def test_token_size_limit_matches_fernet() -> None:
    key = crypt_utils.generate_key()
    for size in (0, 1, 15, 16, 17, 1000):
        assert crypt_utils._token_size_limit(size) == len(Fernet(key).encrypt(b"x" * size))


def test_file_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = crypt_utils.generate_key()
    with pytest.raises(CryptoError, match="Arquivo não encontrado"):
        crypt_utils.encrypt_file(tmp_path / "nao.bin", tmp_path / "x", key)
    source = tmp_path / "a.bin"
    source.write_bytes(b"x")

    def denied(self: Path) -> bytes:
        raise PermissionError(13, "Acesso negado")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_bytes", denied)
        with pytest.raises(CryptoError, match="Falha ao ler"):
            crypt_utils.encrypt_file(source, tmp_path / "x", key)

    def boom(path: object, data: bytes) -> Path:
        raise FileOperationError("Falha ao gravar 'x'")

    monkeypatch.setattr(filesystem_utils, "atomic_write_bytes", boom)
    with pytest.raises(CryptoError, match="Falha ao gravar"):
        crypt_utils.encrypt_file(source, tmp_path / "x", key)


# --- Hash e comparação ---------------------------------------------------------------------


@pytest.mark.parametrize("algorithm", ["sha256", "sha512", "md5", "sha1"])
def test_hash_text(algorithm: Any) -> None:
    assert (
        crypt_utils.hash_text("ação", algorithm)
        == hashlib.new(algorithm, "ação".encode()).hexdigest()
    )


def test_hash_text_unknown_algorithm() -> None:
    with pytest.raises(CryptoError, match="Algoritmo de hash desconhecido"):
        crypt_utils.hash_text("x", "nao-existe")  # type: ignore[arg-type]


def test_hash_file_delegates_to_filesystem(tmp_path: Path) -> None:
    file = tmp_path / "a.bin"
    file.write_bytes(b"abc")
    assert crypt_utils.hash_file(file) == hashlib.sha256(b"abc").hexdigest()
    assert crypt_utils.hash_file(file, "sha512") == hashlib.sha512(b"abc").hexdigest()
    with pytest.raises(FileOperationError):
        crypt_utils.hash_file(tmp_path / "nao.bin")


def test_constant_time_equals() -> None:
    assert crypt_utils.constant_time_equals("abc", "abc")
    assert crypt_utils.constant_time_equals("abc", b"abc")
    assert crypt_utils.constant_time_equals("ação", "ação")
    assert not crypt_utils.constant_time_equals("abc", "abd")
    assert not crypt_utils.constant_time_equals(b"abc", b"abcd")


# --- DPAPI ---------------------------------------------------------------------------------


@pytest.mark.windows
def test_dpapi_round_trip_on_windows() -> None:
    protected = crypt_utils.dpapi_protect(b"x")
    assert protected != b"x"
    assert crypt_utils.dpapi_unprotect(protected) == b"x"

    with_entropy = crypt_utils.dpapi_protect(b"segredo", entropy=b"sal", scope="machine")
    assert crypt_utils.dpapi_unprotect(with_entropy, entropy=b"sal") == b"segredo"
    with pytest.raises(CryptoError, match="Falha ao desproteger dados com DPAPI"):
        crypt_utils.dpapi_unprotect(with_entropy, entropy=b"outra")


def test_dpapi_outside_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(crypt_utils.sys, "platform", "linux")
    with pytest.raises(CryptoError) as info:
        crypt_utils.dpapi_protect(b"x")
    assert str(info.value) == "DPAPI disponível apenas no Windows"
    with pytest.raises(CryptoError, match="DPAPI disponível apenas no Windows"):
        crypt_utils.dpapi_unprotect(b"x")


def test_dpapi_flags_and_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_win32(monkeypatch)

    assert crypt_utils.dpapi_protect(b"x") == b"blob:x"
    crypt_utils.dpapi_protect(b"y", entropy=b"e", scope="machine")
    assert crypt_utils.dpapi_unprotect(b"blob:x", entropy=b"e") == b"x"

    assert calls[0] == ("protect", b"x", "rpa3003", None, None, None, 0x1)
    assert calls[1] == ("protect", b"y", "rpa3003", b"e", None, None, 0x1 | 0x4)
    assert calls[2] == ("unprotect", b"blob:x", b"e", None, None, 0x1)


def test_dpapi_errors_are_wrapped(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: Any) -> bytes:
        raise _FakePywintypesError(13, "CryptUnprotectData", "Os dados são inválidos.")

    _fake_win32(monkeypatch, protect=fail, unprotect=fail)
    with pytest.raises(CryptoError, match="proteger dados com DPAPI: Os dados são inválidos"):
        crypt_utils.dpapi_protect(b"x")
    with pytest.raises(CryptoError, match="desproteger dados com DPAPI") as info:
        crypt_utils.dpapi_unprotect(b"x")
    assert isinstance(info.value.__cause__, _FakePywintypesError)


def test_dpapi_invalid_scope_and_missing_pywin32(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(CryptoError, match="Escopo DPAPI inválido"):
        crypt_utils.dpapi_protect(b"x", scope="global")  # type: ignore[arg-type]

    monkeypatch.setattr(crypt_utils.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "win32crypt", None)  # import falha com ImportError
    with pytest.raises(CryptoError, match="pywin32"):
        crypt_utils.dpapi_unprotect(b"x")


def test_dpapi_error_message_without_strerror() -> None:
    error = crypt_utils._dpapi_error("proteger dados", SimpleNamespace())  # type: ignore[arg-type]
    assert str(error).startswith("Falha ao proteger dados com DPAPI: ")
