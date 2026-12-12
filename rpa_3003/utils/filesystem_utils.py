"""Operações de arquivos e diretórios robustas para Windows (RF-034).

Cópia, movimentação e remoção (inclusive de itens somente leitura), escrita atômica, espera por
arquivo estável (downloads), detecção de bloqueio, hash, nomes seguros para o Windows e
diretório temporário. Caminhos com mais de 260 caracteres funcionam quando o Windows tem
`LongPathsEnabled=1`; sem o recurso, a falha traz a instrução para habilitá-lo (RNF-008).

Os caminhos devolvidos são absolutos e normalizados com `os.path.abspath`, que não segue links
simbólicos nem troca unidades de rede mapeadas pelo caminho UNC (como faz `Path.resolve`).
"""

from __future__ import annotations

import errno
import fnmatch
import hashlib
import os
import secrets
import shutil
import stat
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

from rpa_3003.core.config import StrPath
from rpa_3003.core.exceptions import FileOperationError
from rpa_3003.core.logger import get_logger

__all__ = [
    "TEMP_DOWNLOAD_SUFFIXES",
    "WINDOWS_RESERVED_NAMES",
    "atomic_write_bytes",
    "atomic_write_text",
    "clean_dir",
    "copy_dir",
    "copy_file",
    "delete_dir",
    "delete_file",
    "ensure_dir",
    "file_hash",
    "get_latest_file",
    "get_size",
    "is_file_locked",
    "list_files",
    "move_file",
    "safe_filename",
    "temp_dir",
    "unique_path",
    "wait_for_file",
]

WINDOWS_RESERVED_NAMES: Final[frozenset[str]] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
TEMP_DOWNLOAD_SUFFIXES: Final[tuple[str, ...]] = (".crdownload", ".tmp", ".partial", ".part")

_ATOMIC_RETRIES: Final[int] = 3
_ATOMIC_RETRY_DELAY_S: Final[float] = 0.2
_SECONDS_PER_DAY: Final[float] = 86_400.0
# Sem caminhos longos, CreateDirectoryW aceita até MAX_PATH (260) - 12 caracteres.
_SHORT_PATH_LIMIT: Final[int] = 248
_LONG_PATHS_KEY: Final[str] = r"SYSTEM\CurrentControlSet\Control\FileSystem"
_LONG_PATHS_HINT: Final[str] = (
    "Caminho com mais de 260 caracteres e caminhos longos desativados no Windows: habilite "
    r"HKLM\SYSTEM\CurrentControlSet\Control\FileSystem\LongPathsEnabled = 1 e reinicie a sessão"
)
_INVALID_FILENAME_CHARS: Final[frozenset[str]] = frozenset('<>:"/\\|?*')
_FIRST_PRINTABLE: Final[int] = 0x20  # abaixo disso: caracteres de controle
_DEFAULT_FILENAME: Final[str] = "arquivo"
_GITKEEP: Final[str] = ".gitkeep"

log = get_logger()


# --- Auxiliares internos ----------------------------------------------------------------


def _absolute(path: StrPath) -> Path:
    """Caminho absoluto normalizado, sem seguir links nem converter unidades mapeadas."""
    return Path(os.path.abspath(path))  # noqa: PTH100 - ver docstring do módulo


def _long_paths_enabled() -> bool:
    """Indica se o Windows aceita caminhos longos (`LongPathsEnabled=1`); fora dele, True."""
    if sys.platform != "win32":
        return True
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _LONG_PATHS_KEY) as key:
            value, _ = winreg.QueryValueEx(key, "LongPathsEnabled")
    except OSError:
        return False
    return bool(value == 1)


def _with_long_path_hint(message: str, *paths: Path) -> str:
    """Acrescenta a instrução de RNF-008 quando um caminho é longo e o recurso está desligado."""
    if any(len(str(path)) >= _SHORT_PATH_LIMIT for path in paths) and not _long_paths_enabled():
        return f"{message}. {_LONG_PATHS_HINT}"
    return message


