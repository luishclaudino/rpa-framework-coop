# rpa_3003 — Framework RPA

## 1. Visão geral

`rpa_3003` é um framework interno em Python 3.12+ que padroniza como automações RPA são
construídas, executadas e operadas em estações e servidores Windows. Ele oferece:

- **Estrutura de projeto única**, gerada pelo CLI (`rpa3003 create`) a partir de um template
  (`projects/<nome>/` com `main.py`, `global_vars.py`, `workflows/dev`, `workflows/prd`,
  `tests/`, `logs/` e `data/`).
- **Workflow de steps de nome livre**, chamados na ordem do processo pela função
  `orchestrate(context, steps)` do `main.py`, com tratador de erro opcional (`on_error.py`) e
  códigos de saída padronizados.
- **Ambientes `dev` e `prd` isolados**, com promoção planejada, atômica e reversível de código por
  `rpa3003 deploy`.
- **Logging centralizado** (loguru) em formato fixo, com rotação diária, retenção de 180 dias e
  mascaramento de segredos.
- **Navegadores**: Chrome, Edge e Edge em modo IE atrás de uma única classe `Browser`
  (Selenium 4).
- **Automação desktop** por reconhecimento de imagem, teclado, mouse e janelas (`DesktopBot`).
- **Utilitários** para arquivos, TXT, JSON, CSV, ZIP/TAR, datas e dias úteis, criptografia,
  e-mail SMTP, imagens e PDF.
- **Credenciais** lidas sob demanda do Gerenciador de Credenciais do Windows.
- **Testes por projeto** (`rpa3003 test`) isolados de pastas, credenciais e sistemas reais.

Este README é o resumo exigido pelo PRD. A documentação completa, com tutorial, referência e o
guia de manutenção do framework, está em [`docs/`](docs/README.md).

## 2. Requisitos

- Windows 10 22H2, Windows 11 23H2+ ou Windows Server 2019/2022 (x64).
- Python 3.12 ou superior (`pip install` falha em versões anteriores por `python_requires`).
- Navegadores, conforme o uso: Google Chrome e/ou Microsoft Edge. O modo IE usa o Edge com o
  IEDriverServer (prefira a versão 32 bits).
- Para automação desktop: sessão do Windows ativa e desbloqueada (§11).
- Rede: o Selenium Manager baixa os drivers sob demanda. Sem internet, deixe os drivers em
  `RPA3003_DRIVERS_DIR` (§10).

