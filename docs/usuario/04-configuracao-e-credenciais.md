# Configuração e credenciais

Há duas camadas de configuração, com papéis diferentes:

| Camada | Onde | Para quê |
|---|---|---|
| Framework | Variáveis de ambiente `RPA3003_*` (lidas por `FrameworkSettings`, em `core/config.py`) | Como o framework se comporta na máquina: pasta de projetos, ambiente padrão, nível de log, drivers, provider de credenciais, fuso |
| Projeto | `global_vars.py` de cada projeto | O que o robô precisa saber em cada ambiente: URLs, timeouts, destinatários, aliases de credenciais |

Não existem `.ini`, `.yaml` nem `.env` por projeto. A configuração do projeto é código Python
tipado, revisado como o resto do código.

## Variáveis de ambiente do framework

| Variável | Padrão | Efeito |
|---|---|---|
| `RPA3003_PROJECTS_DIR` | `projects` (relativo ao diretório atual) | Diretório de projetos usado pelo CLI. `--projects-dir` tem precedência |
| `RPA3003_ENV` | (vazio) | Ambiente quando `--env` não é informado. Vazio equivale a `dev`. Também define o ambiente sob teste de `rpa3003 test` |
| `RPA3003_LOG_LEVEL` | `INFO` | Nível mínimo de log das execuções. `--log-level` tem precedência |
| `RPA3003_CONSOLE_LOG` | `true` | `false` desliga o log no console (o arquivo continua) |
| `RPA3003_STDLIB_LOG_LEVEL` | `WARNING` | Nível dos loggers de bibliotecas interceptados: `selenium`, `urllib3`, `pywinauto`, `PIL`, `pdfminer` |
| `RPA3003_DRIVERS_DIR` | (vazio) | Pasta com `chromedriver.exe`, `msedgedriver.exe` e `IEDriverServer.exe`. Tem precedência sobre o Selenium Manager |
| `RPA3003_CREDENTIAL_PROVIDER` | (vazio) | `windows`, `env` ou `memory`. Vazio usa `windows` no Windows e `env` nos demais sistemas |
| `RPA3003_TIMEZONE` | `America/Sao_Paulo` | Fuso padrão de `calendar_utils.now`, `today` e `parse_datetime` |
| `RPA3003_CRED_<TARGET>_USERNAME` / `_PASSWORD` | — | Credenciais lidas pelo provider `env` (veja abaixo) |

Os nomes não diferenciam maiúsculas e minúsculas, e os valores de ambiente, nível e provider
também não. Um valor inválido interrompe o comando ou a execução com código `4` e uma mensagem que
cita a variável:

```text
Configuração inválida do framework: RPA3003_ENV: Ambiente inválido: 'hml'. Valores aceitos: dev, prd
```

A configuração é lida uma vez por processo. Como cada `rpa3003 run` abre um processo novo, uma
alteração vale a partir da próxima execução. Em código de teste que altera essas variáveis, chame
`reset_settings_cache()` (as fixtures de teste já fazem isso).

Para definir de forma permanente na máquina (PowerShell como administrador):

```powershell
[Environment]::SetEnvironmentVariable("RPA3003_PROJECTS_DIR", "C:\rpa\rpa-framework\projects", "Machine")
[Environment]::SetEnvironmentVariable("RPA3003_DRIVERS_DIR", "C:\rpa\drivers", "Machine")
```

Processos já abertos não enxergam a alteração. Para tarefas agendadas, prefira deixar o essencial
explícito na própria linha de comando (`--env prd --projects-dir ...`).

## `global_vars.py`

O arquivo gerado tem quatro partes:

```python
PROJECT_NAME: Final[str] = "conciliacao_bancaria"

@dataclass(frozen=True, slots=True)
class EnvSettings:                      # 1. o que varia entre ambientes
    base_url: str
    use_browser: bool
    browser: BrowserType
    headless: bool
    default_timeout_s: float
    email_recipients: tuple[str, ...]

SETTINGS: Final[dict[Environment, EnvSettings]] = {...}           # 2. um valor por ambiente
CREDENTIAL_TARGETS: Final[dict[Environment, dict[str, str]]] = {...}  # 3. alias → target

def get_settings(env: Environment) -> EnvSettings: ...             # 4. helpers
def get_credential(alias: str, env: Environment) -> Credential: ...
```

Nos steps:

