# Por dentro de bots, utils, CLI e templates

Continuação de [Por dentro do core](03-por-dentro-do-core.md) para as camadas superiores.

## `utils/`

### Carga preguiçosa

`utils/__init__.py` declara `_LAZY_MODULES` (os 10 nomes) e um `__getattr__` (PEP 562) que
importa `rpa_3003.utils.<nome>` sob demanda. `__all__` é `sorted(_LAZY_MODULES)`. Um teste em
subprocesso confere que `import rpa_3003.utils` não carrega `PIL`, `pypdf`, `reportlab` nem
`cryptography`.

### Estrutura comum dos módulos

Cada `*_utils.py` segue o mesmo molde:

```python
"""Docstring do módulo em português."""

from __future__ import annotations

# imports da biblioteca padrão e de terceiros (os pesados podem ficar dentro das funções)
from rpa_3003.core.config import StrPath
from rpa_3003.core.exceptions import XxxError
from rpa_3003.core.logger import get_logger
from rpa_3003.utils import filesystem_utils      # única dependência entre utils permitida

__all__ = [...]                                  # exatamente a API de §8.2 do PRD

log = get_logger()


def funcao_publica(path: StrPath, *, opcao: bool = False) -> Path:
    """Docstring Google em português (Args, Returns, Raises)."""
    try:
        ...
    except OSError as exc:
        raise XxxError(f"Falha ao ...: {path}") from exc
```

### `filesystem_utils`: a base

Os outros utilitários dependem dele para escrever arquivos:

- `_atomic_write(path, data, operation)`: grava num temporário no mesmo diretório e chama
  `_replace`, que faz `os.replace` com `_ATOMIC_RETRIES = 3` tentativas (intervalo de 0,2 s) em
  `PermissionError` (antivírus e indexador costumam segurar o arquivo por instantes). Em falha,
  `_discard` remove o temporário.
- `atomic_write_bytes`/`atomic_write_text` são a API pública sobre ele. Os utilitários que
  gravam (`txt`, `json`, `csv`, `images`, `pdf`, `crypt`) os usam.
- `_fail(message, exc, *paths)` monta o `FileOperationError` e, se algum caminho passar de 248
  caracteres sem `LongPathsEnabled`, acrescenta a instrução de habilitar caminhos longos.
- `_rmtree_onexc` tira o atributo somente leitura e tenta de novo (arquivos do Git e de
  instaladores costumam ser somente leitura).

### Pontos específicos

| Módulo | Detalhe interno |
|---|---|
| `txt_utils` | `detect_encoding` tenta BOM e depois a cadeia `FALLBACK_ENCODINGS`; `replace_in_file` preserva codificação e fins de linha do original |
| `json_utils` | `json_default` concentra a serialização de tipos não nativos; mensagens de JSON inválido citam linha e coluna |
| `csv_utils` | Não usa `txt_utils` (ADR-01); `detect_delimiter` usa `csv.Sniffer` restrito aos candidatos |
| `archive_utils` | Valida **todos** os membros antes de extrair qualquer um; TAR com `filter="data"` |
| `calendar_utils` | Fuso via `zoneinfo` (dependência `tzdata` no Windows); feriados via `holidays` |
| `crypt_utils` | `cryptography` importado sob demanda; DPAPI via `win32crypt`, dentro das funções |
| `email_utils` | `SmtpConfig.__post_init__` valida a combinação e registra a senha como segredo; `SmtpEmailSender` é o gerenciador de contexto da conexão |
| `images_utils` | Abre a imagem, chama `load()` e fecha o arquivo (Windows não move arquivo aberto) |
| `pdf_utils` | Leitura com `pypdf`/`pdfplumber`, criação com `reportlab`; páginas 1-based convertidas internamente; pode importar `images_utils` |

## `bots/`

`bots/__init__.py` tem `_LAZY_EXPORTS` (nome → módulo) para `Browser`, `BrowserOptions`,
`BrowserType`, `DriverFactory`, `DesktopBot` e `Match`, com o mesmo `__getattr__` de PEP 562.

### `browser_selenium.py`

```mermaid
classDiagram
    class Browser {
        +start() Browser
        +open(url)
        +find(locator) WebElement
        +click(target)
        +type_text(target, text)
        +quit()
        +driver WebDriver
    }
    class DriverFactory {
        <<registro ClassVar>>
        +register(name, builder, override)
        +unregister(name)
        +available() list
        +create(browser_type, options) WebDriver
    }
    class DriverBuilder {
        <<Protocol>>
        +build(options) WebDriver
    }
    Browser --> DriverFactory : create()
    DriverFactory --> DriverBuilder : _registry[nome]
    DriverBuilder <|.. ChromeDriverBuilder
    DriverBuilder <|.. EdgeDriverBuilder
    DriverBuilder <|.. EdgeIEModeDriverBuilder
```

