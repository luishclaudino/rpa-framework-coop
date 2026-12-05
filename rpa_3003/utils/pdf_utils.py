"""Leitura, criação e edição de PDFs (RF-043, P-19).

Texto, páginas, metadados, junção, divisão, rotação e criptografia usam `pypdf`; tabelas usam
`pdfplumber`; criação de PDF a partir de texto e marca d'água usam `reportlab`; PDF a partir de
imagens usa Pillow. `pdfplumber` e `reportlab` são importados dentro das funções que os usam,
para que `from rpa_3003.utils import pdf_utils` não pague o custo deles.

A numeração de páginas é **1-based** em toda a API pública, e toda gravação é atômica.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from pathlib import Path
from typing import Final, Literal
from xml.sax.saxutils import escape

from pypdf import PageObject, PasswordType, PdfReader, PdfWriter
from pypdf.errors import PyPdfError

from rpa_3003.core.config import StrPath
from rpa_3003.core.exceptions import FileOperationError, ImageProcessingError, PdfError
from rpa_3003.core.logger import get_logger
from rpa_3003.utils import filesystem_utils, images_utils
from rpa_3003.utils.images_utils import ImageSource

__all__ = [
    "Table",
    "add_watermark",
    "create_pdf_from_text",
    "decrypt_pdf",
    "encrypt_pdf",
    "extract_pages",
    "extract_tables",
    "extract_text",
    "extract_text_by_page",
    "get_metadata",
    "get_page_count",
    "images_to_pdf",
    "is_scanned",
    "merge_pdfs",
    "rotate_pages",
    "split_pdf",
]

Table = list[list[str | None]]

_PAGE_SEPARATOR: Final[str] = "\n\f\n"
_PROTECTED_MESSAGE: Final[str] = "PDF protegido por senha"
_RIGHT_ANGLE: Final[int] = 90

log = get_logger()


# --- Auxiliares internos ----------------------------------------------------------------


def _reader(path: StrPath, password: str | None) -> PdfReader:
    """Abre um PDF (descriptografando quando preciso) com erros convertidos em PdfError."""
    source = Path(path)
    try:
        reader = PdfReader(source)
    except FileNotFoundError as exc:
        raise PdfError(f"PDF não encontrado: '{source}'") from exc
    except (PyPdfError, OSError, ValueError) as exc:
        raise PdfError(f"PDF inválido ou corrompido: '{source}': {exc}") from exc
    if not reader.is_encrypted:
        return reader
    try:
        # Sem senha, tenta a senha de usuário vazia (PDFs que só restringem permissões).
        result = reader.decrypt("" if password is None else password)
    except (PyPdfError, ValueError) as exc:
        raise PdfError(f"Falha ao descriptografar '{source}': {exc}") from exc
    if result == PasswordType.NOT_DECRYPTED:
        if password is None:
            raise PdfError(_PROTECTED_MESSAGE)
        raise PdfError(f"Senha do PDF incorreta: '{source}'")
    return reader


def _page_indexes(pages: Sequence[int] | None, total: int) -> list[int]:
    """Converte números de página 1-based em índices; número fora de 1..total → PdfError."""
    if pages is None:
        return list(range(total))
    indexes: list[int] = []
    for number in pages:
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= total:
            raise PdfError(
                f"Página inválida: {number} (o PDF tem {total} página(s); a numeração começa em 1)"
            )
        indexes.append(number - 1)
    return indexes


def _page_text(page: PageObject) -> str:
    """Texto de uma página, sem os espaços e quebras finais (vazio quando não há texto)."""
    try:
        return (page.extract_text() or "").rstrip()
    except (PyPdfError, ValueError, KeyError) as exc:
        raise PdfError(f"Falha ao extrair o texto da página: {exc}") from exc


def _save_bytes(output: StrPath, data: bytes, operation: str) -> Path:
    """Grava o PDF de forma atômica e registra a operação em DEBUG."""
    try:
        target = filesystem_utils.atomic_write_bytes(output, data)
    except FileOperationError as exc:
        raise PdfError(exc.message, context=exc.context) from exc
    log.debug("{}: {}", operation, target)
    return target


def _save(writer: PdfWriter, output: StrPath, operation: str) -> Path:
    """Serializa um PdfWriter e grava de forma atômica."""
    buffer = io.BytesIO()
    try:
        writer.write(buffer)
    except (PyPdfError, ValueError, OSError) as exc:
        raise PdfError(f"Falha ao gerar o PDF '{output}': {exc}") from exc
    return _save_bytes(output, buffer.getvalue(), operation)


def _watermark_page(
    box: tuple[float, float, float, float], text: str, font_size: int, opacity: float, angle: float
) -> PageObject:
    """Página de sobreposição com o texto centralizado e girado (reportlab)."""
    from reportlab.pdfgen import canvas

    left, bottom, right, top = box
    buffer = io.BytesIO()
    sheet = canvas.Canvas(buffer, pagesize=(right, top))
    sheet.setFillColorRGB(0.5, 0.5, 0.5)
    sheet.setFillAlpha(opacity)
    sheet.setFont("Helvetica", font_size)
    sheet.translate(left + (right - left) / 2, bottom + (top - bottom) / 2)
    sheet.rotate(angle)
    sheet.drawCentredString(0, -font_size / 3, text)
    sheet.showPage()
    sheet.save()
    return PdfReader(io.BytesIO(buffer.getvalue())).pages[0]


def _paragraph_markup(text: str) -> str:
    """Escapa o texto para o mini-HTML do reportlab, preservando as quebras de linha."""
    return escape(text).replace("\r\n", "\n").replace("\n", "<br/>")


# --- Leitura ------------------------------------------------------------------------------


def get_page_count(path: StrPath, *, password: str | None = None) -> int:
    """Quantidade de páginas de um PDF.

    Args:
        path: arquivo PDF.
        password: senha, se o PDF for protegido.

    Returns:
        Número de páginas.

    Raises:
        PdfError: PDF inexistente, inválido, protegido sem senha ou com senha incorreta.
    """
    return len(_reader(path, password).pages)


def get_metadata(path: StrPath, *, password: str | None = None) -> dict[str, str]:
    """Metadados do PDF, com as chaves sem a `/` inicial (ex.: `Title`, `Author`, `Producer`).

    Args:
        path: arquivo PDF.
        password: senha, se o PDF for protegido.

    Returns:
        Metadados como texto (dicionário vazio quando o PDF não tem metadados).

    Raises:
        PdfError: mesmas condições de `get_page_count`.
    """
    metadata = _reader(path, password).metadata
    if metadata is None:
        return {}
    return {str(key).lstrip("/"): str(metadata[key]) for key in metadata}


def extract_text(
    path: StrPath, *, pages: Sequence[int] | None = None, password: str | None = None
) -> str:
    """Extrai o texto do PDF (`pypdf`), com as páginas unidas por `'\\n\\f\\n'`.

    Espaços e quebras de linha no fim de cada página são removidos.

    Args:
        path: arquivo PDF.
        pages: números das páginas (1-based), na ordem desejada; None extrai todas.
        password: senha, se o PDF for protegido.

    Returns:
        Texto extraído.

    Raises:
        PdfError: `'PDF protegido por senha'` (sem senha), senha incorreta, página inválida ou
            PDF inexistente/inválido.
    """
    reader = _reader(path, password)
    indexes = _page_indexes(pages, len(reader.pages))
    return _PAGE_SEPARATOR.join(_page_text(reader.pages[index]) for index in indexes)


def extract_text_by_page(path: StrPath, *, password: str | None = None) -> list[str]:
    """Extrai o texto de cada página.

    Args:
        path: arquivo PDF.
        password: senha, se o PDF for protegido.

    Returns:
        Um texto por página, na ordem do documento.

    Raises:
        PdfError: mesmas condições de `extract_text`.
    """
    reader = _reader(path, password)
    return [_page_text(page) for page in reader.pages]


def extract_tables(
    path: StrPath, *, pages: Sequence[int] | None = None, password: str | None = None
) -> list[Table]:
    """Extrai as tabelas do PDF (`pdfplumber`, `page.extract_tables()`).

    Args:
        path: arquivo PDF.
        pages: números das páginas (1-based); None usa todas.
        password: senha, se o PDF for protegido.

    Returns:
        Tabelas de todas as páginas pedidas, em ordem; cada tabela é uma lista de linhas, e
        células vazias podem vir como None.

    Raises:
        PdfError: mesmas condições de `extract_text` ou falha do `pdfplumber`.
    """
    import pdfplumber
    from pdfplumber.utils.exceptions import PdfminerException

    reader = _reader(path, password)
    indexes = _page_indexes(pages, len(reader.pages))
    tables: list[Table] = []
    try:
        with pdfplumber.open(Path(path), password=password or "") as document:
            for index in indexes:
                tables.extend(document.pages[index].extract_tables())
    except (PdfminerException, OSError, ValueError) as exc:
        raise PdfError(f"Falha ao extrair tabelas de '{path}': {exc}") from exc
    return tables


def is_scanned(path: StrPath, *, min_chars_per_page: int = 20) -> bool:
    """Indica se o PDF parece digitalizado (imagem sem camada de texto).

    Args:
        path: arquivo PDF.
        min_chars_per_page: média mínima de caracteres (sem espaços) por página para que o PDF
            seja considerado digital.

    Returns:
        True se a média de caracteres extraídos por página for menor que o mínimo.

    Raises:
        PdfError: mesmas condições de `extract_text`.
    """
    texts = extract_text_by_page(path)
    if not texts:
        return True
    characters = sum(len("".join(text.split())) for text in texts)
    return characters / len(texts) < min_chars_per_page


# --- Edição -------------------------------------------------------------------------------


def merge_pdfs(paths: Sequence[StrPath], output: StrPath) -> Path:
    """Junta PDFs na ordem informada.

    Args:
        paths: PDFs de entrada (ao menos um).
        output: PDF de saída.

    Returns:
        Caminho absoluto do PDF gerado.

    Raises:
        PdfError: nenhum caminho, PDF inválido/protegido ou falha de escrita.
    """
    if not paths:
        raise PdfError("Informe ao menos um PDF para juntar")
    writer = PdfWriter()
    for path in paths:
        reader = _reader(path, None)
        try:
            writer.append(reader)
        except (PyPdfError, ValueError, KeyError) as exc:
            raise PdfError(f"Falha ao juntar '{path}': {exc}") from exc
    return _save(writer, output, "merge_pdfs")


def split_pdf(
    path: StrPath, output_dir: StrPath, *, ranges: Sequence[tuple[int, int]] | None = None
) -> list[Path]:
    """Divide um PDF em vários arquivos.

    Sem `ranges`, gera uma página por arquivo (`'<stem>_p001.pdf'`, `'<stem>_p002.pdf'`...);
    com `ranges` (intervalos inclusivos, 1-based), um arquivo por intervalo
    (`'<stem>_p<ini:03d>-<fim:03d>.pdf'`).

    Args:
        path: PDF de entrada.
        output_dir: diretório de saída (criado se preciso).
        ranges: intervalos `(inicio, fim)`.

    Returns:
        Caminhos absolutos dos arquivos gerados, na ordem.

    Raises:
        PdfError: intervalo vazio ou fora das páginas, PDF inválido/protegido ou falha de
            escrita.
    """
    reader = _reader(path, None)
    total = len(reader.pages)
    stem = Path(path).stem
    try:
        directory = filesystem_utils.ensure_dir(output_dir)
    except FileOperationError as exc:
        raise PdfError(exc.message, context=exc.context) from exc
    if ranges is None:
        plan = [(number, number, f"{stem}_p{number:03d}.pdf") for number in range(1, total + 1)]
    else:
        if not ranges:
            raise PdfError("Informe ao menos um intervalo de páginas")
        plan = []
        for start, end in ranges:
            if not 1 <= start <= end <= total:
                raise PdfError(
                    f"Intervalo inválido: ({start}, {end}) (o PDF tem {total} página(s))"
                )
            plan.append((start, end, f"{stem}_p{start:03d}-{end:03d}.pdf"))
    outputs: list[Path] = []
    for start, end, name in plan:
        writer = PdfWriter()
        for index in range(start - 1, end):
            writer.add_page(reader.pages[index])
        outputs.append(_save(writer, directory / name, "split_pdf"))
    return outputs


def extract_pages(path: StrPath, pages: Sequence[int], output: StrPath) -> Path:
    """Gera um PDF só com as páginas pedidas, na ordem informada (repetições permitidas).

    Args:
        path: PDF de entrada.
        pages: números das páginas (1-based).
        output: PDF de saída.

    Returns:
        Caminho absoluto do PDF gerado.

    Raises:
        PdfError: lista vazia, página `0` ou maior que o total, PDF inválido/protegido ou
            falha de escrita.
    """
    if not pages:
        raise PdfError("Informe ao menos uma página para extrair")
    reader = _reader(path, None)
    writer = PdfWriter()
    for index in _page_indexes(pages, len(reader.pages)):
        writer.add_page(reader.pages[index])
    return _save(writer, output, "extract_pages")


def rotate_pages(
    path: StrPath,
    output: StrPath,
    degrees: Literal[90, 180, 270, -90],
    *,
    pages: Sequence[int] | None = None,
) -> Path:
    """Gira páginas no sentido horário.

    Args:
        path: PDF de entrada.
        output: PDF de saída.
        degrees: ângulo (90, 180, 270 ou -90); só múltiplos de 90 são aceitos, também em
            tempo de execução.
        pages: números das páginas (1-based); None gira todas.

    Returns:
        Caminho absoluto do PDF gerado.

    Raises:
        PdfError: ângulo que não é múltiplo de 90, página inválida, PDF inválido/protegido ou
            falha de escrita.
    """
    if isinstance(degrees, bool) or not isinstance(degrees, int) or degrees % _RIGHT_ANGLE:
        raise PdfError(f"Rotação inválida: {degrees} (somente múltiplos de 90, ex.: 90, 180, 270)")
    reader = _reader(path, None)
    indexes = _page_indexes(pages, len(reader.pages))
    writer = PdfWriter(clone_from=reader)
    for index in indexes:
        page = writer.pages[index]
        page.rotation = page.rotation + degrees  # o setter normaliza para 0, 90, 180 ou 270
    return _save(writer, output, "rotate_pages")


def encrypt_pdf(
    path: StrPath, output: StrPath, user_password: str, *, owner_password: str | None = None
) -> Path:
    """Protege um PDF com senha (AES-256).

    Args:
        path: PDF de entrada (sem senha).
        output: PDF de saída protegido.
        user_password: senha para abrir o documento.
        owner_password: senha do proprietário (permissões); padrão: a mesma do usuário.

    Returns:
        Caminho absoluto do PDF protegido.

    Raises:
        PdfError: senha vazia, PDF inválido/protegido ou falha de escrita.
    """
    if not user_password:
        raise PdfError("A senha do usuário não pode ser vazia")
    writer = PdfWriter(clone_from=_reader(path, None))
    try:
        writer.encrypt(user_password, owner_password or user_password, algorithm="AES-256")
    except (PyPdfError, ValueError) as exc:
        raise PdfError(f"Falha ao criptografar o PDF: {exc}") from exc
    return _save(writer, output, "encrypt_pdf")


def decrypt_pdf(path: StrPath, output: StrPath, password: str) -> Path:
    """Gera uma cópia sem senha de um PDF protegido.

    Args:
        path: PDF protegido (um PDF sem senha é apenas copiado).
        output: PDF de saída sem proteção.
        password: senha do usuário ou do proprietário.

    Returns:
        Caminho absoluto do PDF gerado.

    Raises:
        PdfError: senha incorreta, PDF inválido ou falha de escrita.
    """
    writer = PdfWriter(clone_from=_reader(path, password))
    return _save(writer, output, "decrypt_pdf")


def add_watermark(
    path: StrPath,
    output: StrPath,
    text: str,
    *,
    font_size: int = 48,
    opacity: float = 0.15,
    angle: float = 45.0,
) -> Path:
    """Aplica uma marca d'água de texto, centralizada, em todas as páginas.

    Um overlay do tamanho de cada página é gerado com `reportlab` e aplicado com
    `page.merge_page`.

    Args:
        path: PDF de entrada.
        output: PDF de saída.
        text: texto da marca d'água (fonte Helvetica; acentos do português suportados).
        font_size: tamanho da fonte em pontos.
        opacity: opacidade de 0 a 1.
        angle: inclinação em graus (anti-horário).

    Returns:
        Caminho absoluto do PDF gerado.

    Raises:
        PdfError: opacidade fora de 0 a 1, fonte não positiva, PDF inválido/protegido ou falha
            de escrita.
    """
    if not 0.0 <= opacity <= 1.0:
        raise PdfError(f"Opacidade inválida: {opacity} (use um valor de 0 a 1)")
    if font_size <= 0:
        raise PdfError(f"Tamanho de fonte inválido: {font_size}")
    writer = PdfWriter(clone_from=_reader(path, None))
    overlays: dict[tuple[float, float, float, float], PageObject] = {}
    for page in writer.pages:
        box = page.mediabox
        key = (float(box.left), float(box.bottom), float(box.right), float(box.top))
        if key not in overlays:
            overlays[key] = _watermark_page(key, text, font_size, opacity, angle)
        page.merge_page(overlays[key])
    return _save(writer, output, "add_watermark")


# --- Criação -----------------------------------------------------------------------------


def create_pdf_from_text(
    output: StrPath,
    text: str | Sequence[str],
    *,
    title: str | None = None,
    font_size: int = 11,
    page_size: Literal["A4", "LETTER"] = "A4",
    margin_mm: float = 20.0,
) -> Path:
    """Cria um PDF a partir de texto (`reportlab`, `SimpleDocTemplate` + `Paragraph`).

    Usa a fonte Helvetica (com os caracteres do português) e quebra páginas automaticamente.
    O título, quando informado, vira o cabeçalho em negrito da primeira página e o metadado
    `Title`.

    Args:
        output: PDF de saída.
        text: um texto (as quebras de linha são preservadas) ou uma sequência deles, um
            parágrafo por item.
        title: título do documento.
        font_size: tamanho da fonte do corpo, em pontos.
        page_size: `"A4"` ou `"LETTER"`.
        margin_mm: margens, em milímetros.

    Returns:
        Caminho absoluto do PDF criado.

    Raises:
        PdfError: tamanho de página, fonte ou margem inválidos, falha de diagramação ou de
            escrita.
    """
    from reportlab.lib.pagesizes import A4, LETTER
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    from reportlab.platypus.doctemplate import LayoutError

    sizes = {"A4": A4, "LETTER": LETTER}
    if page_size not in sizes:
        raise PdfError(f"Tamanho de página inválido: '{page_size}' (use 'A4' ou 'LETTER')")
    if font_size <= 0 or margin_mm < 0:
        raise PdfError("font_size deve ser maior que zero e margin_mm não pode ser negativo")
    body = ParagraphStyle(
        "rpa3003_corpo",
        fontName="Helvetica",
        fontSize=font_size,
        leading=font_size * 1.25,
        spaceAfter=font_size * 0.5,
    )
    heading = ParagraphStyle(
        "rpa3003_titulo",
        fontName="Helvetica-Bold",
        fontSize=font_size * 1.6,
        leading=font_size * 2,
        spaceAfter=font_size,
    )
    items = [text] if isinstance(text, str) else list(text)
    story: list[object] = [Paragraph(_paragraph_markup(title), heading)] if title else []
    story.extend(Paragraph(_paragraph_markup(item), body) for item in items)
    if not story:
        story.append(Spacer(1, 1))  # PDF de uma página em branco
    buffer = io.BytesIO()
    margin = margin_mm * mm
    document = SimpleDocTemplate(
        buffer,
        pagesize=sizes[page_size],
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=margin,
        title=title or "",
        creator="rpa_3003",
    )
    try:
        document.build(story)
    except (LayoutError, ValueError) as exc:
        raise PdfError(f"Falha ao diagramar o PDF: {exc}") from exc
    return _save_bytes(output, buffer.getvalue(), "create_pdf_from_text")


def images_to_pdf(images: Sequence[ImageSource], output: StrPath) -> Path:
    """Cria um PDF com uma imagem por página (Pillow, convertidas para RGB).

    Args:
        images: caminhos ou imagens do Pillow (ao menos uma).
        output: PDF de saída.

    Returns:
        Caminho absoluto do PDF criado.

    Raises:
        PdfError: nenhuma imagem, imagem inválida ou falha de escrita.
    """
    if not images:
        raise PdfError("Informe ao menos uma imagem")
    try:
        pages = [images_utils.open_image(image).convert("RGB") for image in images]
    except ImageProcessingError as exc:
        raise PdfError(exc.message, context=exc.context) from exc
    buffer = io.BytesIO()
    try:
        pages[0].save(buffer, format="PDF", save_all=True, append_images=pages[1:])
    except (OSError, ValueError) as exc:
        raise PdfError(f"Falha ao gerar o PDF de imagens: {exc}") from exc
    return _save_bytes(output, buffer.getvalue(), "images_to_pdf")
