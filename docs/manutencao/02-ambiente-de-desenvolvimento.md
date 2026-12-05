# Ambiente de desenvolvimento

## Requisitos

- Windows 10 22H2, Windows 11 23H2+ ou Windows Server 2019/2022, x64 (o alvo do framework). A
  suíte de unidade também roda em Linux (testes marcados `windows` são ignorados), o que permite
  CI sem Windows para a maior parte do código.
- Python **3.12 ou 3.13** (o pacote exige `>=3.12`; os classificadores declaram 3.12 e 3.13).
- Git.
- Para os testes de integração: Microsoft Edge, Google Chrome (ou o Chrome for Testing baixado
  pelo Selenium Manager) e acesso ao Gerenciador de Credenciais da conta.

## Preparação

```powershell
git clone <url do repositório> rpa-framework-coop
cd rpa-framework-coop
py -3.12 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -e .[dev]
```

O extra `dev` instala `requirements-dev.txt`: pytest e plugins (`pytest-cov`, `pytest-mock`,
`pytest-timeout`), `freezegun`, `mypy`, `ruff`, `build` e os stubs `types-pywin32`,
`types-pyautogui` e `types-psutil`.

Confira:

```powershell
python -c "import rpa_3003; print(rpa_3003.__version__)"   # 1.0.0
rpa3003 --version                                           # rpa3003 1.0.0
```

### Sem Python 3.12 na máquina

Com outra versão instalada, o `uv` baixa um interpretador isolado sem mexer no sistema:

```powershell
pip install uv
$env:UV_PYTHON_INSTALL_DIR = "$env:TEMP\uv-python"
$env:UV_CACHE_DIR = "$env:TEMP\uv-cache"
uv python install 3.12 --no-bin
& (uv python find 3.12 --managed-python) -m venv .venv
.venv\Scripts\activate
pip install -e .[dev]
```

Problemas conhecidos com o Controle de Aplicativos do Windows (Smart App Control):

| Sintoma | Causa | Contorno |
|---|---|---|
| `mypy` falha com `DLL load failed` ao importar `librt` (Python 3.14) | A build cp314 do `librt` (dependência do mypy 2.x) é bloqueada | Rode o mypy num venv 3.12/3.13, ou fixe `librt==0.16.0` no venv 3.14 |
| `mypy` com `INTERNAL ERROR` de SQLite e `pytest --cov` falhando | O `_sqlite3.pyd` (não assinado) de algumas builds do `uv` é bloqueado | `mypy --no-sqlite-cache` e `pytest --no-cov` nesse venv; rode a cobertura num interpretador oficial (python.org) ou numa build do `uv` em que o `_sqlite3` carregue |

### Git Bash

Em Git Bash, defina `PYTHONIOENCODING=utf-8` para ler a saída com acentos do pytest e do CLI.

## Gates de qualidade

Obrigatórios antes de concluir qualquer mudança (PRD §12.8):

```powershell
ruff check rpa_3003 tests
ruff format --check rpa_3003 tests
mypy                      # [tool.mypy]: --strict sobre o pacote rpa_3003
pytest                    # suíte padrão com cobertura (fail-under 85)
```

O `addopts` do `pyproject.toml` já inclui `--cov=rpa_3003 --cov-fail-under=85` e
`-m 'not integration and not gui'`. Ao rodar subconjuntos, use `--no-cov` (senão a cobertura
parcial reprova a execução):

```powershell
pytest --no-cov tests/unit/core                                  # um pacote
pytest --no-cov tests/unit/core/test_config.py::test_nome -vv    # um teste
pytest --no-cov -m integration                                   # navegadores reais, Credential Manager, empacotamento
pytest --no-cov -m gui                                           # Bloco de Notas: sessão interativa ociosa
```

Mínimos de cobertura por pacote (PRD §12.4), conferidos depois de um `pytest` completo:

```powershell
coverage report --include="rpa_3003/core/*" --fail-under=90
coverage report --include="rpa_3003/utils/*" --fail-under=85
coverage report --include="rpa_3003/cli.py,rpa_3003/templates/*,rpa_3003/testing.py" --fail-under=85
coverage report --include="rpa_3003/bots/*" --fail-under=70
```

Tempos de referência: `pytest --no-cov` da unidade leva poucos segundos; o `pytest` completo
com cobertura, de 45 a 80 s (o `import pypdf` sob o tracer de cobertura é lento no 3.12); o
E2E (`tests/e2e`) cerca de 15 s; `-m integration` de 45 a 70 s e abre janelas do Chrome e do
Edge.

## Rodando o framework a partir do código

Com a instalação editável, o CLI usa o código do repositório:

```powershell
rpa3003 create meu_teste --projects-dir $env:TEMP\rpa-projetos
rpa3003 run meu_teste --projects-dir $env:TEMP\rpa-projetos
```

Prefira um diretório temporário a `projects/` do repositório: o `.gitignore` ignora `logs/` e
`data/` dos projetos, mas não os demais arquivos.

Se outro `rpa3003.exe` (de outro venv) aparecer antes no `PATH`, use `python -m rpa_3003`.

## Editor

- Configure o interpretador do venv no editor.
- `ruff` como formatador e linter (linha de 100 colunas, regras
  `E,F,W,I,N,UP,B,S,SIM,PTH,RUF,ANN`), e `mypy` em modo estrito.
- Arquivos `.tpl` do template são texto: o editor não deve formatá-los automaticamente (o
  conteúdo exato é exigido pelo PRD §11.3).
- Codificação UTF-8 e fim de linha `\n` em todos os arquivos.
