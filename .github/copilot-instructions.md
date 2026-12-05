# Instruções do repositório rpa_3003

Framework RPA em Python 3.12+ para Windows. O pacote `rpa_3003/` oferece workflow de steps,
logging, credenciais, navegadores (Selenium), automação desktop e utilitários; os robôs ficam em
`projects/<nome>/` e são criados e executados pelo CLI `rpa3003`. O `PRD_claude.md` é normativo:
assinaturas Python e mensagens entre aspas nele são contrato.

## Qual agente usar

- Construir ou alterar um robô (`projects/**`): agente **rpa-developer**
  (`.github/agents/rpa-developer.agent.md`).
- Alterar o framework (`rpa_3003/**`, `tests/**`, `docs/**`, empacotamento): agente
  **fw-developer** (`.github/agents/fw-developer.agent.md`).
- Sem agente selecionado, siga as regras do agente correspondente à pasta que está mudando.

## Layout

- `rpa_3003/core` (exceções, config, logger, credenciais, workflow, deploy), `rpa_3003/utils`
  (`*_utils.py`), `rpa_3003/bots` (`browser_selenium.py`, `desktop_bot.py`), `rpa_3003/cli.py`,
  `rpa_3003/templates/example/`, `rpa_3003/testing.py`.
- `tests/unit/<pacote>/test_<modulo>.py`, `tests/e2e`, `tests/integration` (marcador
  `integration`), `tests/performance`.
- `docs/usuario` (uso), `docs/referencia` (CLI, API, exceções), `docs/manutencao` (internos,
  receitas de extensão, convenções). `CLAUDE.md` resume arquitetura e comandos.
- Robô: `main.py` (`orchestrate(context, steps)`), `global_vars.py` (configuração por ambiente),
  `workflows/dev/` (steps `run(context, ...)` e `on_error.py`), `workflows/prd/` (só via deploy),
  `tests/`.

## Comandos

```powershell
pip install -e .[dev]                 # venv com Python 3.12 ou 3.13
ruff check rpa_3003 tests
ruff format --check rpa_3003 tests
mypy                                  # --strict sobre rpa_3003
pytest                                # cobertura mínima de 85%; subconjuntos com --no-cov
rpa3003 validate <proj> --env dev
rpa3003 test <proj>
```

## Regras que valem para qualquer mudança

- Docstrings (estilo Google), logs, mensagens de exceção e saídas do CLI em português do Brasil;
  identificadores do framework em inglês.
- Nenhuma senha, token ou segredo em código, log, mensagem de exceção, argumento de linha de
  comando, teste (só valores falsos) ou commit. Credenciais vêm do Gerenciador de Credenciais do
  Windows via `get_credential`.
- Robôs reaproveitam `core`, `utils` e `bots` em vez de reescrever o que já existe (CSV, JSON,
  datas e dias úteis, arquivos, e-mail, PDF, ZIP, retentativas, logging). Capacidade genérica
  nova vai para o framework, não para um projeto.
- Nunca edite `projects/*/workflows/prd/`: ele só muda por `rpa3003 deploy`.
- Camadas do framework: `cli` → `templates`/`bots` → `utils` → `core`; nunca o inverso.
- Use `pathlib`, logger (`get_logger()` ou `context.logger`) em vez de `print`, escrita atômica
  de arquivos e exceções de terceiros encapsuladas (`raise ... from exc`).
- Erro de negócio é `BusinessError` (código 3, sem retentativa); falha técnica é
  `RPASystemError` (código 1, retentável); configuração é `ConfigError` (código 4).
- Arquivo novo fora da árvore do PRD (§7.1/§12.3) é registrado no `README.md`, §14.
- Mudança de API pública atualiza `docs/` e o catálogo de `.github/agents/rpa-developer.agent.md`.
- Peça confirmação antes de `rpa3003 deploy` sem `--dry-run`, de executar robôs em `prd`, de
  rodar testes `integration` ou `gui` e de instalar pacotes.

## Na revisão de código, verifique

- Segredos expostos em código, logs, exceções ou testes.
- Código de robô que reimplementa função existente em `rpa_3003` ou que altera
  `workflows/prd/`.
- Violação das camadas, imports pesados no nível de módulo dos `__init__.py` do framework.
- `__all__`, testes (sucesso, erro e bordas), `docs/` e catálogo do `rpa-developer` atualizados
  junto com mudanças de API.
- Assinaturas e mensagens divergentes do PRD sem registro no `README.md`, §14.