- **Registro**: `DriverFactory._registry` é um `ClassVar[dict[str, DriverBuilder]]`, global no
  processo. A fixture `reset_framework_state` dos testes restaura o registro original.
- **Criação** (`DriverFactory.create`): normaliza o nome, chama `builder.build(options)`
  (exceção não-framework → `DriverInitializationError`), depois `implicitly_wait(0)`,
  `set_page_load_timeout` e janela (tamanho ou maximizada, exceto headless). Uma falha nessa
  configuração fecha o driver antes de relançar.
- **Builders**: `_apply_chromium_options` concentra as regras comuns de Chrome e Edge (headless,
  tamanho, perfil, proxy, argumentos, binário); `_prepare_download_dir` configura as
  preferências de download; `resolve_driver_path` implementa a precedência `driver_path` >
  `RPA3003_DRIVERS_DIR` > Selenium Manager (retorna `None` para deixar o Selenium Manager
  resolver); `_service_options` monta o `Service`.
- **Modo IE**: `EdgeIEModeDriverBuilder.build` cria `IeOptions` com `attach_to_edge_chrome`, o
  caminho do Edge (`find_edge_executable`) e as opções `ie_*`. Em seguida,
  `_use_ie_native_element_commands` registra o comando nativo do IEDriver
  `GET /session/$sessionId/element/$id/displayed` e troca a classe de elemento do driver por
  `_IeModeWebElement`, cujo `is_displayed` usa esse comando e cujo `get_attribute` usa
  `get_dom_attribute`. Motivo: no IE11, os *atoms* JavaScript que o Selenium 4 usa nesses
  métodos falham com `JavascriptException`, o que quebrava esperas, `click` e `type_text`. Os
  testes de unidade (com mocks) não detectam regressões aqui: depois de atualizar o Selenium ou
  mexer no builder do IE, rode `pytest --no-cov -m integration tests/integration/test_browser_real.py`.
  Falhas de inicialização no modo IE recebem `IE_MODE_CHECKLIST` na mensagem.
- **Encapsulamento de erros**: o gerenciador de contexto `_browser_errors(ação)` deixa passar
  exceções do framework, converte `TimeoutException` em `BrowserTimeoutError` e as demais de
  `_THIRD_PARTY_ERRORS` (Selenium, urllib3, `OSError`) em `BrowserError` `Falha ao <ação>: ...`.
- **Elementos**: `_resolve` aceita localizador ou `WebElement`; `_with_stale_retry` repete a ação
  até `STALE_RETRIES`; `_element_error` monta `ElementNotFoundError` e anexa o screenshot de
  `_capture_error_screenshot` (só com `screenshot_on_error` e `screenshot_dir`; falha ao
  capturar vira `WARNING`).
- **Encerramento**: `quit()` chama `driver.quit()`, espera o processo do serviço do driver
  (`_service_process`) por 5 s e, se ele continuar vivo, `_terminate_process_tree` encerra a
  árvore **desse PID** (nunca por nome de processo, para não matar navegadores de outros robôs).

### `desktop_bot.py`

- `pyautogui` e `pywinauto` são importados no `__init__` do `DesktopBot` (o import do módulo é
  leve e funciona fora do Windows). Fora do Windows, o construtor lança `DesktopError`.
- O construtor ativa DPI awareness (`shcore.SetProcessDpiAwareness(2)`, com alternativa
  `user32.SetProcessDPIAware()`) e define `PAUSE`/`FAILSAFE` do `pyautogui`; o `__exit__`
  restaura os valores anteriores.
- Toda chamada ao `pyautogui` passa por `_gui(ação, função, ...)`, que converte
  `FailSafeException` em `DesktopError` com mensagem própria e as demais exceções em
  `DesktopError` `Falha ao <ação>: ...`. A busca de imagens passa por `_locate`. Os testes
  substituem esses dois pontos.
- `screenshot` detecta captura inteiramente preta (sessão bloqueada) e lança `DesktopError`.
- `type_text` decide entre `pyautogui.write` e a área de transferência (texto não ASCII),
  restaurando o conteúdo anterior do clipboard (`_restore_clipboard`, até 3 tentativas). Com
  `sensitive=True`, a área de transferência é limpa mesmo se o conteúdo anterior não pôde ser
  lido, e uma restauração sem sucesso é registrada em `ERROR`, porque o texto continua lá.

## `cli.py`

