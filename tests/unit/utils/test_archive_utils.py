"""Testes de `utils/archive_utils.py` (RF-038), com ZIP/TAR maliciosos gerados em fixture."""

from __future__ import annotations

import io
import struct
import tarfile
import zipfile
import zlib
from pathlib import Path

import pytest

from rpa_3003.core.exceptions import ArchiveError, FileOperationError, UnsafeArchiveError
from rpa_3003.utils import archive_utils, filesystem_utils


def _tree(root: Path) -> Path:
    """Diretório `origem` com 3 arquivos (um em subdiretório) e um diretório vazio."""
    base = root / "origem"
    (base / "sub").mkdir(parents=True)
    (base / "vazio").mkdir()
    (base / "a.txt").write_text("a", encoding="utf-8")
    (base / "b.csv").write_text("b", encoding="utf-8")
    (base / "sub" / "c.txt").write_text("c", encoding="utf-8")
    return base


def _zip_with(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def _zipcrypto_zip(path: Path, name: str, data: bytes, password: bytes) -> Path:
    """ZIP com um membro STORED cifrado com ZipCrypto (o zipfile só sabe decifrar)."""
    crc = zlib.crc32(data)
    keys = [0x12345678, 0x23456789, 0x34567890]

    def crc_byte(value: int, byte: int) -> int:
        return zlib.crc32(bytes([byte]), value ^ 0xFFFFFFFF) ^ 0xFFFFFFFF

    def update(byte: int) -> None:
        keys[0] = crc_byte(keys[0], byte)
        keys[1] = ((keys[1] + (keys[0] & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
        keys[2] = crc_byte(keys[2], keys[1] >> 24)

    for byte in password:
        update(byte)
    payload = bytearray()
    for byte in bytes(11) + bytes([crc >> 24]) + data:  # cabeçalho de 12 bytes + dados
        temp = keys[2] | 2
        payload.append(byte ^ (((temp * (temp ^ 1)) >> 8) & 0xFF))
        update(byte)

    encoded = name.encode()
    sizes = (crc, len(payload), len(data), len(encoded))
    local = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 1, 0, 0, 0x21, *sizes, 0)
    local += encoded + bytes(payload)
    central = struct.pack(
        "<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 1, 0, 0, 0x21, *sizes, 0, 0, 0, 0, 0, 0
    )
    central += encoded
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(central), len(local), 0)
    path.write_bytes(local + central + end)
    return path


def _tar_with(path: Path, members: list[tarfile.TarInfo], mode: str = "w") -> Path:
    with tarfile.open(path, mode) as archive:  # type: ignore[call-overload]
        for member in members:
            if member.isreg():
                archive.addfile(member, io.BytesIO(b"x" * member.size))
            else:
                archive.addfile(member)
    return path


def _file_info(name: str, size: int = 1) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.size = size
    return info


# --- create_zip / list_zip ---------------------------------------------------------------


def test_create_zip_of_directory_lists_relative_names_with_slash(tmp_path: Path) -> None:
    source = tmp_path / "dados"
    (source / "sub").mkdir(parents=True)
    for relative in ("a.txt", "b.txt", "sub/c.txt"):
        (source / relative).write_text("x", encoding="utf-8")

    created = archive_utils.create_zip(source, tmp_path / "out" / "dados.zip")

    assert created == tmp_path / "out" / "dados.zip" and created.is_absolute()
    assert archive_utils.list_zip(created) == ["dados/a.txt", "dados/b.txt", "dados/sub/c.txt"]


def test_create_zip_empty_dirs_base_dir_and_multiple_sources(tmp_path: Path) -> None:
    base = _tree(tmp_path)
    extra = tmp_path / "extra.txt"
    extra.write_text("e", encoding="utf-8")

    created = archive_utils.create_zip([base, extra], tmp_path / "a.zip", base_dir=tmp_path)

    assert archive_utils.list_zip(created) == [
        "origem/a.txt",
        "origem/b.csv",
        "origem/sub/c.txt",
        "origem/vazio/",
        "extra.txt",
    ]
    only_children = archive_utils.create_zip(base, tmp_path / "b.zip", base_dir=base)
    assert "a.txt" in archive_utils.list_zip(only_children)


def test_create_zip_skips_itself_and_duplicates(tmp_path: Path) -> None:
    base = _tree(tmp_path)
    inside = base / "pacote.zip"
    inside.write_bytes(b"antigo")

    archive_utils.create_zip([base, base / "a.txt"], inside)

    names = archive_utils.list_zip(inside)
    assert "origem/pacote.zip" not in names
    assert names.count("origem/a.txt") == 1


@pytest.mark.parametrize("compression", ["stored", "deflated", "bzip2", "lzma"])
def test_create_zip_compressions(tmp_path: Path, compression: archive_utils.ZipCompression) -> None:
    created = archive_utils.create_zip(_tree(tmp_path), tmp_path / "a.zip", compression=compression)
    with zipfile.ZipFile(created) as archive:
        assert archive.testzip() is None
        assert (
            archive.getinfo("origem/a.txt").compress_type
            == {
                "stored": zipfile.ZIP_STORED,
                "deflated": zipfile.ZIP_DEFLATED,
                "bzip2": zipfile.ZIP_BZIP2,
                "lzma": zipfile.ZIP_LZMA,
            }[compression]
        )


def test_create_zip_utf8_names(tmp_path: Path) -> None:
    file = tmp_path / "relatório_ação.txt"
    file.write_text("x", encoding="utf-8")
    created = archive_utils.create_zip(file, tmp_path / "a.zip")
    with zipfile.ZipFile(created) as archive:
        info = archive.infolist()[0]
    assert info.filename == "relatório_ação.txt"
    assert info.flag_bits & 0x800  # flag UTF-8


def test_create_zip_errors(tmp_path: Path) -> None:
    base = _tree(tmp_path)
    with pytest.raises(ArchiveError, match="Compressão ZIP inválida"):
        archive_utils.create_zip(base, tmp_path / "a.zip", compression="rar")  # type: ignore[arg-type]
    with pytest.raises(ArchiveError, match="Fonte não encontrada"):
        archive_utils.create_zip(tmp_path / "nao", tmp_path / "a.zip")
    with pytest.raises(ArchiveError, match="fora de base_dir"):
        archive_utils.create_zip(base, tmp_path / "a.zip", base_dir=tmp_path / "outro")
    assert not (tmp_path / "a.zip").exists()


def test_create_zip_failure_keeps_previous_archive_and_no_temporary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = _tree(tmp_path)
    target = archive_utils.create_zip(base, tmp_path / "out" / "a.zip")
    before = target.read_bytes()

    def boom(self: zipfile.ZipFile, *args: object, **kwargs: object) -> None:
        raise OSError(28, "Sem espaço")

    monkeypatch.setattr(zipfile.ZipFile, "write", boom)
    with pytest.raises(ArchiveError, match="Sem espaço"):
        archive_utils.create_zip(base, target)
    assert target.read_bytes() == before
    assert [p.name for p in target.parent.iterdir()] == ["a.zip"]


def test_create_zip_output_parent_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(path: object) -> Path:
        raise FileOperationError("Acesso negado")

    monkeypatch.setattr(filesystem_utils, "ensure_dir", boom)
    with pytest.raises(ArchiveError, match="Acesso negado"):
        archive_utils.create_zip(_tree(tmp_path), tmp_path / "x" / "a.zip")


def test_list_zip_errors_and_metadata_encoding(tmp_path: Path) -> None:
    with pytest.raises(ArchiveError, match="não encontrado"):
        archive_utils.list_zip(tmp_path / "nao.zip")
    invalid = tmp_path / "invalido.zip"
    invalid.write_bytes(b"isto nao e um zip")
    with pytest.raises(ArchiveError, match="inválido ou corrompido"):
        archive_utils.list_zip(invalid)
    valid = _zip_with(tmp_path / "a.zip", {"a.txt": b"x"})
    assert archive_utils.list_zip(valid, metadata_encoding="cp850") == ["a.txt"]
    with pytest.raises(ArchiveError, match="Falha ao ler"):
        archive_utils.list_zip(valid, metadata_encoding="nao-existe")


# --- add_to_zip -------------------------------------------------------------------------


def test_add_to_zip(tmp_path: Path) -> None:
    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    first.write_text("a", encoding="utf-8")
    second.write_text("b", encoding="utf-8")

    target = archive_utils.add_to_zip(tmp_path / "novo.zip", [first])
    archive_utils.add_to_zip(target, [second], arc_dir="\\docs\\2026/")

    assert archive_utils.list_zip(target) == ["a.txt", "docs/2026/b.txt"]


def test_add_to_zip_errors(tmp_path: Path) -> None:
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")
    target = archive_utils.add_to_zip(tmp_path / "z.zip", [file])

    with pytest.raises(ArchiveError, match=r"Membro já existente no ZIP: a\.txt"):
        archive_utils.add_to_zip(target, [file])
    other = tmp_path / "outro" / "a.txt"
    other.parent.mkdir()
    other.write_text("b", encoding="utf-8")
    with pytest.raises(ArchiveError, match="Membro já existente"):
        archive_utils.add_to_zip(tmp_path / "novo.zip", [file, other])
    with pytest.raises(ArchiveError, match="Arquivo não encontrado"):
        archive_utils.add_to_zip(target, [tmp_path / "nao.txt"])
    invalid = tmp_path / "invalido.zip"
    invalid.write_bytes(b"lixo" * 10)
    with pytest.raises(ArchiveError, match="inválido ou corrompido"):
        archive_utils.add_to_zip(invalid, [file])
    assert invalid.read_bytes() == b"lixo" * 10  # nada acrescentado ao arquivo


def test_add_to_zip_corrupted_zip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")
    target = _zip_with(tmp_path / "z.zip", {"x.txt": b"x"})

    def corrupted(self: zipfile.ZipFile) -> list[str]:
        raise zipfile.BadZipFile("diretório central corrompido")

    monkeypatch.setattr(zipfile.ZipFile, "namelist", corrupted)
    with pytest.raises(ArchiveError, match="inválido ou corrompido"):
        archive_utils.add_to_zip(target, [file])


def test_add_to_zip_write_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / "a.txt"
    file.write_text("a", encoding="utf-8")

    def boom(self: zipfile.ZipFile, *args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(zipfile.ZipFile, "write", boom)
    with pytest.raises(ArchiveError, match="Acesso negado"):
        archive_utils.add_to_zip(tmp_path / "z.zip", [file])


# --- extract_zip ------------------------------------------------------------------------


def test_extract_zip_rejects_path_traversal_and_writes_nothing(tmp_path: Path) -> None:
    malicious = _zip_with(
        tmp_path / "malicioso.zip", {"ok.txt": b"seguro", "../../evil.txt": b"mal"}
    )
    dest = tmp_path / "a" / "b" / "destino"

    with pytest.raises(UnsafeArchiveError, match=r"\.\./\.\./evil\.txt") as info:
        archive_utils.extract_zip(malicious, dest)

    assert info.value.context == {"membro": "../../evil.txt"}
    assert not (tmp_path / "evil.txt").exists()
    assert not (tmp_path / "a" / "evil.txt").exists()
    assert list(dest.iterdir()) == []  # validação antes de gravar o primeiro membro


@pytest.mark.parametrize(
    "name",
    [
        "/etc/passwd",
        "C:/Windows/evil.txt",
        "C:evil.txt",
        "..\\evil.txt",
        "a/../../x.txt",
        "a.txt:ads",
    ],
)
def test_extract_zip_rejects_unsafe_names(tmp_path: Path, name: str) -> None:
    malicious = _zip_with(tmp_path / "m.zip", {name: b"x"})
    with pytest.raises(UnsafeArchiveError):
        archive_utils.extract_zip(malicious, tmp_path / "destino")


def test_extract_zip_rejects_resolved_path_outside_destination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _zip_with(tmp_path / "a.zip", {"link/arquivo.txt": b"x"})
    dest = tmp_path / "destino"
    real_resolve = Path.resolve

    def fake_resolve(self: Path, strict: bool = False) -> Path:  # simula link para fora
        if self.name == "arquivo.txt":
            return tmp_path / "fora" / "arquivo.txt"
        return real_resolve(self, strict)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    with pytest.raises(UnsafeArchiveError, match="destino fora"):
        archive_utils.extract_zip(archive, dest)


def test_extract_zip_returns_files_and_creates_dirs(tmp_path: Path) -> None:
    created = archive_utils.create_zip(_tree(tmp_path), tmp_path / "a.zip")
    dest = tmp_path / "destino"

    extracted = archive_utils.extract_zip(created, dest)

    assert extracted == [
        dest / "origem" / "a.txt",
        dest / "origem" / "b.csv",
        dest / "origem" / "sub" / "c.txt",
    ]
    assert (dest / "origem" / "vazio").is_dir()
    assert (dest / "origem" / "sub" / "c.txt").read_text(encoding="utf-8") == "c"


def test_extract_zip_members_subset(tmp_path: Path) -> None:
    archive = _zip_with(tmp_path / "a.zip", {"a.txt": b"a", "./b.txt": b"b"})
    assert archive_utils.extract_zip(archive, tmp_path / "d", members=["./b.txt"]) == [
        tmp_path / "d" / "b.txt"
    ]
    with pytest.raises(ArchiveError, match="inexistente") as info:
        archive_utils.extract_zip(archive, tmp_path / "d", members=["c.txt"])
    assert info.value.context == {"membros": ["c.txt"]}


def test_extract_zip_with_zipcrypto_password(tmp_path: Path) -> None:
    protected = _zipcrypto_zip(tmp_path / "senha.zip", "segredo.txt", b"conteudo", b"senha123")

    extracted = archive_utils.extract_zip(protected, tmp_path / "ok", password="senha123")

    assert [p.read_bytes() for p in extracted] == [b"conteudo"]
    with pytest.raises(ArchiveError, match="Senha do ZIP ausente ou incorreta"):
        archive_utils.extract_zip(protected, tmp_path / "errada", password="errada")
    with pytest.raises(ArchiveError, match="Senha do ZIP ausente ou incorreta"):
        archive_utils.extract_zip(protected, tmp_path / "sem")


def test_extract_zip_invalid_and_missing(tmp_path: Path) -> None:
    invalid = tmp_path / "invalido.zip"
    invalid.write_bytes(b"PK\x03\x04 lixo")
    with pytest.raises(ArchiveError, match="inválido ou corrompido"):
        archive_utils.extract_zip(invalid, tmp_path / "d")
    with pytest.raises(ArchiveError, match="não encontrado"):
        archive_utils.extract_zip(tmp_path / "nao.zip", tmp_path / "d")


def test_extract_zip_decompression_and_write_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive = _zip_with(tmp_path / "a.zip", {"a.txt": b"x"})

    def unsupported(self: zipfile.ZipFile, *args: object, **kwargs: object) -> None:
        raise NotImplementedError("método de compressão não suportado")

    monkeypatch.setattr(zipfile.ZipFile, "open", unsupported)
    with pytest.raises(ArchiveError, match="Falha ao descompactar"):
        archive_utils.extract_zip(archive, tmp_path / "d")

    def denied(self: zipfile.ZipFile, *args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(zipfile.ZipFile, "open", denied)
    with pytest.raises(ArchiveError, match="Falha ao extrair"):
        archive_utils.extract_zip(archive, tmp_path / "d")


def test_extract_zip_destination_error(tmp_path: Path) -> None:
    blocker = tmp_path / "arquivo"
    blocker.write_text("x", encoding="utf-8")
    archive = _zip_with(tmp_path / "a.zip", {"a.txt": b"x"})
    with pytest.raises(ArchiveError, match="não é um diretório") as info:
        archive_utils.extract_zip(archive, blocker)
    assert isinstance(info.value.__cause__, FileOperationError)


# --- TAR --------------------------------------------------------------------------------


def test_extract_tar_rejects_absolute_symlink(tmp_path: Path) -> None:
    link = tarfile.TarInfo("atalho")
    link.type = tarfile.SYMTYPE
    link.linkname = str(tmp_path / "fora.txt")  # absoluto em qualquer sistema
    malicious = _tar_with(tmp_path / "malicioso.tar", [_file_info("ok.txt"), link])
    dest = tmp_path / "destino"

    with pytest.raises(UnsafeArchiveError, match="atalho") as info:
        archive_utils.extract_tar(malicious, dest)

    assert isinstance(info.value.__cause__, tarfile.FilterError)
    assert list(dest.iterdir()) == []  # filtro aplicado antes de extrair qualquer membro


def test_extract_tar_rejects_traversal_and_devices(tmp_path: Path) -> None:
    traversal = _tar_with(tmp_path / "t.tar", [_file_info("../../evil.txt")])
    with pytest.raises(UnsafeArchiveError, match="evil"):
        archive_utils.extract_tar(traversal, tmp_path / "d1")
    assert not (tmp_path / "evil.txt").exists()

    fifo = tarfile.TarInfo("fila")
    fifo.type = tarfile.FIFOTYPE
    device = _tar_with(tmp_path / "f.tar", [fifo])
    with pytest.raises(UnsafeArchiveError):
        archive_utils.extract_tar(device, tmp_path / "d2")


def test_extract_tar_strips_leading_slash(tmp_path: Path) -> None:
    archive = _tar_with(tmp_path / "abs.tar", [_file_info("/abs/arquivo.txt", 3)])
    extracted = archive_utils.extract_tar(archive, tmp_path / "d")
    assert extracted == [tmp_path / "d" / "abs" / "arquivo.txt"]
    assert extracted[0].read_bytes() == b"xxx"


@pytest.mark.parametrize("compression", ["", "gz", "bz2", "xz"])
def test_create_list_extract_tar(tmp_path: Path, compression: archive_utils.TarCompression) -> None:
    created = archive_utils.create_tar(
        _tree(tmp_path), tmp_path / "out" / "a.tar", compression=compression
    )
    assert created.is_absolute()
    assert archive_utils.list_tar(created) == [
        "origem/a.txt",
        "origem/b.csv",
        "origem/sub/c.txt",
        "origem/vazio",
    ]
    dest = tmp_path / "destino"
    extracted = archive_utils.extract_tar(created, dest)
    assert extracted == [
        dest / "origem" / "a.txt",
        dest / "origem" / "b.csv",
        dest / "origem" / "sub" / "c.txt",
    ]
    assert (dest / "origem" / "vazio").is_dir()


def test_extract_tar_members_subset(tmp_path: Path) -> None:
    created = archive_utils.create_tar(_tree(tmp_path), tmp_path / "a.tar.gz")
    dest = tmp_path / "d"
    assert archive_utils.extract_tar(created, dest, members=["origem/b.csv"]) == [
        dest / "origem" / "b.csv"
    ]
    with pytest.raises(ArchiveError, match="inexistente"):
        archive_utils.extract_tar(created, dest, members=["nao.txt"])


def test_tar_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ArchiveError, match="Compressão TAR inválida"):
        archive_utils.create_tar(tmp_path, tmp_path / "a.tar", compression="zst")  # type: ignore[arg-type]
    invalid = tmp_path / "invalido.tar"
    invalid.write_bytes(b"isto nao e um tar")
    with pytest.raises(ArchiveError, match="TAR inválido"):
        archive_utils.list_tar(invalid)
    with pytest.raises(ArchiveError, match="TAR inválido"):
        archive_utils.extract_tar(invalid, tmp_path / "d")
    with pytest.raises(ArchiveError, match="não encontrado"):
        archive_utils.list_tar(tmp_path / "nao.tar")

    valid = archive_utils.create_tar(_tree(tmp_path), tmp_path / "ok.tar")

    def denied(*args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(tarfile.TarFile, "extractall", denied)
    with pytest.raises(ArchiveError, match="Falha ao extrair"):
        archive_utils.extract_tar(valid, tmp_path / "d")
    monkeypatch.setattr(tarfile, "open", denied)
    with pytest.raises(ArchiveError, match="Falha ao ler"):
        archive_utils.list_tar(valid)


# --- detect_archive_type / extract_archive ----------------------------------------------


def test_detect_archive_type_by_content(tmp_path: Path) -> None:
    base = _tree(tmp_path)
    zip_without_extension = tmp_path / "retorno_banco"
    archive_utils.create_zip(base, zip_without_extension)
    tar_named_zip = archive_utils.create_tar(base, tmp_path / "enganoso.zip")
    text = tmp_path / "texto.zip"
    text.write_text("não sou compactado", encoding="utf-8")

    assert archive_utils.detect_archive_type(zip_without_extension) == "zip"
    assert archive_utils.detect_archive_type(tar_named_zip) == "tar"
    assert archive_utils.detect_archive_type(text) is None
    with pytest.raises(ArchiveError, match="não encontrado"):
        archive_utils.detect_archive_type(tmp_path / "nao")


def test_detect_archive_type_read_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    file = tmp_path / "a.bin"
    file.write_bytes(b"x")

    def denied(name: object) -> bool:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(tarfile, "is_tarfile", denied)
    with pytest.raises(ArchiveError, match="Acesso negado"):
        archive_utils.detect_archive_type(file)


def test_extract_archive_dispatch(tmp_path: Path) -> None:
    base = _tree(tmp_path)
    zipped = archive_utils.create_zip(base, tmp_path / "a.zip")
    tarred = archive_utils.create_tar(base, tmp_path / "a.tgz")
    protected = _zipcrypto_zip(tmp_path / "s.zip", "s.txt", b"ok", b"senha")
    text = tmp_path / "texto.txt"
    text.write_text("x", encoding="utf-8")

    assert len(archive_utils.extract_archive(zipped, tmp_path / "z")) == 3
    assert len(archive_utils.extract_archive(tarred, tmp_path / "t")) == 3
    assert archive_utils.extract_archive(protected, tmp_path / "s", password="senha") == [
        tmp_path / "s" / "s.txt"
    ]
    with pytest.raises(ArchiveError, match="não reconhecido"):
        archive_utils.extract_archive(text, tmp_path / "x")
