# Workflow, steps e tratamento de erros

Este documento explica como uma execução acontece, as regras que o framework verifica nos steps
e no `main.py`, como os dados circulam e como as falhas viram códigos de saída. O código está em
`rpa_3003/core/workflow.py`.

## Ciclo de vida de uma execução

`rpa3003 run <projeto> [--env prd]` faz:

1. **Validação estática** (no processo do CLI): `validate_project_structure(raiz, env=<env
   efetivo>)` lê o `main.py` e os steps com `ast`, sem importar nada. Com problemas, imprime a
   lista e encerra com código `4`.
2. **Subprocesso**: `python -X utf8 main.py [flags] [-- extras]`, com a pasta do projeto como
   diretório de trabalho. Cada projeto roda no seu processo, o que isola o pacote `workflows` de
   projetos diferentes.

Dentro do subprocesso, `run_project(PROJECT_ROOT, orchestrate, argv)`:

| Etapa | O que acontece | Se falhar |
|---|---|---|
| 1. Argumentos | `--env`, `--user`, `--log-level`, `--allow-concurrent`; o que vier depois de `--` vai para `context.extra_args` | Opção desconhecida: código `2` (argparse) |
| 2. Configuração | Lê as variáveis `RPA3003_*`, define o ambiente (`--env` > `RPA3003_ENV` > `dev`), cria `logs/` e `data/*` | Variável inválida: código `4` |
| 3. Logging | Sink de arquivo `logs/<projeto>_AAAA-MM-DD.log` e console; intercepta o `logging` padrão | Pasta de log inacessível: código `4` |
| 4. Contexto | Cria o `ExecutionContext` com `run_id` (`AAAAMMDD-HHMMSS-<6 hex>`) e registra o cabeçalho | — |
| 5. Lock | Cria `.rpa3003_<env>.lock` com o PID | Outra execução viva no mesmo ambiente: `WARNING` e código `5` |
| 6. Carga dos steps | Importa **todos** os steps chamados no `main.py` e o `on_error.py`, antes de executar qualquer um | Step ausente, com erro de import ou sem `run` válido: `ERROR` com traceback e código `4`; nenhum step roda e o `on_error` não é chamado |
| 7. Orquestração | `orchestrate(context, steps)` | Exceção: classificação, log, `on_error` e código conforme a tabela de erros |
| 8. Rodapé | `Execução finalizada \| status=... duração=HH:MM:SS exit_code=... failed_step=...` (`INFO` no sucesso, `ERROR` na falha) | — |
| 9. Encerramento | Remove o lock, esvazia a fila do log e devolve o código de saída | — |

A falha rápida da etapa 6 é proposital: um robô que falharia no quinto step por um `import`
errado não executa os quatro primeiros contra o sistema real.

## O `main.py` e a função `orchestrate`

```python
def orchestrate(context: ExecutionContext, steps: Steps) -> None:
    registros = steps.chama_api.run(context)
    steps.insere_dados_sistema.run(context, registros)
```

Contrato (`Orchestrator` em `core/workflow.py`): uma função que recebe o contexto e o objeto
`steps`, nessa ordem, e retorna `None`. O `main.py` é o único lugar que define a ordem do
processo.

### Como o framework descobre os steps

`find_step_names(main.py)` percorre a árvore sintática do `main.py` e coleta o atributo de cada
expressão `steps.<nome>`, na ordem em que aparecem, sem repetição. Consequências práticas:

- O parâmetro **precisa** se chamar `steps`. Com outro nome (`s.prepara.run(...)`), nenhum step é
  encontrado e o `validate` acusa `main.py: nenhum step chamado`.
- Vale qualquer `steps.<nome>` do arquivo inteiro, inclusive em funções auxiliares do `main.py`,
  desde que a variável se chame `steps`.
- Um step chamado dentro de um `if` é validado e pré-carregado mesmo que a condição seja falsa:
  o arquivo precisa existir nos dois ambientes.
- Acesso indireto (`getattr(steps, nome)`) funciona em tempo de execução (o step é importado no
  primeiro acesso), mas escapa da validação e da falha rápida. Evite.
