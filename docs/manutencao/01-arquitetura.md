# Arquitetura

Visão do framework para quem vai mantê-lo ou estendê-lo. As decisões completas, com contexto e
trade-offs, estão no `PRD_claude.md` (§7.3, ADR-01 a ADR-14), que é normativo: este documento
resume e aponta onde cada coisa está no código.

## O repositório

```text
rpa-framework-coop/
├── rpa_3003/                  # o pacote
│   ├── __init__.py            # __version__, verificação do Python (≥ 3.12), exports preguiçosos
│   ├── __main__.py            # python -m rpa_3003
│   ├── cli.py                 # CLI (argparse): um handler _cmd_<nome> por comando
│   ├── testing.py             # ajudantes de teste para os projetos (rpa3003 test)
│   ├── core/                  # exceptions, config, logger, credentials, workflow, deploy
│   ├── utils/                 # 10 módulos *_utils, funções puras
│   ├── bots/                  # browser_selenium.py, desktop_bot.py
│   └── templates/             # scaffold.py + example/ (template.json e arquivos .tpl)
├── projects/                  # projetos RPA (só .gitkeep no repositório)
├── tests/                     # unit/, integration/, e2e/, performance/ + conftest.py
├── docs/                      # esta documentação
├── PRD_claude.md              # especificação normativa
├── CLAUDE.md                  # guia para agentes de código
├── README.md                  # 15 seções exigidas pelo PRD (§8.6.4)
├── setup.py                   # metadados do pacote (versão lida de rpa_3003/__init__.py)
├── pyproject.toml             # build-system, pytest, coverage, mypy, ruff
├── MANIFEST.in                # requirements*.txt e template no sdist
├── requirements.txt           # dependências de runtime
└── requirements-dev.txt       # dependências de desenvolvimento
```

A árvore obrigatória é a de §7.1.1 do PRD. Arquivos fora dela exigem justificativa no
`README.md`, seção 14, tabela "Arquivos adicionados fora de §7.1 / §12.3".

## Camadas (ADR-01)

```mermaid
flowchart TD
    cli["cli.py"] --> templates["templates/"]
    cli --> bots["bots/"]
    cli --> core
    templates --> core
    bots --> utils["utils/"]
    bots --> core
    utils --> core["core/"]
    testing["testing.py"] --> core
```

Regras (dependência estritamente descendente):

- `core` nunca importa `utils`, `bots`, `templates` nem `cli`.
- Dentro de `core`: `exceptions` ← `config` ← `logger` ← `credentials` ← `workflow` ←
  `deploy`. Cada módulo só importa os anteriores, e `logger` **não** importa `config`.
- `utils` importa só `core` e outros `utils`, com duas exceções permitidas: qualquer util pode
  importar `filesystem_utils`, e `pdf_utils` pode importar `images_utils`. (Por isso `json_utils`
  e `csv_utils` não reutilizam `txt_utils`.)
- `bots` importa `core` e `utils`.
- `testing.py` importa só `core`.

Os testes `tests/unit/utils/test_utils_init.py` e `tests/unit/bots/test_bots_init.py` verificam
as camadas de `utils` e `bots` por `ast`. A ordem interna do `core` não tem teste automático:
confira-a na revisão.

O preço das camadas é alguma duplicação pequena (o `logger` cria o próprio diretório em vez de
usar `filesystem_utils.ensure_dir`; o `core.deploy` faz cópias com `shutil`).

## Mapa dos módulos

| Módulo | Responsabilidade | Padrões |
|---|---|---|
| `core/exceptions.py` | Hierarquia única, com `exit_code` por categoria e `context` estruturado | Hierarquia de exceções |
| `core/config.py` | `Environment`, `FrameworkSettings` (`RPA3003_*`), `ProjectPaths`, nome de projeto, validação estrutural por `ast` | Singleton (cache), Value Object |
| `core/logger.py` | Sinks do `loguru` global, formato, rotação, retenção, mascaramento, interceptação do `logging` | Singleton, Facade |
| `core/credentials.py` | `Credential`, providers Windows/Env/Memory, resolução do provider | Strategy, Factory Method |
| `core/workflow.py` | `run_project`, `ExecutionContext`, `Steps`/`Step`, `load_steps`, `WorkflowRunner`, `ProjectLock`, `retry` | Context Object, Proxy, Decorator, RAII |
| `core/deploy.py` | Plano por hash, staging, troca de diretórios, backup, rollback | Command/Plan, Unit of Work, Memento |
| `utils/*_utils.py` | Funções puras sobre a biblioteca padrão e terceiros | Facade |
| `bots/browser_selenium.py` | `Browser`, `BrowserOptions`, `DriverFactory`, builders | Facade, Factory com registro, Strategy |
| `bots/desktop_bot.py` | `DesktopBot`, `Match` | Facade, Context Manager |
| `templates/scaffold.py` | Descoberta de templates e criação transacional de projetos | Template, Unit of Work |
| `testing.py` | Contexto de teste isolado, credenciais em memória, limpeza de estado | Test Fixture |
| `cli.py` | Parser e handlers | Command |

## Decisões (resumo dos ADRs)

