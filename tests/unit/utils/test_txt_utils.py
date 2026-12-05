"""Testes de `utils/txt_utils.py` (RF-035)."""

from __future__ import annotations

import codecs
from pathlib import Path

import pytest

from rpa_3003.core.exceptions import FileOperationError, TextFileError
from rpa_3003.utils import filesystem_utils, txt_utils


def test_read_text_cp1252_file(tmp_path: Path) -> None:
    file = tmp_path / "legado.txt"
    file.write_bytes("ação".encode("cp1252"))
    assert txt_utils.read_text(file) == "ação"


def test_detect_encoding_utf8_bom(tmp_path: Path) -> None:
    file = tmp_path / "bom.txt"
    file.write_bytes(codecs.BOM_UTF8 + "ação".encode())
    assert txt_utils.detect_encoding(file) == "utf-8-sig"
    assert txt_utils.read_text(file) == "ação"


@pytest.mark.parametrize("codec", ["utf-16-le", "utf-16-be"])
def test_detect_encoding_utf16_bom(tmp_path: Path, codec: str) -> None:
    file = tmp_path / "u16.txt"
    bom = codecs.BOM_UTF16_LE if codec.endswith("le") else codecs.BOM_UTF16_BE
    file.write_bytes(bom + "ação".encode(codec))
    assert txt_utils.detect_encoding(file) == "utf-16"
    assert txt_utils.read_text(file) == "ação"


def test_detect_encoding_fallback_chain(tmp_path: Path) -> None:
    utf8 = tmp_path / "utf8.txt"
    utf8.write_bytes("ação".encode())
    latin = tmp_path / "latin.txt"
    latin.write_bytes(b"\x81\x8d\x8f")  # indefinidos em cp1252, válidos em latin-1
    assert txt_utils.detect_encoding(utf8) == "utf-8"
    assert txt_utils.detect_encoding(latin) == "latin-1"
    assert txt_utils.detect_encoding(latin, candidates=("utf-8", "cp1252", "latin-1")) == (
        "latin-1"
    )


def test_detect_encoding_errors(tmp_path: Path) -> None:
    file = tmp_path / "a.txt"
    file.write_bytes(b"\xe7")  # inválido em utf-8 e em ascii
    with pytest.raises(TextFileError, match="Nenhum encoding") as info:
        txt_utils.detect_encoding(file, candidates=("utf-8", "ascii"))
    assert info.value.context == {"candidatos": ["utf-8", "ascii"]}
    with pytest.raises(TextFileError, match="Encoding desconhecido"):
        txt_utils.detect_encoding(file, candidates=("nao-existe",))
    with pytest.raises(TextFileError, match="Arquivo não encontrado"):
        txt_utils.detect_encoding(tmp_path / "nao.txt")


def test_read_text_wraps_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self: Path) -> bytes:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "read_bytes", boom)
    with pytest.raises(TextFileError, match="Acesso negado") as info:
        txt_utils.read_text(tmp_path / "a.txt")
    assert isinstance(info.value.__cause__, PermissionError)


def test_read_text_with_explicit_encoding(tmp_path: Path) -> None:
    file = tmp_path / "a.txt"
    file.write_bytes("ação\r\nfim\r".encode("cp1252"))
    assert txt_utils.read_text(file, "cp1252") == "ação\nfim\n"
    with pytest.raises(TextFileError, match="como utf-8"):
        txt_utils.read_text(file, "utf-8")
    with pytest.raises(TextFileError, match="Encoding desconhecido"):
        txt_utils.read_text(file, "nao-existe")


def test_read_lines_options(tmp_path: Path) -> None:
    file = tmp_path / "contas.txt"
    file.write_bytes(b"  001  \r\n\r\n002\n   \n003\n")
    assert txt_utils.read_lines(file) == ["001", "", "002", "", "003"]
    assert txt_utils.read_lines(file, skip_empty=True) == ["001", "002", "003"]
    assert txt_utils.read_lines(file, strip=False) == ["  001  ", "", "002", "   ", "003"]
    assert txt_utils.read_lines(file, strip=False, skip_empty=True) == [
        "  001  ",
        "002",
        "   ",
        "003",
    ]
    empty = tmp_path / "vazio.txt"
    empty.write_bytes(b"")
    assert txt_utils.read_lines(empty) == [""]
    assert txt_utils.read_lines(empty, skip_empty=True) == []


def test_write_text_atomic_and_direct(tmp_path: Path) -> None:
    atomic = txt_utils.write_text(tmp_path / "a" / "x.txt", "ação\r\nfim")
    direct = txt_utils.write_text(tmp_path / "b" / "y.txt", "ação\r\nfim", atomic=False)
    assert atomic.is_absolute() and direct.is_absolute()
    assert atomic.read_bytes() == direct.read_bytes() == "ação\nfim".encode()
    txt_utils.write_text(direct, "ação", encoding="cp1252", atomic=False)
    assert direct.read_bytes() == "ação".encode("cp1252")


