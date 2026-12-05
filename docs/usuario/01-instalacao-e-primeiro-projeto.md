# Instalação e primeiro projeto

Este guia cobre a instalação do framework, a criação de um projeto e o que cada arquivo gerado
faz. Ao final você terá um robô de exemplo executando em `dev` e em `prd`, com log e testes.

## Conceitos em um minuto

- O **framework** (`rpa_3003`) é instalado uma vez por máquina (num venv). Ele fornece o CLI
  `rpa3003`, o motor de execução, logging, credenciais, navegadores, automação desktop e
  utilitários.
- Cada **projeto** é um robô: uma pasta dentro do diretório de projetos (`projects/`), gerada por
  `rpa3003 create` a partir de um template.
- Cada projeto tem dois **ambientes**: `dev` (desenvolvimento) e `prd` (produção). O código dos
  steps existe em duas cópias físicas, `workflows/dev` e `workflows/prd`. Você edita só `dev`, e
  `rpa3003 deploy` promove o código para `prd`.
- Um robô é uma sequência de **steps**: módulos Python de nome livre, cada um com uma função
  `run(context, ...)`. O `main.py` do projeto chama os steps na ordem do processo.

## Requisitos

| Item | Requisito |
|---|---|
| Sistema | Windows 10 22H2, Windows 11 23H2+ ou Windows Server 2019/2022, x64 |
| Python | 3.12 ou superior (o `pip install` recusa versões anteriores) |
| Navegadores | Google Chrome e/ou Microsoft Edge, conforme o robô. O modo IE usa o Edge com o IEDriverServer (prefira o de 32 bits) |
| Automação desktop | Sessão do Windows ativa e desbloqueada |
| Rede | O Selenium Manager baixa os drivers sob demanda. Sem internet, deixe os drivers numa pasta e aponte `RPA3003_DRIVERS_DIR` para ela |

O pacote importa em Linux (para a CI de unidade), mas credenciais do Windows, DPAPI, `DesktopBot`
e o modo IE só funcionam no Windows.

## Instalação

### Estação de desenvolvimento

Para desenvolver robôs (e, se for o caso, o próprio framework), instale a partir do repositório,
em modo editável e com o extra `dev`:

```powershell
cd C:\rpa\rpa-framework
python -m venv C:\rpa\venv
C:\rpa\venv\Scripts\activate
pip install -e .[dev]
```

O extra `dev` traz pytest, cobertura, mypy, ruff e build. Se o `import win32cred` falhar depois da
instalação (DLLs do pywin32 não registradas), rode uma vez:

```powershell
python C:\rpa\venv\Scripts\pywin32_postinstall.py -install
```

### Servidor de robôs

Em servidores, instale a wheel gerada pela equipe que mantém o framework (veja
[Versionamento e distribuição](../manutencao/08-versionamento-e-distribuicao.md)):

```powershell
python -m venv C:\rpa\venv
C:\rpa\venv\Scripts\activate
pip install C:\pacotes\rpa_3003-1.0.0-py3-none-any.whl
# Para rodar `rpa3003 test` no servidor (opcional):
pip install "C:\pacotes\rpa_3003-1.0.0-py3-none-any.whl[test]"
```

| Extra | Conteúdo | Quando instalar |
|---|---|---|
| `dev` | pytest, pytest-cov, pytest-mock, pytest-timeout, freezegun, mypy, ruff, build, stubs | Desenvolvimento do framework |
| `test` | pytest e pytest-mock | Para rodar `rpa3003 test` numa máquina que só executa robôs |
| `ocr` | pytesseract | Para `images_utils.ocr_image` (exige o Tesseract instalado) |

### Verificação

```powershell
rpa3003 --version        # rpa3003 1.0.0
rpa3003 templates        # example — Projeto RPA de exemplo com workflows dev/prd, ... (v1.0.0)
```

