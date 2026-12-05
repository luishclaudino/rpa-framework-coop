"""Testes de `utils/csv_utils.py` (RF-037)."""

from __future__ import annotations

import codecs
import csv
from pathlib import Path

import pytest

from rpa_3003.core.exceptions import CsvError, FileOperationError
from rpa_3003.utils import csv_utils, filesystem_utils


def test_write_and_read_csv_round_trip_with_bom(tmp_path: Path) -> None:
    target = csv_utils.write_csv(tmp_path / "out" / "a.csv", [{"a": 1, "b": "ç"}])
    assert target.is_absolute()
    assert target.read_bytes().startswith(codecs.BOM_UTF8)
    assert target.read_bytes() == codecs.BOM_UTF8 + "a;b\r\n1;ç\r\n".encode()
    assert csv_utils.read_csv(target) == [{"a": "1", "b": "ç"}]


def test_append_csv_writes_header_once(tmp_path: Path) -> None:
    target = tmp_path / "novo" / "log.csv"
    csv_utils.append_csv(target, [{"id": 1, "status": "OK"}], fieldnames=["id", "status"])
    csv_utils.append_csv(target, [{"id": 2}], fieldnames=["id", "status"])

    raw = target.read_bytes()
    assert raw.count(codecs.BOM_UTF8) == 1 and raw.startswith(codecs.BOM_UTF8)
    assert raw.decode("utf-8-sig").count("id;status") == 1
    assert csv_utils.read_csv(target) == [
        {"id": "1", "status": "OK"},
        {"id": "2", "status": ""},
    ]


def test_append_csv_on_empty_file_writes_header(tmp_path: Path) -> None:
    target = tmp_path / "vazio.csv"
    target.write_bytes(b"")
    csv_utils.append_csv(target, [{"a": "x"}], fieldnames=["a"], encoding="utf-8")
    assert target.read_bytes() == b"a\r\nx\r\n"


def test_append_csv_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(CsvError, match="fora do cabeçalho"):
        csv_utils.append_csv(tmp_path / "a.csv", [{"a": 1, "z": 2}], fieldnames=["a"])
    assert not (tmp_path / "a.csv").exists()
    with pytest.raises(CsvError, match="Encoding desconhecido"):
        csv_utils.append_csv(tmp_path / "a.csv", [{"a": 1}], fieldnames=["a"], encoding="xx")
    with pytest.raises(CsvError, match="Falha ao gravar"):
        csv_utils.append_csv(tmp_path / "a.csv", [{"a": "€"}], fieldnames=["a"], encoding="latin-1")

    def boom(path: object) -> Path:
        raise FileOperationError("Acesso negado ao diretório")

    monkeypatch.setattr(filesystem_utils, "ensure_dir", boom)
    with pytest.raises(CsvError, match="Acesso negado"):
        csv_utils.append_csv(tmp_path / "b.csv", [], fieldnames=["a"])


def test_detect_delimiter(tmp_path: Path) -> None:
    comma = tmp_path / "virgula.csv"
    comma.write_text("a,b,c\n1,2,3\n4,5,6\n", encoding="utf-8")
    semicolon = tmp_path / "ponto_virgula.csv"
    semicolon.write_bytes(codecs.BOM_UTF8 + "nome;valor\nação;1,5\n".encode())
    tab = tmp_path / "tab.csv"
    tab.write_bytes(codecs.BOM_UTF16_LE + "a\tb\n1\t2\n".encode("utf-16-le"))

    assert csv_utils.detect_delimiter(comma) == ","
    assert csv_utils.detect_delimiter(semicolon) == ";"
    assert csv_utils.detect_delimiter(tab) == "\t"
    assert csv_utils.detect_delimiter(comma, encoding="cp1252") == ","


