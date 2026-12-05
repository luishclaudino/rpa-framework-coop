"""Leitura e escrita de arquivos texto com tratamento de encoding (RF-035).

A leitura detecta o BOM e, sem ele, tenta a cadeia `FALLBACK_ENCODINGS` (`utf-8`, `utf-8-sig`,
`cp1252`, `latin-1`), o que cobre os arquivos gerados por sistemas legados no Windows. A
escrita é atômica por padrão (`filesystem_utils.atomic_write_text`) e usa `\\n` como fim de
linha.
"""

from __future__ import annotations

import codecs
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Final

from rpa_3003.core.config import StrPath
from rpa_3003.core.exceptions import FileOperationError, TextFileError
from rpa_3003.core.logger import get_logger
from rpa_3003.utils import filesystem_utils

__all__ = [
    "FALLBACK_ENCODINGS",
    "append_text",
    "detect_encoding",
    "read_lines",
    "read_text",
    "replace_in_file",
    "write_lines",
    "write_text",
]

FALLBACK_ENCODINGS: Final[tuple[str, ...]] = ("utf-8", "utf-8-sig", "cp1252", "latin-1")

_UTF16_BOMS: Final[tuple[bytes, ...]] = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)

log = get_logger()


def _read_bytes(path: StrPath) -> tuple[Path, bytes]:
    """Lê o conteúdo bruto de um arquivo texto."""
    source = Path(path)
    try:
        return source, source.read_bytes()
    except FileNotFoundError as exc:
        raise TextFileError(f"Arquivo não encontrado: '{source}'") from exc
    except OSError as exc:
        raise TextFileError(f"Falha ao ler '{source}': {exc.strerror or exc}") from exc


def _encoding_for(source: Path, data: bytes, candidates: Sequence[str]) -> str:
    """Encoding pelo BOM ou pelo primeiro candidato que decodifica `data` inteiro."""
    if data.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if data.startswith(_UTF16_BOMS):
        return "utf-16"
    for candidate in candidates:
        try:
            data.decode(candidate)
        except UnicodeDecodeError:
            continue
        except LookupError as exc:
            raise TextFileError(f"Encoding desconhecido: '{candidate}'") from exc
        return candidate
    raise TextFileError(
        f"Nenhum encoding candidato decodifica '{source}'",
        context={"candidatos": list(candidates)},
    )


def _decode(path: StrPath, encoding: str | None) -> tuple[Path, str, str]:
    """Conteúdo decodificado sem tradução de fins de linha, com o encoding usado."""
    source, data = _read_bytes(path)
    chosen = encoding or _encoding_for(source, data, FALLBACK_ENCODINGS)
    try:
        return source, data.decode(chosen), chosen
    except LookupError as exc:
        raise TextFileError(f"Encoding desconhecido: '{chosen}'") from exc
    except UnicodeDecodeError as exc:
        raise TextFileError(
            f"Falha ao decodificar '{source}' como {chosen} (byte {exc.start}); "
            "informe o encoding correto ou use encoding=None para detecção automática"
        ) from exc