```python
import global_vars

settings = global_vars.get_settings(context.env)
credencial = global_vars.get_credential("SISTEMA_ALVO", context.env)
```

Boas práticas:

- **Acrescente campos** à `EnvSettings` em vez de criar constantes soltas com `if env == ...`. Por
  ser uma dataclass, um campo esquecido num dos ambientes é erro na hora do import, e o mypy
  confere os tipos.
- Constantes que **não** variam entre ambientes podem ficar no nível do módulo
  (`COLUNAS_EXTRATO: Final = ("documento", "valor")`).
- **Sem efeitos colaterais no import**: nada de ler arquivos, abrir conexões ou buscar
  credenciais no corpo do módulo. O `global_vars` é importado na carga dos steps e pelos testes.
- **Sem segredos**: só aliases e targets. Senhas, tokens e chaves vêm do Gerenciador de
  Credenciais.
- O `global_vars.py` é **compartilhado** por `dev` e `prd` e não passa pelo deploy. Uma alteração
  vale para produção na próxima execução. Teste com `rpa3003 test <proj> --env prd` antes de
  salvar uma mudança em `SETTINGS[Environment.PRD]`.
- Os testes gerados (`tests/test_global_vars.py`) verificam que `default_timeout_s > 0` em todos
  os ambientes, que os targets seguem a convenção e que o alias `SISTEMA_ALVO` existe. Se você
  remover ou renomear esses itens, ajuste os testes.

## Credenciais

### Modelo: alias → target → credencial

```text
código do step                 global_vars.py                         Gerenciador de Credenciais
get_credential("PORTAL_BANCO", ──▶ CREDENTIAL_TARGETS[env]["PORTAL_BANCO"] ──▶ rpa3003/conciliacao_bancaria/prd/portal_banco
               context.env)                                                    (usuário + senha)
```

- O **alias** (`PORTAL_BANCO`) é o nome lógico usado no código, igual nos dois ambientes.
- O **target** é o nome da credencial genérica no Windows, um por ambiente, no formato
  `rpa3003/<projeto>/<env>/<alias em minúsculas>`. `build_target(PROJECT_NAME, env, "portal_banco")`
  o monta.
- A credencial é lida **sob demanda**, no momento do uso. Nada é lido no import nem guardado em
  arquivo.

Para acrescentar um alias, inclua-o nos dois ambientes de `CREDENTIAL_TARGETS` e cadastre os dois
targets.

### O que `get_credential` faz

`global_vars.get_credential(alias, env)` traduz o alias e chama
`rpa_3003.core.credentials.get_credential(target)`, que:

1. obtém o provider (veja abaixo) e lê a credencial;
2. rejeita usuário ou senha vazios (`CredentialError`);
3. registra a senha no mascaramento do log;
4. registra `INFO` `Credencial obtida: target=<target> usuário=<usuário>`;
5. devolve um `Credential(target, username, password)`. O `repr` omite a senha e o `str` a
   mostra como `password='****'`.

Erros possíveis, todos com código de saída `4`:

| Situação | Exceção e mensagem |
|---|---|
| Alias não definido no ambiente | `ConfigError`: `Alias de credencial 'X' não definido para o ambiente 'prd'. Disponíveis: ...` |
| Target não cadastrado (provider `windows`) | `CredentialNotFoundError`: `Credencial '<target>' não encontrada no Gerenciador de Credenciais do Windows do usuário '<usuário>'. Cadastre com: rpa3003 cred set <target>` |
| Usuário ou senha vazios | `CredentialError`: `Credencial '<target>' sem usuário ou senha cadastrados` |
| `pywin32` ausente | `CredentialError`: `Dependência 'pywin32' não instalada; instale com: pip install pywin32` |

A mensagem de credencial ausente cita o usuário do Windows que executou o robô. Se ele não for a
conta de serviço esperada, o problema é de cadastro na conta errada (veja abaixo).

### Cadastro pelo CLI

```powershell
rpa3003 cred set rpa3003/conciliacao_bancaria/prd/portal_banco --username usuario_banco
rpa3003 cred check rpa3003/conciliacao_bancaria/prd/portal_banco
rpa3003 cred delete rpa3003/conciliacao_bancaria/prd/portal_banco
```