- Nomes que não casam com `^[a-z][a-z0-9_]*$` e `steps.on_error` são acusados pelo `validate`.
  Em tempo de execução, `steps.on_error` lança `ConfigError` ("'on_error' é chamado
  automaticamente pelo framework; não o chame em main.py").

### O `main.py` vale para os dois ambientes

O `main.py` (como o `global_vars.py`) não é copiado pelo deploy: existe uma única versão. Se você
chamar um step novo nele, `--env prd` passa a encerrar com código `4` até o step ser promovido por
`rpa3003 deploy`. Do mesmo modo, mudar a ordem dos steps afeta `prd` na hora. Mantenha o
`main.py` enxuto (só a ordem e o repasse de dados) e coloque a lógica nos steps.

## Steps

Um step é um módulo `workflows/<env>/<nome>.py`:

- O nome casa com `^[a-z][a-z0-9_]*$` (`prepara_ambiente`, `chama_api`, `envia_email_2`).
- Tem uma função `run` **no nível do módulo**.
- O primeiro parâmetro de `run` é o contexto. Os demais parâmetros, os valores padrão, os
  argumentos nomeados e o retorno são livres.

O framework verifica a assinatura duas vezes: o `validate` (via `ast`) exige ao menos um
parâmetro posicional ou `*args`, e a carga (via `inspect.signature`) repete a verificação no
módulo importado. Decoradores que usam `functools.wraps` (como `@retry`) preservam a assinatura.

```python
def run(context: ExecutionContext, registros: list[dict[str, str]], *, simular: bool = False) -> int:
    ...
```

### O objeto `steps` e o proxy `Step`

`steps.<nome>` devolve um `Step`, um proxy do módulo do ambiente da execução:

- `steps.<nome>.run(...)` repassa os argumentos ao `run` do módulo e devolve o retorno sem
  alterá-lo. Antes, registra `Iniciando step '<nome>'`; depois, `Step '<nome>' finalizado em
  <s>s`.
- Se o `run` lançar uma exceção, o proxy marca o step como origem da falha (para
  `context.failed_step`) e propaga a exceção sem registrar nada: quem registra é o runner.
- Outros atributos públicos são lidos do módulo: `steps.chama_api.TIMEOUT_S` funciona.
- O mesmo `Step` é devolvido a cada acesso, e o módulo é importado uma única vez por execução.

Um step pode ser chamado mais de uma vez (por exemplo, num laço do `orchestrate`). Cada chamada
gera o seu par de linhas de início e fim.

### Como os dados circulam

| Mecanismo | Use para | Exemplo |
|---|---|---|
| Retorno e parâmetros de `run` | Dados de negócio entre steps | `registros = steps.chama_api.run(context)` |
| `context.shared` (dict) | Recursos que vivem a execução inteira e precisam ser fechados no fim ou no `on_error` | `context.shared["browser"]` |
| `context.extra_args` | Parâmetros da linha de comando | `rpa3003 run proj -- --mes 2026-11` |
| `global_vars.get_settings(context.env)` | Configuração por ambiente | URLs, timeouts, destinatários |
| `context.paths.input` / `output` / `temp` | Arquivos de entrada, saída e temporários | `context.paths.output / "relatorio.csv"` |

Prefira retornos explícitos a chaves de dicionário: o fluxo de dados fica legível no `main.py` e
cada step pode ser testado chamando `run` com argumentos simples.

### Módulos auxiliares

Código compartilhado entre steps fica em módulos auxiliares dentro de `workflows/dev/`, importados
com import relativo:

```python
# workflows/dev/concilia_lancamentos.py
from . import regras                    # workflows/dev/regras.py
from .clientes import api_banco         # workflows/dev/clientes/api_banco.py
```

- O import relativo resolve para o módulo do **mesmo ambiente**, em `dev` e em `prd`. Nunca use
  `import workflows.dev.regras`: em `prd` isso executaria código de `dev`.
- O `validate` ignora módulos que o `main.py` não chama, e o deploy copia todos (inclusive
  subpastas). Em subpastas, crie um `__init__.py`.
- Não chame um módulo auxiliar por `steps.<nome>`: ele seria tratado como step e precisaria de
  `run(context)`.
- Código comum a vários **projetos** não deve ser copiado entre eles: proponha a função para o
  framework (veja [Receitas de extensão](../manutencao/06-receitas-de-extensao.md)).

## `ExecutionContext`

| Atributo | Tipo | Descrição |
|---|---|---|
| `project_name` | `str` | Nome do projeto (nome da pasta) |
| `env` | `Environment` | `Environment.DEV` ou `Environment.PRD` (um `StrEnum`: `f"{context.env}"` dá `dev`) |
| `paths` | `ProjectPaths` | Caminhos absolutos do projeto (tabela abaixo) |
| `user` | `str` | Usuário do campo `[user]` do log (`--user` ou o usuário do Windows) |
| `run_id` | `str` | Identificador da execução, `AAAAMMDD-HHMMSS-<6 hex>` |
| `started_at` | `datetime` | Início da execução (horário local) |
| `logger` | `loguru.Logger` | O logger configurado da execução |
| `extra_args` | `list[str]` | Argumentos após `--` |
| `shared` | `dict[str, Any]` | Recursos compartilhados entre steps |
| `status` | `RunStatus` | `SUCCESS` durante a execução; preenchido na falha |
| `error` | `BaseException \| None` | A exceção que saiu de `orchestrate` |
| `failed_step` | `str \| None` | O step de origem da falha |
| `is_success` | `bool` (propriedade) | `status is RunStatus.SUCCESS` |

`ProjectPaths` (imutável):

| Atributo / método | Valor |
|---|---|
| `root` | Raiz do projeto |
| `workflows` | `root/workflows` |
| `logs` | `root/logs` |
| `data`, `input`, `output`, `temp` | `root/data`, `data/input`, `data/output`, `data/temp` |
| `main_py`, `global_vars_py` | `root/main.py`, `root/global_vars.py` |
| `name` | Nome do projeto |
| `env_workflow_dir(env)` | `workflows/<env>` |
| `step_file(env, step)` | `workflows/<env>/<step>.py` (valida o nome) |
| `lock_file(env)` | `root/.rpa3003_<env>.lock` |
| `ensure_runtime_dirs()` | Cria `logs`, `input`, `output` e `temp` |

Nos testes, `logs`, `data`, `input`, `output` e `temp` apontam para uma pasta temporária. Por
isso, sempre monte caminhos a partir de `context.paths`, nunca de `Path(__file__)`.

## Erros: negócio x sistema

A classe da exceção que sai de `orchestrate` define o status, o log e o código de saída:

| Exceção | Status | Código | Log | Retentada por `retry`? |
|---|---|---|---|---|
| `BusinessError` (e subclasses) | `business_error` | `3` | `ERROR`, **sem** traceback: `Erro de negócio no step '<s>': <msg>` | Nunca |
| `ConfigError`, `CredentialError` (e subclasses) | `config_error` | `4` | `ERROR` com traceback | Não (não derivam de `RPASystemError`) |
| `KeyboardInterrupt` (Ctrl+C) | `interrupted` | `130` | `WARNING`: `Execução interrompida pelo usuário no step '<s>'` | — |
| `RPASystemError` e derivadas (`BrowserError`, `DesktopError`, `UtilsError`...) | `system_error` | `1` | `ERROR` com traceback: `Falha no step '<s>': <Tipo>: <msg>` | Sim (padrão) |
| Qualquer outra exceção (`KeyError`, `TimeoutError`...) | `system_error` | `1` | Igual à linha anterior | Só se listada em `exceptions=` |
| `SystemExit(0)` ou `SystemExit()` | `success` | `0` | — | — |
| `SystemExit` com outro código | `system_error` | `1` | Igual a erro de sistema | — |

Como escolher:

- **`BusinessError`**: o processo não pode seguir por causa dos **dados** ou de uma regra
  (arquivo vazio, valor divergente, cliente bloqueado). Repetir não adianta; alguém da área
  precisa agir. A mensagem vai para o log sem traceback, então escreva-a para o usuário de
  negócio.
- **`RPASystemError`** (ou uma derivada): falha **técnica** que pode passar sozinha (sistema fora
  do ar, timeout, arquivo bloqueado). Todos os erros dos utilitários e bots já são derivados dela.
- **`ConfigError`**: configuração ou parâmetro errado (alias inexistente, argumento inválido).

Ao capturar uma exceção de biblioteca, encapsule-a preservando a causa:

```python
try:
    resposta = cliente.consulta(cnpj)
except requests.Timeout as exc:
    raise RPASystemError(f"API de cadastro sem resposta para o CNPJ {cnpj}") from exc
```

Nunca coloque senha ou dado sensível na mensagem de uma exceção. O log mascara os segredos
registrados, inclusive no traceback (veja [Logging](05-logging.md)), mas `context.error` mantém o
texto original: um e-mail montado no `on_error.py` levaria a senha.

### Como o `failed_step` é definido

`context.failed_step` (e o `failed_step=` do rodapé) é:

1. o step cujo `run` lançou a exceção que saiu de `orchestrate`; ou
2. o step que lançou alguma exceção da cadeia `__cause__`/`__context__` dela (a mais externa
   primeiro). Assim, `raise BusinessError(...) from exc` dentro do `orchestrate`, depois de
   capturar a falha de um step, mantém o step original como origem; ou
3. o nome da função de orquestração (`orchestrate`), quando a exceção nasceu no próprio
   `main.py`.

### Itens independentes num mesmo step

Quando um step processa vários itens e a falha de um não deve parar os outros, trate a falha
**por item** dentro do step e decida no fim:

```python
def run(context: ExecutionContext, pedidos: list[Pedido]) -> list[Pedido]:
    rejeitados: list[tuple[Pedido, str]] = []
    for pedido in pedidos:
        try:
            _lanca_no_erp(pedido)
        except BusinessError as exc:
            context.logger.warning("Pedido {} rejeitado: {}", pedido.numero, exc)
            rejeitados.append((pedido, str(exc)))
    if len(rejeitados) == len(pedidos):
        raise BusinessError("Nenhum pedido pôde ser lançado")
    return [pedido for pedido, _ in rejeitados]
```

## Retentativas com `@retry`

```python
from rpa_3003.core.workflow import retry

@retry(times=3, delay_s=2.0, backoff=2.0)
def consulta_status(browser: Browser, protocolo: str) -> str: ...
```

| Parâmetro | Padrão | Significado |
|---|---|---|
| `times` | `3` | Total de tentativas (inclui a primeira). Menor que 1 lança `ValueError` na decoração |
| `delay_s` | `2.0` | Espera antes da 2ª tentativa |
| `backoff` | `2.0` | Multiplicador da espera: `delay_s * backoff ** (tentativa - 1)`, ou seja, 2 s, 4 s, 8 s... |
| `exceptions` | `(RPASystemError,)` | Exceções que disparam nova tentativa |

- `BusinessError` é **sempre** propagada na hora, mesmo se estiver em `exceptions`.
- Exceções fora de `exceptions` são propagadas na hora.
- Cada falha retentada gera `WARNING`: `Tentativa 1/3 de consulta_status falhou: <erro>. Nova
  tentativa em 2.0s`. Esgotadas as tentativas, a última exceção é propagada.
- Aplique o decorator à menor operação **idempotente** (consultar, baixar, clicar num botão de
  exportação). Decorar o `run` de um step inteiro repete efeitos colaterais (login, inserções).
- Para retentar exceções de biblioteca, liste-as: `@retry(exceptions=(RPASystemError,
  ConnectionError))`.

## O tratador `on_error.py`

`workflows/<env>/on_error.py` é opcional e é o único step de nome fixo:

```python
def run(context: ExecutionContext) -> None:
    ...
```

- A função `run` deve ter **exatamente um** parâmetro posicional (o contexto). Outra assinatura
  é acusada pelo `validate` e pela carga dos steps (código `4`).
- É chamado **somente** quando uma exceção sai de `orchestrate`: erro de negócio, erro técnico,
  configuração ou Ctrl+C. Nesse momento, `context.status`, `context.error` e
  `context.failed_step` já estão preenchidos.
- **Não** é chamado no sucesso, quando o lock está ocupado (código `5`) nem quando a carga dos
  steps falha (código `4`).
- Uma exceção dentro dele é registrada (`Falha no step 'on_error': ...`) e **não** altera o
  status, o erro nem o código de saída originais.
- O `main.py` nunca o chama (`steps.on_error` é proibido).

Use-o para fechar navegadores e aplicações abertos e para avisar a área responsável. Não é o
lugar de "limpeza que deve ocorrer sempre": no sucesso ele não roda.

### Limpeza que deve ocorrer sempre

Use `try/finally` no `orchestrate`:

```python
def orchestrate(context: ExecutionContext, steps: Steps) -> None:
    try:
        steps.prepara_ambiente.run(context)
        dados = steps.extrai_dados.run(context)
        steps.grava_resultado.run(context, dados)
    finally:
        browser = context.shared.pop("browser", None)
        if browser is not None:
            browser.quit()
```

Na falha, o `finally` roda **antes** do `on_error` (a exceção só sai de `orchestrate` depois do
`finally`). Por isso o `pop` acima evita que o `on_error` tente fechar o navegador de novo. O
`Browser.quit()` é idempotente de qualquer forma.

## Instância única (lock)

Por padrão, só uma execução por projeto e ambiente roda de cada vez:

- O lock é o arquivo `.rpa3003_<env>.lock` na raiz do projeto, criado de forma exclusiva, com
  JSON `{"pid", "create_time", "started_at", "user"}`.
- Uma segunda execução encontra o lock, confirma que o processo dono está vivo (mesmo PID **e**
  mesmo horário de criação do processo, para não confundir PIDs reutilizados pelo Windows),
  registra `WARNING` `Projeto já em execução (pid=<pid>, início=<data>)` e encerra com código
  `5`. Nesse caso não há rodapé `Execução finalizada`.
- Se o dono morreu (processo encerrado pelo Agendador, queda de energia), o lock é considerado
  obsoleto: é removido com `WARNING` `Lock obsoleto removido: <caminho>`, e a execução segue.
  Um lock vazio ou corrompido só é considerado obsoleto depois de cerca de 1 s, porque outro
  processo pode tê-lo criado naquele instante.
- `dev` e `prd` têm locks diferentes: podem rodar ao mesmo tempo.
- `--allow-concurrent` desliga o lock da execução. Use só quando o robô for seguro para
  execuções paralelas (cada uma grava arquivos próprios, por exemplo, usando o `run_id` no nome).
- `rpa3003 deploy` usa o mesmo lock de `prd`: um deploy não roda durante uma execução em `prd`, e
  uma execução iniciada durante um deploy encerra com código `5`.

## Argumentos de execução

```text
rpa3003 run <projeto> [--env {dev,prd}] [--user USER] [--log-level NIVEL] [--allow-concurrent]
                      [--projects-dir DIR] [-- argumentos extras]
python main.py        [--env {dev,prd}] [--user USER] [--log-level NIVEL] [--allow-concurrent]
                      [-- argumentos extras]
```

| Opção | Efeito | Padrão |
|---|---|---|
| `--env` | Ambiente (`dev`/`prd`, sem diferenciar maiúsculas) | `RPA3003_ENV`, senão `dev` |
| `--user` | Valor do campo `[user]` do log e de `context.user` | Usuário do Windows |
| `--log-level` | Nível mínimo de log (console e arquivo) | `RPA3003_LOG_LEVEL`, senão `INFO` |
| `--allow-concurrent` | Desliga o lock de instância única | Desligado |
| `-- ...` | Tudo depois do primeiro `--` vai para `context.extra_args` | `[]` |

Os argumentos extras aparecem no log (`Argumentos extras | [...]`). Não passe dados sensíveis por
eles.

## Códigos de saída

| Código | Significado |
|---|---|
| `0` | Sucesso |
| `1` | Erro de sistema ou inesperado (`RPASystemError`, exceções não classificadas, `SystemExit` ≠ 0 dentro de `orchestrate`) |
| `2` | Uso incorreto da linha de comando (opção desconhecida, `--env` inválido) |
| `3` | Erro de negócio (`BusinessError`) |
| `4` | Configuração, estrutura, step que não carrega ou credencial (`ConfigError`, `StepLoadError`, `CredentialError`) |
| `5` | Projeto já em execução no mesmo ambiente (lock ocupado) |
| `130` | Interrompido pelo usuário (Ctrl+C) |

A hierarquia completa de exceções está em
[Exceções e códigos de saída](../referencia/excecoes-e-codigos-de-saida.md).
