# Versionamento e distribuição

## Onde está a versão

A versão existe em **um** lugar, `rpa_3003/__init__.py`:

```python
__version__: Final[str] = "1.0.0"
```

O `setup.py` a lê com a regex `^__version__: Final\[str\] = "([^"]+)"` (sem importar o pacote).
Mantenha a linha exatamente nesse formato: anotação `Final[str]`, aspas duplas, no início da
linha. Outra forma quebra o build com `Versão não encontrada em rpa_3003/__init__.py`.

A versão aparece em:

| Lugar | Exemplo |
|---|---|
| `rpa3003 --version` | `rpa3003 1.0.0` |
| Cabeçalho de cada execução | `Ambiente de execução \| ... rpa_3003=1.0.0` |
| Projetos gerados | Variável `${framework_version}` do template (`main.py` e `README.md` do projeto registram a versão usada na criação) |
| `deploy.json` | `"framework_version": "1.0.0"` |
| Metadados da wheel | `rpa_3003-1.0.0-py3-none-any.whl` |

## Política de versão

Recomendação: versionamento semântico (`MAJOR.MINOR.PATCH`), considerando como API pública
tudo o que os projetos usam ou o que a operação monitora:

| Mudança | Versão |
|---|---|
| Correção sem mudança de contrato | PATCH |
| Função, método, opção, utilitário, navegador ou comando novo, compatível | MINOR |
| Assinatura alterada ou removida, código de saída diferente, formato de log diferente, mensagem literal alterada, estrutura de projeto diferente, Python mínimo maior | MAJOR |

Lembre-se de que todos os projetos de um servidor, inclusive os de `prd`, usam o pacote
instalado: uma versão nova muda produção sem deploy (veja
[Deploy e operação](../usuario/10-deploy-e-operacao.md#atualizando-o-framework-no-servidor)).
Publique notas da versão listando mudanças de comportamento e o que os projetos precisam ajustar.

## Dependências

| Arquivo | Conteúdo | Lido por |
|---|---|---|
| `requirements.txt` | Runtime, com faixas de versão (`selenium>=4.25,<5`, `loguru>=0.7.2,<0.8`...) e marcadores `sys_platform == "win32"` para `pywin32`/`pywinauto` | `setup.py` (`install_requires`) |
| `requirements-dev.txt` | `-r requirements.txt` + ferramentas de teste, lint, tipos e build | `setup.py` (extra `dev`) |

Extras do `setup.py`: `dev`, `test` (`pytest`, `pytest-mock`) e `ocr` (`pytesseract`).

O `read_requirements` ignora linhas vazias, comentários e `-r`. Ao subir o limite de uma
dependência importante (especialmente o Selenium, por causa do modo IE), rode os testes de
integração.

## Build

```powershell
pip install build          # já incluído no extra dev
python -m build            # gera dist/rpa_3003-<versão>.tar.gz e dist/rpa_3003-<versão>-py3-none-any.whl
```

Pontos do empacotamento:

- `find_namespace_packages(include=["rpa_3003", "rpa_3003.*"], exclude=[...__pycache__...])`:
  os diretórios do template não têm `__init__.py` e entram como pacotes de dados.
- `package_data={"rpa_3003": ["templates/**/*", "templates/**/.*"]}` leva o template para a
  wheel, e `exclude_package_data={"": ["*.py[cod]"]}` impede que bytecode de
  `templates/__pycache__/` vá junto.
- `MANIFEST.in` inclui os `requirements*.txt` (lidos pelo `setup.py` durante o build a partir
  do sdist) e o template, e exclui `__pycache__`/bytecode.
- `python_requires=">=3.12"`: o pip recusa a instalação em versões anteriores.
- Entry point: `rpa3003=rpa_3003.cli:main`.

Depois de mexer em `setup.py`, `MANIFEST.in` ou no template, confira a wheel:

```powershell
python -c "import glob, zipfile; z = zipfile.ZipFile(sorted(glob.glob('dist/*.whl'))[-1]); n = z.namelist(); print(len([x for x in n if x.startswith('rpa_3003/templates/example/')]), [x for x in n if x.endswith(('.pyc', '.pyo'))])"
```

A saída esperada é `19 []`: os 19 arquivos de `templates/example/` e nenhum bytecode. O teste
`tests/integration/test_packaging.py` faz essa verificação, instala a wheel num venv limpo e roda
`rpa3003 --version` e `rpa3003 templates`:

```powershell
pytest --no-cov -m integration tests/integration/test_packaging.py
```

## Publicação de uma versão

1. Atualize `__version__`.
2. Rode os gates, o `-m integration` e, se tocou no desktop, o `-m gui`, numa máquina Windows de
   referência (idealmente também num Windows Server).
3. `python -m build` e a conferência da wheel.
4. Escreva as notas da versão.
5. Crie a tag no Git (`v1.1.0`).
6. Publique a wheel no repositório interno de pacotes (índice privado ou pasta compartilhada).

Instalação nos servidores:

```powershell
C:\rpa\venv\Scripts\pip install \\servidor\pacotes\rpa_3003-1.1.0-py3-none-any.whl
# ou, com índice interno:
C:\rpa\venv\Scripts\pip install --index-url https://pypi.interno/simple "rpa-3003==1.1.0"
```

Para voltar, reinstale a wheel anterior.