## 3. Instalação

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
# Somente se o pywin32 não registrar suas DLLs automaticamente:
python .venv\Scripts\pywin32_postinstall.py -install
```

Extras disponíveis:

| Extra | Conteúdo | Uso |
|---|---|---|
| `dev` | pytest, cobertura, mypy, ruff, build | Desenvolvimento do framework |
| `test` | pytest e pytest-mock | `rpa3003 test` em máquinas que só executam robôs |
| `ocr` | pytesseract | `images_utils.ocr_image` (exige o Tesseract instalado) |

Distribuição interna por wheel:

```powershell
python -m build                                  # gera dist\rpa_3003-1.0.0-py3-none-any.whl
pip install dist\rpa_3003-1.0.0-py3-none-any.whl # em outro venv ou servidor
rpa3003 templates                                # confirma que o template foi empacotado
```

Se o diretório `Scripts` do venv não estiver no `PATH`, use `python -m rpa_3003` no lugar de
`rpa3003`.

## 4. Quickstart

```powershell
rpa3003 create conciliacao_bancaria      # gera projects\conciliacao_bancaria\ e imprime a árvore
rpa3003 run conciliacao_bancaria         # executa em dev (padrão)
rpa3003 test conciliacao_bancaria        # roda os 8 testes de exemplo do projeto
rpa3003 run conciliacao_bancaria --env prd
```

O projeto de exemplo roda sem credenciais, rede ou navegador. Ele executa os steps
`prepara_ambiente → gera_relatorio → finaliza_processo`, grava
`data\output\relatorio_<run_id>.json` e encerra com código `0`. O log fica em
`logs\conciliacao_bancaria_AAAA-MM-DD.log`.

Para começar a automação real:

1. Ajuste `global_vars.py` (URLs, navegador, `use_browser=True`, aliases de credenciais).
2. Crie os seus steps em `workflows\dev\` e chame-os no `orchestrate` do `main.py` (§6).
3. Teste em dev (`rpa3003 test` e `rpa3003 run`) e promova com `rpa3003 deploy` (§7).

## 5. Referência do CLI

Uso: `rpa3003 [-h] [--version] <comando> ...` (ou `python -m rpa_3003 ...`). A saída normal vai
para `stdout`, e os erros (`Erro: ...`) para `stderr`. Todo comando que recebe um projeto aceita
`--projects-dir DIR`, que tem precedência sobre `RPA3003_PROJECTS_DIR` e sobre `projects`
relativo ao diretório atual.

| Comando | Argumentos e flags | O que faz | Códigos de saída |
|---|---|---|---|
| `create <nome>` | `--template NOME` (padrão `example`) | Gera o projeto, imprime a árvore e o próximo passo | `0` · `4` nome inválido, projeto existente, template inexistente ou falha de renderização |
| `run <nome>` | `--env {dev,prd}` · `--user USER` · `--log-level NIVEL` · `--allow-concurrent` · `-- <args extras>` | Valida a estrutura do ambiente efetivo e executa `main.py` em subprocesso | Código do robô (`0`, `1`, `2`, `3`, `4`, `5`, `130`) · `4` projeto inexistente ou inválido |
| `deploy <nome>` | `--dry-run` · `--prune` · `--no-backup` · `--yes` · `--user USER` | Mostra o plano `dev → prd`, pede confirmação e aplica com backup | `0` sucesso, sem alterações, simulação ou cancelado · `1` falha com rollback · `2` sem `--yes` em modo não interativo · `4` projeto inexistente ou `dev` inválido · `5` execução em `prd` em andamento |
| `test <nome>` | `--env {dev,prd}` (padrão `dev`) · `-- <argumentos do pytest>` | Roda o pytest do projeto em subprocesso com `RPA3003_ENV=<env>` | Código do pytest (`0` passou, `1` falhas, `5` nada coletado...) · `4` projeto inexistente, sem `tests/` ou pytest ausente |
| `list` | — | Tabela `NOME  STATUS` (`válido` / `inválido (<n> problemas)`) | `0` |
| `validate <nome>` | `--env {dev,prd}` (ausente: os dois) | Lista os problemas de estrutura | `0` válido · `4` inválido ou inexistente |
| `templates` | — | Uma linha por template: `<nome> — <descrição> (v<versão>)` | `0` · `4` manifesto inválido |
| `cred set <target>` | `--username USER` (obrigatório) · `--password-stdin` · `--provider {windows,env,memory}` | Grava a credencial; a senha é pedida em prompt oculto, com confirmação | `0` · `4` |
| `cred check <target>` | `--provider ...` | `Credencial encontrada: usuário=<username>` (nunca mostra a senha) | `0` encontrada · `4` não encontrada |
| `cred delete <target>` | `--yes` · `--provider ...` | Remove a credencial (pede confirmação sem `--yes`) | `0` · `4` inexistente |

Exemplos:

```powershell
rpa3003 create cobranca_mensal --projects-dir D:\rpa\projects
rpa3003 run conciliacao_bancaria --env dev --user robo01 --log-level DEBUG -- --data-ref 2026-11
rpa3003 deploy conciliacao_bancaria --dry-run
rpa3003 deploy conciliacao_bancaria --yes --user ana
rpa3003 test conciliacao_bancaria --env prd -- -k relatorio
rpa3003 test conciliacao_bancaria -- tests/test_steps.py::test_full_workflow_succeeds -vv
rpa3003 cred set rpa3003/conciliacao_bancaria/prd/portal_banco --username usuario_banco
```

O CLI nunca aceita senha como argumento. O comando `test` não altera o projeto e devolve os
códigos do pytest, não os da tabela de §15.

## 6. Estrutura de um projeto, contrato dos steps e testes do projeto

### 6.1 Estrutura

```text
projects/conciliacao_bancaria/
├── main.py              # orchestrate(context, steps): ordem dos steps e repasse de dados
├── global_vars.py       # configurações por ambiente (EnvSettings) e aliases de credenciais
├── README.md
├── workflows/
│   ├── __init__.py
│   ├── dev/             # um módulo por step (nomes livres) + on_error.py opcional
│   └── prd/             # cópia promovida por rpa3003 deploy (nunca edite à mão)
├── tests/               # pytest.ini próprio, conftest.py, testes e fixtures/
├── logs/                # conciliacao_bancaria_AAAA-MM-DD.log e screenshots/
└── data/
    ├── input/           # arquivos de entrada
    ├── output/          # arquivos produzidos
    └── temp/            # temporários (limpos pelos steps do template)
```

`rpa3003 validate` verifica essa estrutura sem importar código (análise com `ast`). A pasta
`tests/` é opcional. Durante a execução também podem existir o lock `.rpa3003_<env>.lock` e,
após deploys, a pasta `.deploy_backups/`.

### 6.2 `main.py` e steps

O `main.py` define a ordem do processo. Cada step é chamado explicitamente com
`steps.<nome>.run(context, ...)`, e o retorno de um step pode ser repassado ao seguinte:

```python
def orchestrate(context: ExecutionContext, steps: Steps) -> None:
    registros = steps.chama_api.run(context)
    steps.insere_dados_sistema.run(context, registros)
```

Regras:

- **Step** é um módulo de nome livre (`^[a-z][a-z0-9_]*$`) em `workflows/<env>/`, com uma função
  `run(context, ...)` de nível de módulo. O contexto é sempre o primeiro parâmetro. Os demais
  parâmetros e o retorno são definidos pelo step.
- O parâmetro de `orchestrate` deve se chamar `steps`: é pelos acessos `steps.<nome>` que o
  framework descobre, sem executar código, quais steps validar e pré-carregar. Um step ausente
  ou com erro de importação encerra a execução com código `4` antes de qualquer step rodar.
- O `main.py` vale para `dev` e `prd`. Um step novo chamado nele faz `--env prd` encerrar com
  código `4` até o `rpa3003 deploy`.
- `context.shared` guarda recursos que vivem a execução inteira (por exemplo, o navegador).
  Dados de negócio passam pelos parâmetros e retornos.
- Módulos auxiliares (por exemplo, `workflows/dev/calculos.py`) são importados com import
  relativo (`from . import calculos`), que vale em `dev` e em `prd`.

`ExecutionContext` expõe `project_name`, `env`, `paths` (`root`, `logs`, `data`, `input`,
`output`, `temp`...), `user`, `run_id`, `started_at`, `logger`, `extra_args` (argumentos após
`--`), `shared` e, depois de uma falha, `status`, `error` e `failed_step`.

### 6.3 Erros, retentativas e `on_error.py`

| Exceção | Uso | Código de saída |
|---|---|---|
| `BusinessError` | Violação de regra de negócio (dado inválido, total divergente) | `3`, nunca retentada |
| `RPASystemError` e derivadas (`BrowserError`, `DesktopError`, `UtilsError`...) | Falha técnica (sistema fora do ar, timeout) | `1`, retentável |
| Exceção não classificada | Erro inesperado | `1` |
| `ConfigError`, `CredentialError` | Configuração, estrutura ou credencial | `4` |

```python
from rpa_3003.core.workflow import retry

