# Receitas de extensão

Passo a passo das extensões mais comuns. Em todas:

- respeite as camadas (ADR-01) e as convenções de [Convenções e contribuição](07-convencoes-e-contribuicao.md);
- entregue os testes de unidade junto com o código;
- registre no README, §14 ("Arquivos adicionados fora de §7.1 / §12.3"), todo arquivo novo fora
  da árvore do PRD, com a justificativa;
- atualize esta documentação (`docs/`) e, se a mudança altera um contrato do PRD, registre o
  ajuste no README, §14 ("Ajustes em relação ao texto do PRD");
- se a API pública mudou, atualize o catálogo do agente `rpa-developer`
  (`.github/agents/rpa-developer.agent.md`; veja
  [Agentes do GitHub Copilot](07-convencoes-e-contribuicao.md#agentes-do-github-copilot));
- rode os gates (`ruff check`, `ruff format --check`, `mypy`, `pytest`).

## Novo utilitário

Exemplo: `xlsx_utils` para planilhas.

1. **Dependência**: acrescente a biblioteca em `requirements.txt` (com faixa de versão, como as
   demais). Se ela não tiver tipos, inclua os stubs em `requirements-dev.txt` ou o módulo em
   `[[tool.mypy.overrides]]` com `ignore_missing_imports`.
2. **Exceção**: em `core/exceptions.py`, crie `class XlsxError(UtilsError)` com docstring e
   inclua-a em `__all__`.
3. **Módulo** `rpa_3003/utils/xlsx_utils.py`, no molde de
   [Por dentro de utils](04-por-dentro-de-bots-utils-cli-e-templates.md#estrutura-comum-dos-módulos):
   - docstring de módulo, linha em branco, `from __future__ import annotations`;
   - `__all__` com a API pública;
   - `log = get_logger()`;
   - caminhos como `StrPath`, convertidos com `Path(...)`;
   - escrita por `filesystem_utils.atomic_write_bytes` (ou gravação num temporário + `os.replace`);
   - importe a biblioteca pesada **dentro das funções** se ela for lenta para importar;
   - exceções de terceiros encapsuladas em `XlsxError` com `from exc`;
   - só importe `core` e `filesystem_utils`.
4. **Carga preguiçosa**: inclua `"xlsx_utils"` em `_LAZY_MODULES` de `utils/__init__.py`.
5. **Testes**: `tests/unit/utils/test_xlsx_utils.py` com um teste por comportamento, arquivos de
   entrada gerados em fixture e o encapsulamento de exceções. Se a biblioteca for pesada,
   acrescente-a à lista verificada por `sys.modules` em `test_utils_init.py`.
6. **Registro**: `utils/xlsx_utils.py` e o arquivo de teste estão fora de §7.1/§12.3 → README §14.
7. **Documentação**: seção nova em [Utilitários](../usuario/08-utilitarios.md) e linha na tabela
   do README, §12.

## Nova função num utilitário existente

1. Implemente com tipos e docstring Google em português, seguindo o padrão do módulo.
2. Inclua o nome em `__all__`.
3. Teste sucesso, erro encapsulado e casos de borda (caminho inexistente, arquivo bloqueado,
   codificação).
4. Documente em [Utilitários](../usuario/08-utilitarios.md).

## Nova exceção

1. Escolha a categoria pela **semântica**, não pelo módulo: falha técnica retentável →
   `RPASystemError` (ou uma derivada, como `UtilsError`); configuração → `ConfigError`;
   credencial → `CredentialError`; regra de negócio → `BusinessError`.
2. Crie a subclasse em `core/exceptions.py` (sem redefinir `exit_code`, que é herdado), com
   docstring, e inclua-a em `__all__`.
3. Em `test_exceptions.py`, inclua a classe na verificação de `exit_code`.
4. Atualize a árvore em [Exceções e códigos de saída](../referencia/excecoes-e-codigos-de-saida.md).

Nunca crie uma categoria com código de saída novo sem atualizar a tabela §9.4 do PRD, o
`EXIT_CODES`/`classify_error` do `workflow.py`, o README §15 e a documentação: ferramentas de
monitoramento dependem desses códigos.

## Novo navegador

Exemplo: Firefox. Não exige mudar o framework; pode viver no projeto:

```python
"""Builder do Firefox para o rpa_3003."""

from __future__ import annotations

from pathlib import Path

from selenium.webdriver import Firefox, FirefoxOptions
from selenium.webdriver.firefox.service import Service as FirefoxService
from selenium.webdriver.remote.webdriver import WebDriver

from rpa_3003.bots.browser_selenium import BrowserOptions, DriverFactory, resolve_driver_path


class FirefoxDriverBuilder:
    """Strategy de construção do Firefox (implementa `DriverBuilder`)."""

    def build(self, options: BrowserOptions) -> WebDriver:
        firefox_options = FirefoxOptions()
        if options.headless:
            firefox_options.add_argument("-headless")
        for argument in options.arguments:
            firefox_options.add_argument(argument)
        if options.download_dir is not None:
            firefox_options.set_preference("browser.download.folderList", 2)
            firefox_options.set_preference(
                "browser.download.dir", str(Path(options.download_dir).resolve())
            )
        driver_path = resolve_driver_path("geckodriver.exe", options.driver_path)
        service = FirefoxService(executable_path=str(driver_path) if driver_path else None)
        return Firefox(options=firefox_options, service=service)


DriverFactory.register("firefox", FirefoxDriverBuilder())
```

Uso: importe o módulo antes de criar o navegador e use `Browser("firefox", options)`. A
`DriverFactory.create` já converte exceções do builder em `DriverInitializationError` e aplica
`implicitly_wait(0)`, timeout de página e tamanho da janela. `resolve_driver_path` dá ao
Firefox a mesma precedência `driver_path` > `RPA3003_DRIVERS_DIR` > Selenium Manager.

Para incorporar ao framework:

1. Mova o builder para `bots/browser_selenium.py`, inclua-o em `__all__` e no `_registry` padrão
   da `DriverFactory`.
2. Acrescente o valor em `BrowserType` e o executável em `DRIVER_EXECUTABLES`.
3. Teste a construção das opções sem iniciar o driver (simulando o construtor do Selenium) e o
   registro.
4. Inclua o navegador no `test_browser_real.py` (`integration`).
5. Documente em [Navegadores](../usuario/06-navegadores.md#tipos-de-navegador).

## Novo método no `Browser`

1. Use os auxiliares existentes para manter o comportamento uniforme:
   - `self._timeout(timeout)` para o padrão de `default_timeout_s`;
   - `self._resolve(target, timeout, clickable=...)` para aceitar localizador ou `WebElement`;
   - `self._with_stale_retry(lambda: ...)` para ações sobre elementos;
   - `with _browser_errors("descrição da ação"):` para encapsular exceções do Selenium;
   - `self._element_error(...)` para `ElementNotFoundError` com screenshot.
2. Mensagens de log e exceção em português; textos sensíveis mascarados.
3. Teste com `fake_driver`, incluindo timeout e exceção do Selenium.
4. Se o método usa `is_displayed`, `get_attribute` ou JavaScript, rode o teste real do modo IE
   (`pytest --no-cov -m integration tests/integration/test_browser_real.py`).

## Novo provider de credenciais

Exemplo: HashiCorp Vault (com o pacote `hvac`). A implementação só precisa respeitar o
`Protocol`:

```python
class VaultCredentialProvider:
    """Credenciais no Vault (KV v2): username e password no caminho do target."""

    def __init__(self, client: hvac.Client, mount_point: str = "secret") -> None:
        self._client = client
        self._mount = mount_point

    def get(self, target: str) -> Credential:
        try:
            secret = self._client.secrets.kv.v2.read_secret_version(
                path=target, mount_point=self._mount
            )
        except hvac.exceptions.InvalidPath as exc:
            raise CredentialNotFoundError(f"Credencial '{target}' não encontrada no Vault") from exc
        except hvac.exceptions.VaultError as exc:
            raise CredentialError(f"Falha ao ler a credencial '{target}' do Vault: {exc}") from exc
        data = secret["data"]["data"]
        return Credential(target=target, username=data["username"], password=data["password"])

    def set(self, target: str, username: str, password: str) -> None: ...
    def delete(self, target: str) -> None: ...
    def exists(self, target: str) -> bool: ...
```

Sem mudar o framework: `set_default_provider(VaultCredentialProvider(...))` no início da
execução (por exemplo, no primeiro step) ou `get_credential(target, provider=...)`.

Para selecioná-lo por `RPA3003_CREDENTIAL_PROVIDER` e `--provider`, o nome precisa entrar em
**quatro** lugares, que hoje repetem a lista `windows`/`env`/`memory`:

| Arquivo | Ponto |
|---|---|
| `core/credentials.py` | `_PROVIDERS` (nome → fábrica sem argumentos; leia a configuração de variáveis de ambiente) |
| `core/config.py` | `_CREDENTIAL_PROVIDERS` e o `Literal` do campo `credential_provider` de `FrameworkSettings` |
| `cli.py` | `_PROVIDER_CHOICES` |

Inclua testes do provider (com o cliente simulado), da seleção por variável e do `--provider`.
Uma dependência opcional (como `hvac`) deve virar um extra no `setup.py` e ser importada dentro
do provider, com mensagem clara se faltar.

## Novo template

1. Crie `rpa_3003/templates/<nome>/` (o nome do diretório é o nome do template).
2. `template.json`:

   ```json
   {
     "name": "<nome>",
     "description": "Descrição exibida por rpa3003 templates",
     "version": "1.0.0",
     "runtime_dirs": ["logs", "data/input", "data/output", "data/temp", "tests/fixtures"]
   }
   ```

3. Arquivos do projeto com sufixo `.tpl` (renderizados) ou sem sufixo (copiados). Variáveis:
   `${project_name}`, `${project_title}`, `${created_at}`, `${framework_version}`,
   `${author}`; `$` literal como `$$`.
4. O projeto gerado precisa ter a estrutura obrigatória (`workflows/__init__.py`,
   `workflows/dev/__init__.py`, `workflows/prd/__init__.py`, `main.py`, `global_vars.py`,
   `logs/`, `data/`) e passar em `rpa3003 validate`. Mantenha os steps de `dev` e `prd`
   idênticos.
5. Testes: para o motor de scaffold, use `make_template` em `test_scaffold.py`; para o template
   real, um teste no molde do E2E (gerar, validar, rodar `ruff`, executar em `dev` e `prd`, rodar
   os testes do projeto).
6. O `package_data` (`templates/**/*`) já inclui o diretório na wheel. Confira com
   `python -m build` (veja [Versionamento](08-versionamento-e-distribuicao.md)).
7. Registre o diretório no README, §14, e documente o template.

Uso: `rpa3003 create meu_projeto --template <nome>`.

## Alterar o template `example`

O conteúdo de `example` é exigido literalmente pelo PRD, §11.3. Ao alterá-lo:

- atualize o §11.3 (ou registre o ajuste no README, §14);
- mantenha `workflows/dev` e `workflows/prd` idênticos byte a byte;
- os testes E2E esperam o resultado de `rpa3003 test` com **8** testes e a wheel com **19**
  arquivos em `templates/example/` (`test_packaging.py`): ajuste esses números se mudar a
  quantidade de testes ou arquivos;
- rode o E2E (inclui o `ruff` sobre o projeto gerado).

## Novo comando do CLI

1. Em `build_parser()`, crie o subcomando com `_subparser(subparsers, "nome", "Descrição.",
   _cmd_nome)`. Use `_add_projects_dir(parser)`, `type=env_type` e `_choice(...)` para opções
   comuns. Se aceitar argumentos após `--`, `parser.set_defaults(accepts_extra_args=True)`.
2. Implemente `def _cmd_nome(args: argparse.Namespace) -> int`:
   - lógica de negócio fora do handler (no `core` ou em `templates`), para testar sem argparse;
   - `print` só aqui; erros em `sys.stderr`;
   - retorne os códigos de §9.4 (`_EXIT_OK`, `_EXIT_USAGE`, `_EXIT_CONFIG`...) ou deixe a
     `RPA3003Error` propagar para o `main()` converter;
   - se o comando trabalha num projeto e precisa de auditoria, configure o log do projeto como o
     `deploy` faz.
3. Testes em `test_cli.py` chamando `main(["nome", ...])` com `capsys`.
4. Documente em [Referência do CLI](../referencia/cli.md) e no README, §5.

## Nova configuração `RPA3003_*`

1. Acrescente o campo em `FrameworkSettings` (`core/config.py`) com tipo e padrão. Se precisar
   normalizar (maiúsculas, vazio como `None`), use um `@field_validator(..., mode="before")`
   que lance `ValueError` com mensagem em português.
2. Leia sempre por `get_settings().<campo>`, no momento do uso (não no import do módulo).
3. Testes com `monkeypatch.setenv("RPA3003_<CAMPO>", ...)` seguido de `reset_settings_cache()`
   (a fixture `isolate_process_state` remove as variáveis `RPA3003_*` da máquina).
4. Documente na tabela de
   [Configuração](../usuario/04-configuracao-e-credenciais.md#variáveis-de-ambiente-do-framework).

## Novo atalho de import (export preguiçoso)

| Onde | Como |
|---|---|
| `rpa_3003` (raiz) | Entrada em `_LAZY_EXPORTS` de `rpa_3003/__init__.py` (`"Nome": "rpa_3003.core.modulo"`) |
| `rpa_3003.bots` | Entrada em `_LAZY_EXPORTS` de `bots/__init__.py` |
| `rpa_3003.utils` | Nome do módulo em `_LAZY_MODULES` de `utils/__init__.py` |

O `__all__` é derivado da tabela. Confirme com o teste de `sys.modules` (em subprocesso) que o
import do pacote continua sem módulos pesados e com o teste de performance (`import rpa_3003`
≤ 1 s).
