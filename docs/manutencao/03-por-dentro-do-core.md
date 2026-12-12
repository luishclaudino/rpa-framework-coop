# Por dentro do `core`

Como cada módulo do `rpa_3003/core` funciona por dentro, na ordem de dependência
(`exceptions` ← `config` ← `logger` ← `credentials` ← `workflow` ← `deploy`). A especificação
normativa de cada um está no PRD, §8.1; as docstrings do código repetem as regras.

## `exceptions.py`

- `RPA3003Error.__init__(message, *, context=None)` guarda `message` e uma cópia de `context`.
  `__str__` anexa o contexto como `(chave=repr, ...)`.
- O código de saída é um `ClassVar` (`exit_code`), definido só nas classes-raiz de cada
  categoria (`ConfigError` 4, `CredentialError` 4, `ProjectLockedError` 5, `BusinessError` 3,
  `RPASystemError` 1) e herdado pelas subclasses.
- `InvalidProjectStructureError(message, problems)` é a única com assinatura diferente.
- `__all__` lista todas as classes (o teste confere o `exit_code` de cada uma).

Exceção nova: veja [Receitas de extensão](06-receitas-de-extensao.md#nova-exceção).

## `config.py`

### `FrameworkSettings`

`pydantic-settings` com `env_prefix="RPA3003_"`, `case_sensitive=False` e `extra="ignore"`.
Validadores `mode="before"` normalizam a entrada:

| Validador | Efeito |
|---|---|
| `_normalize_env` | Texto vazio → `None`; senão `Environment.from_value` |
| `_normalize_level` | `strip().upper()` em `log_level` e `stdlib_log_level` |
| `_normalize_provider` | `strip().lower()`; vazio → `None`; fora de `_CREDENTIAL_PROVIDERS` → erro com a mensagem padrão |
| `_empty_path_is_none` | `RPA3003_DRIVERS_DIR=""` → `None` |

`get_settings()` é decorada com `functools.cache`. Um `ValidationError` vira `ConfigError` por
`_describe_validation_error`, que monta `Configuração inválida do framework: RPA3003_<CAMPO>:
<mensagem>; ...` a partir do `loc` de cada erro. Os testes limpam o cache com
`reset_settings_cache()` (a fixture autouse faz isso).

### `ProjectPaths`

Dataclass `frozen=True, slots=True`, criada por `from_root` com caminhos absolutos
(`Path(root).resolve()`). `ensure_runtime_dirs` usa os **atributos** `logs`, `input`, `output`
e `temp` (não a constante `RUNTIME_DIRS`) para respeitar o redirecionamento feito por
`rpa_3003.testing` com `dataclasses.replace`.

### Nome de projeto

`validate_project_name` testa, nessa ordem: `PROJECT_NAME_PATTERN`, `keyword.iskeyword` e
`sys.stdlib_module_names`. O último evita que um projeto chamado `email` ou `csv` sombreie a
biblioteca padrão quando a raiz do projeto entra em `sys.path[0]`.

### Validação estática

`validate_project_structure` nunca importa código do projeto:

1. confere `_REQUIRED_ITEMS` (arquivos e diretórios obrigatórios);
2. `_parse_module` faz `ast.parse` do `main.py` e devolve o problema de leitura ou sintaxe;
3. `_step_names_in` percorre a árvore com `ast.walk`, coleta cada `ast.Attribute` cujo `value`
   é `ast.Name(id="steps")`, ordena por `(lineno, col_offset)` e remove repetições;
4. `_main_py_problems` acusa lista vazia, `on_error` e nomes inválidos;
5. para cada ambiente, `_check_run_function` procura o **último** `def run` no nível do módulo
   e conta `posonlyargs + args` (step: ≥ 1 ou `*args`; `on_error`: exatamente 1).

`find_step_names` é a mesma coleta, exposta para o `load_steps`. A validação estática e a carga
dinâmica (`workflow._import_step`, com `inspect.signature`) aplicam as mesmas regras: mantenha
as duas em sincronia.

## `logger.py`

### Estado

- `LoggerFactory` é um Singleton (`instance()` com `threading.Lock`). Guarda os ids dos sinks
  que adicionou (`_handler_ids`), o usuário padrão e o caminho-modelo do arquivo.
- Segredos ficam num `set` de módulo protegido por `_secrets_lock`.
- O `loguru.logger` global é o único logger: `get_logger()` sem `user` devolve o próprio
  `logger`; com `user`, `logger.bind(user=...)`.

### Ciclo

| Método | O que faz |
|---|---|
| `bootstrap()` | Uma vez por processo: `_prepare_process` (remove o handler padrão do loguru, id 0, e reconfigura `stdout`/`stderr` para UTF-8 no Windows), `logger.configure(extra={"user": ...}, patcher=_patch_record)` e um sink de console `INFO`. O CLI chama isso no início de `main()` |
| `configure(...)` | Remove os sinks da fábrica e recria: console (se `console=True`) e arquivo (se `logs_dir`), depois intercepta o `logging` padrão |
| `shutdown()` | `logger.complete()`: espera a fila do `enqueue=True` esvaziar |
| `reset()` | Remove sinks e interceptação, limpa segredos e volta ao estado inicial (testes) |

`_add_console` ignora o console quando `sys.stderr is None` (processos `pythonw`).
`_add_file_sink` cria o diretório (falha → `ConfigError`), roda `cleanup_old_logs` e adiciona o
sink com `rotation="00:00"`, `retention=_safe_retention`, `enqueue=True`, `backtrace=True`,
`diagnose=False` e `catch=True`.

### Patcher

`_patch_record` roda para todo registro, de qualquer sink:

1. `_mask_secrets(record["message"])`: substitui cada segredo (os mais longos primeiro, para não
   deixar pedaços de um segredo que contém outro) por `****`;
2. troca `\r\n`, `\n` e `\r` da mensagem por `\n` literal;
3. se o traceback da exceção (`logger.exception`, `logger.opt(exception=...)`) expõe um segredo,
   anexa à mensagem o traceback já mascarado e zera `record["exception"]` (`_masked_traceback`);
4. garante `extra["user"]` (o padrão da fábrica, se ausente ou vazio) e o sanitiza.

O passo 3 existe porque o loguru só formata a exceção dentro de cada sink, depois do patcher. O
texto vem do módulo `traceback` da biblioteca padrão, então perde dois detalhes do formato do
loguru: os frames acima do ponto de captura e as cores no console. Sem segredo exposto, o registro
não é alterado e o loguru formata a exceção normalmente. O mascaramento cobre também a forma que
`repr()` dá ao segredo (barras invertidas e aspas escapadas), usada por `KeyError`.

### Retenção e rotação

O nome do arquivo tem `{time:YYYY-MM-DD}`: na rotação, o loguru abre um arquivo novo em vez de
renomear o atual (renomear arquivo aberto falha no Windows). `_safe_retention` recebe a lista do
loguru e remove só os arquivos com `st_mtime` além de 180 dias, engolindo qualquer exceção.

### Interceptação do `logging`

`intercept_standard_logging` faz `logging.basicConfig(handlers=[InterceptHandler()], level=0,
force=True)` e define o nível dos loggers de `INTERCEPTED_LOGGERS`. O `InterceptHandler` segue o
algoritmo da documentação do loguru: sobe a pilha até sair de `logging/__init__.py` para que
`[arquivo.py] [linha]` apontem para quem chamou, e converte o nível pelo nome.

## `credentials.py`

- `Credential`: dataclass `frozen=True, slots=True`, `password` com `field(repr=False)` e
  `__str__` mascarado.
- `CredentialProvider`: `Protocol` `@runtime_checkable` com `get`, `set`, `delete`, `exists`.
- `WindowsCredentialProvider` importa `win32cred` e `pywintypes` no `__init__` (ADR-10). O
  `CredentialBlob` é decodificado como UTF-16-LE (como o `cmdkey` e o Painel de Controle
  gravam) com alternativa UTF-8. O erro Win32 `1168` (`ERROR_NOT_FOUND`) vira
  `CredentialNotFoundError` com o usuário atual e o comando de cadastro; os demais viram
  `CredentialError` com o `strerror`.
- `EnvCredentialProvider.env_names(target)` normaliza com `re.sub(r"[^A-Za-z0-9]", "_",
  target).upper()`.
- `_PROVIDERS` mapeia nome → fábrica. `memory` usa `_shared_memory_provider` (instância única
  por processo, para que `set` e `get` em chamadas diferentes enxerguem os mesmos dados).
- `_default_provider` (módulo) é o provider forçado por `set_default_provider`, que tem
  precedência sobre tudo.
- `get_credential` valida usuário e senha não vazios, chama `register_secret(password)` e loga.
  Nunca registre a senha antes do `register_secret`.

## `workflow.py`

### Carga dos steps

`load_steps(context)`:

1. `_ensure_import_root`: põe a raiz do projeto em `sys.path[0]` (se ausente) e chama
   `importlib.invalidate_caches()`;
2. `find_step_names(main.py)` (um `ConfigError` vira `StepLoadError`);
3. `_import_step(env, nome)` para cada nome válido (≠ `on_error`): `importlib.import_module(
   "workflows.<env>.<nome>")`, `run` chamável e assinatura por `inspect.signature` (o
   `_positional_parameters` conta `POSITIONAL_ONLY` e `POSITIONAL_OR_KEYWORD` e detecta
   `*args`);
4. `on_error` com `on_error=True` (exatamente 1 posicional), se o arquivo existir;
5. devolve `Steps(context, modules, on_error)`.

Qualquer `Exception` durante o import vira `StepLoadError` `Falha ao carregar step
'<módulo>': <Tipo>: <mensagem>` com `from exc`.

### `Steps` e `Step`

- `Steps` tem `__slots__` e nenhum atributo público: todo `steps.<nome>` passa por
  `__getattr__`, que rejeita nomes com `_` ou fora do padrão (`AttributeError`, para não
  quebrar ferramentas que inspecionam objetos), proíbe `on_error` (`ConfigError`) e devolve o
  `Step` do cache. Um nome não pré-carregado (acesso dinâmico) é importado na hora.
- `Step.run` registra início e fim. Na exceção, chama `Steps._record_failure(exc, nome)`, que
  guarda o par `(exceção, step)` só na primeira marcação, e relança.
- `Steps._failed_step_for(exc)` percorre `exc`, `__cause__`/`__context__`... (protegido contra
  ciclos) e devolve o primeiro step registrado. É isso que mantém o step de origem quando o
  `main.py` captura e relança outra exceção.

### `WorkflowRunner`

`run()` chama `orchestrate(context, steps)`:

- `SystemExit` com código `0`/`None`: sucesso; outro código: falha.
- Qualquer outra `BaseException` (inclusive `KeyboardInterrupt`): `_fail(exc)`.

`_fail` define o step (cadeia ou `orchestrate.__name__`), chama `_register_failure` (status por
`classify_error`, `context.error`, `context.failed_step` e o log conforme a categoria) e
`_run_on_error`. O `on_error` roda dentro de um `try/except BaseException`: a falha dele só é
registrada.

O `WorkflowResult.error_message` é `str(error)` ou, se vazio, o nome do tipo.

### `run_project`

1. `parse_run_args` (um erro de argumento encerra com `SystemExit(2)` do argparse, antes de
   qualquer log).
2. Preparação protegida: `get_settings`, ambiente, `ensure_runtime_dirs`, `setup_logging`,
   `intercept_standard_logging`. `RPA3003Error` devolve o código dela; `OSError` devolve `4`.
3. `ExecutionContext` e cabeçalho (`_log_header`).
4. `_execute`: `ProjectLock` + `load_steps` + `WorkflowRunner.run()`. Trata
   `ProjectLockedError` (WARNING, `5`, sem rodapé), `StepLoadError` (ERROR com traceback, `4`),
   `KeyboardInterrupt` fora do `orchestrate` (`130`) e qualquer outra exceção (classificada).
5. Rodapé e `shutdown_logging()` num `finally`.

### `ProjectLock`

- `_try_create`: `os.open(path, O_CREAT | O_EXCL | O_WRONLY)` e grava o JSON `{"pid",
  "create_time", "started_at", "user"}`.
- Se já existe: `_wait_owner` lê o JSON e `_owner_alive` confere `psutil.pid_exists` e o
  `create_time` (tolerância de 1 s). Vivo: `ProjectLockedError`. Obsoleto: remove, registra
  `Lock obsoleto removido` e tenta criar **uma** vez mais.
- Um arquivo sem JSON válido pode ser um lock recém-criado: entre o `os.open` e a gravação do
  JSON ele está vazio. Por isso `_wait_owner` relê por até ~1 s antes de considerá-lo obsoleto.
- `_remove_stale` relê o dono logo antes do `unlink`: se outro processo recuperou o lock primeiro,
  o arquivo já é dele e a resposta é `ProjectLockedError`. Se a remoção falhar 3 vezes (arquivo
  aberto por outro programa ou sem permissão), `RPASystemError`. Entre a releitura e o `unlink`
  ainda há uma janela de microssegundos, só para locks obsoletos; fechá-la exigiria um lock do
  sistema operacional no lugar do arquivo da ADR-07.
- `release` só remove o arquivo se o PID gravado for o atual, e nunca lança.
- `enabled=False` transforma tudo em no-op (`--allow-concurrent`).

### `retry`

Decorator com `functools.wraps` e `ParamSpec`. Valida `times >= 1` na decoração. A cada falha
de uma exceção em `exceptions` (exceto `BusinessError`, sempre propagada), registra o `WARNING`
e dorme `delay_s * backoff ** (tentativa - 1)`; na última tentativa, relança.

## `deploy.py`

### Plano

`plan_deploy`:

1. valida a estrutura, descartando os problemas que começam com `workflows/prd/` (o deploy vai
   corrigir `prd`); sobrando problemas, `InvalidProjectStructureError`;
2. `_list_files` faz `rglob` em cada ambiente, ignorando `IGNORED_DIR_NAMES` (em qualquer nível
   do caminho), `IGNORED_FILE_PATTERNS` (`fnmatch` no nome) e o `__init__.py` da raiz;
3. classifica a união dos caminhos com SHA-256 em blocos de 1 MiB: só em `dev` → `ADDED`;
   hashes diferentes → `MODIFIED`; iguais → `UNCHANGED`; só em `prd` → `REMOVED` com `prune`,
   senão `KEPT`.

O plano é imutável (`DeployPlan` frozen) e guarda os hashes, o que permite detectar mudança em
`dev` entre o plano e a aplicação.

### Aplicação

`apply_deploy` (veja o diagrama no PRD, §7.5.4):

```text
with ProjectLock(prd):
    log "Deploy iniciado"
    _verify_sources(plan)                   # hashes de dev ainda iguais? senão DeployError
    _build_staging(plan, staging)           # copytree(prd) + copy2 (ADDED/MODIFIED) + unlink (REMOVED)
    _rename(prd, backup_path)               # até 3 tentativas em PermissionError
    _rename(staging, prd)
    validate_project_structure(root)        # problema → rollback
    _write_manifest(backup_path, ...)       # deploy.json atômico
    backup=False → remove backup_path
    prune_backups(root)
    log "Deploy concluído"
finally: remove staging
```

`_rollback` roda em qualquer exceção entre o primeiro `_rename` e o fim da validação, inclusive
Ctrl+C: remove o `prd` novo (se a troca aconteceu) e renomeia o backup de volta. Ele descobre em
que ponto a troca parou olhando o disco (o `backup_path` existe?), porque um Ctrl+C pode chegar
entre o rename e a atribuição de uma variável de controle. O `DeployError` final cita o erro
original e encadeia a causa; `KeyboardInterrupt` e `SystemExit` são relançadas como vieram, com um
`WARNING` `Deploy interrompido; workflows/prd restaurado`. Um processo morto à força (queda de
energia, `taskkill /F`) não executa o rollback: nesse caso, restaure o backup à mão.

`_new_backup_path` usa `prd_<AAAAMMDD-HHMMSS>` e acrescenta `_2`, `_3`... se já existir (dois
deploys no mesmo segundo). `list_backups` considera os diretórios `prd_*` de `.deploy_backups/`
e os ordena por `(timestamp, sufixo)` decrescente, com `_BACKUP_NAME_PATTERN`. Diretórios sem o
prefixo `prd_` são ignorados e nunca removidos pela poda; um `prd_*` fora do padrão entra na
ordenação pelo próprio nome (e pode ser podado).

## Onde mexer com cuidado

| Ponto | Por quê |
|---|---|
| Formato do log, mensagens de cabeçalho, rodapé e step | São literais do PRD, validados por regex e por testes E2E; ferramentas de monitoramento podem depender deles |
| `_patch_record` | Roda em todo registro: performance (≤ 1 ms por chamada, teste de performance) e segurança |
| `find_step_names` e `_check_run_function` × `_import_step` | Precisam aplicar as mesmas regras |
| Ordem de imports dentro do `core` | Ciclos quebram o import do pacote inteiro |
| `ProjectLock` | Uma regressão permite execuções paralelas em produção |
| `apply_deploy` | Qualquer falha entre os dois `rename` precisa terminar com o `prd` anterior no lugar |
