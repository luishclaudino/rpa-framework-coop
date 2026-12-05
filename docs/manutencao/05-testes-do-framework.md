# Testes do framework

A estratégia normativa está no PRD, §12. Este documento explica como a suíte está organizada e
como escrever testes novos.

## Níveis

| Nível | Pasta | Marcador | Roda no `pytest` padrão? | Ambiente |
|---|---|---|---|---|
| Unidade | `tests/unit/` | — | Sim | Windows e Linux; Selenium, `pyautogui`, `pywinauto`, `win32*` e SMTP simulados |
| End-to-end | `tests/e2e/` | — | Sim | CLI, `main.py` e pytest do projeto gerado em subprocessos (~15 s) |
| Performance | `tests/performance/` | `performance`, `windows` | Sim (só em Windows) | Tempos da RNF-003 |
| Integração | `tests/integration/` | `integration` | Não: `pytest --no-cov -m integration` | Chrome/Edge/modo IE reais, Credential Manager, empacotamento |
| GUI | `tests/integration/test_desktop_notepad.py` | `gui` | Não: `pytest --no-cov -m gui` | Sessão de desktop interativa e ociosa |

Regras da suíte de unidade:

- Nenhum acesso a rede, tela, navegador ou credenciais reais.
- Cada teste termina em menos de 5 s (há `timeout = 120` global no `pyproject.toml`).
- Arquivos binários (PDF, imagens, ZIP, TAR maliciosos) são **gerados em fixtures**, nunca
  versionados.
- Testes marcados `windows` são ignorados fora do Windows pelo hook
  `pytest_collection_modifyitems` do `tests/conftest.py`.
- `--strict-markers`: marcador novo precisa ser declarado no `pyproject.toml`.

## Estrutura

```text
tests/
├── conftest.py
├── unit/
│   ├── core/        test_exceptions, test_config, test_logger, test_credentials, test_workflow, test_deploy
│   ├── utils/       test_<cada util>.py + test_utils_init.py
│   ├── bots/        test_browser_selenium, test_desktop_bot + test_bots_init.py
│   ├── templates/   test_scaffold.py
│   ├── test_cli.py
│   └── test_testing.py
├── integration/     test_browser_real, test_credentials_windows, test_desktop_notepad, test_packaging
├── e2e/             test_create_and_run.py
└── performance/     test_startup_times.py
```

A estrutura é a de §12.3. `test_utils_init.py`, `test_bots_init.py` e `test_packaging.py` foram
acrescentados e estão justificados no README, §14.

## Fixtures (`tests/conftest.py`)

| Fixture | Uso |
|---|---|
| `reset_framework_state` (autouse) | Antes e depois de cada teste: `LoggerFactory.reset()`, `reset_settings_cache()`, `set_default_provider(None)`, `clear_secrets()`, restauração do registro da `DriverFactory` e remoção de `workflows*`/`global_vars` de `sys.modules` |
| `isolate_process_state` (autouse) | Remove variáveis `RPA3003_*` herdadas da máquina e restaura `sys.path` |
| `tmp_project` | Projeto gerado pelo template real: `render_project("demo_proj", projects_dir=tmp_path)` |
| `make_project(name="demo_proj", *, projects_dir=None, files=None)` | Projeto mínimo montado à mão (sem scaffold), com os steps `prepara_ambiente`, `processa_dados` e `finaliza_processo`; `files` sobrescreve ou remove (`None`) arquivos |
| `templates_dir` | Diretório vazio servido como `importlib.resources.files("rpa_3003.templates")` |
| `make_template(name="example", *, files=None, manifest=None, ...)` | Template de teste em `templates_dir` (gera um projeto válido por padrão) |
| `memory_credentials` | `MemoryCredentialProvider` registrado como padrão |
| `fake_driver` | `MagicMock(spec=WebDriver)` com PID fictício (`FAKE_DRIVER_PID`), `find_element` devolvendo um elemento visível e habilitado, `execute_script` devolvendo `"complete"` e uma janela |
| `read_log_lines` | Função que chama `shutdown_logging()` e devolve as linhas dos `.log` de um diretório |
| `sample_pdf` | PDF de 5 páginas (`reportlab`), cada uma com `Página <n>` |
| `load_orchestrate` | Função que importa o `main.py` de um projeto com nome de módulo único e devolve `orchestrate` |

