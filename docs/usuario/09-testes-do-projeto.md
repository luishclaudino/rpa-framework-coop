# Testes do projeto

Cada projeto gerado tem uma pasta `tests/` com pytest configurado e ajudantes do módulo
`rpa_3003.testing`. Os testes rodam sem navegador, sem credenciais reais e sem tocar nas pastas
`logs/` e `data/` do projeto.

## Executando

```powershell
rpa3003 test conciliacao_bancaria                       # steps de dev
rpa3003 test conciliacao_bancaria --env prd             # os mesmos testes contra os steps de prd
rpa3003 test conciliacao_bancaria -- -k relatorio -vv   # argumentos após -- vão para o pytest
rpa3003 test conciliacao_bancaria -- tests/test_steps.py::test_full_workflow_succeeds
```

- O comando roda `python -X utf8 -m pytest` num subprocesso, com a pasta do projeto como
  diretório de trabalho e `RPA3003_ENV=<env>`.
- Se os argumentos extras escolherem arquivos ou testes, só eles rodam; senão, a pasta `tests/`
  inteira.
- O código de saída é o do pytest (`0` passou, `1` houve falhas, `5` nenhum teste coletado...).
- Exige o pytest: sem ele, `pytest não instalado. Instale com: pip install "rpa-3003[test]"`
  (código `4`). Um projeto sem `tests/` encerra com código `4`.
- Também funciona direto: `cd projects\conciliacao_bancaria` e `python -m pytest tests`
  (defina `RPA3003_ENV=prd` para testar `prd`).

Rodar os testes com `--env prd` antes de cada deploy confirma que `main.py` e `global_vars.py`
(compartilhados) continuam compatíveis com os steps que estão em produção.

## O que vem no template

```text
tests/
├── conftest.py           # fixtures (abaixo)
├── pytest.ini            # testpaths, markers integration e gui, -m "not integration and not gui"
├── test_global_vars.py   # 6 testes de configuração
├── test_steps.py         # 2 testes: um step isolado e o workflow completo
└── fixtures/             # arquivos de entrada dos testes
```

### Fixtures do `conftest.py`

| Fixture | Devolve |
|---|---|
| `project_root` | Raiz do projeto |
| `fixtures_dir` | `tests/fixtures` |
| `project_env` | Ambiente sob teste: `RPA3003_ENV` (definido por `rpa3003 test --env`) ou `dev` |
| `context` | `ExecutionContext` isolado: `logs/` e `data/` dentro do `tmp_path` do pytest, log em `DEBUG` sem console, usuário `teste` |
| `step` | Função que importa um step ou módulo auxiliar do ambiente sob teste: `step("gera_relatorio")` |
| `credentials` | `MemoryCredentialProvider` ativo durante o teste: o Gerenciador de Credenciais real nunca é acessado |
| `_isolate_framework_state` (automática) | Ao fim de cada teste, desfaz logger, configuração, provider, segredos e os módulos `global_vars`/`workflows` importados |

## Padrões de teste

### Um step isolado

`step(nome)` devolve o **módulo** (sem o proxy `Step`): chame `run` diretamente, com os
argumentos que o `orchestrate` passaria.

```python
def test_concilia_lancamentos_aponta_divergencias(
    context: ExecutionContext, step: Callable[[str], ModuleType], fixtures_dir: Path
) -> None:
    extrato = fixtures_dir / "extrato_divergente.csv"

    resultado = step("concilia_lancamentos").run(context, extrato)

    assert len(resultado.divergentes) == 2
```

### Regras puras (módulos auxiliares)

Funções sem efeito colateral são as mais fáceis de testar e devem concentrar a lógica de negócio:

```python
def test_para_decimal_aceita_formato_brasileiro(step: Callable[[str], ModuleType]) -> None:
    regras = step("regras")
    assert regras.para_decimal("1.234,56") == Decimal("1234.56")
```

### Erros de negócio

```python
def test_extrato_vazio_e_erro_de_negocio(context: ExecutionContext,
                                         step: Callable[[str], ModuleType],
                                         fixtures_dir: Path) -> None:
    with pytest.raises(BusinessError, match="sem lançamentos"):
        step("concilia_lancamentos").run(context, fixtures_dir / "extrato_vazio.csv")
```

### Credenciais

```python
def test_login_usa_credencial_do_ambiente(credentials: MemoryCredentialProvider,
                                          context: ExecutionContext) -> None:
    target = global_vars.CREDENTIAL_TARGETS[context.env]["PORTAL_BANCO"]
    credentials.set(target, "usuario_teste", "senha_teste")
    ...
```

