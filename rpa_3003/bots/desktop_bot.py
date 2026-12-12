"""Automação GUI de aplicações desktop no Windows (RF-031 a RF-033).

`DesktopBot` é uma Facade sobre `pyautogui` (mouse, teclado, tela e busca de imagens com OpenCV),
`pyperclip` (área de transferência), `pywinauto` (janelas e aplicações) e `psutil` (processos).
Opera no monitor primário, com DPI awareness *per-monitor* ativado na criação do bot (P-20, R-10).
`pyautogui` e `pywinauto` são importados só no `__init__` do `DesktopBot` (ADR-10), e todas as
chamadas ao `pyautogui` passam por métodos privados (`_gui`, `_locate`), simuláveis em teste
(RNF-010).

A automação desktop exige uma sessão do Windows ativa e desbloqueada: com a sessão bloqueada ou
uma conexão RDP minimizada, a captura de tela falha ou volta preta (R-09). O FAILSAFE do
`pyautogui` (mouse num canto da tela interrompe o robô) fica ativo, salvo `failsafe=False`.
"""

from __future__ import annotations

import importlib
import io
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any, Final, Literal, Self

import psutil
from PIL import Image

from rpa_3003.core.config import StrPath
from rpa_3003.core.exceptions import (
    ConfigError,
    DesktopError,
    FileOperationError,
    ImageNotFoundError,
    RPA3003Error,
    WindowNotFoundError,
)
from rpa_3003.core.logger import get_logger, register_secret
from rpa_3003.utils import filesystem_utils

__all__ = ["POLL_INTERVAL_S", "DesktopBot", "Match", "MouseButton"]

MouseButton = Literal["left", "right", "middle"]
POLL_INTERVAL_S: Final[float] = 0.25

_BACKENDS: Final[tuple[str, ...]] = ("uia", "win32")
_PER_MONITOR_DPI_AWARE: Final[int] = 2  # PROCESS_PER_MONITOR_DPI_AWARE
_E_ACCESSDENIED: Final[int] = -2147024891  # 0x80070005: DPI awareness já definida no processo
_CLIPBOARD_SETTLE_S: Final[float] = 0.15  # tempo para o aplicativo colar antes da restauração
_CLIPBOARD_RESTORE_ATTEMPTS: Final[int] = 3
_CLIPBOARD_RETRY_DELAY_S: Final[float] = 0.2
_WINDOW_STATE: Final[str] = "exists visible"
_MASK: Final[str] = "****"
_PIP_NAMES: Final[dict[str, str]] = {"cv2": "opencv-python"}
_FAILSAFE_MESSAGE: Final[str] = (
    "FAILSAFE do pyautogui acionado (mouse em um canto da tela): execução interrompida. "
    "Use DesktopBot(failsafe=False) somente em servidores dedicados"
)
_BLACK_SCREEN_MESSAGE: Final[str] = (
    "A captura de tela voltou preta: a sessão do Windows pode estar bloqueada ou a conexão RDP "
    "minimizada. Mantenha a sessão ativa e desbloqueada (auto-logon dedicado ou tscon)"
)

log = get_logger()


@dataclass(frozen=True, slots=True)
class Match:
    """Região da tela onde uma imagem foi encontrada (coordenadas físicas, em pixels).

    Atributos:
        left: coordenada x do canto superior esquerdo.
        top: coordenada y do canto superior esquerdo.
        width: largura.
        height: altura.
    """

    left: int
    top: int
    width: int
    height: int

    @property
    def center(self) -> tuple[int, int]:
        """(left + width // 2, top + height // 2)."""
        return (self.left + self.width // 2, self.top + self.height // 2)


# --- Auxiliares internos ----------------------------------------------------------------


def _absolute(path: StrPath) -> Path:
    """Caminho absoluto normalizado (mesma regra de `filesystem_utils`)."""
    return Path(os.path.abspath(path))  # noqa: PTH100 - não segue links nem unidades mapeadas


def _seconds(value: float) -> str:
    """Tempo em segundos como nas mensagens do framework (`10.0s`)."""
    return f"{float(value)}s"


def _import_dependency(name: str) -> Any:  # noqa: ANN401 - módulo de atributos dinâmicos
    """Importa uma dependência da automação desktop; ausente → DesktopError com a instalação.

    O módulo é devolvido como Any porque o bot reatribui `pyautogui.PAUSE`/`FAILSAFE` e os
    testes trocam os módulos por simulações (RNF-010).
    """
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        package = _PIP_NAMES.get(name, name)
        raise DesktopError(
            f"Dependência '{package}' não instalada. Instale com: pip install {package}"
        ) from exc


def _enable_dpi_awareness() -> None:
    """Ativa DPI awareness per-monitor; em falha, `user32.SetProcessDPIAware()` (P-20, R-10).

    Deve rodar antes do import do `pyautogui`, que define a awareness do processo no import.
    """
    if sys.platform != "win32":
        return
    import ctypes

    try:
        result = int(ctypes.windll.shcore.SetProcessDpiAwareness(_PER_MONITOR_DPI_AWARE))
    except (AttributeError, OSError):
        result = -1
    if result == 0:
        log.debug("DPI awareness per-monitor ativada")
        return
    if result == _E_ACCESSDENIED:
        log.debug("DPI awareness já definida neste processo")
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError) as exc:
        log.warning("Não foi possível ativar a DPI awareness: {}", exc)