@retry(times=3, delay_s=2.0, backoff=2.0)   # só retenta RPASystemError por padrão
def baixa_extrato(browser): ...
```

O módulo opcional `workflows/<env>/on_error.py`, com `run(context)`, é chamado pelo framework
**somente** quando uma exceção sai de `orchestrate`. Use-o para fechar navegadores e aplicações e
para notificar a área responsável. Uma exceção dentro dele é registrada em log sem mascarar o
erro original nem alterar o código de saída. Limpeza que deve ocorrer sempre fica num
`try/finally` do `main.py`.

### 6.4 Testes do projeto

Cada projeto tem testes pytest próprios em `tests/`, executados contra os steps de `dev` ou de
`prd`:

```powershell
rpa3003 test conciliacao_bancaria                 # steps de dev
rpa3003 test conciliacao_bancaria --env prd       # os mesmos testes contra prd
rpa3003 test conciliacao_bancaria -- tests/test_calculos.py
rpa3003 test conciliacao_bancaria -- -m integration
cd projects\conciliacao_bancaria; python -m pytest tests   # sem o CLI
```

O `tests/conftest.py` gerado oferece as fixtures `project_root`, `project_env`, `context`
(contexto com `logs/` e `data/` dentro de `tmp_path`), `step` (`step("gera_relatorio")` importa o
módulo do ambiente sob teste), `credentials` (provider em memória) e `fixtures_dir`. Ele também
restaura o estado global do framework após cada teste. O `tests/pytest.ini` próprio impede que o
pytest herde a configuração de cobertura do framework. Testes que acessam sistemas reais devem
ser marcados com `@pytest.mark.integration` (ou `gui`) e não executam por padrão.

```python
def test_aplicar_desconto(step) -> None:
    assert step("calculos").aplicar_desconto(100.0, 0.1) == 90.0
