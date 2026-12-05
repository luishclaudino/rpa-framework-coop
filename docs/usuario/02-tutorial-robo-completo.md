# Tutorial: um robô completo

Este tutorial constrói, a partir do template, o robô `conciliacao_bancaria`. Ele:

1. abre o navegador e faz login no portal do banco com uma credencial do Windows;
2. baixa o extrato CSV do mês de referência;
3. concilia o extrato com o arquivo exportado pelo sistema interno;
4. gera um CSV de divergências e um PDF de resumo;
5. envia os dois arquivos por e-mail para o financeiro;
6. fecha o navegador e limpa os temporários.

O portal é fictício: troque a URL e os localizadores pelos do seu sistema. Todo o resto (APIs do
framework, estrutura, testes, deploy) é real. Cada seção indica o documento que aprofunda o
assunto.

## 1. Criar o projeto

```powershell
cd C:\rpa\rpa-framework
rpa3003 create conciliacao_bancaria
rpa3003 run conciliacao_bancaria      # confirma que o exemplo roda (código 0)
```

Você vai editar `global_vars.py`, `main.py`, os arquivos de `workflows/dev/` e os testes. Nunca
edite `workflows/prd/`: ele só recebe código por `rpa3003 deploy`.

## 2. Configuração por ambiente (`global_vars.py`)

Tudo o que muda entre `dev` e `prd` fica em `SETTINGS`. Credenciais nunca ficam no código: o
arquivo guarda só os **aliases** e os **targets** do Gerenciador de Credenciais do Windows.

Substitua a dataclass, `SETTINGS` e `CREDENTIAL_TARGETS` do arquivo gerado (mantenha o restante,
inclusive `get_settings` e `get_credential`):

```python
@dataclass(frozen=True, slots=True)
class EnvSettings:
    """Configurações que variam entre ambientes."""

    portal_url: str
    browser: BrowserType
    headless: bool
    default_timeout_s: float
    smtp_host: str
    smtp_port: int
    email_from: str
    email_recipients: tuple[str, ...]


SETTINGS: Final[dict[Environment, EnvSettings]] = {
    Environment.DEV: EnvSettings(
        portal_url="https://homolog.portal-banco.exemplo",
        browser=BrowserType.CHROME,
        headless=False,                     # em dev, ver o navegador ajuda a depurar
        default_timeout_s=30.0,
        smtp_host="smtp.empresa.com.br",
        smtp_port=587,
        email_from="robo.rpa@empresa.com.br",
        email_recipients=("ana.souza@empresa.com.br",),
    ),
    Environment.PRD: EnvSettings(
        portal_url="https://portal-banco.exemplo",
        browser=BrowserType.EDGE,
        headless=True,
        default_timeout_s=60.0,
        smtp_host="smtp.empresa.com.br",
        smtp_port=587,
        email_from="robo.rpa@empresa.com.br",
        email_recipients=("financeiro@empresa.com.br",),
    ),
}

CREDENTIAL_TARGETS: Final[dict[Environment, dict[str, str]]] = {
    env: {
        "PORTAL_BANCO": build_target(PROJECT_NAME, env, "portal_banco"),
        "SMTP": build_target(PROJECT_NAME, env, "smtp"),
    }
    for env in Environment
}
```

`build_target` gera `rpa3003/conciliacao_bancaria/<env>/portal_banco`. Lembre que
`global_vars.py` é compartilhado pelos dois ambientes: uma alteração nele vale para `prd`
imediatamente, sem deploy. Aqui os campos `base_url` e `use_browser` do template saem da
dataclass, e os steps de exemplo que ainda estão em `workflows/prd/` os usam: até o deploy da
seção 8, `prd` não funciona. Num projeto novo isso não importa. Num robô já em produção,
acrescente os campos novos primeiro e remova os antigos só depois do deploy. Mais detalhes em
[Configuração e credenciais](04-configuracao-e-credenciais.md).

## 3. Regras de negócio num módulo auxiliar

Regras puras (sem navegador, arquivo ou rede) ficam num módulo auxiliar. Ele mora em
`workflows/dev/` ao lado dos steps, é promovido pelo deploy junto com eles e é fácil de testar.
Um módulo auxiliar **não** é chamado pelo `main.py`; os steps o importam com import relativo.

