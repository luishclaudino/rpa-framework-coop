"""Criação, extração e listagem seguras de ZIP e TAR (RF-038).

A extração é protegida contra *path traversal* (zip slip). No ZIP, todos os membros são
validados antes de gravar qualquer arquivo: caminho absoluto, unidade (`C:`), `..` ou destino
resolvido fora de `dest_dir` lançam `UnsafeArchiveError`. No TAR vale o filtro `"data"` do
`tarfile`, aplicado também a todos os membros antes da extração. ZIPs com senha ZipCrypto são
extraídos; criar ZIP com senha não é suportado pela biblioteca padrão.

Arquivos compactados novos são montados num temporário ao lado do destino e trocados por
`os.replace`, de modo que nunca fica um arquivo parcial com o nome final.
"""

from __future__ import annotations

import os
import secrets
import shutil
import tarfile
import zipfile
import zlib
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
from typing import Final, Literal, TypeAlias

from rpa_3003.core.config import StrPath
from rpa_3003.core.exceptions import ArchiveError, FileOperationError, UnsafeArchiveError
from rpa_3003.core.logger import get_logger
from rpa_3003.utils import filesystem_utils

__all__ = [
    "TarCompression",
    "ZipCompression",
    "add_to_zip",
    "create_tar",
    "create_zip",
    "detect_archive_type",
    "extract_archive",
    "extract_tar",
    "extract_zip",
    "list_tar",
    "list_zip",
]

ZipCompression: TypeAlias = Literal["stored", "deflated", "bzip2", "lzma"]  # noqa: UP040 - forma contratual do PRD
TarCompression: TypeAlias = Literal["", "gz", "bz2", "xz"]  # noqa: UP040 - forma contratual do PRD

_ZIP_METHODS: Final[dict[str, int]] = {
    "stored": zipfile.ZIP_STORED,
    "deflated": zipfile.ZIP_DEFLATED,
    "bzip2": zipfile.ZIP_BZIP2,
    "lzma": zipfile.ZIP_LZMA,
}
_TAR_WRITE_MODES: Final[dict[str, Literal["w", "w:gz", "w:bz2", "w:xz"]]] = {
    "": "w",
    "gz": "w:gz",
    "bz2": "w:bz2",
    "xz": "w:xz",
}

log = get_logger()


# --- Auxiliares internos ----------------------------------------------------------------


def _existing_archive(path: StrPath) -> Path:
    """Caminho de um arquivo compactado existente; senão ArchiveError."""
    source = Path(path)
    if not source.is_file():
        raise ArchiveError(f"Arquivo compactado não encontrado: '{source}'")
    return source


def _output_path(path: StrPath) -> Path:
    """Caminho absoluto de saída, com o diretório-pai criado."""
    target = Path(path)
    try:
        return filesystem_utils.ensure_dir(target.parent) / target.name
    except FileOperationError as exc:
        raise ArchiveError(exc.message, context=exc.context) from exc


@contextmanager
def _staged(target: Path) -> Iterator[Path]:
    """Temporário ao lado de `target`, trocado por `os.replace` se o bloco terminar sem erro."""
    staging = target.with_name(f"{target.name}.{secrets.token_hex(4)}.tmp")
    try:
        yield staging
        os.replace(staging, target)  # noqa: PTH105 - troca atômica (convenção do framework)
    except OSError as exc:
        raise ArchiveError(f"Falha ao gravar '{target}': {exc.strerror or exc}") from exc
    finally:
        staging.unlink(missing_ok=True)


def _source_list(sources: StrPath | Sequence[StrPath]) -> list[Path]:
    """Normaliza o parâmetro `sources` (um caminho ou uma sequência deles)."""
    if isinstance(sources, str | os.PathLike):
        return [Path(sources)]
    return [Path(source) for source in sources]


def _arcname(path: Path, root: Path) -> str:
    """Nome do membro relativo a `root`, sempre com `/`."""
    try:
        return path.relative_to(root).as_posix()
    except ValueError as exc:
        raise ArchiveError(f"'{path}' está fora de base_dir '{root}'") from exc


