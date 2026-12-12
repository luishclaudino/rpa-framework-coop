# Logging

O framework e os projetos usam um único logger (o `loguru.logger` global, controlado por
`LoggerFactory` em `core/logger.py`), com formato fixo, um arquivo por dia e mascaramento de
segredos.

## Formato

```text
[YYYY-MM-DD HH:MM:SS] [LEVEL] [nome_script] [linha] [user] mensagem
[2026-11-24 08:00:01] [INFO] [prepara_ambiente.py] [21] [svc_rpa] Preparando ambiente do projeto conciliacao_bancaria
```

| Campo | Conteúdo |
|---|---|
| Data e hora | Horário local da máquina, sem fuso |
| `LEVEL` | `TRACE`, `DEBUG`, `INFO`, `SUCCESS`, `WARNING`, `ERROR` ou `CRITICAL`, sem preenchimento |
| `nome_script` | Nome do arquivo `.py` que fez a chamada (com extensão) |
| `linha` | Linha da chamada |
| `user` | Veja [o campo user](#o-campo-user) |
| `mensagem` | Sempre numa linha só: `\r\n`, `\n` e `\r` viram a sequência literal `\n` |

O mesmo formato vale para o console (`stderr`) e para o arquivo. A única exceção à regra de uma
linha por registro é o traceback de uma falha técnica, anexado nas linhas seguintes ao registro
`ERROR`. O traceback não inclui valores de variáveis (`diagnose=False`).

Regex usada nos testes do framework para validar cada linha que não é traceback:

```text
^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] \[(TRACE|DEBUG|INFO|SUCCESS|WARNING|ERROR|CRITICAL)\] \[[^\[\]]+\.py\] \[\d+\] \[[^\[\]\r\n]+\] .*$
```

## Arquivos

- Caminho: `projects/<projeto>/logs/<projeto>_AAAA-MM-DD.log`, em UTF-8 sem BOM.
- **Rotação diária** à meia-noite local: um arquivo novo é aberto (o anterior nunca é renomeado,
  o que evita erros de arquivo bloqueado no Windows). Uma execução que atravessa a meia-noite
  continua no arquivo do dia seguinte.
- **Retenção fixa de 180 dias**, pela data de modificação. A limpeza roda ao configurar o log e
  na rotação, e ignora arquivos bloqueados.
- Escrita assíncrona (`enqueue=True`): a chamada de log não espera o disco. A fila é esvaziada no
  fim da execução.
- Duas execuções do mesmo projeto no mesmo dia (por exemplo, `dev` e `prd`) escrevem no mesmo
  arquivo. Use o `run_id` do cabeçalho para separá-las.
- Screenshots ficam em `logs/screenshots/` e **não** entram na retenção automática. Limpe-os
  pela sua rotina de manutenção.

Quem grava onde:

| Origem | Console | Arquivo do projeto |
|---|---|---|
| `rpa3003 run` / `python main.py` | Sim (desligável com `RPA3003_CONSOLE_LOG=false`) | Sim |
| `rpa3003 deploy` | Sim | Sim (trilha de auditoria) |
| `create`, `list`, `validate`, `templates`, `cred` | Sim | Não |
| `rpa3003 test` | Não (o contexto de teste desliga o console) | Não: grava na pasta temporária do teste |

## Cabeçalho e rodapé

Toda execução registra:

```text
[...] [INFO] [workflow.py] [756] [svc_rpa] Iniciando execução | projeto=conciliacao_bancaria env=prd run_id=20261124-080000-a1b2c3
[...] [INFO] [workflow.py] [762] [svc_rpa] Ambiente de execução | usuário=svc_rpa host=SRV-RPA01 pid=4312 python=3.12.10 rpa_3003=1.0.0
[...] [INFO] [workflow.py] [771] [svc_rpa] Argumentos extras | ['--mes', '2026-11']        (só se houver)
[...] [INFO] [workflow.py] [217] [svc_rpa] Iniciando step 'prepara_ambiente'
[...] [INFO] [workflow.py] [224] [svc_rpa] Step 'prepara_ambiente' finalizado em 1.84s
...
[...] [INFO] [workflow.py] [859] [svc_rpa] Execução finalizada | status=success duração=00:03:12 exit_code=0 failed_step=-
```

Na falha, o rodapé sai em `ERROR`, com o `status`, o `exit_code` e o `failed_step`. Quando o lock
está ocupado (código `5`), há só a linha `WARNING` `Projeto já em execução (...)`, sem rodapé.

## O campo user

Precedência:

1. `get_logger(user="x")` numa chamada específica;
2. `--user` de `rpa3003 run` / `main.py` (ou de `rpa3003 deploy`);
3. o usuário do Windows (`getpass.getuser()`);
4. `desconhecido`, se nada funcionar.

Os caracteres `[`, `]`, `\r` e `\n` do usuário viram `_`, para não quebrar o formato.

## Nível de log

- Padrão `INFO`. Altere com `--log-level DEBUG` ou `RPA3003_LOG_LEVEL=DEBUG`. O nível vale para o
  console e o arquivo.
- Em `DEBUG`, o framework registra detalhes úteis para depuração: caminho do driver escolhido,
  textos digitados (mascarados com `sensitive=True`), itens removidos de `data/temp`, screenshots
  salvos.
- Bibliotecas que usam o `logging` padrão (`selenium`, `urllib3`, `pywinauto`, `PIL`,
  `pdfminer`) são redirecionadas ao mesmo log, com nível `RPA3003_STDLIB_LOG_LEVEL` (padrão
  `WARNING`). Para investigar o Selenium, use `RPA3003_STDLIB_LOG_LEVEL=DEBUG` junto com
  `--log-level DEBUG`.

## Uso no código do projeto

```python
from rpa_3003.core.logger import get_logger

log = get_logger()                       # mesmo logger de context.logger


def run(context: ExecutionContext) -> None:
    context.logger.info("Processando {} registros do arquivo {}", 128, "extrato.csv")
    context.logger.debug("Payload recebido: {}", payload)
    context.logger.success("Lote {} enviado", lote)
    context.logger.warning("Registro {} ignorado: CPF ausente", linha)
    get_logger(user="auditoria").info("Registro atribuído ao usuário 'auditoria'")
```

- Use os marcadores `{}` com argumentos, no estilo do `loguru`. A formatação só acontece se o
  nível estiver ativo.
- `context.logger` e `get_logger()` são o mesmo objeto; use o que for mais conveniente.
  Módulos auxiliares que não recebem o contexto podem usar `log = get_logger()` no nível do
  módulo.
- Não use `print`: ele não entra no arquivo de log nem segue o formato.
- Para registrar uma exceção capturada com traceback, use `context.logger.exception("...")`
  dentro do `except`. Exceções que saem de `orchestrate` já são registradas pelo framework: não
  registre de novo antes de relançar.

## Mascaramento de segredos

São substituídos por `****` em qualquer mensagem de log e no traceback anexado:

- a senha lida por `get_credential`;
- textos digitados com `sensitive=True` em `Browser.type_text` e `DesktopBot.type_text`;
- a senha de uma `SmtpConfig`.

Para mascarar outro valor (um token de API, por exemplo), registre-o:

```python
from rpa_3003.core.logger import register_secret

register_secret(token)   # valores com menos de 4 caracteres são ignorados
```

Limitação importante: o mascaramento só vale para o **log** e só para os segredos registrados.
Se uma exceção tiver a senha na mensagem (`raise RPASystemError(f"... {cred.password}")`), ela
continua em `context.error` e pode sair num e-mail do `on_error.py`. Nunca coloque segredos em
mensagens de exceção.

## Diagnóstico de uma falha pelo log

1. Abra o arquivo do dia (`logs\<projeto>_AAAA-MM-DD.log`) e localize o cabeçalho
   `Iniciando execução` com o `run_id` da execução (o Agendador mostra o horário de início).
2. Filtre as linhas daquela execução até o rodapé `Execução finalizada`.
3. Procure as linhas `[ERROR]`. A primeira descreve a falha e o step; o traceback vem logo abaixo.
4. Se a mensagem citar `screenshot: <caminho>`, abra o arquivo em `logs\screenshots\`.

```powershell
Select-String -Path .\logs\conciliacao_bancaria_2026-11-24.log -Pattern "\[ERROR\]|Execução finalizada"
```

Mais casos em [Solução de problemas](11-solucao-de-problemas.md).
