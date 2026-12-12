"""Testes de `utils/filesystem_utils.py` (RF-034, RNF-004 e RNF-008)."""

from __future__ import annotations

import errno
import hashlib
import os
import stat
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from rpa_3003.core.exceptions import FileOperationError
from rpa_3003.core.logger import setup_logging
from rpa_3003.utils import filesystem_utils as fs

ReadLines = Callable[[Path], list[str]]


def _write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _read_only(path: Path) -> None:
    path.chmod(stat.S_IREAD)


# --- ensure_dir / list_files / get_latest_file ------------------------------------------


def test_ensure_dir_creates_nested_and_returns_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    created = fs.ensure_dir(Path("a") / "b" / ".." / "c")
    assert created == tmp_path / "a" / "c"
    assert created.is_absolute() and created.is_dir()
    assert fs.ensure_dir(created) == created  # idempotente


def test_ensure_dir_over_existing_file_raises(tmp_path: Path) -> None:
    file = _write(tmp_path / "arquivo.txt")
    with pytest.raises(FileOperationError, match="não é um diretório"):
        fs.ensure_dir(file)


def test_ensure_dir_wraps_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self: Path, *args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "mkdir", boom)
    with pytest.raises(FileOperationError, match="Acesso negado") as info:
        fs.ensure_dir(tmp_path / "novo")
    assert isinstance(info.value.__cause__, PermissionError)


def test_list_files_sorted_filters_and_recursion(tmp_path: Path) -> None:
    _write(tmp_path / "b.csv")
    _write(tmp_path / "a.csv")
    _write(tmp_path / "c.txt")
    _write(tmp_path / "sub" / "d.csv")

    assert fs.list_files(tmp_path, "*.csv") == [tmp_path / "a.csv", tmp_path / "b.csv"]
    assert fs.list_files(tmp_path, "*.csv", recursive=True) == [
        tmp_path / "a.csv",
        tmp_path / "b.csv",
        tmp_path / "sub" / "d.csv",
    ]
    assert tmp_path / "sub" not in fs.list_files(tmp_path)
    assert tmp_path / "sub" in fs.list_files(tmp_path, include_dirs=True)


def test_list_files_missing_or_not_dir_raises(tmp_path: Path) -> None:
    with pytest.raises(FileOperationError, match="Diretório não encontrado"):
        fs.list_files(tmp_path / "nao_existe")
    with pytest.raises(FileOperationError, match="não é um diretório"):
        fs.list_files(_write(tmp_path / "f.txt"))


def test_list_files_invalid_pattern_raises(tmp_path: Path) -> None:
    with pytest.raises(FileOperationError, match="Padrão de busca inválido"):
        fs.list_files(tmp_path, "")


def test_list_files_wraps_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self: Path, pattern: str) -> list[Path]:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "glob", boom)
    with pytest.raises(FileOperationError, match="Falha ao listar"):
        fs.list_files(tmp_path)


def test_get_latest_file_by_mtime(tmp_path: Path) -> None:
    old = _write(tmp_path / "z_antigo.csv")
    new = _write(tmp_path / "a_novo.csv")
    os.utime(old, (1_000_000, 1_000_000))
    os.utime(new, (2_000_000, 2_000_000))
    assert fs.get_latest_file(tmp_path, "*.csv") == new
    assert fs.get_latest_file(tmp_path, "*.pdf") is None


def test_get_latest_file_skips_vanished_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = _write(tmp_path / "sumiu.csv")
    monkeypatch.setattr(fs, "list_files", lambda directory, pattern: [tmp_path / "x.csv", gone])
    assert fs.get_latest_file(tmp_path) == gone


# --- copy_file / move_file / delete_file ------------------------------------------------


def test_copy_file_existing_destination_without_overwrite_raises(tmp_path: Path) -> None:
    a = _write(tmp_path / "a.txt", "novo")
    b = _write(tmp_path / "b.txt", "antigo")
    with pytest.raises(FileOperationError, match="Destino já existe"):
        fs.copy_file(a, b, overwrite=False)
    assert b.read_text(encoding="utf-8") == "antigo"


def test_copy_file_into_directory_and_overwrite_read_only(tmp_path: Path) -> None:
    src = _write(tmp_path / "origem" / "rel.txt", "v2")
    dest_dir = tmp_path / "destino"
    dest_dir.mkdir()
    existing = _write(dest_dir / "rel.txt", "v1")
    _read_only(existing)

    copied = fs.copy_file(src, dest_dir, overwrite=True)

    assert copied == existing
    assert copied.read_text(encoding="utf-8") == "v2"
    assert src.exists()


