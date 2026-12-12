"""Testes de `bots/desktop_bot.py` (RF-031 a RF-033) com `pyautogui`, `pyperclip` e
`pywinauto` simulados.

Os módulos simulados entram em `sys.modules` antes da criação do `DesktopBot` (que os importa no
`__init__`), e `sys.platform` é forçado para `win32`: nenhum teste toca a tela, o mouse, o
teclado, a área de transferência ou processos reais.
"""

from __future__ import annotations

import ctypes
import subprocess
import sys
from collections import namedtuple
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, call

import psutil
import pytest
from PIL import Image

from rpa_3003.bots import desktop_bot
from rpa_3003.bots.desktop_bot import POLL_INTERVAL_S, DesktopBot, Match
from rpa_3003.core.exceptions import (
    ConfigError,
    DesktopError,
    FileOperationError,
    ImageNotFoundError,
    WindowNotFoundError,
)
from rpa_3003.core.logger import setup_logging

ReadLines = Callable[[Path], list[str]]
Box = namedtuple("Box", "left top width height")  # mesmo formato do pyscreeze.Box
SECRET = "S3nh@-do-ERP"


class ImageNotFoundException(Exception):  # noqa: N818 - nome do pyautogui
    """Equivalente ao pyautogui.ImageNotFoundException."""


class FailSafeException(Exception):  # noqa: N818 - nome do pyautogui
    """Equivalente ao pyautogui.FailSafeException."""


class PywinautoTimeoutError(RuntimeError):
    """Equivalente ao pywinauto.timings.TimeoutError."""