def _is_black(image: Image.Image) -> bool:
    """Indica se a imagem é inteiramente preta (sessão bloqueada ou RDP minimizado, R-09)."""
    return image.convert("L").getbbox() is None


# --- Facade -----------------------------------------------------------------------------


class DesktopBot:
    """Automação de aplicações desktop: imagens na tela, mouse, teclado, janelas e processos.

    Uso típico: `bot = DesktopBot(images_dir=context.paths.input / "imagens")`. Como gerenciador
    de contexto, restaura ao sair os valores de `pyautogui.PAUSE` e `pyautogui.FAILSAFE`
    anteriores à criação do bot.
    """

    def __init__(
        self,
        *,
        images_dir: StrPath | None = None,
        default_timeout_s: float = 10.0,
        default_confidence: float = 0.9,
        action_pause_s: float = 0.1,
        failsafe: bool = True,
        backend: Literal["uia", "win32"] = "uia",
    ) -> None:
        """Ativa DPI awareness (ctypes.windll.shcore.SetProcessDpiAwareness(2); em falha,
        user32.SetProcessDPIAware()); define pyautogui.PAUSE = action_pause_s e
        pyautogui.FAILSAFE = failsafe. Fora de Windows → DesktopError.

        Args:
            images_dir: diretório base dos caminhos relativos de imagem.
            default_timeout_s: espera padrão de `wait_image`, `wait_image_vanish` e `click_image`.
            default_confidence: semelhança mínima padrão (0 a 1) na busca de imagens.
            action_pause_s: pausa automática após cada ação do `pyautogui`.
            failsafe: mantém o FAILSAFE do `pyautogui` (mouse num canto interrompe o robô).
            backend: backend do `pywinauto` (`"uia"` ou `"win32"`).

        Raises:
            DesktopError: fora de Windows ou dependência não instalada.
            ConfigError: backend inválido.
        """
        if sys.platform != "win32":
            raise DesktopError("DesktopBot requer Windows com uma sessão de desktop interativa")
        if backend not in _BACKENDS:
            raise ConfigError(f"Backend inválido: '{backend}'. Valores aceitos: uia, win32")
        _enable_dpi_awareness()
        self._pyautogui: Any = _import_dependency("pyautogui")
        self._pyperclip: Any = _import_dependency("pyperclip")
        self._pywinauto: Any = _import_dependency("pywinauto")
        self._previous_settings: tuple[Any, Any] = (
            self._pyautogui.PAUSE,
            self._pyautogui.FAILSAFE,
        )
        self._pyautogui.PAUSE = action_pause_s
        self._pyautogui.FAILSAFE = failsafe
        self._images_dir: Path | None = None if images_dir is None else _absolute(images_dir)
        self._default_timeout_s = default_timeout_s
        self._default_confidence = default_confidence
        self._backend: str = backend
        log.debug(
            "DesktopBot criado (backend={}, failsafe={}, pausa={}s)",
            backend,
            failsafe,
            action_pause_s,
        )

    def __enter__(self) -> Self:
        """Retorna o próprio bot."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Restaura `pyautogui.PAUSE` e `pyautogui.FAILSAFE`; nunca suprime a exceção."""
        self._pyautogui.PAUSE, self._pyautogui.FAILSAFE = self._previous_settings

    # Auxiliares internos (simuláveis em teste)

    def _gui(self, action: str, function: str, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        """Chama `pyautogui.<function>` e encapsula as exceções em DesktopError."""
        pyautogui = self._pyautogui
        try:
            return getattr(pyautogui, function)(*args, **kwargs)
        except pyautogui.FailSafeException as exc:
            raise DesktopError(_FAILSAFE_MESSAGE) from exc
        except Exception as exc:
            raise DesktopError(f"Falha ao {action}: {exc}") from exc

    def _locate(
        self,
        image: Path,
        confidence: float,
        region: tuple[int, int, int, int] | None,
        grayscale: bool,
    ) -> Match | None:
        """Uma busca de `image` na tela (`pyautogui.locateOnScreen`); não encontrada → None."""
        pyautogui = self._pyautogui
        try:
            box = pyautogui.locateOnScreen(
                str(image), confidence=confidence, region=region, grayscale=grayscale
            )
        except pyautogui.ImageNotFoundException:
            return None
        except NotImplementedError as exc:  # `confidence` exige o OpenCV
            raise DesktopError(
                "Dependência 'opencv-python' não instalada. Instale com: pip install opencv-python"
            ) from exc
        except Exception as exc:
            raise DesktopError(f"Falha ao procurar a imagem '{image}' na tela: {exc}") from exc
        if box is None:
            return None
        left, top, width, height = (int(value) for value in box)
        return Match(left=left, top=top, width=width, height=height)

    def _image_path(self, image: StrPath) -> Path:
        """Caminho absoluto da imagem (relativo a `images_dir`); ausente → FileOperationError."""
        path = Path(image)
        if not path.is_absolute() and self._images_dir is not None:
            path = self._images_dir / path
        resolved = _absolute(path)
        if not resolved.is_file():
            raise FileOperationError(f"Imagem de referência não encontrada: '{resolved}'")
        return resolved

    def _confidence(self, confidence: float | None) -> float:
        """`confidence` informado ou o padrão do bot."""
        return self._default_confidence if confidence is None else confidence

    def _timeout(self, timeout: float | None) -> float:
        """`timeout` informado ou o padrão do bot."""
        return self._default_timeout_s if timeout is None else timeout

    def _desktop_call(self, action: str, call: Callable[[], Any]) -> Any:  # noqa: ANN401
        """Executa uma chamada do `pywinauto`/`pyperclip` e encapsula as exceções."""
        try:
            return call()
        except RPA3003Error:
            raise
        except Exception as exc:
            raise DesktopError(f"Falha ao {action}: {exc}") from exc

    # Visão computacional

    def find_image(
        self,
        image: StrPath,
        *,
        confidence: float | None = None,
        region: tuple[int, int, int, int] | None = None,
        grayscale: bool = False,
        timeout: float = 0.0,
    ) -> Match | None:
        """Resolve caminho relativo em images_dir; arquivo inexistente → FileOperationError;
        polling a cada POLL_INTERVAL_S até timeout; trata ImageNotFoundException e None como
        'não encontrado'.

        Args:
            image: arquivo PNG da imagem de referência.
            confidence: semelhança mínima (padrão: `default_confidence`).
            region: `(left, top, width, height)` da área de busca.
            grayscale: compara em tons de cinza (mais rápido).
            timeout: tempo máximo de busca; `0` faz uma única tentativa.

        Returns:
            A região encontrada, ou None.
        """
        path = self._image_path(image)
        threshold = self._confidence(confidence)
        deadline = time.monotonic() + max(timeout, 0.0)
        while True:
            match = self._locate(path, threshold, region, grayscale)
            if match is not None:
                log.debug("Imagem {} encontrada em {}", path.name, match)
                return match
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            time.sleep(min(POLL_INTERVAL_S, remaining))

    def wait_image(
        self,
        image: StrPath,
        *,
        confidence: float | None = None,
        region: tuple[int, int, int, int] | None = None,
        grayscale: bool = False,
        timeout: float | None = None,
    ) -> Match:
        """Como find_image com timeout padrão; não encontrada → ImageNotFoundError
        `Imagem '<arquivo>' não encontrada na tela (confidence=<c>, timeout=<t>s)`.

        Args:
            image: arquivo PNG da imagem de referência.
            confidence: semelhança mínima (padrão: `default_confidence`).
            region: `(left, top, width, height)` da área de busca.
            grayscale: compara em tons de cinza.
            timeout: tempo máximo (padrão: `default_timeout_s`).

        Returns:
            A região encontrada.
        """
        threshold = self._confidence(confidence)
        seconds = self._timeout(timeout)
        match = self.find_image(
            image, confidence=threshold, region=region, grayscale=grayscale, timeout=seconds
        )
        if match is None:
            raise ImageNotFoundError(
                f"Imagem '{self._image_path(image)}' não encontrada na tela "
                f"(confidence={threshold}, timeout={_seconds(seconds)})"
            )
        return match

    def wait_image_vanish(
        self, image: StrPath, *, confidence: float | None = None, timeout: float | None = None
    ) -> None:
        """Ainda visível no timeout → DesktopError.

        Args:
            image: arquivo PNG da imagem de referência.
            confidence: semelhança mínima (padrão: `default_confidence`).
            timeout: tempo máximo (padrão: `default_timeout_s`).
        """
        path = self._image_path(image)
        threshold = self._confidence(confidence)
        seconds = self._timeout(timeout)
        deadline = time.monotonic() + seconds
        while self._locate(path, threshold, None, False) is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DesktopError(
                    f"Imagem '{path}' ainda visível na tela após {_seconds(seconds)} "
                    f"(confidence={threshold})"
                )
            time.sleep(min(POLL_INTERVAL_S, remaining))

    def exists(
        self, image: StrPath, *, confidence: float | None = None, timeout: float = 0.0
    ) -> bool:
        """Indica se a imagem está na tela.

        Args:
            image: arquivo PNG da imagem de referência.
            confidence: semelhança mínima (padrão: `default_confidence`).
            timeout: tempo máximo de busca; `0` faz uma única tentativa.

        Returns:
            True se a imagem foi encontrada.
        """
        return self.find_image(image, confidence=confidence, timeout=timeout) is not None

    def click_image(
        self,
        image: StrPath,
        *,
        offset: tuple[int, int] = (0, 0),
        button: MouseButton = "left",
        clicks: int = 1,
        confidence: float | None = None,
        timeout: float | None = None,
    ) -> Match:
        """wait_image e clique em center + offset.

        Args:
            image: arquivo PNG da imagem de referência.
            offset: deslocamento `(dx, dy)` a partir do centro da imagem.
            button: botão do mouse.
            clicks: quantidade de cliques.
            confidence: semelhança mínima (padrão: `default_confidence`).
            timeout: tempo máximo (padrão: `default_timeout_s`).

        Returns:
            A região encontrada.
        """
        match = self.wait_image(image, confidence=confidence, timeout=timeout)
        x, y = match.center
        self.click(x + offset[0], y + offset[1], button=button, clicks=clicks)
        return match

    # Mouse

    def click(self, x: int, y: int, *, button: MouseButton = "left", clicks: int = 1) -> None:
        """Clica na coordenada `(x, y)`.

        Args:
            x: coordenada horizontal.
            y: coordenada vertical.
            button: botão do mouse.
            clicks: quantidade de cliques.
        """
        log.debug("Clique {} em ({}, {}) x{}", button, x, y, clicks)
        self._gui("clicar na tela", "click", x=x, y=y, clicks=clicks, button=button)

    def double_click(self, x: int, y: int) -> None:
        """Clique duplo na coordenada `(x, y)`.

        Args:
            x: coordenada horizontal.
            y: coordenada vertical.
        """
        log.debug("Clique duplo em ({}, {})", x, y)
        self._gui("dar clique duplo", "doubleClick", x=x, y=y)

    def right_click(self, x: int, y: int) -> None:
        """Clique com o botão direito na coordenada `(x, y)`.

        Args:
            x: coordenada horizontal.
            y: coordenada vertical.
        """
        log.debug("Clique direito em ({}, {})", x, y)
        self._gui("clicar com o botão direito", "rightClick", x=x, y=y)

    def move_to(self, x: int, y: int, *, duration_s: float = 0.0) -> None:
        """Move o mouse até `(x, y)`.

        Args:
            x: coordenada horizontal.
            y: coordenada vertical.
            duration_s: duração do movimento.
        """
        self._gui("mover o mouse", "moveTo", x, y, duration=duration_s)

    def drag_to(
        self, x: int, y: int, *, duration_s: float = 0.3, button: MouseButton = "left"
    ) -> None:
        """Arrasta da posição atual do mouse até `(x, y)` com o botão pressionado.

        Args:
            x: coordenada horizontal de destino.
            y: coordenada vertical de destino.
            duration_s: duração do arraste.
            button: botão mantido pressionado.
        """
        self._gui("arrastar o mouse", "dragTo", x, y, duration=duration_s, button=button)

    def scroll(self, clicks: int, *, x: int | None = None, y: int | None = None) -> None:
        """Positivo = para cima.

        Args:
            clicks: quantidade de passos da roda do mouse.
            x: coordenada horizontal onde rolar (padrão: posição atual).
            y: coordenada vertical onde rolar (padrão: posição atual).
        """
        self._gui("rolar a tela", "scroll", clicks, x=x, y=y)

    # Teclado

    def type_text(
        self,
        text: str,
        *,
        interval_s: float = 0.02,
        use_clipboard: bool | None = None,
        sensitive: bool = False,
    ) -> None:
        """RF-032: use_clipboard None → automático (True se algum caractere não ASCII).

        Pela área de transferência, o texto é colado com `ctrl+v` e o conteúdo anterior é
        restaurado em seguida. Com `sensitive=True`, o log registra `****`, o texto é
        registrado como segredo (`register_secret`) e a área de transferência é limpa quando o
        conteúdo anterior não pôde ser lido.

        Args:
            text: texto a digitar.
            interval_s: intervalo entre teclas na digitação direta (`pyautogui.write`).
            use_clipboard: força (True) ou impede (False) o uso da área de transferência.
            sensitive: mascara o texto no log (senhas).
        """
        if sensitive:
            register_secret(text)
        clipboard = (not text.isascii()) if use_clipboard is None else use_clipboard
        log.debug(
            "Digitando texto{}: {}",
            " (área de transferência)" if clipboard else "",
            _MASK if sensitive else text,
        )
        if not clipboard:
            self._gui("digitar o texto", "write", text, interval=interval_s)
            return
        try:
            previous: str | None = self.get_clipboard()
        except DesktopError as exc:
            log.warning("Conteúdo da área de transferência não preservado: {}", exc)
            previous = None
        try:
            self.set_clipboard(text)
            self._gui("colar o texto", "hotkey", "ctrl", "v")
            time.sleep(_CLIPBOARD_SETTLE_S)
        finally:
            if previous is not None or sensitive:
                self._restore_clipboard(previous or "", sensitive=sensitive)

    def _restore_clipboard(self, content: str, *, sensitive: bool) -> None:
        """Devolve `content` à área de transferência, insistindo se outro programa a ocupar."""
        for attempt in range(1, _CLIPBOARD_RESTORE_ATTEMPTS + 1):
            try:
                self.set_clipboard(content)
                return
            except DesktopError as exc:
                if attempt < _CLIPBOARD_RESTORE_ATTEMPTS:
                    time.sleep(_CLIPBOARD_RETRY_DELAY_S)
                elif sensitive:
                    log.error(
                        "Área de transferência não restaurada; ela ainda pode conter o texto "
                        "sensível: {}",
                        exc,
                    )
                else:
                    log.warning("Área de transferência não restaurada: {}", exc)

    def press(self, key: str, *, presses: int = 1, interval_s: float = 0.05) -> None:
        """Pressiona uma tecla (nomes do `pyautogui`: `"enter"`, `"tab"`, `"f5"`...).

        Args:
            key: nome da tecla.
            presses: quantidade de toques.
            interval_s: intervalo entre os toques.
        """
        log.debug("Tecla {} x{}", key, presses)
        self._gui(f"pressionar a tecla '{key}'", "press", key, presses=presses, interval=interval_s)

    def hotkey(self, *keys: str) -> None:
        """Atalho de teclado (ex.: `hotkey("ctrl", "s")`).

        Args:
            *keys: teclas pressionadas em ordem e soltas na ordem inversa.
        """
        log.debug("Atalho {}", "+".join(keys))
        self._gui(f"acionar o atalho {'+'.join(keys)}", "hotkey", *keys)

    # Tela

    def screenshot(
        self, path: StrPath | None = None, *, region: tuple[int, int, int, int] | None = None
    ) -> Path | Image.Image:
        """path informado → salva PNG e retorna Path; senão retorna Image.

        Uma captura da tela inteira totalmente preta gera DesktopError (sessão bloqueada, R-09).

        Args:
            path: arquivo PNG de destino (gravação atômica).
            region: `(left, top, width, height)` da área capturada.

        Returns:
            Caminho absoluto do arquivo, ou a imagem quando `path` é None.
        """
        image = self._gui("capturar a tela", "screenshot", region=region)
        if not isinstance(image, Image.Image):
            raise DesktopError("A captura de tela não retornou uma imagem")
        if region is None and _is_black(image):
            raise DesktopError(_BLACK_SCREEN_MESSAGE)
        if path is None:
            return image
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        saved = filesystem_utils.atomic_write_bytes(path, buffer.getvalue())
        log.debug("Screenshot salvo: {}", saved)
        return saved

    def screen_size(self) -> tuple[int, int]:
        """Resolução do monitor primário.

        Returns:
            `(largura, altura)` em pixels.
        """
        width, height = self._gui("ler a resolução da tela", "size")
        return (int(width), int(height))

    # Área de transferência

    def get_clipboard(self) -> str:
        """Texto atual da área de transferência (`pyperclip.paste`).

        Returns:
            O texto (vazio quando o conteúdo não é texto).
        """
        content = self._desktop_call("ler a área de transferência", self._pyperclip.paste)
        return "" if content is None else str(content)

    def set_clipboard(self, text: str) -> None:
        """Copia `text` para a área de transferência (`pyperclip.copy`).

        Args:
            text: texto a copiar.
        """
        self._desktop_call("gravar na área de transferência", lambda: self._pyperclip.copy(text))

    # Janelas e processos (pywinauto)

    def _window_spec(self, title_re: str) -> Any:  # noqa: ANN401 - WindowSpecification
        """`Desktop(backend).window(title_re=...)` (primeira janela que casar com o regex)."""
        desktop = self._pywinauto.Desktop(backend=self._backend)
        return desktop.window(title_re=title_re, found_index=0)

    def _is_timeout(self, exc: BaseException) -> bool:
        """Indica se a exceção é o `TimeoutError` do `pywinauto.timings`."""
        timeout_error = getattr(getattr(self._pywinauto, "timings", None), "TimeoutError", None)
        return isinstance(timeout_error, type) and isinstance(exc, timeout_error)

    def start_application(
        self,
        path: StrPath,
        *,
        args: Sequence[str] = (),
        title_re: str | None = None,
        timeout: float = 30.0,
        work_dir: StrPath | None = None,
    ) -> Any:  # noqa: ANN401 - Application ou WindowSpecification do pywinauto
        """Application(backend).start(cmd_line, work_dir); se title_re, retorna
        wait_window(title_re). Executável inexistente → FileOperationError. Retorno: pywinauto
        WindowSpecification (ou Application quando title_re é None).

        Um nome sem diretório (ex.: `"notepad.exe"`) também é procurado no `PATH`.

        Args:
            path: executável da aplicação.
            args: argumentos de linha de comando.
            title_re: regex do título da janela a aguardar.
            timeout: espera da inicialização e da janela.
            work_dir: diretório de trabalho da aplicação.

        Returns:
            A janela visível (`title_re` informado) ou a `Application` do pywinauto.

        Raises:
            FileOperationError: executável ou `work_dir` inexistentes.
            WindowNotFoundError: janela não apareceu no tempo limite.
            DesktopError: falha ao iniciar o processo.
        """
        executable = self._find_executable(path)
        directory: str | None = None
        if work_dir is not None:
            directory = str(_absolute(work_dir))
            if not Path(directory).is_dir():
                raise FileOperationError(f"Diretório de trabalho não encontrado: '{directory}'")
        command = subprocess.list2cmdline([str(executable), *args])
        app = self._pywinauto.Application(backend=self._backend)
        self._desktop_call(
            f"iniciar '{executable}'",
            lambda: app.start(command, timeout=timeout, work_dir=directory),
        )
        log.info("Aplicação iniciada: {} (PID {})", executable, getattr(app, "process", "?"))
        if title_re is None:
            return app
        return self.wait_window(title_re, timeout=timeout)

    @staticmethod
    def _find_executable(path: StrPath) -> Path:
        """Executável existente: o caminho informado ou, para um nome simples, o do `PATH`."""
        candidate = Path(path)
        if candidate.is_file():
            return _absolute(candidate)
        if candidate.parent == Path():
            found = shutil.which(str(candidate))
            if found is not None:
                return _absolute(found)
        raise FileOperationError(f"Executável não encontrado: '{_absolute(candidate)}'")

    def wait_window(self, title_re: str, *, timeout: float = 30.0) -> Any:  # noqa: ANN401
        """Desktop(backend).window(title_re=...).wait('exists visible', timeout);
        timeout → WindowNotFoundError `Janela '<regex>' não encontrada em <t>s`.

        Args:
            title_re: regex do título da janela.
            timeout: tempo máximo de espera.

        Returns:
            A `WindowSpecification` da janela visível.
        """
        spec = self._window_spec(title_re)
        try:
            spec.wait(_WINDOW_STATE, timeout=timeout)
        except Exception as exc:
            if self._is_timeout(exc):
                raise WindowNotFoundError(
                    f"Janela '{title_re}' não encontrada em {_seconds(timeout)}"
                ) from exc
            raise DesktopError(f"Falha ao aguardar a janela '{title_re}': {exc}") from exc
        log.debug("Janela visível: {}", title_re)
        return spec

    def connect_window(self, title_re: str, *, timeout: float = 10.0) -> Any:  # noqa: ANN401
        """Application(backend).connect(title_re=..., timeout=...) e retorna a janela principal.

        Args:
            title_re: regex do título da janela.
            timeout: tempo máximo de espera.

        Returns:
            A `WindowSpecification` da janela que casou com o regex, no processo conectado.

        Raises:
            WindowNotFoundError: nenhuma janela no tempo limite.
        """
        app = self._pywinauto.Application(backend=self._backend)
        try:
            app.connect(title_re=title_re, timeout=timeout, found_index=0)
        except Exception as exc:
            if self._is_timeout(exc):
                raise WindowNotFoundError(
                    f"Janela '{title_re}' não encontrada em {_seconds(timeout)}"
                ) from exc
            raise DesktopError(f"Falha ao conectar à janela '{title_re}': {exc}") from exc
        log.debug("Conectado à janela {} (PID {})", title_re, getattr(app, "process", "?"))
        return app.window(title_re=title_re, found_index=0)

    def activate_window(self, title_re: str, *, timeout: float = 10.0) -> None:
        """wait_window + restore se minimizada + set_focus.

        Args:
            title_re: regex do título da janela.
            timeout: tempo máximo de espera.
        """
        spec = self.wait_window(title_re, timeout=timeout)

        def activate() -> None:
            if spec.is_minimized():
                spec.restore()
            spec.set_focus()

        self._desktop_call(f"ativar a janela '{title_re}'", activate)

    def close_window(self, title_re: str, *, timeout: float = 10.0) -> None:
        """Fecha a janela (`WindowSpecification.close`).

        Args:
            title_re: regex do título da janela.
            timeout: tempo máximo para a janela aparecer.
        """
        spec = self.wait_window(title_re, timeout=timeout)
        self._desktop_call(f"fechar a janela '{title_re}'", spec.close)
        log.info("Janela fechada: {}", title_re)

    def window_exists(self, title_re: str) -> bool:
        """Indica se existe uma janela cujo título casa com o regex (sem esperar).

        Args:
            title_re: regex do título da janela.

        Returns:
            True se a janela existir.
        """
        spec = self._window_spec(title_re)
        return bool(self._desktop_call("procurar a janela", lambda: spec.exists(timeout=0)))

    def kill_process(
        self, pid: int, *, include_children: bool = True, timeout: float = 5.0
    ) -> None:
        """psutil: terminate → wait(timeout) → kill. Processo inexistente → sem erro.

        Args:
            pid: PID do processo.
            include_children: encerra também os processos filhos (recursivo).
            timeout: espera após o `terminate` antes do `kill`.

        Raises:
            DesktopError: sem permissão para encerrar o processo.
        """
        try:
            process = psutil.Process(pid)
            tree = [process, *(process.children(recursive=True) if include_children else [])]
        except psutil.NoSuchProcess:
            log.debug("Processo {} já encerrado", pid)
            return
        except psutil.Error as exc:
            raise DesktopError(f"Falha ao consultar o processo {pid}: {exc}") from exc
        try:
            for item in tree:
                with suppress(psutil.NoSuchProcess):
                    item.terminate()
            _, alive = psutil.wait_procs(tree, timeout=timeout)
            for item in alive:
                with suppress(psutil.NoSuchProcess):
                    item.kill()
            if alive:
                psutil.wait_procs(alive, timeout=timeout)
        except psutil.AccessDenied as exc:
            raise DesktopError(f"Sem permissão para encerrar o processo {pid}") from exc
        log.info("Processo {} encerrado", pid)
