"""Testes de `utils/images_utils.py` (RF-042); imagens geradas em fixture com Pillow."""

from __future__ import annotations

import base64
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from PIL import Image, ImageDraw

from rpa_3003.core.exceptions import FileOperationError, ImageProcessingError
from rpa_3003.utils import filesystem_utils, images_utils


@pytest.fixture
def png_400x200(tmp_path: Path) -> Path:
    image = Image.new("RGB", (400, 200), "white")
    ImageDraw.Draw(image).rectangle((50, 50, 150, 150), fill="black")
    path = tmp_path / "tela.png"
    image.save(path)
    return path


@pytest.fixture
def rgba_png(tmp_path: Path) -> Path:
    path = tmp_path / "a.png"
    Image.new("RGBA", (40, 30), (255, 0, 0, 128)).save(path)
    return path


# --- Critérios de aceitação de RF-042 -----------------------------------------------------


def test_resize_keeps_aspect_with_width(png_400x200: Path) -> None:
    assert images_utils.resize(png_400x200, width=100).size == (100, 50)


def test_compare_identical_and_different_sizes(png_400x200: Path) -> None:
    assert images_utils.compare_images(png_400x200, png_400x200) == 1.0
    smaller = images_utils.resize(png_400x200, width=200)
    similarity = images_utils.compare_images(png_400x200, smaller)  # b redimensionada para a
    assert 0.9 < similarity <= 1.0
    inverted = Image.new("L", (400, 200), "black")
    assert images_utils.compare_images(Image.new("L", (400, 200), "white"), inverted) == 0.0


def test_ocr_without_tesseract_installed(
    png_400x200: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "pytesseract", None)  # pytesseract ausente
    with pytest.raises(ImageProcessingError) as info:
        images_utils.ocr_image(png_400x200)
    assert str(info.value) == (
        "Tesseract não encontrado. Instale o Tesseract OCR para Windows e informe "
        "tesseract_cmd ou adicione-o ao PATH"
    )


def test_convert_rgba_png_to_jpeg(rgba_png: Path) -> None:
    converted = images_utils.convert_format(rgba_png, "JPEG")
    assert converted == rgba_png.with_suffix(".jpg") and converted.is_absolute()
    with Image.open(converted) as image:
        assert image.format == "JPEG"
        assert image.mode == "RGB"


# --- open / save / info -------------------------------------------------------------------


def test_open_image_releases_file_and_copies_images(png_400x200: Path) -> None:
    image = images_utils.open_image(png_400x200)
    assert image.size == (400, 200) and image.format == "PNG"
    png_400x200.unlink()  # o arquivo não fica bloqueado (Windows)
    copy = images_utils.open_image(image)
    assert copy is not image and copy.size == image.size


def test_open_image_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ImageProcessingError, match="Imagem não encontrada"):
        images_utils.open_image(tmp_path / "nao.png")
    not_image = tmp_path / "texto.png"
    not_image.write_text("não sou imagem", encoding="utf-8")
    with pytest.raises(ImageProcessingError, match="Falha ao abrir a imagem") as info:
        images_utils.open_image(not_image)
    assert info.value.__cause__ is not None

    def denied(self: Path) -> bytes:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "read_bytes", denied)
    with pytest.raises(ImageProcessingError, match="Acesso negado"):
        images_utils.open_image(not_image)


def test_save_image_infers_format_and_converts_for_jpeg(tmp_path: Path) -> None:
    palette = Image.new("P", (10, 10))
    saved = images_utils.save_image(palette, tmp_path / "out" / "a.jpeg", quality=80)
    assert saved.is_absolute()
    with Image.open(saved) as image:
        assert image.format == "JPEG" and image.mode == "RGB"
    explicit = images_utils.save_image(palette, tmp_path / "sem_extensao", format="png")
    with Image.open(explicit) as image:
        assert image.format == "PNG"