def _collect(
    sources: StrPath | Sequence[StrPath], archive: Path, base_dir: StrPath | None
) -> list[tuple[Path, str]]:
    """Pares (caminho, nome do membro) dos arquivos e diretórios vazios das fontes.

    Diretórios são percorridos recursivamente, em ordem alfabética; o próprio arquivo
    compactado é ignorado se estiver dentro de uma fonte.
    """
    archive_resolved = archive.resolve()
    base = None if base_dir is None else Path(base_dir).resolve()
    entries: list[tuple[Path, str]] = []
    seen: set[str] = set()

    def add(path: Path, root: Path, *, directory: bool = False) -> None:
        if path == archive_resolved:
            return
        name = _arcname(path, root) + ("/" if directory else "")
        if name not in seen:
            seen.add(name)
            entries.append((path, name))

    for item in _source_list(sources):
        source = item.resolve()
        if not source.exists():
            raise ArchiveError(f"Fonte não encontrada: '{item}'")
        root = base or source.parent
        if source.is_file():
            add(source, root)
            continue
        for current, dirnames, filenames in os.walk(source):
            dirnames.sort()
            folder = Path(current)
            if not dirnames and not filenames:
                add(folder, root, directory=True)
            for filename in sorted(filenames):
                add(folder / filename, root)
    return entries


def _member_target(dest: Path, dest_resolved: Path, name: str) -> Path:
    """Destino de um membro do ZIP dentro de `dest`; membro inseguro → UnsafeArchiveError."""
    normalized = name.replace("\\", "/")
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    windows = PureWindowsPath(normalized)
    if (
        normalized.startswith("/")
        or windows.drive
        or windows.root
        or ".." in parts
        or any(":" in part for part in parts)
    ):
        raise UnsafeArchiveError(
            f"Membro inseguro no arquivo compactado: '{name}'", context={"membro": name}
        )
    target = dest.joinpath(*parts)
    resolved = target.resolve()
    if resolved != dest_resolved and not resolved.is_relative_to(dest_resolved):
        raise UnsafeArchiveError(
            f"Membro inseguro no arquivo compactado: '{name}' (destino fora de {dest})",
            context={"membro": name},
        )
    return target


def _select[T](
    items: Sequence[T], names: Sequence[str] | None, name: Callable[[T], str]
) -> list[T]:
    """Filtra membros pelos nomes pedidos (todos, se `names` for None)."""
    if names is None:
        return list(items)
    by_name = {name(item): item for item in items}
    missing = [wanted for wanted in names if wanted not in by_name]
    if missing:
        raise ArchiveError(
            f"Membro(s) inexistente(s) no arquivo compactado: {', '.join(missing)}",
            context={"membros": missing},
        )
    return [by_name[wanted] for wanted in names]


def _destination(dest_dir: StrPath) -> Path:
    """Diretório de extração absoluto (criado se preciso)."""
    try:
        return filesystem_utils.ensure_dir(dest_dir)
    except FileOperationError as exc:
        raise ArchiveError(exc.message, context=exc.context) from exc


# --- ZIP --------------------------------------------------------------------------------


def create_zip(
    sources: StrPath | Sequence[StrPath],
    zip_path: StrPath,
    *,
    compression: ZipCompression = "deflated",
    base_dir: StrPath | None = None,
) -> Path:
    """Cria um ZIP a partir de arquivos e diretórios.

    Diretórios entram recursivamente (diretórios vazios viram membros `'nome/'`). O nome de
    cada membro é relativo a `base_dir` (padrão: o pai de cada fonte), sempre com `/`, e é
    gravado em UTF-8. Se `zip_path` estiver dentro de uma fonte, ele não é incluído em si
    mesmo.

    Args:
        sources: um caminho ou uma sequência de caminhos.
        zip_path: arquivo ZIP de saída (substituído se existir).
        compression: método de compressão.
        base_dir: diretório de referência para os nomes dos membros.

    Returns:
        Caminho absoluto do ZIP criado.

    Raises:
        ArchiveError: fonte inexistente, fonte fora de `base_dir`, compressão inválida ou falha
            de escrita.
    """
    method = _ZIP_METHODS.get(compression)
    if method is None:
        raise ArchiveError(f"Compressão ZIP inválida: '{compression}'")
    target = _output_path(zip_path)
    entries = _collect(sources, target, base_dir)
    with (
        _staged(target) as staging,
        zipfile.ZipFile(staging, "w", compression=method, strict_timestamps=False) as archive,
    ):
        for path, name in entries:
            archive.write(path, name)
    log.debug("create_zip: {} ({} membros)", target, len(entries))
    return target