```

Os helpers ficam em `rpa_3003.testing` (`build_test_context`, `load_step`, `run_test_workflow`,
`use_memory_credentials`, `read_test_logs`, `reset_test_state`...) e não dependem do pytest.

## 7. Ambientes dev/prd e promoção de código com `rpa3003 deploy`

**Seleção do ambiente:** `--env` > variável `RPA3003_ENV` > `dev`. Produção nunca é executada
implicitamente. As diferenças entre ambientes ficam em `global_vars.py` (`SETTINGS` e
`CREDENTIAL_TARGETS`). `workflows/dev` e `workflows/prd` são cópias físicas, e `prd` só recebe
código por `rpa3003 deploy`.

**Fluxo de promoção:**

1. Valide em `dev`: `rpa3003 test <nome>` e `rpa3003 run <nome> --env dev`.
2. Revise o plano: `rpa3003 deploy <nome> --dry-run` (`+` adicionado, `~` modificado, `-`
   removido, `=` existe só em `prd`; use `--prune` para removê-lo).
3. Aplique: `rpa3003 deploy <nome>` e confirme com `s`. Em execuções não interativas, use `--yes`.
4. Confira `prd`: `rpa3003 test <nome> --env prd`.

O deploy:

- copia todo `workflows/dev` (inclusive módulos auxiliares e subpastas), exceto o
  `workflows/dev/__init__.py` da raiz, `__pycache__/`, `*.pyc` e temporários;
- nunca altera `main.py`, `global_vars.py`, `tests/`, `logs/` nem `data/`;
- usa o mesmo lock de `prd` do `run`: não roda durante uma execução em `prd` (código `5`), e uma
  execução iniciada durante o deploy também encerra com `5`;
- monta a nova versão num staging, troca os diretórios com rename e guarda a versão anterior em
  `.deploy_backups/prd_<AAAAMMDD-HHMMSS>/`, com o manifesto `deploy.json` (`deployed_at`, `user`,
  `framework_version` e as alterações). Mantém os 10 backups mais recentes;
- valida o projeto após a troca e restaura o backup automaticamente se algo falhar (código `1`);
- registra no log do projeto quem promoveu, quando e cada arquivo alterado.

**Restauração manual de um backup** (por exemplo, quando um deploy correto em estrutura
introduziu um erro de negócio):

```powershell
cd C:\rpa\rpa-framework\projects\conciliacao_bancaria
# 1. Confirme que não há execução em prd (o arquivo .rpa3003_prd.lock não deve existir).
# 2. Escolha o backup (o deploy.json de cada pasta mostra quando e por quem foi gerado).
Get-ChildItem .deploy_backups
# 3. Tire a versão atual de prd do lugar e copie o backup para workflows\prd.
Move-Item workflows\prd "$env:TEMP\prd_descartado_conciliacao_bancaria"
Copy-Item .deploy_backups\prd_20261124-080000 workflows\prd -Recurse
Remove-Item workflows\prd\deploy.json
# 4. Valide e teste prd.
rpa3003 validate conciliacao_bancaria --env prd
rpa3003 test conciliacao_bancaria --env prd
```

A restauração manual não gera log de auditoria: registre-a no seu controle de mudanças. A
próxima promoção volta a sobrescrever `prd` com o conteúdo de `dev`.

## 8. Credenciais

Credenciais nunca ficam em código, log, exceção ou argumento de linha de comando. O projeto
declara em `global_vars.py` apenas **aliases** e **targets** por ambiente, e lê a credencial sob
demanda:

```python
cred = global_vars.get_credential("SISTEMA_ALVO", context.env)  # Credential(username, password)
browser.type_text(("id", "senha"), cred.password, sensitive=True)
```

- **Convenção de target:** `rpa3003/<projeto>/<env>/<alias>`, por exemplo
  `rpa3003/conciliacao_bancaria/prd/portal_banco` (gerado por `build_target`).
- **Armazenamento:** credenciais genéricas do Gerenciador de Credenciais do Windows, que são
  **por usuário do Windows**. Cadastre cada target logado com a conta que executará o robô (a
  conta de serviço do Agendador):

```powershell
runas /user:DOMINIO\svc_rpa "cmd /k C:\rpa\venv\Scripts\activate.bat"
# na janela aberta como svc_rpa:
rpa3003 cred set rpa3003/conciliacao_bancaria/prd/portal_banco --username usuario_banco
rpa3003 cred check rpa3003/conciliacao_bancaria/prd/portal_banco
```

- A senha é digitada num prompt oculto, com confirmação. Para automações de implantação, use
  `--password-stdin` (lê a senha da entrada padrão, nunca de argumento).
- Uma credencial ausente gera `CredentialNotFoundError` (código `4`) com o usuário atual e o
  comando de cadastro.
- **Providers:** `windows` (padrão no Windows), `env` (lê `RPA3003_CRED_<TARGET>_USERNAME` e
  `RPA3003_CRED_<TARGET>_PASSWORD`, com o target normalizado em maiúsculas e `_`) e `memory`
  (testes). A escolha é feita por `RPA3003_CREDENTIAL_PROVIDER` ou `--provider`.
- A senha lida é registrada automaticamente no mascaramento do logger, e `Credential` mascara a
  senha em `str`/`repr`.

## 9. Logging

Formato fixo, igual no console (`stderr`) e no arquivo:

```text
[YYYY-MM-DD HH:MM:SS] [LEVEL] [nome_script] [linha] [user] mensagem
[2026-11-24 08:00:01] [INFO] [prepara_ambiente.py] [21] [svc_rpa] Preparando ambiente do projeto conciliacao_bancaria
```

- **Horário** local; **LEVEL** sem preenchimento (`TRACE`, `DEBUG`, `INFO`, `SUCCESS`, `WARNING`,
  `ERROR`, `CRITICAL`); **nome_script** e **linha** da chamada de origem.
- **Uma linha por registro:** quebras de linha viram `\n` literal. O traceback de
  `logger.exception` é anexado nas linhas seguintes, sem valores de variáveis.
- **user:** `get_logger(user="x")` > `--user` do `run` > usuário do Windows (`getpass.getuser()`)
  > `desconhecido`.
- **Arquivo:** `projects/<nome>/logs/<nome>_AAAA-MM-DD.log`, em UTF-8 sem BOM. Um arquivo novo é
  aberto a cada dia (nunca renomeado) e os arquivos com mais de 180 dias (por data de modificação)
  são removidos. Screenshots ficam em `logs/screenshots/`, fora da retenção automática.
- **Cabeçalho e rodapé** de cada execução: `Iniciando execução | projeto=... env=... run_id=...`,
  `Ambiente de execução | usuário=... host=... pid=... python=... rpa_3003=...` e
  `Execução finalizada | status=... duração=... exit_code=... failed_step=...`. Cada step registra
  `Iniciando step '<nome>'` e `Step '<nome>' finalizado em <s>s`.
- **Nível:** `INFO` por padrão; altere com `--log-level` ou `RPA3003_LOG_LEVEL`. Bibliotecas
  (`selenium`, `urllib3`, `pywinauto`, `PIL`, `pdfminer`) seguem `RPA3003_STDLIB_LOG_LEVEL`
  (padrão `WARNING`). `RPA3003_CONSOLE_LOG=false` desliga o console.
- **Segredos:** senhas lidas por `get_credential` e textos digitados com `sensitive=True` aparecem
  como `****`, na mensagem do registro e no traceback anexado. Mesmo assim, nunca coloque a
  senha na mensagem de uma exceção (`raise RPASystemError(f"... {cred.password}")`): o
  mascaramento só vale para o log, e `context.error` mantém o texto original (um e-mail montado
  no `on_error.py`, por exemplo, levaria a senha).
- Comandos do CLI que não executam projeto (`create`, `list`, `validate`, `templates`, `cred`)
  registram apenas no console. O `deploy` grava no log do projeto (auditoria).

Uso em código de projeto:

```python
from rpa_3003.core.logger import get_logger

