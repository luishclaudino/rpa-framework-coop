# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Fonte da verdade: `PRD_claude.md`

O repositório implementa o framework RPA `rpa_3003` a partir do `PRD_claude.md`, que é **normativo**:
- **Semântica:** DEVE/NÃO DEVE seguem a RFC 2119.
- **Contrato público:** toda assinatura Python do PRD é contrato (nomes, parâmetros, tipos, defaults e exceções exatos).
- **Textos literais:** mensagens entre aspas no PRD devem ser copiadas sem alteração.

Antes de implementar um módulo, leia a seção dele em §8 e os RFs/critérios citados na sprint.

- **Ordem de trabalho:** siga as sprints de §13.2 e, dentro de cada uma, a ordem dos itens. As Sprints 0 (fundação), 1 (core), 2 (utils), 3 (bots), 4 (CLI) e 5 (templates) estão concluídas; a próxima é a Sprint 6 (testes, consolidação e gates finais).
- **Ao finalizar uma sprint:** depois de verificar a Definition of Done (gates rodados e aprovados), marque os itens da sprint como feitos no `PRD_claude.md` (§13.2), trocando `- [ ]` por `- [x]`. Marque só o que foi de fato entregue e verificado; um item pendente ou com DoD falhando fica desmarcado e deve ser relatado.
- **Testes:** cada item de código é entregue com seus testes de unidade na mesma sprint, na estrutura de §12.3, e cada arquivo de teste cobre os casos mínimos de §12.6.
- **Arquivos novos:** nenhum arquivo fora da árvore de §7.1 sem registrar a justificativa na seção "Como estender" do `README.md`.
- **Decisões já tomadas:** as premissas P-01 a P-36 (§1.5) resolvem ambiguidades e valem como requisito. Os ADRs ficam em §7.3.
- **Mapa útil do PRD:**
  - §5: RFs com critérios de aceitação.
  - §8: API de cada arquivo.
  - §9: CLI e códigos de saída.
  - §10: logging.
  - §11: conteúdo exato do template.
  - §12: testes.

## Ambiente e comandos

O alvo é **Python 3.12+** no Windows. Esta máquina tem apenas o Python 3.14 instalado. Para validar o DoD em 3.12, crie um interpretador isolado com `uv`, apontando `UV_PYTHON_INSTALL_DIR`/`UV_CACHE_DIR` para um diretório temporário:

```powershell
pip install uv
uv python install 3.12 --no-bin
& (uv python find 3.12 --managed-python) -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
```

No Python 3.14, o Controle de Aplicativos do Windows bloqueia o `librt.internal` (dependência binária do mypy 2.x, build cp314). Por isso o `mypy` quebra com "DLL load failed". Rode o mypy no venv 3.12 ou fixe `librt==0.16.0` no venv 3.14.

Gates de qualidade (§12.8), obrigatórios ao fim de cada sprint:

```powershell
ruff check rpa_3003 tests
ruff format --check rpa_3003 tests
mypy                      # usa [tool.mypy] do pyproject: --strict sobre o pacote rpa_3003
pytest                    # suíte completa com cobertura (fail-under 85)
```

O `addopts` do pytest já inclui `--cov ... --cov-fail-under=85` e `-m 'not integration and not gui'`. Ao rodar subconjuntos, use `--no-cov`, senão a cobertura parcial reprova a execução:

```powershell
pytest --no-cov tests/unit/core                                       # gate parcial de uma sprint
pytest --no-cov tests/unit/core/test_config.py::test_nome -vv         # um teste
pytest --no-cov -m integration                                        # navegador real / Credential Manager
pytest --no-cov -m gui                                                # requer sessão desktop interativa
coverage report --include="rpa_3003/core/*" --fail-under=90           # mínimos por pacote em §12.4
```

Empacotamento: o `MANIFEST.in` põe os `requirements*.txt` (lidos pelo `setup.py`) e o template no sdist. O `setup.py` usa `find_namespace_packages` (os diretórios do template não têm `__init__.py`) e `exclude_package_data` para `*.py[cod]`. Depois de mexer nele, rode `python -m build` e confira se a wheel tem os 19 arquivos de `templates/example/` e nenhum `.pyc`.