def _normalize_newlines(text: str) -> str:
    """Converte `\\r\\n` e `\\r` em `\\n` (mesmo efeito do modo texto universal do Python)."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _output_path(path: StrPath) -> Path:
    """Caminho absoluto de um arquivo de saída, com o diretório-pai já criado."""
    target = Path(path)
    try:
        return filesystem_utils.ensure_dir(target.parent) / target.name
    except FileOperationError as exc:
        raise TextFileError(exc.message, context=exc.context) from exc


def _write(path: StrPath, content: str, encoding: str, *, atomic: bool, operation: str) -> Path:
    """Escrita compartilhada por write_text e write_lines."""
    if atomic:
        try:
            return filesystem_utils.atomic_write_text(path, content, encoding=encoding)
        except FileOperationError as exc:
            raise TextFileError(exc.message, context=exc.context) from exc
    try:
        data = _normalize_newlines(content).encode(encoding)
    except LookupError as exc:
        raise TextFileError(f"Encoding desconhecido: '{encoding}'") from exc
    except UnicodeEncodeError as exc:
        raise TextFileError(
            f"Texto com caractere não representável em {encoding} (posição {exc.start})"
        ) from exc
    target = _output_path(path)
    try:
        target.write_bytes(data)
    except OSError as exc:
        raise TextFileError(f"Falha ao gravar '{target}': {exc.strerror or exc}") from exc
    log.debug("{}: {}", operation, target)
    return target


def detect_encoding(path: StrPath, candidates: Sequence[str] = FALLBACK_ENCODINGS) -> str:
    """Detecta o encoding de um arquivo texto.

    BOM UTF-8 → `'utf-8-sig'`; BOM UTF-16 LE/BE → `'utf-16'`; senão, o primeiro candidato que
    decodifica o arquivo inteiro sem erro (`'latin-1'` sempre decodifica).

    Args:
        path: arquivo texto.
        candidates: encodings tentados, em ordem.

    Returns:
        Nome do encoding.

    Raises:
        TextFileError: arquivo inexistente ou nenhum candidato decodifica o conteúdo.
    """
    source, data = _read_bytes(path)
    return _encoding_for(source, data, candidates)


def read_text(path: StrPath, encoding: str | None = None) -> str:
    """Lê um arquivo texto inteiro, com fins de linha normalizados para `\\n`.

    Args:
        path: arquivo texto.
        encoding: encoding do arquivo; None usa `detect_encoding`.

    Returns:
        Conteúdo do arquivo.

    Raises:
        TextFileError: arquivo inexistente, encoding desconhecido ou conteúdo inválido para o
            encoding informado.
    """
    _, text, _ = _decode(path, encoding)
    return _normalize_newlines(text)


def read_lines(
    path: StrPath, encoding: str | None = None, *, strip: bool = True, skip_empty: bool = False
) -> list[str]:
    """Lê as linhas de um arquivo texto (sem o caractere de fim de linha).

    Args:
        path: arquivo texto.
        encoding: encoding do arquivo; None usa `detect_encoding`.
        strip: remove espaços nas pontas de cada linha.
        skip_empty: descarta linhas vazias (depois do `strip`, quando ativo).

    Returns:
        Linhas do arquivo.

    Raises:
        TextFileError: mesmas condições de `read_text`.
    """
    text = read_text(path, encoding)
    lines = text.split("\n")
    if text.endswith("\n"):
        lines.pop()
    if strip:
        lines = [line.strip() for line in lines]
    if skip_empty:
        lines = [line for line in lines if line]
    return lines


def write_text(
    path: StrPath, content: str, *, encoding: str = "utf-8", atomic: bool = True
) -> Path:
    """Grava um arquivo texto (fins de linha normalizados para `\\n`).

    Args:
        path: arquivo de destino (o diretório-pai é criado se preciso).
        content: conteúdo.
        encoding: encoding do arquivo.
        atomic: grava via arquivo temporário + `os.replace` (padrão).

    Returns:
        Caminho absoluto do arquivo gravado.

    Raises:
        TextFileError: encoding desconhecido, caractere não representável ou falha de escrita.
    """
    return _write(path, content, encoding, atomic=atomic, operation="write_text")


def write_lines(
    path: StrPath, lines: Iterable[str], *, encoding: str = "utf-8", atomic: bool = True
) -> Path:
    """Grava linhas unidas por `\\n`, terminando com `\\n` (sem linhas, o arquivo fica vazio).

    Args:
        path: arquivo de destino.
        lines: linhas, sem o fim de linha.
        encoding: encoding do arquivo.
        atomic: grava via arquivo temporário + `os.replace` (padrão).

    Returns:
        Caminho absoluto do arquivo gravado.

    Raises:
        TextFileError: mesmas condições de `write_text`.
    """
    joined = "\n".join(lines)
    content = f"{joined}\n" if joined else ""
    return _write(path, content, encoding, atomic=atomic, operation="write_lines")


def append_text(path: StrPath, content: str, *, encoding: str = "utf-8") -> Path:
    """Acrescenta texto ao fim do arquivo (criado se não existir).

    Args:
        path: arquivo de destino.
        content: texto a acrescentar (fins de linha normalizados para `\\n`).
        encoding: encoding do arquivo.

    Returns:
        Caminho absoluto do arquivo.

    Raises:
        TextFileError: encoding desconhecido, caractere não representável ou falha de escrita.
    """
    target = _output_path(path)
    try:
        with target.open("a", encoding=encoding, newline="") as handle:
            handle.write(_normalize_newlines(content))
    except LookupError as exc:
        raise TextFileError(f"Encoding desconhecido: '{encoding}'") from exc
    except UnicodeEncodeError as exc:
        raise TextFileError(
            f"Texto com caractere não representável em {encoding} (posição {exc.start})"
        ) from exc
    except OSError as exc:
        raise TextFileError(f"Falha ao gravar '{target}': {exc.strerror or exc}") from exc
    log.debug("append_text: {}", target)
    return target


def replace_in_file(
    path: StrPath, old: str, new: str, *, count: int = -1, encoding: str | None = None
) -> int:
    """Substitui `old` por `new` e regrava o arquivo de forma atômica.

    O encoding detectado (ou informado) e os fins de linha originais são preservados. Sem
    ocorrências, o arquivo não é regravado.

    Args:
        path: arquivo texto.
        old: texto procurado (não pode ser vazio).
        new: texto substituto.
        count: máximo de substituições; negativo substitui todas.
        encoding: encoding do arquivo; None usa `detect_encoding`.

    Returns:
        Número de substituições feitas.

    Raises:
        TextFileError: `old` vazio, mesmas condições de `read_text` ou falha de escrita.
    """
    if not old:
        raise TextFileError("O texto a substituir não pode ser vazio")
    source, text, chosen = _decode(path, encoding)
    found = text.count(old)
    replaced = found if count < 0 else min(found, count)
    if replaced == 0:
        return 0
    updated = text.replace(old, new, count)
    try:
        written = filesystem_utils.atomic_write_text(source, updated, encoding=chosen, newline=None)
    except FileOperationError as exc:
        raise TextFileError(exc.message, context=exc.context) from exc
    log.debug("replace_in_file: {} ({} substituições)", written, replaced)
    return replaced
