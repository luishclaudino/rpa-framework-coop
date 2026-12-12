# Deploy e operação

Este documento cobre a promoção de `dev` para `prd`, os backups, a preparação do servidor, o
agendamento e o acompanhamento das execuções em produção. O código do deploy está em
`rpa_3003/core/deploy.py`.

## O modelo de ambientes

- `workflows/dev/` e `workflows/prd/` são **cópias físicas** dos steps. Execuções em `prd` usam só
  `workflows/prd/`.
- Você edita só `dev`. `prd` muda apenas por `rpa3003 deploy`.
- `main.py`, `global_vars.py` e `tests/` existem **uma vez** e valem para os dois ambientes: uma
  alteração neles chega a produção na próxima execução, sem deploy.
- Produção nunca é implícita: sem `--env prd` (ou `RPA3003_ENV=prd`), tudo roda em `dev`.

## Fluxo recomendado

```powershell
rpa3003 validate conciliacao_bancaria                  # 1. estrutura de dev e prd
rpa3003 test conciliacao_bancaria                      # 2. testes contra dev
rpa3003 deploy conciliacao_bancaria --dry-run          # 3. revise o plano
rpa3003 deploy conciliacao_bancaria                    # 4. aplique (confirme com s)
rpa3003 test conciliacao_bancaria --env prd            # 5. os mesmos testes contra prd
```

Se o `main.py` passou a chamar um step novo, `--env prd` falha com código `4` entre a alteração
do `main.py` e o deploy. Faça os dois juntos, numa janela sem execuções agendadas.

## `rpa3003 deploy`

```text
rpa3003 deploy <nome> [--dry-run] [--prune] [--no-backup] [--yes] [--user USER] [--projects-dir DIR]
```

| Opção | Efeito |
|---|---|
| `--dry-run` | Mostra o plano e sai, sem alterar nada |
| `--prune` | Remove de `prd` os arquivos que não existem mais em `dev` |
| `--no-backup` | Não guarda a versão anterior de `prd` |
| `--yes` | Aplica sem pedir confirmação (obrigatório em execuções não interativas) |
| `--user USER` | Usuário registrado na auditoria (padrão: usuário do Windows) |

### O plano

O plano compara os arquivos de `dev` e `prd` por SHA-256:

| Símbolo | Ação | Significado |
|---|---|---|
| `+` | `adicionado` | Existe só em `dev`; será copiado |
| `~` | `modificado` | Conteúdo diferente; `prd` receberá a versão de `dev` |
| `-` | `removido` | Existe só em `prd` e `--prune` foi usado; será apagado |
| `=` | `mantido` | Existe só em `prd`, sem `--prune`: `somente em prd; use --prune para remover` |
| (omitido) | `inalterado` | Igual nos dois |

A última linha resume: `adicionados=4 modificados=4 removidos=0 mantidos=0 inalterados=0`. Sem
nada a aplicar, o comando imprime `Nenhuma alteração para implantar: workflows/prd já está igual
a workflows/dev.` e sai com `0`.

Entram no plano todos os arquivos de `workflows/dev/`, inclusive subpastas e módulos auxiliares.
São ignorados `__pycache__/`, `.pytest_cache/`, `.mypy_cache/`, `*.pyc`, `*.pyo`, `*.tmp`,
`*.bak`, `~*`, `Thumbs.db`, `.DS_Store` e o `__init__.py` da raiz do ambiente (cada ambiente
mantém o seu).

Antes de planejar, a estrutura do projeto é validada (ignorando problemas da própria
`workflows/prd/`, que o deploy vai corrigir). Com problemas em `dev` ou no `main.py`, o comando
lista os problemas e sai com código `4`.

### O que a aplicação faz

1. Adquire o lock de `prd` (o mesmo das execuções). Com uma execução em `prd` em andamento, o
   deploy sai com código `5` sem alterar nada; uma execução iniciada durante o deploy também sai
   com `5`.