def test_detect_delimiter_fallbacks(tmp_path: Path) -> None:
    single = tmp_path / "uma_coluna.csv"
    single.write_text("cabecalho\nvalor\n", encoding="utf-8")
    first_line = tmp_path / "primeira_linha.csv"
    first_line.write_text("a|b\n", encoding="utf-8")
    empty = tmp_path / "vazio.csv"
    empty.write_bytes(b"")

    assert csv_utils.detect_delimiter(single) == csv_utils.DEFAULT_DELIMITER
    assert csv_utils.detect_delimiter(first_line, candidates="|") == "|"
    assert csv_utils.detect_delimiter(empty) == csv_utils.DEFAULT_DELIMITER


def test_detect_delimiter_uses_first_line_when_sniffer_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "a.csv"
    file.write_text("a|b|c;d\n", encoding="utf-8")

    def fail(self: csv.Sniffer, sample: str, delimiters: str | None = None) -> None:
        raise csv.Error("não determinado")

    monkeypatch.setattr(csv.Sniffer, "sniff", fail)
    assert csv_utils.detect_delimiter(file) == "|"


def test_detect_delimiter_errors(tmp_path: Path) -> None:
    with pytest.raises(CsvError, match="Arquivo não encontrado"):
        csv_utils.detect_delimiter(tmp_path / "nao.csv")
    file = tmp_path / "a.csv"
    file.write_text("a;b\n", encoding="utf-8")
    with pytest.raises(CsvError, match="Encoding desconhecido"):
        csv_utils.detect_delimiter(file, encoding="nao-existe")


def test_read_csv_strips_skips_empty_rows_and_pads(tmp_path: Path) -> None:
    file = tmp_path / "titulos.csv"
    file.write_text(
        " id ; status \n1;  PENDENTE \n;;\n\n2\n3;PAGO\n", encoding="utf-8-sig", newline=""
    )
    assert csv_utils.read_csv(file) == [
        {"id": "1", "status": "PENDENTE"},
        {"id": "2", "status": ""},
        {"id": "3", "status": "PAGO"},
    ]
    assert csv_utils.read_csv(file, strip_values=False)[0] == {"id": "1", "status": "  PENDENTE "}


def test_read_csv_other_delimiter_and_quotes(tmp_path: Path) -> None:
    file = tmp_path / "a.csv"
    file.write_text('nome,obs\n"Silva, Ana","linha 1\nlinha 2"\n', encoding="utf-8", newline="")
    assert csv_utils.read_csv(file, delimiter=",") == [
        {"nome": "Silva, Ana", "obs": "linha 1\nlinha 2"}
    ]


def test_read_csv_empty_file(tmp_path: Path) -> None:
    file = tmp_path / "vazio.csv"
    file.write_bytes(b"")
    assert csv_utils.read_csv(file) == []


def test_read_csv_errors(tmp_path: Path) -> None:
    with pytest.raises(CsvError, match="Arquivo não encontrado"):
        csv_utils.read_csv(tmp_path / "nao.csv")

    dup = tmp_path / "dup.csv"
    dup.write_text("a;b;a\n1;2;3\n", encoding="utf-8")
    with pytest.raises(CsvError, match="Cabeçalho duplicado") as info:
        csv_utils.read_csv(dup)
    assert info.value.context == {"colunas": ["a"]}

    extra = tmp_path / "extra.csv"
    extra.write_text("a;b\n1;2;3\n", encoding="utf-8")
    with pytest.raises(CsvError, match="mais colunas"):
        csv_utils.read_csv(extra)

    legacy = tmp_path / "legado.csv"
    legacy.write_bytes("nome\nação\n".encode("cp1252"))
    with pytest.raises(CsvError, match="encoding='cp1252'") as decode_info:
        csv_utils.read_csv(legacy)
    assert isinstance(decode_info.value.__cause__, UnicodeDecodeError)
    assert csv_utils.read_csv(legacy, encoding="cp1252") == [{"nome": "ação"}]

    with pytest.raises(CsvError, match="Encoding desconhecido"):
        csv_utils.read_csv(legacy, encoding="nao-existe")