def test_copy_file_creates_parent_and_logs_debug(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path / "logs", level="DEBUG", console=False)
    src = _write(tmp_path / "a.txt")
    target = tmp_path / "x" / "y" / "a.txt"

    assert fs.copy_file(src, target) == target
    assert any(f"copy_file: {target}" in line for line in read_log_lines(tmp_path / "logs"))


def test_copy_file_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(FileOperationError, match="Arquivo não encontrado"):
        fs.copy_file(tmp_path / "nao.txt", tmp_path / "b.txt")
    with pytest.raises(FileOperationError, match="não é um arquivo"):
        fs.copy_file(tmp_path, tmp_path / "b.txt")
    same = _write(tmp_path / "mesmo.txt")
    with pytest.raises(FileOperationError, match="mesmo arquivo"):
        fs.copy_file(same, same, overwrite=True)

    def boom(*args: object, **kwargs: object) -> None:
        raise OSError(28, "Sem espaço")

    monkeypatch.setattr(fs.shutil, "copy2", boom)
    with pytest.raises(FileOperationError, match="Sem espaço") as info:
        fs.copy_file(same, tmp_path / "c.txt")
    assert isinstance(info.value.__cause__, OSError)


def test_copy_file_into_existing_directory_name_raises(tmp_path: Path) -> None:
    src = _write(tmp_path / "rel")
    dest = tmp_path / "destino"
    (dest / "rel").mkdir(parents=True)
    with pytest.raises(FileOperationError, match="é um diretório"):
        fs.copy_file(src, dest, overwrite=True)


def test_move_file_rules(tmp_path: Path) -> None:
    src = _write(tmp_path / "a.txt", "novo")
    existing = _write(tmp_path / "b.txt", "antigo")
    with pytest.raises(FileOperationError, match="Destino já existe"):
        fs.move_file(src, existing)

    _read_only(existing)
    moved = fs.move_file(src, existing, overwrite=True)

    assert moved == existing
    assert moved.read_text(encoding="utf-8") == "novo"
    assert not src.exists()
    other = fs.move_file(moved, tmp_path / "sub")  # diretório inexistente → vira nome de arquivo
    assert other == tmp_path / "sub" and other.is_file()