def test_save_image_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    image = Image.new("RGB", (5, 5))
    with pytest.raises(ImageProcessingError, match="inferir o formato"):
        images_utils.save_image(image, tmp_path / "a.desconhecida")
    with pytest.raises(ImageProcessingError, match="não suportado para gravação"):
        images_utils.save_image(image, tmp_path / "a.png", format="XYZ")
    with pytest.raises(ImageProcessingError, match="Falha ao codificar"):
        images_utils.save_image(Image.new("CMYK", (5, 5)), tmp_path / "a.png")

    def boom(path: object, data: bytes) -> Path:
        raise FileOperationError("Falha ao gravar 'a.png'")

    monkeypatch.setattr(filesystem_utils, "atomic_write_bytes", boom)
    with pytest.raises(ImageProcessingError, match="Falha ao gravar"):
        images_utils.save_image(image, tmp_path / "a.png")


def test_get_image_info(png_400x200: Path) -> None:
    info = images_utils.get_image_info(png_400x200)
    assert info == images_utils.ImageInfo(400, 200, "PNG", "RGB", png_400x200.stat().st_size)
    in_memory = images_utils.get_image_info(Image.new("L", (3, 4)))
    assert in_memory == images_utils.ImageInfo(3, 4, None, "L", None)


# --- Transformações -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"height": 50}, (100, 50)),
        ({"width": 100, "height": 100}, (100, 50)),
        ({"width": 400, "height": 20}, (40, 20)),
        ({"width": 100, "keep_aspect": False}, (100, 200)),
        ({"width": 120, "height": 30, "keep_aspect": False}, (120, 30)),
        ({"width": 1}, (1, 1)),
    ],
)
def test_resize_variants(
    png_400x200: Path, kwargs: dict[str, Any], expected: tuple[int, int]
) -> None:
    assert images_utils.resize(png_400x200, **kwargs).size == expected


def test_resize_errors(png_400x200: Path) -> None:
    with pytest.raises(ImageProcessingError, match="Informe width"):
        images_utils.resize(png_400x200)
    with pytest.raises(ImageProcessingError, match="maiores que zero"):
        images_utils.resize(png_400x200, width=0)
    with pytest.raises(ImageProcessingError, match="maiores que zero"):
        images_utils.resize(png_400x200, height=-5)


def test_crop(png_400x200: Path) -> None:
    region = images_utils.crop(png_400x200, (50, 50, 150, 150))
    assert region.size == (100, 100)
    assert region.getpixel((10, 10)) == (0, 0, 0)
    for box in [(-1, 0, 10, 10), (0, 0, 401, 10), (10, 10, 10, 20), (0, 50, 10, 40)]:
        with pytest.raises(ImageProcessingError, match="fora dos limites"):
            images_utils.crop(png_400x200, box)


def test_rotate_and_grayscale(png_400x200: Path) -> None:
    assert images_utils.rotate(png_400x200, 90).size == (200, 400)
    assert images_utils.rotate(png_400x200, 90, expand=False).size == (400, 200)
    gray = images_utils.to_grayscale(png_400x200)
    assert gray.mode == "L" and gray.size == (400, 200)


def test_convert_format_variants(png_400x200: Path, tmp_path: Path) -> None:
    webp = images_utils.convert_format(png_400x200, "webp")
    assert webp.suffix == ".webp"
    tif = images_utils.convert_format(png_400x200, "TIF")
    assert tif.suffix == ".tif"
    explicit = images_utils.convert_format(png_400x200, "jpg", tmp_path / "x" / "saida.jpeg")
    assert explicit == tmp_path / "x" / "saida.jpeg"
    pcx = images_utils.convert_format(png_400x200, "PCX")
    assert pcx.suffix == ".pcx"
    with pytest.raises(ImageProcessingError, match="não suportado"):
        images_utils.convert_format(png_400x200, "RAR")