- `build_parser()` cria o parser raiz e os subcomandos com `_subparser(subparsers, nome,
  descrição, handler, usage=...)`, que desliga a abreviação de opções (`allow_abbrev=False`),
  traduz a ajuda e faz `set_defaults(handler=..., command_parser=..., accepts_extra_args=False)`.
  `run` e `test` mudam `accepts_extra_args` para `True`.
- Opções comuns: `_add_projects_dir(parser)`, `--env` com `type=env_type` e `--provider` com
  `_choice(rótulo, opções, normalizador)`, que devolve um tipo do argparse com mensagem em
  português.
- `main(argv)`:
  1. `LoggerFactory.instance().bootstrap()` (console com o formato do framework);
  2. `_split_extra_args`: separa no primeiro `--`;
  3. `parse_args` (`SystemExit` do argparse vira código de retorno por `_exit_status`);
  4. extras num comando que não os aceita: código `2`;
  5. `handler(args)`, com o tratamento de `RPA3003Error`, `KeyboardInterrupt` e `Exception`.
- Handlers `_cmd_<nome>(args) -> int` são os únicos lugares com `print` no pacote. Mensagens de
  erro vão para `stderr`.
- `run` e `test` executam subprocessos com `sys.executable -X utf8` e `_child_environment()`
  (ambiente atual + `PYTHONIOENCODING=utf-8` + variáveis extras, como `RPA3003_ENV`).
- `deploy` configura o log do projeto (`setup_logging(root / "logs", ...)`) para a auditoria e
  sempre chama `shutdown_logging()` no fim.
- Constantes de código de saída: `_EXIT_OK`, `_EXIT_USAGE`, `_EXIT_CONFIG`, `_EXIT_INTERRUPTED`.

Os testes de `test_cli.py` chamam `main([...])` diretamente, simulam `subprocess.run`,
`getpass`, `input` e `sys.stdin.isatty`, e capturam a saída com `capsys`.

## `templates/`

### Formato de um template

```text
rpa_3003/templates/<nome>/
├── template.json          # {"name", "description", "version", "runtime_dirs": [...]}
├── main.py.tpl            # .tpl: renderizado com string.Template e gravado sem o sufixo
├── global_vars.py.tpl
├── README.md.tpl
├── tests/...
└── workflows/
    ├── __init__.py.tpl
    ├── dev/...
    └── prd/...
```

Regras validadas por `_load_manifest`: `name` igual ao nome do diretório; `runtime_dirs` com
caminhos POSIX relativos, sem `..`. Arquivos sem `.tpl` são copiados byte a byte. Os arquivos
são `.tpl` para não serem importados, analisados por linters nem empacotados como módulos com
placeholders inválidos.

Variáveis disponíveis (`build_template_variables`): `${project_name}`, `${project_title}`,
`${created_at}`, `${framework_version}` e `${author}`. Um `$` literal (por exemplo, numa
f-string ou regex) é escrito `$$`. Uma variável desconhecida faz `render_project` falhar com
`Variável de template ausente: <nome> em <arquivo>`.

### `render_project`

1. valida o nome e o destino (`ProjectAlreadyExistsError` se existir);
2. cria o staging `.<nome>.tmp-<token>` ao lado do destino;
3. percorre o template com `importlib.resources` (funciona com o pacote instalado como wheel),
   ignorando `IGNORED_NAMES` (`template.json`, `__pycache__`, `.DS_Store`);
4. renderiza os `.tpl` (UTF-8, fim de linha `\n`) e copia os demais;
5. cria os `runtime_dirs` com `.gitkeep`;
6. `os.replace(staging, destino)` com até 3 tentativas;
7. em qualquer erro, remove o staging. `OSError` vira `ConfigError` `Falha ao criar projeto:
   ...`.

### O template `example`

O conteúdo exato está no PRD, §11.3, e é contrato: os testes E2E geram o projeto, rodam
`validate`, `ruff` (só `I001` permitido nos blocos de `import global_vars` e `from main import
orchestrate`), executam em `dev` e `prd` e rodam os 8 testes do projeto. Os steps de `dev` e
`prd` são idênticos byte a byte. Ao mudar o template, atualize o §11.3 do PRD (ou registre o
ajuste no README §14) e confira a wheel (veja
[Versionamento e distribuição](08-versionamento-e-distribuicao.md)).

## `testing.py`

Fica fora do `core` por ser ferramenta de teste, mas só importa o `core`. Não importa `pytest`
(um teste confere isso): os projetos podem usar os ajudantes com qualquer executor.
`build_test_context` reaproveita `ProjectPaths.from_root` e substitui os caminhos de execução com
`dataclasses.replace`; `reset_test_state` desfaz o estado global descrito em
[Arquitetura](01-arquitetura.md#estado-global-e-processos).