def add_to_zip(zip_path: StrPath, files: Sequence[StrPath], *, arc_dir: str = "") -> Path:
    """Acrescenta arquivos a um ZIP (modo `'a'`; o ZIP é criado se não existir).

    Args:
        zip_path: arquivo ZIP.
        files: arquivos a acrescentar (nome do membro = `arc_dir/<nome do arquivo>`).
        arc_dir: diretório, dentro do ZIP, onde colocar os arquivos.

    Returns:
        Caminho absoluto do ZIP.

    Raises:
        ArchiveError: arquivo inexistente, membro com o mesmo nome já existente, ZIP inválido
            ou falha de escrita.
    """
    target = _output_path(zip_path)
    prefix = arc_dir.replace("\\", "/").strip("/")
    planned: list[tuple[Path, str]] = []
    for item in files:
        path = Path(item)
        if not path.is_file():
            raise ArchiveError(f"Arquivo não encontrado: '{path}'")
        planned.append((path, f"{prefix}/{path.name}" if prefix else path.name))
    # No modo 'a', o zipfile acrescentaria um ZIP novo ao fim de um arquivo que não é ZIP.
    if target.exists() and not zipfile.is_zipfile(target):
        raise ArchiveError(f"Arquivo ZIP inválido ou corrompido: '{target}'")
    try:
        with zipfile.ZipFile(target, "a", compression=zipfile.ZIP_DEFLATED) as archive:
            existing = set(archive.namelist())
            duplicated = [name for _, name in planned if name in existing]
            names = [name for _, name in planned]
            duplicated += sorted({name for name in names if names.count(name) > 1})
            if duplicated:
                raise ArchiveError(
                    f"Membro já existente no ZIP: {', '.join(duplicated)}",
                    context={"membros": duplicated},
                )
            for path, name in planned:
                archive.write(path, name)
    except zipfile.BadZipFile as exc:
        raise ArchiveError(f"Arquivo ZIP inválido ou corrompido: '{target}'") from exc
    except OSError as exc:
        raise ArchiveError(f"Falha ao gravar '{target}': {exc.strerror or exc}") from exc
    log.debug("add_to_zip: {} ({} arquivos)", target, len(planned))
    return target


def list_zip(zip_path: StrPath, *, metadata_encoding: str | None = None) -> list[str]:
    """Nomes dos membros de um ZIP, na ordem do arquivo.

    Args:
        zip_path: arquivo ZIP.
        metadata_encoding: encoding dos nomes sem a flag UTF-8 (ex.: `'cp437'`, `'cp850'`).

    Returns:
        Nomes dos membros (diretórios terminam com `/`).

    Raises:
        ArchiveError: arquivo inexistente ou ZIP inválido.
    """
    source = _existing_archive(zip_path)
    try:
        with zipfile.ZipFile(source, metadata_encoding=metadata_encoding) as archive:
            return archive.namelist()
    except zipfile.BadZipFile as exc:
        raise ArchiveError(f"Arquivo ZIP inválido ou corrompido: '{source}'") from exc
    except (OSError, LookupError) as exc:
        raise ArchiveError(f"Falha ao ler '{source}': {exc}") from exc