@pytest.mark.parametrize("atomic", [True, False])
def test_write_text_encoding_errors(tmp_path: Path, atomic: bool) -> None:
    with pytest.raises(TextFileError, match="Encoding desconhecido"):
        txt_utils.write_text(tmp_path / "a.txt", "x", encoding="nao-existe", atomic=atomic)
    with pytest.raises(TextFileError, match="não representável") as info:
        txt_utils.write_text(tmp_path / "a.txt", "€", encoding="latin-1", atomic=atomic)
    assert info.value.__cause__ is not None


def test_write_text_direct_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self: Path, data: bytes) -> int:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "write_bytes", boom)
    with pytest.raises(TextFileError, match="Falha ao gravar"):
        txt_utils.write_text(tmp_path / "a.txt", "x", atomic=False)


def test_write_text_parent_is_a_file(tmp_path: Path) -> None:
    blocker = tmp_path / "arquivo"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(TextFileError, match="não é um diretório") as info:
        txt_utils.write_text(blocker / "a.txt", "x", atomic=False)
    assert isinstance(info.value.__cause__, FileOperationError)


def test_write_lines(tmp_path: Path) -> None:
    target = txt_utils.write_lines(tmp_path / "out.txt", (s.upper() for s in ["a", "b"]))
    assert target.read_bytes() == b"A\nB\n"
    txt_utils.write_lines(target, [], atomic=False)
    assert target.read_bytes() == b""


def test_append_text(tmp_path: Path) -> None:
    target = tmp_path / "novo" / "log.txt"
    assert txt_utils.append_text(target, "a\r\n") == target
    txt_utils.append_text(target, "b\n")
    assert target.read_bytes() == b"a\nb\n"


def test_append_text_utf8_sig_writes_bom_once(tmp_path: Path) -> None:
    target = tmp_path / "bom.txt"
    txt_utils.append_text(target, "a\n", encoding="utf-8-sig")
    txt_utils.append_text(target, "b\n", encoding="utf-8-sig")
    assert target.read_bytes() == codecs.BOM_UTF8 + b"a\nb\n"


def test_append_text_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(TextFileError, match="Encoding desconhecido"):
        txt_utils.append_text(tmp_path / "a.txt", "x", encoding="nao-existe")
    with pytest.raises(TextFileError, match="não representável"):
        txt_utils.append_text(tmp_path / "a.txt", "€", encoding="latin-1")

    def boom(self: Path, *args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "open", boom)
    with pytest.raises(TextFileError, match="Falha ao gravar"):
        txt_utils.append_text(tmp_path / "a.txt", "x")


def test_replace_in_file_counts_replacements(tmp_path: Path) -> None:
    file = tmp_path / "a.txt"
    file.write_text("a-a-a", encoding="utf-8")
    assert txt_utils.replace_in_file(file, "a", "b") == 3
    assert file.read_text(encoding="utf-8") == "b-b-b"


def test_replace_in_file_preserves_encoding_and_newlines(tmp_path: Path) -> None:
    file = tmp_path / "legado.txt"
    file.write_bytes("ação\r\nação\r\n".encode("cp1252"))
    assert txt_utils.replace_in_file(file, "ação", "operação", count=1) == 1
    assert file.read_bytes() == "operação\r\nação\r\n".encode("cp1252")

    bom = tmp_path / "bom.txt"
    bom.write_bytes(codecs.BOM_UTF8 + b"x y x")
    assert txt_utils.replace_in_file(bom, "x", "z") == 2
    assert bom.read_bytes() == codecs.BOM_UTF8 + b"z y z"


def test_replace_in_file_without_matches_does_not_rewrite(tmp_path: Path) -> None:
    file = tmp_path / "a.txt"
    file.write_text("abc", encoding="utf-8")
    before = file.stat().st_mtime_ns
    assert txt_utils.replace_in_file(file, "zzz", "y") == 0
    assert txt_utils.replace_in_file(file, "a", "y", count=0) == 0
    assert file.stat().st_mtime_ns == before


def test_replace_in_file_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / "a.txt"
    file.write_text("abc", encoding="utf-8")
    with pytest.raises(TextFileError, match="não pode ser vazio"):
        txt_utils.replace_in_file(file, "", "x")
    with pytest.raises(TextFileError, match="Arquivo não encontrado"):
        txt_utils.replace_in_file(tmp_path / "nao.txt", "a", "b")

    def boom(*args: object, **kwargs: object) -> Path:
        raise FileOperationError("Falha ao gravar")

    monkeypatch.setattr(filesystem_utils, "atomic_write_text", boom)
    with pytest.raises(TextFileError, match="Falha ao gravar"):
        txt_utils.replace_in_file(file, "a", "b")
