"""Testes de `bots/browser_selenium.py` (RF-022 a RF-030) com driver e builders simulados.

Nenhum navegador real é iniciado: os testes da `Browser` usam um builder falso registrado na
`DriverFactory` (que devolve o `fake_driver` do conftest), e os testes dos builders simulam
`webdriver.Chrome/Edge/Ie` e os `Service`. O `psutil` é simulado em todos os testes
(fixture autouse), para que `Browser.quit()` nunca encerre um processo real.
"""

from __future__ import annotations

import os
import re
import threading
import time
from collections import namedtuple
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, PropertyMock, call

import psutil
import pytest
from selenium.common.exceptions import (
    ElementClickInterceptedException,
    JavascriptException,
    NoAlertPresentException,
    NoSuchElementException,
    NoSuchFrameException,
    NoSuchWindowException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.remote.command import Command
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement
from urllib3.exceptions import MaxRetryError

from rpa_3003.bots import browser_selenium
from rpa_3003.bots.browser_selenium import (
    DRIVER_EXECUTABLES,
    EDGE_DEFAULT_PATHS,
    IE_MODE_CHECKLIST,
    STALE_RETRIES,
    Browser,
    BrowserOptions,
    BrowserType,
    ChromeDriverBuilder,
    DriverFactory,
    EdgeDriverBuilder,
    EdgeIEModeDriverBuilder,
    find_edge_executable,
    resolve_driver_path,
)
from rpa_3003.core.config import reset_settings_cache
from rpa_3003.core.exceptions import (
    BrowserError,
    BrowserNotSupportedError,
    BrowserTimeoutError,
    ConfigError,
    DownloadTimeoutError,
    DriverInitializationError,
    ElementNotFoundError,
    FileOperationError,
)
from rpa_3003.core.logger import setup_logging

ReadLines = Callable[[Path], list[str]]
ERROR_SCREENSHOT = re.compile(r"^\d{8}-\d{6}_erro\.png$")
PLAIN_SCREENSHOT = re.compile(r"^\d{8}-\d{6}\.png$")
SECRET = "S3nh@-do-Portal"


class FakeBuilder:
    """Builder falso: devolve sempre o mesmo driver e registra as opções recebidas."""

    def __init__(self, driver: Any) -> None:
        self.driver = driver
        self.received: list[BrowserOptions] = []

    def build(self, options: BrowserOptions) -> Any:
        self.received.append(options)
        return self.driver


def _element(**attributes: Any) -> MagicMock:
    element = MagicMock(spec=WebElement)
    element.is_displayed.return_value = True
    element.is_enabled.return_value = True
    element.get_attribute.return_value = ""
    element.text = ""
    for name, value in attributes.items():
        setattr(element, name, value)
    return element


@pytest.fixture(autouse=True)
def service_process(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Simula `psutil.Process`: por padrão, o serviço do driver termina dentro da espera."""
    process = MagicMock(name="process")
    process.pid = 4242
    process.wait.return_value = 0
    process.children.return_value = []
    monkeypatch.setattr(psutil, "Process", MagicMock(name="Process", return_value=process))
    monkeypatch.setattr(psutil, "wait_procs", MagicMock(name="wait_procs", return_value=([], [])))
    return process


@pytest.fixture
def fake_builder(fake_driver: MagicMock) -> FakeBuilder:
    builder = FakeBuilder(fake_driver)
    DriverFactory.register("fake", builder)
    return builder


@pytest.fixture
def make_browser(fake_builder: FakeBuilder) -> Callable[..., Browser]:
    def _make(**options: Any) -> Browser:
        options.setdefault("default_timeout_s", 0.3)
        return Browser("fake", BrowserOptions(**options)).start()

    return _make


@pytest.fixture
def browser(make_browser: Callable[..., Browser]) -> Browser:
    return make_browser()


@pytest.fixture
def chromium_mocks(monkeypatch: pytest.MonkeyPatch) -> dict[str, MagicMock]:
    """Substitui webdriver.Chrome/Edge e os seus Service (nenhum processo é iniciado)."""
    mocks = {
        "ChromeService": MagicMock(name="ChromeService"),
        "ChromeWebDriver": MagicMock(name="ChromeWebDriver"),
        "EdgeService": MagicMock(name="EdgeService"),
        "EdgeWebDriver": MagicMock(name="EdgeWebDriver"),
        "IeService": MagicMock(name="IeService"),
        "IeWebDriver": MagicMock(name="IeWebDriver"),
    }
    for name, mock in mocks.items():
        monkeypatch.setattr(browser_selenium, name, mock)
    return mocks


@pytest.fixture
def edge_binary(tmp_path: Path) -> Path:
    binary = tmp_path / "edge" / "msedge.exe"
    binary.parent.mkdir()
    binary.write_bytes(b"MZ")
    return binary


# --- Constantes e tipos -----------------------------------------------------------------


def test_constants_follow_the_prd() -> None:
    assert DRIVER_EXECUTABLES == {
        "chrome": "chromedriver.exe",
        "edge": "msedgedriver.exe",
        "edge_ie": "IEDriverServer.exe",
    }
    assert list(EDGE_DEFAULT_PATHS) == [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ]
    assert STALE_RETRIES == 3
    assert IE_MODE_CHECKLIST.startswith("Verifique: (1) IEDriverServer.exe 32 bits")
    assert "(2) zoom do navegador em 100%" in IE_MODE_CHECKLIST
    assert IE_MODE_CHECKLIST.endswith("FEATURE_BFCACHE (iexplore.exe=0) configurada.")
    assert [member.value for member in BrowserType] == ["chrome", "edge", "edge_ie"]


def test_browser_options_defaults() -> None:
    options = BrowserOptions()
    assert options.headless is False
    assert options.window_size is None
    assert options.page_load_timeout_s == 60.0
    assert options.default_timeout_s == 30.0
    assert options.accept_insecure_certs is False
    assert options.screenshot_on_error is True
    assert options.arguments == []
    assert options.preferences == {}
    assert options.ie_ensure_clean_session is True
    assert options.ie_attach_timeout_ms == 30_000
    assert options.ie_file_upload_dialog_timeout_ms == 3_000
    assert BrowserOptions().arguments is not options.arguments


def test_module_all_lists_existing_symbols() -> None:
    missing = [name for name in browser_selenium.__all__ if not hasattr(browser_selenium, name)]
    assert missing == []


# --- RF-022: classe única Browser -------------------------------------------------------


def test_context_manager_quits_with_and_without_exception(fake_driver: MagicMock) -> None:
    DriverFactory.register("chrome", FakeBuilder(fake_driver), override=True)
    options = BrowserOptions(headless=True)

    with Browser(BrowserType.CHROME, options) as b:
        assert b.is_running is True
        assert b.driver is fake_driver
    assert fake_driver.quit.call_count == 1
    assert b.is_running is False

    with pytest.raises(RuntimeError, match="falha no bloco"), Browser(BrowserType.CHROME) as b2:
        raise RuntimeError("falha no bloco")
    assert fake_driver.quit.call_count == 2
    assert b2.is_running is False


def test_string_browser_type_is_equivalent_to_enum(fake_driver: MagicMock) -> None:
    builder = FakeBuilder(fake_driver)
    DriverFactory.register("chrome", builder, override=True)

    assert Browser("chrome").browser_type == Browser(BrowserType.CHROME).browser_type == "chrome"
    assert Browser(" Chrome ").browser_type == "chrome"
    assert Browser().browser_type == "chrome"
    Browser("chrome").start()
    Browser(BrowserType.CHROME).start()
    assert len(builder.received) == 2


def test_unregistered_browser_raises_listing_available() -> None:
    browser = Browser("opera")
    with pytest.raises(BrowserNotSupportedError) as info:
        browser.start()
    assert str(info.value) == "Navegador 'opera' não suportado. Disponíveis: chrome, edge, edge_ie"
    assert browser.is_running is False


def test_driver_before_start_raises_browser_error() -> None:
    with pytest.raises(BrowserError, match=r"^Navegador não iniciado"):
        _ = Browser().driver
    with pytest.raises(BrowserError, match=r"^Navegador não iniciado"):
        Browser().open("https://example.com")


def test_start_is_idempotent_and_logs(
    fake_builder: FakeBuilder, tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path, user="robo", console=False)
    options = BrowserOptions(headless=True)
    browser = Browser("fake", options)

    assert browser.start() is browser
    assert browser.start() is browser
    browser.quit()

    assert len(fake_builder.received) == 1
    assert fake_builder.received[0] is options
    assert browser.options is options
    lines = read_log_lines(tmp_path)
    assert any(line.endswith("Navegador iniciado: fake (headless=True)") for line in lines)
    assert any(line.endswith("Navegador encerrado") for line in lines)
    assert any("[browser_selenium.py]" in line for line in lines)


def test_current_url_and_title(browser: Browser, fake_driver: MagicMock) -> None:
    fake_driver.current_url = "https://portal.local/inicio"
    fake_driver.title = "Portal"
    assert browser.current_url == "https://portal.local/inicio"
    assert browser.title == "Portal"


# --- RF-023 / RF-024: Chrome e Edge -----------------------------------------------------

CHROMIUM_BUILDERS = [
    pytest.param(ChromeDriverBuilder, "ChromeOptions", id="chrome"),
    pytest.param(EdgeDriverBuilder, "EdgeOptions", id="edge"),
]


@pytest.mark.parametrize(("builder_class", "options_class"), CHROMIUM_BUILDERS)
def test_chromium_options_headless_and_downloads(builder_class: type, options_class: str) -> None:
    options = builder_class().build_options(BrowserOptions(headless=True, download_dir=Path("d")))

    assert type(options) is getattr(browser_selenium, options_class)
    assert "--headless=new" in options.arguments
    assert "--disable-notifications" in options.arguments
    assert "--no-first-run" in options.arguments
    assert "--start-maximized" not in options.arguments
    prefs = options.experimental_options["prefs"]
    assert prefs == {
        "download.default_directory": str(Path.cwd() / "d"),
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "safebrowsing.enabled": True,
        "plugins.always_open_pdf_externally": True,
    }
    assert options.accept_insecure_certs is False


@pytest.mark.parametrize(("builder_class", "options_class"), CHROMIUM_BUILDERS)
def test_chromium_options_all_fields(
    builder_class: type, options_class: str, tmp_path: Path
) -> None:
    browser_options = BrowserOptions(
        window_size=(1280, 720),
        user_data_dir=tmp_path / "perfil",
        profile_directory="Profile 1",
        proxy="proxy.empresa:8080",
        arguments=["--lang=pt-BR"],
        binary_path=tmp_path / "bin" / "browser.exe",
        download_dir=tmp_path / "downloads",
        preferences={"download.prompt_for_download": True, "intl.accept_languages": "pt-BR"},
        accept_insecure_certs=True,
    )

    options = builder_class().build_options(browser_options)

    assert options.arguments == [
        "--window-size=1280,720",
        f"--user-data-dir={tmp_path / 'perfil'}",
        "--profile-directory=Profile 1",
        "--proxy-server=proxy.empresa:8080",
        "--disable-notifications",
        "--no-first-run",
        "--lang=pt-BR",
    ]
    assert options.binary_location == str(tmp_path / "bin" / "browser.exe")
    prefs = options.experimental_options["prefs"]
    assert prefs["download.prompt_for_download"] is True  # preferência do usuário prevalece
    assert prefs["intl.accept_languages"] == "pt-BR"
    assert prefs["download.default_directory"] == str(tmp_path / "downloads")
    assert options.accept_insecure_certs is True


@pytest.mark.parametrize(("builder_class", "options_class"), CHROMIUM_BUILDERS)
def test_chromium_options_maximized_without_prefs(builder_class: type, options_class: str) -> None:
    options = builder_class().build_options(BrowserOptions())
    assert "--start-maximized" in options.arguments
    assert "--headless=new" not in options.arguments
    assert "prefs" not in options.experimental_options


@pytest.mark.parametrize(
    ("builder_class", "prefix", "executable"),
    [
        pytest.param(ChromeDriverBuilder, "Chrome", "chromedriver.exe", id="chrome"),
        pytest.param(EdgeDriverBuilder, "Edge", "msedgedriver.exe", id="edge"),
    ],
)
def test_chromium_build_uses_service_and_creates_dirs(
    builder_class: type,
    prefix: str,
    executable: str,
    chromium_mocks: dict[str, MagicMock],
    tmp_path: Path,
) -> None:
    driver_file = tmp_path / "drivers" / executable
    driver_file.parent.mkdir()
    driver_file.write_bytes(b"MZ")
    downloads = tmp_path / "downloads"
    log_file = tmp_path / "logs" / "driver.log"
    options = BrowserOptions(
        driver_path=driver_file, download_dir=downloads, driver_log_path=log_file
    )

    driver = builder_class().build(options)

    service = chromium_mocks[f"{prefix}Service"]
    web_driver = chromium_mocks[f"{prefix}WebDriver"]
    service.assert_called_once_with(executable_path=str(driver_file), log_output=str(log_file))
    assert driver is web_driver.return_value
    assert web_driver.call_args.kwargs["service"] is service.return_value
    assert downloads.is_dir()
    assert log_file.parent.is_dir()


@pytest.mark.parametrize(
    ("builder_class", "prefix"),
    [pytest.param(ChromeDriverBuilder, "Chrome"), pytest.param(EdgeDriverBuilder, "Edge")],
)
def test_chromium_build_without_driver_uses_selenium_manager(
    builder_class: type, prefix: str, chromium_mocks: dict[str, MagicMock]
) -> None:
    builder_class().build(BrowserOptions())
    chromium_mocks[f"{prefix}Service"].assert_called_once_with(
        executable_path=None, log_output=None
    )


@pytest.mark.parametrize(
    ("builder_class", "prefix"),
    [pytest.param(ChromeDriverBuilder, "Chrome"), pytest.param(EdgeDriverBuilder, "Edge")],
)
def test_chromium_build_failure_is_wrapped(
    builder_class: type, prefix: str, chromium_mocks: dict[str, MagicMock]
) -> None:
    chromium_mocks[f"{prefix}WebDriver"].side_effect = WebDriverException(
        "session not created: This version of ChromeDriver only supports Chrome version 114"
    )
    with pytest.raises(DriverInitializationError) as info:
        builder_class().build(BrowserOptions())
    assert str(info.value).startswith(f"Falha ao iniciar o {prefix}: session not created")
    assert "only supports Chrome version 114" in str(info.value)
    assert isinstance(info.value.__cause__, WebDriverException)


# --- RF-025: Edge em modo IE ------------------------------------------------------------


@pytest.mark.windows
def test_ie_options_attach_to_installed_edge() -> None:
    options = EdgeIEModeDriverBuilder().build_options(
        BrowserOptions(ie_initial_url="https://legado.local")
    )

    assert options.attach_to_edge_chrome is True
    assert options.initial_browser_url == "https://legado.local"
    edge = Path(options.edge_executable_path)
    assert edge.name.lower() == "msedge.exe"
    assert edge.is_file()


def test_ie_options_apply_every_flag(edge_binary: Path) -> None:
    options = EdgeIEModeDriverBuilder().build_options(
        BrowserOptions(
            binary_path=edge_binary,
            ie_initial_url="https://legado.local",
            ie_ignore_zoom_level=True,
            ie_ignore_protected_mode=True,
            ie_require_window_focus=True,
            ie_ensure_clean_session=False,
            ie_attach_timeout_ms=45_000,
            ie_file_upload_dialog_timeout_ms=5_000,
            arguments=["-private"],
        )
    )

    assert type(options) is browser_selenium.IeOptions
    assert options.attach_to_edge_chrome is True
    assert options.edge_executable_path == str(edge_binary)
    assert options.ignore_zoom_level is True
    assert options.ignore_protected_mode_settings is True
    assert options.require_window_focus is True
    assert options.ensure_clean_session is False
    assert options.initial_browser_url == "https://legado.local"
    assert options.browser_attach_timeout == 45_000
    assert options.file_upload_dialog_timeout == 5_000
    assert options.arguments == ["-private"]


def test_ie_options_defaults_without_initial_url(edge_binary: Path) -> None:
    options = EdgeIEModeDriverBuilder().build_options(BrowserOptions(binary_path=edge_binary))
    assert options.initial_browser_url is None
    assert options.ignore_zoom_level is False
    assert options.ensure_clean_session is True
    assert options.browser_attach_timeout == 30_000
    assert options.file_upload_dialog_timeout == 3_000


def test_edge_not_found_lists_checked_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    defaults = (tmp_path / "x86" / "msedge.exe", tmp_path / "x64" / "msedge.exe")
    monkeypatch.setattr(browser_selenium, "EDGE_DEFAULT_PATHS", defaults)
    explicit = tmp_path / "outro" / "msedge.exe"

    with pytest.raises(DriverInitializationError) as info:
        find_edge_executable(explicit)

    message = str(info.value)
    assert message.startswith("Microsoft Edge não encontrado. Caminhos verificados: ")
    for path in (explicit, *defaults):
        assert str(path) in message


def test_find_edge_executable_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, edge_binary: Path
) -> None:
    default = tmp_path / "padrao" / "msedge.exe"
    default.parent.mkdir()
    default.write_bytes(b"MZ")
    monkeypatch.setattr(browser_selenium, "EDGE_DEFAULT_PATHS", (tmp_path / "nada.exe", default))

    assert find_edge_executable(edge_binary) == edge_binary
    assert find_edge_executable(tmp_path / "inexistente.exe") == default
    assert find_edge_executable() == default


def test_ie_headless_raises_config_error_on_start() -> None:
    browser = Browser(BrowserType.EDGE_IE, BrowserOptions(headless=True))
    with pytest.raises(ConfigError, match="modo IE não suporta headless"):
        browser.start()
    with pytest.raises(ConfigError, match=r"^O modo IE não suporta headless$"):
        EdgeIEModeDriverBuilder().build_options(BrowserOptions(headless=True))
    assert browser.is_running is False


def test_ie_driver_failure_ends_with_checklist(
    chromium_mocks: dict[str, MagicMock], edge_binary: Path
) -> None:
    chromium_mocks["IeWebDriver"].side_effect = WebDriverException(
        "Unexpected error launching Internet Explorer."
    )

    with pytest.raises(DriverInitializationError) as info:
        EdgeIEModeDriverBuilder().build(BrowserOptions(binary_path=edge_binary))

    message = str(info.value)
    assert message == (
        "Falha ao iniciar o Edge em modo IE: Unexpected error launching Internet Explorer. "
        + IE_MODE_CHECKLIST
    )
    assert "zoom do navegador em 100%" in message
    assert "Modo Protegido" in message
    assert "IEDriverServer.exe 32 bits" in message
    chromium_mocks["IeService"].assert_called_once_with(executable_path=None, log_output=None)


def test_ie_missing_edge_is_reported_with_checklist(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, chromium_mocks: dict[str, MagicMock]
) -> None:
    monkeypatch.setattr(browser_selenium, "EDGE_DEFAULT_PATHS", (tmp_path / "msedge.exe",))
    with pytest.raises(DriverInitializationError) as info:
        EdgeIEModeDriverBuilder().build(BrowserOptions())
    assert "Caminhos verificados" in str(info.value)
    assert str(info.value).endswith(IE_MODE_CHECKLIST)
    chromium_mocks["IeWebDriver"].assert_not_called()


def test_ie_build_success_returns_driver(
    chromium_mocks: dict[str, MagicMock], edge_binary: Path
) -> None:
    driver = EdgeIEModeDriverBuilder().build(BrowserOptions(binary_path=edge_binary))
    assert driver is chromium_mocks["IeWebDriver"].return_value
    ie_options = chromium_mocks["IeWebDriver"].call_args.kwargs["options"]
    assert ie_options.attach_to_edge_chrome is True
    # Elementos do modo IE usam os comandos nativos do IEDriver (atoms JS falham no IE11).
    assert driver._web_element_cls is browser_selenium._IeModeWebElement
    driver.command_executor.add_command.assert_called_once_with(
        "rpa3003IsElementDisplayed", "GET", "/session/$sessionId/element/$id/displayed"
    )


def test_ie_mode_web_element_uses_native_commands() -> None:
    parent = MagicMock(name="driver")
    element = browser_selenium._IeModeWebElement(parent, "elemento-1")

    parent.execute.return_value = {"value": False}
    assert element.is_displayed() is False
    parent.execute.assert_called_with("rpa3003IsElementDisplayed", {"id": "elemento-1"})

    parent.execute.return_value = {"value": "ana"}
    assert element.get_attribute("value") == "ana"
    parent.execute.assert_called_with(
        Command.GET_ELEMENT_ATTRIBUTE, {"name": "value", "id": "elemento-1"}
    )


def test_ie_native_commands_skip_string_executor() -> None:
    driver = MagicMock(name="driver")
    driver.command_executor = "http://127.0.0.1:5555"
    browser_selenium._use_ie_native_element_commands(driver)
    assert driver._web_element_cls is browser_selenium._IeModeWebElement


# --- RF-026: esperas, elementos obsoletos e evidências ---------------------------------


def test_implicit_wait_zero_page_load_timeout_and_maximize(
    fake_builder: FakeBuilder, fake_driver: MagicMock
) -> None:
    Browser("fake", BrowserOptions(page_load_timeout_s=45.0)).start()

    fake_driver.implicitly_wait.assert_called_once_with(0)
    fake_driver.set_page_load_timeout.assert_called_once_with(45.0)
    fake_driver.maximize_window.assert_called_once_with()
    fake_driver.set_window_size.assert_not_called()


def test_window_size_and_headless_window_rules(
    fake_builder: FakeBuilder, fake_driver: MagicMock
) -> None:
    Browser("fake", BrowserOptions(window_size=(1280, 720))).start()
    fake_driver.set_window_size.assert_called_once_with(1280, 720)

    fake_driver.reset_mock()
    Browser("fake", BrowserOptions(headless=True, window_size=(800, 600))).start()
    fake_driver.set_window_size.assert_not_called()
    fake_driver.maximize_window.assert_not_called()


def test_find_timeout_raises_element_not_found(browser: Browser, fake_driver: MagicMock) -> None:
    fake_driver.find_element.side_effect = NoSuchElementException("sem elemento")

    started = time.monotonic()
    with pytest.raises(ElementNotFoundError) as info:
        browser.find(("id", "x"), timeout=0.5)

    assert str(info.value) == "Elemento ('id', 'x') não encontrado em 0.5s"
    assert "('id', 'x')" in str(info.value)
    assert "0.5" in str(info.value)
    assert time.monotonic() - started >= 0.5
    assert isinstance(info.value.__cause__, TimeoutException)


def test_find_timeout_saves_error_screenshot(
    make_browser: Callable[..., Browser], fake_driver: MagicMock, tmp_path: Path
) -> None:
    shots = tmp_path / "logs" / "screenshots"
    browser = make_browser(screenshot_dir=shots)
    fake_driver.find_element.side_effect = NoSuchElementException("sem elemento")

    with pytest.raises(ElementNotFoundError) as info:
        browser.find((By.ID, "btnExportar"), timeout=0.3)

    [screenshot] = list(shots.iterdir())
    assert ERROR_SCREENSHOT.match(screenshot.name)
    assert screenshot.read_bytes() == fake_driver.get_screenshot_as_png.return_value
    assert str(info.value) == (
        f"Elemento ('id', 'btnExportar') não encontrado em 0.3s | screenshot: {screenshot}"
    )


def test_error_screenshot_disabled_or_failing(
    make_browser: Callable[..., Browser],
    fake_driver: MagicMock,
    tmp_path: Path,
    read_log_lines: ReadLines,
) -> None:
    fake_driver.find_element.side_effect = NoSuchElementException("sem elemento")
    shots = tmp_path / "shots"

    disabled = make_browser(screenshot_dir=shots, screenshot_on_error=False)
    with pytest.raises(ElementNotFoundError, match=r"em 0\.3s$"):
        disabled.find(("id", "x"))
    assert not shots.exists()

    setup_logging(tmp_path / "logs", console=False)
    fake_driver.get_screenshot_as_png.side_effect = WebDriverException("janela fechada")
    failing = make_browser(screenshot_dir=shots)
    with pytest.raises(ElementNotFoundError) as info:
        failing.find(("id", "x"))
    assert "screenshot" not in str(info.value)
    lines = read_log_lines(tmp_path / "logs")
    assert any(
        "[WARNING]" in line
        and "Não foi possível capturar o screenshot de erro: janela fechada" in line
        for line in lines
    )


def test_click_retries_stale_element_twice(browser: Browser, fake_driver: MagicMock) -> None:
    element = _element()
    element.click.side_effect = [
        StaleElementReferenceException("obsoleto"),
        StaleElementReferenceException("obsoleto"),
        None,
    ]
    fake_driver.find_element.return_value = element

    browser.click(("id", "btn"))

    assert element.click.call_count == 3


def test_click_stale_retries_exhausted(browser: Browser, fake_driver: MagicMock) -> None:
    element = _element()
    element.click.side_effect = StaleElementReferenceException("obsoleto")
    fake_driver.find_element.return_value = element

    with pytest.raises(BrowserError, match=r"^Falha ao clicar em \('id', 'btn'\): obsoleto"):
        browser.click(("id", "btn"))
    assert element.click.call_count == STALE_RETRIES


def test_click_intercepted_uses_javascript(browser: Browser, fake_driver: MagicMock) -> None:
    element = _element()
    element.click.side_effect = ElementClickInterceptedException("sobreposto")
    fake_driver.find_element.return_value = element

    browser.click(("id", "btn"))

    fake_driver.execute_script.assert_called_with("arguments[0].click();", element)


def test_click_intercepted_without_fallback(browser: Browser, fake_driver: MagicMock) -> None:
    element = _element()
    element.click.side_effect = ElementClickInterceptedException("sobreposto")
    fake_driver.find_element.return_value = element

    with pytest.raises(BrowserError, match=r"clicar em \('id', 'btn'\): sobreposto"):
        browser.click(("id", "btn"), js_fallback=False)


def test_click_web_element_target(browser: Browser, fake_driver: MagicMock) -> None:
    element = _element()
    browser.click(element)
    element.click.assert_called_once_with()
    fake_driver.find_element.assert_not_called()

    element.is_enabled.return_value = False
    with pytest.raises(ElementNotFoundError, match=r"^Elemento <WebElement> não clicável em 0\.3s"):
        browser.click(element)


def test_with_stale_retry_reraises_after_limit(browser: Browser) -> None:
    action = MagicMock(side_effect=StaleElementReferenceException("obsoleto"))
    with pytest.raises(StaleElementReferenceException):
        browser._with_stale_retry(action)
    assert action.call_count == STALE_RETRIES

    assert browser._with_stale_retry(lambda: 42) == 42


def test_type_text_sensitive_logs_mask(
    browser: Browser, fake_driver: MagicMock, tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path, user="robo", level="DEBUG", console=False)
    element = _element()
    fake_driver.find_element.return_value = element

    browser.type_text(("id", "senha"), SECRET, sensitive=True)
    browser.type_text(("id", "usuario"), "ana")
    browser.get_text(("id", "eco"))  # o segredo registrado nunca volta ao log
    browser.execute_script(f"return '{SECRET}';")

    element.send_keys.assert_any_call(SECRET)
    lines = read_log_lines(tmp_path)
    assert any(line.endswith("Digitando em ('id', 'senha'): ****") for line in lines)
    assert any(line.endswith("Digitando em ('id', 'usuario'): ana") for line in lines)
    assert not any(SECRET in line for line in lines)


def test_type_text_clears_persisting_value_and_presses_enter(
    browser: Browser, fake_driver: MagicMock
) -> None:
    element = _element()
    element.get_attribute.return_value = "valor antigo"
    fake_driver.find_element.return_value = element

    browser.type_text(("id", "busca"), "abc", press_enter=True)

    element.clear.assert_called_once_with()
    assert element.send_keys.call_args_list == [
        call(Keys.CONTROL, "a"),
        call(Keys.DELETE),
        call("abc"),
        call(Keys.ENTER),
    ]


def test_type_text_without_clear_and_with_stale_retry(
    browser: Browser, fake_driver: MagicMock
) -> None:
    element = _element()
    element.send_keys.side_effect = [StaleElementReferenceException("obsoleto"), None]
    fake_driver.find_element.return_value = element

    browser.type_text(("id", "campo"), "xyz", clear=False)

    element.clear.assert_not_called()
    assert element.send_keys.call_args_list == [call("xyz"), call("xyz")]


def test_type_text_clear_without_persisting_value(browser: Browser, fake_driver: MagicMock) -> None:
    element = _element()
    fake_driver.find_element.return_value = element
    browser.type_text(element, "abc")
    assert element.send_keys.call_args_list == [call("abc")]


# --- Navegação e esperas ----------------------------------------------------------------


def test_open_waits_for_page_and_element(browser: Browser, fake_driver: MagicMock) -> None:
    browser.open("https://portal.local", wait_for=("id", "usuario"))

    fake_driver.get.assert_called_once_with("https://portal.local")
    fake_driver.execute_script.assert_any_call("return document.readyState")
    fake_driver.find_element.assert_called_with("id", "usuario")


def test_open_page_load_timeout(browser: Browser, fake_driver: MagicMock) -> None:
    fake_driver.get.side_effect = TimeoutException("timeout")
    with pytest.raises(
        BrowserTimeoutError, match=r"^Página 'https://lento' não carregou em 60\.0s"
    ):
        browser.open("https://lento")


def test_wait_page_loaded_timeout(browser: Browser, fake_driver: MagicMock) -> None:
    fake_driver.execute_script.return_value = "loading"
    with pytest.raises(BrowserTimeoutError, match=r"^Página não carregada em 0\.3s"):
        browser.wait_page_loaded()


def test_refresh_and_back(browser: Browser, fake_driver: MagicMock) -> None:
    browser.refresh()
    browser.back()
    fake_driver.refresh.assert_called_once_with()
    fake_driver.back.assert_called_once_with()


def test_wait_url_contains(browser: Browser, fake_driver: MagicMock) -> None:
    fake_driver.current_url = "https://portal.local/painel"
    browser.wait_url_contains("painel")
    with pytest.raises(BrowserTimeoutError) as info:
        browser.wait_url_contains("relatorio", timeout=0.2)
    assert "'relatorio'" in str(info.value)
    assert "URL atual: https://portal.local/painel" in str(info.value)


def test_find_visible_requires_visibility(browser: Browser, fake_driver: MagicMock) -> None:
    fake_driver.find_element.return_value = _element(**{})
    assert browser.find(("id", "a"), visible=True) is fake_driver.find_element.return_value
    hidden = _element()
    hidden.is_displayed.return_value = False
    fake_driver.find_element.return_value = hidden
    assert browser.find(("id", "a")) is hidden
    with pytest.raises(ElementNotFoundError, match=r"^Elemento \('id', 'a'\) não encontrado"):
        browser.wait_visible(("id", "a"))


def test_find_all(browser: Browser, fake_driver: MagicMock) -> None:
    items = [_element(), _element()]
    fake_driver.find_elements.return_value = items
    assert browser.find_all(("css selector", "li"), min_count=2) == items

    with pytest.raises(ElementNotFoundError, match=r"com menos de 3 itens em 0\.3s"):
        browser.find_all(("css selector", "li"), min_count=3)

    fake_driver.find_elements.return_value = []
    assert browser.find_all(("css selector", "li"), min_count=0) == []
    with pytest.raises(ElementNotFoundError, match=r"\('css selector', 'li'\) não encontrado"):
        browser.find_all(("css selector", "li"))
    with pytest.raises(ValueError, match="min_count"):
        browser.find_all(("css selector", "li"), min_count=-1)


def test_exists(browser: Browser, fake_driver: MagicMock) -> None:
    assert browser.exists(("id", "x")) is False
    fake_driver.find_elements.return_value = [_element()]
    assert browser.exists(("id", "x")) is True

    assert browser.exists(("id", "x"), timeout=0.2) is True
    fake_driver.find_element.side_effect = NoSuchElementException("sem elemento")
    assert browser.exists(("id", "x"), timeout=0.2) is False


def test_wait_clickable(browser: Browser, fake_driver: MagicMock) -> None:
    assert browser.wait_clickable(("id", "ok")) is fake_driver.find_element.return_value
    disabled = _element()
    disabled.is_enabled.return_value = False
    fake_driver.find_element.return_value = disabled
    with pytest.raises(
        ElementNotFoundError, match=r"^Elemento \('id', 'ok'\) não clicável em 0\.3s"
    ):
        browser.wait_clickable(("id", "ok"))


def test_wait_invisible(browser: Browser, fake_driver: MagicMock) -> None:
    with pytest.raises(BrowserTimeoutError, match=r"ainda visível após 0\.3s"):
        browser.wait_invisible(("id", "carregando"))
    fake_driver.find_element.side_effect = NoSuchElementException("sumiu")
    browser.wait_invisible(("id", "carregando"))


# --- Interações -------------------------------------------------------------------------


def test_double_click_and_hover_use_action_chains(browser: Browser, fake_driver: MagicMock) -> None:
    browser.double_click(("id", "linha"))
    browser.hover(("id", "menu"))
    assert fake_driver.execute.call_count == 2


def test_select_option_by_text_value_and_index(browser: Browser, fake_driver: MagicMock) -> None:
    option = _element()
    option.is_selected.return_value = False
    option.get_attribute.return_value = "1"
    select = _element(tag_name="select")
    select.get_dom_attribute.return_value = None
    select.find_elements.return_value = [option]
    fake_driver.find_element.return_value = select

    browser.select_option(("id", "uf"), text="São Paulo")
    browser.select_option(("id", "uf"), value="SP")
    browser.select_option(("id", "uf"), index=1)

    assert option.click.call_count == 3


def test_select_option_validation_and_missing_option(
    browser: Browser, fake_driver: MagicMock
) -> None:
    select = _element(tag_name="select")
    select.get_dom_attribute.return_value = None
    select.find_elements.return_value = []
    fake_driver.find_element.return_value = select

    with pytest.raises(ValueError, match="exatamente um critério"):
        browser.select_option(("id", "uf"))
    with pytest.raises(ValueError, match="exatamente um critério"):
        browser.select_option(("id", "uf"), text="SP", value="SP")
    with pytest.raises(
        ElementNotFoundError, match=r"^Opção value='XX' não encontrada em \('id', 'uf'\)"
    ):
        browser.select_option(("id", "uf"), value="XX")
    with pytest.raises(ElementNotFoundError, match=r"^Opção index=7 não encontrada"):
        browser.select_option(("id", "uf"), index=7)


def test_get_text_and_attribute(browser: Browser, fake_driver: MagicMock) -> None:
    element = _element(text="  Total: 10  ")
    element.get_attribute.return_value = "https://portal.local/doc"
    fake_driver.find_element.return_value = element

    assert browser.get_text(("id", "total")) == "Total: 10"
    assert browser.get_attribute(("id", "link"), "href") == "https://portal.local/doc"
    element.get_attribute.assert_called_with("href")


def test_upload_file(browser: Browser, fake_driver: MagicMock, tmp_path: Path) -> None:
    with pytest.raises(FileOperationError, match="Arquivo para upload não encontrado"):
        browser.upload_file(("id", "arquivo"), tmp_path / "nao_existe.pdf")

    document = tmp_path / "nota.pdf"
    document.write_bytes(b"%PDF")
    hidden_input = _element()
    hidden_input.is_displayed.return_value = False
    fake_driver.find_element.return_value = hidden_input

    browser.upload_file(("id", "arquivo"), document)

    hidden_input.send_keys.assert_called_once_with(str(document.resolve()))


# --- Frames, janelas e alertas ----------------------------------------------------------


def test_switch_to_frame_variants(browser: Browser, fake_driver: MagicMock) -> None:
    frame_element = _element()
    fake_driver.find_element.return_value = frame_element

    browser.switch_to_frame(("css selector", "iframe#conteudo"))
    browser.switch_to_frame(1)
    browser.switch_to_frame("principal")
    browser.switch_to_default_content()

    assert fake_driver.switch_to.frame.call_args_list == [
        call(frame_element),
        call(1),
        call("principal"),
    ]
    fake_driver.switch_to.default_content.assert_called_once_with()


def test_switch_to_frame_timeout(browser: Browser, fake_driver: MagicMock) -> None:
    fake_driver.switch_to.frame.side_effect = NoSuchFrameException("sem frame")
    with pytest.raises(BrowserTimeoutError, match=r"^Frame 'menu' não disponível em 0\.3s"):
        browser.switch_to_frame("menu")


@pytest.fixture
def two_windows(fake_driver: MagicMock) -> dict[str, tuple[str, str]]:
    windows = {
        "janela-1": ("Portal", "https://portal.local/inicio"),
        "janela-2": ("Relatório", "https://portal.local/relatorio?id=1"),
    }
    fake_driver.window_handles = list(windows)

    def switch(handle: str) -> None:
        fake_driver.current_window_handle = handle
        fake_driver.title, fake_driver.current_url = windows[handle]

    fake_driver.switch_to.window.side_effect = switch
    switch("janela-1")
    return windows


def test_switch_to_window_by_each_criterion(
    browser: Browser, fake_driver: MagicMock, two_windows: dict[str, tuple[str, str]]
) -> None:
    assert browser.switch_to_window(title="Relatório") == "janela-2"
    assert fake_driver.current_window_handle == "janela-2"
    assert browser.switch_to_window(url_contains="/inicio") == "janela-1"
    assert browser.switch_to_window(index=-1) == "janela-2"
    assert browser.switch_to_window(index=0) == "janela-1"


def test_switch_to_window_waits_for_late_window(
    browser: Browser, fake_driver: MagicMock, two_windows: dict[str, tuple[str, str]]
) -> None:
    fake_driver.window_handles = ["janela-1"]

    def open_late() -> None:
        time.sleep(0.6)
        fake_driver.window_handles = ["janela-1", "janela-2"]

    worker = threading.Thread(target=open_late)
    worker.start()
    try:
        assert browser.switch_to_window(title="Relatório", timeout=3) == "janela-2"
    finally:
        worker.join()


def test_switch_to_window_not_found_restores_original(
    browser: Browser, fake_driver: MagicMock, two_windows: dict[str, tuple[str, str]]
) -> None:
    with pytest.raises(
        BrowserTimeoutError, match=r"^Janela não encontrada em 0\.3s \(title='Outra'\)"
    ):
        browser.switch_to_window(title="Outra")
    assert fake_driver.current_window_handle == "janela-1"
    with pytest.raises(BrowserTimeoutError, match=r"\(index=5\)"):
        browser.switch_to_window(index=5, timeout=0.1)


def test_switch_to_window_handles_closed_windows(browser: Browser, fake_driver: MagicMock) -> None:
    type(fake_driver).current_window_handle = PropertyMock(side_effect=NoSuchWindowException("x"))
    fake_driver.switch_to.window.side_effect = NoSuchWindowException("fechada")
    with pytest.raises(BrowserTimeoutError):
        browser.switch_to_window(title="Qualquer", timeout=0.1)


def test_switch_to_window_requires_exactly_one_criterion(browser: Browser) -> None:
    with pytest.raises(ValueError, match="exatamente um critério"):
        browser.switch_to_window()
    with pytest.raises(ValueError, match="exatamente um critério"):
        browser.switch_to_window(title="a", index=0)


def test_new_tab_and_close_current_tab(browser: Browser, fake_driver: MagicMock) -> None:
    fake_driver.current_window_handle = "aba-2"
    assert browser.new_tab("https://portal.local/novo") == "aba-2"
    fake_driver.switch_to.new_window.assert_called_once_with("tab")
    fake_driver.get.assert_called_once_with("https://portal.local/novo")

    assert browser.new_tab() == "aba-2"

    fake_driver.window_handles = ["aba-1", "aba-3"]
    browser.close_current_tab()
    fake_driver.close.assert_called_once_with()
    fake_driver.switch_to.window.assert_called_with("aba-3")

    fake_driver.window_handles = []
    fake_driver.switch_to.window.reset_mock()
    browser.close_current_tab()
    fake_driver.switch_to.window.assert_not_called()


def test_handle_alert(browser: Browser, fake_driver: MagicMock) -> None:
    alert = MagicMock(text="Confirma a exclusão?")
    type(fake_driver.switch_to).alert = PropertyMock(return_value=alert)

    assert browser.handle_alert() == "Confirma a exclusão?"
    alert.accept.assert_called_once_with()

    assert browser.handle_alert(accept=False, text="motivo") == "Confirma a exclusão?"
    alert.send_keys.assert_called_once_with("motivo")
    alert.dismiss.assert_called_once_with()


def test_handle_alert_timeout(browser: Browser, fake_driver: MagicMock) -> None:
    type(fake_driver.switch_to).alert = PropertyMock(side_effect=NoAlertPresentException("nada"))
    with pytest.raises(BrowserTimeoutError, match=r"^Nenhum alerta exibido em 0\.3s$"):
        browser.handle_alert()


# --- Utilidades -------------------------------------------------------------------------


def test_execute_script_and_javascript_error(browser: Browser, fake_driver: MagicMock) -> None:
    fake_driver.execute_script.return_value = 7
    assert browser.execute_script("return arguments[0] + 1;", 6) == 7
    fake_driver.execute_script.assert_called_with("return arguments[0] + 1;", 6)

    fake_driver.execute_script.side_effect = JavascriptException("x is not defined")
    with pytest.raises(BrowserError, match=r"^Falha ao executar script: x is not defined"):
        browser.execute_script("return x;")


def test_screenshot_default_explicit_and_cwd(
    make_browser: Callable[..., Browser],
    fake_driver: MagicMock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shots = tmp_path / "shots"
    browser = make_browser(screenshot_dir=shots)

    first = browser.screenshot()
    second = browser.screenshot()
    explicit = browser.screenshot(tmp_path / "custom" / "tela.png")

    assert PLAIN_SCREENSHOT.match(first.name)
    assert first != second and second.parent == shots
    assert explicit == tmp_path / "custom" / "tela.png"
    assert explicit.read_bytes() == fake_driver.get_screenshot_as_png.return_value

    monkeypatch.chdir(tmp_path)
    in_cwd = make_browser().screenshot()
    assert in_cwd.parent == tmp_path
    assert in_cwd.is_absolute()


def test_cookies(browser: Browser, fake_driver: MagicMock) -> None:
    fake_driver.get_cookies.return_value = [{"name": "sessao", "value": "abc"}]
    assert browser.get_cookies() == [{"name": "sessao", "value": "abc"}]
    browser.add_cookie({"name": "lang", "value": "pt-BR"})
    fake_driver.add_cookie.assert_called_once_with({"name": "lang", "value": "pt-BR"})


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (WebDriverException("sessão inválida"), BrowserError),
        (MaxRetryError(None, "/session", "conexão recusada"), BrowserError),
        (ConnectionRefusedError("recusada"), BrowserError),
        (TimeoutException("lento"), BrowserTimeoutError),
    ],
)
def test_third_party_errors_are_wrapped(
    browser: Browser, fake_driver: MagicMock, error: Exception, expected: type[Exception]
) -> None:
    fake_driver.add_cookie.side_effect = error
    with pytest.raises(expected) as info:
        browser.add_cookie({"name": "a", "value": "b"})
    assert type(info.value) is expected
    assert info.value.__cause__ is error
    assert "adicionar o cookie" in str(info.value)


# --- RF-027: downloads ------------------------------------------------------------------


def test_wait_download_without_download_dir_raises_config_error() -> None:
    with pytest.raises(ConfigError, match="download_dir"):
        Browser("chrome").wait_download("*.pdf")


def test_wait_download_returns_renamed_file(tmp_path: Path) -> None:
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    browser = Browser("chrome", BrowserOptions(download_dir=downloads))

    def download() -> None:
        time.sleep(0.2)
        partial = downloads / "relatorio.pdf.crdownload"
        partial.write_bytes(b"%PDF-1.7 parcial")
        time.sleep(1.0)
        partial.rename(downloads / "relatorio.pdf")

    worker = threading.Thread(target=download)
    worker.start()
    try:
        result = browser.wait_download("*.pdf", timeout=10)
    finally:
        worker.join()

    assert result == downloads / "relatorio.pdf"


def test_wait_download_ignores_files_from_before_the_call(tmp_path: Path) -> None:
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    old = downloads / "antigo.pdf"
    old.write_bytes(b"%PDF")
    past = time.time() - 60
    os.utime(old, (past, past))
    browser = Browser("chrome", BrowserOptions(download_dir=downloads))

    with pytest.raises(DownloadTimeoutError) as info:
        browser.wait_download("*.pdf", timeout=0.5)

    assert str(info.value) == f"Download '*.pdf' não concluído em {downloads} após 0.5s"
    assert isinstance(info.value.__cause__, FileOperationError)


def test_wait_download_invalid_pattern_is_not_a_timeout(tmp_path: Path) -> None:
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    (downloads / "a.txt").write_text("x", encoding="utf-8")
    browser = Browser("chrome", BrowserOptions(download_dir=downloads))
    with pytest.raises(FileOperationError, match="Padrão de busca inválido"):
        browser.wait_download("", timeout=5)


# --- RF-028: resolução de drivers -------------------------------------------------------


def test_resolve_driver_path_explicit(tmp_path: Path) -> None:
    driver = tmp_path / "chromedriver.exe"
    with pytest.raises(DriverInitializationError, match="Driver não encontrado"):
        resolve_driver_path("chromedriver.exe", driver)
    driver.write_bytes(b"MZ")
    assert resolve_driver_path("chromedriver.exe", driver) == driver


def test_resolve_driver_path_from_drivers_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, read_log_lines: ReadLines
) -> None:
    drivers = tmp_path / "drivers"
    drivers.mkdir()
    (drivers / "chromedriver.exe").write_bytes(b"MZ")
    monkeypatch.setenv("RPA3003_DRIVERS_DIR", str(drivers))
    reset_settings_cache()
    setup_logging(tmp_path / "logs", level="DEBUG", console=False)

    assert resolve_driver_path("chromedriver.exe", None) == drivers / "chromedriver.exe"
    assert resolve_driver_path("msedgedriver.exe", None) is None

    lines = read_log_lines(tmp_path / "logs")
    assert any(
        "[DEBUG]" in line
        and f"Driver chromedriver.exe encontrado em RPA3003_DRIVERS_DIR: {drivers}" in line
        for line in lines
    )
    assert any(
        "Driver msedgedriver.exe será resolvido pelo Selenium Manager" in line for line in lines
    )


def test_resolve_driver_path_falls_back_to_selenium_manager() -> None:
    assert resolve_driver_path("chromedriver.exe", None) is None


def test_missing_driver_path_fails_before_service(
    chromium_mocks: dict[str, MagicMock], tmp_path: Path
) -> None:
    with pytest.raises(DriverInitializationError, match="Driver não encontrado"):
        ChromeDriverBuilder().build(BrowserOptions(driver_path=tmp_path / "chromedriver.exe"))
    chromium_mocks["ChromeService"].assert_not_called()
    chromium_mocks["ChromeWebDriver"].assert_not_called()


# --- RF-029: extensibilidade ------------------------------------------------------------


def test_registered_fake_builder_is_used(fake_builder: FakeBuilder, fake_driver: MagicMock) -> None:
    browser = Browser("fake").start()
    assert browser.driver is fake_driver
    assert fake_builder.received == [browser.options]


def test_available_is_sorted_and_includes_fake(fake_builder: FakeBuilder) -> None:
    assert DriverFactory.available() == ["chrome", "edge", "edge_ie", "fake"]


def test_register_rules(fake_driver: MagicMock) -> None:
    first, second = FakeBuilder(fake_driver), FakeBuilder(fake_driver)
    DriverFactory.register("  Firefox ", first)
    assert "firefox" in DriverFactory.available()

    with pytest.raises(ConfigError, match="'firefox' já registrado"):
        DriverFactory.register("FIREFOX", second)
    DriverFactory.register("firefox", second, override=True)
    assert DriverFactory._registry["firefox"] is second

    with pytest.raises(ConfigError, match="vazio"):
        DriverFactory.register("   ", first)


def test_unregister(fake_builder: FakeBuilder) -> None:
    DriverFactory.unregister("FAKE")
    assert "fake" not in DriverFactory.available()
    DriverFactory.unregister("nao_registrado")
    assert DriverFactory.available() == ["chrome", "edge", "edge_ie"]


def test_create_wraps_builder_and_configuration_failures(fake_driver: MagicMock) -> None:
    class BrokenBuilder:
        def build(self, options: BrowserOptions) -> WebDriver:
            raise WebDriverException("geckodriver ausente")

    DriverFactory.register("quebrado", BrokenBuilder())
    with pytest.raises(DriverInitializationError, match="'quebrado': geckodriver ausente"):
        DriverFactory.create("quebrado", BrowserOptions())

    DriverFactory.register("fake", FakeBuilder(fake_driver))
    fake_driver.maximize_window.side_effect = WebDriverException("janela minimizada")
    with pytest.raises(DriverInitializationError, match="Falha ao configurar o navegador 'fake'"):
        DriverFactory.create(" FAKE ", BrowserOptions())
    fake_driver.quit.assert_called_once_with()


# --- RF-030: encerramento seguro --------------------------------------------------------


def test_quit_swallows_errors_and_kills_service_tree(
    browser: Browser,
    fake_driver: MagicMock,
    service_process: MagicMock,
    tmp_path: Path,
    read_log_lines: ReadLines,
) -> None:
    setup_logging(tmp_path, console=False)
    fake_driver.quit.side_effect = WebDriverException("sessão perdida")
    service_process.wait.side_effect = psutil.TimeoutExpired(5.0, pid=4242)
    child = MagicMock(name="chrome.exe")
    service_process.children.return_value = [child]

    browser.quit()

    assert browser.is_running is False
    psutil.Process.assert_called_once_with(fake_driver.service.process.pid)  # type: ignore[attr-defined]
    service_process.wait.assert_called_once_with(timeout=5.0)
    service_process.children.assert_called_once_with(recursive=True)
    service_process.kill.assert_called_once_with()
    child.kill.assert_called_once_with()
    psutil.wait_procs.assert_called_once()  # type: ignore[attr-defined]
    lines = read_log_lines(tmp_path)
    assert any("[WARNING]" in line and "sessão perdida" in line for line in lines)
    assert any("ainda ativo após 5s" in line for line in lines)
    assert lines[-1].endswith("Navegador encerrado")


def test_quit_twice_does_nothing_the_second_time(
    browser: Browser, fake_driver: MagicMock, service_process: MagicMock
) -> None:
    browser.quit()
    browser.quit()
    assert fake_driver.quit.call_count == 1
    service_process.kill.assert_not_called()


def test_quit_does_not_kill_finished_processes(
    browser: Browser, fake_driver: MagicMock, service_process: MagicMock
) -> None:
    service_process.wait.side_effect = psutil.NoSuchProcess(4242)
    browser.quit()
    service_process.kill.assert_not_called()


def test_quit_without_service_process(fake_driver: MagicMock, service_process: MagicMock) -> None:
    del fake_driver.service
    DriverFactory.register("fake", FakeBuilder(fake_driver))
    Browser("fake").start().quit()
    psutil.Process.assert_not_called()  # type: ignore[attr-defined]

    fake_driver.service = MagicMock()
    fake_driver.service.process.pid = 4242
    psutil.Process.side_effect = psutil.NoSuchProcess(4242)  # type: ignore[attr-defined]
    Browser("fake").start().quit()
    service_process.wait.assert_not_called()


def test_quit_tolerates_kill_errors(browser: Browser, service_process: MagicMock) -> None:
    service_process.wait.side_effect = psutil.TimeoutExpired(5.0)
    service_process.children.side_effect = psutil.AccessDenied(4242)
    service_process.kill.side_effect = psutil.NoSuchProcess(4242)
    psutil.wait_procs.side_effect = psutil.Error()  # type: ignore[attr-defined]
    browser.quit()
    assert browser.is_running is False


def test_describe_targets() -> None:
    """Locators são tuplas (inclusive namedtuples); demais alvos são `WebElement`."""
    pair = namedtuple("pair", "by value")("id", "x")
    assert browser_selenium._describe(pair) == "('id', 'x')"
    assert browser_selenium._describe(_element()) == "<WebElement>"


def test_error_text_prefers_selenium_msg() -> None:
    assert browser_selenium._error_text(WebDriverException("mensagem")) == "mensagem"
    assert browser_selenium._error_text(ValueError("")) == "ValueError"
    assert browser_selenium._error_text(OSError("disco cheio")) == "disco cheio"