@pytest.fixture
def fakes(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Instala os módulos simulados, força `sys.platform` e desliga a DPI awareness real."""
    pyautogui = MagicMock(name="pyautogui")
    pyautogui.ImageNotFoundException = ImageNotFoundException
    pyautogui.FailSafeException = FailSafeException
    pyautogui.PAUSE = 0.1
    pyautogui.FAILSAFE = True
    pyautogui.locateOnScreen.return_value = None
    pyautogui.size.return_value = (1920, 1080)
    pyautogui.screenshot.return_value = Image.new("RGB", (40, 30), "white")

    pyperclip = MagicMock(name="pyperclip")
    pyperclip.paste.return_value = "conteúdo original"

    pywinauto = MagicMock(name="pywinauto")
    pywinauto.timings.TimeoutError = PywinautoTimeoutError

    monkeypatch.setitem(sys.modules, "pyautogui", pyautogui)
    monkeypatch.setitem(sys.modules, "pyperclip", pyperclip)
    monkeypatch.setitem(sys.modules, "pywinauto", pywinauto)
    monkeypatch.setattr(sys, "platform", "win32")
    dpi = MagicMock(name="_enable_dpi_awareness")
    monkeypatch.setattr(desktop_bot, "_enable_dpi_awareness", dpi)
    return SimpleNamespace(pyautogui=pyautogui, pyperclip=pyperclip, pywinauto=pywinauto, dpi=dpi)


@pytest.fixture
def images(tmp_path: Path) -> Path:
    directory = tmp_path / "imagens"
    directory.mkdir()
    Image.new("RGB", (10, 10), "red").save(directory / "btn.png")
    return directory


@pytest.fixture
def bot(fakes: SimpleNamespace, images: Path) -> DesktopBot:
    return DesktopBot(images_dir=images, default_timeout_s=0.3)


@pytest.fixture
def window(fakes: SimpleNamespace) -> MagicMock:
    """WindowSpecification simulada devolvida por `Desktop(backend).window(...)`."""
    spec = MagicMock(name="WindowSpecification")
    spec.is_minimized.return_value = False
    spec.exists.return_value = True
    fakes.pywinauto.Desktop.return_value.window.return_value = spec
    return spec


@pytest.fixture
def executable(tmp_path: Path) -> Path:
    path = tmp_path / "apps" / "erp.exe"
    path.parent.mkdir()
    path.write_bytes(b"MZ")
    return path


# --- Tipos, constantes e inicialização --------------------------------------------------


def test_match_center_and_constants() -> None:
    match = Match(left=10, top=20, width=30, height=40)
    assert match.center == (25, 40)
    assert Match(0, 0, 5, 5).center == (2, 2)
    assert POLL_INTERVAL_S == 0.25
    with pytest.raises(AttributeError):
        match.left = 1  # type: ignore[misc]
    assert desktop_bot.__all__ == ["POLL_INTERVAL_S", "DesktopBot", "Match", "MouseButton"]


def test_failsafe_default_and_disabled(fakes: SimpleNamespace) -> None:
    DesktopBot()
    assert fakes.pyautogui.FAILSAFE is True
    assert fakes.pyautogui.PAUSE == 0.1

    DesktopBot(failsafe=False, action_pause_s=0.5)
    assert fakes.pyautogui.FAILSAFE is False
    assert fakes.pyautogui.PAUSE == 0.5
    assert fakes.dpi.call_count == 2


def test_context_manager_restores_pyautogui_settings(fakes: SimpleNamespace) -> None:
    with DesktopBot(failsafe=False, action_pause_s=0.0) as bot:
        assert isinstance(bot, DesktopBot)
        assert fakes.pyautogui.FAILSAFE is False
    assert fakes.pyautogui.FAILSAFE is True
    assert fakes.pyautogui.PAUSE == 0.1


def test_dpi_awareness_is_enabled_before_importing_pyautogui(
    fakes: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []
    real_import = desktop_bot.importlib.import_module
    fakes.dpi.side_effect = lambda: order.append("dpi")

    def recording_import(name: str) -> Any:
        order.append(name)
        return real_import(name)

    monkeypatch.setattr(desktop_bot.importlib, "import_module", recording_import)
    DesktopBot()
    assert order == ["dpi", "pyautogui", "pyperclip", "pywinauto"]


def test_outside_windows_raises_desktop_error(
    fakes: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(DesktopError, match="requer Windows"):
        DesktopBot()


def test_invalid_backend_raises_config_error(fakes: SimpleNamespace) -> None:
    with pytest.raises(ConfigError, match="Backend inválido: 'java'"):
        DesktopBot(backend="java")  # type: ignore[arg-type]


def test_missing_dependency_has_install_hint(
    fakes: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "pywinauto", None)
    with pytest.raises(DesktopError) as info:
        DesktopBot()
    assert str(info.value) == (
        "Dependência 'pywinauto' não instalada. Instale com: pip install pywinauto"
    )
    assert isinstance(info.value.__cause__, ImportError)


@pytest.mark.parametrize(
    ("shcore_result", "expect_fallback"),
    [(0, False), (desktop_bot._E_ACCESSDENIED, True), (1, True)],
)
def test_enable_dpi_awareness(
    monkeypatch: pytest.MonkeyPatch, shcore_result: int, expect_fallback: bool
) -> None:
    windll = MagicMock(name="windll")
    windll.shcore.SetProcessDpiAwareness.return_value = shcore_result
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", windll, raising=False)

    desktop_bot._enable_dpi_awareness()

    windll.shcore.SetProcessDpiAwareness.assert_called_once_with(2)
    assert windll.user32.SetProcessDPIAware.called is expect_fallback


def test_enable_dpi_awareness_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path, console=False)
    windll = MagicMock(name="windll")
    windll.shcore.SetProcessDpiAwareness.side_effect = AttributeError("shcore ausente")
    windll.user32.SetProcessDPIAware.side_effect = OSError("user32 ausente")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", windll, raising=False)

    desktop_bot._enable_dpi_awareness()

    assert any("[WARNING]" in line and "DPI awareness" in line for line in read_log_lines(tmp_path))


def test_enable_dpi_awareness_is_noop_outside_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    windll = MagicMock(name="windll")
    monkeypatch.setattr(ctypes, "windll", windll, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    desktop_bot._enable_dpi_awareness()
    assert windll.mock_calls == []


# --- RF-031: imagens na tela ------------------------------------------------------------


def test_find_image_returns_match(bot: DesktopBot, fakes: SimpleNamespace, images: Path) -> None:
    fakes.pyautogui.locateOnScreen.return_value = Box(10, 20, 30, 40)

    match = bot.find_image("btn.png")

    assert match == Match(left=10, top=20, width=30, height=40)
    assert match is not None and match.center == (25, 40)
    fakes.pyautogui.locateOnScreen.assert_called_once_with(
        str(images / "btn.png"), confidence=0.9, region=None, grayscale=False
    )


def test_find_image_options_and_absolute_path(
    bot: DesktopBot, fakes: SimpleNamespace, images: Path
) -> None:
    fakes.pyautogui.locateOnScreen.return_value = (1, 2, 3, 4)
    bot.find_image(images / "btn.png", confidence=0.75, region=(0, 0, 100, 50), grayscale=True)
    fakes.pyautogui.locateOnScreen.assert_called_once_with(
        str(images / "btn.png"), confidence=0.75, region=(0, 0, 100, 50), grayscale=True
    )


@pytest.mark.parametrize("not_found", ["exception", "none"])
def test_image_not_found_until_timeout(
    bot: DesktopBot, fakes: SimpleNamespace, images: Path, not_found: str
) -> None:
    if not_found == "exception":
        fakes.pyautogui.locateOnScreen.side_effect = ImageNotFoundException("não achou")

    assert bot.find_image("btn.png") is None
    assert fakes.pyautogui.locateOnScreen.call_count == 1

    with pytest.raises(ImageNotFoundError) as info:
        bot.wait_image("btn.png", confidence=0.8, timeout=0.6)
    assert str(info.value) == (
        f"Imagem '{images / 'btn.png'}' não encontrada na tela (confidence=0.8, timeout=0.6s)"
    )
    assert fakes.pyautogui.locateOnScreen.call_count >= 3  # polling a cada 0,25 s


def test_wait_image_uses_default_timeout_and_confidence(
    bot: DesktopBot, fakes: SimpleNamespace
) -> None:
    with pytest.raises(ImageNotFoundError, match=r"\(confidence=0\.9, timeout=0\.3s\)$"):
        bot.wait_image("btn.png")


def test_find_image_succeeds_while_polling(bot: DesktopBot, fakes: SimpleNamespace) -> None:
    fakes.pyautogui.locateOnScreen.side_effect = [None, ImageNotFoundException(), Box(5, 5, 2, 2)]
    assert bot.wait_image("btn.png", timeout=2) == Match(5, 5, 2, 2)


def test_missing_image_file_raises_before_searching(
    bot: DesktopBot, fakes: SimpleNamespace, images: Path
) -> None:
    with pytest.raises(FileOperationError, match="Imagem de referência não encontrada"):
        bot.find_image("inexistente.png")
    with pytest.raises(FileOperationError, match=r"inexistente\.png"):
        bot.wait_image("inexistente.png")
    fakes.pyautogui.locateOnScreen.assert_not_called()


def test_relative_image_without_images_dir_uses_cwd(
    fakes: SimpleNamespace, images: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(images)
    DesktopBot().find_image("btn.png")
    assert fakes.pyautogui.locateOnScreen.call_args.args[0] == str(images / "btn.png")


def test_locate_errors_are_wrapped(bot: DesktopBot, fakes: SimpleNamespace) -> None:
    fakes.pyautogui.locateOnScreen.side_effect = NotImplementedError("confidence requer OpenCV")
    with pytest.raises(DesktopError, match="Dependência 'opencv-python' não instalada"):
        bot.find_image("btn.png")

    fakes.pyautogui.locateOnScreen.side_effect = OSError("screen grab failed")
    with pytest.raises(DesktopError, match="na tela: screen grab failed"):
        bot.find_image("btn.png")


def test_exists_and_vanish(bot: DesktopBot, fakes: SimpleNamespace) -> None:
    assert bot.exists("btn.png") is False
    fakes.pyautogui.locateOnScreen.return_value = Box(1, 1, 1, 1)
    assert bot.exists("btn.png", timeout=0.1) is True

    with pytest.raises(DesktopError, match=r"ainda visível na tela após 0\.3s"):
        bot.wait_image_vanish("btn.png")

    fakes.pyautogui.locateOnScreen.side_effect = [Box(1, 1, 1, 1), Box(1, 1, 1, 1), None]
    fakes.pyautogui.locateOnScreen.return_value = None
    bot.wait_image_vanish("btn.png", timeout=2)


def test_click_image_clicks_center_plus_offset(bot: DesktopBot, fakes: SimpleNamespace) -> None:
    fakes.pyautogui.locateOnScreen.return_value = Box(10, 20, 30, 40)

    match = bot.click_image("btn.png", offset=(80, -5), button="right", clicks=2)

    assert match == Match(10, 20, 30, 40)
    fakes.pyautogui.click.assert_called_once_with(x=105, y=35, clicks=2, button="right")


# --- RF-032: teclado e mouse ------------------------------------------------------------


def test_type_text_non_ascii_uses_clipboard_and_restores(
    bot: DesktopBot, fakes: SimpleNamespace
) -> None:
    bot.type_text("Conciliação")

    assert fakes.pyperclip.copy.call_args_list == [call("Conciliação"), call("conteúdo original")]
    fakes.pyautogui.hotkey.assert_called_once_with("ctrl", "v")
    fakes.pyautogui.write.assert_not_called()


def test_type_text_ascii_uses_write(bot: DesktopBot, fakes: SimpleNamespace) -> None:
    bot.type_text("abc")

    fakes.pyautogui.write.assert_called_once_with("abc", interval=0.02)
    fakes.pyperclip.copy.assert_not_called()


def test_type_text_clipboard_can_be_forced(bot: DesktopBot, fakes: SimpleNamespace) -> None:
    bot.type_text("abc", use_clipboard=True)
    bot.type_text("ação", use_clipboard=False, interval_s=0.0)

    assert fakes.pyperclip.copy.call_args_list == [call("abc"), call("conteúdo original")]
    fakes.pyautogui.write.assert_called_once_with("ação", interval=0.0)


def test_type_text_restores_clipboard_even_when_paste_fails(
    bot: DesktopBot, fakes: SimpleNamespace
) -> None:
    fakes.pyautogui.hotkey.side_effect = RuntimeError("teclado travado")

    with pytest.raises(DesktopError, match="Falha ao colar o texto: teclado travado"):
        bot.type_text("Relatório")

    assert fakes.pyperclip.copy.call_args_list[-1] == call("conteúdo original")


def test_type_text_when_clipboard_cannot_be_read(
    bot: DesktopBot, fakes: SimpleNamespace, tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path, console=False)
    fakes.pyperclip.paste.side_effect = RuntimeError("área ocupada")
    fakes.pyperclip.copy.side_effect = [None, RuntimeError("não deveria restaurar")]

    bot.type_text("Relatório")

    assert fakes.pyperclip.copy.call_args_list == [call("Relatório")]
    assert any("não preservado" in line for line in read_log_lines(tmp_path))


def test_type_text_warns_when_restore_fails(
    bot: DesktopBot, fakes: SimpleNamespace, tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path, console=False)
    fakes.pyperclip.copy.side_effect = [None, RuntimeError("bloqueada")]
    bot.type_text("Relatório")
    assert any("não restaurada" in line for line in read_log_lines(tmp_path))


def test_type_text_sensitive_clears_clipboard_that_could_not_be_read(
    bot: DesktopBot, fakes: SimpleNamespace
) -> None:
    fakes.pyperclip.paste.side_effect = RuntimeError("área ocupada")

    bot.type_text(SECRET, sensitive=True, use_clipboard=True)

    assert fakes.pyperclip.copy.call_args_list == [call(SECRET), call("")]


def test_type_text_sensitive_clears_clipboard_when_paste_fails(
    bot: DesktopBot, fakes: SimpleNamespace
) -> None:
    fakes.pyperclip.paste.side_effect = RuntimeError("área ocupada")
    fakes.pyautogui.hotkey.side_effect = RuntimeError("teclado travado")

    with pytest.raises(DesktopError, match="Falha ao colar o texto"):
        bot.type_text(SECRET, sensitive=True, use_clipboard=True)

    assert fakes.pyperclip.copy.call_args_list[-1] == call("")


def test_type_text_retries_the_clipboard_restore(
    bot: DesktopBot, fakes: SimpleNamespace, tmp_path: Path, read_log_lines: ReadLines
) -> None:
    """A área de transferência ocupada por um instante não pode deixar a senha nela."""
    setup_logging(tmp_path, console=False)
    fakes.pyperclip.copy.side_effect = [None, RuntimeError("ocupada"), None]

    bot.type_text(SECRET, sensitive=True, use_clipboard=True)

    assert fakes.pyperclip.copy.call_args_list[-1] == call("conteúdo original")
    assert read_log_lines(tmp_path) == []


def test_type_text_sensitive_reports_secret_left_in_clipboard(
    bot: DesktopBot, fakes: SimpleNamespace, tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path, console=False)
    fakes.pyperclip.copy.side_effect = [None, *[RuntimeError("bloqueada")] * 3]

    bot.type_text(SECRET, sensitive=True, use_clipboard=True)

    [line] = read_log_lines(tmp_path)
    assert "[ERROR]" in line and "ainda pode conter o texto sensível" in line
    assert SECRET not in line


def test_type_text_sensitive_logs_mask(
    bot: DesktopBot, fakes: SimpleNamespace, tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path, level="DEBUG", console=False)

    bot.type_text(SECRET, sensitive=True)
    bot.type_text("usuário.teste")
    bot.hotkey("ctrl", SECRET)  # o segredo registrado é mascarado em qualquer log posterior

    lines = read_log_lines(tmp_path)
    assert any(line.endswith("Digitando texto: ****") for line in lines)
    assert any(
        line.endswith("Digitando texto (área de transferência): usuário.teste") for line in lines
    )
    assert not any(SECRET in line for line in lines)
    fakes.pyautogui.write.assert_called_once_with(SECRET, interval=0.02)


@pytest.mark.parametrize(
    ("method", "args", "kwargs", "function", "expected_args", "expected_kwargs"),
    [
        ("click", (5, 6), {}, "click", (), {"x": 5, "y": 6, "clicks": 1, "button": "left"}),
        ("double_click", (5, 6), {}, "doubleClick", (), {"x": 5, "y": 6}),
        ("right_click", (5, 6), {}, "rightClick", (), {"x": 5, "y": 6}),
        ("move_to", (5, 6), {"duration_s": 0.2}, "moveTo", (5, 6), {"duration": 0.2}),
        (
            "drag_to",
            (7, 8),
            {"button": "middle"},
            "dragTo",
            (7, 8),
            {"duration": 0.3, "button": "middle"},
        ),
        ("scroll", (-3,), {"x": 1, "y": 2}, "scroll", (-3,), {"x": 1, "y": 2}),
        ("scroll", (5,), {}, "scroll", (5,), {"x": None, "y": None}),
        (
            "press",
            ("enter",),
            {"presses": 2},
            "press",
            ("enter",),
            {"presses": 2, "interval": 0.05},
        ),
        ("hotkey", ("ctrl", "s"), {}, "hotkey", ("ctrl", "s"), {}),
    ],
)
def test_mouse_and_keyboard_delegate_to_pyautogui(
    bot: DesktopBot,
    fakes: SimpleNamespace,
    method: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    function: str,
    expected_args: tuple[Any, ...],
    expected_kwargs: dict[str, Any],
) -> None:
    getattr(bot, method)(*args, **kwargs)
    getattr(fakes.pyautogui, function).assert_called_once_with(*expected_args, **expected_kwargs)


def test_pyautogui_errors_are_wrapped(bot: DesktopBot, fakes: SimpleNamespace) -> None:
    fakes.pyautogui.click.side_effect = FailSafeException("corner")
    with pytest.raises(DesktopError, match=r"^FAILSAFE do pyautogui acionado") as info:
        bot.click(0, 0)
    assert isinstance(info.value.__cause__, FailSafeException)

    fakes.pyautogui.moveTo.side_effect = ValueError("coordenada inválida")
    with pytest.raises(DesktopError, match=r"^Falha ao mover o mouse: coordenada inválida$"):
        bot.move_to(-1, -1)


# --- Tela e área de transferência -------------------------------------------------------


def test_screenshot_returns_image_or_saves_png(
    bot: DesktopBot, fakes: SimpleNamespace, tmp_path: Path
) -> None:
    image = bot.screenshot()
    assert isinstance(image, Image.Image)

    saved = bot.screenshot(tmp_path / "telas" / "erp.png", region=(0, 0, 40, 30))
    assert saved == tmp_path / "telas" / "erp.png"
    with Image.open(saved) as reopened:
        assert reopened.format == "PNG"
        assert reopened.size == (40, 30)
    fakes.pyautogui.screenshot.assert_called_with(region=(0, 0, 40, 30))


def test_black_full_screenshot_reports_locked_session(
    bot: DesktopBot, fakes: SimpleNamespace
) -> None:
    fakes.pyautogui.screenshot.return_value = Image.new("RGB", (40, 30), "black")
    with pytest.raises(DesktopError, match="sessão do Windows pode estar bloqueada"):
        bot.screenshot()
    assert isinstance(bot.screenshot(region=(0, 0, 40, 30)), Image.Image)

    fakes.pyautogui.screenshot.return_value = None
    with pytest.raises(DesktopError, match="não retornou uma imagem"):
        bot.screenshot()


def test_screen_size(bot: DesktopBot) -> None:
    assert bot.screen_size() == (1920, 1080)


def test_clipboard_get_and_set(bot: DesktopBot, fakes: SimpleNamespace) -> None:
    assert bot.get_clipboard() == "conteúdo original"
    bot.set_clipboard("novo")
    fakes.pyperclip.copy.assert_called_once_with("novo")

    fakes.pyperclip.paste.return_value = None
    assert bot.get_clipboard() == ""

    fakes.pyperclip.copy.side_effect = RuntimeError("sem acesso")
    with pytest.raises(
        DesktopError, match=r"^Falha ao gravar na área de transferência: sem acesso"
    ):
        bot.set_clipboard("x")


# --- RF-033: janelas e aplicações -------------------------------------------------------


def test_wait_window_returns_visible_spec(
    bot: DesktopBot, fakes: SimpleNamespace, window: MagicMock
) -> None:
    assert bot.wait_window(".*Bloco de Notas.*", timeout=5) is window

    fakes.pywinauto.Desktop.assert_called_once_with(backend="uia")
    fakes.pywinauto.Desktop.return_value.window.assert_called_once_with(
        title_re=".*Bloco de Notas.*", found_index=0
    )
    window.wait.assert_called_once_with("exists visible", timeout=5)


def test_wait_window_timeout_raises_window_not_found(bot: DesktopBot, window: MagicMock) -> None:
    window.wait.side_effect = PywinautoTimeoutError("timed out")

    with pytest.raises(WindowNotFoundError) as info:
        bot.wait_window(".*ERP Login.*", timeout=0.5)

    assert str(info.value) == "Janela '.*ERP Login.*' não encontrada em 0.5s"
    assert isinstance(info.value.__cause__, PywinautoTimeoutError)


def test_wait_window_other_errors_and_win32_backend(
    fakes: SimpleNamespace, window: MagicMock
) -> None:
    window.wait.side_effect = RuntimeError("UIA indisponível")
    bot = DesktopBot(backend="win32")
    with pytest.raises(DesktopError, match=r"Falha ao aguardar a janela '\.\*': UIA indisponível"):
        bot.wait_window(".*")
    fakes.pywinauto.Desktop.assert_called_with(backend="win32")


def test_start_application_without_title_returns_application(
    bot: DesktopBot, fakes: SimpleNamespace, executable: Path, tmp_path: Path
) -> None:
    app = bot.start_application(executable, args=["--empresa", "Matriz SP"], work_dir=tmp_path)

    assert app is fakes.pywinauto.Application.return_value
    fakes.pywinauto.Application.assert_called_once_with(backend="uia")
    expected = subprocess.list2cmdline([str(executable), "--empresa", "Matriz SP"])
    app.start.assert_called_once_with(expected, timeout=30.0, work_dir=str(tmp_path))


def test_start_application_with_title_returns_window(
    bot: DesktopBot, fakes: SimpleNamespace, executable: Path, window: MagicMock
) -> None:
    result = bot.start_application(executable, title_re=".*ERP Login.*", timeout=12)

    assert result is window
    window.wait.assert_called_once_with("exists visible", timeout=12)


def test_start_application_validations(
    bot: DesktopBot, fakes: SimpleNamespace, executable: Path, tmp_path: Path
) -> None:
    with pytest.raises(FileOperationError, match="Executável não encontrado"):
        bot.start_application(tmp_path / "nao_existe.exe")
    with pytest.raises(FileOperationError, match="Diretório de trabalho não encontrado"):
        bot.start_application(executable, work_dir=tmp_path / "sem_pasta")
    fakes.pywinauto.Application.assert_not_called()

    fakes.pywinauto.Application.return_value.start.side_effect = RuntimeError("acesso negado")
    with pytest.raises(DesktopError, match=r"Falha ao iniciar .*erp\.exe.*: acesso negado"):
        bot.start_application(executable)


def test_start_application_searches_path_for_bare_names(
    bot: DesktopBot, fakes: SimpleNamespace, executable: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(desktop_bot.shutil, "which", lambda name: str(executable))
    bot.start_application("erp.exe")
    command = fakes.pywinauto.Application.return_value.start.call_args.args[0]
    assert command == subprocess.list2cmdline([str(executable)])

    monkeypatch.setattr(desktop_bot.shutil, "which", lambda name: None)
    with pytest.raises(FileOperationError, match="Executável não encontrado"):
        bot.start_application("sumiu.exe")


def test_connect_window(bot: DesktopBot, fakes: SimpleNamespace) -> None:
    app = fakes.pywinauto.Application.return_value

    result = bot.connect_window(".*ERP.*", timeout=3)

    app.connect.assert_called_once_with(title_re=".*ERP.*", timeout=3, found_index=0)
    app.window.assert_called_once_with(title_re=".*ERP.*", found_index=0)
    assert result is app.window.return_value

    app.connect.side_effect = PywinautoTimeoutError("timed out")
    with pytest.raises(
        WindowNotFoundError, match=r"^Janela '\.\*ERP\.\*' não encontrada em 3\.0s$"
    ):
        bot.connect_window(".*ERP.*", timeout=3)

    app.connect.side_effect = RuntimeError("sem privilégio")
    with pytest.raises(DesktopError, match="Falha ao conectar"):
        bot.connect_window(".*ERP.*")


def test_activate_window_restores_minimized(bot: DesktopBot, window: MagicMock) -> None:
    bot.activate_window(".*ERP.*")
    window.restore.assert_not_called()
    window.set_focus.assert_called_once_with()

    window.is_minimized.return_value = True
    bot.activate_window(".*ERP.*")
    window.restore.assert_called_once_with()

    window.set_focus.side_effect = RuntimeError("foco bloqueado")
    with pytest.raises(DesktopError, match="Falha ao ativar a janela"):
        bot.activate_window(".*ERP.*")


def test_close_window_and_window_exists(bot: DesktopBot, window: MagicMock) -> None:
    bot.close_window(".*ERP.*")
    window.close.assert_called_once_with()

    assert bot.window_exists(".*ERP.*") is True
    window.exists.assert_called_with(timeout=0)
    window.exists.return_value = False
    assert bot.window_exists(".*ERP.*") is False


def test_window_not_found_message_on_close(bot: DesktopBot, window: MagicMock) -> None:
    window.wait.side_effect = PywinautoTimeoutError()
    with pytest.raises(WindowNotFoundError, match=r"não encontrada em 10\.0s"):
        bot.close_window(".*Sumiu.*")
    window.close.assert_not_called()


# --- Processos --------------------------------------------------------------------------


@pytest.fixture
def process_tree(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    parent, child = MagicMock(name="parent"), MagicMock(name="child")
    parent.children.return_value = [child]
    process = MagicMock(name="Process", return_value=parent)
    wait_procs = MagicMock(name="wait_procs", return_value=([parent, child], []))
    monkeypatch.setattr(psutil, "Process", process)
    monkeypatch.setattr(psutil, "wait_procs", wait_procs)
    return SimpleNamespace(parent=parent, child=child, process=process, wait_procs=wait_procs)


def test_kill_process_terminates_tree(bot: DesktopBot, process_tree: SimpleNamespace) -> None:
    bot.kill_process(1234, timeout=2)

    process_tree.process.assert_called_once_with(1234)
    process_tree.parent.terminate.assert_called_once_with()
    process_tree.child.terminate.assert_called_once_with()
    process_tree.wait_procs.assert_called_once_with(
        [process_tree.parent, process_tree.child], timeout=2
    )
    process_tree.parent.kill.assert_not_called()


def test_kill_process_kills_survivors(bot: DesktopBot, process_tree: SimpleNamespace) -> None:
    process_tree.wait_procs.side_effect = [([process_tree.parent], [process_tree.child]), ([], [])]
    bot.kill_process(1234, include_children=True)
    process_tree.child.kill.assert_called_once_with()
    assert process_tree.wait_procs.call_count == 2


def test_kill_process_without_children(bot: DesktopBot, process_tree: SimpleNamespace) -> None:
    bot.kill_process(1234, include_children=False)
    process_tree.parent.children.assert_not_called()
    process_tree.child.terminate.assert_not_called()


def test_kill_process_missing_or_denied(bot: DesktopBot, process_tree: SimpleNamespace) -> None:
    process_tree.process.side_effect = psutil.NoSuchProcess(1234)
    bot.kill_process(1234)  # processo inexistente: sem erro

    process_tree.process.side_effect = psutil.AccessDenied(1234)
    with pytest.raises(DesktopError, match="Falha ao consultar o processo 1234"):
        bot.kill_process(1234)

    process_tree.process.side_effect = None
    process_tree.parent.terminate.side_effect = psutil.AccessDenied(1234)
    with pytest.raises(DesktopError, match="Sem permissão para encerrar o processo 1234"):
        bot.kill_process(1234)


def test_kill_process_ignores_processes_that_already_ended(
    bot: DesktopBot, process_tree: SimpleNamespace
) -> None:
    process_tree.child.terminate.side_effect = psutil.NoSuchProcess(99)
    process_tree.wait_procs.side_effect = [([], [process_tree.parent]), ([], [])]
    process_tree.parent.kill.side_effect = psutil.NoSuchProcess(1234)
    bot.kill_process(1234)