Se o diretório `Scripts` do venv não estiver no `PATH` (comum em servidores), use
`python -m rpa_3003` no lugar de `rpa3003`. O mesmo vale quando outro programa chamado
`rpa3003.exe` aparece antes no `PATH`: `python -m rpa_3003` sempre usa o pacote do interpretador
ativo.

## Onde ficam os projetos

O CLI procura o diretório de projetos nesta ordem:

1. A opção `--projects-dir DIR` do comando.
2. A variável de ambiente `RPA3003_PROJECTS_DIR`.
3. A pasta `projects` relativa ao **diretório atual**.

O padrão depende de onde você abre o terminal. Em servidores, defina `RPA3003_PROJECTS_DIR`
com um caminho absoluto (ou passe `--projects-dir` no Agendador) para não depender do diretório
de trabalho:

```powershell
[Environment]::SetEnvironmentVariable("RPA3003_PROJECTS_DIR", "C:\rpa\rpa-framework\projects", "Machine")
```

As demais variáveis `RPA3003_*` estão em
[Configuração e credenciais](04-configuracao-e-credenciais.md#variáveis-de-ambiente-do-framework).

## Criar um projeto

```powershell
rpa3003 create conciliacao_bancaria
```

```text
Projeto 'conciliacao_bancaria' criado em C:\rpa\rpa-framework\projects\conciliacao_bancaria
conciliacao_bancaria/
├── data/
│   ├── input/
│   │   └── .gitkeep
│   ├── output/
│   │   └── .gitkeep
│   └── temp/
│       └── .gitkeep
├── logs/
│   └── .gitkeep
├── tests/
│   ├── fixtures/
│   │   └── .gitkeep
│   ├── conftest.py
│   ├── pytest.ini
│   ├── test_global_vars.py
│   └── test_steps.py
├── workflows/
│   ├── dev/
│   │   ├── __init__.py
│   │   ├── finaliza_processo.py
│   │   ├── gera_relatorio.py
│   │   ├── on_error.py
│   │   └── prepara_ambiente.py
│   ├── prd/
│   │   ├── __init__.py
│   │   ├── finaliza_processo.py
│   │   ├── gera_relatorio.py
│   │   ├── on_error.py
│   │   └── prepara_ambiente.py
│   └── __init__.py
├── global_vars.py
├── main.py
└── README.md
Próximo passo: rpa3003 run conciliacao_bancaria --env dev
```

### Regras do nome

O nome do projeto vira nome de pasta e aparece em imports, targets de credencial e nomes de log.
Ele precisa:

- casar com `^[a-z][a-z0-9_]{2,49}$`: letras minúsculas, dígitos e `_`, começando por letra,
  com 3 a 50 caracteres;
- não ser palavra reservada do Python (`class`, `import`...);
- não ser nome de módulo da biblioteca padrão (`email`, `csv`, `json`, `logging`, `test`,
  `calendar`...). Esse caso costuma surpreender: `rpa3003 create email` é recusado.

Prefira nomes de até 25 caracteres: acima disso, algumas docstrings do projeto gerado passam de
100 colunas e o `ruff` acusa `E501` (a execução não é afetada).

Nome inválido, projeto já existente ou template inexistente encerram com código `4` e uma linha
`Erro: ...` em `stderr`. A criação é transacional: o projeto é montado num diretório temporário
(`.<nome>.tmp-<token>`) ao lado do destino e só aparece com o nome final quando está completo.
Em caso de falha, nada fica para trás.

## Anatomia do projeto gerado

| Arquivo ou pasta | Papel | Quem edita |
|---|---|---|
| `main.py` | Define `orchestrate(context, steps)`: a ordem dos steps e o repasse de dados entre eles. Termina com `run_project(PROJECT_ROOT, orchestrate, sys.argv[1:])` | Você. Vale para `dev` **e** `prd` |
| `global_vars.py` | Configurações por ambiente (`EnvSettings`, `SETTINGS`), aliases e targets de credenciais (`CREDENTIAL_TARGETS`) e o helper `get_credential(alias, env)` | Você. Vale para `dev` **e** `prd` |
| `workflows/__init__.py` | Torna `workflows` um pacote | Não edite |
| `workflows/dev/` | Um módulo por step, mais o `on_error.py` opcional e módulos auxiliares | Você |
| `workflows/prd/` | Cópia promovida de `dev` | **Somente** `rpa3003 deploy` |
| `workflows/<env>/__init__.py` | Identifica o ambiente; o deploy nunca o copia | Não edite |
| `tests/` | Testes pytest do projeto, com `pytest.ini`, `conftest.py` e `fixtures/` próprios | Você |
| `logs/` | Logs diários `<projeto>_AAAA-MM-DD.log` e `screenshots/` | O framework |
| `data/input`, `data/output`, `data/temp` | Entrada, saída e temporários do robô | O robô |
| `README.md` | Documentação do projeto para a operação | Você |

Durante a execução também podem aparecer `.rpa3003_dev.lock`/`.rpa3003_prd.lock` (o lock de
instância única, removido ao final) e, depois do primeiro deploy, `.deploy_backups/`.

### O `main.py` gerado

```python
from rpa_3003.core.workflow import ExecutionContext, Steps, run_project

PROJECT_ROOT: Path = Path(__file__).resolve().parent


def orchestrate(context: ExecutionContext, steps: Steps) -> None:
    """Chama os steps na ordem do processo, repassando os dados de um para o outro."""
    steps.prepara_ambiente.run(context)
    relatorio = steps.gera_relatorio.run(context)
    steps.finaliza_processo.run(context, relatorio)


if __name__ == "__main__":
    raise SystemExit(run_project(PROJECT_ROOT, orchestrate, sys.argv[1:]))
```

- `steps.<nome>` entrega o módulo `workflows/<env>/<nome>.py` do ambiente da execução. O
  `main.py` nunca importa `workflows.dev` ou `workflows.prd` diretamente.
- O retorno de um step é repassado ao próximo como argumento (`relatorio`).
- `run_project` cuida de argumentos, logging, lock, carregamento dos steps, tratamento de erro e
  código de saída. O detalhamento está em
  [Workflow, steps e tratamento de erros](03-workflow-steps-e-erros.md).

### Os steps de exemplo

| Step | O que faz |
|---|---|
| `prepara_ambiente.py` | Cria as pastas de runtime, limpa `data/temp` e, se `use_browser=True` em `global_vars.py`, inicia o navegador e o guarda em `context.shared["browser"]` |
| `gera_relatorio.py` | Abre a URL configurada (se houver navegador), monta uma lista de itens, grava `data/output/relatorio_<run_id>.json` e retorna o caminho |
| `finaliza_processo.py` | Recebe o caminho do relatório, fecha o navegador e limpa `data/temp` |
| `on_error.py` | Chamado pelo framework só quando algo falha: fecha o navegador e registra o status, o step e o erro |

O exemplo roda sem credenciais, rede ou navegador (`use_browser=False`).

## Primeira execução

```powershell
rpa3003 run conciliacao_bancaria
```

Sem `--env` e sem `RPA3003_ENV`, a execução acontece em `dev`. Produção nunca é implícita. O log
aparece no console (`stderr`) e no arquivo:

```text
[2026-12-03 22:47:04] [INFO] [workflow.py] [756] [ana] Iniciando execução | projeto=conciliacao_bancaria env=dev run_id=20261203-224704-8312a9
[2026-12-03 22:47:04] [INFO] [workflow.py] [762] [ana] Ambiente de execução | usuário=ana host=PC-ANA pid=15772 python=3.12.10 rpa_3003=1.0.0
[2026-12-03 22:47:05] [INFO] [workflow.py] [217] [ana] Iniciando step 'prepara_ambiente'
[2026-12-03 22:47:05] [INFO] [prepara_ambiente.py] [19] [ana] Preparando ambiente do projeto conciliacao_bancaria
[2026-12-03 22:47:05] [INFO] [workflow.py] [224] [ana] Step 'prepara_ambiente' finalizado em 0.00s
[2026-12-03 22:47:05] [INFO] [workflow.py] [217] [ana] Iniciando step 'gera_relatorio'
[2026-12-03 22:47:05] [INFO] [gera_relatorio.py] [23] [ana] Executando tarefa principal (env=dev)
[2026-12-03 22:47:05] [SUCCESS] [gera_relatorio.py] [49] [ana] Relatório gerado: C:\rpa\rpa-framework\projects\conciliacao_bancaria\data\output\relatorio_20261203-224704-8312a9.json
[2026-12-03 22:47:05] [INFO] [workflow.py] [224] [ana] Step 'gera_relatorio' finalizado em 0.01s
[2026-12-03 22:47:05] [INFO] [workflow.py] [217] [ana] Iniciando step 'finaliza_processo'
[2026-12-03 22:47:05] [INFO] [finaliza_processo.py] [26] [ana] Execução concluída com sucesso. Relatório: C:\rpa\...\relatorio_20261203-224704-8312a9.json
[2026-12-03 22:47:05] [INFO] [workflow.py] [224] [ana] Step 'finaliza_processo' finalizado em 0.00s
[2026-12-03 22:47:05] [INFO] [workflow.py] [859] [ana] Execução finalizada | status=success duração=00:00:00 exit_code=0 failed_step=-
```

O que aconteceu:

1. O CLI validou a estrutura do projeto para o ambiente `dev` (sem importar código) e executou
   `python -X utf8 main.py` num subprocesso, com a pasta do projeto como diretório de trabalho.
2. `run_project` configurou o log (`logs/conciliacao_bancaria_2026-12-03.log`), gerou o `run_id`
   e registrou o cabeçalho.
3. O lock `.rpa3003_dev.lock` foi criado, e os três steps chamados no `main.py` (mais o
   `on_error.py`) foram importados **antes** de qualquer um rodar.
4. `orchestrate` chamou os steps em ordem. Cada chamada registrou início, fim e duração.
5. O rodapé registrou o status e o código de saída (`0`). O lock foi removido.

Para executar em produção:

```powershell
rpa3003 run conciliacao_bancaria --env prd
```

Também é possível executar o `main.py` diretamente, com as mesmas opções:

```powershell
cd C:\rpa\rpa-framework\projects\conciliacao_bancaria
python main.py --env prd --log-level DEBUG
```

A diferença: `rpa3003 run` valida a estrutura antes e imprime a lista de problemas. A execução
direta descobre os mesmos problemas ao carregar os steps e encerra com código `4` e o erro no log.

## Testes do projeto

O template já vem com 8 testes:

```powershell
rpa3003 test conciliacao_bancaria             # contra workflows/dev
rpa3003 test conciliacao_bancaria --env prd   # os mesmos testes contra workflows/prd
```

```text
Executando testes do projeto 'conciliacao_bancaria' (env=dev)
...
tests\test_global_vars.py ......                                         [ 75%]
tests\test_steps.py ..                                                   [100%]
============================== 8 passed in 3.48s ==============================
```

Os testes rodam com `logs/` e `data/` redirecionados para pastas temporárias e com credenciais em
memória. Veja [Testes do projeto](09-testes-do-projeto.md).

## Comandos úteis no dia a dia

```powershell
rpa3003 list                                  # NOME / STATUS de todos os projetos
rpa3003 validate conciliacao_bancaria         # problemas de estrutura em dev e prd
rpa3003 validate conciliacao_bancaria --env dev
rpa3003 deploy conciliacao_bancaria --dry-run # o que mudaria em prd
```

A referência completa está em [CLI](../referencia/cli.md).

## Próximos passos

- Construa um robô de verdade seguindo o [tutorial](02-tutorial-robo-completo.md).
- Leia [Workflow, steps e tratamento de erros](03-workflow-steps-e-erros.md) antes de escrever o
  primeiro step próprio: ele explica as regras que o framework verifica.
