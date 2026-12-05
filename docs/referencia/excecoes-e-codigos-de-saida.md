# Exceções e códigos de saída

Todas as exceções do framework estão em `rpa_3003.core.exceptions` e derivam de `RPA3003Error`.
Cada classe carrega o código de saída da sua categoria no atributo de classe `exit_code`, herdado
pelas subclasses.

## Hierarquia

```text
RPA3003Error (exit_code = 1)
├── ConfigError (4) .................... configuração, estrutura de projeto, template
│   ├── InvalidProjectNameError
│   ├── ProjectNotFoundError
│   ├── ProjectAlreadyExistsError
│   ├── InvalidProjectStructureError ... atributo `problems: list[str]`
│   ├── TemplateNotFoundError
│   └── StepLoadError ................. step que não importa ou sem `run` válido
├── CredentialError (4)
│   └── CredentialNotFoundError
├── ProjectLockedError (5) ............. lock de instância única ocupado
├── BusinessError (3) .................. regra de negócio; nunca retentada
└── RPASystemError (1) ................. falha técnica; retentável por `retry`
    ├── DeployError
    ├── BrowserError
    │   ├── BrowserNotSupportedError
    │   ├── DriverInitializationError
    │   ├── ElementNotFoundError
    │   ├── BrowserTimeoutError
    │   └── DownloadTimeoutError
    ├── DesktopError
    │   ├── ImageNotFoundError
    │   └── WindowNotFoundError
    └── UtilsError
        ├── FileOperationError ......... filesystem_utils e operações de arquivo dos demais
        ├── TextFileError .............. txt_utils
        ├── JsonError .................. json_utils
        ├── CsvError ................... csv_utils
        ├── ArchiveError ............... archive_utils
        │   └── UnsafeArchiveError
        ├── DateParseError ............. calendar_utils
        ├── CryptoError ................ crypt_utils
        ├── EmailError ................. email_utils
        ├── ImageProcessingError ....... images_utils
        └── PdfError ................... pdf_utils
```

## `RPA3003Error`

```python
class RPA3003Error(Exception):
    exit_code: ClassVar[int] = 1

    def __init__(self, message: str, *, context: Mapping[str, Any] | None = None) -> None: ...
```

| Atributo | Descrição |
|---|---|
| `message` | Mensagem em português, sem dados sensíveis |
| `context` | Dicionário com dados estruturados adicionais (nunca senhas) |
| `exit_code` | Código de saída da categoria (atributo de classe) |

`str(exc)` devolve a mensagem, ou `mensagem (chave='valor', ...)` quando há contexto:

```python
raise BusinessError("Cliente bloqueado", context={"cnpj": "12345678000190"})
# Cliente bloqueado (cnpj='12345678000190')
```

`InvalidProjectStructureError(message, problems)` tem a assinatura própria e guarda a lista em
`problems` (o contexto recebe `problemas=<quantidade>`).

## Classificação de uma execução

Quando uma exceção sai do `orchestrate`, `classify_error` (em `core/workflow.py`) define o
status, e `EXIT_CODES` o código:

| Exceção | `RunStatus` | Código |
|---|---|---|
| (nenhuma) | `SUCCESS` (`"success"`) | `0` |
| `BusinessError` e subclasses | `BUSINESS_ERROR` (`"business_error"`) | `3` |
| `ConfigError`, `CredentialError` e subclasses | `CONFIG_ERROR` (`"config_error"`) | `4` |
| `KeyboardInterrupt` | `INTERRUPTED` (`"interrupted"`) | `130` |
| Qualquer outra (inclusive `RPASystemError`, `ProjectLockedError` lançada por código do projeto, exceções da biblioteca padrão e de terceiros) | `SYSTEM_ERROR` (`"system_error"`) | `1` |

Casos especiais tratados pelo runner:

- `SystemExit(0)` ou `SystemExit()` dentro do `orchestrate` conta como sucesso; com qualquer
  outro código, vira `SYSTEM_ERROR` (`1`).
- Falha ao carregar os steps (`StepLoadError`): código `4`, sem executar nenhum step e sem chamar
  o `on_error`.
- Lock ocupado ao iniciar (`ProjectLockedError`): `WARNING` e código `5`, sem rodapé.
- Falha dentro do `on_error`: registrada, sem alterar o status nem o código.

## Códigos de saída de processo

| Código | Origem | Situação |
|---|---|---|
| `0` | Todos | Sucesso. Também: `deploy --dry-run`, deploy sem alterações ou cancelado, `cred delete` cancelado |
| `1` | `run`, `deploy`, CLI | `RPASystemError` e derivadas, exceções não classificadas, `DeployError`, erro inesperado do CLI |
| `2` | CLI, `main.py` | Uso incorreto: opção desconhecida, valor inválido de `--env`, comando ausente, `--` fora de `run`/`test`, `deploy` sem `--yes` em modo não interativo |
| `3` | `run` | `BusinessError` |
| `4` | Todos | `ConfigError` (inclusive estrutura inválida, step que não carrega, nome de projeto inválido, projeto inexistente ou já existente, template inexistente, variável `RPA3003_*` inválida, pytest ausente em `test`) e `CredentialError` |
| `5` | `run`, `deploy` | Projeto já em execução no mesmo ambiente |
| `130` | `run`, CLI | Interrompido com Ctrl+C |

`rpa3003 test` devolve os códigos do pytest (`0` a `5`, com significados próprios), exceto
quando o projeto não tem `tests/` ou o pytest não está instalado (`4`).

No Agendador de Tarefas, os códigos aparecem em hexadecimal em "Último resultado": `0x1`, `0x3`,
`0x4`, `0x5`, `0x82` (130).

## Qual exceção lançar no código do robô

| Situação | Lance |
|---|---|
| Dado de entrada inválido, regra de negócio violada, item não elegível | `BusinessError` |
| Sistema externo indisponível, timeout, resposta técnica inesperada | `RPASystemError` (ou deixe a exceção do bot/utilitário propagar) |
| Parâmetro de execução ou configuração inválida (`--mes` mal formatado, alias inexistente) | `ConfigError` |
| Falha técnica de navegador fora da fachada (`browser.driver`) | `BrowserError` |
| Falha técnica desktop fora da fachada (`pywinauto` direto) | `DesktopError` |

Ao encapsular, preserve a causa com `from exc`: o traceback mostra as duas exceções, e o
`failed_step` acompanha a cadeia. Detalhes e exemplos em
[Workflow, steps e tratamento de erros](../usuario/03-workflow-steps-e-erros.md#erros-negócio-x-sistema).