| Comando | Comportamento |
|---|---|
| `cred set <target> --username U` | Pede a senha num prompt oculto (`Senha:` e `Confirme a senha:`). Senhas diferentes ou vazias são recusadas. Grava ou substitui |
| `cred set ... --password-stdin` | Lê a senha da **primeira linha** da entrada padrão, sem confirmação. Para scripts de implantação: `<comando que emite a senha> \| rpa3003 cred set <target> --username U --password-stdin` |
| `cred check <target>` | `Credencial encontrada: usuário=<usuário>` e código `0`; inexistente: código `4`. Nunca mostra a senha |
| `cred delete <target>` | Pede confirmação `[s/N]` (só `s` confirma); `--yes` pula a pergunta. Inexistente: código `4` |

Todos aceitam `--provider {windows,env,memory}`. A senha nunca é aceita como argumento de linha de
comando (ela ficaria no histórico e na lista de processos).

### Conta de serviço

O Gerenciador de Credenciais do Windows é **por usuário**. A credencial gravada por `ana` não
existe para `DOMINIO\svc_rpa`. Cadastre cada target logado com a conta que vai executar o robô:

```powershell
runas /user:DOMINIO\svc_rpa "cmd /k C:\rpa\venv\Scripts\activate.bat"
# na janela aberta como svc_rpa:
rpa3003 cred set rpa3003/conciliacao_bancaria/prd/portal_banco --username usuario_banco
rpa3003 cred check rpa3003/conciliacao_bancaria/prd/portal_banco
```

As credenciais são gravadas com persistência `CRED_PERSIST_LOCAL_MACHINE`: ficam na máquina, para
aquele usuário, e não acompanham o perfil para outros servidores. Cadastre-as em cada servidor que
executa o robô. Elas aparecem no Painel de Controle, em Gerenciador de Credenciais → Credenciais
do Windows → Credenciais genéricas, com o comentário "Gerenciado por rpa3003".

### Providers

O acesso às credenciais segue o padrão Strategy (`CredentialProvider`, com `get`, `set`,
`delete` e `exists`). O provider é escolhido nesta ordem:

1. o provider registrado por `set_default_provider(...)` no processo (usado pelos testes);
2. o argumento `provider=`/`--provider`;
3. `RPA3003_CREDENTIAL_PROVIDER`;
4. `windows` no Windows, `env` nos demais sistemas.

| Provider | Origem | Uso |
|---|---|---|
| `windows` | Credenciais genéricas do Gerenciador de Credenciais (`CRED_TYPE_GENERIC`, via `pywin32`) | Padrão em estações e servidores |
| `env` | Variáveis `RPA3003_CRED_<TARGET>_USERNAME` e `RPA3003_CRED_<TARGET>_PASSWORD` | CI, contêineres e máquinas sem Credential Manager |
| `memory` | Dicionário em memória, um por processo | Testes |

No provider `env`, `<TARGET>` é o target com todo caractere que não for letra ou dígito trocado
por `_`, em maiúsculas:

```text
rpa3003/conciliacao_bancaria/prd/portal_banco
→ RPA3003_CRED_RPA3003_CONCILIACAO_BANCARIA_PRD_PORTAL_BANCO_USERNAME
→ RPA3003_CRED_RPA3003_CONCILIACAO_BANCARIA_PRD_PORTAL_BANCO_PASSWORD
```

Atenção: `rpa3003 cred set --provider env` (ou `memory`) grava só no processo do próprio CLI, que
termina em seguida. Esses providers servem para **ler** valores definidos fora do framework
(variáveis da CI, do serviço ou do teste); o cadastro persistente é feito com `windows`.

Para usar outro cofre (HashiCorp Vault, por exemplo), implemente um `CredentialProvider`. Veja
[Receitas de extensão](../manutencao/06-receitas-de-extensao.md#novo-provider-de-credenciais).

## Regras de segurança

- Nenhuma senha em código, log, mensagem de exceção ou argumento de linha de comando.
- Leia a credencial perto do uso e não a guarde em `context.shared` nem em arquivo.
- Digite senhas com `sensitive=True` (`Browser.type_text`, `DesktopBot.type_text`).
- Não interpole a senha em mensagens: `raise RPASystemError(f"Login falhou com {cred.password}")`
  deixa a senha em `context.error`, e ela pode sair num e-mail do `on_error.py` (o mascaramento
  vale só para o log).
- Para guardar um dado sensível em disco (um token de sessão, por exemplo), use
  `crypt_utils.dpapi_protect` (vinculado ao usuário do Windows) ou Fernet com chave vinda de uma
  credencial.
