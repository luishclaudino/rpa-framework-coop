# Referência do CLI `rpa3003`

O console script `rpa3003` é instalado com o pacote. `python -m rpa_3003` é equivalente e sempre
usa o pacote do interpretador ativo. Implementação: `rpa_3003/cli.py`.

```text
rpa3003 [-h] [--version] <comando> ...
```

| Comando | Função |
|---|---|
| [`create`](#create) | Cria um projeto a partir de um template |
| [`run`](#run) | Executa o `main.py` do projeto em subprocesso |
| [`deploy`](#deploy) | Promove `workflows/dev` para `workflows/prd` |
| [`test`](#test) | Executa os testes do projeto com pytest |
| [`list`](#list) | Lista os projetos e o status de cada um |
| [`validate`](#validate) | Valida a estrutura de um projeto |
| [`templates`](#templates) | Lista os templates disponíveis |
| [`cred`](#cred) | Grava, verifica e remove credenciais |

`rpa3003 --version` imprime `rpa3003 1.0.0`. Sem comando, a ajuda vai para `stderr` e o código é
`2`.

## Regras gerais

- **Diretório de projetos** (comandos que recebem `--projects-dir`): a opção, senão
  `RPA3003_PROJECTS_DIR`, senão `projects` relativo ao diretório atual.
- **Argumentos extras**: tudo depois do primeiro `--` é repassado sem interpretação. Só `run` e
  `test` aceitam extras; nos demais comandos, o CLI imprime o uso, `Erro: argumentos após '--'
  são aceitos apenas pelos comandos run e test` e sai com `2`.
- **Erros do framework**: qualquer `RPA3003Error` não tratada imprime `Erro: <mensagem>` em
  `stderr` e sai com o código da exceção (veja
  [Exceções e códigos de saída](excecoes-e-codigos-de-saida.md)).
- **Ctrl+C**: `Operação cancelada pelo usuário.` e código `130`.
- **Exceção inesperada**: registrada com traceback no console e código `1`.
- **Log**: `run` e `deploy` gravam no log do projeto; os demais comandos registram só no
  console.
- **Ambiente** (`--env`): `dev` ou `prd`, sem diferenciar maiúsculas.

## create

```text
rpa3003 create [--template NOME] [--projects-dir DIR] nome
```

| Opção | Padrão | Descrição |
|---|---|---|
| `nome` | — | Nome do projeto: `^[a-z][a-z0-9_]{2,49}$`, não pode ser palavra reservada do Python nem módulo da biblioteca padrão |
| `--template NOME` | `example` | Template de origem (veja `rpa3003 templates`) |

Cria o projeto de forma transacional (numa pasta temporária renomeada no fim: em caso de falha,
nada fica pela metade), imprime a árvore criada e `Próximo passo: rpa3003 run <nome> --env dev`.

| Código | Situação |
|---|---|
| `0` | Projeto criado |
| `4` | Nome inválido (`Nome de projeto inválido ...`), projeto já existente (`Projeto '<nome>' já existe em <dir>`), template inexistente ou inválido |
| `1` | Falha de escrita em disco |

## run

```text
rpa3003 run [--env {dev,prd}] [--user USER] [--log-level NIVEL] [--allow-concurrent]
            [--projects-dir DIR] nome [-- argumentos extras]
```

| Opção | Padrão | Descrição |
|---|---|---|
| `--env` | `RPA3003_ENV`, senão `dev` | Ambiente da execução |
| `--user USER` | Usuário do Windows | Campo `[user]` do log e `context.user` |
| `--log-level NIVEL` | `RPA3003_LOG_LEVEL`, senão `INFO` | `TRACE`, `DEBUG`, `INFO`, `SUCCESS`, `WARNING`, `ERROR`, `CRITICAL` |
| `--allow-concurrent` | Desligado | Desliga o lock de instância única |
| `-- ...` | — | Vai para `context.extra_args` |

Fluxo:

1. Valida a estrutura do projeto **só para o ambiente efetivo**. Com problemas, imprime
   `Projeto '<nome>' inválido:` e uma linha `- <problema>` para cada um (em `stderr`) e sai com
   `4`.
2. Executa `<python atual> -X utf8 <raiz>/main.py` com a raiz como diretório de trabalho e
   `PYTHONIOENCODING=utf-8`. As opções `--env`, `--user`, `--log-level` e `--allow-concurrent`
   são repassadas só se informadas; os extras vão depois de `--`.
3. Sai com o código de saída do `main.py` (veja a tabela em
   [Exceções e códigos de saída](excecoes-e-codigos-de-saida.md)).

`python main.py [--env ...] [--user ...] [--log-level ...] [--allow-concurrent] [-- extras]`,
na pasta do projeto, executa o mesmo fluxo sem a validação estática prévia.

## deploy

```text
rpa3003 deploy [--dry-run] [--prune] [--no-backup] [--yes] [--user USER] [--projects-dir DIR] nome
```

| Opção | Descrição |
|---|---|
| `--dry-run` | Mostra o plano e sai com `0`, sem alterar nada |
| `--prune` | Remove de `prd` os arquivos que não existem em `dev` |
| `--no-backup` | Não guarda a versão anterior de `prd` em `.deploy_backups/` |
| `--yes` | Aplica sem confirmação. Obrigatório quando a entrada padrão não é um terminal |
| `--user USER` | Usuário registrado na auditoria (log e `deploy.json`) |

Saída:

```text
Plano de deploy dev → prd do projeto 'conciliacao_bancaria':
  + baixa_extrato.py
  ~ prepara_ambiente.py
  - script_antigo.py
  = rascunho.py (somente em prd; use --prune para remover)
adicionados=1 modificados=1 removidos=1 mantidos=1 inalterados=3
Aplicar 3 alteração(ões) em workflows/prd do projeto 'conciliacao_bancaria'? [s/N]: s
Deploy concluído: adicionados=1 ... Backup: C:\...\.deploy_backups\prd_20261124-170512
```

(Na prática, `-` e `=` não aparecem juntos para o mesmo arquivo: sem `--prune`, um arquivo só de
`prd` é `=`; com `--prune`, é `-`.)

| Código | Situação |
|---|---|
| `0` | Aplicado, simulado (`--dry-run`), nada a aplicar (`Nenhuma alteração para implantar: ...`) ou cancelado na confirmação (`Deploy cancelado.`) |
| `1` | Falha na aplicação (`DeployError`), com `prd` restaurado |
| `2` | Entrada não interativa sem `--yes`: `Erro: confirmação necessária; use --yes em execuções não interativas` |
| `4` | Estrutura de `dev` ou do `main.py` inválida (`Erro: ...` seguido de `- <problema>`) |
| `5` | Execução em `prd` em andamento (lock ocupado) |

Só `s` ou `S` confirmam. No Windows, uma entrada redirecionada de `NUL` é tratada como terminal:
a pergunta é feita, o fim de arquivo vale como "não" e o comando sai com `0` e `Deploy
cancelado.`. Em automação, use sempre `--yes`. Detalhes em
[Deploy e operação](../usuario/10-deploy-e-operacao.md).

## test

```text
rpa3003 test [--env {dev,prd}] [--projects-dir DIR] nome [-- argumentos do pytest]
```

| Opção | Padrão | Descrição |
|---|---|---|
| `--env` | `dev` | Ambiente sob teste, repassado aos testes em `RPA3003_ENV` |
| `-- ...` | — | Argumentos do pytest |

Imprime `Executando testes do projeto '<nome>' (env=<env>)` e executa
`<python atual> -X utf8 -m pytest [<raiz>/tests] [extras]` com a raiz como diretório de trabalho.
O caminho `tests` só é incluído se os extras não escolherem arquivos ou testes.

| Código | Situação |
|---|---|
| `0`–`5` | Códigos do pytest (`0` passou, `1` falhas, `2` interrompido, `3` erro interno, `4` uso, `5` nenhum teste) |
| `4` | Projeto sem `tests/` (`Projeto '<nome>' não possui a pasta tests/`) ou pytest não instalado (`Erro: pytest não instalado. Instale com: pip install "rpa-3003[test]"`) |

## list

```text
rpa3003 list [--projects-dir DIR]
```

Lista os subdiretórios do diretório de projetos que contêm `main.py`, validando cada um (dev e
prd):

```text
NOME                  STATUS
conciliacao_bancaria  válido
cadastro_fornecedor   inválido (2 problemas)
```

Sem projetos: `Nenhum projeto encontrado em <dir>`. Sai sempre com `0`.

## validate

```text
rpa3003 validate [--env {dev,prd}] [--projects-dir DIR] nome
```

Valida sem importar código: itens obrigatórios (`workflows/__init__.py`,
`workflows/dev/__init__.py`, `workflows/prd/__init__.py`, `logs/`, `data/`, `main.py`,
`global_vars.py`), steps chamados no `main.py` e a assinatura de `run` em cada step e no
`on_error.py`. Sem `--env`, valida `dev` e `prd`.

| Código | Saída |
|---|---|
| `0` | `Projeto '<nome>' válido.` |
| `4` | `Projeto '<nome>' inválido:` e uma linha `- <caminho>: <problema>` por problema (em `stdout`) |

As mensagens possíveis estão em [Solução de problemas](../usuario/11-solucao-de-problemas.md#estrutura-e-carga-dos-steps-código-4).

## templates

```text
rpa3003 templates
```

Uma linha `<nome> — <descrição> (v<versão>)` por template válido em `rpa_3003/templates/`.
Templates com `template.json` inválido são ignorados com `WARNING`. Sem templates:
`Nenhum template disponível.`.

## cred

```text
rpa3003 cred set    [--provider P] --username USER [--password-stdin] target
rpa3003 cred check  [--provider P] target
rpa3003 cred delete [--provider P] [--yes] target
```

`--provider` aceita `windows`, `env` ou `memory` (padrão: `RPA3003_CREDENTIAL_PROVIDER`, senão
`windows` no Windows e `env` nos demais sistemas). O target segue
`rpa3003/<projeto>/<env>/<alias>`.

| Subcomando | Comportamento | Saída de sucesso |
|---|---|---|
| `set` | Senha por prompt oculto com confirmação (`Senha:` / `Confirme a senha:`) ou, com `--password-stdin`, da primeira linha da entrada padrão. Substitui se existir | `Credencial '<target>' gravada para o usuário '<usuário>'` |
| `check` | Lê a credencial e mostra só o usuário | `Credencial encontrada: usuário=<usuário>` |
| `delete` | Pede confirmação `[s/N]`, salvo `--yes` | `Credencial '<target>' removida` (ou `Operação cancelada.`) |

| Código | Situação |
|---|---|
| `0` | Sucesso ou cancelamento |
| `4` | Credencial inexistente (`check`, `delete`), senhas diferentes (`As senhas não conferem`), senha ou usuário vazios, `pywin32` ausente |

A senha nunca é aceita como argumento. Os providers `env` e `memory` alteram só o processo do
próprio CLI: servem para teste, não para cadastro persistente.