def _fail(message: str, exc: OSError, *paths: Path) -> FileOperationError:
    """Monta a FileOperationError de um OSError (o chamador encadeia com `from exc`)."""
    reason = exc.strerror or str(exc) or type(exc).__name__
    return FileOperationError(_with_long_path_hint(f"{message}: {reason}", *paths))


def _not_found(kind: str, path: Path) -> FileOperationError:
    """Erro de item inexistente (com a instrução de caminhos longos quando aplicável)."""
    return FileOperationError(_with_long_path_hint(f"{kind} não encontrado: '{path}'", path))


def _existing_file(path: StrPath) -> Path:
    """Caminho absoluto de um arquivo existente; senão FileOperationError."""
    target = _absolute(path)
    if not target.exists():
        raise _not_found("Arquivo", target)
    if not target.is_file():
        raise FileOperationError(f"O caminho não é um arquivo: '{target}'")
    return target


def _existing_dir(path: StrPath) -> Path:
    """Caminho absoluto de um diretório existente; senão FileOperationError."""
    target = _absolute(path)
    if not target.exists():
        raise _not_found("Diretório", target)
    if not target.is_dir():
        raise FileOperationError(f"O caminho não é um diretório: '{target}'")
    return target


def _ensure_parent(target: Path) -> None:
    """Cria o diretório-pai de um arquivo de saída."""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise _fail(f"Falha ao criar o diretório '{target.parent}'", exc, target.parent) from exc


def _make_writable(path: Path) -> None:
    """Remove o atributo somente leitura (no Windows, `os.chmod` só altera esse atributo)."""
    if path.is_symlink():
        return
    mode = path.stat().st_mode
    if not mode & stat.S_IWRITE:
        os.chmod(path, mode | stat.S_IWRITE)  # noqa: PTH101 - mesmo padrão do handler de rmtree


def _rmtree_onexc(function: Callable[[str], object], path: str, exc: BaseException) -> None:
    """Handler `onexc` de `shutil.rmtree`: remove o somente leitura e repete a operação."""
    if isinstance(exc, FileNotFoundError):
        return
    if not isinstance(exc, PermissionError):
        raise exc
    os.chmod(path, os.stat(path).st_mode | stat.S_IWRITE)  # noqa: PTH101, PTH116 - recebe str
    function(path)


def _target_for(source: Path, dst: StrPath) -> Path:
    """Destino de cópia/movimentação: `dst` diretório existente mantém o nome da origem."""
    target = _absolute(dst)
    return target / source.name if target.is_dir() else target


def _check_destination(source: Path, target: Path, *, overwrite: bool) -> None:
    """Valida o destino de copy_file/move_file e o prepara para sobrescrita."""
    if not target.exists():
        return
    if source.samefile(target):
        raise FileOperationError(f"Origem e destino são o mesmo arquivo: '{source}'")
    if not overwrite:
        raise FileOperationError(
            f"Destino já existe: '{target}' (use overwrite=True para substituir)"
        )
    if target.is_dir():
        raise FileOperationError(f"O destino é um diretório: '{target}'")
    try:
        _make_writable(target)
    except OSError as exc:
        raise _fail(f"Falha ao preparar a sobrescrita de '{target}'", exc, target) from exc


def _replace(source: Path, target: Path) -> None:
    """`os.replace` com até _ATOMIC_RETRIES tentativas em PermissionError (Windows)."""
    for attempt in range(1, _ATOMIC_RETRIES + 1):
        try:
            os.replace(source, target)  # noqa: PTH105 - troca atômica (convenção do framework)
        except PermissionError:
            if attempt >= _ATOMIC_RETRIES:
                raise
            time.sleep(_ATOMIC_RETRY_DELAY_S)
        else:
            return