def test_move_file_wraps_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = _write(tmp_path / "a.txt")

    def boom(*args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(fs.shutil, "move", boom)
    with pytest.raises(FileOperationError, match="Falha ao mover"):
        fs.move_file(src, tmp_path / "b.txt")


def test_move_file_keeps_the_destination_when_the_source_is_locked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = _write(tmp_path / "a.txt", "novo")
    existing = _write(tmp_path / "b.txt", "antigo")
    attempts: list[object] = []

    def in_use(*args: object, **kwargs: object) -> None:
        attempts.append(args)
        raise PermissionError(13, "Arquivo em uso")

    monkeypatch.setattr(fs, "_ATOMIC_RETRY_DELAY_S", 0)
    monkeypatch.setattr(fs.os, "replace", in_use)
    monkeypatch.setattr(fs.shutil, "move", in_use)
    with pytest.raises(FileOperationError, match="Falha ao mover"):
        fs.move_file(src, existing, overwrite=True)

    assert existing.read_text(encoding="utf-8") == "antigo"
    assert src.read_text(encoding="utf-8") == "novo"
    assert len(attempts) == fs._ATOMIC_RETRIES


@pytest.mark.windows
def test_move_file_with_source_open_keeps_the_destination_on_windows(tmp_path: Path) -> None:
    src = _write(tmp_path / "a.txt", "novo")
    existing = _write(tmp_path / "b.txt", "antigo")
    with src.open("rb"), pytest.raises(FileOperationError, match="Falha ao mover"):
        fs.move_file(src, existing, overwrite=True)
    assert existing.read_text(encoding="utf-8") == "antigo"
    assert src.read_text(encoding="utf-8") == "novo"


def _other_volume(monkeypatch: pytest.MonkeyPatch, source: Path) -> None:
    """Simula `source` em outro volume: `os.replace` a partir dele falha com EXDEV."""
    original = os.replace

    def replace(src: Path, dst: Path) -> None:
        if Path(src) == source:
            raise OSError(errno.EXDEV, "Volumes diferentes")
        original(src, dst)

    monkeypatch.setattr(fs.os, "replace", replace)


def test_move_file_replaces_across_volumes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = _write(tmp_path / "a.txt", "novo")
    existing = _write(tmp_path / "d" / "b.txt", "antigo")
    _other_volume(monkeypatch, src)
    assert fs.move_file(src, existing, overwrite=True) == existing
    assert existing.read_text(encoding="utf-8") == "novo"
    assert not src.exists()
    assert [item.name for item in existing.parent.iterdir()] == ["b.txt"]


def test_move_file_across_volumes_with_source_in_use_keeps_the_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = _write(tmp_path / "a.txt", "novo")
    existing = _write(tmp_path / "d" / "b.txt", "antigo")
    _other_volume(monkeypatch, src)
    monkeypatch.setattr(fs, "is_file_locked", lambda path: True)
    with pytest.raises(FileOperationError, match="Arquivo em uso por outro processo"):
        fs.move_file(src, existing, overwrite=True)
    assert existing.read_text(encoding="utf-8") == "antigo"
    assert src.exists()


def test_move_file_across_volumes_failure_keeps_the_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = _write(tmp_path / "a.txt", "novo")
    existing = _write(tmp_path / "d" / "b.txt", "antigo")
    _other_volume(monkeypatch, src)

    def disk_full(source: Path, destination: Path) -> None:
        Path(destination).write_text("parcial", encoding="utf-8")
        raise OSError(28, "Sem espaço")

    monkeypatch.setattr(fs.shutil, "copy2", disk_full)
    with pytest.raises(FileOperationError, match="Sem espaço"):
        fs.move_file(src, existing, overwrite=True)
    assert existing.read_text(encoding="utf-8") == "antigo"
    assert src.exists()
    assert [item.name for item in existing.parent.iterdir()] == ["b.txt"]


def test_delete_file_read_only_and_missing(tmp_path: Path) -> None:
    file = _write(tmp_path / "ro.txt")
    _read_only(file)
    assert fs.delete_file(file) is True
    assert not file.exists()
    assert fs.delete_file(file) is False
    with pytest.raises(FileOperationError, match="Arquivo não encontrado"):
        fs.delete_file(file, missing_ok=False)
    with pytest.raises(FileOperationError, match="use delete_dir"):
        fs.delete_file(tmp_path)


def test_delete_file_race_and_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = _write(tmp_path / "a.txt")
    calls: list[int] = []

    def vanish(self: Path, missing_ok: bool = False) -> None:
        calls.append(1)
        raise FileNotFoundError(2, "Sumiu")

    monkeypatch.setattr(Path, "unlink", vanish)
    assert fs.delete_file(file) is False
    with pytest.raises(FileOperationError, match="Arquivo não encontrado"):
        fs.delete_file(file, missing_ok=False)

    def denied(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "unlink", denied)
    with pytest.raises(FileOperationError, match="Falha ao remover"):
        fs.delete_file(file)


# --- copy_dir / delete_dir / clean_dir --------------------------------------------------


def test_copy_dir_rules(tmp_path: Path) -> None:
    src = tmp_path / "src"
    _write(src / "a.txt", "1")
    _write(src / "sub" / "b.txt", "2")
    dst = tmp_path / "dst"

    assert fs.copy_dir(src, dst) == dst
    assert (dst / "sub" / "b.txt").read_text(encoding="utf-8") == "2"
    with pytest.raises(FileOperationError, match="Destino já existe"):
        fs.copy_dir(src, dst)

    _write(src / "a.txt", "novo")
    fs.copy_dir(src, dst, overwrite=True)
    assert (dst / "a.txt").read_text(encoding="utf-8") == "novo"

    with pytest.raises(FileOperationError, match="dentro da origem"):
        fs.copy_dir(src, src / "copia")
    with pytest.raises(FileOperationError, match="Diretório não encontrado"):
        fs.copy_dir(tmp_path / "nao", dst)


def test_copy_dir_wraps_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = tmp_path / "src"
    _write(src / "a.txt")

    def boom(*args: object, **kwargs: object) -> None:
        raise fs.shutil.Error([("a", "b", "falhou")])

    monkeypatch.setattr(fs.shutil, "copytree", boom)
    with pytest.raises(FileOperationError, match="Falha ao copiar"):
        fs.copy_dir(src, tmp_path / "dst")


def test_delete_dir_with_read_only_file(tmp_path: Path) -> None:
    tree = tmp_path / "arvore"
    _read_only(_write(tree / "sub" / "somente_leitura.txt"))
    _write(tree / "normal.txt")

    assert fs.delete_dir(tree) is True
    assert not tree.exists()
    assert fs.delete_dir(tree) is False
    with pytest.raises(FileOperationError, match="Diretório não encontrado"):
        fs.delete_dir(tree, missing_ok=False)
    with pytest.raises(FileOperationError, match="não é um diretório"):
        fs.delete_dir(_write(tmp_path / "f.txt"))


def test_rmtree_handler_ignores_missing_and_reraises_other_errors(tmp_path: Path) -> None:
    def never(path: str) -> None:
        raise AssertionError("não deveria repetir")

    fs._rmtree_onexc(never, str(tmp_path / "nao"), FileNotFoundError())
    with pytest.raises(ValueError, match="outro"):
        fs._rmtree_onexc(never, str(tmp_path), ValueError("outro"))


def test_delete_dir_wraps_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tree = tmp_path / "arvore"
    tree.mkdir()

    def boom(*args: object, **kwargs: object) -> None:
        raise OSError(32, "Em uso")

    monkeypatch.setattr(fs.shutil, "rmtree", boom)
    with pytest.raises(FileOperationError, match="Em uso"):
        fs.delete_dir(tree)


def test_clean_dir_keeps_gitkeep_and_directory(tmp_path: Path) -> None:
    temp = tmp_path / "temp"
    _write(temp / ".gitkeep", "")
    _write(temp / "a.tmp")
    _write(temp / "b.csv")
    _read_only(_write(temp / "sub" / "c.txt"))

    assert fs.clean_dir(temp, "*.tmp") == 1
    assert fs.clean_dir(temp) == 2
    assert temp.is_dir()
    assert [p.name for p in temp.iterdir()] == [".gitkeep"]
    with pytest.raises(FileOperationError, match="Diretório não encontrado"):
        fs.clean_dir(tmp_path / "nao")


def test_clean_dir_older_than_days(tmp_path: Path) -> None:
    old = _write(tmp_path / "antigo.log")
    new = _write(tmp_path / "novo.log")
    ten_days_ago = time.time() - 10 * 86_400
    os.utime(old, (ten_days_ago, ten_days_ago))

    assert fs.clean_dir(tmp_path, older_than_days=7) == 1
    assert not old.exists() and new.exists()


def test_clean_dir_skips_entries_that_vanish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path / "a.txt")
    original_lstat = Path.lstat

    def flaky(self: Path) -> os.stat_result:
        if self.name == "a.txt":
            raise FileNotFoundError(2, "Sumiu")
        return original_lstat(self)

    monkeypatch.setattr(Path, "lstat", flaky)
    assert fs.clean_dir(tmp_path, older_than_days=1) == 0