2. Registra `Deploy iniciado | projeto=... origem=dev destino=prd usuário=...` no log do projeto.
3. Confere que os arquivos de `dev` não mudaram desde o plano. Se mudaram: `workflows/dev foi
   alterado após o planejamento; execute o deploy novamente` (código `1`).
4. Monta uma cópia de `prd` com as alterações em `workflows/.prd_staging_<hex>/` e registra
   `Deploy: <ação> <arquivo>` para cada arquivo.
5. Troca os diretórios com `os.rename`: o `prd` atual vira `.deploy_backups/prd_<AAAAMMDD-HHMMSS>/`
   e o staging vira `prd`. A troca é atômica do ponto de vista de quem executa: não existe um
   `prd` pela metade.
6. Valida a estrutura de novo. Se a troca ou a validação falhar, o `prd` anterior é restaurado
   (`Falha no deploy; workflows/prd restaurado: <erro>`, código `1`).
7. Grava `deploy.json` no diretório do backup, mantém os 10 backups mais recentes e registra
   `Deploy concluído | ...`.

A saída final: `Deploy concluído: <resumo>. Backup: <caminho>`.

### Erros comuns

| Mensagem | Causa e ação |
|---|---|
| `Erro: Projeto já em execução (pid=..., início=...)` (código `5`) | Uma execução em `prd` está rodando. Espere terminar |
| `Erro: confirmação necessária; use --yes em execuções não interativas` (código `2`) | A entrada não é um terminal (pipeline, CI). Use `--yes` |
| `workflows/dev foi alterado após o planejamento...` | Um arquivo de `dev` mudou entre o plano e a aplicação. Rode o deploy de novo |
| `PermissionError` / `Falha no deploy; workflows/prd restaurado` | Algum processo mantém um arquivo de `prd` aberto (editor, antivírus, Explorer). Feche-o e repita; o framework já tenta a troca 3 vezes |
| `Operação cancelada pelo usuário.` (código `130`) | Ctrl+C durante o deploy. Se a troca já tinha começado, `prd` volta à versão anterior (`WARNING` `Deploy interrompido; workflows/prd restaurado` no log) |
| `workflows/prd` sumiu depois de uma queda de energia ou de o processo ser morto à força | O rollback não teve como rodar. A versão anterior está no `prd_*` mais recente de `.deploy_backups/`: copie-a para `workflows\prd` (veja [Restaurar uma versão anterior](#restaurar-uma-versão-anterior)) |

Em automação, **sempre** passe `--yes`. No Windows, uma entrada redirecionada de `NUL`
(`< NUL`) é tratada como terminal: o comando mostra a pergunta, lê o fim de arquivo como "não" e
sai com `Deploy cancelado.` e código `0`, sem aplicar nada e sem erro.

## Backups e auditoria

```text
projects/conciliacao_bancaria/
└── .deploy_backups/
    ├── prd_20261124-170512/     # prd como estava antes do deploy de 24/11 às 17:05
    │   ├── deploy.json          # o que esse deploy alterou
    │   ├── prepara_ambiente.py
    │   └── ...
    └── prd_20261201-091044/
```

- Cada backup é o `prd` **anterior** ao deploy, mais o `deploy.json` desse deploy.
- `deploy.json`: `deployed_at`, `user`, `framework_version`, `prune` e `changes` (para cada
  arquivo: `path`, `action`, `source_sha256`, `target_sha256`).
- O log do projeto (`logs/<projeto>_AAAA-MM-DD.log`) guarda a trilha: início, cada arquivo e
  conclusão, com o usuário.
- Ficam os 10 backups mais recentes; os mais antigos são removidos a cada deploy.

### Restaurar uma versão anterior

Não há comando de rollback. Para voltar à versão de um backup:

1. Desabilite a tarefa agendada e confirme que não há execução em `prd` (o arquivo
   `.rpa3003_prd.lock` não existe, ou o PID dele não está rodando).
2. Renomeie `workflows\prd` para fora do caminho (por exemplo, `workflows\prd_falho`).
3. **Copie** (não mova) o backup desejado para `workflows\prd`.
4. Apague `workflows\prd\deploy.json` e a pasta `__pycache__`, se houver.
5. Confira se o `main.py` atual só chama steps que existem nessa versão:
   `rpa3003 validate <proj> --env prd`. O `main.py` não faz parte do backup: se ele foi alterado
   junto com o deploy, restaure-o também (pelo controle de versão).
6. `rpa3003 test <proj> --env prd`, reabilite a tarefa e apague `workflows\prd_falho`.

O próximo deploy compara `dev` com o `prd` restaurado normalmente.

## Preparação do servidor

Uma vez por servidor:

1. Instale o Python 3.12+ para todos os usuários e crie o venv do framework (veja
   [Instalação](01-instalacao-e-primeiro-projeto.md#servidor-de-robôs)).
2. Crie a conta de serviço (por exemplo `DOMINIO\svc_rpa`) com permissão de leitura no venv e de
   escrita na pasta de projetos.
3. Defina as variáveis de máquina necessárias (`RPA3003_PROJECTS_DIR`, `RPA3003_DRIVERS_DIR`; veja
   [Configuração](04-configuracao-e-credenciais.md#variáveis-de-ambiente-do-framework)).
4. Para robôs de navegador, instale os navegadores e, sem internet, os drivers (veja
   [Navegadores](06-navegadores.md#drivers)). Para modo IE, ajuste as Opções da Internet
   conforme o checklist.
5. Para robôs desktop, configure a sessão interativa (auto-logon da conta de serviço, resolução
   e escala fixas; veja [Automação desktop](07-automacao-desktop.md#requisitos-de-operação)).
6. Habilite caminhos longos (`LongPathsEnabled=1`) se os robôs manipulam pastas profundas.

Por projeto:

1. Copie a pasta do projeto para `RPA3003_PROJECTS_DIR` (ou faça `git clone` dela).
2. Instale dependências próprias do projeto no venv, se houver.
3. Cadastre as credenciais de `prd` **logado como a conta de serviço** (`runas`; veja
   [Configuração](04-configuracao-e-credenciais.md#conta-de-serviço)) e confira com
   `rpa3003 cred check`.
4. `rpa3003 validate <proj> --env prd` e `rpa3003 test <proj> --env prd`.
5. Faça uma execução assistida: `rpa3003 run <proj> --env prd`.
6. Crie a tarefa agendada.

## Agendador de Tarefas

Pela linha de comando (o `/RP` sem valor pede a senha da conta):

```powershell
schtasks /Create /TN "RPA\conciliacao_bancaria" /SC DAILY /ST 08:00 /RU DOMINIO\svc_rpa /RP `
  /TR "C:\rpa\venv\Scripts\rpa3003.exe run conciliacao_bancaria --env prd --projects-dir C:\rpa\rpa-framework\projects"
```

Pela interface (Agendador de Tarefas → Criar Tarefa):

| Aba | Configuração |
|---|---|
| Geral | Conta de serviço. **Robôs de navegador sem janela**: "Executar estando o usuário conectado ou não". **Robôs desktop ou com navegador visível**: "Executar somente quando o usuário estiver conectado" (precisam da sessão interativa) |
| Ações | Programa: `C:\rpa\venv\Scripts\rpa3003.exe`. Argumentos: `run conciliacao_bancaria --env prd --projects-dir C:\rpa\rpa-framework\projects`. "Iniciar em" pode ficar vazio |
| Configurações | "Não iniciar uma nova instância" se a tarefa já estiver rodando. "Parar a tarefa se ela for executada por mais de" com uma folga sobre a duração normal |

Pontos de atenção:

- Sempre passe `--env prd` e `--projects-dir` (ou defina `RPA3003_PROJECTS_DIR` na máquina): a
  tarefa não herda o diretório atual nem as variáveis da sua sessão.
- O código de saída do robô aparece em "Último resultado": `0x0` sucesso, `0x1` erro de sistema,
  `0x3` erro de negócio, `0x4` configuração/credencial, `0x5` já em execução, `0x82` (130)
  interrompido.
- O `rpa3003 run` executa o robô num processo filho (`python main.py`), e o lock pertence a esse
  filho. Quando o Agendador encerrar uma tarefa por tempo, confira no Gerenciador de Tarefas se o
  processo `python.exe` do robô também terminou. Se ele morreu, o lock que ficou para trás é
  removido automaticamente na execução seguinte (`Lock obsoleto removido: ...`). Se continuar
  vivo, as próximas execuções saem com código `5` até ele terminar.
- Alternativa equivalente, sem o processo intermediário: Programa `C:\rpa\venv\Scripts\python.exe`,
  argumentos `-X utf8 main.py --env prd`, "Iniciar em" = pasta do projeto. Perde-se só a
  validação estática prévia do CLI (a carga dos steps continua falhando rápido, com código `4`).
- Argumentos de negócio vão depois de `--`: `run conciliacao_bancaria --env prd -- --mes 2026-11`.

## Monitoramento

Cada execução deixa no log do dia um cabeçalho com o `run_id` e um rodapé:

```text
Execução finalizada | status=business_error duração=00:00:41 exit_code=3 failed_step=concilia_lancamentos
```

| Código | Status | O que fazer |
|---|---|---|
| `0` | `success` | Nada |
| `3` | `business_error` | Encaminhar à área de negócio (a mensagem do `ERROR` explica o motivo; o `on_error` pode já ter avisado) |
| `1` | `system_error` | Ler o traceback e o screenshot; verificar disponibilidade dos sistemas; reexecutar |
| `4` | `config_error` | Credencial ausente ou vencida, step não promovido, configuração inválida; corrigir antes de reexecutar |
| `5` | (sem rodapé) | Execução anterior ainda rodando: verificar se está travada |
| `130` | `interrupted` | Execução interrompida manualmente |

Para alertas, o próprio robô pode notificar pelo `on_error.py` (e-mail via `email_utils`). Para
monitoramento centralizado, colete os arquivos `logs\*.log` com o agente de logs da empresa: o
formato é fixo e uma linha por registro (veja a regex em [Logging](05-logging.md#formato)).

## Manutenção periódica

| Item | Retenção automática | Ação |
|---|---|---|
| `logs/*.log` | 180 dias | Nenhuma |
| `logs/screenshots/` | Nenhuma | Limpar periodicamente (por exemplo, `filesystem_utils.clean_dir(..., older_than_days=90)` num step de limpeza) |
| `data/temp/` | Esvaziada no início de cada execução pelo step `prepara_ambiente` do template | Manter esse comportamento nos seus projetos |
| `data/input`, `data/output` | Nenhuma | Definir com a área de negócio o tempo de guarda |
| `.deploy_backups/` | 10 mais recentes | Nenhuma |
| Senhas no Gerenciador de Credenciais | — | Atualizar com `rpa3003 cred set` (como a conta de serviço) quando a senha mudar |

## Atualizando o framework no servidor

Todos os projetos de um servidor usam o `rpa_3003` instalado no venv, **inclusive em `prd`**.
Atualizar o pacote muda o comportamento de produção de todos os robôs de uma vez, sem deploy.
Por isso:

1. Leia as notas da versão (mudanças de API e de comportamento).
2. Instale a nova versão primeiro num servidor ou venv de homologação e rode
   `rpa3003 test <proj> --env prd` para cada projeto.
3. Atualize em produção numa janela sem execuções agendadas e mantenha a wheel anterior para
   voltar com `pip install rpa_3003-<versão anterior>-py3-none-any.whl`.
4. O `deploy.json` registra a versão do framework de cada deploy, o que ajuda a investigar
   regressões.

## Controle de versão dos projetos

Versione cada projeto (ou a pasta de projetos) no Git, incluindo `workflows/prd/`: o histórico
mostra o que estava em produção em cada data. Não versione o que é gerado na execução:

```gitignore
logs/
data/
.deploy_backups/
.rpa3003_*.lock
__pycache__/
.pytest_cache/
```
