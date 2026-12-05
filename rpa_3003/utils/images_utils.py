"""Manipulação de imagens (Pillow) e OCR opcional com Tesseract (RF-042).

Toda função aceita um caminho ou um `PIL.Image.Image` (`ImageSource`). Imagens lidas de arquivo
são carregadas para a memória e o arquivo é liberado na hora (importante no Windows, onde um
arquivo aberto não pode ser movido nem removido). A gravação é atômica e converte para RGB os
modos que o JPEG não aceita (RGBA, P...). O OCR depende do extra `rpa-3003[ocr]`
(`pytesseract`) e do Tesseract OCR instalado na máquina.
"""

from __future__ import annotations

import base64
import binascii
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TypeAlias

from PIL import Image, ImageChops, ImageStat, UnidentifiedImageError

from rpa_3003.core.config import StrPath
from rpa_3003.core.exceptions import FileOperationError, ImageProcessingError
from rpa_3003.core.logger import get_logger
from rpa_3003.utils import filesystem_utils

__all__ = [
    "ImageInfo",
    "ImageSource",
    "compare_images",
    "compress_image",
    "convert_format",
    "crop",
    "from_base64",
    "get_image_info",
    "ocr_image",
    "open_image",
    "resize",
    "rotate",
    "save_image",
    "to_base64",
    "to_grayscale",
]

ImageSource: TypeAlias = StrPath | Image.Image  # noqa: UP040 - forma contratual do PRD

_FORMAT_ALIASES: Final[dict[str, str]] = {"JPG": "JPEG", "TIF": "TIFF"}
_FORMAT_EXTENSIONS: Final[dict[str, str]] = {
    "BMP": ".bmp",
    "GIF": ".gif",
    "ICO": ".ico",
    "JPEG": ".jpg",
    "PDF": ".pdf",
    "PNG": ".png",
    "TIFF": ".tif",
    "WEBP": ".webp",
}
_JPEG_MODES: Final[frozenset[str]] = frozenset({"RGB", "L", "CMYK"})
_TESSERACT_MISSING: Final[str] = (
    "Tesseract não encontrado. Instale o Tesseract OCR para Windows e informe tesseract_cmd "
    "ou adicione-o ao PATH"
)

log = get_logger()


@dataclass(frozen=True, slots=True)
class ImageInfo:
    """Metadados de uma imagem.

    Atributos:
        width: largura em pixels.
        height: altura em pixels.
        format: formato de origem (ex.: `"PNG"`), ou None para imagens criadas em memória.
        mode: modo de cor do Pillow (ex.: `"RGB"`, `"RGBA"`, `"L"`).
        size_bytes: tamanho do arquivo, ou None quando a origem não é um arquivo.
    """

    width: int
    height: int
    format: str | None
    mode: str
    size_bytes: int | None


# --- Auxiliares internos ----------------------------------------------------------------


def _decode_image(data: bytes, label: str) -> Image.Image:
    """Abre e carrega uma imagem a partir de bytes."""
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ImageProcessingError(f"Falha ao abrir a imagem {label}: {exc}") from exc
    return image


def _normalize_format(name: str) -> str:
    """Nome de formato do Pillow em maiúsculas (aceita `JPG` e `TIF`); precisa ser gravável."""
    Image.init()
    upper = name.strip().upper()
    fmt = _FORMAT_ALIASES.get(upper, upper)
    if fmt not in Image.SAVE:
        raise ImageProcessingError(f"Formato de imagem não suportado para gravação: '{name}'")
    return fmt


def _format_for(target: Path, explicit: str | None) -> str:
    """Formato explícito ou inferido pela extensão do arquivo de destino."""
    if explicit:
        return _normalize_format(explicit)
    inferred = Image.registered_extensions().get(target.suffix.lower())
    if inferred is None:
        raise ImageProcessingError(
            f"Não foi possível inferir o formato pela extensão de '{target}'; informe format="
        )
    return _normalize_format(inferred)


