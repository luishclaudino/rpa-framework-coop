# Navegadores

`rpa_3003.bots.browser_selenium.Browser` é uma fachada única sobre o Selenium 4 para Google
Chrome, Microsoft Edge e Edge em modo IE. Todas as ações usam espera explícita, tentam de novo em
elementos obsoletos, encapsulam erros do Selenium em exceções do framework e podem salvar um
screenshot de evidência.

## Uso básico

```python
from rpa_3003.bots.browser_selenium import Browser, BrowserOptions, BrowserType

options = BrowserOptions(
    headless=True,
    download_dir=context.paths.temp,
    screenshot_dir=context.paths.logs / "screenshots",
)
browser = Browser(BrowserType.EDGE, options).start()
try:
    browser.open("https://portal.exemplo.com.br", wait_for=("id", "usuario"))
    browser.type_text(("id", "usuario"), cred.username)
    browser.type_text(("id", "senha"), cred.password, sensitive=True)
    browser.click(("id", "btnEntrar"))
    extrato = browser.wait_download("*.csv", timeout=120)
finally:
    browser.quit()
```

Ou como gerenciador de contexto (inicia no `with` e encerra na saída, sem suprimir exceções):

```python
with Browser(BrowserType.CHROME, options) as browser:
    browser.open(url)
```

Num robô com vários steps, o padrão do template é iniciar no primeiro step, guardar em
`context.shared["browser"]` e chamar `quit()` no último step e no `on_error.py` (ou num
`finally` do `orchestrate`). `quit()` é idempotente.

## Tipos de navegador

| `BrowserType` | Valor | Driver | Observações |
|---|---|---|---|
| `CHROME` | `"chrome"` | `chromedriver.exe` | Padrão de `Browser()` |
| `EDGE` | `"edge"` | `msedgedriver.exe` | Edge Chromium |
| `EDGE_IE` | `"edge_ie"` | `IEDriverServer.exe` | Edge em modo Internet Explorer; não aceita `headless` |