`workflows/dev/regras.py`:

```python
"""Regras de negócio da conciliação (módulo auxiliar: não é step)."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from rpa_3003.core.exceptions import BusinessError


@dataclass(frozen=True, slots=True)
class Lancamento:
    documento: str
    valor: Decimal


@dataclass(slots=True)
class Conciliacao:
    conciliados: list[Lancamento] = field(default_factory=list)
    so_no_extrato: list[Lancamento] = field(default_factory=list)
    so_no_sistema: list[Lancamento] = field(default_factory=list)

    @property
    def tem_divergencias(self) -> bool:
        return bool(self.so_no_extrato or self.so_no_sistema)


def para_decimal(texto: str) -> Decimal:
    """Converte '1.500,00' em Decimal('1500.00')."""
    try:
        return Decimal(texto.strip().replace(".", "").replace(",", "."))
    except InvalidOperation as exc:
        raise BusinessError(f"Valor monetário inválido: '{texto}'") from exc


def formata_valor(valor: Decimal) -> str:
    """Decimal('1500.00') → '1.500,00'."""
    return f"{valor:,.2f}".translate(str.maketrans(",.", ".,"))


def ler_lancamentos(linhas: list[dict[str, str]]) -> list[Lancamento]:
    """Converte as linhas de um CSV (colunas `documento` e `valor`) em lançamentos."""
    try:
        return [Lancamento(linha["documento"], para_decimal(linha["valor"])) for linha in linhas]
    except KeyError as exc:
        raise BusinessError(f"Coluna obrigatória ausente no CSV: {exc.args[0]}") from exc


def conciliar(extrato: list[Lancamento], sistema: list[Lancamento]) -> Conciliacao:
    """Casa os lançamentos por documento e valor."""
    pendentes = list(sistema)
    resultado = Conciliacao()
    for item in extrato:
        if item in pendentes:
            pendentes.remove(item)
            resultado.conciliados.append(item)
        else:
            resultado.so_no_extrato.append(item)
    resultado.so_no_sistema = pendentes
    return resultado
```