def test_extension_for_unregistered_format() -> None:
    assert images_utils._extension_for("PCX") == ".pcx"
    assert images_utils._extension_for("FORMATO_SEM_EXTENSAO") == ".formato_sem_extensao"


def test_compress_image(tmp_path: Path) -> None:
    big = tmp_path / "grande.png"
    Image.new("RGB", (3000, 1500), "blue").save(big)
    compressed = images_utils.compress_image(big, tmp_path / "pequena.jpg", quality=50)
    with Image.open(compressed) as image:
        assert image.size == (1920, 960)
        assert image.format == "JPEG"
    same_size = images_utils.compress_image(big, tmp_path / "igual.jpg", max_size=None)
    with Image.open(same_size) as image:
        assert image.size == (3000, 1500)


# --- base64 -------------------------------------------------------------------------------


def test_base64_round_trip(png_400x200: Path) -> None:
    encoded = images_utils.to_base64(png_400x200)
    assert base64.b64decode(encoded).startswith(b"\x89PNG")
    decoded = images_utils.from_base64(encoded)
    assert decoded.size == (400, 200)
    assert images_utils.compare_images(decoded, png_400x200) == 1.0
    data_uri = f"data:image/png;base64,{encoded}"
    assert images_utils.from_base64(data_uri).size == (400, 200)
    jpeg = images_utils.to_base64(Image.new("RGBA", (5, 5)), format="JPEG")
    assert base64.b64decode(jpeg).startswith(b"\xff\xd8")


def test_from_base64_errors() -> None:
    with pytest.raises(ImageProcessingError, match="base64 inválido"):
        images_utils.from_base64("@@@ não é base64 @@@")
    with pytest.raises(ImageProcessingError, match="Falha ao abrir a imagem em base64"):
        images_utils.from_base64(base64.b64encode(b"texto").decode())


# --- OCR (pytesseract simulado) -----------------------------------------------------------


class _TesseractNotFoundError(OSError):
    pass


class _TesseractError(RuntimeError):
    pass


def _fake_pytesseract(monkeypatch: pytest.MonkeyPatch, result: Any) -> ModuleType:
    module = ModuleType("pytesseract")
    module.pytesseract = ModuleType("pytesseract.pytesseract")  # type: ignore[attr-defined]
    module.pytesseract.tesseract_cmd = "tesseract"  # type: ignore[attr-defined]
    module.TesseractNotFoundError = _TesseractNotFoundError  # type: ignore[attr-defined]
    module.TesseractError = _TesseractError  # type: ignore[attr-defined]
    module.calls = []  # type: ignore[attr-defined]

    def image_to_string(image: Image.Image, lang: str) -> str:
        module.calls.append((image.size, lang))  # type: ignore[attr-defined]
        if isinstance(result, BaseException):
            raise result
        return str(result)

    module.image_to_string = image_to_string  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pytesseract", module)
    return module


def test_ocr_image_with_pytesseract(png_400x200: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _fake_pytesseract(monkeypatch, "Texto reconhecido")
    text = images_utils.ocr_image(png_400x200, lang="por+eng", tesseract_cmd=Path("C:/t/t.exe"))
    assert text == "Texto reconhecido"
    assert module.calls == [((400, 200), "por+eng")]  # type: ignore[attr-defined]
    assert module.pytesseract.tesseract_cmd == str(Path("C:/t/t.exe"))  # type: ignore[attr-defined]


def test_ocr_image_tesseract_not_found(png_400x200: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_pytesseract(monkeypatch, _TesseractNotFoundError("tesseract is not installed"))
    with pytest.raises(ImageProcessingError, match="Tesseract não encontrado"):
        images_utils.ocr_image(png_400x200)


def test_ocr_image_failure(png_400x200: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_pytesseract(monkeypatch, _TesseractError("idioma 'xyz' ausente"))
    with pytest.raises(ImageProcessingError, match="Falha no OCR: idioma 'xyz' ausente"):
        images_utils.ocr_image(png_400x200, lang="xyz")
