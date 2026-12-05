"""Testes de `utils/pdf_utils.py` (RF-043); PDFs gerados em fixture com reportlab."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter

from rpa_3003.core.exceptions import FileOperationError, PdfError
from rpa_3003.utils import filesystem_utils, pdf_utils


@pytest.fixture
def table_pdf(tmp_path: Path) -> Path:
    """PDF de 2 páginas com uma tabela com bordas em cada uma."""
    from reportlab.lib import colors
    from reportlab.platypus import PageBreak, SimpleDocTemplate, Table, TableStyle

    path = tmp_path / "tabelas.pdf"
    style = TableStyle([("GRID", (0, 0), (-1, -1), 1, colors.black)])
    story: list[Any] = [
        Table([["Conta", "Valor"], ["001", "10,00"], ["002", "20,50"]], style=style),
        PageBreak(),
        Table([["Data", "Status"], ["24/11/2026", "PAGO"]], style=style),
    ]
    SimpleDocTemplate(str(path)).build(story)
    return path


@pytest.fixture
def protected_pdf(sample_pdf: Path, tmp_path: Path) -> Path:
    return pdf_utils.encrypt_pdf(sample_pdf, tmp_path / "protegido.pdf", "senha123")


def _blank_pdf(path: Path, pages: int = 1) -> Path:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=200, height=200)
    with path.open("wb") as handle:
        writer.write(handle)
    return path


# --- Critérios de aceitação de RF-043 -----------------------------------------------------


def test_create_pdf_from_text_round_trip(tmp_path: Path) -> None:
    created = pdf_utils.create_pdf_from_text(tmp_path / "out" / "a.pdf", "Olá RPA")
    assert created.is_absolute()
    assert "Olá RPA" in pdf_utils.extract_text(created)
    assert pdf_utils.get_page_count(created) == 1


def test_split_pdf_one_file_per_page(sample_pdf: Path, tmp_path: Path) -> None:
    outputs = pdf_utils.split_pdf(sample_pdf, tmp_path / "partes")
    assert [p.name for p in outputs] == [f"amostra_p{n:03d}.pdf" for n in range(1, 6)]
    for number, part in enumerate(outputs, start=1):
        assert pdf_utils.get_page_count(part) == 1
        assert f"Página {number}" in pdf_utils.extract_text(part)


def test_extract_pages_and_invalid_page_numbers(sample_pdf: Path, tmp_path: Path) -> None:
    out = pdf_utils.extract_pages(sample_pdf, [1, 3], tmp_path / "out.pdf")
    assert pdf_utils.get_page_count(out) == 2
    assert pdf_utils.extract_text_by_page(out) == ["Página 1", "Página 3"]
    for invalid in ([0], [6], [1, 9]):
        with pytest.raises(PdfError, match="Página inválida"):
            pdf_utils.extract_pages(sample_pdf, invalid, tmp_path / "x.pdf")


def test_rotate_pages_only_multiples_of_90(sample_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(PdfError, match="somente múltiplos de 90"):
        pdf_utils.rotate_pages(sample_pdf, tmp_path / "r.pdf", degrees=45)  # type: ignore[arg-type]
    assert not (tmp_path / "r.pdf").exists()


def test_extract_text_of_protected_pdf_without_password(protected_pdf: Path) -> None:
    with pytest.raises(PdfError) as info:
        pdf_utils.extract_text(protected_pdf)
    assert str(info.value) == "PDF protegido por senha"


# --- Leitura ------------------------------------------------------------------------------


def test_extract_text_pages_and_separator(sample_pdf: Path) -> None:
    assert pdf_utils.extract_text(sample_pdf, pages=[2, 1]) == "Página 2\n\f\nPágina 1"
    full = pdf_utils.extract_text(sample_pdf)
    assert full.split("\n\f\n") == [f"Página {n}" for n in range(1, 6)]
    with pytest.raises(PdfError, match="Página inválida"):
        pdf_utils.extract_text(sample_pdf, pages=[True])  # type: ignore[list-item]


def test_protected_pdf_with_password(protected_pdf: Path) -> None:
    assert pdf_utils.get_page_count(protected_pdf, password="senha123") == 5
    assert pdf_utils.extract_text(protected_pdf, pages=[5], password="senha123") == "Página 5"
    with pytest.raises(PdfError, match="Senha do PDF incorreta"):
        pdf_utils.extract_text(protected_pdf, password="errada")
    reader = PdfReader(protected_pdf)
    assert reader.is_encrypted
    assert "/AESV3" in str(reader.trailer["/Encrypt"].get_object())  # AES-256


def test_pdf_with_empty_user_password_opens_without_password(
    sample_pdf: Path, tmp_path: Path
) -> None:
    writer = PdfWriter(clone_from=PdfReader(sample_pdf))
    writer.encrypt("", "dono", algorithm="AES-256")
    path = tmp_path / "so_permissoes.pdf"
    with path.open("wb") as handle:
        writer.write(handle)
    assert pdf_utils.get_page_count(path) == 5


def test_reader_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(PdfError, match="PDF não encontrado"):
        pdf_utils.get_page_count(tmp_path / "nao.pdf")
    invalid = tmp_path / "invalido.pdf"
    invalid.write_bytes(b"isto nao e um pdf")
    with pytest.raises(PdfError, match="inválido ou corrompido") as info:
        pdf_utils.get_page_count(invalid)
    assert info.value.__cause__ is not None


def test_decrypt_failure_is_wrapped(protected_pdf: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(self: PdfReader, password: str) -> None:
        raise ValueError("algoritmo desconhecido")

    monkeypatch.setattr(PdfReader, "decrypt", broken)
    with pytest.raises(PdfError, match="Falha ao descriptografar"):
        pdf_utils.get_page_count(protected_pdf, password="senha123")


def test_get_metadata(tmp_path: Path) -> None:
    created = pdf_utils.create_pdf_from_text(tmp_path / "a.pdf", "x", title="Relatório")
    metadata = pdf_utils.get_metadata(created)
    assert metadata["Title"] == "Relatório"
    assert "ReportLab" in metadata["Producer"]
    assert "CreationDate" in metadata
    assert all(not key.startswith("/") for key in metadata)
    assert pdf_utils.get_metadata(_blank_pdf(tmp_path / "sem_meta.pdf")) in (
        {},
        {"Producer": "pypdf"},
    )


def test_get_metadata_none(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _blank_pdf(tmp_path / "b.pdf")
    monkeypatch.setattr(PdfReader, "metadata", property(lambda self: None))
    assert pdf_utils.get_metadata(path) == {}


def test_page_text_errors_are_wrapped(sample_pdf: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from pypdf import PageObject

    def broken(self: PageObject, *args: object, **kwargs: object) -> str:
        raise KeyError("/Font")

    monkeypatch.setattr(PageObject, "extract_text", broken)
    with pytest.raises(PdfError, match="Falha ao extrair o texto"):
        pdf_utils.extract_text(sample_pdf)


def test_extract_tables(table_pdf: Path) -> None:
    tables = pdf_utils.extract_tables(table_pdf)
    assert tables == [
        [["Conta", "Valor"], ["001", "10,00"], ["002", "20,50"]],
        [["Data", "Status"], ["24/11/2026", "PAGO"]],
    ]
    assert pdf_utils.extract_tables(table_pdf, pages=[2]) == [
        [["Data", "Status"], ["24/11/2026", "PAGO"]]
    ]
    with pytest.raises(PdfError, match="Página inválida"):
        pdf_utils.extract_tables(table_pdf, pages=[3])


def test_extract_tables_protected_and_failure(
    table_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    protected = pdf_utils.encrypt_pdf(table_pdf, tmp_path / "p.pdf", "senha")
    with pytest.raises(PdfError, match="PDF protegido por senha"):
        pdf_utils.extract_tables(protected)
    assert len(pdf_utils.extract_tables(protected, password="senha")) == 2

    import pdfplumber

    def broken(*args: object, **kwargs: object) -> None:
        raise OSError(5, "Falha de leitura")

    monkeypatch.setattr(pdfplumber, "open", broken)
    with pytest.raises(PdfError, match="Falha ao extrair tabelas"):
        pdf_utils.extract_tables(table_pdf)


def test_is_scanned(sample_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert pdf_utils.is_scanned(_blank_pdf(tmp_path / "branco.pdf", pages=2)) is True
    long_text = pdf_utils.create_pdf_from_text(tmp_path / "texto.pdf", "Texto digital " * 20)
    assert pdf_utils.is_scanned(long_text) is False
    assert pdf_utils.is_scanned(sample_pdf) is True  # 'Página N' tem menos de 20 caracteres
    assert pdf_utils.is_scanned(sample_pdf, min_chars_per_page=5) is False
    monkeypatch.setattr(pdf_utils, "extract_text_by_page", lambda path: [])
    assert pdf_utils.is_scanned(sample_pdf) is True


# --- Edição -------------------------------------------------------------------------------


def test_merge_pdfs(sample_pdf: Path, tmp_path: Path) -> None:
    other = pdf_utils.create_pdf_from_text(tmp_path / "b.pdf", "Anexo")
    merged = pdf_utils.merge_pdfs([sample_pdf, other], tmp_path / "out" / "consolidado.pdf")
    assert merged.is_absolute()
    assert pdf_utils.get_page_count(merged) == 6
    assert "Anexo" in pdf_utils.extract_text(merged, pages=[6])
    with pytest.raises(PdfError, match="ao menos um PDF"):
        pdf_utils.merge_pdfs([], tmp_path / "x.pdf")


def test_merge_pdfs_append_failure(
    sample_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(self: PdfWriter, *args: object, **kwargs: object) -> None:
        raise KeyError("/Pages")

    monkeypatch.setattr(PdfWriter, "append", broken)
    with pytest.raises(PdfError, match="Falha ao juntar"):
        pdf_utils.merge_pdfs([sample_pdf], tmp_path / "x.pdf")


def test_split_pdf_with_ranges(sample_pdf: Path, tmp_path: Path) -> None:
    outputs = pdf_utils.split_pdf(sample_pdf, tmp_path / "d", ranges=[(1, 2), (3, 5), (4, 4)])
    assert [p.name for p in outputs] == [
        "amostra_p001-002.pdf",
        "amostra_p003-005.pdf",
        "amostra_p004-004.pdf",
    ]
    assert [pdf_utils.get_page_count(p) for p in outputs] == [2, 3, 1]
    for invalid in ([(0, 1)], [(2, 1)], [(4, 6)]):
        with pytest.raises(PdfError, match="Intervalo inválido"):
            pdf_utils.split_pdf(sample_pdf, tmp_path / "d", ranges=invalid)
    with pytest.raises(PdfError, match="ao menos um intervalo"):
        pdf_utils.split_pdf(sample_pdf, tmp_path / "d", ranges=[])


def test_split_pdf_output_dir_error(sample_pdf: Path, tmp_path: Path) -> None:
    blocker = tmp_path / "arquivo"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(PdfError, match="não é um diretório"):
        pdf_utils.split_pdf(sample_pdf, blocker)


def test_extract_pages_order_and_empty(sample_pdf: Path, tmp_path: Path) -> None:
    out = pdf_utils.extract_pages(sample_pdf, [5, 1, 5], tmp_path / "o.pdf")
    assert pdf_utils.extract_text_by_page(out) == ["Página 5", "Página 1", "Página 5"]
    with pytest.raises(PdfError, match="ao menos uma página"):
        pdf_utils.extract_pages(sample_pdf, [], tmp_path / "o.pdf")


def test_rotate_pages(sample_pdf: Path, tmp_path: Path) -> None:
    rotated = pdf_utils.rotate_pages(sample_pdf, tmp_path / "r.pdf", 90, pages=[2])
    reader = PdfReader(rotated)
    assert [page.rotation for page in reader.pages] == [0, 90, 0, 0, 0]
    everything = pdf_utils.rotate_pages(sample_pdf, tmp_path / "t.pdf", -90)
    assert {page.rotation for page in PdfReader(everything).pages} == {270}
    for invalid in (90.0, True, 100):
        with pytest.raises(PdfError, match="Rotação inválida"):
            pdf_utils.rotate_pages(sample_pdf, tmp_path / "x.pdf", invalid)  # type: ignore[arg-type]


def test_encrypt_and_decrypt_pdf(sample_pdf: Path, tmp_path: Path) -> None:
    protected = pdf_utils.encrypt_pdf(
        sample_pdf, tmp_path / "p.pdf", "usuario", owner_password="dono"
    )
    assert pdf_utils.get_page_count(protected, password="dono") == 5
    opened = pdf_utils.decrypt_pdf(protected, tmp_path / "aberto.pdf", "usuario")
    assert not PdfReader(opened).is_encrypted
    assert pdf_utils.extract_text(opened, pages=[1]) == "Página 1"
    plain_copy = pdf_utils.decrypt_pdf(sample_pdf, tmp_path / "copia.pdf", "qualquer")
    assert pdf_utils.get_page_count(plain_copy) == 5
    with pytest.raises(PdfError, match="Senha do PDF incorreta"):
        pdf_utils.decrypt_pdf(protected, tmp_path / "x.pdf", "errada")
    with pytest.raises(PdfError, match="não pode ser vazia"):
        pdf_utils.encrypt_pdf(sample_pdf, tmp_path / "x.pdf", "")
    with pytest.raises(PdfError, match="PDF protegido por senha"):
        pdf_utils.encrypt_pdf(protected, tmp_path / "x.pdf", "nova")


def test_encrypt_pdf_failure(
    sample_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(self: PdfWriter, *args: object, **kwargs: object) -> None:
        raise ValueError("algoritmo não suportado")

    monkeypatch.setattr(PdfWriter, "encrypt", broken)
    with pytest.raises(PdfError, match="Falha ao criptografar"):
        pdf_utils.encrypt_pdf(sample_pdf, tmp_path / "x.pdf", "senha")


def test_add_watermark(sample_pdf: Path, tmp_path: Path) -> None:
    marked = pdf_utils.add_watermark(sample_pdf, tmp_path / "m.pdf", "CONFIDENCIAL ação")
    texts = pdf_utils.extract_text_by_page(marked)
    assert len(texts) == 5
    assert all(
        "CONFIDENCIAL ação" in text and f"Página {n}" in text for n, text in enumerate(texts, 1)
    )
    with pytest.raises(PdfError, match="Opacidade inválida"):
        pdf_utils.add_watermark(sample_pdf, tmp_path / "x.pdf", "x", opacity=1.5)
    with pytest.raises(PdfError, match="Tamanho de fonte inválido"):
        pdf_utils.add_watermark(sample_pdf, tmp_path / "x.pdf", "x", font_size=0)


def test_add_watermark_reuses_overlay_per_page_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_blank_page(width=200, height=200)
    writer.add_blank_page(width=300, height=100)
    source = tmp_path / "tamanhos.pdf"
    with source.open("wb") as handle:
        writer.write(handle)
    built: list[tuple[float, float, float, float]] = []
    original = pdf_utils._watermark_page

    def spy(box: tuple[float, float, float, float], *args: Any) -> Any:
        built.append(box)
        return original(box, *args)

    monkeypatch.setattr(pdf_utils, "_watermark_page", spy)
    pdf_utils.add_watermark(source, tmp_path / "m.pdf", "X")
    assert built == [(0.0, 0.0, 200.0, 200.0), (0.0, 0.0, 300.0, 100.0)]


def test_write_errors(sample_pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken_write(self: PdfWriter, stream: object) -> None:
        raise ValueError("objeto inválido")

    with monkeypatch.context() as patch:
        patch.setattr(PdfWriter, "write", broken_write)
        with pytest.raises(PdfError, match="Falha ao gerar o PDF"):
            pdf_utils.extract_pages(sample_pdf, [1], tmp_path / "x.pdf")

    def broken_atomic(path: object, data: bytes) -> Path:
        raise FileOperationError("Falha ao gravar 'x.pdf'")

    monkeypatch.setattr(filesystem_utils, "atomic_write_bytes", broken_atomic)
    with pytest.raises(PdfError, match="Falha ao gravar"):
        pdf_utils.extract_pages(sample_pdf, [1], tmp_path / "x.pdf")


# --- Criação -----------------------------------------------------------------------------


def test_create_pdf_from_text_variants(tmp_path: Path) -> None:
    paragraphs = [f"Parágrafo {n} <b>&</b> fim" for n in range(1, 4)]
    created = pdf_utils.create_pdf_from_text(
        tmp_path / "p.pdf", paragraphs, title="Relatório & Cia", page_size="LETTER"
    )
    text = pdf_utils.extract_text(created)
    assert "Relatório & Cia" in text
    assert "Parágrafo 1 <b>&</b> fim" in text  # marcação escapada, não interpretada
    assert pdf_utils.get_metadata(created)["Title"] == "Relatório & Cia"
    box = PdfReader(created).pages[0].mediabox
    assert (round(float(box.width)), round(float(box.height))) == (612, 792)

    lines = pdf_utils.create_pdf_from_text(tmp_path / "l.pdf", "linha 1\nlinha 2")
    assert "linha 1\nlinha 2" in pdf_utils.extract_text(lines)
    empty = pdf_utils.create_pdf_from_text(tmp_path / "vazio.pdf", [])
    assert pdf_utils.get_page_count(empty) == 1


def test_create_pdf_from_text_breaks_pages(tmp_path: Path) -> None:
    created = pdf_utils.create_pdf_from_text(
        tmp_path / "longo.pdf", [f"Linha {n}" for n in range(200)]
    )
    assert pdf_utils.get_page_count(created) > 1


def test_create_pdf_from_text_errors(tmp_path: Path) -> None:
    with pytest.raises(PdfError, match="Tamanho de página inválido"):
        pdf_utils.create_pdf_from_text(tmp_path / "x.pdf", "x", page_size="A3")  # type: ignore[arg-type]
    with pytest.raises(PdfError, match="font_size"):
        pdf_utils.create_pdf_from_text(tmp_path / "x.pdf", "x", font_size=0)
    with pytest.raises(PdfError, match="font_size"):
        pdf_utils.create_pdf_from_text(tmp_path / "x.pdf", "x", margin_mm=-1)
    with pytest.raises(PdfError, match="Falha ao diagramar"):
        pdf_utils.create_pdf_from_text(tmp_path / "x.pdf", "x", font_size=2000)


def test_images_to_pdf(tmp_path: Path) -> None:
    rgba = tmp_path / "a.png"
    Image.new("RGBA", (100, 50), (0, 0, 255, 100)).save(rgba)
    created = pdf_utils.images_to_pdf([rgba, Image.new("L", (30, 60))], tmp_path / "img.pdf")
    reader = PdfReader(created)
    assert len(reader.pages) == 2
    assert pdf_utils.is_scanned(created) is True
    with pytest.raises(PdfError, match="ao menos uma imagem"):
        pdf_utils.images_to_pdf([], tmp_path / "x.pdf")
    with pytest.raises(PdfError, match="Imagem não encontrada"):
        pdf_utils.images_to_pdf([tmp_path / "nao.png"], tmp_path / "x.pdf")


def test_images_to_pdf_save_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(self: Image.Image, *args: object, **kwargs: object) -> None:
        raise OSError(5, "encoder")

    monkeypatch.setattr(Image.Image, "save", broken)
    with pytest.raises(PdfError, match="Falha ao gerar o PDF de imagens"):
        pdf_utils.images_to_pdf([Image.new("RGB", (5, 5))], tmp_path / "x.pdf")