## Padrões usados nos testes

### Logs

Sempre leia o arquivo de log depois de `shutdown_logging()` (o sink usa fila assíncrona). Valide
o formato com a regex de §10.2:

```python
LOG_LINE_REGEX = re.compile(
    r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] \[(TRACE|DEBUG|INFO|SUCCESS|WARNING|ERROR|CRITICAL)\] "
    r"\[[^\[\]]+\.py\] \[\d+\] \[[^\[\]\r\n]+\] .*$"
)


def test_log_format_and_user(tmp_path: Path) -> None:
    setup_logging(tmp_path, user="robo01", file_prefix="demo", console=False)
    get_logger().info("linha 1\nlinha 2")
    shutdown_logging()
    [log_file] = list(tmp_path.glob("demo_*.log"))
    assert all(LOG_LINE_REGEX.match(line) for line in log_file.read_text("utf-8").splitlines())
```

### Workflow

Monte o projeto com `make_project`, sobrescrevendo steps e `main.py` por `files`, e execute com
`run_project(root, load_orchestrate(root), ["--env", "dev"])` ou com `load_steps` +
`WorkflowRunner`. Steps falsos registram a ordem das chamadas e os argumentos recebidos em
arquivos ou em `context.shared`.

### Selenium

Use `fake_driver` e um builder falso registrado no `DriverFactory` (o registro é restaurado
automaticamente), ou passe o driver para o `Browser` por `monkeypatch`. Para testar a construção
de `ChromeOptions`/`EdgeOptions`/`IeOptions` sem iniciar driver, simule o construtor do
`webdriver` e inspecione as opções recebidas.

### Desktop

Substitua `DesktopBot._gui`/`_locate` (ou o módulo `pyautogui` carregado no `__init__`) por
mocks. Nada de mouse ou teclado reais fora dos testes `gui`.

### Windows e `win32cred`

Simule `win32cred`/`pywintypes` no `sys.modules` para cobrir sucesso, erro `1168`, outros erros
e blobs UTF-16/UTF-8 em qualquer sistema. Testes que precisam do Windows real levam
`@pytest.mark.windows`.

### Datas

Use `freezegun` em `calendar_utils` e em `generate_run_id`.

### Imports preguiçosos

Os testes de `sys.modules` rodam em **subprocesso** (`python -c "import rpa_3003; ..."`): no
processo do pytest, os módulos pesados já foram importados por outros testes.

## Casos obrigatórios por arquivo (§12.6)

| Arquivo | Deve cobrir |
|---|---|
| `test_exceptions.py` | `exit_code` de cada classe; `__str__` com e sem contexto |
| `test_config.py` | RF-002 a RF-005, `find_step_names`, filtro `env`, variáveis `RPA3003_*` via `monkeypatch` |
| `test_logger.py` | RF-012 a RF-017, regex de §10.2, sem handlers duplicados, fila esvaziada por `shutdown_logging` |
| `test_credentials.py` | RF-018 a RF-020 com `win32cred` simulado; `str`/`repr` mascarados |
| `test_deploy.py` | RF-055: todas as `ChangeAction`, ignorados, `__init__.py` preservado, backup e `deploy.json`, poda, lock, `dev` alterado após o plano, rollback com `os.rename` falhando |
| `test_testing.py` | RF-057: redirecionamento, nenhuma escrita nas pastas reais, `load_step` dev/prd, `env_from_environment`, `use_memory_credentials`, `run_test_workflow` sem lock, `reset_test_state`, `pytest` não importado |
| `test_workflow.py` | RF-006 a RF-011, tabela de §9.4, ordem/argumentos/retornos dos steps, `on_error` presente/ausente/falhando, `failed_step` por cadeia, `parse_run_args` com `--` |
| `test_<util>.py` | Um teste por critério de aceitação do RF do util e o encapsulamento de exceções |
| `test_browser_selenium.py` | RF-022 a RF-030 com `fake_driver` e builders falsos |
| `test_desktop_bot.py` | RF-031 a RF-033 com `pyautogui`, `pyperclip` e `pywinauto` simulados |
| `test_scaffold.py` | RF-051, RF-052, criação transacional, template adicional via `make_template` |
| `test_cli.py` | RF-044 a RF-050, RF-056, RF-059, com `subprocess.run`, `getpass` e `input` simulados |
| `test_create_and_run.py` | RF-001, RF-053, `create → alterar dev → deploy --yes → run --env prd`, `rpa3003 test` com 8 testes em `dev` e `prd`, OBJ-03/04/05 |
| `test_startup_times.py` | RNF-003 |

