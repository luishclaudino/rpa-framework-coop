"""Criptografia simétrica, derivação de chaves, hash, tokens e DPAPI (RF-040).

A criptografia usa Fernet (AES-128-CBC + HMAC-SHA256) do pacote `cryptography`; a chave pode
vir de `generate_key()` ou de uma senha (`derive_key_from_password`, PBKDF2-HMAC-SHA256 com
600.000 iterações). A DPAPI do Windows (`win32crypt`, importado sob demanda) protege dados
para o usuário ou a máquina sem gerenciar chaves.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import sys
from pathlib import Path
from types import ModuleType
from typing import Final, Literal

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from rpa_3003.core.config import StrPath
from rpa_3003.core.exceptions import CryptoError, FileOperationError
from rpa_3003.core.logger import get_logger
from rpa_3003.utils import filesystem_utils

__all__ = [
    "MAX_FILE_SIZE_BYTES",
    "PBKDF2_ITERATIONS",
    "constant_time_equals",
    "decrypt_bytes",
    "decrypt_file",
    "decrypt_text",
    "derive_key_from_password",
    "dpapi_protect",
    "dpapi_unprotect",
    "encrypt_bytes",
    "encrypt_file",
    "encrypt_text",
    "generate_key",
    "generate_salt",
    "generate_token",
    "hash_file",
    "hash_text",
]

PBKDF2_ITERATIONS: Final[int] = 600_000
MAX_FILE_SIZE_BYTES: Final[int] = 256 * 1024 * 1024  # limite de encrypt_file/decrypt_file

_KEY_LENGTH: Final[int] = 32
_DECRYPT_FAILURE_MESSAGE: Final[str] = "Token inválido ou chave incorreta"
_INVALID_KEY_MESSAGE: Final[str] = (
    "Chave Fernet inválida: use generate_key() ou derive_key_from_password() "
    "(32 bytes em base64 urlsafe)"
)
_WEAK_ALGORITHMS: Final[frozenset[str]] = frozenset({"md5", "sha1"})
# Flags da DPAPI (wincrypt.h): sem interface com o usuário e escopo de máquina.
_CRYPTPROTECT_UI_FORBIDDEN: Final[int] = 0x1
_CRYPTPROTECT_LOCAL_MACHINE: Final[int] = 0x4
_DPAPI_DESCRIPTION: Final[str] = "rpa3003"

log = get_logger()


def _fernet(key: bytes) -> Fernet:
    """Instancia o Fernet; chave fora do formato → CryptoError."""
    try:
        return Fernet(key)
    except (ValueError, TypeError) as exc:
        raise CryptoError(_INVALID_KEY_MESSAGE) from exc


def _token_size_limit(plain_size: int) -> int:
    """Tamanho do token Fernet de um conteúdo de `plain_size` bytes (limite de decrypt_file).

    Token = versão (1) + timestamp (8) + IV (16) + texto cifrado com padding PKCS7 + HMAC (32),
    codificado em base64 urlsafe.
    """
    raw = 1 + 8 + 16 + (plain_size // 16 + 1) * 16 + 32
    return 4 * -(-raw // 3)


def _read_limited(src: StrPath, limit: int) -> tuple[Path, bytes]:
    """Lê um arquivo que não pode passar de `limit` bytes."""
    source = Path(src)
    try:
        size = source.stat().st_size
        if size > limit:
            raise CryptoError(
                f"Arquivo excede o limite de {MAX_FILE_SIZE_BYTES // (1024 * 1024)} MB: '{source}'",
                context={"tamanho_bytes": size},
            )
        return source, source.read_bytes()
    except FileNotFoundError as exc:
        raise CryptoError(f"Arquivo não encontrado: '{source}'") from exc
    except OSError as exc:
        raise CryptoError(f"Falha ao ler '{source}': {exc.strerror or exc}") from exc


def _write(dst: StrPath, data: bytes, operation: str) -> Path:
    """Escrita atômica do resultado de encrypt_file/decrypt_file."""
    try:
        target = filesystem_utils.atomic_write_bytes(dst, data)
    except FileOperationError as exc:
        raise CryptoError(exc.message, context=exc.context) from exc
    log.debug("{}: {}", operation, target)
    return target


def generate_key() -> bytes:
    """Gera uma chave Fernet aleatória (`Fernet.generate_key()`).

    Returns:
        Chave de 32 bytes em base64 urlsafe (44 caracteres).
    """
    return Fernet.generate_key()


def generate_salt(nbytes: int = 16) -> bytes:
    """Gera um salt aleatório (`secrets.token_bytes`) para `derive_key_from_password`.

    Args:
        nbytes: tamanho do salt em bytes.

    Returns:
        Salt aleatório; guarde-o junto com o dado cifrado para derivar a mesma chave.
    """
    return secrets.token_bytes(nbytes)


def derive_key_from_password(
    password: str, salt: bytes, *, iterations: int = PBKDF2_ITERATIONS
) -> bytes:
    """Deriva uma chave Fernet de uma senha (PBKDF2-HMAC-SHA256, 32 bytes).

    Args:
        password: senha (codificada em UTF-8).
        salt: salt (ex.: `generate_salt()`); o mesmo salt e a mesma senha geram a mesma chave.
        iterations: iterações do PBKDF2.

    Returns:
        Chave em base64 urlsafe (44 caracteres), compatível com Fernet.

    Raises:
        CryptoError: salt vazio ou parâmetros inválidos.
    """
    if not salt:
        raise CryptoError("O salt não pode ser vazio")
    try:
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(), length=_KEY_LENGTH, salt=salt, iterations=iterations
        )
        derived = kdf.derive(password.encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise CryptoError(f"Parâmetros inválidos para derivação de chave: {exc}") from exc
    return base64.urlsafe_b64encode(derived)


def encrypt_text(plain: str, key: bytes) -> str:
    """Criptografa um texto com Fernet.

    Args:
        plain: texto (codificado em UTF-8).
        key: chave Fernet.

    Returns:
        Token Fernet como `str` ASCII.

    Raises:
        CryptoError: chave inválida.
    """
    return encrypt_bytes(plain.encode("utf-8"), key).decode("ascii")


def decrypt_text(token: str, key: bytes) -> str:
    """Descriptografa um token Fernet gerado por `encrypt_text`.

    Args:
        token: token Fernet.
        key: chave Fernet usada na criptografia.

    Returns:
        Texto original.

    Raises:
        CryptoError: `'Token inválido ou chave incorreta'` ou chave fora do formato.
    """
    data = decrypt_bytes(token.encode("ascii", errors="replace"), key)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CryptoError("O conteúdo descriptografado não é texto UTF-8") from exc


def encrypt_bytes(data: bytes, key: bytes) -> bytes:
    """Criptografa bytes com Fernet.

    Args:
        data: conteúdo.
        key: chave Fernet.

    Returns:
        Token Fernet (bytes ASCII).

    Raises:
        CryptoError: chave inválida.
    """
    return _fernet(key).encrypt(data)


def decrypt_bytes(token: bytes, key: bytes) -> bytes:
    """Descriptografa um token Fernet.

    Args:
        token: token Fernet.
        key: chave Fernet usada na criptografia.

    Returns:
        Conteúdo original.

    Raises:
        CryptoError: `'Token inválido ou chave incorreta'` ou chave fora do formato.
    """
    fernet = _fernet(key)
    try:
        return fernet.decrypt(token)
    except InvalidToken as exc:
        raise CryptoError(_DECRYPT_FAILURE_MESSAGE) from exc


def encrypt_file(src: StrPath, dst: StrPath, key: bytes) -> Path:
    """Criptografa um arquivo inteiro com Fernet (escrita atômica do destino).

    Args:
        src: arquivo original (até `MAX_FILE_SIZE_BYTES`).
        dst: arquivo de destino com o token (o diretório-pai é criado se preciso).
        key: chave Fernet.

    Returns:
        Caminho absoluto do arquivo criptografado.

    Raises:
        CryptoError: arquivo inexistente, acima do limite, chave inválida ou falha de escrita.
    """
    _, data = _read_limited(src, MAX_FILE_SIZE_BYTES)
    return _write(dst, encrypt_bytes(data, key), "encrypt_file")


def decrypt_file(src: StrPath, dst: StrPath, key: bytes) -> Path:
    """Descriptografa um arquivo gerado por `encrypt_file` (escrita atômica do destino).

    Args:
        src: arquivo com o token (até o tamanho do token de `MAX_FILE_SIZE_BYTES`).
        dst: arquivo de destino (o diretório-pai é criado se preciso).
        key: chave Fernet usada na criptografia.

    Returns:
        Caminho absoluto do arquivo descriptografado.

    Raises:
        CryptoError: arquivo inexistente, acima do limite, token inválido, chave incorreta ou
            falha de escrita.
    """
    _, token = _read_limited(src, _token_size_limit(MAX_FILE_SIZE_BYTES))
    return _write(dst, decrypt_bytes(token, key), "decrypt_file")


def hash_text(text: str, algorithm: Literal["sha256", "sha512", "md5", "sha1"] = "sha256") -> str:
    """Hash de um texto (UTF-8).

    `md5` e `sha1` servem só para compatibilidade e verificação de integridade, nunca para
    segurança.

    Args:
        text: texto.
        algorithm: algoritmo do `hashlib`.

    Returns:
        `hexdigest` do texto.

    Raises:
        CryptoError: algoritmo desconhecido.
    """
    try:
        digest = hashlib.new(
            algorithm, text.encode("utf-8"), usedforsecurity=algorithm not in _WEAK_ALGORITHMS
        )
    except ValueError as exc:
        raise CryptoError(f"Algoritmo de hash desconhecido: '{algorithm}'") from exc
    return digest.hexdigest()


def hash_file(path: StrPath, algorithm: str = "sha256") -> str:
    """Hash do conteúdo de um arquivo (delega a `filesystem_utils.file_hash`).

    Args:
        path: arquivo.
        algorithm: algoritmo do `hashlib`.

    Returns:
        `hexdigest` do conteúdo.

    Raises:
        FileOperationError: arquivo inexistente, algoritmo desconhecido ou falha de leitura.
    """
    return filesystem_utils.file_hash(path, algorithm)


def generate_token(nbytes: int = 32) -> str:
    """Gera um token aleatório seguro para URLs (`secrets.token_urlsafe`).

    Args:
        nbytes: bytes de aleatoriedade.

    Returns:
        Token em base64 urlsafe.
    """
    return secrets.token_urlsafe(nbytes)


def constant_time_equals(a: str | bytes, b: str | bytes) -> bool:
    """Compara dois valores em tempo constante (`hmac.compare_digest`).

    Textos são codificados em UTF-8 antes da comparação, então `str` e `bytes` podem ser
    misturados e textos com acentos são aceitos.

    Args:
        a: primeiro valor.
        b: segundo valor.

    Returns:
        True se forem iguais.
    """
    left = a.encode("utf-8") if isinstance(a, str) else a
    right = b.encode("utf-8") if isinstance(b, str) else b
    return hmac.compare_digest(left, right)


def _dpapi_modules() -> tuple[ModuleType, ModuleType]:
    """Importa `win32crypt` e `pywintypes` sob demanda (exclusivos de Windows)."""
    if sys.platform != "win32":
        raise CryptoError("DPAPI disponível apenas no Windows")
    try:
        import pywintypes
        import win32crypt
    except ImportError as exc:
        raise CryptoError(
            "Dependência 'pywin32' não instalada; instale com: pip install pywin32"
        ) from exc
    return win32crypt, pywintypes


def _dpapi_error(action: str, exc: BaseException) -> CryptoError:
    """Mensagem de falha da DPAPI, com o texto do Windows quando disponível."""
    reason = getattr(exc, "strerror", None) or str(exc)
    return CryptoError(f"Falha ao {action} com DPAPI: {reason}")


def dpapi_protect(
    data: bytes, *, entropy: bytes | None = None, scope: Literal["user", "machine"] = "user"
) -> bytes:
    """Protege dados com a DPAPI do Windows (`win32crypt.CryptProtectData`).

    Com `scope="user"`, só o mesmo usuário (na mesma máquina) consegue desproteger; com
    `"machine"` (flag `CRYPTPROTECT_LOCAL_MACHINE`), qualquer usuário da máquina. A chamada
    nunca abre interface (`CRYPTPROTECT_UI_FORBIDDEN`), adequada a robôs agendados.

    Args:
        data: conteúdo a proteger.
        entropy: entropia adicional, exigida também em `dpapi_unprotect`.
        scope: `"user"` ou `"machine"`.

    Returns:
        Blob protegido.

    Raises:
        CryptoError: fora do Windows (`'DPAPI disponível apenas no Windows'`), escopo inválido
            ou falha da DPAPI.
    """
    if scope not in ("user", "machine"):
        raise CryptoError(f"Escopo DPAPI inválido: '{scope}' (use 'user' ou 'machine')")
    win32crypt, pywintypes = _dpapi_modules()
    flags = _CRYPTPROTECT_UI_FORBIDDEN
    if scope == "machine":
        flags |= _CRYPTPROTECT_LOCAL_MACHINE
    try:
        protected: bytes = win32crypt.CryptProtectData(
            data, _DPAPI_DESCRIPTION, entropy, None, None, flags
        )
    except pywintypes.error as exc:
        raise _dpapi_error("proteger dados", exc) from exc
    return protected


def dpapi_unprotect(data: bytes, *, entropy: bytes | None = None) -> bytes:
    """Desprotege dados gerados por `dpapi_protect` (`win32crypt.CryptUnprotectData`).

    Args:
        data: blob protegido.
        entropy: a mesma entropia usada na proteção.

    Returns:
        Conteúdo original.

    Raises:
        CryptoError: fora do Windows, blob inválido, entropia diferente, outro usuário ou outra
            máquina.
    """
    win32crypt, pywintypes = _dpapi_modules()
    try:
        _, plain = win32crypt.CryptUnprotectData(
            data, entropy, None, None, _CRYPTPROTECT_UI_FORBIDDEN
        )
    except pywintypes.error as exc:
        raise _dpapi_error("desproteger dados", exc) from exc
    return bytes(plain)