def test_clean_dir_wraps_listing_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self: Path) -> list[Path]:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "iterdir", boom)
    with pytest.raises(FileOperationError, match="Falha ao listar"):
        fs.clean_dir(tmp_path)


# --- escrita atômica --------------------------------------------------------------------


def test_atomic_write_interrupted_before_replace_keeps_previous_content(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _write(tmp_path / "dados.txt", "anterior")

    def interrupted(src: object, dst: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(fs.os, "replace", interrupted)
    with pytest.raises(KeyboardInterrupt):
        fs.atomic_write_text(target, "x")

    assert target.read_text(encoding="utf-8") == "anterior"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["dados.txt"]  # temporário removido


def test_atomic_write_text_normalizes_newlines_and_logs(
    tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path / "logs", level="DEBUG", console=False)
    target = tmp_path / "novo" / "saida.txt"

    assert fs.atomic_write_text(target, "a\r\nb\rc\n") == target
    assert target.read_bytes() == b"a\nb\nc\n"
    fs.atomic_write_text(target, "a\nb", newline="\r\n")
    assert target.read_bytes() == b"a\r\nb"
    fs.atomic_write_text(target, "a\r\nb\n", newline=None)
    assert target.read_bytes() == b"a\r\nb\n"
    fs.atomic_write_text(target, "ação", encoding="cp1252")
    assert target.read_bytes() == "ação".encode("cp1252")
    assert any(f"atomic_write_text: {target}" in line for line in read_log_lines(tmp_path / "logs"))


def test_atomic_write_text_encoding_errors(tmp_path: Path) -> None:
    with pytest.raises(FileOperationError, match="Encoding desconhecido"):
        fs.atomic_write_text(tmp_path / "a.txt", "x", encoding="nao-existe")
    with pytest.raises(FileOperationError, match="não representável em ascii"):
        fs.atomic_write_text(tmp_path / "a.txt", "ç", encoding="ascii")


def test_atomic_write_bytes_retries_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_replace = os.replace
    attempts: list[int] = []

    def flaky(src: str, dst: str) -> None:
        attempts.append(1)
        if len(attempts) < 3:
            raise PermissionError(13, "Em uso")
        real_replace(src, dst)

    monkeypatch.setattr(fs.os, "replace", flaky)
    monkeypatch.setattr(fs, "_ATOMIC_RETRY_DELAY_S", 0.0)
    target = fs.atomic_write_bytes(tmp_path / "b.bin", b"\x00\x01")

    assert target.read_bytes() == b"\x00\x01"
    assert len(attempts) == 3


def test_atomic_write_bytes_gives_up_after_three_attempts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[int] = []

    def locked(src: str, dst: str) -> None:
        attempts.append(1)
        raise PermissionError(13, "Em uso")

    monkeypatch.setattr(fs.os, "replace", locked)
    monkeypatch.setattr(fs, "_ATOMIC_RETRY_DELAY_S", 0.0)
    with pytest.raises(FileOperationError, match="Em uso") as info:
        fs.atomic_write_bytes(tmp_path / "b.bin", b"x")

    assert isinstance(info.value.__cause__, PermissionError)
    assert len(attempts) == 3
    assert list(tmp_path.iterdir()) == []


def test_atomic_write_warns_when_temporary_cannot_be_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path / "logs", console=False)

    def locked(src: str, dst: str) -> None:
        raise OSError(5, "Falhou")

    def stuck(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError(13, "Em uso")

    monkeypatch.setattr(fs.os, "replace", locked)
    monkeypatch.setattr(Path, "unlink", stuck)
    with pytest.raises(FileOperationError):
        fs.atomic_write_bytes(tmp_path / "out" / "b.bin", b"x")
    assert any("arquivo temporário" in line for line in read_log_lines(tmp_path / "logs"))


def test_atomic_write_parent_creation_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(self: Path, *args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "mkdir", boom)
    with pytest.raises(FileOperationError, match="Falha ao criar o diretório"):
        fs.atomic_write_bytes(tmp_path / "novo" / "b.bin", b"x")


# --- wait_for_file / is_file_locked -----------------------------------------------------


def test_wait_for_file_timeout(tmp_path: Path) -> None:
    started = time.monotonic()
    with pytest.raises(FileOperationError, match="timeout") as info:
        fs.wait_for_file(tmp_path, "*.csv", timeout=1)
    assert time.monotonic() - started < 3
    assert str(info.value) == (f"Arquivo '*.csv' não encontrado em {tmp_path} após 1s (timeout)")


def test_wait_for_file_waits_until_file_appears_and_is_stable(tmp_path: Path) -> None:
    _write(tmp_path / "relatorio.csv.crdownload")
    target = tmp_path / "relatorio.csv"
    timer = threading.Timer(0.2, lambda: _write(target, "a;b"))
    timer.start()
    try:
        found = fs.wait_for_file(
            tmp_path, "*.csv*", timeout=5, poll_interval=0.05, stable_seconds=0.2
        )
    finally:
        timer.cancel()
    assert found == target


def test_wait_for_file_ignores_files_not_newer_than(tmp_path: Path) -> None:
    old = _write(tmp_path / "antigo.pdf")
    os.utime(old, (1_000, 1_000))
    with pytest.raises(FileOperationError, match="timeout"):
        fs.wait_for_file(tmp_path, "*.pdf", timeout=0.2, poll_interval=0.05, newer_than=2_000)
    found = fs.wait_for_file(tmp_path, "*.pdf", timeout=1, poll_interval=0.05, stable_seconds=0)
    assert found == old


def test_wait_for_file_missing_directory_and_bad_pattern(tmp_path: Path) -> None:
    with pytest.raises(FileOperationError, match="timeout"):
        fs.wait_for_file(tmp_path / "ainda_nao", timeout=0.1, poll_interval=0.05)
    with pytest.raises(FileOperationError, match="Padrão de busca inválido"):
        fs.wait_for_file(tmp_path, "", timeout=0.1)


def test_wait_for_file_skips_locked_and_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path / "a.csv")
    monkeypatch.setattr(fs, "is_file_locked", lambda path: True)
    with pytest.raises(FileOperationError, match="timeout"):
        fs.wait_for_file(tmp_path, timeout=0.2, poll_interval=0.05, stable_seconds=0)

    def broken_glob(self: Path, pattern: str) -> list[Path]:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "glob", broken_glob)
    with pytest.raises(FileOperationError, match="timeout"):
        fs.wait_for_file(tmp_path, timeout=0.1, poll_interval=0.05)