def test_read_csv_malformed_and_os_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bad = tmp_path / "nulo.csv"
    bad.write_text('a\n"x\x00y"\n', encoding="utf-8")
    original_limit = csv.field_size_limit()
    csv.field_size_limit(2)
    try:
        with pytest.raises(CsvError, match="CSV malformado"):
            csv_utils.read_csv(bad)
    finally:
        csv.field_size_limit(original_limit)

    def boom(self: Path, *args: object, **kwargs: object) -> None:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "open", boom)
    with pytest.raises(CsvError, match=r"Falha ao ler .*Acesso negado"):
        csv_utils.read_csv(bad)


def test_iter_csv_is_lazy(tmp_path: Path) -> None:
    file = tmp_path / "a.csv"
    file.write_text("a;b\n 1 ;2\n3;4\n", encoding="utf-8")
    iterator = csv_utils.iter_csv(file)
    assert next(iterator) == {"a": "1", "b": "2"}
    assert list(iterator) == [{"a": "3", "b": "4"}]

    lazy_missing = csv_utils.iter_csv(tmp_path / "nao.csv")  # o erro só ocorre ao iterar
    with pytest.raises(CsvError, match="Arquivo não encontrado"):
        next(lazy_missing)


def test_read_csv_rows(tmp_path: Path) -> None:
    file = tmp_path / "a.csv"
    file.write_text("a;b\n\n 1 ;2\n", encoding="utf-8-sig")
    assert csv_utils.read_csv_rows(file) == [["a", "b"], [" 1 ", "2"]]
    with pytest.raises(CsvError, match="Arquivo não encontrado"):
        csv_utils.read_csv_rows(tmp_path / "nao.csv")


def test_write_csv_fieldnames_none_values_and_quotes(tmp_path: Path) -> None:
    rows = ({"b": None, "a": "x;y"}, {"a": 'diz "oi"'})
    target = csv_utils.write_csv(tmp_path / "a.csv", rows, encoding="utf-8")
    assert target.read_bytes() == b'b;a\r\n;"x;y"\r\n;"diz ""oi"""\r\n'

    explicit = csv_utils.write_csv(
        tmp_path / "b.csv", [{"a": 1}], fieldnames=["a", "b"], delimiter=",", encoding="utf-8"
    )
    assert explicit.read_bytes() == b"a,b\r\n1,\r\n"


def test_write_csv_empty_inputs(tmp_path: Path) -> None:
    header_only = csv_utils.write_csv(tmp_path / "h.csv", [], fieldnames=["a", "b"])
    assert header_only.read_bytes() == codecs.BOM_UTF8 + b"a;b\r\n"
    nothing = csv_utils.write_csv(tmp_path / "n.csv", [])  # sem colunas: vazio, sem BOM
    assert nothing.read_bytes() == b""


def test_write_csv_errors(tmp_path: Path) -> None:
    with pytest.raises(CsvError, match="Linha 2 tem chaves fora do cabeçalho: extra"):
        csv_utils.write_csv(tmp_path / "a.csv", [{"a": 1}, {"a": 2, "extra": 3}])
    assert not (tmp_path / "a.csv").exists()
    with pytest.raises(CsvError, match="fora do cabeçalho"):
        csv_utils.write_csv(tmp_path / "a.csv", [{"z": 1}], fieldnames=["a"])
    with pytest.raises(CsvError, match="não representável") as info:
        csv_utils.write_csv(tmp_path / "a.csv", [{"a": "€"}], encoding="latin-1")
    assert isinstance(info.value.__cause__, FileOperationError)


def test_write_csv_rows(tmp_path: Path) -> None:
    target = csv_utils.write_csv_rows(tmp_path / "r.csv", [["a", "b"], [1, None], ["x;y", 2.5]])
    assert target.read_bytes() == codecs.BOM_UTF8 + b'a;b\r\n1;\r\n"x;y";2.5\r\n'
    assert csv_utils.read_csv_rows(target) == [["a", "b"], ["1", ""], ["x;y", "2.5"]]
