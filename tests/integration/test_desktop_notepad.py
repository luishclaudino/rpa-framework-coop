"""Integração do `DesktopBot` com o Bloco de Notas do Windows (RF-031 a RF-033).

Marcado `gui` e `windows` (fora da execução padrão): exige uma sessão de desktop interativa e
desbloqueada, porque o teste move o mouse, digita e usa a área de transferência. Execute com
`pytest --no-cov -m gui tests/integration/test_desktop_notepad.py`, com o Bloco de Notas fechado
e sem usar o computador durante a execução. A área de transferência é restaurada ao final.

O Bloco de Notas do Windows 11 reabre as abas da sessão anterior, inclusive com a seleção de
texto. Por isso o teste abre um arquivo próprio em `tmp_path` e, antes de cada tecla, ativa a
janela pelo nome desse arquivo (o título mostra a aba ativa) e confere a janela em primeiro plano
(`GetForegroundWindow`): se não for a do teste, falha sem enviar nada às abas do usuário. No
final, salva e fecha (`ctrl+s`, `ctrl+w`) só as abas do arquivo do teste.
"""

from __future__ import annotations

import ctypes
import re
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import psutil
import pytest

from rpa_3003.bots.desktop_bot import DesktopBot, Match
from rpa_3003.core.exceptions import WindowNotFoundError

pytestmark = [pytest.mark.gui, pytest.mark.windows]

TEXT = "Conciliação bancária 2026"
TEST_FILE = "rpa3003_teste_gui.txt"
# O título começa com um marcador (espaço, ou "*" quando a aba tem alterações).
TEST_TITLE = rf"^\W*{re.escape(TEST_FILE)} - (Bloco de [Nn]otas|Notepad)$"


def _notepad_pids() -> set[int]:
    return {
        process.pid
        for process in psutil.process_iter(["name"])
        if (process.info.get("name") or "").lower() == "notepad.exe"
    }


@pytest.fixture
def bot() -> Iterator[DesktopBot]:
    with DesktopBot(default_timeout_s=10.0) as desktop:
        original = desktop.get_clipboard()
        yield desktop
        desktop.set_clipboard(original)


@pytest.fixture
def notepad(bot: DesktopBot, tmp_path: Path) -> Iterator[tuple[Any, Path]]:
    """Abre o arquivo do teste no Bloco de Notas, que precisa estar fechado antes."""
    if _notepad_pids():
        pytest.skip("Feche o Bloco de Notas antes de executar este teste")
    document = tmp_path / TEST_FILE
    document.write_text("", encoding="utf-8")
    window = bot.start_application("notepad.exe", args=[str(document)], title_re=TEST_TITLE)
    yield window, document
    _close_test_tabs(bot)


def _foreground_title() -> str:
    user32 = ctypes.windll.user32
    handle = user32.GetForegroundWindow()
    buffer = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(handle) + 1)
    user32.GetWindowTextW(handle, buffer, len(buffer))
    return buffer.value


def _focus(bot: DesktopBot) -> None:
    """Ativa a aba do teste e confere o primeiro plano; senão, falha sem enviar teclas."""
    bot.activate_window(TEST_TITLE, timeout=5)
    time.sleep(0.2)
    title = _foreground_title()
    if not re.match(TEST_TITLE, title):
        pytest.fail(f"A janela em primeiro plano não é a do teste ({title!r}); nada foi enviado")


def _close_test_tabs(bot: DesktopBot) -> None:
    """Salva e fecha as abas do arquivo do teste (inclusive as restauradas da sessão)."""
    for _ in range(5):
        if not bot.window_exists(TEST_TITLE):
            return
        _focus(bot)
        bot.hotkey("ctrl", "s")
        time.sleep(0.5)
        _focus(bot)
        bot.hotkey("ctrl", "w")
        time.sleep(0.8)


def test_notepad_typing_clipboard_image_and_close(
    bot: DesktopBot, notepad: tuple[Any, Path], tmp_path: Path
) -> None:
    window, document = notepad
    assert window.exists()
    assert bot.window_exists(TEST_TITLE) is True

    _focus(bot)
    bot.type_text(TEXT)  # não ASCII: área de transferência
    _focus(bot)
    bot.type_text(" abc")  # ASCII: pyautogui.write
    _focus(bot)
    bot.hotkey("ctrl", "a")
    bot.hotkey("ctrl", "c")
    time.sleep(0.3)
    assert bot.get_clipboard() == f"{TEXT} abc"

    rect = window.rectangle()
    region = (rect.left + 8, rect.top + 8, 160, 24)  # barra de título da janela ativa
    reference = bot.screenshot(tmp_path / "titulo.png", region=region)
    assert isinstance(reference, Path)
    match = bot.wait_image(reference, timeout=5)
    assert isinstance(match, Match)
    assert abs(match.left - region[0]) <= 2
    assert abs(match.top - region[1]) <= 2

    width, height = bot.screen_size()
    assert width > 0 and height > 0

    _focus(bot)
    bot.hotkey("ctrl", "s")  # grava o arquivo do teste (em tmp_path)
    deadline = time.monotonic() + 10
    while document.read_text(encoding="utf-8-sig") != f"{TEXT} abc":
        assert time.monotonic() < deadline, "o Bloco de Notas não gravou o arquivo do teste"
        time.sleep(0.25)
    _close_test_tabs(bot)
    assert bot.window_exists(TEST_TITLE) is False


def test_wait_window_timeout_on_real_desktop(bot: DesktopBot) -> None:
    with pytest.raises(WindowNotFoundError, match=r"não encontrada em 1\.0s"):
        bot.wait_window(r"^Janela inexistente do rpa3003 \d+$", timeout=1)
