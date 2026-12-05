"""Integração do `Browser` com navegadores reais (RF-022 a RF-030, RNF-014).

Marcados `integration` (fora da execução padrão): `pytest --no-cov -m integration
tests/integration/test_browser_real.py`. Chrome e Edge rodam em headless sobre `about:blank` e
páginas HTML locais (`file://`); o Edge em modo IE também é `windows`, depende das configurações
de `IE_MODE_CHECKLIST` e abre uma janela visível. No modo IE a página local é servida por HTTP em
`127.0.0.1`, porque o IE bloqueia JavaScript (inclusive o `document.readyState` do WebDriver) em
arquivos `file://` da zona "Meu Computador". Os drivers vêm do Selenium Manager (ou de
`RPA3003_DRIVERS_DIR`).

Ao final do módulo, nenhum processo de driver iniciado pelos testes pode continuar vivo
(verificado com `psutil`), e cada teste confere que o processo do serviço do seu driver terminou.
"""

from __future__ import annotations

import functools
import shutil
import threading
import time
from collections.abc import Iterator
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil
import pytest
from selenium.webdriver.common.selenium_manager import SeleniumManager

from rpa_3003.bots.browser_selenium import Browser, BrowserOptions, BrowserType
from rpa_3003.core.config import reset_settings_cache
from rpa_3003.core.exceptions import ElementNotFoundError

pytestmark = pytest.mark.integration

DRIVER_PROCESS_NAMES = frozenset({"chromedriver.exe", "msedgedriver.exe", "iedriverserver.exe"})
CHROMIUM = [
    pytest.param(BrowserType.CHROME, id="chrome"),
    pytest.param(BrowserType.EDGE, id="edge"),
]

PAGE = """<!doctype html>
<html lang="pt-BR">
<head><meta charset="utf-8"><title>Página de teste RPA</title></head>
<body>
  <input id="usuario" type="text">
  <input id="senha" type="password">
  <select id="uf">
    <option value="RJ">Rio de Janeiro</option>
    <option value="SP">São Paulo</option>
  </select>
  <button id="entrar" onclick="entrar()">Entrar</button>
  <div id="resultado"></div>
  <button id="atrasado" onclick="atrasar()">Carregar depois</button>
  <button id="alerta" onclick="alert('Confirma a operação?')">Alerta</button>
  <button id="exportar" onclick="exportar()">Exportar CSV</button>
  <script>
    function entrar() {
      const usuario = document.getElementById('usuario').value;
      const uf = document.getElementById('uf').value;
      document.getElementById('resultado').textContent = 'Olá, ' + usuario + ' (' + uf + ')';
    }
    function atrasar() {
      setTimeout(function () {
        const novo = document.createElement('div');
        novo.id = 'novo';
        novo.textContent = 'pronto';
        document.body.appendChild(novo);
      }, 700);
    }
    function exportar() {
      const blob = new Blob(['id;valor\\n1;10\\n'], {type: 'text/csv'});
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = 'relatorio.csv';
      document.body.appendChild(link);
      link.click();
    }
  </script>
</body>
</html>
"""

IE_PAGE = """<!doctype html>
<html lang="pt-BR">
<head><meta charset="utf-8"><title>Sistema legado</title></head>
<body>
  <input id="usuario" type="text">
  <select id="uf">
    <option value="RJ">Rio de Janeiro</option>
    <option value="SP">São Paulo</option>
  </select>
  <button id="entrar" onclick="entrar()">Entrar</button>
  <div id="resultado"></div>
  <div id="oculto" style="display: none">oculto</div>
  <script>
    function entrar() {
      var usuario = document.getElementById('usuario').value;
      var uf = document.getElementById('uf').value;
      document.getElementById('resultado').innerText = usuario + '/' + uf;
    }
  </script>
</body>
</html>
"""


def _driver_pids() -> set[int]:
    pids: set[int] = set()
    for process in psutil.process_iter(["name"]):
        name = (process.info.get("name") or "").lower()
        if name in DRIVER_PROCESS_NAMES:
            pids.add(process.pid)
    return pids


def _wait_gone(pids: set[int], timeout: float = 10.0) -> set[int]:
    deadline = time.monotonic() + timeout
    alive = {pid for pid in pids if psutil.pid_exists(pid)}
    while alive and time.monotonic() < deadline:
        time.sleep(0.25)
        alive = {pid for pid in alive if psutil.pid_exists(pid)}
    return alive


@pytest.fixture(scope="module", autouse=True)
def no_orphan_drivers() -> Iterator[None]:
    """Nenhum processo de driver novo pode sobreviver à suíte de integração (DoD da Sprint 3)."""
    before = _driver_pids()
    yield
    leftover = _wait_gone(_driver_pids() - before)
    assert leftover == set(), f"Processos de driver órfãos: {sorted(leftover)}"


def _service_pid(browser: Browser) -> int:
    pid = browser.driver.service.process.pid  # type: ignore[attr-defined]
    assert isinstance(pid, int)
    return pid


@pytest.fixture
def page(tmp_path: Path) -> str:
    html = tmp_path / "pagina.html"
    html.write_text(PAGE, encoding="utf-8")
    return html.as_uri()


@pytest.mark.parametrize("browser_type", CHROMIUM)
def test_about_blank_title_and_clean_quit(browser_type: BrowserType) -> None:
    browser = Browser(browser_type, BrowserOptions(headless=True)).start()
    pid = _service_pid(browser)
    try:
        browser.open("about:blank")
        assert browser.title == ""
        assert browser.current_url == "about:blank"
    finally:
        browser.quit()
    assert browser.is_running is False
    assert _wait_gone({pid}) == set()
    browser.quit()  # idempotente