def _discard(path: Path) -> None:
    """Remove um arquivo temporário, ignorando falhas."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        log.warning("Não foi possível remover o arquivo temporário {}", path)


def _move_over(source: Path, target: Path) -> None:
    """Move `source` sobre um `target` existente, que só é substituído se a operação der certo.

    No mesmo volume, é uma troca atômica. Entre volumes, a cópia é feita ao lado de `target` e
    só então trocada; a origem é removida por último.
    """
    try:
        _replace(source, target)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    if is_file_locked(source):  # a origem não poderia ser removida depois da troca
        raise PermissionError(errno.EACCES, "Arquivo em uso por outro processo", str(source))
    temporary = target.with_name(f"{target.name}.{secrets.token_hex(4)}.tmp")
    try:
        shutil.copy2(source, temporary)
        _replace(temporary, target)
    except BaseException:
        _discard(temporary)
        raise
    source.unlink()


def _atomic_write(path: StrPath, data: bytes, operation: str) -> Path:
    """Escrita atômica compartilhada por atomic_write_bytes e atomic_write_text."""
    target = _absolute(path)
    _ensure_parent(target)
    temporary = target.with_name(f"{target.name}.{secrets.token_hex(4)}.tmp")
    try:
        with temporary.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _replace(temporary, target)
    except BaseException as exc:
        _discard(temporary)
        if isinstance(exc, OSError):
            raise _fail(f"Falha ao gravar '{target}'", exc, target) from exc
        raise
    log.debug("{}: {}", operation, target)
    return target


# --- API pública ------------------------------------------------------------------------


def ensure_dir(path: StrPath) -> Path:
    """Cria o diretório e os pais, se ainda não existirem (`mkdir(parents=True, exist_ok=True)`).

    Args:
        path: diretório desejado.

    Returns:
        Caminho absoluto do diretório.

    Raises:
        FileOperationError: o caminho existe como arquivo ou o sistema recusou a criação.
    """
    directory = _absolute(path)
    if directory.is_dir():
        return directory
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except FileExistsError as exc:
        raise FileOperationError(f"O caminho existe e não é um diretório: '{directory}'") from exc
    except OSError as exc:
        raise _fail(f"Falha ao criar o diretório '{directory}'", exc, directory) from exc
    log.debug("ensure_dir: {}", directory)
    return directory


def list_files(
    directory: StrPath,
    pattern: str = "*",
    *,
    recursive: bool = False,
    include_dirs: bool = False,
) -> list[Path]:
    """Lista os itens de `directory` que casam com `pattern` (`glob`/`rglob`), ordenados.

    Args:
        directory: diretório a listar.
        pattern: padrão glob (ex.: `"*.csv"`).
        recursive: percorre também os subdiretórios (`rglob`).
        include_dirs: inclui diretórios no resultado (por padrão, só arquivos).

    Returns:
        Caminhos absolutos ordenados por nome.

    Raises:
        FileOperationError: diretório inexistente, padrão inválido ou falha de leitura.
    """
    base = _existing_dir(directory)
    try:
        found = base.rglob(pattern) if recursive else base.glob(pattern)
        items = [item for item in found if include_dirs or item.is_file()]
    except ValueError as exc:
        raise FileOperationError(f"Padrão de busca inválido: '{pattern}'") from exc
    except OSError as exc:
        raise _fail(f"Falha ao listar '{base}'", exc, base) from exc
    return sorted(items)


def get_latest_file(directory: StrPath, pattern: str = "*") -> Path | None:
    """Arquivo de `directory` com o maior `st_mtime` entre os que casam com `pattern`.

    Args:
        directory: diretório a consultar.
        pattern: padrão glob.

    Returns:
        Caminho absoluto do arquivo mais recente, ou None se nenhum casar.

    Raises:
        FileOperationError: diretório inexistente.
    """
    latest: tuple[float, Path] | None = None
    for candidate in list_files(directory, pattern):
        try:
            modified = candidate.stat().st_mtime
        except OSError:
            continue  # removido entre a listagem e o stat
        if latest is None or modified > latest[0]:
            latest = (modified, candidate)
    return None if latest is None else latest[1]


def copy_file(src: StrPath, dst: StrPath, *, overwrite: bool = False) -> Path:
    """Copia um arquivo com metadados (`shutil.copy2`).

    Args:
        src: arquivo de origem.
        dst: arquivo de destino ou diretório existente (mantém o nome da origem).
        overwrite: substitui o destino existente (inclusive somente leitura).

    Returns:
        Caminho absoluto do arquivo copiado.

    Raises:
        FileOperationError: origem inexistente, destino existente sem `overwrite` ou falha de
            cópia.
    """
    source = _existing_file(src)
    target = _target_for(source, dst)
    _check_destination(source, target, overwrite=overwrite)
    _ensure_parent(target)
    try:
        shutil.copy2(source, target)
    except OSError as exc:
        raise _fail(f"Falha ao copiar '{source}' para '{target}'", exc, source, target) from exc
    log.debug("copy_file: {}", target)
    return target


def move_file(src: StrPath, dst: StrPath, *, overwrite: bool = False) -> Path:
    """Move um arquivo (`shutil.move`), com as mesmas regras de `copy_file`.

    Com `overwrite=True`, o destino existente só é substituído se a movimentação der certo: em
    caso de falha (ex.: origem aberta por outro programa), o conteúdo anterior é mantido.

    Args:
        src: arquivo de origem.
        dst: arquivo de destino ou diretório existente (mantém o nome da origem).
        overwrite: substitui o destino existente (inclusive somente leitura).

    Returns:
        Caminho absoluto do arquivo no destino.

    Raises:
        FileOperationError: origem inexistente, destino existente sem `overwrite` ou falha ao
            mover.
    """
    source = _existing_file(src)
    target = _target_for(source, dst)
    _check_destination(source, target, overwrite=overwrite)
    _ensure_parent(target)
    try:
        if target.exists():
            _move_over(source, target)
        else:
            shutil.move(source, target)
    except OSError as exc:
        raise _fail(f"Falha ao mover '{source}' para '{target}'", exc, source, target) from exc
    log.debug("move_file: {}", target)
    return target


def delete_file(path: StrPath, *, missing_ok: bool = True) -> bool:
    """Remove um arquivo, retirando antes o atributo somente leitura.

    Args:
        path: arquivo a remover.
        missing_ok: arquivo inexistente devolve False em vez de lançar erro.

    Returns:
        True se o arquivo foi removido; False se não existia.

    Raises:
        FileOperationError: arquivo inexistente com `missing_ok=False`, caminho de diretório ou
            falha de remoção.
    """
    target = _absolute(path)
    if not target.exists() and not target.is_symlink():
        if missing_ok:
            return False
        raise _not_found("Arquivo", target)
    if target.is_dir() and not target.is_symlink():
        raise FileOperationError(f"O caminho é um diretório (use delete_dir): '{target}'")
    try:
        _make_writable(target)
        target.unlink()
    except FileNotFoundError as exc:
        if missing_ok:
            return False
        raise _not_found("Arquivo", target) from exc
    except OSError as exc:
        raise _fail(f"Falha ao remover '{target}'", exc, target) from exc
    log.debug("delete_file: {}", target)
    return True


def copy_dir(src: StrPath, dst: StrPath, *, overwrite: bool = False) -> Path:
    """Copia uma árvore de diretórios (`shutil.copytree(dirs_exist_ok=overwrite)`).

    Args:
        src: diretório de origem.
        dst: diretório de destino (é criado com o conteúdo de `src`).
        overwrite: permite destino existente, mesclando e sobrescrevendo arquivos.

    Returns:
        Caminho absoluto do diretório de destino.

    Raises:
        FileOperationError: origem inexistente, destino existente sem `overwrite`, destino
            dentro da origem ou falha de cópia.
    """
    source = _existing_dir(src)
    target = _absolute(dst)
    if target == source or target.is_relative_to(source):
        raise FileOperationError(f"O destino '{target}' está dentro da origem '{source}'")
    if target.exists() and not overwrite:
        raise FileOperationError(f"Destino já existe: '{target}' (use overwrite=True para mesclar)")
    try:
        shutil.copytree(source, target, dirs_exist_ok=overwrite)
    except OSError as exc:
        raise _fail(f"Falha ao copiar '{source}' para '{target}'", exc, source, target) from exc
    log.debug("copy_dir: {}", target)
    return target


def delete_dir(path: StrPath, *, missing_ok: bool = True) -> bool:
    """Remove uma árvore de diretórios, inclusive arquivos somente leitura.

    Usa `shutil.rmtree(onexc=...)` com um handler que aplica `os.chmod(stat.S_IWRITE)` e
    repete a operação que falhou.

    Args:
        path: diretório a remover.
        missing_ok: diretório inexistente devolve False em vez de lançar erro.

    Returns:
        True se o diretório foi removido; False se não existia.

    Raises:
        FileOperationError: diretório inexistente com `missing_ok=False`, caminho de arquivo ou
            falha de remoção.
    """
    target = _absolute(path)
    if not target.exists():
        if missing_ok:
            return False
        raise _not_found("Diretório", target)
    if not target.is_dir():
        raise FileOperationError(f"O caminho não é um diretório: '{target}'")
    try:
        shutil.rmtree(target, onexc=_rmtree_onexc)
    except OSError as exc:
        raise _fail(f"Falha ao remover o diretório '{target}'", exc, target) from exc
    log.debug("delete_dir: {}", target)
    return True


def clean_dir(path: StrPath, pattern: str = "*", *, older_than_days: float | None = None) -> int:
    """Remove o conteúdo (arquivos e subdiretórios) de `path` que casa com `pattern`.

    O diretório em si e os arquivos `.gitkeep` são mantidos. O padrão é avaliado só no
    primeiro nível (`fnmatch` sobre o nome de cada item).

    Args:
        path: diretório a limpar.
        pattern: padrão fnmatch dos itens a remover.
        older_than_days: remove só itens com `st_mtime` mais antigo que esse número de dias.

    Returns:
        Quantidade de itens removidos.

    Raises:
        FileOperationError: diretório inexistente ou falha ao remover um item.
    """
    directory = _existing_dir(path)
    limit = None if older_than_days is None else time.time() - older_than_days * _SECONDS_PER_DAY
    try:
        entries = sorted(directory.iterdir())
    except OSError as exc:
        raise _fail(f"Falha ao listar '{directory}'", exc, directory) from exc
    removed = 0
    for entry in entries:
        if not fnmatch.fnmatch(entry.name, pattern):
            continue
        is_dir = entry.is_dir() and not entry.is_symlink()
        if entry.name == _GITKEEP and not is_dir:
            continue
        try:
            if limit is not None and entry.lstat().st_mtime >= limit:
                continue
        except OSError:
            continue  # removido durante a limpeza
        if delete_dir(entry) if is_dir else delete_file(entry):
            removed += 1
    log.debug("clean_dir: {} ({} itens removidos)", directory, removed)
    return removed


def atomic_write_bytes(path: StrPath, data: bytes) -> Path:
    """Grava bytes de forma atômica.

    Escreve em `'<path>.<token>.tmp'` no mesmo diretório, faz `flush` + `os.fsync` e troca
    com `os.replace` (até 3 tentativas, a cada 0,2 s, em `PermissionError`). O temporário é
    removido em caso de erro, e o arquivo anterior, se existir, fica intacto.

    Args:
        path: arquivo de destino (o diretório-pai é criado se preciso).
        data: conteúdo.

    Returns:
        Caminho absoluto do arquivo gravado.

    Raises:
        FileOperationError: falha de escrita ou de troca.
    """
    return _atomic_write(path, data, "atomic_write_bytes")


def atomic_write_text(
    path: StrPath, text: str, *, encoding: str = "utf-8", newline: str | None = "\n"
) -> Path:
    """Grava texto de forma atômica (ver `atomic_write_bytes`).

    Args:
        path: arquivo de destino.
        text: conteúdo.
        encoding: codificação do arquivo.
        newline: fim de linha aplicado a todas as quebras (`\\r\\n`, `\\r` e `\\n`); None
            grava o texto sem normalizar.

    Returns:
        Caminho absoluto do arquivo gravado.

    Raises:
        FileOperationError: encoding desconhecido, caractere não representável no encoding ou
            falha de escrita.
    """
    if newline is not None:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if newline != "\n":
            text = text.replace("\n", newline)
    try:
        data = text.encode(encoding)
    except LookupError as exc:
        raise FileOperationError(f"Encoding desconhecido: '{encoding}'") from exc
    except UnicodeEncodeError as exc:
        raise FileOperationError(
            f"Texto com caractere não representável em {encoding} (posição {exc.start})"
        ) from exc
    return _atomic_write(path, data, "atomic_write_text")


def _wait_candidates(base: Path, pattern: str, newer_than: float | None) -> list[Path]:
    """Arquivos candidatos de wait_for_file (sem temporários de download)."""
    if not base.is_dir():
        return []
    candidates: list[Path] = []
    try:
        for item in sorted(base.glob(pattern)):
            if item.name.lower().endswith(TEMP_DOWNLOAD_SUFFIXES) or not item.is_file():
                continue
            if newer_than is not None and item.stat().st_mtime <= newer_than:
                continue
            candidates.append(item)
    except ValueError as exc:
        raise FileOperationError(f"Padrão de busca inválido: '{pattern}'") from exc
    except OSError:
        return candidates  # diretório em mudança: tenta de novo no próximo ciclo
    return candidates


def wait_for_file(
    directory: StrPath,
    pattern: str = "*",
    *,
    timeout: float = 60.0,
    poll_interval: float = 0.5,
    stable_seconds: float = 1.0,
    newer_than: float | None = None,
) -> Path:
    """Aguarda um arquivo pronto em `directory` (típico de downloads e exportações).

    O arquivo deve casar com `pattern`, não terminar em `TEMP_DOWNLOAD_SUFFIXES`, ter
    `st_mtime > newer_than` (quando informado), manter o mesmo tamanho por `stable_seconds` e
    não estar bloqueado por outro processo.

    Args:
        directory: diretório monitorado (pode ainda não existir).
        pattern: padrão glob do arquivo esperado.
        timeout: tempo máximo de espera, em segundos.
        poll_interval: intervalo entre verificações, em segundos.
        stable_seconds: tempo, em segundos, que o tamanho deve ficar estável.
        newer_than: timestamp (`time.time()`) que o `st_mtime` deve superar.

    Returns:
        Caminho absoluto do arquivo encontrado.

    Raises:
        FileOperationError: `'Arquivo '<pattern>' não encontrado em <dir> após <timeout>s
            (timeout)'`.
    """
    base = _absolute(directory)
    deadline = time.monotonic() + timeout
    observed: dict[Path, tuple[int, float]] = {}
    while True:
        moment = time.monotonic()
        for candidate in _wait_candidates(base, pattern, newer_than):
            try:
                size = candidate.stat().st_size
            except OSError:
                continue
            previous = observed.get(candidate)
            if previous is None or previous[0] != size:
                observed[candidate] = (size, moment)
            if moment - observed[candidate][1] >= stable_seconds and not is_file_locked(candidate):
                log.debug("wait_for_file: {}", candidate)
                return candidate
        if moment >= deadline:
            raise FileOperationError(
                f"Arquivo '{pattern}' não encontrado em {base} após {timeout:g}s (timeout)"
            )
        time.sleep(max(min(poll_interval, deadline - moment), 0.0))


def is_file_locked(path: StrPath) -> bool:
    """Indica se outro processo mantém o arquivo aberto (Windows).

    Tenta `os.rename(path, path)`: no Windows, um arquivo aberto sem compartilhamento de
    exclusão lança `PermissionError`. Em outros sistemas, o resultado é sempre False.

    Args:
        path: arquivo a verificar.

    Returns:
        True se o arquivo estiver bloqueado; False se estiver livre ou não existir.
    """
    target = _absolute(path)
    if not target.exists():
        return False
    try:
        os.rename(target, target)  # noqa: PTH104 - técnica de detecção de bloqueio
    except PermissionError:
        return True
    except OSError:
        return False
    return False


def file_hash(path: StrPath, algorithm: str = "sha256", *, chunk_size: int = 1_048_576) -> str:
    """Hash do conteúdo de um arquivo, lido em blocos (`hashlib.new(algorithm)`).

    Args:
        path: arquivo.
        algorithm: algoritmo do `hashlib` (`sha256`, `sha512`, `md5`...).
        chunk_size: tamanho de cada bloco lido, em bytes.

    Returns:
        `hexdigest` do conteúdo.

    Raises:
        FileOperationError: arquivo inexistente, algoritmo desconhecido ou falha de leitura.
    """
    source = _existing_file(path)
    try:
        digest = hashlib.new(algorithm, usedforsecurity=False)
    except ValueError as exc:
        raise FileOperationError(f"Algoritmo de hash desconhecido: '{algorithm}'") from exc
    try:
        with source.open("rb") as handle:
            while chunk := handle.read(max(chunk_size, 1)):
                digest.update(chunk)
    except OSError as exc:
        raise _fail(f"Falha ao ler '{source}'", exc, source) from exc
    return digest.hexdigest()


def get_size(path: StrPath) -> int:
    """Tamanho em bytes de um arquivo, ou a soma recursiva dos arquivos de um diretório.

    Args:
        path: arquivo ou diretório.

    Returns:
        Tamanho em bytes.

    Raises:
        FileOperationError: caminho inexistente ou falha de leitura.
    """
    target = _absolute(path)
    if not target.exists():
        raise _not_found("Caminho", target)
    try:
        if not target.is_dir():
            return target.stat().st_size
        return sum(item.stat().st_size for item in target.rglob("*") if item.is_file())
    except OSError as exc:
        raise _fail(f"Falha ao calcular o tamanho de '{target}'", exc, target) from exc


def safe_filename(name: str, *, replacement: str = "_", max_length: int = 200) -> str:
    """Converte `name` em um nome de arquivo válido no Windows.

    Substitui `<>:"/\\|?*` e caracteres de controle por `replacement`, remove pontos e espaços
    finais, prefixa `'_'` quando o nome (antes do primeiro ponto, em maiúsculas) é reservado
    (`WINDOWS_RESERVED_NAMES`, ex.: `CON`, `NUL.txt`) e trunca em `max_length` preservando a
    extensão. Nome vazio vira `'arquivo'`.

    Args:
        name: nome original (sem diretório).
        replacement: texto que substitui cada caractere inválido.
        max_length: tamanho máximo do resultado.

    Returns:
        Nome seguro.
    """
    cleaned = "".join(
        replacement if char in _INVALID_FILENAME_CHARS or ord(char) < _FIRST_PRINTABLE else char
        for char in name
    ).rstrip(". ")
    if not cleaned:
        return _DEFAULT_FILENAME
    if cleaned.split(".", 1)[0].rstrip(" ").upper() in WINDOWS_RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    if len(cleaned) > max_length:
        suffix = Path(cleaned).suffix
        if len(suffix) >= max_length:
            suffix = ""
        cleaned = cleaned[: max_length - len(suffix)].rstrip(". ") + suffix
    return cleaned or _DEFAULT_FILENAME


def unique_path(path: StrPath) -> Path:
    """Caminho livre: o próprio `path` ou `'<stem> (1)<suffix>'`, `'<stem> (2)<suffix>'`...

    Args:
        path: caminho desejado.

    Returns:
        Caminho absoluto que ainda não existe.
    """
    target = _absolute(path)
    counter = 1
    candidate = target
    while candidate.exists():
        candidate = target.with_name(f"{target.stem} ({counter}){target.suffix}")
        counter += 1
    return candidate


@contextmanager
def temp_dir(prefix: str = "rpa3003_", base_dir: StrPath | None = None) -> Iterator[Path]:
    """Diretório temporário removido ao sair do bloco `with`.

    Args:
        prefix: prefixo do nome do diretório.
        base_dir: diretório onde criar (padrão: o temporário do sistema).

    Yields:
        Caminho absoluto do diretório criado (`tempfile.mkdtemp`).

    Raises:
        FileOperationError: falha ao criar o diretório. Falhas de remoção na saída viram
            WARNING no log.
    """
    base = None if base_dir is None else str(ensure_dir(base_dir))
    try:
        created = _absolute(tempfile.mkdtemp(prefix=prefix, dir=base))
    except OSError as exc:
        raise _fail("Falha ao criar diretório temporário", exc) from exc
    log.debug("temp_dir: {}", created)
    try:
        yield created
    finally:
        try:
            delete_dir(created)
        except FileOperationError as exc:
            log.warning("Não foi possível remover o diretório temporário {}: {}", created, exc)