Para outros cenários, `use_memory_credentials({"<target>": ("usuario", "senha")})` é o
gerenciador de contexto equivalente.

### Workflow completo

`run_test_workflow` executa o `orchestrate` real com o runner do framework (carga dos steps,
classificação de erros e `on_error`), mas sem lock e com as pastas de execução no `tmp_path`:

```python
from main import orchestrate
from rpa_3003.testing import read_test_logs, run_test_workflow

def test_full_workflow_succeeds(project_root: Path, project_env: Environment,
                                tmp_path: Path) -> None:
    result = run_test_workflow(project_root, orchestrate, runtime_dir=tmp_path, env=project_env)
    assert result.status is RunStatus.SUCCESS
    assert result.exit_code == 0
```

`WorkflowResult` tem `status`, `run_id`, `env`, `started_at`, `finished_at`, `failed_step`,
`error_message`, `duration_seconds` e `exit_code`. Para verificar o que foi registrado, construa o
contexto com `build_test_context` e leia as linhas com `read_test_logs(context)`, que encerra o
logging antes de ler os arquivos.

Num robô que acessa sistemas externos, o workflow completo precisa de substitutos para eles. Use
`monkeypatch` para trocar as funções que tocam o mundo externo:

```python
def test_workflow_sem_portal(monkeypatch: pytest.MonkeyPatch, project_root: Path,
                             project_env: Environment, tmp_path: Path, fixtures_dir: Path,
                             step: Callable[[str], ModuleType]) -> None:
    baixa_extrato = step("baixa_extrato")

    def extrato_local(context: ExecutionContext) -> Path:
        destino = context.paths.input / "extrato.csv"
        shutil.copy(fixtures_dir / "extrato_ok.csv", destino)
        return destino

    monkeypatch.setattr(baixa_extrato, "run", extrato_local)
    monkeypatch.setattr(step("envia_notificacao"), "run", lambda context, *args: None)

    result = run_test_workflow(project_root, orchestrate, runtime_dir=tmp_path, env=project_env)
    assert result.exit_code == 0
```

O `monkeypatch` funciona porque o runner usa os mesmos módulos já importados por `step(...)`.

### Testes com navegador, desktop ou credenciais reais

Marque-os para que fiquem fora da execução padrão:

```python
@pytest.mark.integration
def test_login_real_no_portal(...) -> None: ...

@pytest.mark.gui
def test_tela_do_erp(...) -> None: ...
```

O `pytest.ini` do projeto exclui `integration` e `gui` por padrão (`-m "not integration and not
gui"`). Para rodá-los: `rpa3003 test <proj> -- -m integration`. Testes `gui` exigem sessão de
desktop interativa e movem o mouse e o teclado de verdade.

## API de `rpa_3003.testing`

| Símbolo | Descrição |
|---|---|
| `TEST_USER` | `"teste"`, usuário padrão dos contextos de teste |
| `prepare_project_imports(project_root) -> Path` | Põe a raiz do projeto em `sys.path[0]` (permite `import global_vars`, `main` e `workflows...`) |
| `env_from_environment(default=Environment.DEV)` | Ambiente de `RPA3003_ENV`, ou o padrão |
| `build_test_context(project_root, *, runtime_dir, env=DEV, user=TEST_USER, extra_args=None, shared=None, log_level="DEBUG")` | Contexto com `logs` e `data/*` dentro de `runtime_dir`; log só em arquivo |
| `load_step(project_root, env, name) -> ModuleType` | Importa `workflows.<env>.<name>`; falha: `StepLoadError` |
| `run_test_workflow(project_root, orchestrate, *, runtime_dir, env=DEV, user=TEST_USER, extra_args=None) -> WorkflowResult` | Workflow completo, sem lock |
| `use_memory_credentials(initial=None)` | Gerenciador de contexto com um `MemoryCredentialProvider` como provider padrão |
| `read_test_logs(context) -> list[str]` | Encerra o logging e devolve as linhas dos `.log` do contexto |
| `reset_test_state()` | Restaura o estado global do framework e remove `global_vars`/`workflows` de `sys.modules` |

## Cuidados

- Monte caminhos a partir de `context.paths` nos steps: assim os testes gravam no `tmp_path`, não
  nas pastas reais.
- Nada de efeito colateral no import de `global_vars.py` ou dos steps (abrir navegador, ler
  credencial, ler arquivo).
- Testes de `dev` e `prd` usam os mesmos arquivos de teste. Enquanto um step novo não for
  promovido, `rpa3003 test --env prd` falha nos testes que o usam; isso é esperado e indica o que
  ainda falta no deploy.
- Não aponte testes para sistemas de produção, nem com `integration`.