def extract_zip(
    zip_path: StrPath,
    dest_dir: StrPath,
    *,
    password: str | None = None,
    members: Sequence[str] | None = None,
    metadata_encoding: str | None = None,
) -> list[Path]:
    """Extrai um ZIP com proteção contra *path traversal*.

    Todos os membros são validados antes de gravar qualquer arquivo; caminho absoluto, unidade
    (`C:`), `..` ou destino resolvido fora de `dest_dir` lançam `UnsafeArchiveError`.

    Args:
        zip_path: arquivo ZIP.
        dest_dir: diretório de destino (criado se preciso).
        password: senha ZipCrypto, quando o ZIP for protegido.
        members: nomes dos membros a extrair (padrão: todos).
        metadata_encoding: encoding dos nomes sem a flag UTF-8.

    Returns:
        Caminhos absolutos dos arquivos extraídos (sem diretórios), na ordem do ZIP.

    Raises:
        UnsafeArchiveError: membro inseguro.
        ArchiveError: arquivo inexistente, ZIP inválido, membro inexistente, senha ausente ou
            incorreta, ou falha de escrita.
    """
    source = _existing_archive(zip_path)
    dest = _destination(dest_dir)
    dest_resolved = dest.resolve()
    pwd = None if password is None else password.encode("utf-8")
    extracted: list[Path] = []
    try:
        with zipfile.ZipFile(source, metadata_encoding=metadata_encoding) as archive:
            selected = _select(archive.infolist(), members, lambda info: info.filename)
            plan = [(info, _member_target(dest, dest_resolved, info.filename)) for info in selected]
            for info, target in plan:
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info, pwd=pwd) as reader, target.open("wb") as writer:
                    shutil.copyfileobj(reader, writer)
                extracted.append(target)
    except zipfile.BadZipFile as exc:
        raise ArchiveError(f"Arquivo ZIP inválido ou corrompido: '{source}': {exc}") from exc
    except (NotImplementedError, zlib.error) as exc:
        raise ArchiveError(f"Falha ao descompactar '{source}': {exc}") from exc
    except RuntimeError as exc:
        raise ArchiveError(f"Senha do ZIP ausente ou incorreta: '{source}'") from exc
    except (OSError, LookupError) as exc:
        raise ArchiveError(f"Falha ao extrair '{source}': {exc}") from exc
    log.debug("extract_zip: {} ({} arquivos)", dest, len(extracted))
    return extracted


# --- TAR --------------------------------------------------------------------------------


def create_tar(
    sources: StrPath | Sequence[StrPath],
    tar_path: StrPath,
    *,
    compression: TarCompression = "gz",
    base_dir: StrPath | None = None,
) -> Path:
    """Cria um TAR (sem compressão, `gz`, `bz2` ou `xz`) com as mesmas regras de `create_zip`.

    Args:
        sources: um caminho ou uma sequência de caminhos.
        tar_path: arquivo TAR de saída (substituído se existir).
        compression: `""` (sem compressão), `"gz"`, `"bz2"` ou `"xz"`.
        base_dir: diretório de referência para os nomes dos membros.

    Returns:
        Caminho absoluto do TAR criado.

    Raises:
        ArchiveError: fonte inexistente, fonte fora de `base_dir`, compressão inválida ou falha
            de escrita.
    """
    mode = _TAR_WRITE_MODES.get(compression)
    if mode is None:
        raise ArchiveError(f"Compressão TAR inválida: '{compression}'")
    target = _output_path(tar_path)
    entries = _collect(sources, target, base_dir)
    with _staged(target) as staging, tarfile.open(staging, mode) as archive:
        for path, name in entries:
            archive.add(path, arcname=name.rstrip("/"), recursive=False)
    log.debug("create_tar: {} ({} membros)", target, len(entries))
    return target


def list_tar(tar_path: StrPath) -> list[str]:
    """Nomes dos membros de um TAR (qualquer compressão suportada).

    Args:
        tar_path: arquivo TAR.

    Returns:
        Nomes dos membros, na ordem do arquivo.

    Raises:
        ArchiveError: arquivo inexistente ou TAR inválido.
    """
    source = _existing_archive(tar_path)
    try:
        with tarfile.open(source, "r:*") as archive:
            return archive.getnames()
    except tarfile.TarError as exc:
        raise ArchiveError(f"Arquivo TAR inválido ou corrompido: '{source}': {exc}") from exc
    except OSError as exc:
        raise ArchiveError(f"Falha ao ler '{source}': {exc.strerror or exc}") from exc