log = get_logger()                     # mesmo sink e formato do logger do contexto

def run(context: ExecutionContext) -> None:
    context.logger.info("Processando {} registros", 128)
    get_logger(user="auditoria").info("Registro atribuído ao usuário 'auditoria'")
```

## 10. Navegadores e checklist do modo IE

```python
from rpa_3003.bots.browser_selenium import Browser, BrowserOptions, BrowserType

options = BrowserOptions(headless=True, download_dir=context.paths.temp,
                         screenshot_dir=context.paths.logs / "screenshots")
browser = Browser(BrowserType.EDGE, options).start()
browser.open("https://portal.exemplo.com.br", wait_for=("id", "usuario"))
browser.type_text(("id", "usuario"), cred.username)
browser.type_text(("id", "senha"), cred.password, sensitive=True)
browser.click(("id", "btnEntrar"))
extrato = browser.wait_download("*.csv", timeout=120)
browser.quit()                          # idempotente; encerra também o processo do driver
```

- Tipos: `BrowserType.CHROME`, `BrowserType.EDGE` e `BrowserType.EDGE_IE` (Edge em modo IE).
- Localizadores são tuplas `(estratégia, valor)`, como `("id", "x")` ou
  `("css selector", "#menu")`. Todas as ações usam espera explícita (`default_timeout_s`) e
  tentam de novo em elementos obsoletos. Com `screenshot_on_error=True` (padrão), uma falha salva
  um screenshot e cita o caminho na mensagem.
- Guarde o navegador em `context.shared["browser"]` e chame `quit()` no último step e no
  `on_error.py`, como faz o template.
- **Drivers:** `BrowserOptions.driver_path` > `RPA3003_DRIVERS_DIR\<driver>.exe`
  (`chromedriver.exe`, `msedgedriver.exe`, `IEDriverServer.exe`) > Selenium Manager. Em rede
  corporativa sem acesso à internet, deixe os drivers numa pasta liberada pela segurança (evita
  quarentena do antivírus), defina `RPA3003_DRIVERS_DIR` e `SE_OFFLINE=true`.

**Modo IE** (`BrowserType.EDGE_IE`): informe a página inicial em `BrowserOptions(ie_initial_url=...)`.
Se o IEDriver não conseguir iniciar o Edge, a mensagem de `DriverInitializationError` traz este
checklist (`IE_MODE_CHECKLIST`):

> Verifique: (1) IEDriverServer.exe 32 bits compatível com o Selenium; (2) zoom do navegador em
> 100%; (3) Modo Protegido igual (ativado ou desativado) em todas as zonas de segurança das Opções
> da Internet; (4) Microsoft Edge instalado; (5) em Windows Server, Configuração de Segurança
> Aprimorada do IE desativada; (6) chave de registro FEATURE_BFCACHE (iexplore.exe=0) configurada.

As opções `ie_ignore_zoom_level` e `ie_ignore_protected_mode` existem para casos sem alternativa,
mas ficam desligadas por padrão porque deixam o driver instável. O IEDriver 64 bits costuma
digitar devagar; prefira o de 32 bits.

## 11. Automação desktop

```python
from rpa_3003.bots.desktop_bot import DesktopBot

bot = DesktopBot(images_dir=context.paths.root / "imagens")
bot.start_application(r"C:\ERP\erp.exe", title_re=".*ERP Login.*")
bot.click_image("btn_relatorios.png")
bot.type_text("Período: 11/2026")       # acentos são enviados pela área de transferência
bot.type_text(cred.password, sensitive=True)
bot.hotkey("ctrl", "p")
```

Requisitos de operação:

- **Sessão ativa e desbloqueada.** Com a sessão bloqueada ou uma conexão RDP minimizada, a
  captura de tela falha ou volta preta, e o bot lança `DesktopError` explicando o motivo. Em
  servidores, use auto-logon de uma conta dedicada ou devolva a sessão RDP ao console com `tscon`
  antes de desconectar.
- **Monitor primário e DPI.** O bot opera no monitor primário com DPI awareness per-monitor.
  Capture as imagens de referência na mesma escala de exibição (de preferência 100%) da máquina
  que executa o robô.
- **FAILSAFE do pyautogui** fica ativo: levar o mouse a um canto da tela interrompe o robô. Use
  `DesktopBot(failsafe=False)` somente em servidores dedicados.
- Janelas são localizadas por expressão regular do título (`wait_window`, `activate_window`,
  `close_window`) via pywinauto.

## 12. Utilitários

Os módulos de `rpa_3003.utils` são carregados sob demanda. Um exemplo por módulo:

```python
from rpa_3003.utils import (archive_utils, calendar_utils, crypt_utils, csv_utils,
                            filesystem_utils, images_utils, json_utils, pdf_utils, txt_utils)
from rpa_3003.utils.email_utils import EmailMessage, SmtpConfig, send_email

# filesystem_utils: espera um download terminar e move com nome seguro
planilha = filesystem_utils.wait_for_file(context.paths.temp, "*.xlsx", timeout=120)
filesystem_utils.move_file(planilha, context.paths.input / filesystem_utils.safe_filename("extrato 11/2026.xlsx"))