def test_wait_for_file_tolerates_stat_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = _write(tmp_path / "a.csv")
    monkeypatch.setattr(fs, "_wait_candidates", lambda base, pattern, newer: [file.with_name("x")])
    with pytest.raises(FileOperationError, match="timeout"):
        fs.wait_for_file(tmp_path, timeout=0.1, poll_interval=0.05)


def test_is_file_locked_free_and_missing(tmp_path: Path) -> None:
    file = _write(tmp_path / "livre.txt")
    assert fs.is_file_locked(file) is False
    assert fs.is_file_locked(tmp_path / "nao.txt") is False


def test_is_file_locked_other_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = _write(tmp_path / "a.txt")

    def boom(src: object, dst: object) -> None:
        raise OSError(22, "Outro")

    monkeypatch.setattr(fs.os, "rename", boom)
    assert fs.is_file_locked(file) is False


@pytest.mark.windows
def test_is_file_locked_while_open_on_windows(tmp_path: Path) -> None:
    file = _write(tmp_path / "aberto.xlsx")
    with file.open("rb"):
        assert fs.is_file_locked(file) is True
    assert fs.is_file_locked(file) is False


# --- hash, tamanho e nomes ---------------------------------------------------------------


def test_file_hash(tmp_path: Path) -> None:
    file = tmp_path / "dados.bin"
    file.write_bytes(b"abc" * 1000)
    assert fs.file_hash(file) == hashlib.sha256(b"abc" * 1000).hexdigest()
    assert fs.file_hash(file, "md5", chunk_size=7) == hashlib.md5(b"abc" * 1000).hexdigest()
    with pytest.raises(FileOperationError, match="Algoritmo de hash desconhecido"):
        fs.file_hash(file, "nao-existe")
    with pytest.raises(FileOperationError, match="Arquivo não encontrado"):
        fs.file_hash(tmp_path / "nao.bin")


