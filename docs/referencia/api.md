# Referência da API

Símbolos públicos de cada módulo (o `__all__` de cada um). A fonte da verdade são as assinaturas
e docstrings no código; este documento as resume. Bots e utilitários têm referência própria:

| Pacote | Onde |
|---|---|
| `rpa_3003.bots.browser_selenium` | [Navegadores](../usuario/06-navegadores.md) |
| `rpa_3003.bots.desktop_bot` | [Automação desktop](../usuario/07-automacao-desktop.md) |
| `rpa_3003.utils.*` | [Utilitários](../usuario/08-utilitarios.md) |
| `rpa_3003.testing` | [Testes do projeto](../usuario/09-testes-do-projeto.md#api-de-rpa_3003testing) |
| `rpa_3003.core.exceptions` | [Exceções e códigos de saída](excecoes-e-codigos-de-saida.md) |

## Atalhos do pacote

Importados sob demanda (o `import rpa_3003` não carrega nada pesado):

```python
from rpa_3003 import (__version__, get_logger, setup_logging, Environment, ExecutionContext,
                      run_project, BusinessError, RPASystemError)
from rpa_3003.bots import Browser, BrowserOptions, BrowserType, DriverFactory, DesktopBot, Match
from rpa_3003.utils import csv_utils, pdf_utils  # e os demais módulos *_utils
```

`__version__` é `"1.0.0"`. Em código de projeto, prefira importar do módulo de origem
(`rpa_3003.core.workflow`, `rpa_3003.bots.browser_selenium`...), como faz o template.

## `rpa_3003.core.config`

Tipos e constantes:

| Símbolo | Valor |
|---|---|
| `StrPath` | `str \| os.PathLike[str]`, tipo de todos os parâmetros de caminho |
| `LogLevel` | `Literal["TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"]` |
| `STEP_NAME_PATTERN` | `^[a-z][a-z0-9_]*$` |
| `ON_ERROR_STEP` | `"on_error"` |
| `STEPS_PARAMETER` | `"steps"` (nome da variável lida no `main.py`) |
| `PROJECT_NAME_PATTERN` | `^[a-z][a-z0-9_]{2,49}$` |
| `RUNTIME_DIRS` | `("logs", "data/input", "data/output", "data/temp")` |

`Environment(StrEnum)`: `DEV = "dev"`, `PRD = "prd"`.
`Environment.from_value(value)` aceita texto em qualquer caixa (com espaços nas pontas) ou um
`Environment`; inválido: `ConfigError` `Ambiente inválido: '<valor>'. Valores aceitos: dev, prd`.

`FrameworkSettings(BaseSettings)`: campos `projects_dir`, `env`, `log_level`, `console_log`,
`stdlib_log_level`, `drivers_dir`, `credential_provider`, `timezone`, lidos de `RPA3003_*` (veja
[Configuração](../usuario/04-configuracao-e-credenciais.md#variáveis-de-ambiente-do-framework)).

| Função | Descrição |
|---|---|
| `get_settings() -> FrameworkSettings` | Instância única (cacheada). Valor inválido: `ConfigError` citando a variável |
| `reset_settings_cache() -> None` | Limpa o cache (testes) |
| `validate_project_name(name) -> str` | Devolve o nome ou lança `InvalidProjectNameError` |
| `resolve_projects_dir(projects_dir=None) -> Path` | Argumento > `RPA3003_PROJECTS_DIR` > `projects`, absoluto a partir do diretório atual |
| `resolve_project_root(name, projects_dir=None) -> Path` | Raiz absoluta; inexistente: `ProjectNotFoundError` |
| `find_projects(projects_dir=None) -> list[str]` | Subdiretórios com `main.py`, ordenados |
| `find_step_names(main_py) -> list[str]` | Nomes de `steps.<nome>` no `main.py` (via `ast`), sem repetição, em ordem de aparição. Não valida os nomes |
| `validate_project_structure(root, *, env=None) -> list[str]` | Problemas `'<caminho>: <descrição>'` sem importar código; `env=None` valida `dev` e `prd` |

`ProjectPaths` (dataclass imutável): `root`, `workflows`, `logs`, `data`, `input`, `output`,
`temp`, `main_py`, `global_vars_py`; `ProjectPaths.from_root(root)`; propriedade `name`; métodos
`env_workflow_dir(env)`, `step_file(env, step)`, `lock_file(env)` e `ensure_runtime_dirs()`.

## `rpa_3003.core.logger`

| Símbolo | Descrição |
|---|---|
| `LOG_FORMAT` | `[{time:YYYY-MM-DD HH:mm:ss}] [{level}] [{file.name}] [{line}] [{extra[user]}] {message}` |
| `LOG_ROTATION` | `"00:00"` |
| `LOG_RETENTION_DAYS` | `180` |
| `DEFAULT_FILE_PREFIX` | `"rpa3003"` |
| `UNKNOWN_USER` | `"desconhecido"` |
| `INTERCEPTED_LOGGERS` | `("selenium", "urllib3", "pywinauto", "PIL", "pdfminer")` |
| `get_logger(user=None) -> Logger` | O `loguru.logger` configurado; com `user`, um logger com esse usuário no campo `[user]` |
| `setup_logging(logs_dir=None, *, user=None, level="INFO", file_prefix="rpa3003", console=True) -> Logger` | Configura console e arquivo `<logs_dir>/<file_prefix>_AAAA-MM-DD.log` |
| `shutdown_logging() -> None` | Esvazia a fila de escrita assíncrona |
| `register_secret(value) -> None` | Mascara o valor (≥ 4 caracteres) nas mensagens |
| `clear_secrets() -> None` | Esquece os segredos registrados |
| `resolve_user(user=None) -> str` | Usuário informado ou do Windows, sanitizado; falha: `"desconhecido"` |
| `cleanup_old_logs(logs_dir, retention_days=180, pattern="*.log") -> int` | Remove logs antigos pela data de modificação |
| `intercept_standard_logging(level="WARNING", loggers=INTERCEPTED_LOGGERS) -> None` | Redireciona o `logging` padrão ao loguru |
| `InterceptHandler` | `logging.Handler` que encaminha ao loguru preservando arquivo e linha |
| `LoggerFactory` | Singleton dos sinks: `instance()`, `bootstrap()`, `configure(...)`, `get_logger(user)`, `shutdown()`, `reset()`, `is_configured`, `default_user`, `log_file_pattern` |

## `rpa_3003.core.credentials`

| Símbolo | Descrição |
|---|---|
| `Credential(target, username, password)` | Dataclass imutável; `password` fica fora do `repr` e aparece como `'****'` no `str` |
| `CredentialProvider` | `Protocol` com `get(target)`, `set(target, username, password)`, `delete(target)` e `exists(target)` |
| `WindowsCredentialProvider` | Credenciais genéricas do Windows (`pywin32`) |
| `EnvCredentialProvider` | Variáveis `RPA3003_CRED_<NORM>_USERNAME/_PASSWORD`; `env_names(target)` devolve os dois nomes |
| `MemoryCredentialProvider(initial=None)` | Dicionário em memória; `initial` é `{target: (usuario, senha)}` |
| `get_credential(target, *, provider=None) -> Credential` | Lê, valida (usuário e senha não vazios), registra a senha no mascaramento e loga `Credencial obtida: ...` |
| `get_credential_provider(name=None) -> CredentialProvider` | Resolve o provider (padrão do processo > nome > `RPA3003_CREDENTIAL_PROVIDER` > plataforma) |
| `set_default_provider(provider) -> None` | Força o provider do processo; `None` restaura a resolução automática |
| `build_target(project, env, alias) -> str` | `rpa3003/<project>/<env>/<alias em minúsculas>` |
| `TARGET_PREFIX` | `"rpa3003"` |
| `ERROR_NOT_FOUND` | `1168` (código Win32 de credencial inexistente) |

## `rpa_3003.core.workflow`

Execução:

| Símbolo | Descrição |
|---|---|
| `run_project(project_root, orchestrate, argv=None) -> int` | Ponto de entrada do `main.py`: argumentos, logging, contexto, lock, carga dos steps, execução e rodapé. Devolve o código de saída |
| `Orchestrator` | `Protocol` de `orchestrate(context: ExecutionContext, steps: Steps) -> None` |
| `ExecutionContext` | Estado da execução (campos em [Workflow](../usuario/03-workflow-steps-e-erros.md#executioncontext)) |
| `Steps` | Objeto entregue ao `orchestrate`; `steps.<nome>` devolve um `Step` |
| `Step` | Proxy de um step; `run(*args, **kwargs)` registra início/fim e devolve o retorno do módulo |
| `load_steps(context) -> Steps` | Importa todos os steps do `main.py` e o `on_error` (falha rápida: `StepLoadError`) |
| `WorkflowRunner(context, orchestrate, steps)` | `run() -> WorkflowResult`: executa e trata a falha (classificação, log, `on_error`) |
| `WorkflowResult` | `status`, `run_id`, `env`, `started_at`, `finished_at`, `failed_step`, `error_message`; propriedades `duration_seconds` e `exit_code` |
| `RunStatus(StrEnum)` | `SUCCESS`, `BUSINESS_ERROR`, `SYSTEM_ERROR`, `CONFIG_ERROR`, `INTERRUPTED` |
| `EXIT_CODES` | `{SUCCESS: 0, SYSTEM_ERROR: 1, BUSINESS_ERROR: 3, CONFIG_ERROR: 4, INTERRUPTED: 130}` |
| `classify_error(exc) -> RunStatus` | Status de uma exceção |

Apoio:

| Símbolo | Descrição |
|---|---|
| `retry(times=3, delay_s=2.0, backoff=2.0, exceptions=(RPASystemError,))` | Decorator de retentativa (nunca retenta `BusinessError`) |
| `ProjectLock(path, *, enabled=True)` | Lock de instância única: `acquire()`, `release()`, gerenciador de contexto |
| `generate_run_id(now=None) -> str` | `AAAAMMDD-HHMMSS-<6 hex>` |
| `RunArguments` | `env`, `user`, `log_level`, `allow_concurrent`, `extra_args` |
| `parse_run_args(argv=None) -> RunArguments` | Interpreta os argumentos do `main.py` (separando os extras no primeiro `--`) |

Uso fora do `main.py` (por exemplo, para disparar um projeto a partir de outro código Python),
prefira o CLI em subprocesso (`rpa3003 run`): `run_project` altera `sys.path`, configura o
logger global e importa o pacote `workflows`, que é único por processo.

## `rpa_3003.core.deploy`

| Símbolo | Descrição |
|---|---|
| `plan_deploy(project_root, *, prune=False) -> DeployPlan` | Plano `dev → prd` por SHA-256; não altera arquivos |
| `apply_deploy(plan, *, backup=True, user=None) -> DeployResult` | Aplica sob o lock de `prd`, com staging, backup e rollback |
| `deploy_project(project_root, *, prune=False, backup=True, dry_run=False, user=None, confirm=None) -> DeployResult` | Fachada: plano, confirmação opcional (`confirm(plan) -> bool`) e aplicação. Não configura o log |
| `list_backups(project_root) -> list[Path]` | Backups `prd_*`, do mais recente ao mais antigo |
| `prune_backups(project_root, keep=10) -> int` | Remove backups além dos `keep` mais recentes |
| `DeployPlan` | `project_name`, `project_root`, `source_dir`, `target_dir`, `prune`, `changes`; `has_changes`, `count(action)`, `pending()`, `summary()` |
| `FileChange` | `path` (POSIX, relativo a `workflows/<env>`), `action`, `source_sha256`, `target_sha256` |
| `ChangeAction(StrEnum)` | `ADDED="adicionado"`, `MODIFIED="modificado"`, `REMOVED="removido"`, `KEPT="mantido"`, `UNCHANGED="inalterado"` |
| `DeployResult` | `plan`, `applied`, `backup_dir`, `user`, `started_at`, `finished_at` |
| Constantes | `SOURCE_ENV`, `TARGET_ENV`, `BACKUP_DIR_NAME=".deploy_backups"`, `BACKUP_KEEP=10`, `MANIFEST_NAME="deploy.json"`, `IGNORED_DIR_NAMES`, `IGNORED_FILE_PATTERNS`, `PRESERVED_ROOT_FILES`, `RENAME_RETRIES=3`, `RENAME_RETRY_DELAY_S=0.5` |

Exemplo programático (mesma lógica do CLI, sem a impressão do plano):

```python
from rpa_3003.core.deploy import ChangeAction, DeployPlan, deploy_project
from rpa_3003.core.logger import setup_logging, shutdown_logging


def sem_remocoes(plano: DeployPlan) -> bool:
    return plano.count(ChangeAction.REMOVED) == 0


setup_logging(raiz / "logs", file_prefix=raiz.name)       # trilha de auditoria no log do projeto
try:
    resultado = deploy_project(raiz, prune=True, user="pipeline", confirm=sem_remocoes)
finally:
    shutdown_logging()
```

## `rpa_3003.templates.scaffold`

| Símbolo | Descrição |
|---|---|
| `render_project(project_name, *, template="example", projects_dir=None) -> Path` | Gera o projeto de forma transacional e devolve a raiz |
| `list_templates() -> list[TemplateInfo]` | Templates empacotados, por nome |
| `get_template(name) -> TemplateInfo` | Inexistente: `TemplateNotFoundError` `Template '<n>' não encontrado. Disponíveis: ...` |
| `build_template_variables(project_name) -> dict[str, str]` | `project_name`, `project_title`, `created_at`, `framework_version`, `author` |
| `TemplateInfo` | `name`, `description`, `version`, `runtime_dirs`, `root` (`Traversable`) |
| Constantes | `TEMPLATE_SUFFIX=".tpl"`, `MANIFEST_NAME="template.json"`, `IGNORED_NAMES` |

Como criar um template: [Receitas de extensão](../manutencao/06-receitas-de-extensao.md#novo-template).

## `rpa_3003.cli`

`main(argv=None) -> int` é o ponto de entrada do console script; `build_parser()` monta o
`argparse`. O comportamento está em [Referência do CLI](cli.md).