## Cobertura

| Escopo | Mínimo |
|---|---|
| `rpa_3003` (global) | 85% (falha o `pytest`) |
| `rpa_3003/core` | 90% |
| `rpa_3003/utils` | 85% |
| `cli.py` + `templates` + `testing.py` | 85% |
| `rpa_3003/bots` | 70% |

Linhas e ramos (`branch = true`); `rpa_3003/templates/example/*` fica fora. Os comandos por pacote
estão em [Ambiente de desenvolvimento](02-ambiente-de-desenvolvimento.md#gates-de-qualidade).

## E2E

`tests/e2e/test_create_and_run.py` usa o CLI de verdade (`python -m rpa_3003`) em subprocessos
sobre `tmp_path`:

- cria o projeto, valida, roda `ruff` sobre ele (`python -m ruff --config pyproject.toml`; só
  `I001` aceito nos blocos de `import global_vars`/`from main import orchestrate`);
- executa em `dev` e `prd` e confere 100% das linhas de log com a regex (linhas de traceback só
  logo depois de um `ERROR`/`CRITICAL`);
- altera `dev`, faz `deploy --yes` e executa em `prd`;
- roda `rpa3003 test` em `dev` e `prd` (8 testes);
- confere que a senha de uma credencial `memory` (via `RPA3003_CREDENTIAL_PROVIDER`) não aparece
  no log.

Os nomes de projeto dos testes são curtos (`demo_proj`, `e2e_proj`): o `ruff` do projeto gerado
só passa nos limites de linha de §11.4.4 com nomes curtos.

## Performance

`tests/performance/test_startup_times.py` (só Windows):

| Medida | Limite |
|---|---|
| `import rpa_3003` em subprocesso, sem módulos pesados | ≤ 1 s |
| `rpa3003 create` | ≤ 5 s |
| Custo de uma chamada de log com `enqueue=True` | ≤ 1 ms |
| Inicialização do runner até o primeiro step | ≤ 2 s |

## Integração e GUI

Rode numa máquina Windows de referência, antes de uma versão:

| Arquivo | O que faz | Cuidados |
|---|---|---|
| `test_browser_real.py` | Chrome e Edge em páginas `file://` locais; Edge em modo IE numa página servida por HTTP local (o IE11 bloqueia JavaScript em `file://`) | Abre janelas reais; confere que não sobram processos de driver |
| `test_credentials_windows.py` | Credential Manager real via `cmdkey` | Cria e remove credenciais temporárias na conta atual; se `rpa3003/demo/dev/portal` já existir, o teste é ignorado e a credencial não é tocada |
| `test_packaging.py` | `python -m build` de uma cópia da árvore, inspeção da wheel (19 arquivos do template, sem bytecode, entry point, `Requires-Python`), instalação num venv limpo e `rpa3003 --version`/`templates` | Precisa de acesso ao índice de pacotes (build isolado) |
| `test_desktop_notepad.py` (`gui`) | `DesktopBot` com o Bloco de Notas | Feche o Bloco de Notas e não use o computador durante o teste: o Windows 11 reabre abas anteriores, e o teste envia teclas reais à janela que criou |

## Escrevendo um teste novo

1. Coloque-o no arquivo do módulo testado (estrutura de §12.3). Arquivo novo fora dela exige
   justificativa no README, §14.
2. Nomeie `test_<comportamento>` em inglês, como o resto da suíte (as mensagens verificadas
   continuam em português).
3. Use as fixtures existentes antes de criar outras; estado global é restaurado pelas
   autouse.
4. Teste mensagens literais do PRD com igualdade exata (elas são contrato).
5. Rode `pytest --no-cov <arquivo>` e, no fim, o gate completo.