# txt_utils: lê arquivo legado detectando a codificação (utf-8, cp1252...)
linhas = txt_utils.read_lines(context.paths.input / "retorno_banco.txt", skip_empty=True)

# json_utils: leitura, acesso por caminho e escrita atômica
config = json_utils.read_json(context.paths.input / "parametros.json")
agencia = json_utils.get_by_path(config, "banco.agencia", default="0001")

# csv_utils: padrão ';' e utf-8-sig (Excel pt-BR)
lancamentos = csv_utils.read_csv(context.paths.input / "lancamentos.csv")
csv_utils.write_csv(context.paths.output / "conciliados.csv", lancamentos)

# archive_utils: extração protegida contra path traversal (ZIP e TAR)
arquivos = archive_utils.extract_archive(context.paths.input / "lote.zip", context.paths.temp)

# calendar_utils: dias úteis com feriados nacionais e estaduais
feriados = calendar_utils.brazil_holidays(2026, state="SP")
vencimento = calendar_utils.add_business_days(calendar_utils.today(), 3, holidays=feriados)

# crypt_utils: Fernet, PBKDF2, hash e DPAPI
chave = crypt_utils.generate_key()
token = crypt_utils.encrypt_text("dado sensível", chave)
protegido = crypt_utils.dpapi_protect(b"segredo local")   # vinculado ao usuário do Windows

# email_utils: somente envio SMTP (STARTTLS por padrão)
smtp = SmtpConfig.from_credential("smtp.empresa.com.br", global_vars.get_credential("SMTP", context.env))
send_email(EmailMessage(to=["financeiro@empresa.com.br"], subject="Conciliação 11/2026",
                        body="Segue o relatório.", attachments=[relatorio]), smtp)

# images_utils: compressão, conversão e comparação (OCR opcional com o extra [ocr])
images_utils.compress_image(context.paths.temp / "tela.png", context.paths.output / "tela.jpg")

# pdf_utils: texto, tabelas, junção, divisão e marca d'água (páginas começam em 1)
texto = pdf_utils.extract_text(context.paths.input / "fatura.pdf", pages=[1])
pdf_utils.merge_pdfs([context.paths.temp / "a.pdf", context.paths.temp / "b.pdf"], context.paths.output / "lote.pdf")
```

Toda falha é encapsulada numa exceção derivada de `UtilsError` (`FileOperationError`,
`CsvError`, `PdfError`...), que é um `RPASystemError` (código `1`, retentável). Caminhos acima de
260 caracteres exigem `LongPathsEnabled=1` em
`HKLM\SYSTEM\CurrentControlSet\Control\FileSystem`. Sem ele, a mensagem de erro traz essa
instrução.

## 13. Agendamento no Agendador de Tarefas

Pré-requisitos: código promovido para `prd` (`rpa3003 deploy`), credenciais cadastradas **na
conta de serviço** (§8) e `rpa3003 validate <nome>` retornando `0`.

Na interface do Agendador de Tarefas (`taskschd.msc`), crie uma tarefa com:

| Campo | Valor |
|---|---|
| Programa/script | `C:\rpa\venv\Scripts\rpa3003.exe` |
| Argumentos | `run conciliacao_bancaria --env prd` |
| Iniciar em | `C:\rpa\rpa-framework` (a pasta que contém `projects\`) |
| Executar como | a conta de serviço (por exemplo, `DOMINIO\svc_rpa`) |
| Segurança | "Executar estando o usuário conectado ou não" para robôs web; robôs desktop exigem sessão interativa (§11) |

Pela linha de comando (o `schtasks` não define "Iniciar em", por isso o `--projects-dir`
absoluto; `/RP` sem valor pede a senha da conta em prompt):

```powershell
schtasks /Create /TN "RPA\conciliacao_bancaria" /SC DAILY /ST 08:00 /RU DOMINIO\svc_rpa /RP `
  /TR "C:\rpa\venv\Scripts\rpa3003.exe run conciliacao_bancaria --env prd --projects-dir C:\rpa\rpa-framework\projects"
```

O Agendador registra o código de saída em "Último resultado" (por exemplo, `0x1` = código `1`,
erro de sistema; veja §15). Se uma segunda instância for disparada enquanto a primeira roda, ela
encerra com código `5` e uma linha `WARNING` no log. Para diagnosticar uma falha, abra o log do
dia, localize o `run_id` no cabeçalho, filtre as linhas `[ERROR]` e abra o screenshot citado na
mensagem.

## 14. Como estender