@pytest.mark.parametrize("browser_type", CHROMIUM)
def test_local_page_flow(browser_type: BrowserType, page: str, tmp_path: Path) -> None:
    downloads = tmp_path / "downloads"
    options = BrowserOptions(
        headless=True,
        window_size=(1280, 900),
        default_timeout_s=10.0,
        download_dir=downloads,
        screenshot_dir=tmp_path / "screenshots",
    )
    with Browser(browser_type, options) as browser:
        pid = _service_pid(browser)
        browser.open(page, wait_for=("id", "usuario"))
        assert browser.title == "Página de teste RPA"

        browser.type_text(("id", "usuario"), "ana")
        browser.type_text(("id", "senha"), "segredo-local", sensitive=True)
        browser.type_text(("id", "usuario"), "ana.souza")  # limpa o valor anterior
        browser.select_option(("id", "uf"), text="São Paulo")
        browser.click(("id", "entrar"))
        assert browser.get_text(("id", "resultado")) == "Olá, ana.souza (SP)"
        assert browser.get_attribute(("id", "senha"), "value") == "segredo-local"

        assert browser.exists(("id", "novo")) is False
        browser.click(("id", "atrasado"))
        assert browser.wait_visible(("id", "novo")).text == "pronto"
        assert len(browser.find_all(("css selector", "button"), min_count=4)) == 4

        assert browser.execute_script("return 20 + 22;") == 42
        shot = browser.screenshot()
        assert shot.parent == tmp_path / "screenshots"
        assert shot.read_bytes().startswith(b"\x89PNG")

        browser.click(("id", "alerta"))
        assert browser.handle_alert() == "Confirma a operação?"

        browser.click(("id", "exportar"))
        downloaded = browser.wait_download("*.csv", timeout=30)
        assert downloaded == downloads / "relatorio.csv"
        assert downloaded.read_text(encoding="utf-8") == "id;valor\n1;10\n"

        original = browser.driver.current_window_handle
        browser.new_tab("about:blank")
        assert browser.switch_to_window(title="Página de teste RPA") == original
        browser.switch_to_window(index=-1)
        browser.close_current_tab()
        assert browser.driver.current_window_handle == original
    assert browser.is_running is False
    assert _wait_gone({pid}) == set()


@pytest.mark.parametrize("browser_type", CHROMIUM)
def test_missing_element_saves_screenshot(
    browser_type: BrowserType, page: str, tmp_path: Path
) -> None:
    shots = tmp_path / "screenshots"
    options = BrowserOptions(headless=True, screenshot_dir=shots)
    with Browser(browser_type, options) as browser:
        browser.open(page)
        with pytest.raises(ElementNotFoundError) as info:
            browser.find(("id", "nao_existe"), timeout=1)
    [screenshot] = list(shots.glob("*_erro.png"))
    assert f"| screenshot: {screenshot}" in str(info.value)


def test_offline_with_drivers_dir_starts_chrome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RNF-014: com `SE_OFFLINE=true` e `RPA3003_DRIVERS_DIR`, o Chrome inicia sem internet.

    O driver e o binário do navegador são obtidos antes (com rede) do cache do Selenium Manager,
    simulando uma máquina com os drivers provisionados pela equipe de infraestrutura.
    """
    paths = SeleniumManager().binary_paths(["--browser", "chrome"])
    drivers = tmp_path / "drivers"
    drivers.mkdir()
    shutil.copy2(paths["driver_path"], drivers / "chromedriver.exe")
    monkeypatch.setenv("SE_OFFLINE", "true")
    monkeypatch.setenv("RPA3003_DRIVERS_DIR", str(drivers))
    reset_settings_cache()

    options = BrowserOptions(headless=True, binary_path=Path(paths["browser_path"]))
    with Browser(BrowserType.CHROME, options) as browser:
        assert Path(browser.driver.service.path) == drivers / "chromedriver.exe"  # type: ignore[attr-defined]
        browser.open("about:blank")
        assert browser.current_url == "about:blank"


@pytest.fixture
def local_http_page(tmp_path: Path) -> Iterator[str]:
    """Serve `legado.html` em `http://127.0.0.1:<porta>/` durante o teste."""
    (tmp_path / "legado.html").write_text(IE_PAGE, encoding="utf-8")
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(tmp_path))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/legado.html"
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)


@pytest.mark.windows
def test_edge_ie_mode_opens_local_page(local_http_page: str) -> None:
    options = BrowserOptions(ie_initial_url=local_http_page, default_timeout_s=30.0)
    with Browser(BrowserType.EDGE_IE, options) as browser:
        pid = _service_pid(browser)
        browser.open(local_http_page, wait_for=("id", "usuario"))
        assert browser.title == "Sistema legado"
        browser.type_text(("id", "usuario"), "ana")
        browser.type_text(("id", "usuario"), "ana.souza")  # limpa o valor anterior
        assert browser.get_attribute(("id", "usuario"), "value") == "ana.souza"
        browser.select_option(("id", "uf"), text="São Paulo")
        browser.click(("id", "entrar"))
        assert browser.get_text(("id", "resultado")) == "ana.souza/SP"
        assert browser.exists(("id", "oculto")) is True
        browser.wait_invisible(("id", "oculto"), timeout=2)
        assert browser.find(("id", "usuario")).is_displayed() is True
    assert _wait_gone({pid}) == set()
