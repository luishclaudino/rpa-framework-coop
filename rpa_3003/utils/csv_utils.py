"""Leitura e escrita de CSV no padrão brasileiro (RF-037, P-17).

Os padrões são delimitador `;` e encoding `utf-8-sig` (BOM), o formato que o Excel em pt-BR
abre direto. A escrita de arquivo inteiro é atômica (`filesystem_utils.atomic_write_text`);
`append_csv` acrescenta linhas e escreve o cabeçalho só quando o arquivo é novo ou vazio.
"""

from __future__ import annotations

import codecs
import csv
import io
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from rpa_3003.core.config import StrPath
from rpa_3003.core.exceptions import CsvError, FileOperationError
from rpa_3003.core.logger import get_logger
from rpa_3003.utils import filesystem_utils

__all__ = [
    "DEFAULT_DELIMITER",
    "DEFAULT_ENCODING",
    "append_csv",
    "detect_delimiter",
    "iter_csv",
    "read_csv",
    "read_csv_rows",
    "write_csv",
    "write_csv_rows",
]

DEFAULT_DELIMITER: Final[str] = ";"
DEFAULT_ENCODING: Final[str] = "utf-8-sig"

_SNIFF_BYTES: Final[int] = 8 * 1024
_UTF16_BOMS: Final[tuple[bytes, ...]] = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)

log = get_logger()


def _read_error(source: Path, exc: Exception, encoding: str) -> CsvError:
    """Converte erros de leitura em CsvError (o chamador encadeia com `from exc`)."""
    if isinstance(exc, FileNotFoundError):
        return CsvError(f"Arquivo não encontrado: '{source}'")
    if isinstance(exc, UnicodeDecodeError):
        return CsvError(
            f"Falha ao decodificar '{source}' como {encoding} (byte {exc.start}); "
            "informe o encoding correto (ex.: encoding='cp1252')"
        )
    if isinstance(exc, LookupError):
        return CsvError(f"Encoding desconhecido: '{encoding}'")
    if isinstance(exc, csv.Error):
        return CsvError(f"CSV malformado em '{source}': {exc}")
    reason = exc.strerror if isinstance(exc, OSError) else None
    return CsvError(f"Falha ao ler '{source}': {reason or exc}")


def _iter_dicts(
    path: StrPath, delimiter: str, encoding: str, *, strip_values: bool
) -> Iterator[dict[str, str]]:
    """Gerador comum a read_csv e iter_csv (cabeçalho com strip, linhas vazias ignoradas)."""
    source = Path(path)
    try:
        with source.open(encoding=encoding, newline="") as handle:
            reader = csv.reader(handle, delimiter=delimiter)
            header = next(reader, None)
            if header is None:
                return
            fields = [name.strip() for name in header]
            duplicated = sorted({name for name in fields if fields.count(name) > 1})
            if duplicated:
                raise CsvError(
                    f"Cabeçalho duplicado em '{source}': {', '.join(duplicated)}",
                    context={"colunas": duplicated},
                )
            for row in reader:
                if not any(value.strip() for value in row):
                    continue
                if len(row) > len(fields):
                    raise CsvError(
                        f"Linha {reader.line_num} de '{source}' tem mais colunas que o cabeçalho",
                        context={"esperado": len(fields), "encontrado": len(row)},
                    )
                values = [value.strip() for value in row] if strip_values else row
                values += [""] * (len(fields) - len(values))
                yield dict(zip(fields, values, strict=True))
    except (OSError, UnicodeDecodeError, LookupError, csv.Error) as exc:
        raise _read_error(source, exc, encoding) from exc


def _render(write: Callable[[io.StringIO, str], None], delimiter: str) -> str:
    """Executa `write(buffer, delimiter)` sobre um StringIO e devolve o texto gerado."""
    buffer = io.StringIO(newline="")
    write(buffer, delimiter)
    return buffer.getvalue()


def _save(path: StrPath, text: str, encoding: str, operation: str) -> Path:
    """Grava o CSV inteiro de forma atômica, sem alterar os fins de linha `\\r\\n` do csv.

    Sem conteúdo, o arquivo fica vazio (sem o BOM que `utf-8-sig` gravaria sozinho).
    """
    try:
        if text:
            target = filesystem_utils.atomic_write_text(path, text, encoding=encoding, newline=None)
        else:
            target = filesystem_utils.atomic_write_bytes(path, b"")
    except FileOperationError as exc:
        raise CsvError(exc.message, context=exc.context) from exc
    log.debug("{}: {}", operation, target)
    return target