| Extensão | Como fazer | Altera o framework? |
|---|---|---|
| Novo navegador | Implemente `DriverBuilder.build(options) -> WebDriver` e registre com `DriverFactory.register("firefox", FirefoxDriverBuilder())`; depois use `Browser("firefox", options)` | Não (opcionalmente, incorpore o builder em `browser_selenium.py`) |
| Novo provedor de credenciais (ex.: Vault) | Implemente o Protocol `CredentialProvider` (`get`, `set`, `delete`, `exists`) e passe-o em `get_credential(target, provider=...)` ou `set_default_provider()` | Não; para selecioná-lo por `RPA3003_CREDENTIAL_PROVIDER`, adicione o nome em `_PROVIDERS` de `credentials.py` |
| Novo template | Crie `rpa_3003/templates/<nome>/` com `template.json` (`name`, `description`, `version`, `runtime_dirs`) e arquivos `.tpl` (placeholders `${project_name}`, `${project_title}`, `${created_at}`, `${framework_version}`, `${author}`; `$` literal como `$$`) | Sim (novo diretório, nenhum código) |
| Novo utilitário | Crie `rpa_3003/utils/<tipo>_utils.py` com funções tipadas, uma exceção derivada de `UtilsError` em `core/exceptions.py`, a entrada em `_LAZY_MODULES` de `utils/__init__.py` e os testes em `tests/unit/utils/test_<tipo>_utils.py` | Sim |
| Novo comando CLI | Adicione o subparser em `build_parser()` e o handler `_cmd_<nome>(args) -> int` em `cli.py` | Sim |

Regras para contribuir com o framework: camadas `cli → templates/bots → utils → core` (nunca o
inverso); `mypy --strict`, `ruff check` e `ruff format --check` sem erros; cobertura mínima de
85% (`pytest`). Gates:

```powershell
ruff check rpa_3003 tests
ruff format --check rpa_3003 tests
mypy
pytest
```

O `pytest` padrão roda unidade, E2E (`tests/e2e`) e performance (`tests/performance`, marcador
`performance`, só em Windows). Duas suítes só rodam quando pedidas, numa máquina Windows de
referência:

```powershell
pytest --no-cov -m integration   # Chrome/Edge/modo IE reais, Credential Manager (cmdkey) e empacotamento
pytest --no-cov -m gui           # DesktopBot com o Bloco de Notas: exige sessão interativa ociosa
```

Os testes do Credential Manager criam credenciais genéricas temporárias na conta atual e as
removem ao final. Se `rpa3003/demo/dev/portal` já existir, o teste é ignorado e a credencial não
é tocada.

### Arquivos adicionados fora de §7.1 / §12.3

| Arquivo | Justificativa |
|---|---|
| `tests/unit/utils/test_utils_init.py` | Testa o `rpa_3003/utils/__init__.py` (§8.2.1), que não tem arquivo de teste em §12.3: imports preguiçosos verificados por `sys.modules` em subprocesso (DoD da Sprint 2, ADR-10, RNF-003), import de `json_utils` sem `pywin32` (RNF-002) e camadas da ADR-01 entre os utilitários. |
| `tests/unit/bots/test_bots_init.py` | Testa o `rpa_3003/bots/__init__.py` (§8.3.0), que não tem arquivo de teste em §12.3: imports preguiçosos verificados por `sys.modules` em subprocesso (ADR-10, RNF-003), `pyautogui`/`pywinauto` importados só no `__init__` do `DesktopBot` e camadas da ADR-01 (`bots` importa apenas `core` e `utils`). |
| `MANIFEST.in` | O `setup.py` (§8.6.3) lê `requirements.txt` e `requirements-dev.txt`, que o setuptools não coloca no sdist; sem eles, `python -m build` (sdist → wheel) falhava com `FileNotFoundError`. O arquivo inclui os dois `requirements*.txt` e os arquivos do template, e exclui `__pycache__`/bytecode (Sprint 5). |
| `docs/` (`README.md`, `usuario/`, `referencia/`, `manutencao/`) | Documentação para desenvolvedores, em Markdown: guia de uso (instalação, tutorial de um robô completo, workflow, configuração, logging, navegadores, desktop, utilitários, testes, deploy e solução de problemas), referência (CLI, API, exceções) e guia de manutenção (arquitetura, ambiente, internos, testes, receitas de extensão, convenções, distribuição, limitações). O README cobre as 15 seções de §8.6.4, mas não tem espaço para tutoriais nem para o funcionamento interno; `docs/` não é empacotado (fica fora de `rpa_3003/` e do `MANIFEST.in`). |
| `.github/copilot-instructions.md` | Instruções de repositório do GitHub Copilot, aplicadas automaticamente a todo pedido (chat, agente de código e revisão de código do GitHub.com): resumo do framework, layout, comandos dos gates, regras que valem para qualquer mudança e o que verificar na revisão. Aponta para os agentes abaixo e não é empacotado. |
| `.github/agents/rpa-developer.agent.md` e `.github/agents/fw-developer.agent.md` | Agentes personalizados do GitHub Copilot (VS Code, Copilot CLI e agente de código do GitHub.com), para equipes que só podem usar o Copilot como provedor de LLM. O `rpa-developer` constrói robôs em `projects/` reaproveitando `core`, `utils` e `bots`, com um catálogo da API pública, e não altera o framework: quando falta uma capacidade genérica, escreve um pedido para o `fw-developer`. O `fw-developer` mantém o pacote seguindo o PRD, as camadas e os gates, e atualiza `docs/` e o catálogo do `rpa-developer` a cada mudança de API. Não são empacotados. |
| `tests/integration/test_packaging.py` | O RF-054 (Must) não tem arquivo de teste em §12.3, e o DoD da Sprint 6 exige todo RF Must testado. O teste constrói sdist e wheel com `python -m build` a partir de uma cópia da árvore, confere os 19 arquivos do template, a ausência de bytecode, o entry point e o `Requires-Python`, instala a wheel num venv limpo e executa `rpa3003 --version` e `rpa3003 templates`. É `integration` porque o build isolado e as dependências vêm do índice de pacotes (Sprint 6). |