def test_file_hash_wraps_read_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = _write(tmp_path / "a.txt")

    def boom(self: Path, *args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "open", boom)
    with pytest.raises(FileOperationError, match="Falha ao ler"):
        fs.file_hash(file)


def test_get_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "a.bin").write_bytes(b"12345")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.bin").write_bytes(b"123")
    assert fs.get_size(tmp_path / "a.bin") == 5
    assert fs.get_size(tmp_path) == 8
    with pytest.raises(FileOperationError, match="Caminho não encontrado"):
        fs.get_size(tmp_path / "nao")

    def boom(self: Path, pattern: str) -> list[Path]:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "rglob", boom)
    with pytest.raises(FileOperationError, match="Falha ao calcular"):
        fs.get_size(tmp_path)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("rel:2026/11*?.pdf", "rel_2026_11__.pdf"),
        ("CON", "_CON"),
        ("nul.txt", "_nul.txt"),
        ("lpt9.tar.gz", "_lpt9.tar.gz"),
        ("CONSOLE.txt", "CONSOLE.txt"),
        ('a<b>c"d|e\\f', "a_b_c_d_e_f"),
        ("linha\ttab\nquebra", "linha_tab_quebra"),
        ("final. . ", "final"),
        ("", "arquivo"),
        (" .. ", "arquivo"),
        ("Relatório 11/2026.xlsx", "Relatório 11_2026.xlsx"),
    ],
)
def test_safe_filename(name: str, expected: str) -> None:
    assert fs.safe_filename(name) == expected