| ADR | Decisão | Consequência para a manutenção |
|---|---|---|
| 01 | Camadas descendentes | Antes de adicionar um import, confira a direção |
| 02 | `LoggerFactory` Singleton sobre o `loguru.logger` global; usuário padrão via `logger.configure(extra=...)` | Módulos fazem `log = get_logger()` no import e herdam o usuário configurado depois. Estado global: testes precisam de `reset()` |
| 03 | Arquivo com data no nome (rotação abre arquivo novo), retenção por função própria, `enqueue=True` | Nunca renomear logs (lock de arquivo no Windows) |
| 04 | Orquestração explícita no `main.py`; steps são módulos com `run(context, ...)`; descoberta estática de `steps.<nome>` | O ciclo de vida (logs, falha, códigos) é do framework; a ordem é do projeto |
| 05 | `dev`/`prd` como cópias físicas, importadas dinamicamente; um subprocesso por execução | O pacote `workflows` é único por processo: não rode dois projetos no mesmo interpretador |
| 06 | `Browser` (Facade) + `DriverFactory` (registro) + `DriverBuilder` (Strategy) | Navegador novo = builder registrado |
| 07 | Lock por `O_CREAT \| O_EXCL` com PID e horário de criação do processo | Locks obsoletos se recuperam sozinhos |
| 08 | `CredentialProvider` (Protocol) | Cofre novo = provider novo |
| 09 | `pydantic-settings` para o framework; dataclass em `global_vars.py` para o projeto | Configuração de projeto passa por revisão de código |
| 10 | Imports preguiçosos (PEP 562) e imports de Windows dentro das funções | `import rpa_3003` ≤ 1 s e o pacote importa em Linux |
| 11 | `argparse` e `string.Template` | Sem dependências extras no CLI e no scaffold |
| 12 | `BusinessError` (3, nunca retentada) × `RPASystemError` (1, retentável) | Toda exceção nova escolhe um dos lados |
| 13 | Deploy por staging + `os.rename` + backup + rollback, sob o lock de `prd` | Deploy e execução em `prd` são mutuamente exclusivos |
| 14 | Testes por projeto com `pytest.ini` próprio e ambiente por `RPA3003_ENV` | Os mesmos testes validam `dev` e `prd` |

## Fluxo de uma execução

```mermaid
sequenceDiagram
    participant U as Usuário/Agendador
    participant CLI as cli.py
    participant M as main.py (subprocesso)
    participant W as core.workflow
    participant S as workflows/<env>
    U->>CLI: rpa3003 run proj --env prd
    CLI->>CLI: validate_project_structure(root, env=prd)
    CLI->>M: python -X utf8 main.py --env prd
    M->>W: run_project(root, orchestrate, argv)
    W->>W: parse_run_args, setup_logging, ExecutionContext, cabeçalho
    W->>W: ProjectLock.acquire()
    W->>S: load_steps: import workflows.prd.<cada step> e on_error
    W->>M: WorkflowRunner.run(): orchestrate(context, steps)
    M->>S: steps.a.run(context) → steps.b.run(context, dados)
    W->>S: on_error.run(context) (só se uma exceção sair de orchestrate)
    W->>W: rodapé, release do lock, shutdown_logging
    W-->>CLI: código de saída
    CLI-->>U: código de saída
```

Os diagramas completos (visão geral, classes do navegador, deploy) estão no PRD, §7.5.

## Invariantes

Propriedades que o código atual garante e que uma mudança não pode quebrar sem decisão explícita
(e atualização do PRD):

1. **Produção nunca é implícita.** Sem `--env prd` ou `RPA3003_ENV=prd`, tudo roda em `dev`.
2. **Falha rápida.** Nenhum step roda se algum step chamado no `main.py` (ou o `on_error`) não
   importa ou não tem `run` válido.
3. **Códigos de saída fixos** (§9.4): `0`, `1`, `2`, `3`, `4`, `5`, `130`, derivados de
   `exit_code`.
4. **`on_error` só na falha**, e uma falha nele nunca mascara o erro original.
5. **Formato de log fixo**, uma linha por registro (exceto o traceback anexado), validado por
   regex nos testes.
6. **Nenhuma senha** em código, log, mensagem de exceção ou argumento de CLI.
7. **Escritas atômicas** (temporário + `os.replace`) em tudo que o framework grava.
8. **`import rpa_3003` leve**: ≤ 1 s, sem carregar `selenium`, `cv2`, `pyautogui`,
   `pdfplumber`, `reportlab`, `PIL`, `pypdf` nem `cryptography`.
9. **Pacote importável fora do Windows**: `pywin32` e `pywinauto` só dentro das funções.
10. **`dev` e `prd` do template idênticos byte a byte**.
11. **Deploy e execução em `prd` mutuamente exclusivos** (mesmo lock).
12. **Projetos gerados passam no `ruff`** (só `I001` nos blocos de `import global_vars` e
    `from main import orchestrate`, §11.4.4).

## Estado global e processos

O framework tem quatro pontos de estado global por processo, todos restaurados pelos testes:

| Estado | Onde | Como restaurar |
|---|---|---|
| Sinks e usuário do `loguru` | `LoggerFactory` | `LoggerFactory.instance().reset()` |
| Configuração `RPA3003_*` | `get_settings()` (cache) | `reset_settings_cache()` |
| Provider padrão e segredos | `credentials`, `logger` | `set_default_provider(None)`, `clear_secrets()` |
| Módulos do projeto | `sys.modules["global_vars"]`, `workflows*`, `sys.path[0]` | `rpa_3003.testing.reset_test_state()` |
| Registro de navegadores | `DriverFactory` | Restaurado pela fixture `reset_framework_state` dos testes |

Por causa desse estado (e do pacote `workflows`, único por processo), o CLI executa cada projeto
num subprocesso. Código que precisar disparar projetos deve fazer o mesmo.
