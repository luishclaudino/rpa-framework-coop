"""Abstração única de navegador sobre Selenium 4: Chrome, Edge e Edge em modo IE (RF-022 a RF-030).

`Browser` é uma Facade sobre o `WebDriver`: a mesma API vale para os três navegadores, com
esperas explícitas (`WebDriverWait`, *implicit wait* sempre `0`), retentativa em elementos
obsoletos, screenshot de evidência nas falhas de busca, espera de download e encerramento seguro
(o processo do driver é encerrado pelo PID do serviço, nunca pelo nome). `DriverFactory` mantém o
registro nome → `DriverBuilder` (Strategy): adicionar um navegador é registrar um builder (ADR-06).

O caminho do driver segue `BrowserOptions.driver_path` → `RPA3003_DRIVERS_DIR/<executável>` →
Selenium Manager (RF-028). Proxy, preferências, `download_dir` e `user_data_dir` valem para Chrome
e Edge; no modo IE, os downloads só são detectados por `wait_download` se forem concluídos por
outro meio (por exemplo, `DesktopBot`), porque o IEDriver não controla a janela de download.

No modo IE, o driver cria os elementos como `_IeModeWebElement`: `is_displayed()` e
`get_attribute()` usam os comandos nativos do IEDriver, porque os *atoms* JavaScript que o
Selenium 4 executa nesses métodos falham no motor do IE11 ("Error executing JavaScript"). Assim,
as esperas (`wait_visible`, `wait_clickable`, `click`, `type_text`), o `Select` e o uso direto de
`Browser.driver` funcionam igual nos três navegadores.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Any, ClassVar, Final, Literal, Protocol, Self, TypeAlias

import psutil
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    NoSuchElementException,
    NoSuchFrameException,
    NoSuchWindowException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.chrome.webdriver import WebDriver as ChromeWebDriver
from selenium.webdriver.chromium.options import ChromiumOptions
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.edge.service import Service as EdgeService
from selenium.webdriver.edge.webdriver import WebDriver as EdgeWebDriver
from selenium.webdriver.ie.options import Options as IeOptions
from selenium.webdriver.ie.service import Service as IeService
from selenium.webdriver.ie.webdriver import WebDriver as IeWebDriver
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from selenium.webdriver.support import expected_conditions as ec
from selenium.webdriver.support.select import Select
from selenium.webdriver.support.wait import WebDriverWait
from urllib3.exceptions import HTTPError as Urllib3HTTPError

from rpa_3003.core.config import get_settings
from rpa_3003.core.exceptions import (
    BrowserError,
    BrowserNotSupportedError,
    BrowserTimeoutError,
    ConfigError,
    DownloadTimeoutError,
    DriverInitializationError,
    ElementNotFoundError,
    FileOperationError,
    RPA3003Error,
)
from rpa_3003.core.logger import get_logger, register_secret
from rpa_3003.utils import filesystem_utils

__all__ = [
    "DRIVER_EXECUTABLES",
    "EDGE_DEFAULT_PATHS",
    "IE_MODE_CHECKLIST",
    "STALE_RETRIES",
    "Browser",
    "BrowserOptions",
    "BrowserType",
    "ChromeDriverBuilder",
    "DriverBuilder",
    "DriverFactory",
    "EdgeDriverBuilder",
    "EdgeIEModeDriverBuilder",
    "Locator",
    "find_edge_executable",
    "resolve_driver_path",
]

Locator: TypeAlias = tuple[str, str]  # noqa: UP040 - forma contratual do PRD; (By.ID, "usuario")

EDGE_DEFAULT_PATHS: Final[tuple[Path, ...]] = (
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
)
DRIVER_EXECUTABLES: Final[dict[str, str]] = {
    "chrome": "chromedriver.exe",
    "edge": "msedgedriver.exe",
    "edge_ie": "IEDriverServer.exe",
}
STALE_RETRIES: Final[int] = 3
IE_MODE_CHECKLIST: Final[str] = (
    "Verifique: (1) IEDriverServer.exe 32 bits compatível com o Selenium; "
    "(2) zoom do navegador em 100%; (3) Modo Protegido igual (ativado ou desativado) em todas "
    "as zonas de segurança das Opções da Internet; (4) Microsoft Edge instalado; "
    "(5) em Windows Server, Configuração de Segurança Aprimorada do IE desativada; "
    "(6) chave de registro FEATURE_BFCACHE (iexplore.exe=0) configurada."
)

_POLL_FREQUENCY_S: Final[float] = 0.25
_WINDOW_POLL_S: Final[float] = 0.5  # R-03: janelas do modo IE demoram a aparecer
_QUIT_WAIT_S: Final[float] = 5.0  # RF-030: espera pelo fim do processo do driver
_KILL_WAIT_S: Final[float] = 3.0
_DOWNLOAD_STABLE_S: Final[float] = 1.0
_TIMESTAMP_FORMAT: Final[str] = "%Y%m%d-%H%M%S"
_MASK: Final[str] = "****"
_JS_CLICK: Final[str] = "arguments[0].click();"
_READY_STATE_SCRIPT: Final[str] = "return document.readyState"
_ANY_ELEMENT: Final[str] = "<WebElement>"
# Endpoint nativo de visibilidade do IEDriver (fora do W3C; o Selenium 4 não o declara mais).
_IE_DISPLAYED_COMMAND: Final[str] = "rpa3003IsElementDisplayed"
_IE_DISPLAYED_URL: Final[str] = "/session/$sessionId/element/$id/displayed"

# Exceções de terceiros encapsuladas em BrowserError: as do Selenium, as de conexão HTTP com o
# serviço do driver (driver encerrado) e as de sistema operacional.
_THIRD_PARTY_ERRORS: Final[tuple[type[Exception], ...]] = (
    WebDriverException,
    Urllib3HTTPError,
    OSError,
)

log = get_logger()


class BrowserType(StrEnum):
    """Navegadores com builder registrado por padrão na `DriverFactory`."""

    CHROME = "chrome"
    EDGE = "edge"
    EDGE_IE = "edge_ie"


@dataclass(slots=True)
class BrowserOptions:
    """Opções de criação e de uso do navegador.

    Atributos:
        headless: executa sem janela (não suportado no modo IE).
        window_size: `(largura, altura)`; None maximiza a janela.
        page_load_timeout_s: tempo máximo de carregamento de página.
        default_timeout_s: tempo padrão das esperas explícitas.
        download_dir: diretório de downloads (Chrome/Edge) e de `wait_download`.
        driver_path: executável do driver (precede `RPA3003_DRIVERS_DIR`).
        binary_path: binário do Chrome/Edge; no modo IE, o `msedge.exe`.
        user_data_dir: diretório de perfil do Chrome/Edge.
        profile_directory: nome do perfil dentro de `user_data_dir` (ex.: `"Default"`).
        arguments: argumentos extras de linha de comando do navegador.
        preferences: preferências do Chrome/Edge (sobrescrevem as de download).
        accept_insecure_certs: aceita certificados TLS inválidos (desligado por segurança).
        proxy: proxy `"host:porta"` do Chrome/Edge.
        screenshot_dir: diretório dos screenshots (padrão de `screenshot()` e das evidências).
        screenshot_on_error: salva screenshot quando uma busca de elemento falha.
        driver_log_path: arquivo de log do serviço do driver.
        ie_initial_url: URL inicial do modo IE (`initialBrowserUrl`).
        ie_ignore_zoom_level: ignora o zoom diferente de 100% no modo IE.
        ie_ignore_protected_mode: ignora divergências do Modo Protegido entre zonas.
        ie_require_window_focus: exige foco da janela (eventos nativos) no modo IE.
        ie_ensure_clean_session: limpa cache e cookies ao iniciar o modo IE.
        ie_attach_timeout_ms: tempo para o IEDriver se anexar ao Edge.
        ie_file_upload_dialog_timeout_ms: tempo de espera da janela de upload no modo IE.
    """

    headless: bool = False
    window_size: tuple[int, int] | None = None
    page_load_timeout_s: float = 60.0
    default_timeout_s: float = 30.0
    download_dir: Path | None = None
    driver_path: Path | None = None
    binary_path: Path | None = None
    user_data_dir: Path | None = None
    profile_directory: str | None = None
    arguments: list[str] = field(default_factory=list)
    preferences: dict[str, Any] = field(default_factory=dict)
    accept_insecure_certs: bool = False
    proxy: str | None = None
    screenshot_dir: Path | None = None
    screenshot_on_error: bool = True
    driver_log_path: Path | None = None
    # Exclusivos de EDGE_IE
    ie_initial_url: str | None = None
    ie_ignore_zoom_level: bool = False
    ie_ignore_protected_mode: bool = False
    ie_require_window_focus: bool = False
    ie_ensure_clean_session: bool = True
    ie_attach_timeout_ms: int = 30_000
    ie_file_upload_dialog_timeout_ms: int = 3_000


class DriverBuilder(Protocol):
    """Strategy de construção de um `WebDriver` a partir de `BrowserOptions` (ADR-06)."""

    def build(self, options: BrowserOptions) -> WebDriver:
        """Cria e retorna o driver já iniciado."""
        ...


# --- Auxiliares internos ----------------------------------------------------------------


def _absolute(path: Path | str) -> Path:
    """Caminho absoluto normalizado (mesma regra de `filesystem_utils`)."""
    return Path(os.path.abspath(path))  # noqa: PTH100 - não segue links nem unidades mapeadas


def _normalize_name(name: BrowserType | str) -> str:
    """Nome de registro do navegador: texto sem espaços nas pontas e em minúsculas."""
    return str(name).strip().lower()


def _error_text(exc: BaseException) -> str:
    """Mensagem legível de uma exceção de terceiros (`WebDriverException.msg` quando houver)."""
    message = getattr(exc, "msg", None)
    text = message if isinstance(message, str) and message.strip() else str(exc)
    return text.strip() or type(exc).__name__


def _timestamp() -> str:
    """Marca de tempo local `AAAAMMDD-HHMMSS` usada nos nomes de screenshot."""
    return datetime.now().strftime(_TIMESTAMP_FORMAT)  # horário local, como o log (P-05)


def _seconds(value: float) -> str:
    """Tempo em segundos como nas mensagens do framework (`30.0s`, `0.5s`)."""
    return f"{float(value)}s"


def _describe(target: Locator | WebElement) -> str:
    """Descrição de um alvo para mensagens: o locator ou `<WebElement>`."""
    return repr(tuple(target)) if isinstance(target, tuple) else _ANY_ELEMENT


@contextmanager
def _browser_errors(action: str) -> Iterator[None]:
    """Encapsula exceções do Selenium/urllib3/SO em exceções do framework (§7.7.4).

    Exceções do framework passam sem alteração; `TimeoutException` vira `BrowserTimeoutError` e
    as demais viram `BrowserError` com a mensagem `Falha ao <ação>: <detalhe>`.
    """
    try:
        yield
    except RPA3003Error:
        raise
    except TimeoutException as exc:
        raise BrowserTimeoutError(f"Tempo esgotado ao {action}: {_error_text(exc)}") from exc
    except _THIRD_PARTY_ERRORS as exc:
        raise BrowserError(f"Falha ao {action}: {_error_text(exc)}") from exc


def _service_process(driver: WebDriver) -> psutil.Process | None:
    """Processo do serviço do driver (`driver.service.process.pid`), se ainda existir."""
    service = getattr(driver, "service", None)
    process = getattr(service, "process", None)
    pid = getattr(process, "pid", None)
    if not isinstance(pid, int) or isinstance(pid, bool):
        return None
    try:
        return psutil.Process(pid)
    except psutil.Error:
        return None


def _terminate_process_tree(process: psutil.Process) -> None:
    """Aguarda até `_QUIT_WAIT_S` o fim do processo; se continuar vivo, encerra a sua árvore.

    O encerramento é feito pelo objeto `psutil.Process` obtido antes do `quit`, que protege
    contra reutilização de PID (RF-030: nunca por nome de processo).
    """
    try:
        process.wait(timeout=_QUIT_WAIT_S)
    except psutil.TimeoutExpired:
        pass
    except psutil.Error:
        return
    else:
        return
    log.warning(
        "Processo do driver (PID {}) ainda ativo após {:g}s; encerrando a árvore de processos",
        process.pid,
        _QUIT_WAIT_S,
    )
    try:
        children = process.children(recursive=True)
    except psutil.Error:
        children = []
    tree = [process, *children]
    for item in tree:
        with suppress(psutil.Error):
            item.kill()
    with suppress(psutil.Error):
        psutil.wait_procs(tree, timeout=_KILL_WAIT_S)


def _service_options(executable: str, options: BrowserOptions) -> tuple[str | None, str | None]:
    """`(executable_path, log_output)` do `Service`: caminho do driver (RF-028) e log do driver."""
    driver_path = resolve_driver_path(executable, options.driver_path)
    log_output: str | None = None
    if options.driver_log_path is not None:
        log_file = _absolute(options.driver_log_path)
        filesystem_utils.ensure_dir(log_file.parent)
        log_output = str(log_file)
    return (None if driver_path is None else str(driver_path)), log_output


# --- Resolução de caminhos --------------------------------------------------------------


def resolve_driver_path(executable: str, explicit: Path | None) -> Path | None:
    """Resolve o executável do driver (RF-028).

    Ordem: `explicit` (deve existir) → `get_settings().drivers_dir / executable` (se existir) →
    None, que deixa a resolução para o Selenium Manager (o `Service` é criado sem
    `executable_path`). O caminho escolhido é registrado em DEBUG.

    Args:
        executable: nome do executável (ex.: `"chromedriver.exe"`, ver `DRIVER_EXECUTABLES`).
        explicit: caminho informado em `BrowserOptions.driver_path`.

    Returns:
        Caminho absoluto do driver, ou None para usar o Selenium Manager.

    Raises:
        DriverInitializationError: `explicit` informado e inexistente.
        ConfigError: variável `RPA3003_*` inválida.
    """
    if explicit is not None:
        path = _absolute(explicit)
        if not path.is_file():
            raise DriverInitializationError(
                f"Driver não encontrado em BrowserOptions.driver_path: '{path}'"
            )
        log.debug("Driver {} definido em BrowserOptions.driver_path: {}", executable, path)
        return path
    drivers_dir = get_settings().drivers_dir
    if drivers_dir is not None:
        candidate = _absolute(drivers_dir / executable)
        if candidate.is_file():
            log.debug("Driver {} encontrado em RPA3003_DRIVERS_DIR: {}", executable, candidate)
            return candidate
        log.debug("Driver {} ausente em RPA3003_DRIVERS_DIR ({})", executable, candidate.parent)
    log.debug("Driver {} será resolvido pelo Selenium Manager", executable)
    return None


def find_edge_executable(explicit: Path | None = None) -> Path:
    """Localiza o `msedge.exe` usado pelo modo IE (RF-025).

    Args:
        explicit: caminho informado em `BrowserOptions.binary_path` (usado se existir).

    Returns:
        Caminho absoluto de `explicit` ou do primeiro de `EDGE_DEFAULT_PATHS` que existir.

    Raises:
        DriverInitializationError: nenhum caminho existe; a mensagem lista os verificados.
    """
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(_absolute(explicit))
    candidates.extend(EDGE_DEFAULT_PATHS)
    for candidate in candidates:
        if candidate.is_file():
            log.debug("Microsoft Edge encontrado: {}", candidate)
            return candidate
    checked = "; ".join(str(candidate) for candidate in candidates)
    raise DriverInitializationError(
        f"Microsoft Edge não encontrado. Caminhos verificados: {checked}"
    )


# --- Builders ---------------------------------------------------------------------------


def _apply_chromium_options(target: ChromiumOptions, options: BrowserOptions) -> None:
    """Regras comuns de Chrome e Edge (RF-023, RF-024, RF-027)."""
    if options.headless:
        target.add_argument("--headless=new")
    if options.window_size is not None:
        width, height = options.window_size
        target.add_argument(f"--window-size={width},{height}")
    elif not options.headless:
        target.add_argument("--start-maximized")
    if options.user_data_dir is not None:
        target.add_argument(f"--user-data-dir={_absolute(options.user_data_dir)}")
    if options.profile_directory:
        target.add_argument(f"--profile-directory={options.profile_directory}")
    if options.proxy:
        target.add_argument(f"--proxy-server={options.proxy}")
    target.add_argument("--disable-notifications")
    target.add_argument("--no-first-run")
    for argument in options.arguments:
        target.add_argument(argument)
    if options.binary_path is not None:
        target.binary_location = str(_absolute(options.binary_path))
    preferences: dict[str, Any] = {}
    if options.download_dir is not None:
        preferences.update(
            {
                "download.default_directory": str(_absolute(options.download_dir)),
                "download.prompt_for_download": False,
                "download.directory_upgrade": True,
                "safebrowsing.enabled": True,
                "plugins.always_open_pdf_externally": True,
            }
        )
    preferences.update(options.preferences)
    if preferences:
        target.add_experimental_option("prefs", preferences)
    target.accept_insecure_certs = options.accept_insecure_certs


def _prepare_download_dir(options: BrowserOptions) -> None:
    """Cria o diretório de downloads antes de iniciar o navegador."""
    if options.download_dir is not None:
        filesystem_utils.ensure_dir(options.download_dir)


class ChromeDriverBuilder:
    """Builder do Google Chrome (`webdriver.Chrome`, RF-023)."""

    def build_options(self, options: BrowserOptions) -> Any:  # noqa: ANN401 - contrato do PRD
        """Retorna selenium.webdriver.ChromeOptions (RF-023). Também adiciona
        '--disable-notifications' e '--no-first-run'; preferências do usuário sobrescrevem
        as de download.

        Args:
            options: opções do framework.

        Returns:
            `ChromeOptions` prontas para o driver (o driver não é iniciado).
        """
        chrome_options = ChromeOptions()
        _apply_chromium_options(chrome_options, options)
        return chrome_options

    def build(self, options: BrowserOptions) -> WebDriver:
        """Inicia o Chrome com o driver resolvido por `resolve_driver_path`.

        Args:
            options: opções do framework.

        Returns:
            Driver do Chrome iniciado.

        Raises:
            DriverInitializationError: driver inexistente ou falha ao iniciar o navegador.
        """
        chrome_options = self.build_options(options)
        executable_path, log_output = _service_options(DRIVER_EXECUTABLES["chrome"], options)
        _prepare_download_dir(options)
        try:
            service = ChromeService(executable_path=executable_path, log_output=log_output)
            return ChromeWebDriver(options=chrome_options, service=service)
        except Exception as exc:
            raise DriverInitializationError(
                f"Falha ao iniciar o Chrome: {_error_text(exc)}"
            ) from exc


class EdgeDriverBuilder:
    """Builder do Microsoft Edge Chromium (`webdriver.Edge`, RF-024)."""

    def build_options(self, options: BrowserOptions) -> Any:  # noqa: ANN401 - contrato do PRD
        """selenium.webdriver.EdgeOptions com as mesmas regras do Chrome.

        Args:
            options: opções do framework.

        Returns:
            `EdgeOptions` prontas para o driver (o driver não é iniciado).
        """
        edge_options = EdgeOptions()
        _apply_chromium_options(edge_options, options)
        return edge_options

    def build(self, options: BrowserOptions) -> WebDriver:
        """Inicia o Edge com o driver resolvido por `resolve_driver_path`.

        Args:
            options: opções do framework.

        Returns:
            Driver do Edge iniciado.

        Raises:
            DriverInitializationError: driver inexistente ou falha ao iniciar o navegador.
        """
        edge_options = self.build_options(options)
        executable_path, log_output = _service_options(DRIVER_EXECUTABLES["edge"], options)
        _prepare_download_dir(options)
        try:
            service = EdgeService(executable_path=executable_path, log_output=log_output)
            return EdgeWebDriver(options=edge_options, service=service)
        except Exception as exc:
            raise DriverInitializationError(f"Falha ao iniciar o Edge: {_error_text(exc)}") from exc


class _IeModeWebElement(WebElement):
    """`WebElement` do modo IE: visibilidade e atributos pelos comandos nativos do IEDriver.

    No Selenium 4, `is_displayed()` e `get_attribute()` executam *atoms* JavaScript que o motor
    do IE11 não executa. O IEDriver aplica as mesmas regras com atoms próprios, compatíveis com o
    IE, nos endpoints `/displayed` e `/attribute/<nome>` (este com a semântica legada do
    `getAttribute`: devolve o valor atual de `value`, `checked` e `selected`).
    """

    def is_displayed(self) -> bool:
        """Indica se o elemento está visível (comando nativo do IEDriver)."""
        response = self.parent.execute(_IE_DISPLAYED_COMMAND, {"id": self.id})
        return bool(response["value"])

    def get_attribute(self, name: str) -> str | None:
        """Atributo ou propriedade do elemento (comando nativo do IEDriver)."""
        return self.get_dom_attribute(name)


def _use_ie_native_element_commands(driver: WebDriver) -> None:
    """Registra o endpoint nativo de visibilidade e troca a classe dos elementos do driver."""
    executor = driver.command_executor
    if not isinstance(executor, str):
        # `add_command` é API pública do Selenium, mas sem anotações de tipo.
        executor.add_command(_IE_DISPLAYED_COMMAND, "GET", _IE_DISPLAYED_URL)  # type: ignore[no-untyped-call]
    driver._web_element_cls = _IeModeWebElement


class EdgeIEModeDriverBuilder:
    """Builder do Edge em modo IE via IEDriver (`webdriver.Ie`, RF-025)."""

    def build_options(self, options: BrowserOptions) -> Any:  # noqa: ANN401 - contrato do PRD
        """selenium.webdriver.IeOptions (RF-025): attach_to_edge_chrome=True,
        edge_executable_path=str(find_edge_executable(binary_path)), ignore_zoom_level,
        ignore_protected_mode_settings, require_window_focus, ensure_clean_session,
        initial_browser_url, browser_attach_timeout, file_upload_dialog_timeout.
        headless=True → ConfigError('O modo IE não suporta headless').

        `arguments` viram opções de linha de comando do Edge (`ie.browserCommandLineSwitches`).

        Args:
            options: opções do framework.

        Returns:
            `IeOptions` prontas para o driver (o driver não é iniciado).

        Raises:
            ConfigError: `headless=True`.
            DriverInitializationError: Edge não encontrado.
        """
        if options.headless:
            raise ConfigError("O modo IE não suporta headless")
        ie_options = IeOptions()
        ie_options.attach_to_edge_chrome = True
        ie_options.edge_executable_path = str(find_edge_executable(options.binary_path))
        ie_options.ignore_zoom_level = options.ie_ignore_zoom_level
        ie_options.ignore_protected_mode_settings = options.ie_ignore_protected_mode
        ie_options.require_window_focus = options.ie_require_window_focus
        ie_options.ensure_clean_session = options.ie_ensure_clean_session
        if options.ie_initial_url:
            ie_options.initial_browser_url = options.ie_initial_url
        ie_options.browser_attach_timeout = options.ie_attach_timeout_ms
        ie_options.file_upload_dialog_timeout = options.ie_file_upload_dialog_timeout_ms
        for argument in options.arguments:
            ie_options.add_argument(argument)
        return ie_options

    def build(self, options: BrowserOptions) -> WebDriver:
        """Qualquer exceção de inicialização → DriverInitializationError cuja mensagem termina
        com IE_MODE_CHECKLIST.

        Args:
            options: opções do framework.

        Returns:
            Driver do Edge em modo IE iniciado.

        Raises:
            ConfigError: `headless=True` ou variável `RPA3003_*` inválida.
            DriverInitializationError: Edge ou driver ausentes, ou falha do IEDriver; a mensagem
                termina com `IE_MODE_CHECKLIST`.
        """
        if options.headless:
            raise ConfigError("O modo IE não suporta headless")
        try:
            ie_options = self.build_options(options)
            executable_path, log_output = _service_options(DRIVER_EXECUTABLES["edge_ie"], options)
            service = IeService(executable_path=executable_path, log_output=log_output)
            driver = IeWebDriver(options=ie_options, service=service)
        except ConfigError:
            raise
        except Exception as exc:
            detail = _error_text(exc).rstrip(". ")
            raise DriverInitializationError(
                f"Falha ao iniciar o Edge em modo IE: {detail}. {IE_MODE_CHECKLIST}"
            ) from exc
        _use_ie_native_element_commands(driver)
        return driver


# --- Factory ----------------------------------------------------------------------------


class DriverFactory:
    """Factory com registro nome → `DriverBuilder` (ADR-06, RF-029)."""

    _registry: ClassVar[dict[str, DriverBuilder]] = {
        BrowserType.CHROME.value: ChromeDriverBuilder(),
        BrowserType.EDGE.value: EdgeDriverBuilder(),
        BrowserType.EDGE_IE.value: EdgeIEModeDriverBuilder(),
    }

    @classmethod
    def register(cls, name: str, builder: DriverBuilder, *, override: bool = False) -> None:
        """Nome normalizado para minúsculas; existente sem override → ConfigError.

        Args:
            name: nome do navegador (ex.: `"firefox"`).
            builder: objeto com `build(options) -> WebDriver`.
            override: substitui um builder já registrado com o mesmo nome.

        Raises:
            ConfigError: nome vazio, ou já registrado sem `override=True`.
        """
        key = _normalize_name(name)
        if not key:
            raise ConfigError("Nome de navegador vazio no registro da DriverFactory")
        if key in cls._registry and not override:
            raise ConfigError(
                f"Navegador '{key}' já registrado na DriverFactory "
                "(use override=True para substituir)"
            )
        cls._registry[key] = builder
        log.debug("Builder de navegador registrado: {}", key)

    @classmethod
    def unregister(cls, name: str) -> None:
        """Remove um builder do registro; nome não registrado é ignorado.

        Args:
            name: nome do navegador.
        """
        if cls._registry.pop(_normalize_name(name), None) is not None:
            log.debug("Builder de navegador removido: {}", _normalize_name(name))

    @classmethod
    def available(cls) -> list[str]:
        """Nomes registrados ordenados.

        Returns:
            Lista ordenada dos nomes registrados.
        """
        return sorted(cls._registry)

    @classmethod
    def create(cls, browser_type: BrowserType | str, options: BrowserOptions) -> WebDriver:
        """Nome não registrado → BrowserNotSupportedError `Navegador '<n>' não suportado.
        Disponíveis: <lista>`. Após build: driver.implicitly_wait(0),
        set_page_load_timeout(options.page_load_timeout_s), window_size/maximize
        (exceto headless).

        Args:
            browser_type: tipo ou nome registrado do navegador.
            options: opções do framework.

        Returns:
            Driver iniciado e configurado.

        Raises:
            BrowserNotSupportedError: nome não registrado.
            DriverInitializationError: falha do builder ou da configuração inicial do driver.
            ConfigError: opções incompatíveis com o navegador.
        """
        name = _normalize_name(browser_type)
        builder = cls._registry.get(name)
        if builder is None:
            available = ", ".join(cls.available())
            raise BrowserNotSupportedError(
                f"Navegador '{name}' não suportado. Disponíveis: {available}"
            )
        try:
            driver = builder.build(options)
        except RPA3003Error:
            raise
        except Exception as exc:
            raise DriverInitializationError(
                f"Falha ao iniciar o navegador '{name}': {_error_text(exc)}"
            ) from exc
        try:
            driver.implicitly_wait(0)
            driver.set_page_load_timeout(options.page_load_timeout_s)
            if not options.headless:
                if options.window_size is not None:
                    driver.set_window_size(*options.window_size)
                else:
                    driver.maximize_window()
        except Exception as exc:
            with suppress(Exception):
                driver.quit()
            raise DriverInitializationError(
                f"Falha ao configurar o navegador '{name}': {_error_text(exc)}"
            ) from exc
        return driver


# --- Facade -----------------------------------------------------------------------------


class Browser:
    """Facade sobre WebDriver. Não inicia o driver no __init__ (inicialização tardia).

    Uso típico: `with Browser(BrowserType.EDGE, opcoes) as browser: ...`. O `WebDriver` nativo
    fica disponível em `driver` para o que a Facade não cobre (ADR-06).
    """

    def __init__(
        self,
        browser_type: BrowserType | str = BrowserType.CHROME,
        options: BrowserOptions | None = None,
    ) -> None:
        """Guarda o tipo e as opções; o driver só é criado em `start()`.

        Args:
            browser_type: `BrowserType` ou nome registrado na `DriverFactory` (`"chrome"`
                equivale a `BrowserType.CHROME`).
            options: opções do navegador (padrão: `BrowserOptions()`).
        """
        self._browser_type: str = _normalize_name(browser_type)
        self._options: BrowserOptions = options if options is not None else BrowserOptions()
        self._driver: WebDriver | None = None

    # Ciclo de vida

    def start(self) -> Self:
        """Cria o driver via DriverFactory; já iniciado → retorna self. Log INFO
        'Navegador iniciado: <tipo> (headless=<bool>)'.

        Returns:
            A própria instância.

        Raises:
            BrowserNotSupportedError: tipo não registrado.
            DriverInitializationError: falha ao iniciar o driver.
            ConfigError: opções incompatíveis (ex.: headless no modo IE).
        """
        if self._driver is not None:
            return self
        self._driver = DriverFactory.create(self._browser_type, self._options)
        log.info("Navegador iniciado: {} (headless={})", self._browser_type, self._options.headless)
        return self

    def quit(self) -> None:
        """RF-030; log INFO 'Navegador encerrado'.

        Idempotente: sem driver, não faz nada. Falhas de `driver.quit()` são registradas em
        WARNING e nunca propagadas; se o processo do serviço do driver continuar vivo após 5 s,
        a árvore desse PID é encerrada via `psutil`.
        """
        driver = self._driver
        if driver is None:
            return
        self._driver = None
        process = _service_process(driver)
        try:
            driver.quit()
        except Exception as exc:
            log.warning(
                "Falha ao encerrar o navegador ({}): {}", type(exc).__name__, _error_text(exc)
            )
        if process is not None:
            _terminate_process_tree(process)
        log.info("Navegador encerrado")

    def __enter__(self) -> Self:
        """Chama start()."""
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Chama quit(); nunca suprime a exceção."""
        self.quit()

    @property
    def driver(self) -> WebDriver:
        """`WebDriver` nativo do Selenium.

        Raises:
            BrowserError: navegador não iniciado.
        """
        if self._driver is None:
            raise BrowserError(
                "Navegador não iniciado: chame start() ou use 'with Browser(...)' antes de usá-lo"
            )
        return self._driver

    @property
    def is_running(self) -> bool:
        """Indica se há um driver ativo (entre `start()` e `quit()`)."""
        return self._driver is not None

    @property
    def browser_type(self) -> str:
        """Nome normalizado do navegador (ex.: `"chrome"`)."""
        return self._browser_type

    @property
    def options(self) -> BrowserOptions:
        """Opções do navegador."""
        return self._options

    @property
    def current_url(self) -> str:
        """URL da aba atual."""
        with _browser_errors("ler a URL atual"):
            return self.driver.current_url

    @property
    def title(self) -> str:
        """Título da aba atual."""
        with _browser_errors("ler o título da página"):
            return self.driver.title

    # Auxiliares internos

    def _timeout(self, timeout: float | None) -> float:
        """`timeout` informado ou `BrowserOptions.default_timeout_s`."""
        return self._options.default_timeout_s if timeout is None else timeout

    def _wait(self, timeout: float) -> WebDriverWait[WebDriver]:
        """`WebDriverWait` sobre o driver atual."""
        return WebDriverWait(self.driver, timeout, poll_frequency=_POLL_FREQUENCY_S)

    def _element_error(
        self, locator: Locator | WebElement, timeout: float, state: str = "não encontrado"
    ) -> ElementNotFoundError:
        """ElementNotFoundError `Elemento <locator> <estado> em <t>s` (+ screenshot, RF-026)."""
        message = f"Elemento {_describe(locator)} {state} em {_seconds(timeout)}"
        screenshot = self._capture_error_screenshot()
        if screenshot is not None:
            message = f"{message} | screenshot: {screenshot}"
        return ElementNotFoundError(message)

    # Navegação

    def open(
        self, url: str, *, wait_for: Locator | None = None, timeout: float | None = None
    ) -> None:
        """driver.get(url); wait_page_loaded(); se wait_for, wait_visible(wait_for).

        Args:
            url: endereço a abrir.
            wait_for: locator de um elemento que deve ficar visível após o carregamento.
            timeout: espera de carregamento e de `wait_for` (padrão: `default_timeout_s`).

        Raises:
            BrowserTimeoutError: página não carregada a tempo.
            ElementNotFoundError: `wait_for` não ficou visível.
            BrowserError: navegador não iniciado ou falha do driver.
        """
        log.debug("Abrindo {}", url)
        with _browser_errors(f"abrir '{url}'"):
            try:
                self.driver.get(url)
            except TimeoutException as exc:
                limit = _seconds(self._options.page_load_timeout_s)
                raise BrowserTimeoutError(f"Página '{url}' não carregou em {limit}") from exc
        self.wait_page_loaded(timeout)
        if wait_for is not None:
            self.wait_visible(wait_for, timeout)

    def refresh(self) -> None:
        """Recarrega a página atual e aguarda o carregamento."""
        with _browser_errors("recarregar a página"):
            self.driver.refresh()
        self.wait_page_loaded()

    def back(self) -> None:
        """Volta à página anterior do histórico e aguarda o carregamento."""
        with _browser_errors("voltar à página anterior"):
            self.driver.back()
        self.wait_page_loaded()

    def wait_page_loaded(self, timeout: float | None = None) -> None:
        """document.readyState == 'complete'; timeout → BrowserTimeoutError.

        Args:
            timeout: tempo máximo (padrão: `default_timeout_s`).
        """
        seconds = self._timeout(timeout)

        def loaded(driver: WebDriver) -> bool:
            return bool(driver.execute_script(_READY_STATE_SCRIPT) == "complete")

        with _browser_errors("aguardar o carregamento da página"):
            try:
                self._wait(seconds).until(loaded)
            except TimeoutException as exc:
                raise BrowserTimeoutError(
                    f"Página não carregada em {_seconds(seconds)} "
                    "(document.readyState diferente de 'complete')"
                ) from exc

    def wait_url_contains(self, fragment: str, timeout: float | None = None) -> None:
        """Aguarda a URL atual conter `fragment`.

        Args:
            fragment: trecho esperado na URL.
            timeout: tempo máximo (padrão: `default_timeout_s`).

        Raises:
            BrowserTimeoutError: a URL não passou a conter o trecho a tempo.
        """
        seconds = self._timeout(timeout)
        with _browser_errors(f"aguardar a URL conter '{fragment}'"):
            try:
                self._wait(seconds).until(ec.url_contains(fragment))
            except TimeoutException as exc:
                raise BrowserTimeoutError(
                    f"A URL não passou a conter '{fragment}' em {_seconds(seconds)} "
                    f"(URL atual: {self.driver.current_url})"
                ) from exc

    # Elementos

    def find(
        self, locator: Locator, *, timeout: float | None = None, visible: bool = False
    ) -> WebElement:
        """presence_of_element_located (ou visibility_of_element_located se visible).
        TimeoutException → ElementNotFoundError `Elemento <locator> não encontrado em
        <timeout>s` (+ ' | screenshot: <caminho>' quando capturado).

        Args:
            locator: `(By.<estratégia>, valor)`.
            timeout: tempo máximo (padrão: `default_timeout_s`).
            visible: exige que o elemento esteja visível.

        Returns:
            O elemento encontrado.
        """
        seconds = self._timeout(timeout)
        condition = (
            ec.visibility_of_element_located(locator)
            if visible
            else ec.presence_of_element_located(locator)
        )
        with _browser_errors(f"localizar o elemento {_describe(locator)}"):
            try:
                return self._wait(seconds).until(condition)
            except TimeoutException as exc:
                raise self._element_error(locator, seconds) from exc

    def find_all(
        self, locator: Locator, *, timeout: float | None = None, min_count: int = 1
    ) -> list[WebElement]:
        """Aguarda até haver min_count elementos; min_count=0 retorna imediatamente a lista atual.

        Args:
            locator: `(By.<estratégia>, valor)`.
            timeout: tempo máximo (padrão: `default_timeout_s`).
            min_count: quantidade mínima de elementos (≥ 0).

        Returns:
            Os elementos encontrados (todos, não só os `min_count` primeiros).

        Raises:
            ValueError: `min_count` negativo.
            ElementNotFoundError: menos de `min_count` elementos no tempo limite.
        """
        if min_count < 0:
            raise ValueError(f"min_count deve ser maior ou igual a 0 (recebido: {min_count})")
        with _browser_errors(f"localizar os elementos {_describe(locator)}"):
            if min_count == 0:
                return list(self.driver.find_elements(*locator))
            seconds = self._timeout(timeout)

            def enough(driver: WebDriver) -> list[WebElement] | Literal[False]:
                found = driver.find_elements(*locator)
                return found if len(found) >= min_count else False

            try:
                return self._wait(seconds).until(enough)
            except TimeoutException as exc:
                state = "não encontrado" if min_count == 1 else f"com menos de {min_count} itens"
                raise self._element_error(locator, seconds, state) from exc

    def exists(self, locator: Locator, *, timeout: float = 0.0) -> bool:
        """Indica se o elemento existe na página (sem screenshot nem exceção de busca).

        Args:
            locator: `(By.<estratégia>, valor)`.
            timeout: tempo máximo de espera; `0` verifica uma única vez.

        Returns:
            True se o elemento estiver presente.
        """
        with _browser_errors(f"verificar o elemento {_describe(locator)}"):
            if timeout <= 0:
                return len(self.driver.find_elements(*locator)) > 0
            try:
                self._wait(timeout).until(ec.presence_of_element_located(locator))
            except TimeoutException:
                return False
            return True

    def wait_visible(self, locator: Locator, timeout: float | None = None) -> WebElement:
        """Aguarda o elemento ficar visível (`find(..., visible=True)`).

        Args:
            locator: `(By.<estratégia>, valor)`.
            timeout: tempo máximo (padrão: `default_timeout_s`).

        Returns:
            O elemento visível.

        Raises:
            ElementNotFoundError: elemento não visível no tempo limite.
        """
        return self.find(locator, timeout=timeout, visible=True)

    def wait_clickable(self, locator: Locator, timeout: float | None = None) -> WebElement:
        """Aguarda o elemento ficar visível e habilitado (`element_to_be_clickable`).

        Args:
            locator: `(By.<estratégia>, valor)`.
            timeout: tempo máximo (padrão: `default_timeout_s`).

        Returns:
            O elemento clicável.

        Raises:
            ElementNotFoundError: elemento ausente ou não clicável no tempo limite.
        """
        seconds = self._timeout(timeout)
        with _browser_errors(f"aguardar o elemento {_describe(locator)}"):
            try:
                return self._wait(seconds).until(ec.element_to_be_clickable(locator))
            except TimeoutException as exc:
                raise self._element_error(locator, seconds, "não clicável") from exc

    def wait_invisible(self, locator: Locator, timeout: float | None = None) -> None:
        """invisibility_of_element_located; timeout → BrowserTimeoutError.

        Args:
            locator: `(By.<estratégia>, valor)`.
            timeout: tempo máximo (padrão: `default_timeout_s`).
        """
        seconds = self._timeout(timeout)
        with _browser_errors(f"aguardar o elemento {_describe(locator)} sumir"):
            try:
                self._wait(seconds).until(ec.invisibility_of_element_located(locator))
            except TimeoutException as exc:
                raise BrowserTimeoutError(
                    f"Elemento {_describe(locator)} ainda visível após {_seconds(seconds)}"
                ) from exc

    # Interações

    def click(
        self,
        target: Locator | WebElement,
        *,
        timeout: float | None = None,
        js_fallback: bool = True,
    ) -> None:
        """Clica no elemento após aguardar que fique clicável (RF-026).

        Repete até `STALE_RETRIES` vezes em `StaleElementReferenceException`; com
        `js_fallback=True`, usa `arguments[0].click()` via JavaScript quando o clique é
        interceptado (`ElementClickInterceptedException`).

        Args:
            target: locator ou elemento.
            timeout: espera do elemento (padrão: `default_timeout_s`).
            js_fallback: usa o clique via JavaScript em clique interceptado.

        Raises:
            ElementNotFoundError: elemento ausente ou não clicável.
            BrowserError: falha do driver, inclusive clique interceptado sem `js_fallback`.
        """
        description = _describe(target)

        def action() -> None:
            element = self._resolve(target, timeout, clickable=True)
            try:
                element.click()
            except ElementClickInterceptedException:
                if not js_fallback:
                    raise
                log.debug("Clique interceptado em {}; usando clique via JavaScript", description)
                self.driver.execute_script(_JS_CLICK, element)

        with _browser_errors(f"clicar em {description}"):
            self._with_stale_retry(action)

    def double_click(self, target: Locator | WebElement, *, timeout: float | None = None) -> None:
        """Clique duplo (`ActionChains.double_click`).

        Args:
            target: locator ou elemento.
            timeout: espera do elemento (padrão: `default_timeout_s`).
        """

        def action() -> None:
            element = self._resolve(target, timeout, clickable=True)
            ActionChains(self.driver).double_click(element).perform()

        with _browser_errors(f"dar clique duplo em {_describe(target)}"):
            self._with_stale_retry(action)

    def hover(self, target: Locator | WebElement, *, timeout: float | None = None) -> None:
        """Move o mouse sobre o elemento (`ActionChains.move_to_element`).

        Args:
            target: locator ou elemento.
            timeout: espera do elemento (padrão: `default_timeout_s`).
        """

        def action() -> None:
            element = self._resolve(target, timeout)
            ActionChains(self.driver).move_to_element(element).perform()

        with _browser_errors(f"posicionar o mouse sobre {_describe(target)}"):
            self._with_stale_retry(action)

    def type_text(
        self,
        target: Locator | WebElement,
        text: str,
        *,
        clear: bool = True,
        press_enter: bool = False,
        sensitive: bool = False,
        timeout: float | None = None,
    ) -> None:
        """clear() seguido de Ctrl+A/Delete quando o valor persistir; send_keys(text);
        Keys.ENTER se press_enter. Log DEBUG 'Digitando em <locator>: <texto ou ****>'.

        Com `sensitive=True`, o texto também é registrado como segredo (`register_secret`), de
        modo que não apareça em nenhum log posterior. Repete até `STALE_RETRIES` vezes em
        `StaleElementReferenceException`.

        Args:
            target: locator ou elemento.
            text: texto a digitar.
            clear: limpa o campo antes de digitar.
            press_enter: envia Enter ao final.
            sensitive: mascara o texto no log (senhas).
            timeout: espera do elemento (padrão: `default_timeout_s`).
        """
        description = _describe(target)
        if sensitive:
            register_secret(text)
        log.debug("Digitando em {}: {}", description, _MASK if sensitive else text)

        def action() -> None:
            element = self._resolve(target, timeout, clickable=True)
            if clear:
                element.clear()
                if element.get_attribute("value"):
                    element.send_keys(Keys.CONTROL, "a")
                    element.send_keys(Keys.DELETE)
            element.send_keys(text)
            if press_enter:
                element.send_keys(Keys.ENTER)

        with _browser_errors(f"digitar em {description}"):
            self._with_stale_retry(action)

    def select_option(
        self,
        target: Locator | WebElement,
        *,
        text: str | None = None,
        value: str | None = None,
        index: int | None = None,
        timeout: float | None = None,
    ) -> None:
        """Exatamente um de text/value/index, senão ValueError. Usa selenium Select.

        Args:
            target: locator ou elemento `<select>`.
            text: texto visível da opção.
            value: atributo `value` da opção.
            index: posição da opção (0-based).
            timeout: espera do elemento (padrão: `default_timeout_s`).

        Raises:
            ValueError: nenhum ou mais de um critério informado.
            ElementNotFoundError: `<select>` ou opção inexistente.
        """
        provided = [
            name
            for name, item in (("text", text), ("value", value), ("index", index))
            if item is not None
        ]
        if len(provided) != 1:
            raise ValueError("Informe exatamente um critério entre text, value e index")
        description = _describe(target)

        def action() -> None:
            select = Select(self._resolve(target, timeout))
            try:
                if text is not None:
                    select.select_by_visible_text(text)
                elif value is not None:
                    select.select_by_value(value)
                elif index is not None:
                    select.select_by_index(index)
            except NoSuchElementException as exc:
                chosen = text if text is not None else value if value is not None else index
                raise ElementNotFoundError(
                    f"Opção {provided[0]}={chosen!r} não encontrada em {description}"
                ) from exc

        with _browser_errors(f"selecionar opção em {description}"):
            self._with_stale_retry(action)

    def get_text(self, target: Locator | WebElement, *, timeout: float | None = None) -> str:
        """element.text com strip.

        Args:
            target: locator ou elemento.
            timeout: espera do elemento (padrão: `default_timeout_s`).

        Returns:
            Texto visível do elemento, sem espaços nas pontas.
        """

        def action() -> str:
            return self._resolve(target, timeout).text.strip()

        with _browser_errors(f"ler o texto de {_describe(target)}"):
            result: str = self._with_stale_retry(action)
            return result

    def get_attribute(
        self, target: Locator | WebElement, name: str, *, timeout: float | None = None
    ) -> str | None:
        """Valor de um atributo ou propriedade do elemento (`element.get_attribute`).

        Args:
            target: locator ou elemento.
            name: nome do atributo (ex.: `"value"`, `"href"`).
            timeout: espera do elemento (padrão: `default_timeout_s`).

        Returns:
            O valor, ou None se o atributo não existir.
        """

        def action() -> str | None:
            return self._resolve(target, timeout).get_attribute(name)

        with _browser_errors(f"ler o atributo '{name}' de {_describe(target)}"):
            result: str | None = self._with_stale_retry(action)
            return result

    def upload_file(self, target: Locator | WebElement, file_path: Path) -> None:
        """send_keys(str(file_path.resolve())); arquivo inexistente → FileOperationError.

        Args:
            target: locator ou elemento `<input type="file">` (pode estar oculto).
            file_path: arquivo a enviar.
        """
        path = Path(file_path).resolve()
        if not path.is_file():
            raise FileOperationError(f"Arquivo para upload não encontrado: '{path}'")
        log.debug("Enviando arquivo {} para {}", path, _describe(target))

        def action() -> None:
            self._resolve(target, None).send_keys(str(path))

        with _browser_errors(f"enviar o arquivo '{path.name}'"):
            self._with_stale_retry(action)

    # Frames, janelas e alertas

    def switch_to_frame(self, frame: Locator | int | str, *, timeout: float | None = None) -> None:
        """frame_to_be_available_and_switch_to_it.

        Args:
            frame: locator do `<iframe>`, índice ou nome/id do frame.
            timeout: tempo máximo (padrão: `default_timeout_s`).

        Raises:
            BrowserTimeoutError: frame indisponível no tempo limite.
        """
        seconds = self._timeout(timeout)

        def available(driver: WebDriver) -> bool:
            try:
                if isinstance(frame, tuple):
                    driver.switch_to.frame(driver.find_element(*frame))
                else:
                    driver.switch_to.frame(frame)
            except (NoSuchFrameException, NoSuchElementException):
                return False
            return True

        with _browser_errors(f"entrar no frame {frame!r}"):
            try:
                self._wait(seconds).until(available)
            except TimeoutException as exc:
                raise BrowserTimeoutError(
                    f"Frame {frame!r} não disponível em {_seconds(seconds)}"
                ) from exc

    def switch_to_default_content(self) -> None:
        """Volta ao documento principal (fora de frames)."""
        with _browser_errors("voltar ao documento principal"):
            self.driver.switch_to.default_content()

    def switch_to_window(
        self,
        *,
        title: str | None = None,
        url_contains: str | None = None,
        index: int | None = None,
        timeout: float | None = None,
    ) -> str:
        """Exatamente um critério; aguarda até timeout a janela aparecer (polling 0,5 s);
        retorna o handle. Não encontrada → BrowserTimeoutError.

        Args:
            title: título exato da janela.
            url_contains: trecho da URL da janela.
            index: posição em `window_handles` (negativos contam do fim).
            timeout: tempo máximo (padrão: `default_timeout_s`).

        Returns:
            Handle da janela que passou a ser a atual.

        Raises:
            ValueError: nenhum ou mais de um critério informado.
        """
        criteria = {
            name: item
            for name, item in (("title", title), ("url_contains", url_contains), ("index", index))
            if item is not None
        }
        if len(criteria) != 1:
            raise ValueError("Informe exatamente um critério entre title, url_contains e index")
        [(criterion, expected)] = criteria.items()
        seconds = self._timeout(timeout)
        deadline = time.monotonic() + seconds
        with _browser_errors(f"trocar para a janela ({criterion}={expected!r})"):
            while True:
                handle = self._find_window(title, url_contains, index)
                if handle is not None:
                    log.debug("Janela atual: {} ({}={!r})", handle, criterion, expected)
                    return handle
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(_WINDOW_POLL_S, remaining))
        raise BrowserTimeoutError(
            f"Janela não encontrada em {_seconds(seconds)} ({criterion}={expected!r})"
        )

    def _find_window(
        self, title: str | None, url_contains: str | None, index: int | None
    ) -> str | None:
        """Procura a janela pelo critério; encontrada, passa a ser a atual."""
        driver = self.driver
        handles = driver.window_handles
        if index is not None:
            if -len(handles) <= index < len(handles):
                driver.switch_to.window(handles[index])
                return handles[index]
            return None
        try:
            original: str | None = driver.current_window_handle
        except NoSuchWindowException:
            original = None
        for handle in handles:
            try:
                driver.switch_to.window(handle)
            except NoSuchWindowException:
                continue
            if title is not None and driver.title == title:
                return handle
            if url_contains is not None and url_contains in driver.current_url:
                return handle
        if original is not None:
            with suppress(NoSuchWindowException):
                driver.switch_to.window(original)
        return None

    def new_tab(self, url: str | None = None) -> str:
        """Abre uma nova aba, que passa a ser a atual.

        Args:
            url: endereço a abrir na nova aba (opcional).

        Returns:
            Handle da nova aba.
        """
        with _browser_errors("abrir uma nova aba"):
            self.driver.switch_to.new_window("tab")
            handle = self.driver.current_window_handle
        if url is not None:
            self.open(url)
        return handle

    def close_current_tab(self) -> None:
        """Fecha a aba e muda para a última restante."""
        with _browser_errors("fechar a aba atual"):
            self.driver.close()
            handles = self.driver.window_handles
            if handles:
                self.driver.switch_to.window(handles[-1])

    def handle_alert(
        self, *, accept: bool = True, text: str | None = None, timeout: float | None = None
    ) -> str:
        """Aguarda alert_is_present; envia text (prompt); aceita/rejeita; retorna o texto do alerta.

        Args:
            accept: aceita (True) ou rejeita (False) o alerta.
            text: texto digitado no `prompt` antes de responder.
            timeout: tempo máximo (padrão: `default_timeout_s`).

        Returns:
            Texto exibido pelo alerta.

        Raises:
            BrowserTimeoutError: nenhum alerta no tempo limite.
        """
        seconds = self._timeout(timeout)
        with _browser_errors("tratar o alerta"):
            try:
                alert = self._wait(seconds).until(ec.alert_is_present())
            except TimeoutException as exc:
                raise BrowserTimeoutError(f"Nenhum alerta exibido em {_seconds(seconds)}") from exc
            message = alert.text or ""
            if text is not None:
                alert.send_keys(text)
            if accept:
                alert.accept()
            else:
                alert.dismiss()
        log.debug("Alerta {}: {}", "aceito" if accept else "rejeitado", message)
        return message

    # Utilidades

    def execute_script(self, script: str, *args: Any) -> Any:  # noqa: ANN401 - retorno do JS
        """Executa JavaScript na página atual (`driver.execute_script`).

        Args:
            script: código JavaScript (use `arguments[i]` para os argumentos).
            *args: argumentos repassados ao script (inclusive `WebElement`).

        Returns:
            O valor retornado pelo script.
        """
        with _browser_errors("executar script"):
            return self.driver.execute_script(script, *args)

    def screenshot(self, path: Path | str | None = None) -> Path:
        """path None → <screenshot_dir ou CWD>/<AAAAMMDD-HHMMSS>.png.

        Sem `path`, um nome já existente ganha o sufixo ` (1)`, ` (2)`... A gravação é atômica.

        Args:
            path: arquivo PNG de destino.

        Returns:
            Caminho absoluto do arquivo gravado.
        """
        if path is None:
            base = self._options.screenshot_dir or Path.cwd()
            target = filesystem_utils.unique_path(Path(base) / f"{_timestamp()}.png")
        else:
            target = _absolute(path)
        with _browser_errors("capturar o screenshot"):
            data = self.driver.get_screenshot_as_png()
        saved = filesystem_utils.atomic_write_bytes(target, data)
        log.debug("Screenshot salvo: {}", saved)
        return saved

    def wait_download(self, pattern: str = "*", *, timeout: float = 120.0) -> Path:
        """RF-027; considera apenas arquivos com st_mtime posterior ao início da chamada
        (delegando a filesystem_utils.wait_for_file com newer_than). Timeout → DownloadTimeoutError.

        Ignora `*.crdownload`, `*.tmp`, `*.partial` e `*.part` e exige tamanho estável por 1 s.
        Chame logo após a ação que dispara o download.

        Args:
            pattern: padrão glob do arquivo (ex.: `"*.csv"`).
            timeout: tempo máximo de espera, em segundos.

        Returns:
            Caminho absoluto do arquivo baixado.

        Raises:
            ConfigError: `BrowserOptions.download_dir` não definido.
            DownloadTimeoutError: nenhum arquivo novo e estável no tempo limite.
        """
        directory = self._options.download_dir
        if directory is None:
            raise ConfigError("wait_download requer BrowserOptions.download_dir definido")
        started = time.time()
        started_monotonic = time.monotonic()
        try:
            downloaded = filesystem_utils.wait_for_file(
                directory,
                pattern,
                timeout=timeout,
                stable_seconds=_DOWNLOAD_STABLE_S,
                newer_than=started,
            )
        except FileOperationError as exc:
            if time.monotonic() - started_monotonic < timeout:
                raise  # erro imediato (ex.: padrão inválido), não um timeout
            raise DownloadTimeoutError(
                f"Download '{pattern}' não concluído em {_absolute(directory)} após {timeout:g}s"
            ) from exc
        log.info("Download concluído: {}", downloaded)
        return downloaded

    def get_cookies(self) -> list[dict[str, Any]]:
        """Cookies visíveis na página atual.

        Returns:
            Lista de cookies (`name`, `value`, `domain`...).
        """
        with _browser_errors("ler os cookies"):
            return self.driver.get_cookies()

    def add_cookie(self, cookie: dict[str, Any]) -> None:
        """Adiciona um cookie ao domínio da página atual.

        Args:
            cookie: dicionário com ao menos `name` e `value`.
        """
        with _browser_errors("adicionar o cookie"):
            self.driver.add_cookie(cookie)

    # Interno (testável)

    def _with_stale_retry(self, action: Callable[[], Any]) -> Any:  # noqa: ANN401 - repassa o retorno
        """Executa action até STALE_RETRIES vezes em StaleElementReferenceException."""
        attempt = 1
        while True:
            try:
                return action()
            except StaleElementReferenceException:
                if attempt >= STALE_RETRIES:
                    raise
                log.debug("Elemento obsoleto (tentativa {}/{}); repetindo", attempt, STALE_RETRIES)
                attempt += 1

    def _resolve(
        self, target: Locator | WebElement, timeout: float | None, *, clickable: bool = False
    ) -> WebElement:
        """Elemento de um alvo: busca o locator (presença ou clicável) ou valida o WebElement."""
        if isinstance(target, tuple):
            if clickable:
                return self.wait_clickable(target, timeout)
            return self.find(target, timeout=timeout)
        if not clickable:
            return target
        seconds = self._timeout(timeout)
        try:
            return self._wait(seconds).until(ec.element_to_be_clickable(target))
        except TimeoutException as exc:
            raise self._element_error(target, seconds, "não clicável") from exc

    def _capture_error_screenshot(self) -> Path | None:
        """Somente se screenshot_on_error e screenshot_dir; nome '<AAAAMMDD-HHMMSS>_erro.png';
        falhas ao capturar são registradas em WARNING e retornam None."""
        options = self._options
        driver = self._driver
        if not options.screenshot_on_error or options.screenshot_dir is None or driver is None:
            return None
        try:
            target = filesystem_utils.unique_path(
                Path(options.screenshot_dir) / f"{_timestamp()}_erro.png"
            )
            saved = filesystem_utils.atomic_write_bytes(target, driver.get_screenshot_as_png())
        except Exception as exc:
            log.warning("Não foi possível capturar o screenshot de erro: {}", _error_text(exc))
            return None
        log.debug("Screenshot de erro salvo: {}", saved)
        return saved