O tipo também pode ser passado como texto (`Browser("edge")`), o que permite tipos registrados
por extensão (`Browser("firefox")`; veja
[Receitas de extensão](../manutencao/06-receitas-de-extensao.md#novo-navegador)). Um nome não
registrado lança `BrowserNotSupportedError`.

## `BrowserOptions`

| Campo | Padrão | Descrição |
|---|---|---|
| `headless` | `False` | Sem janela (`--headless=new`). Não suportado no modo IE (`ConfigError`) |
| `window_size` | `None` | `(largura, altura)`; `None` maximiza a janela |
| `page_load_timeout_s` | `60.0` | Tempo máximo de carregamento de página |
| `default_timeout_s` | `30.0` | Tempo padrão de todas as esperas explícitas |
| `download_dir` | `None` | Pasta de downloads (Chrome/Edge) e pasta monitorada por `wait_download` |
| `driver_path` | `None` | Executável do driver; precede `RPA3003_DRIVERS_DIR` |
| `binary_path` | `None` | Binário do Chrome/Edge; no modo IE, o `msedge.exe` |
| `user_data_dir` | `None` | Pasta de perfil do Chrome/Edge (sessões, certificados instalados) |
| `profile_directory` | `None` | Perfil dentro de `user_data_dir` (ex.: `"Default"`) |
| `arguments` | `[]` | Argumentos extras do navegador |
| `preferences` | `{}` | Preferências do Chrome/Edge (sobrescrevem as de download) |
| `accept_insecure_certs` | `False` | Aceita certificados TLS inválidos. Deixe desligado, salvo em homologação com certificado interno |
| `proxy` | `None` | Proxy `"host:porta"` do Chrome/Edge |
| `screenshot_dir` | `None` | Pasta dos screenshots de `screenshot()` e das evidências de erro |
| `screenshot_on_error` | `True` | Salva screenshot quando uma busca de elemento falha (**só se `screenshot_dir` estiver definido**) |
| `driver_log_path` | `None` | Arquivo de log do serviço do driver (útil para depurar a inicialização) |
| `ie_initial_url` | `None` | URL inicial do modo IE |
| `ie_ignore_zoom_level` | `False` | Ignora zoom diferente de 100% no modo IE |
| `ie_ignore_protected_mode` | `False` | Ignora Modo Protegido divergente entre zonas |
| `ie_require_window_focus` | `False` | Exige foco da janela (eventos nativos) no modo IE |
| `ie_ensure_clean_session` | `True` | Limpa cache e cookies ao iniciar o modo IE |
| `ie_attach_timeout_ms` | `30000` | Tempo para o IEDriver se anexar ao Edge |
| `ie_file_upload_dialog_timeout_ms` | `3000` | Espera da janela de upload no modo IE |

Chrome e Edge sempre recebem `--disable-notifications` e `--no-first-run`. Depois de criado, o
driver fica com espera implícita `0` (todas as esperas são explícitas) e com o
`page_load_timeout_s` configurado.

## Localizadores

Localizadores são tuplas `(estratégia, valor)`, com as estratégias do Selenium:

```python
("id", "usuario")
("name", "cpf")
("css selector", "table#extrato tr.linha")
("xpath", "//button[normalize-space()='Exportar']")
("link text", "Sair")
("tag name", "iframe")
```

Os métodos de ação aceitam um localizador ou um `WebElement` já encontrado.

## Referência dos métodos

### Ciclo de vida e estado

| Método / propriedade | Descrição |
|---|---|
| `start() -> Browser` | Cria o driver (uma vez); log `Navegador iniciado: <tipo> (headless=<bool>)` |
| `quit()` | Encerra o navegador. Idempotente; erros viram `WARNING`. Se o processo do driver continuar vivo após 5 s, a árvore desse PID é encerrada (nunca por nome de processo) |
| `driver` | O `WebDriver` nativo do Selenium (válvula de escape). Antes de `start()`: `BrowserError` |
| `is_running` | Há driver ativo? |
| `browser_type`, `options` | Tipo normalizado e opções |
| `current_url`, `title` | URL e título da aba atual |

### Navegação e esperas

| Método | Descrição |
|---|---|
| `open(url, *, wait_for=None, timeout=None)` | Abre a URL, espera `document.readyState == "complete"` e, se informado, o elemento `wait_for` visível |
| `refresh()`, `back()` | Recarrega / volta, aguardando o carregamento |
| `wait_page_loaded(timeout=None)` | Espera a página carregar; timeout: `BrowserTimeoutError` |
| `wait_url_contains(fragment, timeout=None)` | Espera a URL conter o texto |
| `find(locator, *, timeout=None, visible=False) -> WebElement` | Espera o elemento existir (ou ficar visível). Timeout: `ElementNotFoundError` `Elemento <locator> não encontrado em <t>s` (+ `\| screenshot: <caminho>`) |
| `find_all(locator, *, timeout=None, min_count=1)` | Espera ao menos `min_count` elementos; `min_count=0` devolve a lista atual sem esperar |
| `exists(locator, *, timeout=0.0) -> bool` | Verifica sem lançar erro nem salvar screenshot |
| `wait_visible(locator, timeout=None)` | Espera visível e devolve o elemento |
| `wait_clickable(locator, timeout=None)` | Espera visível e habilitado |
| `wait_invisible(locator, timeout=None)` | Espera sumir (ex.: um "carregando..."); timeout: `BrowserTimeoutError` |

`timeout=None` usa `options.default_timeout_s`.

### Interação

| Método | Descrição |
|---|---|
| `click(target, *, timeout=None, js_fallback=True)` | Espera clicável e clica. Se o clique for interceptado por outro elemento, tenta `element.click()` via JavaScript (desligue com `js_fallback=False`) |
| `double_click(target)`, `hover(target)` | Clique duplo / mouse sobre o elemento |
| `type_text(target, text, *, clear=True, press_enter=False, sensitive=False, timeout=None)` | Limpa o campo (e usa Ctrl+A/Delete se o valor persistir), digita e opcionalmente tecla Enter. Com `sensitive=True`, o texto vira `****` no log e é registrado como segredo |
| `select_option(target, *, text=None, value=None, index=None)` | Seleciona num `<select>`; exatamente um critério (senão `ValueError`) |
| `get_text(target)` | Texto visível, sem espaços nas pontas |
| `get_attribute(target, name)` | Atributo ou propriedade (`None` se não existir) |
| `upload_file(target, file_path)` | Envia o caminho absoluto para um `<input type="file">`; arquivo inexistente: `FileOperationError` |
| `execute_script(script, *args)` | Executa JavaScript na página |

### Frames, janelas, abas e alertas

| Método | Descrição |
|---|---|
| `switch_to_frame(frame, *, timeout=None)` | Entra num frame por localizador, índice ou nome |
| `switch_to_default_content()` | Volta ao documento principal |
| `switch_to_window(*, title=None, url_contains=None, index=None, timeout=None) -> str` | Exatamente um critério. Aguarda a janela aparecer (polling de 0,5 s; útil no modo IE, em que janelas novas demoram) e devolve o handle. Não encontrada: `BrowserTimeoutError` |
| `new_tab(url=None) -> str` | Abre e ativa uma aba nova |
| `close_current_tab()` | Fecha a aba atual e ativa a última restante |
| `handle_alert(*, accept=True, text=None, timeout=None) -> str` | Espera um `alert`/`confirm`/`prompt`, digita `text` (prompt), aceita ou rejeita e devolve o texto |

### Evidências, downloads e cookies

| Método | Descrição |
|---|---|
| `screenshot(path=None) -> Path` | Salva PNG. Sem `path`: `<screenshot_dir ou diretório atual>/<AAAAMMDD-HHMMSS>.png` |
| `wait_download(pattern="*", *, timeout=120.0) -> Path` | Espera um arquivo novo em `download_dir` (veja abaixo); timeout: `DownloadTimeoutError` |
| `get_cookies()`, `add_cookie(cookie)` | Cookies do domínio atual |

## Downloads

`wait_download(pattern)` delega a `filesystem_utils.wait_for_file` e só aceita um arquivo que:

- casa com `pattern` e está em `options.download_dir`;
- foi modificado **depois do início da chamada** (arquivos antigos da pasta são ignorados);
- não termina em `.crdownload`, `.tmp`, `.partial` ou `.part`;
- manteve o mesmo tamanho por 1 s e não está bloqueado por outro processo.

Boas práticas: aponte `download_dir` para `context.paths.temp` (limpo no início de cada execução
pelo template), chame `wait_download` logo depois da ação que dispara o download e mova o arquivo
para `data/input` ou `data/output` com `filesystem_utils.move_file`.

No modo IE, o IEDriver não controla a janela de download do navegador. `wait_download` só
detecta o arquivo se o download for concluído por outro meio (por exemplo, `DesktopBot`
confirmando a barra de download).

## Erros e evidências

| Exceção | Quando |
|---|---|
| `ElementNotFoundError` | Elemento ausente, invisível ou não clicável no tempo limite |
| `BrowserTimeoutError` | Página que não carrega, URL ou janela que não aparece, elemento que não some, alerta ausente |
| `DownloadTimeoutError` | Download não concluído no tempo limite |
| `DriverInitializationError` | Driver ou navegador não inicia (no modo IE, com o checklist na mensagem) |
| `BrowserNotSupportedError` | Tipo de navegador não registrado |
| `BrowserError` | Demais falhas do driver (clique interceptado sem `js_fallback`, navegador não iniciado...) |

Todas derivam de `BrowserError`, que é um `RPASystemError`: código de saída `1` e retentáveis por
`@retry`. Ações sobre elementos obsoletos (`StaleElementReferenceException`) são tentadas até 3
vezes, buscando o elemento de novo, antes de virar erro.

Com `screenshot_dir` definido e `screenshot_on_error=True` (padrão), uma falha de busca de
elemento salva `logs/screenshots/<AAAAMMDD-HHMMSS>_erro.png` e cita o caminho na mensagem. Sem
`screenshot_dir`, nenhuma evidência é salva.

## Drivers

O executável do driver é resolvido nesta ordem:

1. `BrowserOptions.driver_path`: precisa existir, senão `DriverInitializationError` `Driver não
   encontrado em BrowserOptions.driver_path: '<caminho>'`;
2. `RPA3003_DRIVERS_DIR\<driver>.exe` (`chromedriver.exe`, `msedgedriver.exe` ou
   `IEDriverServer.exe`), se o arquivo existir;
3. Selenium Manager, que detecta a versão do navegador e baixa o driver compatível para
   `~\.cache\selenium`.

Em rede corporativa sem acesso à internet (ou com proxy que bloqueia o Selenium Manager):

1. Baixe os drivers compatíveis com as versões instaladas dos navegadores e coloque-os numa pasta
   liberada pela equipe de segurança (antivírus costumam pôr em quarentena drivers baixados em
   pastas temporárias).
2. Defina `RPA3003_DRIVERS_DIR` com essa pasta e `SE_OFFLINE=true` (impede o Selenium Manager de
   tentar a rede).
3. Com `SE_OFFLINE=true`, o Selenium Manager também não localiza o binário do navegador: se o
   Chrome não estiver no local padrão, informe `binary_path`.

Quando o navegador se atualiza sozinho e o driver fixo fica incompatível, a inicialização falha
com `DriverInitializationError`. Atualize o driver da pasta (ou deixe o Selenium Manager
resolvê-lo).

## Modo IE (Edge em modo Internet Explorer)

Para sistemas legados que só funcionam no IE:

```python
options = BrowserOptions(
    ie_initial_url="https://sistema-legado.intranet/login.asp",
    screenshot_dir=context.paths.logs / "screenshots",
)
browser = Browser(BrowserType.EDGE_IE, options).start()
```

- Use o **IEDriverServer 32 bits**: o de 64 bits costuma digitar muito devagar.
- O `msedge.exe` é procurado em `binary_path` e nos caminhos padrão de instalação do Edge.
- Se o IEDriver não conseguir iniciar o Edge, a mensagem do `DriverInitializationError` termina
  com este checklist:

> Verifique: (1) IEDriverServer.exe 32 bits compatível com o Selenium; (2) zoom do navegador em
> 100%; (3) Modo Protegido igual (ativado ou desativado) em todas as zonas de segurança das Opções
> da Internet; (4) Microsoft Edge instalado; (5) em Windows Server, Configuração de Segurança
> Aprimorada do IE desativada; (6) chave de registro FEATURE_BFCACHE (iexplore.exe=0) configurada.

- `ie_ignore_zoom_level` e `ie_ignore_protected_mode` existem para casos sem alternativa, mas
  ficam desligadas por padrão porque deixam o driver instável. Prefira corrigir a configuração
  da máquina.
- O motor do IE11 bloqueia JavaScript em páginas `file://` locais (zona "Meu Computador"). Para
  testar com uma página local, sirva-a por HTTP.
- As esperas (`wait_visible`, `wait_clickable`, `click`, `type_text`), o `select_option` e o uso
  direto de `browser.driver` funcionam no modo IE: o framework substitui internamente as
  verificações de visibilidade e de atributo do Selenium, que falham no IE11, por comandos
  nativos do IEDriver.

## Quando a fachada não basta

`browser.driver` é o `WebDriver` do Selenium. Use-o para recursos que a fachada não cobre
(`ActionChains` complexas, CDP, impressão em PDF). Nesse caso, você assume as esperas e o
tratamento de erros: encapsule as exceções do Selenium em `BrowserError` para manter a
classificação correta.

```python
from selenium.common.exceptions import WebDriverException
from rpa_3003.core.exceptions import BrowserError

try:
    pdf_base64 = browser.driver.print_page()
except WebDriverException as exc:
    raise BrowserError("Falha ao imprimir a página em PDF") from exc
```