O E2E (`tests/e2e/test_create_and_run.py`) roda o CLI, o `main.py` e o pytest do projeto gerado em subprocessos (~15 s). O teste de `ruff` do projeto gerado chama `python -m ruff --config pyproject.toml`; os únicos diagnósticos aceitos são os I001 dos blocos com `import global_vars`/`from main import orchestrate` (§11.4.4).

## Arquitetura (visão geral)

**Camadas com dependência estritamente descendente (ADR-01):** `cli` → `templates`/`bots` → `utils` → `core`.
- `core` nunca importa as camadas acima.
- Dentro de `core`, a ordem é `exceptions` ← `config` ← `logger` ← `credentials` ← `workflow` ← `deploy`. Cada módulo importa só os anteriores, e `logger` não importa `config`.
- `utils` importa apenas `core` e outros `utils`. Exceções permitidas: qualquer util pode importar `filesystem_utils`, e `pdf_utils` pode importar `images_utils`.
- `rpa_3003/testing.py` importa somente `core`.

**Imports preguiçosos (ADR-10, RNF-003):**
- `rpa_3003/__init__.py`, `utils/__init__.py` e `bots/__init__.py` usam `__getattr__` de módulo (PEP 562).
- `import rpa_3003` deve levar ≤ 1 s e não pode carregar selenium, cv2, pyautogui, pdfplumber, reportlab, PIL, pypdf nem cryptography. Os testes verificam isso por `sys.modules`.
- Dependências exclusivas de Windows (`pywin32`, `pywinauto`) são importadas dentro das funções que as usam, para que o pacote importe em Linux (CI de unidade).

**Fluxo de execução de um robô:**
1. `rpa3003 run <proj> --env prd` valida a estrutura **só do ambiente efetivo** (`validate_project_structure(root, env=...)`) e chama `sys.executable -X utf8 main.py` em **subprocesso**, o que isola o pacote `workflows` entre projetos.
2. O `main.py` do projeto define `orchestrate(context, steps)` e chama `run_project(root, orchestrate, argv)` em `core/workflow.py`, que faz:
   - parse de args → `setup_logging`;
   - `ProjectLock` (arquivo com PID, um por projeto+env; código 5 se ocupado);
   - `load_steps(context)`: falha rápida. Descobre os steps lendo os acessos `steps.<nome>` do `main.py` por `ast` (`find_step_names`, em `core/config.py`) e importa `workflows.<env>.<nome>` e o `on_error.py` antes de qualquer step rodar, com a raiz do projeto em `sys.path[0]`. Step ausente ou quebrado → código 4.
   - `WorkflowRunner(context, orchestrate, steps).run()`.
3. Steps (P-28, P-37) são **módulos de nome livre** (`^[a-z][a-z0-9_]*$`) com `run(context, ...) -> Any`, não classes:
   - o contexto é sempre o primeiro argumento, passado explicitamente;
   - os dados passam de um step para o outro pelo retorno e pelos parâmetros, repassados no `orchestrate` (`registros = steps.chama_api.run(context)`);
   - `context.shared` fica para recursos de vida longa (navegador);
   - `steps.<nome>` é um Proxy (`Step`) que registra início, fim, duração e o step de origem da falha.
4. Não há step final obrigatório. O único nome fixo é o `workflows/<env>/on_error.py` (P-38), opcional, com `run(context)`:
   - o runner o chama **só** quando uma exceção sai do `orchestrate`;
   - uma falha dentro dele não mascara o erro original;
   - `failed_step` é o step de origem (inclusive via `raise ... from exc`) ou o nome da função de orquestração.
5. O `main.py` é compartilhado por `dev` e `prd`: um step novo chamado nele faz `--env prd` sair com 4 até o `deploy`.
6. O código de saída vem do `exit_code` (ClassVar) da hierarquia de exceções (§8.1.5), mapeado conforme §9.4:
   - `BusinessError`: código 3, sem retentativa;
   - `RPASystemError`: código 1, retentável por `retry`;
   - `ConfigError`/`CredentialError`: código 4;
   - `ProjectLockedError`: código 5.