def _extension_for(fmt: str) -> str:
    """Extensão usada por convert_format para um formato (JPEG → .jpg)."""
    if fmt in _FORMAT_EXTENSIONS:
        return _FORMAT_EXTENSIONS[fmt]
    for extension, registered in Image.registered_extensions().items():
        if registered == fmt:
            return extension
    return f".{fmt.lower()}"


def _encode(image: Image.Image, fmt: str, quality: int) -> bytes:
    """Codifica a imagem no formato pedido (JPEG sem canal alfa vira RGB)."""
    prepared = image.convert("RGB") if fmt == "JPEG" and image.mode not in _JPEG_MODES else image
    buffer = io.BytesIO()
    try:
        prepared.save(buffer, format=fmt, quality=quality, optimize=True)
    except (OSError, ValueError, KeyError) as exc:
        raise ImageProcessingError(f"Falha ao codificar a imagem como {fmt}: {exc}") from exc
    return buffer.getvalue()


# --- API pública ------------------------------------------------------------------------


def open_image(source: ImageSource) -> Image.Image:
    """Abre uma imagem.

    Args:
        source: caminho (o arquivo é lido para a memória e liberado) ou imagem do Pillow
            (devolve uma cópia).

    Returns:
        Imagem carregada.

    Raises:
        ImageProcessingError: arquivo inexistente, ilegível ou que não é imagem.
    """
    if isinstance(source, Image.Image):
        return source.copy()
    path = Path(source)
    try:
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise ImageProcessingError(f"Imagem não encontrada: '{path}'") from exc
    except OSError as exc:
        raise ImageProcessingError(f"Falha ao ler '{path}': {exc.strerror or exc}") from exc
    return _decode_image(data, f"'{path}'")


def save_image(
    image: Image.Image, path: StrPath, *, quality: int = 90, format: str | None = None
) -> Path:
    """Grava uma imagem de forma atômica (`optimize=True`).

    Args:
        image: imagem do Pillow.
        path: arquivo de destino (o diretório-pai é criado se preciso).
        quality: qualidade de 1 a 95 para JPEG/WEBP (ignorada nos demais formatos).
        format: formato do Pillow (ex.: `"PNG"`, `"JPEG"`); None infere pela extensão. Para
            JPEG, modos com transparência ou paleta (RGBA, P...) são convertidos para RGB.

    Returns:
        Caminho absoluto do arquivo gravado.

    Raises:
        ImageProcessingError: formato desconhecido ou falha de codificação ou escrita.
    """
    target = Path(path)
    data = _encode(image, _format_for(target, format), quality)
    try:
        written = filesystem_utils.atomic_write_bytes(target, data)
    except FileOperationError as exc:
        raise ImageProcessingError(exc.message, context=exc.context) from exc
    log.debug("save_image: {}", written)
    return written


def get_image_info(source: ImageSource) -> ImageInfo:
    """Metadados de uma imagem (dimensões, formato, modo e tamanho do arquivo).

    Args:
        source: caminho ou imagem do Pillow.

    Returns:
        `ImageInfo` (com `size_bytes` None para imagens em memória).

    Raises:
        ImageProcessingError: mesmas condições de `open_image`.
    """
    if isinstance(source, Image.Image):
        return ImageInfo(source.width, source.height, source.format, source.mode, None)
    path = Path(source)
    image = open_image(path)
    return ImageInfo(image.width, image.height, image.format, image.mode, path.stat().st_size)