def _clean(value: Any) -> Any:  # noqa: ANN401 - valor de célula arbitrário
    """None vira string vazia; demais valores seguem para o csv."""
    return "" if value is None else value


def detect_delimiter(
    path: StrPath, candidates: str = ";,\t|", *, encoding: str | None = None
) -> str:
    """Detecta o delimitador de um CSV.

    Usa `csv.Sniffer` sobre os primeiros 8 KiB; se falhar, escolhe o candidato mais frequente
    na primeira linha; sem nenhum, devolve `DEFAULT_DELIMITER`.

    Args:
        path: arquivo CSV.
        candidates: delimitadores aceitos.
        encoding: encoding do arquivo; None usa `utf-16` com BOM UTF-16 e `utf-8-sig` nos
            demais casos (bytes inválidos são ignorados, o que basta para achar o delimitador).

    Returns:
        Delimitador detectado.

    Raises:
        CsvError: arquivo inexistente ou ilegível.
    """
    source = Path(path)
    try:
        with source.open("rb") as handle:
            raw = handle.read(_SNIFF_BYTES)
    except OSError as exc:
        raise _read_error(source, exc, encoding or DEFAULT_ENCODING) from exc
    chosen = encoding or ("utf-16" if raw.startswith(_UTF16_BOMS) else DEFAULT_ENCODING)
    try:
        sample = raw.decode(chosen, errors="replace")
    except LookupError as exc:
        raise _read_error(source, exc, chosen) from exc
    try:
        return csv.Sniffer().sniff(sample, delimiters=candidates).delimiter
    except csv.Error:
        first_line = sample.splitlines()[0] if sample else ""
        counts = {candidate: first_line.count(candidate) for candidate in candidates}
        best = max(counts, key=lambda candidate: counts[candidate], default=DEFAULT_DELIMITER)
        return best if counts.get(best, 0) > 0 else DEFAULT_DELIMITER


def read_csv(
    path: StrPath,
    *,
    delimiter: str = DEFAULT_DELIMITER,
    encoding: str = DEFAULT_ENCODING,
    strip_values: bool = True,
) -> list[dict[str, str]]:
    """Lê um CSV como lista de dicionários (cabeçalho na primeira linha).

    Cabeçalhos passam por `strip`; linhas totalmente vazias são ignoradas; colunas que faltam
    no fim de uma linha viram `""`.

    Args:
        path: arquivo CSV.
        delimiter: delimitador de campos.
        encoding: encoding do arquivo (`utf-8-sig` aceita arquivos com e sem BOM).
        strip_values: remove espaços nas pontas de cada valor.

    Returns:
        Uma linha por dicionário, com os valores como `str`.

    Raises:
        CsvError: arquivo inexistente, cabeçalho duplicado, linha com colunas a mais, encoding
            incorreto ou CSV malformado.
    """
    return list(_iter_dicts(path, delimiter, encoding, strip_values=strip_values))


def iter_csv(
    path: StrPath, *, delimiter: str = DEFAULT_DELIMITER, encoding: str = DEFAULT_ENCODING
) -> Iterator[dict[str, str]]:
    """Itera um CSV linha a linha, sem carregar o arquivo inteiro (mesmas regras de `read_csv`).

    Args:
        path: arquivo CSV.
        delimiter: delimitador de campos.
        encoding: encoding do arquivo.

    Yields:
        Um dicionário por linha, com os valores sem espaços nas pontas.

    Raises:
        CsvError: mesmas condições de `read_csv`, lançadas durante a iteração.
    """
    return _iter_dicts(path, delimiter, encoding, strip_values=True)


def read_csv_rows(
    path: StrPath, *, delimiter: str = DEFAULT_DELIMITER, encoding: str = DEFAULT_ENCODING
) -> list[list[str]]:
    """Lê um CSV como lista de linhas (inclui o cabeçalho; linhas em branco são ignoradas).

    Args:
        path: arquivo CSV.
        delimiter: delimitador de campos.
        encoding: encoding do arquivo.

    Returns:
        Uma lista de valores por linha, sem alteração.

    Raises:
        CsvError: arquivo inexistente, encoding incorreto ou CSV malformado.
    """
    source = Path(path)
    try:
        with source.open(encoding=encoding, newline="") as handle:
            return [row for row in csv.reader(handle, delimiter=delimiter) if row]
    except (OSError, UnicodeDecodeError, LookupError, csv.Error) as exc:
        raise _read_error(source, exc, encoding) from exc