def test_safe_filename_replacement_and_truncation() -> None:
    assert fs.safe_filename("a:b", replacement="-") == "a-b"
    truncated = fs.safe_filename("x" * 300 + ".pdf", max_length=50)
    assert truncated == "x" * 46 + ".pdf"
    assert fs.safe_filename("abc." + "y" * 20, max_length=10) == "abc.yyyyyy"


def test_unique_path(tmp_path: Path) -> None:
    target = tmp_path / "relatorio.pdf"
    assert fs.unique_path(target) == target
    _write(target)
    assert fs.unique_path(target) == tmp_path / "relatorio (1).pdf"
    _write(tmp_path / "relatorio (1).pdf")
    assert fs.unique_path(target) == tmp_path / "relatorio (2).pdf"


# --- temp_dir ---------------------------------------------------------------------------


def test_temp_dir_is_created_and_removed(tmp_path: Path) -> None:
    with fs.temp_dir(prefix="teste_", base_dir=tmp_path / "base") as created:
        assert created.is_dir() and created.is_absolute()
        assert created.name.startswith("teste_")
        _read_only(_write(created / "a.txt"))
    assert not created.exists()


def test_temp_dir_removal_failure_is_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path / "logs", console=False)

    def fail(path: object, *, missing_ok: bool = True) -> bool:
        raise FileOperationError("bloqueado")

    monkeypatch.setattr(fs, "delete_dir", fail)
    with fs.temp_dir(base_dir=tmp_path / "base") as created:
        pass
    assert created.exists()
    lines = read_log_lines(tmp_path / "logs")
    assert any("[WARNING]" in line and "bloqueado" in line for line in lines)


def test_temp_dir_creation_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(**kwargs: object) -> str:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(fs.tempfile, "mkdtemp", boom)
    with (
        pytest.raises(FileOperationError, match="diretório temporário"),
        fs.temp_dir(base_dir=tmp_path),
    ):
        pass


# --- caminhos longos (RNF-008) ----------------------------------------------------------


def _long_path(base: Path, total: int = 300) -> Path:
    path = base
    while len(str(path)) < total:
        path = path / ("d" * 40)
    return path


def test_long_path_failure_includes_registry_instruction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fs, "_long_paths_enabled", lambda: False)

    def boom(self: Path, *args: object, **kwargs: object) -> None:
        raise FileNotFoundError(3, "O sistema não pode encontrar o caminho especificado")

    monkeypatch.setattr(Path, "mkdir", boom)
    with pytest.raises(FileOperationError, match="LongPathsEnabled") as info:
        fs.ensure_dir(_long_path(tmp_path))
    assert r"HKLM\SYSTEM\CurrentControlSet\Control\FileSystem\LongPathsEnabled" in str(info.value)

    with pytest.raises(FileOperationError, match="LongPathsEnabled"):
        fs.delete_file(_long_path(tmp_path) / "a.txt", missing_ok=False)


def test_short_path_failure_has_no_long_path_instruction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fs, "_long_paths_enabled", lambda: False)
    with pytest.raises(FileOperationError) as info:
        fs.delete_file(tmp_path / "a.txt", missing_ok=False)
    assert "LongPathsEnabled" not in str(info.value)


def test_long_paths_enabled_outside_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fs.sys, "platform", "linux")
    assert fs._long_paths_enabled() is True


@pytest.mark.windows
def test_long_paths_enabled_reads_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    import winreg

    assert isinstance(fs._long_paths_enabled(), bool)

    def missing(*args: object) -> None:
        raise FileNotFoundError(2, "Chave inexistente")

    monkeypatch.setattr(winreg, "OpenKey", missing)
    assert fs._long_paths_enabled() is False


@pytest.mark.windows
def test_path_with_300_characters(tmp_path: Path) -> None:
    deep = _long_path(tmp_path)
    assert len(str(deep)) >= 300
    if not fs._long_paths_enabled():
        with pytest.raises(FileOperationError, match="LongPathsEnabled"):
            fs.ensure_dir(deep)
        return

    fs.ensure_dir(deep)
    written = fs.atomic_write_text(deep / "arquivo.txt", "ação")
    copied = fs.copy_file(written, deep / "copia.txt")
    assert copied.read_text(encoding="utf-8") == "ação"
    assert fs.file_hash(copied) == fs.file_hash(written)
    assert fs.delete_dir(tmp_path / ("d" * 40)) is True