### Ajustes em relação ao texto do PRD

| Item | Ajuste | Motivo |
|---|---|---|
| `setup.py` (§8.6.3) | `find_namespace_packages(include=["rpa_3003", "rpa_3003.*"])` no lugar de `find_packages(...)` e `exclude_package_data={"": ["*.py[cod]"]}` | Os diretórios do template não têm `__init__.py`, e o setuptools avisava que eles "seriam ignorados" como pacotes. Além disso, o glob `templates/**/*` levava `templates/__pycache__/*.pyc` para a wheel construída direto da árvore (`pip install .`). |
| `global_vars.py.tpl` (§11.3) | A docstring de `get_credential` foi quebrada em duas linhas, sem mudar o texto | Na forma de §11.3 a linha tem 102 colunas, o que viola o E501 do `ruff check`; a regra §11.4.4 só admite I001 nos arquivos gerados. |
| `rpa3003 test` (RF-059) | O caminho `<root>/tests` é omitido quando os argumentos extras já apontam um arquivo ou teste do projeto | O comando literal do PRD faria o pytest coletar a pasta inteira junto com o teste pedido, contrariando o critério "apenas esse teste é executado". |
| `requirements-dev.txt` (§8.6.2) | Inclui `types-psutil` | Sem os stubs, o `mypy --strict` rejeita `import psutil`. |
| Camadas de `utils` (ADR-01 × §8.2.4/§8.2.5) | `json_utils` e `csv_utils` não importam `txt_utils` | A ADR-01, mais restritiva, só permite importar `filesystem_utils` (e `pdf_utils → images_utils`); um teste verifica as camadas via `ast`. |
| OBJ-04 e checklist §13.3 ("toda linha de log casa com a regex") | Os testes E2E exigem a regex de §10.2 em 100% das linhas que não são traceback; linhas fora dela só são aceitas como traceback iniciado por `Traceback (most recent call last):` logo após um registro `ERROR`/`CRITICAL` | O §10.1 anexa o traceback de `logger.exception()` após a linha do registro, e o RF-013 restringe o critério às "linhas não-traceback". Nas execuções bem-sucedidas, o teste exige a regex em 100% das linhas, sem exceção. |
| RF-054 (instalação com Python 3.11) | O teste automatizado simula o 3.11 com `pip install --python-version 3.11 --dry-run` sobre a wheel | A suíte roda num único interpretador (3.12+). A recusa do pip vem do mesmo `Requires-Python: >=3.12`. Na Sprint 6, `pip install .` com um Python 3.11.18 real também falhou com `requires a different Python: 3.11.18 not in '>=3.12'`. |
| Mascaramento de segredos (RF-017, §10.5) | O traceback anexado ao registro também é mascarado, não só a mensagem. Quando ele expõe um segredo, o patcher o formata com o `traceback` da biblioteca padrão, mascara e anexa à mensagem (`record["exception"]` vira `None`); sem segredo, o traceback continua com o loguru | Uma exceção técnica com a senha na mensagem a gravava na última linha do traceback (QA-M21 da auditoria de 12/12/2026). |
| `ProjectLock.acquire` (§8.1.9) | Um lock sem JSON válido só é considerado obsoleto depois de cerca de 1 s nesse estado, e o dono é relido antes da remoção. Se a remoção falhar 3 vezes, `RPASystemError` | O arquivo fica vazio entre a criação e a gravação do JSON. Removê-lo nesse intervalo permitia duas execuções simultâneas ou um `PermissionError` bruto (QA-M02). |
| Rollback do `apply_deploy` (RF-055, §8.1.10) | Vale para qualquer exceção durante a troca, inclusive `KeyboardInterrupt` e `SystemExit`, que são relançadas depois da restauração | Um Ctrl+C entre os dois renames deixava o projeto sem `workflows/prd` (QA-M01). |
| `filesystem_utils.move_file` (RF-034) | Com `overwrite=True` e destino existente, usa `os.replace` (ou uma cópia temporária ao lado do destino, entre volumes) no lugar de apagar o destino e chamar `shutil.move` | Uma falha na movimentação perdia o arquivo de destino (QA-M11). |

## 15. Códigos de saída

| Código | Significado | Origem |
|---|---|---|
| `0` | Sucesso | Execução concluída; comandos concluídos |
| `1` | Erro de sistema/inesperado | `RPASystemError` (inclusive `DeployError`) e exceções não classificadas |
| `2` | Uso incorreto do CLI / argumentos inválidos | `argparse` (inclusive `--env` inválido); `deploy` sem `--yes` em modo não interativo |
| `3` | Erro de negócio | `BusinessError` |
| `4` | Configuração, estrutura, template ou credencial | `ConfigError`, `CredentialError`, `StepLoadError` |
| `5` | Projeto já em execução (inclusive `deploy` com execução em `prd` em andamento) | `ProjectLockedError` |
| `130` | Interrompido pelo usuário | `KeyboardInterrupt` (Ctrl+C) |

O comando `rpa3003 test` é a exceção: ele devolve os códigos do pytest (`0` todos passaram, `1`
falhas, `2` interrompido, `3` erro interno, `4` uso incorreto, `5` nenhum teste coletado).