**Ambientes:**
- Precedência de seleção: `--env` > `RPA3003_ENV` > `dev`. Produção nunca é implícita.
- `dev` e `prd` são cópias físicas em `workflows/dev` e `workflows/prd`.
- `prd` só muda via `rpa3003 deploy` (`core/deploy.py`), que funciona assim:
  - calcula um plano por SHA-256;
  - monta um staging e troca os diretórios com `os.rename`;
  - grava backup em `.deploy_backups/` (10 mais recentes) e faz rollback em caso de falha;
  - usa o **mesmo lock** de `prd` do `run_project`.

**Logging (ADR-02/03, §10):**
- `LoggerFactory` é um Singleton sobre o `loguru.logger` global.
- Formato fixo, validado por regex nos testes: `[YYYY-MM-DD HH:MM:SS] [LEVEL] [arquivo.py] [linha] [user] mensagem`. Mensagens ficam numa linha só, com `\n` literal.
- Arquivo: `projects/<nome>/logs/<nome>_YYYY-MM-DD.log`. A rotação abre um arquivo novo (nunca renomeia, por causa do lock de arquivo do Windows). A retenção é fixa em 180 dias, com `enqueue=True`.
- Comandos do CLI que não executam projeto registram só no console.

**Configuração e credenciais:**
- O framework usa `pydantic-settings` com prefixo `RPA3003_` (`ENV`, `PROJECTS_DIR`, `DRIVERS_DIR`, `CREDENTIAL_PROVIDER`, `LOG_LEVEL`...).
- O projeto se configura só em `global_vars.py` (dataclass `EnvSettings`), sem `.ini`/`.env`.
- Credenciais seguem o Strategy `CredentialProvider`, com os providers Windows (`win32cred`, `CRED_TYPE_GENERIC`), Env e Memory. O target segue `rpa3003/<projeto>/<env>/<alias>`.

**Templates:**
- `rpa_3003/templates/<nome>/` contém `template.json` e os arquivos do template.
- Arquivos `.tpl` são renderizados com `string.Template` (só `${var}`) e perdem o sufixo; os demais são copiados byte a byte.
- O scaffold lê via `importlib.resources` e cria o projeto de forma transacional (staging + `os.replace`).
- O conteúdo exato do template `example` está em §11.3.

## Convenções de código (§7.7, P-01, RNF-006)

- **Idioma:** identificadores em inglês. Docstrings (estilo Google), mensagens de log, de exceção e saídas do CLI em **português do Brasil**.
- **Cabeçalho de módulo:** docstring, linha em branco (exigida pelo `ruff format`) e depois `from __future__ import annotations`.
- **`__all__`:** cada módulo define `__all__` exatamente com os símbolos públicos listados em §8.
- **Caminhos:** parâmetros de caminho usam o alias `StrPath` de `core/config.py` e são convertidos com `Path(...)`. Use `pathlib`, nunca `/` fixo.
- **Tipos auxiliares:** constantes com `Final`, enums com `StrEnum` e dataclasses com `slots=True` (mais `frozen=True` quando imutáveis).
- **Exceções de terceiros:** sempre encapsuladas (`except OSError as exc: raise FileOperationError(...) from exc`).
- **Logger e `print`:** cada módulo faz `log = get_logger()` no nível de módulo. `print` só é permitido nos handlers do `cli.py`.
- **Lint e tipos:** `mypy --strict` e o conjunto do ruff `E,F,W,I,N,UP,B,S,SIM,PTH,RUF,ANN` (linha 100). Quando uma assinatura contratual do PRD conflitar com o lint (por exemplo, `-> Any` em `__getattr__` → ANN401), mantenha a assinatura e use `# noqa: <regra>` com o motivo.
- **Segurança:** nenhuma senha em código, log, exceção ou argumento de CLI. `Credential.__repr__` é mascarado e o logger mascara segredos.
- **Arquivos e encoding:** escritas do framework são atômicas (arquivo temporário + `os.replace`, com retentativas para `PermissionError`). Tudo em UTF-8, e subprocessos rodam com `-X utf8`.