def resize(
    source: ImageSource,
    *,
    width: int | None = None,
    height: int | None = None,
    keep_aspect: bool = True,
) -> Image.Image:
    """Redimensiona uma imagem (filtro LANCZOS).

    Com `keep_aspect`, uma só dimensão calcula a outra na proporção, e as duas juntas definem
    a caixa máxima em que a imagem deve caber. Sem `keep_aspect`, a dimensão omitida fica como
    está.

    Args:
        source: caminho ou imagem do Pillow.
        width: nova largura em pixels.
        height: nova altura em pixels.
        keep_aspect: preserva a proporção original.

    Returns:
        Nova imagem redimensionada.

    Raises:
        ImageProcessingError: nenhuma dimensão informada, dimensão não positiva ou mesmas
            condições de `open_image`.
    """
    if width is None and height is None:
        raise ImageProcessingError("Informe width e/ou height para redimensionar")
    if (width is not None and width <= 0) or (height is not None and height <= 0):
        raise ImageProcessingError("As dimensões devem ser maiores que zero")
    image = open_image(source)
    original_width, original_height = image.size
    if keep_aspect:
        scales = [
            target / original
            for target, original in ((width, original_width), (height, original_height))
            if target is not None
        ]
        scale = min(scales)
        size = (max(1, round(original_width * scale)), max(1, round(original_height * scale)))
    else:
        size = (width or original_width, height or original_height)
    return image.resize(size, Image.Resampling.LANCZOS)


def crop(source: ImageSource, box: tuple[int, int, int, int]) -> Image.Image:
    """Recorta uma região da imagem.

    Args:
        source: caminho ou imagem do Pillow.
        box: `(left, top, right, bottom)` em pixels, dentro dos limites da imagem.

    Returns:
        Nova imagem recortada.

    Raises:
        ImageProcessingError: caixa fora dos limites ou vazia, ou mesmas condições de
            `open_image`.
    """
    image = open_image(source)
    left, top, right, bottom = box
    if not (0 <= left < right <= image.width and 0 <= top < bottom <= image.height):
        raise ImageProcessingError(
            f"Região de recorte {box} fora dos limites da imagem {image.width}x{image.height}"
        )
    return image.crop(box)


def rotate(source: ImageSource, degrees: float, *, expand: bool = True) -> Image.Image:
    """Gira a imagem no sentido anti-horário (filtro BICUBIC).

    Args:
        source: caminho ou imagem do Pillow.
        degrees: ângulo em graus (negativo gira no sentido horário).
        expand: aumenta a tela para caber a imagem inteira.

    Returns:
        Nova imagem girada.

    Raises:
        ImageProcessingError: mesmas condições de `open_image`.
    """
    return open_image(source).rotate(degrees, resample=Image.Resampling.BICUBIC, expand=expand)


def to_grayscale(source: ImageSource) -> Image.Image:
    """Converte a imagem para tons de cinza (modo `L`).

    Args:
        source: caminho ou imagem do Pillow.

    Returns:
        Nova imagem em tons de cinza.

    Raises:
        ImageProcessingError: mesmas condições de `open_image`.
    """
    return open_image(source).convert("L")


def convert_format(src: StrPath, target_format: str, dst: StrPath | None = None) -> Path:
    """Converte uma imagem para outro formato.

    Args:
        src: imagem de origem.
        target_format: formato de destino (ex.: `"JPEG"`, `"JPG"`, `"PNG"`, `"WEBP"`).
        dst: arquivo de destino; None usa o mesmo nome com a extensão do formato
            (JPEG → `.jpg`).

    Returns:
        Caminho absoluto do arquivo convertido.

    Raises:
        ImageProcessingError: formato não suportado, origem inválida ou falha de escrita.
    """
    fmt = _normalize_format(target_format)
    source = Path(src)
    target = Path(dst) if dst is not None else source.with_suffix(_extension_for(fmt))
    return save_image(open_image(source), target, format=fmt)