def write_csv(
    path: StrPath,
    rows: Iterable[Mapping[str, Any]],
    *,
    fieldnames: Sequence[str] | None = None,
    delimiter: str = DEFAULT_DELIMITER,
    encoding: str = DEFAULT_ENCODING,
) -> Path:
    """Grava dicionários como CSV, com cabeçalho (escrita atômica).

    Args:
        path: arquivo de destino (o diretório-pai é criado se preciso).
        rows: linhas a gravar.
        fieldnames: colunas, em ordem; None usa as chaves da primeira linha, na ordem de
            inserção. Chaves ausentes numa linha viram `""`; `None` também vira `""`.
        delimiter: delimitador de campos.
        encoding: encoding do arquivo (`utf-8-sig` grava o BOM).

    Returns:
        Caminho absoluto do arquivo gravado.

    Raises:
        CsvError: linha com chave fora de `fieldnames` (ou da primeira linha) ou falha de
            escrita.
    """
    iterator = iter(rows)
    first = next(iterator, None)
    columns = list(fieldnames) if fieldnames is not None else list(first or {})

    def write(buffer: io.StringIO, sep: str) -> None:
        if not columns:
            return
        writer = csv.DictWriter(
            buffer, fieldnames=columns, delimiter=sep, restval="", quoting=csv.QUOTE_MINIMAL
        )
        writer.writeheader()
        for number, row in enumerate([] if first is None else [first, *iterator], start=1):
            extra = [key for key in row if key not in columns]
            if extra:
                raise CsvError(
                    f"Linha {number} tem chaves fora do cabeçalho: {', '.join(map(str, extra))}",
                    context={"colunas": columns},
                )
            writer.writerow({key: _clean(value) for key, value in row.items()})

    return _save(path, _render(write, delimiter), encoding, "write_csv")


def append_csv(
    path: StrPath,
    rows: Iterable[Mapping[str, Any]],
    *,
    fieldnames: Sequence[str],
    delimiter: str = DEFAULT_DELIMITER,
    encoding: str = DEFAULT_ENCODING,
) -> Path:
    """Acrescenta linhas a um CSV.

    O cabeçalho (e, com `utf-8-sig`, o BOM) é escrito apenas se o arquivo não existir ou
    estiver vazio.

    Args:
        path: arquivo CSV (o diretório-pai é criado se preciso).
        rows: linhas a acrescentar.
        fieldnames: colunas, na ordem do arquivo.
        delimiter: delimitador de campos.
        encoding: encoding do arquivo.

    Returns:
        Caminho absoluto do arquivo.

    Raises:
        CsvError: linha com chave fora de `fieldnames` ou falha de escrita.
    """
    columns = list(fieldnames)
    try:
        target = filesystem_utils.ensure_dir(Path(path).parent) / Path(path).name
    except FileOperationError as exc:
        raise CsvError(exc.message, context=exc.context) from exc
    pending: list[dict[str, Any]] = []
    for number, row in enumerate(rows, start=1):
        extra = [key for key in row if key not in columns]
        if extra:
            raise CsvError(
                f"Linha {number} tem chaves fora do cabeçalho: {', '.join(map(str, extra))}",
                context={"colunas": columns},
            )
        pending.append({key: _clean(value) for key, value in row.items()})
    try:
        is_new = not target.exists() or target.stat().st_size == 0
        with target.open("a", encoding=encoding, newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns, delimiter=delimiter, restval="")
            if is_new:
                writer.writeheader()
            writer.writerows(pending)
    except LookupError as exc:
        raise CsvError(f"Encoding desconhecido: '{encoding}'") from exc
    except (OSError, UnicodeEncodeError, csv.Error) as exc:
        raise CsvError(f"Falha ao gravar '{target}': {exc}") from exc
    log.debug("append_csv: {}", target)
    return target


def write_csv_rows(
    path: StrPath,
    rows: Iterable[Sequence[Any]],
    *,
    delimiter: str = DEFAULT_DELIMITER,
    encoding: str = DEFAULT_ENCODING,
) -> Path:
    """Grava listas de valores como CSV, sem cabeçalho implícito (escrita atômica).

    Args:
        path: arquivo de destino (o diretório-pai é criado se preciso).
        rows: linhas a gravar; `None` vira `""`.
        delimiter: delimitador de campos.
        encoding: encoding do arquivo.

    Returns:
        Caminho absoluto do arquivo gravado.

    Raises:
        CsvError: falha de escrita.
    """

    def write(buffer: io.StringIO, sep: str) -> None:
        writer = csv.writer(buffer, delimiter=sep, quoting=csv.QUOTE_MINIMAL)
        writer.writerows([_clean(value) for value in row] for row in rows)

    return _save(path, _render(write, delimiter), encoding, "write_csv_rows")