def extract_tar(
    tar_path: StrPath, dest_dir: StrPath, *, members: Sequence[str] | None = None
) -> list[Path]:
    """Extrai um TAR com o filtro `"data"` do `tarfile`.

    O filtro é aplicado a todos os membros antes de extrair o primeiro, de modo que um membro
    inseguro (link absoluto ou para fora do destino, arquivo de dispositivo...) aborta a
    extração sem gravar nada.

    Args:
        tar_path: arquivo TAR.
        dest_dir: diretório de destino (criado se preciso).
        members: nomes dos membros a extrair (padrão: todos).

    Returns:
        Caminhos absolutos dos itens extraídos que não são diretórios.

    Raises:
        UnsafeArchiveError: membro recusado pelo filtro `"data"` (`tarfile.FilterError`).
        ArchiveError: arquivo inexistente, TAR inválido, membro inexistente ou falha de escrita.
    """
    source = _existing_archive(tar_path)
    dest = _destination(dest_dir)
    try:
        with tarfile.open(source, "r:*") as archive:
            selected = _select(archive.getmembers(), members, lambda member: member.name)
            filtered = [tarfile.data_filter(member, str(dest)) for member in selected]
            archive.extractall(dest, members=selected, filter="data")
    except tarfile.FilterError as exc:
        member = getattr(exc, "tarinfo", None)
        name = getattr(member, "name", "?")
        raise UnsafeArchiveError(
            f"Membro inseguro no arquivo compactado: '{name}': {exc}", context={"membro": name}
        ) from exc
    except tarfile.TarError as exc:
        raise ArchiveError(f"Arquivo TAR inválido ou corrompido: '{source}': {exc}") from exc
    except OSError as exc:
        raise ArchiveError(f"Falha ao extrair '{source}': {exc.strerror or exc}") from exc
    extracted = [
        dest.joinpath(*member.name.split("/")) for member in filtered if not member.isdir()
    ]
    log.debug("extract_tar: {} ({} itens)", dest, len(extracted))
    return extracted


# --- Detecção e despacho -----------------------------------------------------------------


def detect_archive_type(path: StrPath) -> Literal["zip", "tar"] | None:
    """Detecta o tipo pelo conteúdo, não pela extensão (`zipfile.is_zipfile`/`tarfile.is_tarfile`).

    Args:
        path: arquivo a inspecionar.

    Returns:
        `"zip"`, `"tar"` ou None se não for nenhum dos dois.

    Raises:
        ArchiveError: arquivo inexistente ou ilegível.
    """
    source = _existing_archive(path)
    try:
        if zipfile.is_zipfile(source):
            return "zip"
        if tarfile.is_tarfile(source):
            return "tar"
    except OSError as exc:
        raise ArchiveError(f"Falha ao ler '{source}': {exc.strerror or exc}") from exc
    return None


def extract_archive(path: StrPath, dest_dir: StrPath, *, password: str | None = None) -> list[Path]:
    """Extrai um ZIP ou TAR, despachando para `extract_zip` ou `extract_tar` pelo conteúdo.

    Args:
        path: arquivo compactado.
        dest_dir: diretório de destino.
        password: senha ZipCrypto (usada só em ZIP).

    Returns:
        Caminhos absolutos dos arquivos extraídos.

    Raises:
        UnsafeArchiveError: membro inseguro.
        ArchiveError: tipo desconhecido ou demais falhas de extração.
    """
    kind = detect_archive_type(path)
    if kind == "zip":
        return extract_zip(path, dest_dir, password=password)
    if kind == "tar":
        return extract_tar(path, dest_dir)
    raise ArchiveError(f"Tipo de arquivo compactado não reconhecido: '{path}'")