def compress_image(
    src: StrPath,
    dst: StrPath,
    *,
    quality: int = 70,
    max_size: tuple[int, int] | None = (1920, 1080),
) -> Path:
    """Reduz o tamanho de uma imagem (dimensão máxima e qualidade).

    Args:
        src: imagem de origem.
        dst: arquivo de destino (formato pela extensão).
        quality: qualidade de gravação (JPEG/WEBP).
        max_size: caixa máxima `(largura, altura)` preservando a proporção (`thumbnail`); None
            mantém as dimensões.

    Returns:
        Caminho absoluto do arquivo gravado.

    Raises:
        ImageProcessingError: origem inválida, formato desconhecido ou falha de escrita.
    """
    image = open_image(src)
    if max_size is not None:
        image.thumbnail(max_size, Image.Resampling.LANCZOS)
    return save_image(image, dst, quality=quality)


def compare_images(a: ImageSource, b: ImageSource) -> float:
    """Similaridade entre duas imagens, de 0 a 1.

    Calcula `1 - média(ImageChops.difference) / 255` em tons de cinza; `b` é redimensionada
    para o tamanho de `a` quando difere.

    Args:
        a: imagem de referência.
        b: imagem comparada.

    Returns:
        1.0 para imagens idênticas; quanto menor, mais diferentes.

    Raises:
        ImageProcessingError: mesmas condições de `open_image`.
    """
    first = open_image(a).convert("L")
    second = open_image(b).convert("L")
    if second.size != first.size:
        second = second.resize(first.size, Image.Resampling.LANCZOS)
    mean = ImageStat.Stat(ImageChops.difference(first, second)).mean[0]
    return 1.0 - mean / 255.0


def to_base64(source: ImageSource, *, format: str = "PNG") -> str:
    """Codifica a imagem em base64 (ex.: para embutir em HTML ou enviar por API).

    Args:
        source: caminho ou imagem do Pillow.
        format: formato da imagem codificada.

    Returns:
        Texto base64 (sem o prefixo `data:`).

    Raises:
        ImageProcessingError: formato não suportado ou mesmas condições de `open_image`.
    """
    data = _encode(open_image(source), _normalize_format(format), 90)
    return base64.b64encode(data).decode("ascii")


def from_base64(data: str) -> Image.Image:
    """Decodifica uma imagem em base64 (aceita também o formato `data:image/...;base64,`).

    Args:
        data: texto base64.

    Returns:
        Imagem carregada.

    Raises:
        ImageProcessingError: base64 inválido ou conteúdo que não é imagem.
    """
    payload = data.strip()
    if payload.startswith("data:") and "," in payload:
        payload = payload.split(",", 1)[1]
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ImageProcessingError(f"Texto base64 inválido: {exc}") from exc
    return _decode_image(raw, "em base64")


def ocr_image(
    source: ImageSource, *, lang: str = "por", tesseract_cmd: StrPath | None = None
) -> str:
    """Extrai texto de uma imagem com Tesseract OCR (`pytesseract.image_to_string`).

    Recurso opcional: requer `pip install rpa-3003[ocr]` e o Tesseract OCR para Windows, com o
    pacote do idioma pedido (`por` para português).

    Args:
        source: caminho ou imagem do Pillow.
        lang: idioma(s) do Tesseract (ex.: `"por"`, `"por+eng"`).
        tesseract_cmd: caminho do `tesseract.exe`, quando não estiver no PATH.

    Returns:
        Texto reconhecido.

    Raises:
        ImageProcessingError: `pytesseract` ou Tesseract ausente (com a instrução de
            instalação), falha do OCR ou mesmas condições de `open_image`.
    """
    try:
        import pytesseract
    except ImportError as exc:
        raise ImageProcessingError(_TESSERACT_MISSING) from exc
    image = open_image(source)
    if tesseract_cmd is not None:
        pytesseract.pytesseract.tesseract_cmd = str(tesseract_cmd)
    try:
        return str(pytesseract.image_to_string(image, lang=lang))
    except pytesseract.TesseractNotFoundError as exc:
        raise ImageProcessingError(_TESSERACT_MISSING) from exc
    except (pytesseract.TesseractError, RuntimeError, OSError) as exc:
        raise ImageProcessingError(f"Falha no OCR: {exc}") from exc