Repare no uso de `BusinessError`: dado inválido é erro **de negócio** (código de saída `3`, nunca
retentado). Falha técnica (portal fora do ar, timeout) é `RPASystemError` ou derivada (código `1`,
retentável). A distinção está em
[Workflow, steps e tratamento de erros](03-workflow-steps-e-erros.md#erros-negócio-x-sistema).

## 4. Os steps

Cada step é um módulo de `workflows/dev/` com uma função `run` cujo **primeiro parâmetro é o
contexto**. Os demais parâmetros e o retorno são livres: é assim que os dados passam de um step
para o outro. Reescreva os quatro arquivos gerados pelo template (`prepara_ambiente.py`,
`gera_relatorio.py`, `finaliza_processo.py` e `on_error.py`) e crie os três novos
(`baixa_extrato.py`, `concilia_lancamentos.py` e `envia_notificacao.py`).

### `prepara_ambiente.py`: pastas, navegador e parâmetros

```python
"""Step prepara_ambiente: pastas, navegador e mês de referência."""

from __future__ import annotations

from datetime import date

import global_vars
from rpa_3003.bots.browser_selenium import Browser, BrowserOptions
from rpa_3003.core.exceptions import ConfigError, DateParseError
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils import calendar_utils, filesystem_utils


def run(context: ExecutionContext) -> date:
    settings = global_vars.get_settings(context.env)
    context.paths.ensure_runtime_dirs()
    filesystem_utils.clean_dir(context.paths.temp)

    mes = _mes_referencia(context.extra_args)
    context.logger.info("Mês de referência: {}", calendar_utils.format_date(mes, "%m/%Y"))

    options = BrowserOptions(
        headless=settings.headless,
        default_timeout_s=settings.default_timeout_s,
        download_dir=context.paths.temp,
        screenshot_dir=context.paths.logs / "screenshots",
    )
    context.shared["browser"] = Browser(settings.browser, options).start()
    return mes


def _mes_referencia(extra_args: list[str]) -> date:
    """`rpa3003 run ... -- --mes AAAA-MM`; sem o argumento, o mês anterior ao atual."""
    if "--mes" not in extra_args:
        inicio_do_mes = calendar_utils.first_day_of_month(calendar_utils.today())
        return calendar_utils.add_months(inicio_do_mes, -1)
    try:
        texto = extra_args[extra_args.index("--mes") + 1]
        return calendar_utils.parse_date(f"{texto}-01", ["%Y-%m-%d"])
    except (IndexError, DateParseError) as exc:
        raise ConfigError("Argumento inválido: use -- --mes AAAA-MM") from exc
```

- `context.extra_args` recebe o que vier depois de `--` na linha de comando.
- O navegador vive a execução inteira, por isso vai para `context.shared`. Dados de negócio (o
  mês) saem pelo retorno.
- `screenshot_dir` faz cada falha de busca de elemento salvar um screenshot em
  `logs/screenshots/`. Sem ele, não há screenshot.
- `global_vars` é um módulo do projeto (a raiz do projeto entra no `sys.path`), importado junto
  dos imports do framework, como no template. Se você roda o `ruff` no projeto, o `I001` nesses
  blocos de import é esperado; os demais avisos devem ser corrigidos.

### `baixa_extrato.py`: login e download com retentativa

```python
"""Step baixa_extrato: login no portal e download do extrato CSV."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import global_vars
from rpa_3003.bots.browser_selenium import Browser
from rpa_3003.core.credentials import Credential
from rpa_3003.core.workflow import ExecutionContext, retry
from rpa_3003.utils import filesystem_utils


def run(context: ExecutionContext, mes: date) -> Path:
    browser: Browser = context.shared["browser"]
    settings = global_vars.get_settings(context.env)
    credencial = global_vars.get_credential("PORTAL_BANCO", context.env)

    _login(browser, settings.portal_url, credencial)
    baixado = _exporta_csv(browser, mes)

    destino = context.paths.input / f"extrato_{mes:%Y%m}.csv"
    filesystem_utils.move_file(baixado, destino, overwrite=True)
    context.logger.info("Extrato salvo em {}", destino)
    return destino


def _login(browser: Browser, url: str, credencial: Credential) -> None:
    browser.open(f"{url}/login", wait_for=("id", "usuario"))
    browser.type_text(("id", "usuario"), credencial.username)
    browser.type_text(("id", "senha"), credencial.password, sensitive=True)
    browser.click(("id", "btnEntrar"))
    browser.wait_visible(("css selector", "nav.menu-principal"))


@retry(times=3, delay_s=5.0)
def _exporta_csv(browser: Browser, mes: date) -> Path:
    browser.select_option(("id", "periodo"), value=f"{mes:%Y-%m}")
    browser.click(("id", "btnExportarCsv"))
    return browser.wait_download("extrato*.csv", timeout=120)
```

- `get_credential` lê a credencial **sob demanda**, registra a senha no mascaramento do log e
  devolve um `Credential` cujo `repr`/`str` não mostra a senha.
- `sensitive=True` faz o texto digitado aparecer como `****` no log.
- `@retry` repete `_exporta_csv` em falhas técnicas (`ElementNotFoundError`,
  `DownloadTimeoutError`...), esperando 5 s e depois 10 s. Retente a **menor operação
  idempotente** possível, não o step inteiro: repetir o login a cada tentativa, por exemplo,
  pode bloquear o usuário no portal.
- `wait_download` só considera arquivos criados depois da chamada e ignora downloads incompletos
  (`.crdownload`, `.tmp`, `.part`...).

### `concilia_lancamentos.py`: leitura dos CSVs e regra

```python
"""Step concilia_lancamentos: extrato x sistema interno."""

from __future__ import annotations

from pathlib import Path

from rpa_3003.core.exceptions import BusinessError
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils import csv_utils

from . import regras


def run(context: ExecutionContext, extrato: Path) -> regras.Conciliacao:
    lancamentos_extrato = regras.ler_lancamentos(csv_utils.read_csv(extrato))
    if not lancamentos_extrato:
        raise BusinessError(f"Extrato sem lançamentos: {extrato.name}")

    arquivo_sistema = context.paths.input / "lancamentos_sistema.csv"
    if not arquivo_sistema.is_file():
        raise BusinessError(f"Arquivo do sistema interno ausente: {arquivo_sistema}")
    lancamentos_sistema = regras.ler_lancamentos(csv_utils.read_csv(arquivo_sistema))

    resultado = regras.conciliar(lancamentos_extrato, lancamentos_sistema)
    context.logger.info(
        "Conciliação | conciliados={} só_no_extrato={} só_no_sistema={}",
        len(resultado.conciliados),
        len(resultado.so_no_extrato),
        len(resultado.so_no_sistema),
    )
    return resultado
```

`csv_utils.read_csv` usa o padrão brasileiro (`;` e `utf-8-sig`, o formato que o Excel pt-BR
grava). `from . import regras` funciona em `dev` e em `prd`, porque o deploy copia o módulo
auxiliar junto.

### `gera_relatorio.py`: CSV de divergências e PDF

```python
"""Step gera_relatorio: CSV de divergências e PDF de resumo."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils import csv_utils, pdf_utils

from . import regras


def run(context: ExecutionContext, mes: date, conciliacao: regras.Conciliacao) -> list[Path]:
    base = context.paths.output / f"conciliacao_{mes:%Y%m}_{context.run_id}"
    divergencias = [
        {"origem": origem, "documento": item.documento, "valor": regras.formata_valor(item.valor)}
        for origem, itens in (
            ("extrato", conciliacao.so_no_extrato),
            ("sistema", conciliacao.so_no_sistema),
        )
        for item in itens
    ]
    planilha = csv_utils.write_csv(
        base.with_suffix(".csv"), divergencias, fieldnames=["origem", "documento", "valor"]
    )
    resumo = pdf_utils.create_pdf_from_text(
        base.with_suffix(".pdf"),
        [
            f"Mês de referência: {mes:%m/%Y}",
            f"Execução: {context.run_id}",
            f"Lançamentos conciliados: {len(conciliacao.conciliados)}",
            f"Somente no extrato: {len(conciliacao.so_no_extrato)}",
            f"Somente no sistema: {len(conciliacao.so_no_sistema)}",
        ],
        title="Conciliação bancária",
    )
    context.logger.success("Relatórios gerados: {} e {}", planilha.name, resumo.name)
    return [planilha, resumo]
```

Todas as gravações dos utilitários são atômicas: um arquivo de saída nunca fica pela metade com
o nome final.

### `envia_notificacao.py`: e-mail com anexos

```python
"""Step envia_notificacao: e-mail para o financeiro com os relatórios."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import global_vars
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils.email_utils import EmailMessage, SmtpConfig, send_email

from . import regras


def run(
    context: ExecutionContext, mes: date, conciliacao: regras.Conciliacao, anexos: list[Path]
) -> None:
    settings = global_vars.get_settings(context.env)
    smtp = SmtpConfig.from_credential(
        settings.smtp_host,
        global_vars.get_credential("SMTP", context.env),
        port=settings.smtp_port,
        default_from=settings.email_from,
    )
    situacao = "com divergências" if conciliacao.tem_divergencias else "sem divergências"
    send_email(
        EmailMessage(
            to=list(settings.email_recipients),
            subject=f"Conciliação bancária {mes:%m/%Y}: {situacao}",
            body="Seguem a planilha de divergências e o resumo da conciliação.",
            attachments=anexos,
        ),
        smtp,
    )
```

O envio usa STARTTLS na porta 587 por padrão. Para um relay interno sem autenticação, use
`SmtpConfig(host=..., port=25, use_starttls=False, default_from=...)` em vez de
`from_credential`.

### `finaliza_processo.py`: liberar recursos

```python
"""Step finaliza_processo: fecha o navegador e limpa os temporários."""

from __future__ import annotations

from rpa_3003.bots.browser_selenium import Browser
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils import filesystem_utils


def run(context: ExecutionContext) -> None:
    browser = context.shared.pop("browser", None)
    if isinstance(browser, Browser):
        browser.quit()
    filesystem_utils.clean_dir(context.paths.temp)
    context.logger.info("Execução concluída com sucesso")
```

### `on_error.py`: o que fazer quando algo falha

O framework chama `on_error.run(context)` **somente** quando uma exceção sai de `orchestrate`,
já com `context.status`, `context.failed_step` e `context.error` preenchidos. Ele fecha o que
estiver aberto e, neste robô, avisa a área quando o problema é de negócio:

```python
"""Tratamento de erro: chamado pelo framework somente quando um step falha."""

from __future__ import annotations

import global_vars
from rpa_3003.bots.browser_selenium import Browser
from rpa_3003.core.workflow import ExecutionContext, RunStatus
from rpa_3003.utils.email_utils import EmailMessage, SmtpConfig, send_email


def run(context: ExecutionContext) -> None:
    browser = context.shared.pop("browser", None)
    if isinstance(browser, Browser):
        browser.quit()

    context.logger.warning(
        "Execução finalizada com status {} no step {}: {}",
        context.status,
        context.failed_step,
        context.error,
    )
    if context.status is RunStatus.BUSINESS_ERROR:
        _avisa_area(context)


def _avisa_area(context: ExecutionContext) -> None:
    settings = global_vars.get_settings(context.env)
    smtp = SmtpConfig.from_credential(
        settings.smtp_host,
        global_vars.get_credential("SMTP", context.env),
        port=settings.smtp_port,
        default_from=settings.email_from,
    )
    send_email(
        EmailMessage(
            to=list(settings.email_recipients),
            subject="Conciliação bancária: ação necessária",
            body=f"O robô parou no step '{context.failed_step}': {context.error}",
        ),
        smtp,
    )
```

Se o próprio `on_error` falhar (por exemplo, o SMTP fora do ar), o framework registra a falha em
`ERROR` e mantém o status e o código de saída do erro original.

## 5. A orquestração (`main.py`)

Troque a função `orchestrate` gerada por:

```python
def orchestrate(context: ExecutionContext, steps: Steps) -> None:
    """Chama os steps na ordem do processo, repassando os dados de um para o outro."""
    mes = steps.prepara_ambiente.run(context)
    extrato = steps.baixa_extrato.run(context, mes)
    conciliacao = steps.concilia_lancamentos.run(context, extrato)
    anexos = steps.gera_relatorio.run(context, mes, conciliacao)
    steps.envia_notificacao.run(context, mes, conciliacao, anexos)
    steps.finaliza_processo.run(context)
```

O framework lê os acessos `steps.<nome>` deste arquivo **sem executá-lo** (análise com `ast`) para
validar a estrutura e importar todos os steps antes do primeiro rodar. Por isso o parâmetro
precisa se chamar `steps`, e os nomes precisam aparecer literalmente (`steps.baixa_extrato`, não
`getattr(steps, nome)`).

Valide:

```powershell
rpa3003 validate conciliacao_bancaria --env dev
```

```text
Projeto 'conciliacao_bancaria' válido.
```

Sem `--env`, o `validate` também confere `prd` e acusa os steps novos que ainda não foram
promovidos:

```text
Projeto 'conciliacao_bancaria' inválido:
- workflows/prd/baixa_extrato.py: ausente
- workflows/prd/concilia_lancamentos.py: ausente
- workflows/prd/envia_notificacao.py: ausente
```

Isso é esperado até o deploy: como o `main.py` vale para os dois ambientes, `rpa3003 run
conciliacao_bancaria --env prd` agora encerra com código `4` antes de executar qualquer step.

## 6. Testes

Os testes rodam contra os steps do ambiente sob teste, com `logs/` e `data/` em pastas
temporárias e credenciais em memória. Nada toca o portal, o SMTP ou o Gerenciador de Credenciais
reais.

### Ajuste os testes gerados

- Em `tests/test_global_vars.py`, troque o alias `"SISTEMA_ALVO"` por `"PORTAL_BANCO"` no teste
  `test_get_credential_uses_target_of_env`.
- Em `tests/test_steps.py`, remova `test_gera_relatorio_returns_report` (o step mudou) e os
  imports que só ele usava (`Callable`, `ModuleType`, `ExecutionContext` e `json_utils`). Marque
  `test_full_workflow_succeeds` com `@pytest.mark.integration`: agora o fluxo completo depende do
  portal e do SMTP reais, e só deve rodar quando pedido (`-- -m integration`). Acrescente
  `import pytest` no topo do arquivo.

### Teste as regras puras

`tests/test_regras.py`:

```python
from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from types import ModuleType

import pytest

from rpa_3003.core.exceptions import BusinessError


def test_para_decimal_aceita_formato_brasileiro(step: Callable[[str], ModuleType]) -> None:
    assert step("regras").para_decimal("1.500,00") == Decimal("1500.00")


def test_para_decimal_rejeita_texto(step: Callable[[str], ModuleType]) -> None:
    with pytest.raises(BusinessError):
        step("regras").para_decimal("abc")


def test_conciliar_separa_divergencias(step: Callable[[str], ModuleType]) -> None:
    regras = step("regras")
    lanc = regras.Lancamento
    resultado = regras.conciliar(
        [lanc("1", Decimal("10")), lanc("2", Decimal("20"))],
        [lanc("1", Decimal("10")), lanc("3", Decimal("30"))],
    )
    assert resultado.conciliados == [lanc("1", Decimal("10"))]
    assert resultado.so_no_extrato == [lanc("2", Decimal("20"))]
    assert resultado.so_no_sistema == [lanc("3", Decimal("30"))]
```

A fixture `step("regras")` importa `workflows/<env>/regras.py` do ambiente sob teste.

### Teste um step com arquivos de exemplo

Coloque dois CSVs pequenos em `tests/fixtures/` (`extrato_202611.csv` e
`lancamentos_sistema.csv`, com as colunas `documento;valor` e os mesmos lançamentos) e teste o
step com o contexto isolado, em `tests/test_concilia_lancamentos.py`:

```python
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import ModuleType

from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils import filesystem_utils


def test_concilia_lancamentos_com_arquivos(
    context: ExecutionContext, step: Callable[[str], ModuleType], fixtures_dir: Path
) -> None:
    filesystem_utils.copy_file(fixtures_dir / "lancamentos_sistema.csv", context.paths.input)
    resultado = step("concilia_lancamentos").run(context, fixtures_dir / "extrato_202611.csv")
    assert not resultado.tem_divergencias
```

`context.paths.input` aponta para uma pasta dentro de `tmp_path`, nunca para o `data/input`
real.

```powershell
rpa3003 test conciliacao_bancaria
rpa3003 test conciliacao_bancaria -- tests/test_regras.py -vv
```

Mais padrões em [Testes do projeto](09-testes-do-projeto.md).

## 7. Primeira execução real em `dev`

Cadastre as credenciais de `dev` **logado com a conta que vai executar o robô** (em dev, a sua):

```powershell
rpa3003 cred set rpa3003/conciliacao_bancaria/dev/portal_banco --username usuario_homolog
rpa3003 cred set rpa3003/conciliacao_bancaria/dev/smtp --username robo.rpa@empresa.com.br
rpa3003 cred check rpa3003/conciliacao_bancaria/dev/portal_banco
```

A senha é pedida num prompt oculto, com confirmação. Coloque o arquivo do sistema interno em
`data\input\lancamentos_sistema.csv` e execute:

```powershell
rpa3003 run conciliacao_bancaria -- --mes 2026-11
rpa3003 run conciliacao_bancaria --log-level DEBUG -- --mes 2026-11   # mais detalhes no log
```

Se o extrato vier vazio, a execução termina com código `3`, e o log mostra o step e a mensagem:

```text
[...] [ERROR] [workflow.py] [447] [ana] Erro de negócio no step 'concilia_lancamentos': Extrato sem lançamentos: extrato_202611.csv
[...] [INFO] [workflow.py] [464] [ana] Iniciando step 'on_error'
[...] [WARNING] [on_error.py] [17] [ana] Execução finalizada com status business_error no step concilia_lancamentos: Extrato sem lançamentos: extrato_202611.csv
[...] [INFO] [credentials.py] [351] [ana] Credencial obtida: target=rpa3003/conciliacao_bancaria/dev/smtp usuário=robo.rpa@empresa.com.br
[...] [INFO] [email_utils.py] [383] [ana] E-mail enviado: assunto=Conciliação bancária: ação necessária destinatários=1 anexos=0
[...] [INFO] [workflow.py] [473] [ana] Step 'on_error' finalizado em 0.85s
[...] [ERROR] [workflow.py] [859] [ana] Execução finalizada | status=business_error duração=00:00:41 exit_code=3 failed_step=concilia_lancamentos
```

Uma falha técnica (elemento não encontrado depois das retentativas, por exemplo) termina com
código `1`, traz o traceback no log e cita o screenshot salvo em `logs/screenshots/`.

## 8. Promover para `prd`

```powershell
rpa3003 test conciliacao_bancaria                 # 1. testes em dev
rpa3003 deploy conciliacao_bancaria --dry-run     # 2. revise o plano
```

```text
Plano de deploy dev → prd do projeto 'conciliacao_bancaria':
  + baixa_extrato.py
  + concilia_lancamentos.py
  + envia_notificacao.py
  ~ finaliza_processo.py
  ~ gera_relatorio.py
  ~ on_error.py
  ~ prepara_ambiente.py
  + regras.py
adicionados=4 modificados=4 removidos=0 mantidos=0 inalterados=0
Simulação (--dry-run): nenhuma alteração aplicada.
```

`+` é arquivo novo e `~` é arquivo alterado (comparação por SHA-256). Se você apagasse um step em
`dev`, ele apareceria como `= <arquivo> (somente em prd; use --prune para remover)`: arquivos que
existem só em `prd` são preservados, a menos que você use `--prune`.

```powershell
rpa3003 deploy conciliacao_bancaria               # 3. aplica (confirme com s)
rpa3003 test conciliacao_bancaria --env prd       # 4. os mesmos testes contra prd
```

O deploy guarda a versão anterior de `prd` em `.deploy_backups/prd_<AAAAMMDD-HHMMSS>/` e registra
no log do projeto quem promoveu e cada arquivo alterado. Detalhes em
[Deploy e operação](10-deploy-e-operacao.md).

## 9. Credenciais de produção e agendamento

O Gerenciador de Credenciais é **por usuário do Windows**. Cadastre os targets de `prd` logado
com a conta de serviço que o Agendador de Tarefas vai usar:

```powershell
runas /user:DOMINIO\svc_rpa "cmd /k C:\rpa\venv\Scripts\activate.bat"
# na janela aberta como svc_rpa:
rpa3003 cred set rpa3003/conciliacao_bancaria/prd/portal_banco --username usuario_banco
rpa3003 cred set rpa3003/conciliacao_bancaria/prd/smtp --username robo.rpa@empresa.com.br
```

Agende (o `/RP` sem valor pede a senha da conta):

```powershell
schtasks /Create /TN "RPA\conciliacao_bancaria" /SC MONTHLY /D 2 /ST 08:00 /RU DOMINIO\svc_rpa /RP `
  /TR "C:\rpa\venv\Scripts\rpa3003.exe run conciliacao_bancaria --env prd --projects-dir C:\rpa\rpa-framework\projects"
```

O código de saída aparece em "Último resultado" do Agendador (`0x3` = erro de negócio, `0x1` =
erro de sistema...). Veja [Deploy e operação](10-deploy-e-operacao.md#agendador-de-tarefas).

## O que você usou

| Recurso | Onde está documentado |
|---|---|
| `orchestrate`, steps, `context`, `retry`, `on_error` | [Workflow, steps e tratamento de erros](03-workflow-steps-e-erros.md) |
| `global_vars.py`, `get_credential`, `rpa3003 cred` | [Configuração e credenciais](04-configuracao-e-credenciais.md) |
| `context.logger`, mascaramento | [Logging](05-logging.md) |
| `Browser`, `BrowserOptions`, `wait_download` | [Navegadores](06-navegadores.md) |
| `csv_utils`, `pdf_utils`, `email_utils`, `calendar_utils`, `filesystem_utils` | [Utilitários](08-utilitarios.md) |
| Fixtures `context`, `step`, `fixtures_dir` | [Testes do projeto](09-testes-do-projeto.md) |
| `rpa3003 deploy`, Agendador | [Deploy e operação](10-deploy-e-operacao.md) |
