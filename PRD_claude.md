# PRD — Framework RPA `rpa_3003`

> **Versão do documento:** 1.1.0 · **Data:** 2026-11-25 · **Status:** Aprovado para implementação
> **Revisão 1.1.0:** steps de nome livre orquestrados explicitamente pelo `main.py` (`orchestrate(context, steps)`), dados repassados por retorno e parâmetros de `run`, e tratador de erro `on_error.py` no lugar do ciclo fixo `setup → execute → wrapup` (P-28, P-37, P-38, ADR-04).
> **Consumidor primário:** agente de IA de programação (agentic coding) · **Versão-alvo do framework:** `1.0.0`
>
> **Convenção normativa:** os termos **DEVE**, **NÃO DEVE**, **DEVERIA** e **PODE** seguem a semântica da RFC 2119 (obrigatório, proibido, recomendado e opcional). Toda assinatura Python apresentada neste documento é **contrato público**: nomes, parâmetros, tipos, valores padrão e exceções DEVEM ser implementados exatamente como descritos.

---

## 1. Visão Geral

### 1.1 Propósito

O `rpa_3003` é um framework interno em Python 3.12+ que padroniza a construção, a execução e a operação de automações RPA (Robotic Process Automation) em estações e servidores Windows. Ele fornece:

- uma **estrutura de projeto única** (gerada por CLI a partir de templates);
- um **orquestrador de workflow** em que o `main.py` de cada projeto chama explicitamente, na ordem do processo, steps de nome livre e repassa os dados entre eles, com tratamento de erro centralizado (`on_error.py`) e **isolamento de ambientes** `dev`/`prd`;
- um **logger centralizado** (`loguru`) com formato, rotação e retenção padronizados;
- **abstração única de navegador** (Chrome, Edge e Edge em modo IE via IEDriver) sobre Selenium WebDriver;
- **automação desktop** (visão computacional, teclado, mouse e janelas);
- **utilitários prontos** (filesystem, TXT, JSON, CSV, TAR/ZIP, datas, criptografia, e-mail, imagens e PDF);
- **obtenção segura de credenciais** a partir do Gerenciador de Credenciais do Windows, centralizada no `global_vars.py` de cada projeto.

### 1.2 Problema

Hoje cada automação da equipe é escrita do zero, o que gera:

1. **Código duplicado:** cada projeto reimplementa inicialização de navegador, logging, leitura de arquivos e envio de e-mail.
2. **Logs heterogêneos:** formatos diferentes impedem rastrear falhas, auditar execuções e correlacionar eventos entre robôs.
3. **Mistura de ambientes:** código de desenvolvimento e produção convivem no mesmo arquivo, controlados por `if` manuais, o que provoca execuções acidentais em produção.
4. **Credenciais expostas:** senhas em texto puro em scripts, `.env` ou planilhas.
5. **Sustentação cara:** a equipe de operação não tem um comando padronizado para executar, validar ou diagnosticar um robô.
6. **Fragilidade com legados:** sistemas que exigem Internet Explorer (modo IE do Edge) falham por configuração incorreta do IEDriver.

### 1.3 Público-alvo

| Público | Uso principal |
|---|---|
| Desenvolvedores RPA Python | Criar e evoluir projetos sobre o framework |
| Tech Leads / Arquitetos | Garantir padrão, revisar código, evoluir o framework |
| Analistas de Sustentação / Operação | Agendar, executar, monitorar e diagnosticar robôs em produção |
| Agente de IA de programação | Implementar o framework a partir deste documento |

### 1.4 Visão da Solução

```text
rpa-framework/                 ← repositório do framework (instalável via pip)
├── rpa_3003/                  ← pacote Python (core, utils, bots, templates, cli)
└── projects/<projeto>/        ← cada robô: workflows/dev, workflows/prd, logs, data, main.py, global_vars.py
```

Fluxo resumido: `rpa3003 create <nome>` gera o projeto → o desenvolvedor implementa os steps em `workflows/dev/` e a ordem de chamada em `main.py` → promove o código para `workflows/prd/` → a operação agenda `rpa3003 run <nome> --env prd` no Agendador de Tarefas do Windows → todas as camadas registram logs no mesmo formato em `projects/<nome>/logs/`.

### 1.5 Premissas Assumidas

As ambiguidades da especificação de origem foram resolvidas com as decisões abaixo. O agente implementador DEVE tratá-las como requisitos.

| ID | Premissa |
|---|---|
| P-01 | Identificadores de código (módulos, classes, funções, variáveis) em **inglês**; docstrings, mensagens de log, mensagens de exceção e saídas do CLI em **português do Brasil**. |
| P-02 | O campo `nome_script` do log é o **nome do arquivo Python com extensão** onde a chamada de log ocorreu (token loguru `{file.name}`), por exemplo `chama_api.py`. |
| P-03 | O campo `linha` é o número da linha da chamada de log (token loguru `{line}`). |
| P-04 | O campo `LEVEL` é o nome do nível loguru em maiúsculas, **sem preenchimento/padding**: `TRACE`, `DEBUG`, `INFO`, `SUCCESS`, `WARNING`, `ERROR`, `CRITICAL`. |
| P-05 | O timestamp do log usa o **horário local** da máquina Windows, sem offset de fuso. |
| P-06 | Cada registro ocupa **uma única linha**: quebras de linha (`\r\n`, `\n`, `\r`) dentro da mensagem são substituídas pela sequência literal de dois caracteres `\n`. A única exceção é o traceback de `logger.exception(...)`, anexado nativamente pelo loguru nas linhas seguintes. |
| P-07 | O arquivo de log de uma execução de projeto é `projects/<nome>/logs/<nome>_YYYY-MM-DD.log`. O comando `deploy` também grava nesse arquivo (trilha de auditoria). Os demais comandos do CLI que não executam projeto (`create`, `list`, `validate`, `templates`, `cred`) registram **apenas no console**. |
| P-08 | A retenção de 180 dias é **fixa** (constante, não configurável) e baseada na data de modificação (`st_mtime`) do arquivo. A rotação diária ocorre à meia-noite local (`"00:00"`). |
| P-09 | O ambiente padrão é **`dev`** (fail-safe: produção nunca é executada implicitamente). Precedência: argumento `--env` > variável `RPA3003_ENV` > `dev`. |
| P-10 | `rpa3003 run` executa o `main.py` do projeto em **subprocesso** usando o mesmo interpretador (`sys.executable -X utf8`), garantindo isolamento de módulos e paridade com a execução direta `python main.py --env prd`. |
| P-11 | Credenciais são lidas do **Gerenciador de Credenciais do Windows** como credenciais genéricas (`CRED_TYPE_GENERIC`) via `pywin32` (`win32cred`). Convenção de nome de destino (*target*): `rpa3003/<projeto>/<env>/<alias>`. |
| P-12 | Integração com HashiCorp Vault está **fora do escopo** da versão 1.0.0; o Protocol `CredentialProvider` é o ponto de extensão para adicioná-la. |
| P-13 | O CLI é implementado com `argparse` (biblioteca padrão), sem dependências externas. |
| P-14 | Templates são renderizados com `string.Template` (biblioteca padrão), usando exclusivamente a sintaxe `${variavel}`. Arquivos com sufixo `.tpl` são renderizados e têm o sufixo removido; os demais são copiados byte a byte. |
| P-15 | Configuração **do framework** via `pydantic-settings` (variáveis de ambiente com prefixo `RPA3003_`). Configuração **do projeto** exclusivamente em `global_vars.py` (não há `.ini`, `.yaml` ou `.env` por projeto). |
| P-16 | Nome de projeto válido: regex `^[a-z][a-z0-9_]{2,49}$` (snake_case minúsculo, 3 a 50 caracteres, iniciado por letra). |
| P-17 | Padrão CSV: delimitador `;` e encoding `utf-8-sig` (compatível com Excel em pt-BR). |
| P-18 | Fuso padrão dos utilitários de data: `America/Sao_Paulo` (`zoneinfo` + pacote `tzdata`, obrigatório no Windows). Dia útil = segunda a sexta, excluindo feriados **passados explicitamente**; `brazil_holidays()` fornece feriados nacionais/estaduais via biblioteca `holidays`. |
| P-19 | Numeração de páginas nas APIs públicas de PDF é **1-based**. |
| P-20 | Automação desktop opera no **monitor primário**, com DPI awareness *per-monitor* ativado na inicialização do `DesktopBot`. |
| P-21 | E-mail: **somente envio via SMTP** (`smtplib`, STARTTLS, SSL ou relay sem autenticação), por restrição corporativa. Leitura de e-mails (IMAP/POP3), Outlook Desktop (COM/MAPI), EWS, Microsoft Graph e OAuth2 estão fora do escopo. |
| P-22 | Por padrão, apenas **uma execução simultânea** por par projeto+ambiente (arquivo de lock); a flag `--allow-concurrent` desativa a trava. |
| P-23 | Drivers de navegador são resolvidos pelo **Selenium Manager**; para ambientes sem internet/proxy restritivo, `RPA3003_DRIVERS_DIR` ou `BrowserOptions.driver_path` têm precedência. |
| P-24 | A suíte de testes roda em Windows. Testes que exigem navegador real ou tela (GUI) são marcados (`integration`, `gui`) e **não** executam por padrão. |
| P-25 | Códigos de saída padronizados: `0` sucesso, `1` erro de sistema, `2` uso incorreto do CLI, `3` erro de negócio, `4` erro de configuração/estrutura/credencial, `5` projeto em execução (lock), `130` interrompido (Ctrl+C). |
| P-26 | Versão inicial `1.0.0` (SemVer), declarada **somente** em `rpa_3003/__init__.py` (`__version__`). |
| P-27 | Todo arquivo texto lido/gravado pelo framework usa UTF-8 por padrão; o console do Windows é reconfigurado para UTF-8 na inicialização do logger. |
| P-28 | Cada step é um **módulo de nome livre** em `workflows/<env>/` (nome casando com `^[a-z][a-z0-9_]*$`, por exemplo `prepara_ambiente.py`, `chama_api.py`, `insere_dados_sistema.py`), com a função `run(context: ExecutionContext, ...) -> Any` (contrato funcional), e não uma classe, para reduzir a barreira de entrada dos desenvolvedores. O **primeiro parâmetro é sempre o contexto, passado explicitamente**; os demais parâmetros e o retorno são definidos por cada step. Os dados de um step para o seguinte passam pelo retorno e pelos parâmetros de `run`, repassados pelo `main.py`; `context.shared` fica para recursos que vivem a execução inteira (por exemplo, o navegador). |
| P-29 | Projetos residem em `projects/` relativo ao diretório de trabalho atual, sobrescrevível por `--projects-dir` ou `RPA3003_PROJECTS_DIR`. |
| P-30 | Arquivos complementares adicionados à arquitetura obrigatória (justificados em §7.2): `rpa_3003/__main__.py`, `rpa_3003/core/credentials.py`, `rpa_3003/core/workflow.py`, `rpa_3003/utils/txt_utils.py`, `rpa_3003/templates/scaffold.py`, conteúdo de `rpa_3003/templates/example/`, `pyproject.toml`, `requirements-dev.txt` e `.gitignore`. |
| P-31 | Distribuição interna: instalação via `pip install -e .` (desenvolvimento) ou wheel gerada por `python -m build`. Publicação no PyPI público fora do escopo. |
| P-32 | Todas as dependências são gratuitas, de código aberto e compatíveis com Windows (lista em RNF-012). |
| P-33 | A promoção de código `dev → prd` é feita **somente** por `rpa3003 deploy <nome_projeto>`, sempre de `workflows/dev` para `workflows/prd` (direção única), local à máquina onde o projeto está. Copia todo o conteúdo de `workflows/dev` (exceto o `__init__.py` da raiz e arquivos de cache), preserva arquivos que existam só em `prd` (salvo `--prune`), cria backup da versão anterior em `<projeto>/.deploy_backups/` (10 mais recentes) e exige confirmação interativa ou `--yes`. `global_vars.py`, `main.py`, `logs/` e `data/` não são tocados. |
| P-34 | Arquivo complementar adicional: `rpa_3003/core/deploy.py` (motor do deploy, justificado em §7.2). |
| P-35 | Cada projeto possui a pasta **`tests/`** (convenção do pytest) para testes específicos de suas funções, módulos e steps, com `pytest.ini` próprio e fixtures geradas pelo template. Os testes rodam com `rpa3003 test <nome> [--env dev\|prd]` ou `python -m pytest tests` a partir da raiz do projeto; o ambiente sob teste padrão é `dev`. A pasta é opcional para `validate` e não é alterada por `deploy`. O `pytest` é instalado pelo extra `rpa-3003[test]` (não é dependência de runtime). |
| P-36 | Arquivos complementares adicionais: `rpa_3003/testing.py` (helpers de teste para projetos) e, no template, `tests/pytest.ini.tpl`, `tests/conftest.py.tpl`, `tests/test_global_vars.py.tpl` e `tests/test_steps.py.tpl` (justificados em §7.2). |
| P-37 | O **`main.py` orquestra** a execução: define `orchestrate(context, steps)`, que chama cada step **explicitamente**, na ordem do processo, com `steps.<nome>.run(context, ...)`, e repassa os retornos (`registros = steps.chama_api.run(context)` → `steps.insere_dados_sistema.run(context, registros)`). O objeto `steps` entrega os módulos do ambiente selecionado (o `main.py` nunca importa `workflows.dev`/`workflows.prd` diretamente) e registra início, fim e duração de cada chamada. O parâmetro DEVE se chamar `steps`: é pelos acessos `steps.<nome>` que `validate_project_structure` e a falha rápida do runner descobrem, sem importar código, quais steps o projeto usa. O `main.py` é compartilhado por `dev` e `prd` (como o `global_vars.py`): um step novo chamado nele só existe em `prd` depois do `rpa3003 deploy`; até lá, `--env prd` encerra antes de executar qualquer step, com código `4`. |
| P-38 | **Tratamento de erro:** o módulo opcional `workflows/<env>/on_error.py` (único nome fixo de step), com `run(context: ExecutionContext) -> None`, é chamado pelo framework **somente** quando uma exceção sai de `orchestrate` (erro de negócio, erro técnico, configuração ou Ctrl+C), já com `context.status`, `context.failed_step` e `context.error` preenchidos. O `main.py` não o chama. Uma exceção dentro do `on_error` é registrada em `ERROR` e não altera o status nem o código de saída da falha original. Não há step de finalização obrigatório: limpeza que deve ocorrer sempre fica num `try/finally` do `main.py` ou é repetida no `on_error.py`. |

---

## 2. Objetivos e Métricas de Sucesso

| ID | Objetivo | Métrica | Meta | Forma de medição |
|---|---|---|---|---|
| OBJ-01 | Padronizar a estrutura de todos os projetos | % de projetos em `projects/` aprovados por `rpa3003 validate` | 100% | Execução de `rpa3003 validate` para cada projeto no pipeline de revisão |
| OBJ-02 | Reduzir o tempo de criação de um novo robô | Tempo de `rpa3003 create` | ≤ 5 s | Teste automatizado com `time.perf_counter()` |
| OBJ-03 | Acelerar o onboarding | Tempo entre `create` e primeira execução bem-sucedida de `run` do template | ≤ 15 min para um desenvolvedor novo; 0 alterações de código necessárias | Teste E2E `create → run` retornando código 0 |
| OBJ-04 | Logs 100% padronizados | % de linhas de log aderentes à regex oficial (§10.2) | 100% | Teste automatizado sobre arquivos de log gerados |
| OBJ-05 | Eliminar senhas em logs | Ocorrências de senha de credencial obtida em arquivos de log | 0 | Teste automatizado com credencial de teste e busca textual no log |
| OBJ-06 | Garantir qualidade do código do framework | Cobertura de testes de linha (pytest-cov) | ≥ 85% global; mínimos por pacote em §12.4 | `pytest --cov --cov-fail-under=85` |
| OBJ-07 | Tipagem completa | Erros do `mypy --strict` em `rpa_3003/` | 0 | Execução do mypy no gate de qualidade |
| OBJ-08 | Execução previsível | % de execuções com falha em que o `on_error.py` do projeto (quando existe) roda e o código de saída corresponde à §9.4 | 100% | Testes de unidade do `WorkflowRunner` |
| OBJ-09 | Inicialização leve | Tempo de `import rpa_3003` | ≤ 1 s em máquina de referência (4 vCPU, SSD) | Teste de performance com `python -X importtime` |
| OBJ-10 | Reaproveitamento | Linhas de código de infraestrutura (browser, log, arquivos) escritas por projeto | Redução ≥ 60% em relação aos projetos atuais | Comparação de LOC entre um projeto legado e seu equivalente migrado |

---

## 3. Escopo

### 3.1 Dentro do escopo

1. Pacote Python `rpa_3003` instalável via `setup.py`, com entry point de console `rpa3003`.
2. Núcleo (`core`): logging centralizado, configuração, exceções, credenciais e orquestração de workflow.
3. Utilitários (`utils`): filesystem, TXT, JSON, CSV, TAR/ZIP, datas (incluindo dias úteis e feriados brasileiros), criptografia simétrica e DPAPI, envio de e-mail via SMTP, imagens e PDF.
4. Bots (`bots`): navegador via Selenium (Chrome, Edge, Edge em modo IE) e automação desktop (imagem, teclado, mouse, janelas, área de transferência).
5. CLI com os comandos `create`, `run`, `deploy`, `test`, `list`, `validate`, `templates` e `cred` (`set`, `check`, `delete`).
6. Template de projeto `example` executável sem alterações.
7. Separação de ambientes `dev`/`prd` com seleção em tempo de execução.
8. Obtenção de credenciais do Windows a partir do `global_vars.py` de cada projeto.
9. Suíte de testes com pytest e gates de qualidade (cobertura, mypy, ruff).
10. `README.md` do framework com instalação, uso do CLI e guia de criação de projetos.
11. Pasta `tests/` em cada projeto gerado, com fixtures e testes de exemplo, e helpers `rpa_3003.testing` para testar funções, módulos e steps do projeto de forma isolada.

### 3.2 Fora do escopo (explicitamente)

1. Orquestrador/agendador próprio, filas de trabalho ou execução distribuída — o agendamento usa o **Agendador de Tarefas do Windows**.
2. Interface gráfica, dashboard web ou API REST de monitoramento.
3. Integração com HashiCorp Vault, Azure Key Vault ou CyberArk (apenas o ponto de extensão `CredentialProvider`).
4. Navegadores Firefox, Safari, Opera e Internet Explorer 11 *standalone*; Selenium Grid/RemoteWebDriver; Playwright.
5. Suporte a Linux/macOS como sistemas-alvo de execução (a importação em Linux é tolerada apenas para testes de unidade sem GUI).
6. Manipulação de planilhas Excel (`.xlsx`), SAP GUI Scripting e automação de mainframe/terminal 3270.
7. OCR avançado e extração inteligente de documentos; somente OCR opcional via Tesseract (RF-042, prioridade Could).
8. Qualquer funcionalidade de e-mail além do envio via SMTP: leitura de caixa postal (IMAP/POP3), Outlook Desktop (COM/MAPI), Exchange/EWS, Microsoft Graph e autenticação OAuth2.
9. Criação de arquivos ZIP protegidos por senha (AES/ZipCrypto). A extração de ZIP com senha ZipCrypto está dentro do escopo.
10. Automação desktop com sessão do Windows bloqueada, minimizada ou desconectada; reconhecimento de imagem em monitores secundários.
11. Reexecução automática do workflow completo após falha (há apenas o decorator `retry` para funções).
12. Ambientes além de `dev` e `prd` (por exemplo `hml`).
13. Gestão de ambientes virtuais por projeto: todos os projetos usam o ambiente Python onde o framework está instalado.
14. Deploy entre máquinas/servidores, integração do deploy com Git ou pipelines de CI/CD, deploy no sentido `prd → dev` e comando de rollback automatizado (a restauração de um backup de `.deploy_backups/` é manual, documentada no README).
15. Publicação no PyPI público.

---

## 4. Personas e Casos de Uso

### 4.1 Personas

| Persona | Perfil | Necessidades | Dores atuais |
|---|---|---|---|
| **Ana — Desenvolvedora RPA** | 2 anos de Python, automatiza portais web e sistemas desktop | Criar projetos rapidamente, APIs simples para navegador/arquivos, debug fácil em `dev` | Reescrever boilerplate; IEDriver instável; logs inúteis |
| **Carlos — Tech Lead** | Arquiteto, revisa todos os robôs | Padrão único, segurança de credenciais, extensibilidade | Cada robô tem estrutura diferente; senhas em código |
| **Marina — Analista de Sustentação** | Opera robôs em servidores Windows, sem perfil de desenvolvedora | Comando único para executar e validar; logs legíveis; códigos de saída claros | Não sabe se a falha é do sistema-alvo ou do robô |
| **Agente de IA implementador** | Agente de programação autônomo | Contratos completos e sem ambiguidade | Lacunas de especificação geram código incorreto |

### 4.2 Casos de uso

#### UC-01 — Criar um novo projeto RPA (Ana)

**Pré-condição:** framework instalado (`pip install -e .`) e terminal aberto em `rpa-framework/`.

1. Ana executa `rpa3003 create conciliacao_bancaria`.
2. O CLI valida o nome contra `^[a-z][a-z0-9_]{2,49}$`.
3. O CLI verifica que `projects/conciliacao_bancaria/` não existe.
4. O scaffolder renderiza o template `example` em `projects/conciliacao_bancaria/` e cria as pastas `logs/`, `data/input/`, `data/output/` e `data/temp/`.
5. O CLI imprime a árvore criada e o próximo comando sugerido.
6. Ana executa `rpa3003 run conciliacao_bancaria` (ambiente `dev` implícito).
7. O robô de exemplo roda os steps chamados pelo `main.py` (`prepara_ambiente` → `gera_relatorio` → `finaliza_processo`), grava `data/output/relatorio_<run_id>.json` e encerra com código `0`.

**Pós-condição:** projeto válido (`rpa3003 validate conciliacao_bancaria` retorna `0`) e log em `logs/conciliacao_bancaria_YYYY-MM-DD.log`.
**Fluxo alternativo:** se o projeto já existir, o CLI imprime `Projeto 'conciliacao_bancaria' já existe em <caminho>` e retorna `4` sem alterar nenhum arquivo.

#### UC-02 — Automatizar um sistema legado que exige modo IE (Ana)

**Pré-condição:** Edge instalado; IEDriverServer 32 bits disponível via Selenium Manager ou em `RPA3003_DRIVERS_DIR`; zoom 100%; Modo Protegido igual em todas as zonas.

1. Em `global_vars.py`, Ana define `browser=BrowserType.EDGE_IE` e `base_url` do sistema legado para `dev`.
2. No `prepara_ambiente.py` de `dev`, cria `Browser(BrowserType.EDGE_IE, BrowserOptions(ie_initial_url=settings.base_url))` e chama `start()`, armazenando a instância em `context.shared["browser"]`.
3. No `acessa_sistema_legado.py`, chamado em seguida pelo `main.py`, obtém a credencial com `global_vars.get_credential("SISTEMA_LEGADO", context.env)`.
4. Usa `browser.type_text(("id", "usuario"), cred.username)` e `browser.type_text(("id", "senha"), cred.password, sensitive=True)`.
5. Usa `browser.click(("id", "btnEntrar"))` e `browser.wait_visible(("css selector", "#menuPrincipal"))`.
6. Em caso de elemento inexistente, o framework lança `ElementNotFoundError`, salva screenshot em `logs/screenshots/`, o runner marca o status `SYSTEM_ERROR` e chama o `on_error.py`.
7. No `finaliza_processo.py` (último step do `main.py`) e no `on_error.py` (caminho de falha), chama `browser.quit()`; o framework encerra o processo IEDriverServer associado mesmo se o `quit` do WebDriver falhar.

**Pós-condição:** nenhuma instância órfã de `IEDriverServer.exe` iniciada por essa execução permanece ativa.

#### UC-03 — Executar em produção pelo Agendador de Tarefas (Marina)

**Pré-condição:** código promovido para `workflows/prd/` com `rpa3003 deploy conciliacao_bancaria` (UC-07); credenciais gravadas **na conta de serviço** que executará o robô.

1. Marina, logada como a conta de serviço `svc_rpa`, executa `rpa3003 cred set rpa3003/conciliacao_bancaria/prd/portal_banco --username usuario_banco` e digita a senha no prompt oculto.
2. Marina valida com `rpa3003 cred check rpa3003/conciliacao_bancaria/prd/portal_banco` (saída: `Credencial encontrada: usuário=usuario_banco`, sem exibir a senha).
3. Marina executa `rpa3003 validate conciliacao_bancaria` → código `0`.
4. Cria uma tarefa no Agendador de Tarefas: programa `C:\rpa\venv\Scripts\rpa3003.exe`, argumentos `run conciliacao_bancaria --env prd`, "Iniciar em" `C:\rpa\rpa-framework`, executar como `svc_rpa`.
5. No horário agendado, o robô executa; o Agendador registra o código de saída (`0`, `1`, `3`, `4` ou `5`).
6. Se uma segunda instância for disparada enquanto a primeira roda, ela encerra imediatamente com código `5` e uma linha `WARNING` no log.

**Pós-condição:** log diário em `projects/conciliacao_bancaria/logs/` com cabeçalho contendo `run_id`, ambiente, usuário e versão do framework.

#### UC-04 — Automação desktop com relatório PDF por e-mail (Ana)

1. No step `abre_erp.py`, Ana usa `DesktopBot().start_application(Path(r"C:\ERP\erp.exe"), title_re=".*ERP Login.*")` e guarda o bot em `context.shared["bot"]`.
2. No step `exporta_relatorio.py`, usa `bot.click_image("btn_relatorios.png")`, `bot.type_text("Período: 11/2026")` (acentos enviados via área de transferência) e `bot.hotkey("ctrl", "p")`.
3. Aguarda o arquivo exportado com `filesystem_utils.wait_for_file(context.paths.output, "*.pdf", timeout=120)` e o retorna ao `main.py`.
4. No step `valida_relatorio.py`, que recebe o arquivo como parâmetro (`steps.valida_relatorio.run(context, arquivo)`), extrai o texto com `pdf_utils.extract_text(arquivo)` e valida um total; se o total divergir, lança `BusinessError("Total divergente")`.
5. No step `envia_relatorio.py`, envia o PDF com `send_email(EmailMessage(...), SmtpConfig.from_credential("smtp.empresa.com.br", cred))`, usando a credencial SMTP obtida por `global_vars.get_credential("SMTP", context.env)`.
6. Com `BusinessError`, o runner registra o status `BUSINESS_ERROR`, chama o `on_error.py` (que fecha o ERP e avisa a área de negócio) e o processo encerra com código `3`, distinguindo falha de regra de negócio de falha técnica.

#### UC-05 — Diagnosticar uma falha em produção (Marina)

1. O Agendador mostra "Último resultado: 0x1" (código `1`, erro de sistema).
2. Marina abre `projects/conciliacao_bancaria/logs/conciliacao_bancaria_2026-11-24.log`.
3. Localiza o `run_id` no cabeçalho da execução e filtra as linhas `[ERROR]`.
4. A linha indica `[ERROR] [workflow.py] [...] [svc_rpa] Falha no step 'baixa_extrato': ElementNotFoundError ...`, seguida do traceback e das linhas do `on_error`.
5. A mensagem contém o caminho do screenshot salvo em `logs/screenshots/<run_id>_<timestamp>.png`.
6. Marina abre o screenshot, identifica que o portal está fora do ar e registra um incidente para o sistema-alvo, sem acionar o desenvolvedor.

#### UC-06 — Estender o framework com um novo navegador (Carlos)

1. Carlos cria uma classe que implementa o Protocol `DriverBuilder` (método `build(options) -> WebDriver`).
2. Registra com `DriverFactory.register("firefox", FirefoxDriverBuilder())` no step de preparação do projeto (por exemplo, `prepara_ambiente.py`) ou num módulo de extensão.
3. Usa `Browser("firefox", options)`; toda a API do `Browser` funciona sem alteração no framework.

#### UC-07 — Promover alterações de `dev` para `prd` (Ana e Carlos)

**Pré-condição:** alterações em `workflows/dev/` testadas com `rpa3003 run conciliacao_bancaria --env dev` e revisadas por Carlos.

1. Ana executa `rpa3003 deploy conciliacao_bancaria --dry-run` e revisa o plano (`+` adicionados, `~` modificados, `-` removidos, `=` mantidos só em prd).
2. Ana executa `rpa3003 deploy conciliacao_bancaria` e confirma com `s`.
3. O framework verifica que não há execução em `prd` em andamento (lock); se houver, encerra com código `5` sem alterar nada.
4. A versão anterior de `workflows/prd/` é guardada em `.deploy_backups/prd_<AAAAMMDD-HHMMSS>/` e o novo conteúdo é aplicado de forma atômica.
5. O CLI imprime `Deploy concluído: adicionados=1 modificados=2 removidos=0 mantidos=0 inalterados=1. Backup: <caminho>`.
6. O log do projeto registra quem fez o deploy, quando e cada arquivo alterado.

**Fluxo alternativo:** se a validação pós-troca falhar, o backup é restaurado automaticamente como `workflows/prd/` e o comando retorna `1`.

#### UC-08 — Testar funções e módulos específicos de um projeto (Ana)

1. Ana cria `workflows/dev/calculos.py` com a função `aplicar_desconto(valor: float, taxa: float) -> float`, usada pelo step `concilia_lancamentos` (`from . import calculos`, import relativo que vale em `dev` e em `prd`).
2. Cria `tests/test_calculos.py` usando a fixture `step("calculos")` e coloca um CSV de exemplo em `tests/fixtures/`.
3. Executa só esse arquivo: `rpa3003 test conciliacao_bancaria -- tests/test_calculos.py`.
4. Executa a suíte do projeto em `dev`: `rpa3003 test conciliacao_bancaria` (código `0`).
5. Promove com `rpa3003 deploy conciliacao_bancaria` e executa os mesmos testes contra `prd`: `rpa3003 test conciliacao_bancaria --env prd`.

**Pós-condição:** nenhum teste gravou em `logs/` ou `data/` reais do projeto nem acessou o Gerenciador de Credenciais (contexto e credenciais isolados por `rpa_3003.testing`).

---

## 5. Requisitos Funcionais

**Legenda de prioridade (MoSCoW):** **Must** = obrigatório na 1.0.0 · **Should** = importante, entra na 1.0.0 salvo bloqueio técnico documentado · **Could** = desejável, implementado após todos os Must/Should · **Won't** = não implementado nesta versão.

### 5.1 Estrutura de projetos (Recurso 1)

#### RF-001 — Estrutura padrão de projeto
- **Prioridade:** Must
- **Descrição:** Todo projeto RPA DEVE residir em `projects/<nome>/` com exatamente a estrutura definida em §7.1.2: `workflows/__init__.py`, `workflows/dev/` e `workflows/prd/` (cada uma com `__init__.py`, um módulo por step chamado em `main.py` — nomes livres, P-28/P-37 — e, opcionalmente, `on_error.py` e módulos auxiliares), `logs/`, `data/` (com `input/`, `output/`, `temp/`), `tests/` (RF-058), `main.py` (com a função `orchestrate`) e `global_vars.py`.
- **Critérios de aceitação:**
  - [ ] Dado um projeto criado por `rpa3003 create demo_proj`, Quando a árvore de `projects/demo_proj/` é listada, Então ela contém os 23 arquivos e 10 diretórios descritos em §11.1, e nenhum arquivo `.tpl`.
  - [ ] Dado o projeto criado, Quando `python -c "import ast,sys; ast.parse(open(sys.argv[1],encoding='utf-8').read())"` é executado sobre cada `.py` gerado, Então nenhum erro de sintaxe ocorre.

#### RF-002 — Resolução centralizada de caminhos do projeto
- **Prioridade:** Must
- **Descrição:** A classe `ProjectPaths` (em `core/config.py`) DEVE ser a única fonte de caminhos de um projeto (`root`, `workflows`, `logs`, `data`, `input`, `output`, `temp`, `main_py`, `global_vars_py`), todos absolutos (`Path.resolve()`).
- **Critérios de aceitação:**
  - [ ] Dado `ProjectPaths.from_root(Path("projects/demo_proj"))`, Quando os atributos são lidos, Então todos são `Path` absolutos e `paths.logs == paths.root / "logs"`, `paths.input == paths.root / "data" / "input"`.
  - [ ] Dado um diretório sem `logs/` e `data/`, Quando `paths.ensure_runtime_dirs()` é chamado, Então `logs/`, `data/input/`, `data/output/` e `data/temp/` passam a existir e a chamada é idempotente.

#### RF-003 — Validação da estrutura de projeto
- **Prioridade:** Must
- **Descrição:** `validate_project_structure(root, *, env=None)` DEVE retornar a lista de problemas encontrados (lista vazia = válido), via análise estática (`ast`, sem importar código), verificando: (1) a presença de cada arquivo/diretório obrigatório; (2) o `main.py`: sintaxe e os steps que ele chama, descobertos pelos acessos `steps.<nome>` (P-37), com nomes válidos, ao menos um step e sem chamar `on_error`; (3) para cada ambiente validado (`env` informado ou, se `None`, `dev` e `prd`) e cada step chamado, que `workflows/<env>/<nome>.py` existe e define uma função de nível de módulo `run` com ao menos um parâmetro posicional (o contexto); (4) se `workflows/<env>/on_error.py` existir, que define `run` com exatamente um parâmetro posicional. Módulos auxiliares não chamados pelo `main.py` não são validados. A pasta `tests/` é opcional e não é validada.
- **Critérios de aceitação:**
  - [ ] Dado um projeto válido, Quando a validação é executada, Então retorna `[]`.
  - [ ] Dado um `main.py` que chama `steps.chama_api` e um projeto sem `workflows/prd/chama_api.py`, Quando a validação é executada, Então retorna um item contendo `workflows/prd/chama_api.py` e a palavra `ausente`; com `env=Environment.DEV`, retorna `[]`.
  - [ ] Dado um step cuja função se chama `execute` em vez de `run`, Quando a validação é executada, Então retorna um item contendo `função 'run(context)' não encontrada`.
  - [ ] Dado um step com `def run():`, Quando a validação é executada, Então retorna um item contendo `função 'run' deve receber 'context' como primeiro parâmetro`; dado `def run(context, registros):`, Então nenhum problema é relatado.
  - [ ] Dado `on_error.py` com `def run(context, extra):`, Então retorna um item contendo `função 'run' deve receber exatamente 1 parâmetro (context)`; dado um projeto sem `on_error.py`, Então nenhum problema se refere a ele.
  - [ ] Dado um step (ou o `main.py`) com erro de sintaxe, Quando a validação é executada, Então retorna um item contendo `erro de sintaxe` e o número da linha, sem lançar exceção.
  - [ ] Dado um `main.py` sem nenhum acesso `steps.<nome>`, Então retorna o item `main.py: nenhum step chamado (use steps.<nome>.run(context, ...))`; dado um `main.py` que chama `steps.on_error.run(context)`, Então retorna um item contendo `'on_error' é chamado automaticamente pelo framework`.
  - [ ] Dado `workflows/dev/calculos.py` sem `run` e não chamado pelo `main.py`, Então nenhum problema se refere a ele.

#### RF-004 — Validação do nome de projeto
- **Prioridade:** Must
- **Descrição:** `validate_project_name(name)` DEVE aceitar apenas nomes que casem com `^[a-z][a-z0-9_]{2,49}$` e que não sejam palavras reservadas do Python (`keyword.iskeyword`) nem nomes de módulos da biblioteca padrão (`sys.stdlib_module_names`).
- **Critérios de aceitação:**
  - [ ] Dado `"conciliacao_bancaria"`, Quando validado, Então retorna o próprio nome.
  - [ ] Dado `"Conciliacao"`, `"1projeto"`, `"ab"`, `"meu-projeto"`, `"class"` ou `"json"`, Quando validado, Então lança `InvalidProjectNameError` com mensagem que cita a regra violada.

### 5.2 Separação de ambientes e workflow (Recurso 7)

#### RF-005 — Seleção de ambiente em tempo de execução
- **Prioridade:** Must
- **Descrição:** O ambiente (`dev` ou `prd`) DEVE ser escolhido em tempo de execução com precedência `--env` > `RPA3003_ENV` > `dev`. Valores são *case-insensitive*; qualquer outro valor é erro de configuração.
- **Critérios de aceitação:**
  - [ ] Dado `python main.py` sem argumentos e sem `RPA3003_ENV`, Quando executado, Então os steps de `workflows/dev/` são executados e o cabeçalho do log contém `env=dev`.
  - [ ] Dado `RPA3003_ENV=prd` e `python main.py --env dev`, Quando executado, Então o ambiente efetivo é `dev`.
  - [ ] Dado `--env PRD`, Quando executado, Então o ambiente efetivo é `prd`.
  - [ ] Dado `--env hml`, Quando executado, Então o processo encerra com código `2` (erro de uso do argparse) e mensagem listando `dev, prd`.

#### RF-006 — Carregamento isolado de steps por ambiente
- **Prioridade:** Must
- **Descrição:** O runner DEVE importar somente módulos `workflows.<env>.*` do ambiente selecionado. **Antes** de chamar `orchestrate`, DEVE importar os steps chamados no `main.py` (descobertos estaticamente, como em RF-003) e o `on_error.py`, se existir (falha rápida): se algum deles não carregar, nenhum step é executado. Nenhum módulo do outro ambiente pode ser importado.
- **Critérios de aceitação:**
  - [ ] Dado `--env dev`, Quando a execução termina, Então `sys.modules` não contém nenhuma chave iniciada por `workflows.prd`.
  - [ ] Dado um step chamado no `main.py` com `ImportError` em `prd`, Quando `--env prd` é executado, Então nenhum step é executado, o log registra `ERROR` com o nome do módulo e o código de saída é `4`.
  - [ ] Dado um `main.py` que chama `steps.novo_step` e `workflows/prd/novo_step.py` inexistente (step criado em `dev` e ainda não implantado), Quando `--env prd` é executado, Então nenhum step é executado, o log registra `ERROR` contendo `workflows.prd.novo_step` e o código de saída é `4`.

#### RF-007 — Orquestração explícita pelo `main.py` e tratador `on_error`
- **Prioridade:** Must
- **Descrição:** `WorkflowRunner.run()` DEVE chamar a função `orchestrate(context, steps)` do projeto, que executa os steps na ordem em que os chama (P-37). Cada `steps.<nome>.run(...)` repassa os argumentos ao `run` do módulo, devolve o retorno dele e registra início, fim e duração. Se uma exceção sair de `orchestrate`, o runner registra a falha (status, step e erro) e chama o `on_error.py` do ambiente, se existir, **exatamente uma vez** (P-38); sem falha, o `on_error` não é chamado.
- **Critérios de aceitação:**
  - [ ] Dado `orchestrate` que chama `a`, `b` e `c`, Quando o runner executa, Então os três rodam nessa ordem, todos recebem a mesma instância de `ExecutionContext` e o resultado é `SUCCESS`.
  - [ ] Dado `registros = steps.chama_api.run(context)` seguido de `steps.insere_dados_sistema.run(context, registros)`, Quando o runner executa, Então `insere_dados_sistema` recebe exatamente o objeto retornado por `chama_api`, e `steps.<nome>.run(...)` devolve o valor retornado pelo `run` do módulo.
  - [ ] Dado `b` que lança `RPASystemError`, Quando o runner executa, Então `c` não é chamado, o status é `SYSTEM_ERROR`, `failed_step == "b"` e `on_error.run` é chamado exatamente uma vez com `context.status == RunStatus.SYSTEM_ERROR`, `context.failed_step == "b"` e `context.error` igual à exceção lançada.
  - [ ] Dado uma execução sem falhas, Então `on_error.run` não é chamado; dado um projeto sem `on_error.py` e um step que falha, Então a execução termina com o código correspondente à falha, sem erro adicional.
  - [ ] Dado `on_error` que lança exceção após `BusinessError` em `b`, Quando o runner termina, Então o status final permanece `BUSINESS_ERROR` e `failed_step == "b"` (o erro original não é mascarado), e o erro do `on_error` é registrado em `ERROR` como `Falha no step 'on_error': <Tipo>: <mensagem>`.
  - [ ] Dado `orchestrate` que captura (`try/except`) a exceção de um step e continua, Então o status final é `SUCCESS` e `on_error` não é chamado; dado `orchestrate` com `try/finally`, Então o step chamado no `finally` roda também após a falha, e `failed_step` continua sendo o step que falhou primeiro.
  - [ ] Dado `orchestrate` que lança `BusinessError` fora de qualquer step, Então `failed_step` é o nome da função de orquestração (`"orchestrate"`); dado `raise BusinessError(...) from exc`, em que `exc` veio de um step, Então `failed_step` é o nome desse step.
  - [ ] Para cada step executado, o log contém `Iniciando step '<nome>'` e `Step '<nome>' finalizado em <segundos>s`.

#### RF-008 — Classificação de erros e códigos de saída
- **Prioridade:** Must
- **Descrição:** O resultado DEVE ser mapeado para códigos de saída: `SUCCESS→0`, `SYSTEM_ERROR→1`, `BUSINESS_ERROR→3`, `INTERRUPTED→130`; erros de configuração/estrutura/credencial antes ou durante os steps → `4`; lock ocupado → `5`. `BusinessError` é registrado em `ERROR` sem traceback; demais exceções em `ERROR` com traceback (`logger.exception`).
- **Critérios de aceitação:**
  - [ ] Dado cada combinação da tabela §9.4, Quando `run_project()` retorna, Então o inteiro retornado corresponde à tabela.
  - [ ] Dado `KeyboardInterrupt` durante um step, Quando o runner executa, Então `on_error` é chamado, o status é `INTERRUPTED` e o retorno é `130`.
  - [ ] Dado `CredentialNotFoundError` lançada dentro de um step, Quando o runner termina, Então o retorno é `4`.

#### RF-009 — Contexto de execução compartilhado
- **Prioridade:** Must
- **Descrição:** `orchestrate`, cada step (como primeiro argumento explícito de `run`) e o `on_error` DEVEM receber a mesma instância de `ExecutionContext`, contendo nome do projeto, ambiente, caminhos, usuário, `run_id`, horário de início, logger, argumentos extras, o dicionário `shared` (recursos que vivem a execução inteira) e o estado da falha (`status`, `error`, `failed_step`). Os dados do processo passam de um step para o seguinte pelo retorno e pelos parâmetros de `run`, repassados pelo `main.py` (P-28).
- **Critérios de aceitação:**
  - [ ] Dado um step `a` que faz `context.shared["x"] = 1`, Quando o step `b`, chamado depois, lê `context.shared["x"]`, Então obtém `1`.
  - [ ] Dado `rpa3003 run demo_proj -- --data-ref 2026-11`, Quando o step lê `context.extra_args`, Então obtém `["--data-ref", "2026-11"]`.
  - [ ] `context.run_id` casa com `^\d{8}-\d{6}-[0-9a-f]{6}$`.

#### RF-010 — Decorator de retentativa
- **Prioridade:** Should
- **Descrição:** `retry(times, delay_s, backoff, exceptions)` DEVE reexecutar a função decorada quando ela lançar uma das exceções informadas (padrão: `RPASystemError`), com atraso exponencial, registrando `WARNING` a cada tentativa. `BusinessError` NUNCA é retentada, mesmo se listada.
- **Critérios de aceitação:**
  - [ ] Dado uma função que falha 2 vezes com `RPASystemError` e depois retorna `"ok"`, Quando decorada com `retry(times=3, delay_s=0)`, Então retorna `"ok"` e o log contém 2 linhas `WARNING` com `Tentativa 1/3` e `Tentativa 2/3`.
  - [ ] Dado uma função que lança `BusinessError`, Quando decorada com `retry(times=3, exceptions=(Exception,))`, Então a exceção é propagada na primeira chamada.
  - [ ] Dado `times=3` e falha permanente, Quando executada, Então a última exceção é propagada após 3 tentativas.

#### RF-011 — Instância única por projeto e ambiente
- **Prioridade:** Should
- **Descrição:** `run_project()` DEVE adquirir o lock `<raiz_projeto>/.rpa3003_<env>.lock` contendo o PID. Se o lock existir e o PID estiver vivo (`psutil.pid_exists`), a execução encerra com `ProjectLockedError` (código `5`). Lock com PID morto é considerado obsoleto, sobrescrito, e é registrado um `WARNING`. A flag `--allow-concurrent` desativa a verificação.
- **Critérios de aceitação:**
  - [ ] Dado um lock com PID do próprio processo de teste, Quando `run_project()` é chamado, Então retorna `5` e nenhum step é executado.
  - [ ] Dado um lock com PID inexistente, Quando `run_project()` é chamado, Então a execução prossegue e o log contém `Lock obsoleto removido`.
  - [ ] Dado qualquer término (sucesso, erro ou `KeyboardInterrupt`), Então o arquivo de lock é removido.

### 5.3 Logging centralizado (Recurso 4)

#### RF-012 — Fábrica única de logger
- **Prioridade:** Must
- **Descrição:** Framework e projetos DEVEM obter o logger exclusivamente por `rpa_3003.core.logger.get_logger()` / `setup_logging()`, que operam sobre um singleton `LoggerFactory` e o objeto global `loguru.logger`. O módulo `logging` da biblioteca padrão NÃO DEVE ser exposto como interface pública.
- **Critérios de aceitação:**
  - [ ] Dado duas chamadas `LoggerFactory.instance()`, Então retornam o mesmo objeto (`is`).
  - [ ] Dado `setup_logging()` chamado duas vezes com o mesmo `logs_dir`, Quando uma mensagem é registrada, Então ela aparece exatamente uma vez no arquivo (sem handlers duplicados).
  - [ ] Busca textual por `import logging` em `rpa_3003/` encontra apenas `core/logger.py` (uso interno no interceptador).

#### RF-013 — Formato obrigatório de log
- **Prioridade:** Must
- **Descrição:** Toda linha de log (arquivo e console) DEVE seguir exatamente `[YYYY-MM-DD HH:MM:SS] [LEVEL] [nome_script] [linha] [user] mensagem`, implementado pela string loguru `"[{time:YYYY-MM-DD HH:mm:ss}] [{level}] [{file.name}] [{line}] [{extra[user]}] {message}"`.
- **Critérios de aceitação:**
  - [ ] Dado `get_logger().info("teste")` chamado na linha 10 de `exemplo.py` pelo usuário `ana`, Então o arquivo contém uma linha que casa com `^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] \[INFO\] \[exemplo\.py\] \[10\] \[ana\] teste$`.
  - [ ] Dado `get_logger().info("a\nb")`, Então o arquivo contém `... a\nb` (literal) em uma única linha.
  - [ ] 100% das linhas não-traceback de um arquivo gerado no teste E2E casam com a regex de §10.2.

#### RF-014 — Parametrização do campo `user`
- **Prioridade:** Must
- **Descrição:** O usuário DEVE ser parametrizável em `setup_logging(user=...)` (padrão global) e em `get_logger(user=...)` (sobrescrita por instância). Quando não informado ou vazio, DEVE ser `getpass.getuser()`; se essa chamada falhar, `"desconhecido"`. Os caracteres `[`, `]`, `\r` e `\n` são substituídos por `_`.
- **Critérios de aceitação:**
  - [ ] Dado `setup_logging(logs_dir)` sem `user`, com `getpass.getuser` simulado retornando `"joao.silva"`, Então as linhas contêm `[joao.silva]`.
  - [ ] Dado `setup_logging(logs_dir, user="robo01")`, Então `get_logger().info("x")` grava `[robo01]` e `get_logger(user="ana").info("y")` grava `[ana]`.
  - [ ] Dado `user="a]b"`, Então a linha contém `[a_b]`.
  - [ ] Dado `rpa3003 run demo_proj --user robo01`, Então o log do projeto contém `[robo01]`.

#### RF-015 — Rotação diária e retenção de 180 dias
- **Prioridade:** Must
- **Descrição:** O sink de arquivo DEVE gravar em `<logs_dir>/<file_prefix>_{time:YYYY-MM-DD}.log` com `rotation="00:00"`, `retention=<função segura>` (remove arquivos `*.log` do `logs_dir` com `st_mtime` mais antigo que 180 dias, ignorando arquivos bloqueados) e `encoding="utf-8"`. Na inicialização, `cleanup_old_logs()` também é executado.
- **Critérios de aceitação:**
  - [ ] Dado `logger.add` espionado, Quando `setup_logging` é chamado, Então o sink de arquivo recebe `rotation="00:00"`, `encoding="utf-8"`, `enqueue=True` e `retention` chamável.
  - [ ] Dado arquivos `.log` com `mtime` de 181 dias e de 179 dias, Quando `cleanup_old_logs(logs_dir)` é executado, Então apenas o de 181 dias é removido e o retorno é `1`.
  - [ ] Dado um arquivo antigo aberto com bloqueio exclusivo por outro processo (simulado via `PermissionError`), Quando a limpeza roda, Então nenhuma exceção é propagada e um `WARNING` é registrado.
  - [ ] Dado execução às 2026-11-24, Então o arquivo criado é `demo_proj_2026-11-24.log`.

#### RF-016 — Interceptação do `logging` padrão
- **Prioridade:** Should
- **Descrição:** Mensagens de bibliotecas que usam `logging` (Selenium, urllib3, pywinauto, PIL, pdfminer) DEVEM ser redirecionadas ao loguru via `InterceptHandler`, preservando o arquivo e a linha de origem, com nível mínimo padrão `WARNING` para essas bibliotecas.
- **Critérios de aceitação:**
  - [ ] Dado `logging.getLogger("selenium").warning("w")` após `setup_logging`, Então o arquivo do loguru contém uma linha `[WARNING]` com a mensagem `w` no formato oficial.
  - [ ] Dado `logging.getLogger("selenium").info("i")`, Então nada é gravado.

#### RF-017 — Mascaramento de segredos
- **Prioridade:** Must
- **Descrição:** Toda senha obtida por `get_credential()` DEVE ser registrada via `register_secret()`; um *patcher* do loguru substitui qualquer ocorrência de segredo registrado (com 4 ou mais caracteres) na mensagem por `****`.
- **Critérios de aceitação:**
  - [ ] Dado uma credencial com senha `S3nh@Forte`, Quando `get_logger().info(f"senha={cred.password}")` é chamado, Então o arquivo contém `senha=****` e não contém `S3nh@Forte`.
  - [ ] `repr(cred)` e `str(cred)` não contêm a senha.

### 5.4 Credenciais do Windows (Recurso 8)

#### RF-018 — Leitura do Gerenciador de Credenciais do Windows
- **Prioridade:** Must
- **Descrição:** `WindowsCredentialProvider.get(target)` DEVE ler uma credencial genérica via `win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC)`, decodificar `CredentialBlob` como UTF-16-LE (alternativa: UTF-8 em caso de `UnicodeDecodeError`) e retornar `Credential(target, username, password)`.
- **Critérios de aceitação:**
  - [ ] Dado uma credencial criada por `cmdkey /generic:rpa3003/demo/dev/portal /user:ana /pass:Xyz123!`, Quando `get_credential("rpa3003/demo/dev/portal")` é chamado em Windows, Então retorna `username == "ana"` e `password == "Xyz123!"` (teste marcado `windows`).
  - [ ] Dado um target inexistente, Então lança `CredentialNotFoundError` cuja mensagem contém o target e a instrução `rpa3003 cred set <target>`.
  - [ ] O log contém `Credencial obtida: target=<target> usuário=<username>` em `INFO` e nunca a senha.

#### RF-019 — `global_vars.py` como ponto único de configuração e credenciais do projeto
- **Prioridade:** Must
- **Descrição:** O `global_vars.py` gerado DEVE expor `PROJECT_NAME`, `SETTINGS: dict[Environment, EnvSettings]`, `CREDENTIAL_TARGETS: dict[Environment, dict[str, str]]`, `get_settings(env)` e `get_credential(alias, env)`. Credenciais NÃO DEVEM ser lidas no momento da importação (leitura sob demanda).
- **Critérios de aceitação:**
  - [ ] Dado o `global_vars.py` gerado, Quando importado sem nenhuma credencial cadastrada, Então a importação não lança exceção.
  - [ ] Dado `get_credential("SISTEMA_ALVO", Environment.PRD)`, Então o target consultado é `rpa3003/<projeto>/prd/sistema_alvo`.
  - [ ] Dado alias inexistente, Então lança `ConfigError` listando os aliases disponíveis para o ambiente.

#### RF-020 — Providers alternativos de credenciais
- **Prioridade:** Should
- **Descrição:** DEVEM existir `EnvCredentialProvider` (variáveis `RPA3003_CRED_<TARGET_NORMALIZADO>_USERNAME` e `_PASSWORD`, onde o target é convertido para maiúsculas e todo caractere não alfanumérico vira `_`) e `MemoryCredentialProvider` (testes). O provider padrão é escolhido por `RPA3003_CREDENTIAL_PROVIDER` (`windows`, `env` ou `memory`); sem a variável, `windows` em `sys.platform == "win32"` e `env` nos demais.
- **Critérios de aceitação:**
  - [ ] Dado `RPA3003_CRED_RPA3003_DEMO_DEV_PORTAL_USERNAME=ana` e `..._PASSWORD=x1y2`, Quando `EnvCredentialProvider().get("rpa3003/demo/dev/portal")` é chamado, Então retorna `ana`/`x1y2`.
  - [ ] Dado `RPA3003_CREDENTIAL_PROVIDER=memory`, Então `get_credential_provider()` retorna `MemoryCredentialProvider`.
  - [ ] Dado `RPA3003_CREDENTIAL_PROVIDER=vault`, Então lança `ConfigError` com os valores aceitos.

#### RF-021 — Gestão de credenciais via CLI
- **Prioridade:** Should
- **Descrição:** `rpa3003 cred set|check|delete` DEVE gravar (`CredWrite`, `CRED_PERSIST_LOCAL_MACHINE`), verificar existência (exibindo apenas o usuário) e remover credenciais. A senha é lida por `getpass.getpass()` ou, com `--password-stdin`, da primeira linha de `stdin`; nunca por argumento de linha de comando.
- **Critérios de aceitação:**
  - [ ] Dado `rpa3003 cred set alvo --username ana` com senha digitada, Então `rpa3003 cred check alvo` imprime `Credencial encontrada: usuário=ana` e retorna `0`.
  - [ ] Dado `rpa3003 cred check inexistente`, Então retorna `4`.
  - [ ] Dado `rpa3003 cred delete alvo` sem `--yes`, Então solicita confirmação `s/N`; resposta diferente de `s` cancela e retorna `0` sem remover.
  - [ ] O parser não possui opção `--password`.

### 5.5 Suporte multi-browser (Recurso 2)

#### RF-022 — Classe única de abstração `Browser`
- **Prioridade:** Must
- **Descrição:** `Browser` DEVE oferecer uma API idêntica para `BrowserType.CHROME`, `BrowserType.EDGE` e `BrowserType.EDGE_IE` (navegação, busca, clique, digitação, seleção, esperas, frames, janelas, alertas, scripts, screenshots, downloads, cookies e encerramento), conforme §8.3.1, funcionando como gerenciador de contexto.
- **Critérios de aceitação:**
  - [ ] Dado `with Browser(BrowserType.CHROME, opts) as b:`, Quando o bloco termina (com ou sem exceção), Então `b.quit()` foi chamado e `b.is_running is False`.
  - [ ] Dado `Browser("chrome")` (string), Então é equivalente a `Browser(BrowserType.CHROME)`.
  - [ ] Dado `Browser("opera")` sem builder registrado, Quando `start()` é chamado, Então lança `BrowserNotSupportedError` listando os tipos disponíveis.
  - [ ] Dado `b.driver` antes de `start()`, Então lança `BrowserError("Navegador não iniciado...")`.

#### RF-023 — Google Chrome
- **Prioridade:** Must
- **Descrição:** O `ChromeDriverBuilder` DEVE criar `webdriver.Chrome` aplicando `BrowserOptions`: `--headless=new` quando `headless`, `--window-size` ou maximização, `user_data_dir`, `profile_directory`, `proxy`, argumentos extras, preferências de download e `accept_insecure_certs`.
- **Critérios de aceitação:**
  - [ ] Dado `BrowserOptions(headless=True, download_dir=Path("d"))`, Quando as opções são construídas (sem iniciar driver), Então `"--headless=new"` está em `options.arguments` e `options.experimental_options["prefs"]["download.default_directory"]` é o caminho absoluto de `d`.
  - [ ] Teste de integração (`integration`): abrir `about:blank`, ler `title`, encerrar, sem processos `chromedriver.exe` órfãos do PID iniciado.

#### RF-024 — Microsoft Edge (Chromium)
- **Prioridade:** Must
- **Descrição:** O `EdgeDriverBuilder` DEVE criar `webdriver.Edge` com as mesmas regras do Chrome, usando `EdgeOptions` e `msedgedriver.exe`.
- **Critérios de aceitação:**
  - [ ] Mesmos critérios de RF-023 aplicados a `EdgeOptions`.

#### RF-025 — Edge em modo IE (IEDriver)
- **Prioridade:** Must
- **Descrição:** O `EdgeIEModeDriverBuilder` DEVE criar `webdriver.Ie` com `IeOptions` configurado com `attach_to_edge_chrome = True`, `edge_executable_path` (explícito em `binary_path` ou detectado em `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe` e, em seguida, `C:\Program Files\Microsoft\Edge\Application\msedge.exe`), `ignore_zoom_level`, `ignore_protected_mode_settings`, `require_window_focus`, `ensure_clean_session`, `initial_browser_url` e `browser_attach_timeout`. `headless=True` com `EDGE_IE` DEVE lançar `ConfigError`.
- **Critérios de aceitação:**
  - [ ] Dado `BrowserOptions(ie_initial_url="https://legado.local")`, Quando as `IeOptions` são construídas, Então `attach_to_edge_chrome is True`, `initial_browser_url == "https://legado.local"` e `edge_executable_path` aponta para um `msedge.exe` existente (teste `windows`).
  - [ ] Dado Edge não encontrado em nenhum caminho, Então lança `DriverInitializationError` com os caminhos verificados.
  - [ ] Dado `BrowserOptions(headless=True)` e `EDGE_IE`, Então `start()` lança `ConfigError` contendo `modo IE não suporta headless`.
  - [ ] Dado falha de inicialização do IEDriver, Então a mensagem de `DriverInitializationError` inclui o checklist de pré-requisitos de §14 (zoom 100%, Modo Protegido, IEDriverServer 32 bits).

#### RF-026 — Esperas explícitas, tolerância a elementos obsoletos e evidências
- **Prioridade:** Must
- **Descrição:** Toda busca DEVE usar `WebDriverWait` com `timeout` explícito (padrão `BrowserOptions.default_timeout_s = 30`); *implicit wait* DEVE ser `0`. `click` e `type_text` DEVEM retentar até 3 vezes em `StaleElementReferenceException`; `click` usa clique via JavaScript como alternativa em `ElementClickInterceptedException` quando `js_fallback=True`. Timeouts de busca viram `ElementNotFoundError` com o locator; com `screenshot_on_error=True` e `screenshot_dir` definido, um screenshot é salvo e seu caminho incluído na mensagem.
- **Critérios de aceitação:**
  - [ ] Dado driver simulado cujo `find_element` lança `NoSuchElementException` sempre, Quando `find(("id","x"), timeout=0.5)` é chamado, Então lança `ElementNotFoundError` contendo `('id', 'x')` e `0.5`.
  - [ ] Dado `screenshot_dir` definido, Então o arquivo `<screenshot_dir>/<AAAAMMDD-HHMMSS>_erro.png` existe após a falha.
  - [ ] Dado elemento que lança `StaleElementReferenceException` 2 vezes e depois aceita o clique, Então `click` conclui sem exceção.
  - [ ] Dado `type_text(..., sensitive=True)`, Então o log registra o texto como `****`.

#### RF-027 — Downloads
- **Prioridade:** Must
- **Descrição:** Para Chrome/Edge, `download_dir` DEVE configurar `download.default_directory`, `download.prompt_for_download=False`, `download.directory_upgrade=True`, `safebrowsing.enabled=True` e `plugins.always_open_pdf_externally=True`. `Browser.wait_download(pattern, timeout)` DEVE aguardar um novo arquivo que case com o padrão, ignorando `*.crdownload`, `*.tmp` e `*.partial`, até seu tamanho ficar estável por 1 s. Em `EDGE_IE`, `wait_download` funciona só se o download for concluído por outro meio (ex.: `DesktopBot`), conforme limitação documentada.
- **Critérios de aceitação:**
  - [ ] Dado `BrowserOptions` sem `download_dir`, Quando `wait_download` é chamado, Então lança `ConfigError`.
  - [ ] Dado um arquivo `relatorio.pdf.crdownload` renomeado para `relatorio.pdf` após 1 s, Quando `wait_download("*.pdf", timeout=10)` é chamado, Então retorna o `Path` de `relatorio.pdf`.
  - [ ] Dado nenhum arquivo em `timeout`, Então lança `DownloadTimeoutError`.

#### RF-028 — Resolução de drivers
- **Prioridade:** Must
- **Descrição:** O caminho do driver DEVE ser resolvido nesta ordem: `BrowserOptions.driver_path` → `RPA3003_DRIVERS_DIR/<executável>` (`chromedriver.exe`, `msedgedriver.exe`, `IEDriverServer.exe`) → Selenium Manager (ao omitir `executable_path` do `Service`). O caminho escolhido é registrado em `DEBUG`.
- **Critérios de aceitação:**
  - [ ] Dado `driver_path` inexistente, Então lança `DriverInitializationError` antes de iniciar o serviço.
  - [ ] Dado `RPA3003_DRIVERS_DIR` com `chromedriver.exe`, Então `resolve_driver_path("chromedriver.exe", None)` retorna esse caminho.
  - [ ] Dado nenhuma das duas opções, Então retorna `None` (Selenium Manager).

#### RF-029 — Extensibilidade de navegadores
- **Prioridade:** Must
- **Descrição:** `DriverFactory.register(name, builder, override=False)` DEVE permitir registrar novos `DriverBuilder` sem alterar o framework; registrar nome existente sem `override=True` lança `ConfigError`.
- **Critérios de aceitação:**
  - [ ] Dado um builder falso registrado como `"fake"`, Quando `Browser("fake").start()` é chamado, Então o `WebDriver` retornado pelo builder é usado.
  - [ ] `DriverFactory.available()` retorna `["chrome", "edge", "edge_ie", "fake"]` (ordenado).

#### RF-030 — Encerramento seguro do navegador
- **Prioridade:** Must
- **Descrição:** `Browser.quit()` DEVE ser idempotente, chamar `driver.quit()` capturando exceções e, se o processo do serviço do driver (`driver.service.process.pid`) continuar vivo após 5 s, encerrar a árvore desse PID via `psutil` (nunca por nome de processo).
- **Critérios de aceitação:**
  - [ ] Dado `driver.quit()` que lança `WebDriverException`, Quando `browser.quit()` é chamado, Então nenhuma exceção é propagada e o PID do serviço é encerrado (simulado com `psutil` mockado).
  - [ ] Dado `quit()` chamado duas vezes, Então a segunda chamada não faz nada.

### 5.6 Automação desktop

#### RF-031 — Reconhecimento de imagem na tela
- **Prioridade:** Must
- **Descrição:** `DesktopBot` DEVE localizar imagens na tela (`pyautogui.locateOnScreen` com OpenCV, `confidence` padrão `0.9`, `grayscale`, `region`) com espera por *polling* (0,25 s) até o `timeout`; caminhos relativos são resolvidos a partir de `images_dir`.
- **Critérios de aceitação:**
  - [ ] Dado `locateOnScreen` simulado retornando `Box(10, 20, 30, 40)`, Quando `find_image("btn.png")` é chamado, Então retorna `Match(left=10, top=20, width=30, height=40)` e `match.center == (25, 40)`.
  - [ ] Dado `locateOnScreen` lançando `ImageNotFoundException` (ou retornando `None`) até o timeout, Então `wait_image` lança `ImageNotFoundError` com caminho, `confidence` e `timeout`, e `find_image` retorna `None`.
  - [ ] Dado imagem inexistente no disco, Então lança `FileOperationError` antes de buscar.

#### RF-032 — Teclado e mouse
- **Prioridade:** Must
- **Descrição:** `DesktopBot` DEVE expor clique (simples, duplo, direito, por coordenada ou imagem com deslocamento), movimento, arraste, rolagem, digitação, teclas e atalhos. `type_text` DEVE usar a área de transferência (`pyperclip` + `ctrl+v`) quando o texto contiver caracteres fora de ASCII ou `use_clipboard=True`, restaurando o conteúdo anterior da área de transferência.
- **Critérios de aceitação:**
  - [ ] Dado `type_text("Conciliação")`, Então `pyperclip.copy` foi chamado com `"Conciliação"`, `pyautogui.hotkey("ctrl","v")` foi chamado e o conteúdo original foi restaurado.
  - [ ] Dado `type_text("abc")`, Então `pyautogui.write("abc", interval=0.02)` foi chamado.
  - [ ] Dado `pyautogui.FAILSAFE` padrão, Então permanece `True` salvo `DesktopBot(failsafe=False)`.

#### RF-033 — Janelas e aplicações
- **Prioridade:** Must
- **Descrição:** `DesktopBot` DEVE iniciar aplicações, conectar a janelas por expressão regular de título (`pywinauto`, backend `uia` por padrão), aguardar, ativar, fechar janelas e encerrar processos por PID.
- **Critérios de aceitação:**
  - [ ] Dado nenhuma janela com o título até o `timeout`, Então `wait_window` lança `WindowNotFoundError` com o regex e o timeout.
  - [ ] Dado `start_application(path, title_re=...)`, Então retorna a `WindowSpecification` já visível (teste `gui`).

### 5.7 Utilitários (Recurso 3)

Cada utilitário DEVE seguir as assinaturas de §8.2, aceitar `str | Path` em parâmetros de caminho, retornar `Path` absolutos e encapsular exceções de terceiros na exceção específica do módulo (preservando a causa com `raise ... from exc`).

#### RF-034 — Filesystem
- **Prioridade:** Must
- **Descrição:** Criar/listar/copiar/mover/remover arquivos e diretórios, escrita atômica, espera de arquivo estável, detecção de bloqueio, hash, nomes seguros para Windows e diretório temporário.
- **Critérios de aceitação:**
  - [ ] Dado `copy_file(a, b)` com `b` existente e `overwrite=False`, Então lança `FileOperationError`.
  - [ ] Dado `safe_filename('rel:2026/11*?.pdf')`, Então retorna `'rel_2026_11__.pdf'`; dado `'CON'`, retorna `'_CON'`.
  - [ ] Dado `delete_dir` sobre árvore com arquivo somente leitura, Então a árvore é removida (handler `onexc` remove o atributo somente leitura).
  - [ ] Dado `atomic_write_text(p, "x")` interrompido antes de `os.replace` (simulado), Então `p` mantém o conteúdo anterior.
  - [ ] Dado `wait_for_file(d, "*.csv", timeout=1)` sem arquivo, Então lança `FileOperationError` contendo `timeout`.

#### RF-035 — TXT
- **Prioridade:** Must
- **Descrição:** Leitura com detecção de BOM e cadeia de encodings alternativos (`utf-8`, `utf-8-sig`, `cp1252`, `latin-1`), leitura por linhas, escrita (atômica por padrão), acréscimo e substituição.
- **Critérios de aceitação:**
  - [ ] Dado arquivo em `cp1252` com `"ação"`, Quando `read_text(p)` é chamado, Então retorna `"ação"`.
  - [ ] Dado `detect_encoding` de arquivo com BOM UTF-8, Então retorna `"utf-8-sig"`.
  - [ ] Dado `replace_in_file(p, "a", "b")` com 3 ocorrências, Então retorna `3`.

#### RF-036 — JSON
- **Prioridade:** Must
- **Descrição:** Ler/gravar JSON com UTF-8, `ensure_ascii=False`, serialização de `datetime`, `date`, `Decimal`, `Path`, `Enum`, `UUID`, `set` e dataclasses; acesso por caminho pontuado; merge profundo; validação por modelo pydantic.
- **Critérios de aceitação:**
  - [ ] Dado `{"d": date(2026,11,24), "v": Decimal("1.10")}`, Quando `dumps` é chamado, Então produz `{"d": "2026-11-24", "v": "1.10"}` (com indentação 2).
  - [ ] Dado `get_by_path({"a":[{"b":1}]}, "a.0.b")`, Então retorna `1`; caminho inexistente retorna `default`.
  - [ ] Dado JSON inválido, Então `read_json` lança `JsonError` contendo linha e coluna.

#### RF-037 — CSV
- **Prioridade:** Must
- **Descrição:** Leitura como lista de dicionários ou linhas, iteração preguiçosa, escrita, acréscimo com cabeçalho automático e detecção de delimitador, com padrões `;` e `utf-8-sig`.
- **Critérios de aceitação:**
  - [ ] Dado `write_csv(p, [{"a":1,"b":"ç"}])` e `read_csv(p)`, Então retorna `[{"a":"1","b":"ç"}]` e o arquivo começa com BOM.
  - [ ] Dado `append_csv` em arquivo inexistente, Então o cabeçalho é escrito uma única vez após duas chamadas.
  - [ ] Dado arquivo com delimitador `,`, Então `detect_delimiter(p)` retorna `","`.

#### RF-038 — Arquivos compactados (TAR/ZIP)
- **Prioridade:** Must
- **Descrição:** Criar/extrair/listar ZIP e TAR (`gz`, `bz2`, `xz` ou sem compressão), adicionar arquivos a ZIP, detectar tipo, extrair ZIP com senha ZipCrypto e proteger contra *path traversal* (zip slip).
- **Critérios de aceitação:**
  - [ ] Dado ZIP com membro `../../evil.txt`, Quando `extract_zip` é chamado, Então lança `UnsafeArchiveError` e nenhum arquivo é gravado fora de `dest_dir`.
  - [ ] Dado TAR com link simbólico absoluto, Quando `extract_tar` é chamado, Então lança `UnsafeArchiveError` (filtro `"data"` do `tarfile`).
  - [ ] Dado diretório com 3 arquivos, Quando `create_zip(dir, z)` e `list_zip(z)` são chamados, Então retorna os 3 nomes relativos com `/` como separador.

#### RF-039 — Datas e dias úteis
- **Prioridade:** Must
- **Descrição:** Data/hora atual com fuso, formatação/parsing com múltiplos formatos brasileiros, dias úteis (com feriados explícitos), feriados brasileiros, aritmética de meses e nomes em português.
- **Critérios de aceitação:**
  - [ ] Dado `add_business_days(date(2026,11,20), 1)` (sexta), Então retorna `date(2026,11,23)`.
  - [ ] Dado `add_business_days(date(2026,12,24), 1, holidays=brazil_holidays(2026))`, Então retorna `date(2026,12,28)`.
  - [ ] Dado `add_months(date(2026,1,31), 1)`, Então retorna `date(2026,2,28)`.
  - [ ] Dado `parse_date("24/11/2026")` e `parse_date("2026-11-24")`, Então ambos retornam `date(2026,11,24)`; `parse_date("31/02/2026")` lança `DateParseError`.
  - [ ] Dado `format_duration(3725.4)`, Então retorna `"01:02:05"`.

#### RF-040 — Criptografia
- **Prioridade:** Must
- **Descrição:** Criptografia simétrica Fernet (texto e arquivo), derivação de chave por senha (PBKDF2-HMAC-SHA256, 600.000 iterações), hash, token aleatório e proteção DPAPI do Windows.
- **Critérios de aceitação:**
  - [ ] Dado `decrypt_text(encrypt_text("abc", k), k)`, Então retorna `"abc"`.
  - [ ] Dado chave errada, Então `decrypt_text` lança `CryptoError("Token inválido ou chave incorreta")`.
  - [ ] Dado `dpapi_unprotect(dpapi_protect(b"x"))` em Windows, Então retorna `b"x"`; em outro sistema, lança `CryptoError`.
  - [ ] Dado `derive_key_from_password("s", salt)` duas vezes com o mesmo salt, Então as chaves são iguais e têm 44 caracteres base64.

#### RF-041 — E-mail
- **Prioridade:** Must
- **Descrição:** **Somente envio** via SMTP (STARTTLS, SSL implícito ou relay sem autenticação), com corpo texto ou HTML, CC, BCC, Reply-To, anexos com limite de tamanho e renderização de corpo por template. O módulo não oferece leitura de e-mails nem integração com Outlook.
- **Critérios de aceitação:**
  - [ ] Dado `SmtpEmailSender(config).send(msg)` com `smtplib.SMTP` mockado, Então `starttls()`, `login()` e `send_message()` são chamados nessa ordem e os destinatários incluem `to + cc + bcc`.
  - [ ] Dado anexos que somam mais que `max_attachments_mb` (padrão 25), Então lança `EmailError` antes de conectar.
  - [ ] Dado `EmailMessage(to=[], subject="x", body="y").validate()`, Então lança `EmailError("Ao menos um destinatário...")`.
  - [ ] Dado `SmtpConfig(host="h", port=465, use_ssl=True, use_starttls=False)` com `smtplib.SMTP_SSL` mockado, Então `starttls()` não é chamado.
  - [ ] Dado `SmtpConfig(host="h", use_ssl=True)` (STARTTLS mantido no padrão `True`), Então lança `ConfigError`.
  - [ ] Dado `SmtpConfig(host="relay", port=25, use_starttls=False)` sem usuário, Então `login()` não é chamado e o envio ocorre.
  - [ ] Dado `build_mime_message` com BCC, Então o cabeçalho `Bcc` não existe na mensagem gerada, mas o endereço é passado em `to_addrs`.
  - [ ] Dado `smtplib.SMTPAuthenticationError`, Então lança `EmailError` cuja mensagem não contém a senha.
  - [ ] O módulo `email_utils` não importa `imaplib`, `poplib`, `win32com` nem `pythoncom` (verificado por análise do código-fonte com `ast`).

#### RF-042 — Imagens
- **Prioridade:** Must (OCR: Could)
- **Descrição:** Abrir, salvar, redimensionar, cortar, rotacionar, converter formato, converter para tons de cinza, comprimir, obter metadados, comparar similaridade, conversão base64 e OCR opcional com Tesseract.
- **Critérios de aceitação:**
  - [ ] Dado imagem 400×200 e `resize(img, width=100)`, Então o resultado é 100×50.
  - [ ] Dado `compare_images(a, a)`, Então retorna `1.0`; para imagens de tamanhos diferentes, a segunda é redimensionada antes de comparar.
  - [ ] Dado `ocr_image` sem Tesseract instalado, Então lança `ImageProcessingError` com instrução de instalação.
  - [ ] Dado `convert_format("a.png", "JPEG")` com imagem RGBA, Então gera `a.jpg` em RGB sem erro.

#### RF-043 — PDF
- **Prioridade:** Must
- **Descrição:** Extrair texto (total ou por página) e tabelas; contar páginas; ler metadados; juntar, dividir, extrair e rotacionar páginas; criptografar/descriptografar (AES-256); marca d'água; criar PDF a partir de texto e de imagens; detectar PDF digitalizado.
- **Critérios de aceitação:**
  - [ ] Dado PDF criado com `create_pdf_from_text(p, "Olá RPA")`, Então `extract_text(p)` contém `"Olá RPA"` e `get_page_count(p) == 1`.
  - [ ] Dado PDF de 5 páginas, Quando `split_pdf(p, d)` é chamado, Então gera 5 arquivos `<stem>_p001.pdf` … `<stem>_p005.pdf`.
  - [ ] Dado `extract_pages(p, [1, 3], out)`, Então `out` tem 2 páginas; página `0` ou maior que o total lança `PdfError`.
  - [ ] Dado `rotate_pages(..., degrees=45)`, Então lança `PdfError` (somente múltiplos de 90).
  - [ ] Dado PDF criptografado sem senha, Então `extract_text` lança `PdfError("PDF protegido por senha")`.

### 5.8 Interface CLI (Recurso 5)

#### RF-044 — `rpa3003 create`
- **Prioridade:** Must
- **Descrição:** Criar projeto a partir de template (`--template`, padrão `example`) em `--projects-dir`, validando nome e inexistência do destino. A criação é transacional: renderiza em diretório temporário irmão e renomeia ao final; em erro, nada permanece.
- **Critérios de aceitação:**
  - [ ] Dado `rpa3003 create demo_proj`, Então retorna `0` e imprime `Projeto 'demo_proj' criado em <caminho absoluto>`.
  - [ ] Dado erro de renderização simulado no 5º arquivo, Então `projects/demo_proj/` não existe após o comando e o retorno é `4`.
  - [ ] Dado `--template inexistente`, Então retorna `4` e lista os templates disponíveis.

#### RF-045 — `rpa3003 run`
- **Prioridade:** Must
- **Descrição:** Validar o projeto (RF-003) e executar `main.py` em subprocesso com `--env`, `--user`, `--log-level`, `--allow-concurrent` e argumentos após `--`, retornando o código de saída do subprocesso.
- **Critérios de aceitação:**
  - [ ] Dado `rpa3003 run demo_proj --env prd`, Então o subprocesso recebe `[sys.executable, "-X", "utf8", "<root>/main.py", "--env", "prd"]` com `cwd=<root>`.
  - [ ] Dado projeto inválido, Então retorna `4` sem iniciar subprocesso e imprime cada problema.
  - [ ] Dado subprocesso que retorna `3`, Então o CLI retorna `3`.

#### RF-046 — `rpa3003 list`
- **Prioridade:** Must
- **Descrição:** Listar projetos (subdiretórios de `projects_dir` com `main.py`) em ordem alfabética, com status `válido`/`inválido`.
- **Critérios de aceitação:**
  - [ ] Dado dois projetos válidos e um diretório sem `main.py`, Então a saída lista apenas os dois projetos e retorna `0`.
  - [ ] Dado `projects_dir` inexistente, Então imprime `Nenhum projeto encontrado em <caminho>` e retorna `0`.

#### RF-047 — `rpa3003 validate`
- **Prioridade:** Must
- **Descrição:** Executar RF-003 e imprimir o resultado. Sem `--env`, valida os dois ambientes; com `--env {dev,prd}`, valida só os steps daquele ambiente.
- **Critérios de aceitação:**
  - [ ] Projeto válido → imprime `Projeto 'x' válido.` e retorna `0`; inválido → imprime cada problema prefixado por `- ` e retorna `4`; inexistente → retorna `4`.
  - [ ] Dado um step chamado no `main.py` que só existe em `dev`, Então `rpa3003 validate x` retorna `4` listando `workflows/prd/<nome>.py: ausente`, e `rpa3003 validate x --env dev` retorna `0`.

#### RF-048 — `rpa3003 templates`
- **Prioridade:** Should
- **Descrição:** Listar templates embutidos com nome e descrição (de `template.json`).
- **Critérios de aceitação:**
  - [ ] Saída contém `example` e sua descrição; retorna `0`.

#### RF-049 — `rpa3003 cred`
- **Prioridade:** Should
- **Descrição:** Subcomandos `set`, `check` e `delete` (RF-021).
- **Critérios de aceitação:** os de RF-021.

#### RF-050 — Versão, ajuda e códigos de saída do CLI
- **Prioridade:** Must
- **Descrição:** `rpa3003 --version` imprime `rpa3003 <versão>`; `rpa3003` sem comando imprime a ajuda e retorna `2`; toda `RPA3003Error` não tratada é convertida em mensagem `Erro: <mensagem>` em `stderr` e no `exit_code` da exceção; exceções inesperadas retornam `1` com traceback registrado.
- **Critérios de aceitação:**
  - [ ] `rpa3003 --version` imprime `rpa3003 1.0.0` e retorna `0`.
  - [ ] `python -m rpa_3003 --version` produz a mesma saída.
  - [ ] Comando inexistente retorna `2`.

### 5.9 Templates (Recurso 6)

#### RF-051 — Template `example` completo
- **Prioridade:** Must
- **Descrição:** `rpa_3003/templates/example/` DEVE conter `template.json` e todos os arquivos de §11, com variáveis `${project_name}`, `${project_title}`, `${created_at}`, `${framework_version}` e `${author}`.
- **Critérios de aceitação:**
  - [ ] Nenhum arquivo gerado contém a sequência `${`.
  - [ ] O `README.md` gerado contém o nome do projeto e os comandos `rpa3003 run <nome> --env dev` e `--env prd`.

#### RF-052 — Motor de scaffold
- **Prioridade:** Must
- **Descrição:** `render_project()` DEVE percorrer recursivamente o template via `importlib.resources`, ignorar `template.json` e `__pycache__`, renderizar `.tpl` com `string.Template.substitute` (variável ausente gera `ConfigError` com o nome da variável), copiar os demais arquivos e criar os diretórios de runtime com `.gitkeep`.
- **Critérios de aceitação:**
  - [ ] Dado template de teste com `${variavel_inexistente}`, Então lança `ConfigError` contendo `variavel_inexistente`.
  - [ ] Dado arquivo binário `logo.png` no template, Então é copiado com hash SHA-256 idêntico.
  - [ ] Arquivos gerados usam UTF-8 sem BOM e fim de linha `\n`.

#### RF-053 — Projeto gerado executável sem alterações
- **Prioridade:** Must
- **Descrição:** Um projeto recém-gerado DEVE executar com sucesso em `dev` e `prd` sem credenciais, rede ou navegador (o uso de navegador vem desativado por `use_browser=False`).
- **Critérios de aceitação:**
  - [ ] Dado `rpa3003 create e2e_proj` seguido de `rpa3003 run e2e_proj` e `rpa3003 run e2e_proj --env prd`, Então ambos retornam `0` e `data/output/` contém dois arquivos `relatorio_<run_id>.json`.

### 5.10 Distribuição

#### RF-054 — Instalação e entry point
- **Prioridade:** Must
- **Descrição:** `pip install -e .` DEVE instalar o pacote `rpa-3003`, suas dependências e o executável `rpa3003` (`rpa_3003.cli:main`), incluindo os arquivos do template como *package data*.
- **Critérios de aceitação:**
  - [ ] Em um venv limpo com Python 3.12, `pip install .` seguido de `rpa3003 templates` lista `example` (prova de que o template está empacotado).
  - [ ] Com Python 3.11, `pip install .` falha com mensagem de `python_requires`.

### 5.11 Promoção de código dev → prd (Recursos 5 e 7)

#### RF-055 — Motor de deploy `dev → prd`
- **Prioridade:** Must
- **Descrição:** `rpa_3003.core.deploy` DEVE atualizar `workflows/prd/` com o conteúdo de `workflows/dev/` de forma **planejada, atômica, auditável e reversível**: (1) gera um plano comparando os arquivos por SHA-256; (2) aplica o plano num diretório de staging; (3) troca `prd` pelo staging com rename; (4) guarda a versão anterior de `prd` em `.deploy_backups/`; (5) valida o projeto e restaura o backup em caso de falha. Escopo da cópia: todos os arquivos de `workflows/dev/` (recursivamente, incluindo módulos auxiliares e subpastas), **exceto** o `__init__.py` da raiz de `workflows/dev/` (o `workflows/prd/__init__.py` é preservado), `__pycache__/`, `*.pyc`, `*.pyo`, `*.tmp`, `*.bak`, `~*`, `Thumbs.db` e `.DS_Store`. Arquivos existentes só em `prd` são **mantidos** por padrão e removidos só com `prune=True`. `global_vars.py`, `main.py`, `logs/` e `data/` nunca são alterados.
- **Critérios de aceitação:**
  - [ ] Dado um projeto recém-criado, Quando `plan_deploy(root)` é chamado, Então `plan.has_changes is False`, porque os steps do template são idênticos byte a byte em `dev` e `prd`.
  - [ ] Dado `dev/gera_relatorio.py` alterado e `dev/helpers.py` novo, Quando o plano é gerado, Então contém `gera_relatorio.py` como `MODIFIED`, `helpers.py` como `ADDED` e os demais steps como `UNCHANGED`.
  - [ ] Dado `prd/legado.py` inexistente em `dev`, Então o plano o classifica como `KEPT` sem `prune` e como `REMOVED` com `prune=True`; após `apply_deploy`, o arquivo continua existindo ou deixa de existir, respectivamente.
  - [ ] Dado `apply_deploy(plan)`, Então todo arquivo de `prd` (exceto `__init__.py` da raiz e arquivos `KEPT`) tem SHA-256 igual ao correspondente em `dev`, e `workflows/prd/__init__.py` mantém o conteúdo anterior.
  - [ ] Dado `backup=True`, Então `.deploy_backups/prd_<AAAAMMDD-HHMMSS>/` contém a versão anterior completa de `workflows/prd/` e o arquivo `deploy.json` com `deployed_at`, `user`, `framework_version` e a lista de alterações.
  - [ ] Dado `backup=False`, Então nenhum backup permanece após o sucesso.
  - [ ] Dado 12 backups existentes, Quando um novo deploy conclui, Então restam os 10 mais recentes.
  - [ ] Dado `dev` com erro de sintaxe em um step, Quando `plan_deploy` é chamado, Então lança `InvalidProjectStructureError` e `prd` não é alterado.
  - [ ] Dado problemas de estrutura apenas em `workflows/prd/` (por exemplo, step ausente), Então o plano é gerado normalmente (o deploy corrige `prd`), e o step ausente aparece como `ADDED`.
  - [ ] Dado o lock `.rpa3003_prd.lock` ativo (execução em `prd` em andamento), Quando `apply_deploy` é chamado, Então lança `ProjectLockedError` e `prd` não é alterado; durante o deploy, uma execução `run --env prd` iniciada em paralelo encerra com código `5`.
  - [ ] Dado um arquivo de `dev` alterado entre o plano e a aplicação, Então lança `DeployError("workflows/dev foi alterado após o planejamento...")` e `prd` não é alterado.
  - [ ] Dado falha simulada (`PermissionError` persistente) no rename do staging para `prd`, Então o backup é restaurado como `prd`, o staging é removido e é lançado `DeployError`; o conteúdo de `prd` é idêntico ao anterior ao deploy.
  - [ ] O log do projeto contém `Deploy iniciado | projeto=<p> origem=dev destino=prd usuário=<u>`, uma linha `INFO` por arquivo alterado (`Deploy: <ação> <caminho>`) e `Deploy concluído | adicionados=<n> modificados=<n> removidos=<n> mantidos=<n> backup=<caminho ou ->`.

#### RF-056 — Comando `rpa3003 deploy`
- **Prioridade:** Must
- **Descrição:** `rpa3003 deploy <nome_projeto>` DEVE exibir o plano, pedir confirmação e aplicar o RF-055, com as flags `--dry-run`, `--prune`, `--no-backup`, `--yes`, `--user` e `--projects-dir` (comportamento exato em §9.2).
- **Critérios de aceitação:**
  - [ ] Dado projeto sem diferenças, Então imprime `Nenhuma alteração para implantar: workflows/prd já está igual a workflows/dev.` e retorna `0`.
  - [ ] Dado `--dry-run`, Então imprime o plano e `Simulação (--dry-run): nenhuma alteração aplicada.`, retorna `0` e nenhum arquivo é alterado nem o backup é criado.
  - [ ] Dado confirmação respondida com `n`, Então imprime `Deploy cancelado.`, retorna `0` e `prd` não é alterado.
  - [ ] Dado `stdin` não interativo sem `--yes`, Então imprime `Erro: confirmação necessária; use --yes em execuções não interativas` e retorna `2`.
  - [ ] Dado `--yes` com alterações, Então aplica sem perguntar, imprime `Deploy concluído: <resumo>. Backup: <caminho>` e retorna `0`.
  - [ ] Dado projeto inexistente ou `dev` inválido, Então retorna `4`; dado lock de `prd` ativo, retorna `5`; dado `DeployError`, retorna `1`.
  - [ ] Dado o E2E: `create` → alteração em `workflows/dev/gera_relatorio.py` → `deploy --yes` → `run --env prd`, Então o log da execução em `prd` reflete a alteração feita em `dev`.
  - [ ] Dado o E2E: `create` → novo `workflows/dev/novo_step.py` chamado no `main.py` → `run --env prd` retorna `4` sem executar nenhum step → `deploy --yes` → `run --env prd` retorna `0` e o log contém `Iniciando step 'novo_step'`.

### 5.12 Testes de projeto (Recursos 1, 5 e 6)

#### RF-057 — Helpers de teste para projetos (`rpa_3003.testing`)
- **Prioridade:** Must
- **Descrição:** O módulo `rpa_3003/testing.py` DEVE oferecer funções (sem depender de `pytest`) para testar funções, módulos e steps de um projeto **sem tocar em pastas, credenciais ou sistemas reais**: preparar imports do projeto, resolver o ambiente sob teste, construir um `ExecutionContext` isolado (logs e `data/` em diretório temporário), importar steps de um ambiente, executar o workflow completo em modo de teste, usar credenciais em memória, ler os logs do teste e restaurar o estado global do framework (§8.1.11).
- **Critérios de aceitação:**
  - [ ] Dado `build_test_context(root, runtime_dir=tmp)`, Então `context.paths.logs`, `data`, `input`, `output` e `temp` estão dentro de `tmp`, enquanto `context.paths.root`, `workflows`, `main_py` e `global_vars_py` apontam para o projeto real.
  - [ ] Dado o step `gera_relatorio` do template rodado com esse contexto, Então nenhum arquivo é criado ou alterado em `<projeto>/logs/` nem em `<projeto>/data/`.
  - [ ] Dado `read_test_logs(context)`, Então retorna as linhas gravadas no teste, todas conformes à regex de §10.2 e com o usuário `[teste]`.
  - [ ] Dado `load_step(root, Environment.PRD, "gera_relatorio")`, Então retorna o módulo `workflows.prd.gera_relatorio` (o próprio módulo, cujo `run` o teste chama diretamente); dado o nome de um módulo inexistente, Então lança `StepLoadError`.
  - [ ] Dado `RPA3003_ENV=prd`, Então `env_from_environment()` retorna `Environment.PRD`; sem a variável retorna `Environment.DEV`; com valor inválido lança `ConfigError`.
  - [ ] Dado `with use_memory_credentials({"t": ("u", "s")}):`, Então `get_credential("t")` retorna `u`/`s` dentro do bloco, e após o bloco a resolução automática de provider é restaurada.
  - [ ] Dado `run_test_workflow(root, orchestrate, runtime_dir=tmp)` sobre um projeto recém-criado, com `orchestrate` importado do `main.py` do projeto, Então retorna `WorkflowResult` com `status == RunStatus.SUCCESS` e nenhum arquivo `.rpa3003_*.lock` é criado.
  - [ ] Após `import rpa_3003.testing`, `"pytest"` não está em `sys.modules` (quando ainda não importado pelo chamador).

#### RF-058 — Pasta `tests/` no template de projeto
- **Prioridade:** Must
- **Descrição:** O template `example` DEVE gerar `tests/` na raiz do projeto com `pytest.ini` próprio, `conftest.py` (fixtures `project_root`, `project_env`, `context`, `step`, `credentials` e isolamento automático), testes de exemplo (`test_global_vars.py`, `test_steps.py`) e `fixtures/` para arquivos de entrada de teste (§11.3). Os mesmos testes rodam contra os steps de `dev` ou de `prd`, conforme o ambiente selecionado. A pasta é **opcional** para `validate` (projetos sem `tests/` continuam válidos) e **não é alterada** por `deploy`.
- **Critérios de aceitação:**
  - [ ] Dado `rpa3003 create demo_proj`, Então existem `tests/pytest.ini`, `tests/conftest.py`, `tests/test_global_vars.py`, `tests/test_steps.py` e `tests/fixtures/.gitkeep`.
  - [ ] Dado o projeto recém-criado, Quando `rpa3003 test demo_proj` e `rpa3003 test demo_proj --env prd` são executados, Então ambos coletam 8 testes, todos passam, e o código de saída é `0`.
  - [ ] Dado `python -m pytest tests` executado na raiz do projeto, Então o pytest usa `tests/pytest.ini` como arquivo de configuração (e não o `pyproject.toml` do framework), sem opções de cobertura do framework.
  - [ ] Dado um teste marcado com `@pytest.mark.integration`, Então ele não executa por padrão e executa com `rpa3003 test demo_proj -- -m integration`.
  - [ ] Dado um projeto sem a pasta `tests/`, Então `rpa3003 validate` continua retornando `0`.
  - [ ] Dado `rpa3003 deploy demo_proj --yes` com alterações em `dev`, Então nenhum arquivo de `tests/` é alterado.

#### RF-059 — Comando `rpa3003 test`
- **Prioridade:** Should
- **Descrição:** `rpa3003 test <nome_projeto> [--env {dev,prd}] [--projects-dir DIR] [-- <argumentos do pytest>]` DEVE executar os testes do projeto em subprocesso, com o ambiente sob teste em `RPA3003_ENV`, repassando ao pytest os argumentos após `--` (por exemplo, `-k`, `-m` ou o caminho de um arquivo de teste específico) e devolvendo o código de saída do pytest (§9.2).
- **Critérios de aceitação:**
  - [ ] Dado `rpa3003 test demo_proj --env prd -- -k relatorio`, Então o subprocesso recebe `[sys.executable, "-X", "utf8", "-m", "pytest", "<root>/tests", "-k", "relatorio"]`, com `cwd=<root>` e `RPA3003_ENV=prd` no ambiente.
  - [ ] Dado `rpa3003 test demo_proj -- tests/test_steps.py::test_gera_relatorio_returns_report`, Então apenas esse teste é executado.
  - [ ] Dado projeto sem `tests/`, Então imprime `Projeto 'demo_proj' não possui a pasta tests/` e retorna `4`.
  - [ ] Dado `pytest` não instalado (`importlib.util.find_spec("pytest") is None`), Então imprime `Erro: pytest não instalado. Instale com: pip install "rpa-3003[test]"` e retorna `4`.
  - [ ] Dado pytest retornando `1` (falhas), Então o CLI retorna `1`.

### 5.13 Matriz de rastreabilidade (Recursos → Requisitos)

| Recurso da especificação | Requisitos |
|---|---|
| 1. Estrutura de projetos organizada | RF-001, RF-002, RF-003, RF-004, RF-058 |
| 2. Suporte multi-browser | RF-022 a RF-030 |
| 3. Utilitários prontos | RF-034 a RF-043 |
| 4. Logging centralizado | RF-012 a RF-017 |
| 5. Interface CLI | RF-044 a RF-050, RF-056, RF-059 |
| 6. Templates prontos | RF-051, RF-052, RF-053, RF-058 |
| 7. Separação de ambientes | RF-005 a RF-011, RF-055, RF-056 |
| 8. Credenciais do Windows | RF-018 a RF-021 |
| Bots desktop (arquitetura) | RF-031, RF-032, RF-033 |
| Testes de projeto | RF-057, RF-058, RF-059 |
| Empacotamento | RF-054 |

---

## 6. Requisitos Não-Funcionais

#### RNF-001 — Python 3.12+
- **Descrição:** O código DEVE usar recursos do Python 3.12+ (`type` aliases com `TypeAlias`/PEP 695 quando aplicável, `match`, `StrEnum`, `Self`, `pathlib`, `dataclasses(slots=True)`, `shutil.rmtree(onexc=...)`, `tarfile` com filtros). `setup.py` declara `python_requires=">=3.12"`; `rpa_3003/__init__.py` verifica `sys.version_info >= (3, 12)` e lança `RuntimeError("rpa_3003 requer Python 3.12 ou superior")` caso contrário.
- **Critérios:** [ ] import em Python 3.11 lança `RuntimeError`; [ ] CI executa em 3.12 e 3.13.

#### RNF-002 — Compatibilidade Windows
- **Descrição:** Suporte a Windows 10 22H2, Windows 11 23H2+ e Windows Server 2019/2022, x64. Caminhos via `pathlib`; nenhum caminho com `/` fixo para APIs do sistema; nomes de arquivo gerados pelo framework passam por `safe_filename`. Dependências exclusivas de Windows (`pywin32`, `pywinauto`) usam marcador `sys_platform == "win32"` e são importadas de forma tardia (dentro das funções/classes que as usam).
- **Critérios:** [ ] `import rpa_3003, rpa_3003.utils.json_utils` funciona em Linux (CI de unidade) sem `pywin32`; [ ] suíte completa passa em Windows Server 2022.

#### RNF-003 — Performance
- **Descrição:** `import rpa_3003` ≤ 1 s (imports pesados — selenium, cv2, pyautogui, pdfplumber, reportlab — somente sob demanda via `__getattr__` preguiçoso nos `__init__.py`); `rpa3003 create` ≤ 5 s; sobrecarga por chamada de log ≤ 1 ms com `enqueue=True`; inicialização do runner (antes do primeiro step) ≤ 2 s.
- **Critérios:** [ ] teste de performance mede os quatro tempos e falha se excedidos.

#### RNF-004 — Confiabilidade
- **Descrição:** o `on_error.py` do projeto (quando existe) sempre executa após uma falha; o logger é esvaziado (`logger.complete()`) antes do término do processo; o lock é sempre liberado; navegadores iniciados são encerrados; escritas de arquivo do framework são atômicas (arquivo temporário + `os.replace` com até 3 retentativas de 200 ms para `PermissionError`).
- **Critérios:** [ ] testes de RF-007, RF-011, RF-030 e RF-034.

#### RNF-005 — Segurança
- **Descrição:** Nenhuma senha em código, log, exceção ou argumento de linha de comando; credenciais apenas via Gerenciador de Credenciais (ou provider de teste); `Credential.__repr__` mascarado; mascaramento de segredos no logger; extração de arquivos compactados protegida contra *path traversal*; uso de `secrets` para tokens; TLS obrigatório por padrão no SMTP; `accept_insecure_certs=False` por padrão.
- **Critérios:** [ ] OBJ-05; [ ] ruff com regras `S` (bandit) sem violações não justificadas.

#### RNF-006 — Qualidade de código
- **Descrição:** 100% das funções/métodos públicos com type hints; `mypy --strict` sem erros em `rpa_3003/`; `ruff check` e `ruff format --check` sem erros (linha 100); docstrings no estilo Google em português para todo símbolo público.
- **Critérios:** [ ] gates da Sprint 6.

#### RNF-007 — Encoding e internacionalização
- **Descrição:** UTF-8 em todas as escritas; console reconfigurado com `sys.stdout.reconfigure(encoding="utf-8", errors="replace")` e o mesmo para `sys.stderr` em Windows; subprocessos iniciados com `-X utf8`; mensagens em pt-BR com acentuação correta.
- **Critérios:** [ ] log com `"ação"` lido de volta com UTF-8 é idêntico.

#### RNF-008 — Caminhos longos
- **Descrição:** Funções de filesystem DEVEM funcionar com caminhos > 260 caracteres quando `LongPathsEnabled=1` no registro; com o recurso desativado, a falha DEVE gerar `FileOperationError` com a instrução de habilitar `HKLM\SYSTEM\CurrentControlSet\Control\FileSystem\LongPathsEnabled`.
- **Critérios:** [ ] teste `windows` com caminho de 300 caracteres.

#### RNF-009 — Observabilidade
- **Descrição:** Cada execução registra cabeçalho (`projeto`, `env`, `run_id`, `usuário`, `host`, `pid`, `python`, `rpa_3003`) e rodapé (`status`, `duração`, `código de saída`, `step com falha`).
- **Critérios:** [ ] teste E2E verifica as linhas de cabeçalho e rodapé.

#### RNF-010 — Testabilidade
- **Descrição:** Dependências externas injetáveis (`DriverFactory`, `CredentialProvider`, conexão SMTP criada em método privado `_connect()` de `SmtpEmailSender`, funções de `pyautogui` encapsuladas em métodos privados simuláveis); `LoggerFactory.reset()` e `reset_settings_cache()` para isolamento entre testes.
- **Critérios:** [ ] testes de unidade não acessam rede, tela nem navegador real.

#### RNF-011 — Extensibilidade
- **Descrição:** Novos navegadores via `DriverFactory.register`; novos provedores de credencial via Protocol `CredentialProvider`; novos templates adicionando diretórios em `rpa_3003/templates/<nome>/` com `template.json`; novos utilitários como módulos `*_utils.py` seguindo §7.5.
- **Critérios:** [ ] testes de RF-029 e de template adicional de teste.

#### RNF-012 — Licenças e dependências
- **Descrição:** Somente dependências gratuitas e de código aberto, compatíveis com Windows: `loguru` (MIT), `selenium` (Apache-2.0), `pydantic`/`pydantic-settings` (MIT), `pywin32` (PSF), `pywinauto` (BSD-3), `pyautogui` (BSD-3), `opencv-python` (Apache-2.0), `pyperclip` (BSD-3), `Pillow` (HPND), `pypdf` (BSD-3), `pdfplumber` (MIT), `reportlab` (BSD), `cryptography` (Apache-2.0/BSD), `holidays` (MIT), `tzdata` (Apache-2.0), `psutil` (BSD-3); opcional `pytesseract` (Apache-2.0).
- **Critérios:** [ ] `requirements.txt` contém exatamente esta lista com as versões de §8.6.

#### RNF-013 — Documentação
- **Descrição:** `README.md` com: requisitos, instalação, quickstart (`create`/`run`), referência do CLI, convenções de projeto, credenciais, logging, IE mode (checklist) e como estender.
- **Critérios:** [ ] todas as seções listadas em §8.6.4 presentes.

#### RNF-014 — Operação em rede corporativa
- **Descrição:** O framework DEVE funcionar sem acesso à internet desde que os drivers estejam em `RPA3003_DRIVERS_DIR`; nenhuma funcionalidade do core depende de rede.
- **Critérios:** [ ] teste com `SE_OFFLINE=true` e `RPA3003_DRIVERS_DIR` definido inicia o Chrome (teste `integration`).

---

## 7. Arquitetura e Decisões Técnicas

### 7.1 Estrutura de pastas completa

#### 7.1.1 Repositório do framework

Itens marcados com `(+)` são arquivos complementares à estrutura obrigatória, justificados em §7.2. Nenhum item obrigatório foi renomeado, omitido ou reorganizado.

```text
rpa-framework/
├── rpa_3003/                         # Pacote principal
│   ├── __init__.py                   # __version__, verificação de Python, exports preguiçosos
│   ├── __main__.py               (+) # Permite `python -m rpa_3003`
│   ├── cli.py                        # Interface de linha de comando (argparse)
│   ├── testing.py                (+) # Helpers de teste para projetos (rpa3003 test)
│   ├── core/
│   │   ├── __init__.py               # Re-exports do core
│   │   ├── logger.py                 # Sistema de logging centralizado (loguru)
│   │   ├── config.py                 # Configurações, ambientes, caminhos e validação de projeto
│   │   ├── exceptions.py             # Hierarquia de exceções customizadas
│   │   ├── credentials.py        (+) # Providers de credenciais (Windows Credential Manager)
│   │   ├── workflow.py           (+) # ExecutionContext, WorkflowRunner, lock, retry, run_project
│   │   └── deploy.py             (+) # Promoção de workflows dev → prd (rpa3003 deploy)
│   ├── utils/
│   │   ├── __init__.py               # Exports preguiçosos dos módulos utilitários
│   │   ├── filesystem_utils.py       # Manipulação de arquivos e diretórios
│   │   ├── txt_utils.py          (+) # Manipulação de arquivos TXT
│   │   ├── json_utils.py             # Manipulação de JSON
│   │   ├── archive_utils.py          # TAR e ZIP
│   │   ├── calendar_utils.py         # Datas, dias úteis e feriados
│   │   ├── crypt_utils.py            # Criptografia (Fernet, PBKDF2, DPAPI, hash)
│   │   ├── email_utils.py            # Envio de e-mails via SMTP
│   │   ├── images_utils.py           # Imagens (Pillow) e OCR opcional
│   │   ├── pdf_utils.py              # Leitura, criação e edição de PDFs
│   │   └── csv_utils.py              # CSV
│   ├── bots/
│   │   ├── __init__.py               # Exports preguiçosos (Browser, DesktopBot)
│   │   ├── browser_selenium.py       # Automação web via Selenium
│   │   └── desktop_bot.py            # Automação GUI: visão computacional, teclado e mouse
│   └── templates/
│       ├── __init__.py               # Re-exports do scaffold
│       ├── scaffold.py           (+) # Motor de renderização de templates
│       └── example/                  # Template de projeto (conteúdo em §11)
│           ├── template.json     (+)
│           ├── README.md.tpl     (+)
│           ├── main.py.tpl
│           ├── global_vars.py.tpl
│           ├── tests/            (+)
│           │   ├── pytest.ini.tpl
│           │   ├── conftest.py.tpl
│           │   ├── test_global_vars.py.tpl
│           │   └── test_steps.py.tpl
│           └── workflows/
│               ├── __init__.py.tpl
│               ├── dev/
│               │   ├── __init__.py.tpl
│               │   ├── prepara_ambiente.py.tpl
│               │   ├── gera_relatorio.py.tpl
│               │   ├── finaliza_processo.py.tpl
│               │   └── on_error.py.tpl
│               └── prd/
│                   ├── __init__.py.tpl
│                   ├── prepara_ambiente.py.tpl
│                   ├── gera_relatorio.py.tpl
│                   ├── finaliza_processo.py.tpl
│                   └── on_error.py.tpl
├── projects/                         # Projetos RPA (contém apenas .gitkeep no repositório)
│   └── .gitkeep
├── tests/                            # Testes (estrutura em §12.3)
├── requirements.txt
├── requirements-dev.txt          (+)
├── pyproject.toml                (+) # Somente build-system e configuração de ferramentas
├── .gitignore                    (+)
├── setup.py
└── README.md
```

#### 7.1.2 Projeto RPA gerado

```text
projects/
└── meu_projeto/
    ├── workflows/
    │   ├── __init__.py
    │   ├── dev/                      # Um módulo por step, nomes livres (P-28)
    │   │   ├── __init__.py
    │   │   ├── prepara_ambiente.py   # Exemplo do template: step chamado pelo main.py
    │   │   ├── gera_relatorio.py
    │   │   ├── finaliza_processo.py
    │   │   └── on_error.py           # Opcional: tratador de erro (P-38)
    │   └── prd/                      # Cópia promovida por rpa3003 deploy
    │       ├── __init__.py
    │       ├── prepara_ambiente.py
    │       ├── gera_relatorio.py
    │       ├── finaliza_processo.py
    │       └── on_error.py
    ├── logs/                         # meu_projeto_YYYY-MM-DD.log, screenshots/
    │   └── .gitkeep
    ├── data/
    │   ├── input/.gitkeep        (+) # Arquivos de entrada
    │   ├── output/.gitkeep       (+) # Arquivos produzidos
    │   └── temp/.gitkeep         (+) # Temporários (limpos pelos steps do template)
    ├── tests/                    (+) # Testes do projeto (pytest)
    │   ├── pytest.ini                # Configuração própria (isola do pyproject do framework)
    │   ├── conftest.py               # Fixtures: project_env, context, step, credentials
    │   ├── test_global_vars.py
    │   ├── test_steps.py
    │   └── fixtures/.gitkeep         # Arquivos de entrada usados pelos testes
    ├── .deploy_backups/          (+) # Criado pelo deploy: prd_<AAAAMMDD-HHMMSS>/ (10 mais recentes)
    ├── README.md                 (+) # Documentação do projeto
    ├── main.py                       # orchestrate(context, steps): ordem dos steps e repasse de dados
    └── global_vars.py                # Variáveis globais e credenciais via credenciais do Windows
```

Durante a execução, também podem existir `.rpa3003_dev.lock` / `.rpa3003_prd.lock` na raiz do projeto (removidos ao término) e `logs/screenshots/`. Durante um deploy existe temporariamente `workflows/.prd_staging_<token>/` (sempre removido ao final). `validate_project_structure` ignora `.deploy_backups/` e diretórios de staging.

### 7.2 Arquivos complementares e justificativas

| Arquivo | Justificativa técnica |
|---|---|
| `rpa_3003/__main__.py` | Habilita `python -m rpa_3003`, útil quando o diretório `Scripts` do venv não está no `PATH` (comum em servidores). |
| `core/credentials.py` | Princípio da Responsabilidade Única: separa o acesso ao Credential Manager (dependente de `pywin32`) da configuração; viabiliza o Strategy `CredentialProvider` e os testes sem Windows. |
| `core/workflow.py` | O motor de execução (argumentos, logging, lock, falha rápida no carregamento dos steps, registro de cada step, `on_error` e códigos de saída) precisa ser código do framework, e não do template, para que todos os projetos tenham o mesmo ciclo de vida, códigos de saída e logs; o `main.py` do projeto contém apenas a ordem dos steps (`orchestrate`). |
| `rpa_3003/testing.py` | Concentra a lógica de isolamento de testes (contexto com pastas temporárias, credenciais em memória, limpeza de estado global), evitando duplicá-la no `conftest.py` de cada projeto; fica fora de `core` por ser ferramenta de teste e não de runtime. |
| `tests/` do projeto (`pytest.ini`, `conftest.py`, testes de exemplo, `fixtures/`) | Permite testes específicos de funções e módulos de cada projeto; o `pytest.ini` próprio impede que o pytest herde a configuração de cobertura do framework (ADR-14). |
| `core/deploy.py` | A promoção `dev → prd` precisa de lock compartilhado com o `run_project`, troca atômica e rollback; isolar essa lógica no core a torna reutilizável e testável sem `argparse`. |
| `utils/txt_utils.py` | O Recurso 3 exige utilitário de TXT, que não consta na árvore obrigatória; um módulo dedicado mantém a convenção `<tipo>_utils.py`. |
| `templates/scaffold.py` | Isola a lógica de renderização do CLI (testável sem `argparse`) e permite reuso programático. |
| `templates/example/template.json` | Metadados do template (descrição, diretórios de runtime) consumidos por `rpa3003 templates` e pelo scaffold. |
| Arquivos `.tpl` | Evitam que os arquivos do template sejam importados, analisados por linters ou empacotados como módulos Python com placeholders inválidos. |
| `data/input`, `data/output`, `data/temp` | Convenção de fluxo de dados que permite limpeza segura de temporários sem apagar entradas/saídas. |
| `README.md` do projeto | Documentação mínima para a operação (como executar, credenciais necessárias). |
| `pyproject.toml` | Declara `build-system` (exigido pelo pip moderno) e configuração de pytest, coverage, mypy e ruff; os metadados do pacote permanecem no `setup.py`. |
| `requirements-dev.txt` | Separa as dependências de desenvolvimento/teste das de runtime. |
| `.gitignore` | Impede versionar `logs/`, `data/`, locks, `__pycache__` e venvs. |

### 7.3 Decisões Arquiteturais

Cada decisão segue o formato **Contexto → Decisão → Trade-offs**.

#### ADR-01 — Camadas e direção de dependências
- **Contexto:** dezenas de projetos dependerão do framework; ciclos de importação e acoplamento dificultariam a evolução.
- **Decisão:** quatro camadas com dependência estritamente descendente: `cli` → `templates`/`bots` → `utils` → `core`. `core` não importa `utils`, `bots`, `templates` nem `cli`. `utils` só importa `core` e outros `utils` (permitido: qualquer `utils` importar `filesystem_utils`; `pdf_utils` importar `images_utils`). `bots` importa `core` e `utils`. Dentro de `core`: `exceptions` ← `config` ← `logger` ← `credentials` ← `workflow` ← `deploy` (cada um só importa os anteriores; `logger` não importa `config`). `rpa_3003/testing.py` importa somente `core`.
- **Trade-offs:** algumas funções pequenas ficam duplicadas (por exemplo, `ensure_dir` simples no logger) para preservar a direção; ganha-se testabilidade e ausência de ciclos.

#### ADR-02 — Logger: Singleton sobre o `loguru.logger` global
- **Contexto:** o requisito exige logger único para framework e projetos, com `user` parametrizável.
- **Decisão:** `LoggerFactory` (Singleton) controla os handlers adicionados ao `loguru.logger`. O usuário padrão é aplicado com `logger.configure(extra={"user": ...})`; `get_logger(user=None)` retorna o `logger` global (que herda o `extra` padrão) e `get_logger(user="x")` retorna `logger.bind(user="x")`. Assim, módulos do framework que obtêm o logger no import (`log = get_logger()`) passam a usar automaticamente o usuário definido depois por `setup_logging(user=...)`.
- **Trade-offs:** o estado global dificulta testes paralelos no mesmo processo; mitigado por `LoggerFactory.reset()` em fixture *autouse*.

#### ADR-03 — Rotação por nome datado e retenção por função segura
- **Contexto:** no Windows, renomear ou excluir arquivo aberto por outro processo gera `PermissionError` (risco central de lock de log).
- **Decisão:** o caminho do sink contém `{time:YYYY-MM-DD}`; na rotação de meia-noite o loguru **abre um novo arquivo** em vez de renomear o atual. A retenção usa uma função própria (`_safe_retention`) que exclui apenas arquivos com mais de 180 dias e captura `PermissionError`/`OSError`. `enqueue=True` serializa as escritas em uma thread dedicada (thread-safe e não bloqueante).
- **Trade-offs:** dois processos do mesmo projeto no mesmo dia compartilham o arquivo em modo *append* (o CRT do Windows abre com compartilhamento de escrita); linhas não se corrompem porque cada escrita é uma linha completa, mas podem intercalar. Mitigado pelo lock de instância única (ADR-07) e pelo `run_id` no cabeçalho.

#### ADR-04 — Workflow: orquestração explícita no `main.py` + steps funcionais de nome livre
- **Contexto:** cada robô tem um processo próprio, com quantidade e nomes de etapas diferentes (por exemplo, `prepara_ambiente → chama_api → insere_dados_sistema → envia_notificacao → finaliza_processo`), e as etapas trocam dados entre si. Um ciclo fixo `setup → execute → wrapup` força tudo para dentro de um único step de execução e esconde o fluxo de dados em chaves de dicionário. Ainda assim, o tratamento de falhas, os logs e os códigos de saída precisam ser iguais em todos os projetos.
- **Decisão:** o `main.py` define `orchestrate(context, steps)`, que chama cada step explicitamente (`steps.<nome>.run(context, ...)`) e repassa os retornos de um para o outro (P-37). O framework cuida de todo o resto: `run_project` faz argumentos, logging e lock; `load_steps` faz a falha rápida, importando os steps descobertos estaticamente no `main.py` antes de qualquer um rodar; `Steps`/`Step` (Proxy) registram início, fim e duração e o step que falhou; `WorkflowRunner` classifica a falha e chama o `on_error.py` (P-38). O contexto é o `ExecutionContext` (Context Object), passado explicitamente como primeiro argumento a cada step.
- **Trade-offs:** como as chamadas são código, a descoberta estática dos steps depende da convenção `steps.<nome>` (o parâmetro precisa se chamar `steps`); um acesso indireto (`getattr(steps, nome)`) ainda funciona em tempo de execução, mas escapa da validação e da falha rápida. O `main.py` é compartilhado por `dev` e `prd`: alterar a ordem ou chamar um step novo vale para `prd` imediatamente, sem `deploy`. A mitigação é a falha rápida com código `4` e o `validate`, que acusa o step ausente em `prd`. Steps funcionais não têm herança para compartilhar código entre `dev` e `prd`; o código comum DEVE ser extraído para módulos auxiliares do projeto (por exemplo, `projects/x/workflows/dev/common.py`, importado por `from . import common` — permitido como arquivo extra do projeto) ou para o próprio framework.

#### ADR-05 — Isolamento de ambientes por diretório e subprocesso
- **Contexto:** execuções acidentais de código de produção são o principal risco operacional.
- **Decisão:** cada ambiente tem sua cópia física dos steps (`workflows/dev`, `workflows/prd`); a seleção é feita por import dinâmico (`importlib.import_module(f"workflows.{env}.{step}")`) com a raiz do projeto inserida em `sys.path[0]`, e o `main.py` recebe os módulos do ambiente selecionado pelo objeto `steps`, sem importar `workflows.dev`/`workflows.prd` diretamente. O CLI executa cada projeto em subprocesso próprio, evitando colisão do pacote `workflows` entre projetos e garantindo estado limpo.
- **Trade-offs:** duplicação de código entre `dev` e `prd` (intencional: `prd` é a versão promovida e congelada, atualizada somente por `rpa3003 deploy`, ADR-13); custo de ~150 ms do subprocesso, irrelevante para RPA.

#### ADR-06 — Navegadores: Facade + Factory com registro + Strategy de builders
- **Contexto:** Chrome, Edge e Edge-IE têm configuração muito diferente, mas os robôs precisam de uma API única.
- **Decisão:** `Browser` é uma **Facade** sobre o `WebDriver`; `DriverFactory` é uma **Factory** com **registro** (dicionário nome → builder); cada `DriverBuilder` é uma **Strategy** de construção de driver. Adicionar navegador = registrar builder.
- **Trade-offs:** a Facade não cobre 100% da API do Selenium; `Browser.driver` expõe o `WebDriver` nativo como válvula de escape.

#### ADR-07 — Instância única por arquivo de lock com PID
- **Contexto:** o Agendador de Tarefas pode disparar execuções sobrepostas; dois robôs no mesmo sistema-alvo causam inconsistências.
- **Decisão:** lock por criação exclusiva (`os.open(path, O_CREAT | O_EXCL | O_WRONLY)`) contendo o PID; lock obsoleto (PID morto) é recuperado.
- **Trade-offs:** reutilização de PID pelo SO pode gerar falso positivo raro; mitigado por gravar também o horário de criação do processo (`psutil.Process(pid).create_time()`) e comparar.

#### ADR-08 — Credenciais: Strategy `CredentialProvider`
- **Contexto:** produção usa Credential Manager; testes/CI não têm Windows nem credenciais reais; Vault pode ser adotado no futuro.
- **Decisão:** Protocol `CredentialProvider` com implementações Windows, Env e Memory; seleção por variável de ambiente; `global_vars.get_credential(alias, env)` traduz alias → target.
- **Trade-offs:** o Credential Manager é **por usuário do Windows**: credenciais precisam ser cadastradas na conta que executa o robô (documentado no UC-03 e em §14).

#### ADR-09 — Configuração: pydantic-settings para o framework e Python puro para o projeto
- **Contexto:** a configuração do framework vem de variáveis de ambiente; a configuração do projeto precisa ser tipada e diferente por ambiente.
- **Decisão:** `FrameworkSettings(BaseSettings)` com prefixo `RPA3003_`, carregado uma vez (`functools.cache`). Projetos usam um `dataclass` `EnvSettings` em `global_vars.py`, verificado pelo mypy.
- **Trade-offs:** alterar configuração de projeto exige editar código (e não um arquivo de dados), o que é intencional: a mudança passa por revisão de código.

#### ADR-10 — Imports preguiçosos
- **Contexto:** `selenium`, `cv2`, `pyautogui`, `pdfplumber` e `reportlab` somam segundos de import; `pyautogui` falha em ambientes sem tela.
- **Decisão:** os `__init__.py` de `utils` e `bots` usam `__getattr__` de módulo (PEP 562) para importar sob demanda; dependências exclusivas de Windows são importadas dentro de funções.
- **Trade-offs:** erros de dependência ausente aparecem no primeiro uso, e não no import; mitigado por mensagens claras (`RPASystemError("Dependência 'pywinauto' não instalada...")`).

#### ADR-11 — CLI com argparse e scaffold com string.Template
- **Contexto:** minimizar dependências e superfície de falha em servidores.
- **Decisão:** `argparse` com subparsers; `string.Template` para renderização.
- **Trade-offs:** sem autocompletar nem lógica condicional em templates (desnecessária para o scaffold atual).

#### ADR-12 — Exceções: separação negócio × sistema
- **Contexto:** a operação precisa saber se a falha é do processo de negócio (dados) ou técnica (sistema fora do ar).
- **Decisão:** `BusinessError` (código 3, sem retentativa) e `RPASystemError` (código 1, retentável); todas derivam de `RPA3003Error`, que carrega `exit_code` e `context`.
- **Trade-offs:** desenvolvedores precisam escolher a exceção correta; o template demonstra o uso.

#### ADR-13 — Deploy `dev → prd` por staging, troca de diretório e backup
- **Contexto:** a promoção manual (copiar arquivos) gera divergências, esquece módulos auxiliares e pode ocorrer com o robô em execução em `prd`.
- **Decisão:** comando `rpa3003 deploy` com plano por hash (idempotente e com `--dry-run`), aplicação em staging e troca por `os.rename` (operação atômica no mesmo volume NTFS), backup automático da versão anterior (10 mais recentes) e rollback automático. O deploy usa o **mesmo lock** de `prd` do `run_project`, garantindo exclusão mútua entre execução e implantação. Arquivos só de `prd` são preservados por padrão (`--prune` para removê-los) e o `__init__.py` da raiz de cada ambiente não é copiado, preservando a identificação do ambiente.
- **Trade-offs:** o deploy é local ao projeto (não publica em outros servidores nem integra com Git); `global_vars.py` e `main.py` são compartilhados pelos dois ambientes, portanto alterações neles valem para `prd` imediatamente, sem passar pelo deploy (diferenças por ambiente devem ficar em `SETTINGS`/`CREDENTIAL_TARGETS`; um step novo chamado no `main.py` faz `prd` encerrar com código `4` até o deploy, P-37). Os steps do template deixam de citar o ambiente na docstring para que `dev` e `prd` sejam idênticos byte a byte.

#### ADR-14 — Testes por projeto com configuração própria e ambiente selecionável
- **Contexto:** desenvolvedores precisam testar funções, módulos auxiliares e steps de cada projeto. Steps dependem de `ExecutionContext`, credenciais e pastas de dados, e testes ingênuos tocariam dados ou sistemas reais. Além disso, rodar `pytest` dentro de `projects/<nome>` faria o pytest herdar o `pyproject.toml` do framework (cobertura de `rpa_3003`, `--cov-fail-under`).
- **Decisão:** cada projeto tem `tests/` com `pytest.ini` próprio (o pytest encontra esse arquivo antes do `pyproject.toml` do framework quando o caminho `tests` é passado como argumento) e um `conftest.py` baseado em `rpa_3003.testing`. Os testes recebem um contexto com `logs/` e `data/` redirecionados para `tmp_path`, credenciais em memória e marcadores `integration`/`gui` desativados por padrão. O ambiente sob teste vem de `RPA3003_ENV` (definido por `rpa3003 test --env`), de modo que **os mesmos testes** validam `dev` antes do deploy e `prd` depois.
- **Trade-offs:** o `pytest` passa a ser necessário onde os testes rodam (extra `rpa-3003[test]`, não instalado por padrão em servidores de produção); os testes compartilham o namespace de imports do projeto (`global_vars`, `workflows`), então devem ser executados por projeto (garantido por `rpa3003 test`); `tests/` fica fora de `workflows/` e não é afetado pelo deploy.

### 7.4 Padrões de projeto por módulo

| Módulo | Padrões | Justificativa |
|---|---|---|
| `core/logger.py` | Singleton, Facade | Uma única configuração de sinks para todo o processo; API mínima (`setup_logging`, `get_logger`). |
| `core/config.py` | Singleton (cache), Value Object (`ProjectPaths`) | Configuração lida uma vez; caminhos imutáveis e comparáveis. |
| `core/exceptions.py` | Hierarquia de exceções | Tratamento por categoria e mapeamento direto para códigos de saída. |
| `core/credentials.py` | Strategy, Factory Method | Troca de backend sem alterar projetos. |
| `core/workflow.py` | Context Object, Proxy (`Steps`/`Step`), Decorator (`retry`), RAII (`ProjectLock`) | Ordem dos steps explícita no projeto com ciclo de vida (logs, falha, `on_error`, códigos de saída) fixo no framework; estado compartilhado explícito; retentativa declarativa; liberação garantida do lock. |
| `core/deploy.py` | Command/Plan (plano imutável + aplicação), Unit of Work (staging + troca + rollback), Memento (backup) | Dry-run confiável, deploy idempotente e reversível. |
| `rpa_3003/testing.py` | Test Fixture / Object Mother (`build_test_context`), Context Manager (`use_memory_credentials`) | Testes de projeto isolados e repetíveis com poucas linhas. |
| `utils/*` | Módulos de funções puras (Facade sobre stdlib/bibliotecas) | Utilitários sem estado são mais simples de testar e compor que classes. |
| `utils/email_utils.py` | Facade sobre `smtplib`/`email`, Context Manager (`SmtpEmailSender`) | API mínima de envio; conexão reutilizável para vários envios. |
| `bots/browser_selenium.py` | Facade, Factory com registro, Strategy, Context Manager | Ver ADR-06. |
| `bots/desktop_bot.py` | Facade, Context Manager | Unifica pyautogui, OpenCV, pywinauto e pyperclip. |
| `templates/scaffold.py` | Template (renderização), Unit of Work (criação transacional) | Criação atômica de projeto. |
| `cli.py` | Command (um handler por subcomando) | Cada comando isolado e testável. |

### 7.5 Fluxo de execução

#### 7.5.1 Visão geral (CLI → main.py → steps → encerramento)

```mermaid
flowchart TD
    A["rpa3003 run projeto --env prd"] --> B["cli.py: resolve projects_dir e raiz do projeto"]
    B --> C{"validate_project_structure(root, env=prd) OK?"}
    C -- "não" --> C1["imprime problemas e retorna 4"]
    C -- "sim" --> D["subprocess: python -X utf8 main.py --env prd"]
    D --> E["main.py: run_project(PROJECT_ROOT, orchestrate, argv)"]
    E --> F["parse_run_args: env, user, log-level, extra_args"]
    F --> G["setup_logging(logs_dir, user, level, file_prefix=projeto)"]
    G --> H["log de cabeçalho: projeto, env, run_id, user, host, pid, versões"]
    H --> I{"ProjectLock adquirido?"}
    I -- "não" --> I1["WARNING e retorna 5"]
    I -- "sim" --> J["load_steps(context): importa os steps chamados no main.py e o on_error.py"]
    J -- "falha de import ou step ausente" --> J1["ERROR e retorna 4"]
    J -- "ok" --> K["orchestrate(context, steps): steps.a.run(context) → steps.b.run(context, dados) → ..."]
    K -- "sem exceção" --> N["status = SUCCESS"]
    K -- "BusinessError" --> O["status = BUSINESS_ERROR; failed_step = step que falhou"]
    K -- "outra exceção" --> P["status = SYSTEM_ERROR / CONFIG_ERROR / INTERRUPTED"]
    O --> Q["on_error.run(context), se on_error.py existir"]
    P --> Q
    N --> R["log de rodapé: status, duração, exit_code"]
    Q --> R
    R --> S["libera lock; logger.complete()"]
    S --> T["SystemExit(exit_code) propagado ao CLI e ao Agendador"]
```

#### 7.5.2 Sequência detalhada

```mermaid
sequenceDiagram
    participant U as Usuário/Agendador
    participant CLI as cli.py
    participant M as main.py (subprocesso)
    participant W as core.workflow
    participant L as core.logger
    participant S as Steps (workflows/env)
    U->>CLI: rpa3003 run projeto --env prd
    CLI->>CLI: validate_project_structure(root, env=prd)
    CLI->>M: subprocess.run([python, -X, utf8, main.py, --env, prd])
    M->>W: run_project(root, orchestrate, argv)
    W->>L: setup_logging(root/logs, user, level, projeto)
    W->>W: ProjectLock.acquire()
    W->>S: import workflows.prd.<steps de main.py> e workflows.prd.on_error
    W->>M: orchestrate(ctx, steps)
    M->>S: steps.prepara_ambiente.run(ctx)
    M->>S: registros = steps.chama_api.run(ctx)
    M->>S: steps.insere_dados_sistema.run(ctx, registros)
    W->>S: on_error.run(ctx) (somente se uma exceção sair de orchestrate)
    W->>L: logger.complete()
    W-->>M: exit_code
    M-->>CLI: returncode
    CLI-->>U: returncode
```

#### 7.5.3 Estrutura de classes do módulo de navegador

```mermaid
classDiagram
    class Browser {
        +browser_type: str
        +options: BrowserOptions
        +start() Browser
        +open(url)
        +find(locator) WebElement
        +click(locator)
        +type_text(locator, text)
        +quit()
    }
    class DriverFactory {
        +register(name, builder, override)
        +create(browser_type, options) WebDriver
        +available() list
    }
    class DriverBuilder {
        <<Protocol>>
        +build(options) WebDriver
    }
    class ChromeDriverBuilder
    class EdgeDriverBuilder
    class EdgeIEModeDriverBuilder
    Browser --> DriverFactory : usa
    DriverFactory --> DriverBuilder : registro
    DriverBuilder <|.. ChromeDriverBuilder
    DriverBuilder <|.. EdgeDriverBuilder
    DriverBuilder <|.. EdgeIEModeDriverBuilder
```

#### 7.5.4 Fluxo do deploy `dev → prd`

```mermaid
flowchart TD
    A["rpa3003 deploy projeto"] --> B["setup_logging(logs do projeto) para auditoria"]
    B --> C["plan_deploy: valida dev e compara SHA-256 dev × prd"]
    C -- "dev inválido" --> C1["imprime problemas e retorna 4"]
    C -- "sem alterações" --> C2["imprime 'Nenhuma alteração...' e retorna 0"]
    C -- "com alterações" --> D["imprime plano (+ ~ - =)"]
    D --> E{"--dry-run?"}
    E -- "sim" --> E1["retorna 0 sem alterar nada"]
    E -- "não" --> F{"confirmado (--yes ou s)?"}
    F -- "não" --> F1["Deploy cancelado; retorna 0"]
    F -- "sim" --> G{"lock de prd livre?"}
    G -- "não" --> G1["retorna 5"]
    G -- "sim" --> H["staging = cópia de prd + alterações de dev"]
    H --> I["rename prd → .deploy_backups/prd_timestamp"]
    I --> J["rename staging → prd"]
    J --> K{"validate_project_structure OK?"}
    K -- "não" --> L["rollback: restaura backup como prd; retorna 1"]
    K -- "sim" --> M["deploy.json, poda de backups, log 'Deploy concluído'; retorna 0"]
```

### 7.6 Pontos de extensibilidade

| Extensão | Como fazer | Alteração no framework? |
|---|---|---|
| Novo navegador | Implementar `DriverBuilder.build(options) -> WebDriver` e chamar `DriverFactory.register("nome", builder)` | Não (opcionalmente, incorporar o builder em `browser_selenium.py` e registrá-lo no import do módulo) |
| Novo provedor de credenciais (ex.: Vault) | Implementar o Protocol `CredentialProvider`; passar via `get_credential(target, provider=...)` ou `set_default_provider()` | Não; para seleção por `RPA3003_CREDENTIAL_PROVIDER`, adicionar o nome em `_PROVIDERS` de `credentials.py` |
| Novo template | Criar `rpa_3003/templates/<nome>/` com `template.json` e arquivos `.tpl` seguindo §11 | Sim (novo diretório; nenhum código) |
| Novo utilitário | Criar `rpa_3003/utils/<tipo>_utils.py` com funções puras tipadas, exceção derivada de `UtilsError` em `exceptions.py`, entrada em `utils/__init__.py` (`_LAZY_MODULES`) e testes em `tests/unit/utils/test_<tipo>_utils.py` | Sim |
| Novo comando CLI | Adicionar subparser em `build_parser()` e handler `_cmd_<nome>(args) -> int` | Sim |

### 7.7 Convenções de implementação

1. Cada módulo começa com `from __future__ import annotations` e docstring de módulo em português.
2. Cada módulo define `__all__` com exatamente os símbolos públicos listados em §8.
3. Funções que recebem caminho aceitam o alias `StrPath`, definido em `core/config.py` como `StrPath: TypeAlias = str | os.PathLike[str]`, e convertem com `Path(value)`.
4. Exceções de terceiros são encapsuladas: `except OSError as exc: raise FileOperationError(...) from exc`.
5. Todo módulo obtém o logger com `log = get_logger()` no nível de módulo.
6. Constantes com `typing.Final`; enums com `enum.StrEnum`; dataclasses com `slots=True` (e `frozen=True` quando imutáveis).
7. Nenhuma função pública usa `print`, exceto handlers do `cli.py`.
8. Tempos em segundos como `float` com sufixo `_s` no nome do parâmetro quando houver ambiguidade (`delay_s`, `timeout` é sempre segundos).

---

## 8. Especificação Detalhada dos Módulos

Para cada arquivo: **Responsabilidade**, **API pública** (assinaturas tipadas; corpos `...` indicam implementação a cargo do agente segundo as regras descritas nas docstrings e nos requisitos), **Dependências** e **Exemplo de uso**. Comportamentos descritos nas docstrings são normativos.

### 8.1 Pacote raiz e `core`

#### 8.1.1 `rpa_3003/__init__.py`

- **Responsabilidade:** declarar a versão, verificar a versão do Python e reexportar a API mais usada de forma preguiçosa.
- **Dependências:** biblioteca padrão.

```python
"""rpa_3003 — framework RPA padronizado para Windows."""
from __future__ import annotations

import importlib
import sys
from typing import Any, Final

if sys.version_info < (3, 12):  # noqa: UP036
    raise RuntimeError("rpa_3003 requer Python 3.12 ou superior")

__version__: Final[str] = "1.0.0"

_LAZY_EXPORTS: Final[dict[str, str]] = {
    "get_logger": "rpa_3003.core.logger",
    "setup_logging": "rpa_3003.core.logger",
    "Environment": "rpa_3003.core.config",
    "ExecutionContext": "rpa_3003.core.workflow",
    "run_project": "rpa_3003.core.workflow",
    "BusinessError": "rpa_3003.core.exceptions",
    "RPASystemError": "rpa_3003.core.exceptions",
}

__all__ = ["__version__", *_LAZY_EXPORTS]


def __getattr__(name: str) -> Any:
    """Importa sob demanda os símbolos de `_LAZY_EXPORTS` (PEP 562)."""
    if name in _LAZY_EXPORTS:
        return getattr(importlib.import_module(_LAZY_EXPORTS[name]), name)
    raise AttributeError(f"module 'rpa_3003' has no attribute {name!r}")
```

#### 8.1.2 `rpa_3003/__main__.py`

- **Responsabilidade:** permitir `python -m rpa_3003 <comando>`.
- **Dependências:** `rpa_3003.cli`.

```python
from __future__ import annotations

from rpa_3003.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
```

#### 8.1.3 `rpa_3003/cli.py`

- **Responsabilidade:** parser e handlers dos comandos do CLI (comportamento completo em §9).
- **Dependências:** `argparse`, `getpass`, `subprocess`, `sys`, `rpa_3003.core.*` (incluindo `core.deploy`), `rpa_3003.templates.scaffold`.

```python
from __future__ import annotations

import argparse
from collections.abc import Sequence

__all__ = ["build_parser", "main"]


def build_parser() -> argparse.ArgumentParser:
    """Constrói o parser com prog='rpa3003', --version e os subcomandos
    create, run, deploy, test, list, validate, templates e cred (set/check/delete), conforme §9.
    Cada subparser define `handler` via `set_defaults(handler=_cmd_<nome>)`."""
    ...


def main(argv: Sequence[str] | None = None) -> int:
    """Ponto de entrada do console script `rpa3003`.

    Fluxo: parse dos argumentos → sem subcomando: imprime ajuda em stderr e retorna 2 →
    chama `args.handler(args)` → retorna o int do handler.
    `RPA3003Error` não tratada: imprime `Erro: <str(exc)>` em stderr e retorna `exc.exit_code`.
    `KeyboardInterrupt`: imprime `Operação cancelada pelo usuário.` e retorna 130.
    Outras exceções: `get_logger().exception(...)` e retorna 1.
    """
    ...

# Handlers internos (privados, um por comando, todos `(args: argparse.Namespace) -> int`):
# _cmd_create, _cmd_run, _cmd_deploy, _cmd_test, _cmd_list, _cmd_validate, _cmd_templates,
# _cmd_cred_set, _cmd_cred_check, _cmd_cred_delete
```

**Exemplo de uso programático:**

```python
from rpa_3003.cli import main

exit_code: int = main(["create", "conciliacao_bancaria"])
assert exit_code == 0
```

#### 8.1.4 `rpa_3003/core/__init__.py`

- **Responsabilidade:** reexportar a API do core (imports diretos; o core é leve).

```python
from rpa_3003.core.config import Environment, FrameworkSettings, ProjectPaths, get_settings
from rpa_3003.core.credentials import Credential, get_credential
from rpa_3003.core.deploy import DeployPlan, DeployResult, deploy_project, plan_deploy
from rpa_3003.core.exceptions import BusinessError, ConfigError, RPA3003Error, RPASystemError
from rpa_3003.core.logger import get_logger, setup_logging
from rpa_3003.core.workflow import ExecutionContext, RunStatus, retry, run_project

__all__ = [
    "BusinessError", "ConfigError", "Credential", "DeployPlan", "DeployResult", "Environment",
    "ExecutionContext",
    "FrameworkSettings", "ProjectPaths", "RPA3003Error", "RPASystemError", "RunStatus",
    "deploy_project", "get_credential", "get_logger", "get_settings", "plan_deploy", "retry",
    "run_project", "setup_logging",
]
```

#### 8.1.5 `rpa_3003/core/exceptions.py`

- **Responsabilidade:** hierarquia única de exceções, com código de saída e contexto estruturado.
- **Dependências:** biblioteca padrão apenas (nenhum import interno).

Hierarquia (código de saída entre parênteses):

```text
RPA3003Error (1)
├── ConfigError (4)
│   ├── InvalidProjectNameError (4)
│   ├── ProjectNotFoundError (4)
│   ├── ProjectAlreadyExistsError (4)
│   ├── InvalidProjectStructureError (4)
│   ├── TemplateNotFoundError (4)
│   └── StepLoadError (4)
├── CredentialError (4)
│   └── CredentialNotFoundError (4)
├── ProjectLockedError (5)
├── BusinessError (3)
└── RPASystemError (1)
    ├── DeployError (1)
    ├── BrowserError (1)
    │   ├── BrowserNotSupportedError (1)
    │   ├── DriverInitializationError (1)
    │   ├── ElementNotFoundError (1)
    │   ├── BrowserTimeoutError (1)
    │   └── DownloadTimeoutError (1)
    ├── DesktopError (1)
    │   ├── ImageNotFoundError (1)
    │   └── WindowNotFoundError (1)
    └── UtilsError (1)
        ├── FileOperationError (1)
        ├── TextFileError (1)
        ├── JsonError (1)
        ├── CsvError (1)
        ├── ArchiveError (1)
        │   └── UnsafeArchiveError (1)
        ├── DateParseError (1)
        ├── CryptoError (1)
        ├── EmailError (1)
        ├── ImageProcessingError (1)
        └── PdfError (1)
```

```python
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, ClassVar


class RPA3003Error(Exception):
    """Base de todas as exceções do framework.

    Atributos:
        message: mensagem em português, sem dados sensíveis.
        context: dados estruturados adicionais (nunca senhas).
        exit_code: código de saída do processo associado à categoria.
    """

    exit_code: ClassVar[int] = 1

    def __init__(self, message: str, *, context: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message: str = message
        self.context: dict[str, Any] = dict(context or {})

    def __str__(self) -> str:
        """Retorna `message` ou `message (chave=valor_repr, ...)` quando há contexto."""
        if not self.context:
            return self.message
        details = ", ".join(f"{k}={v!r}" for k, v in self.context.items())
        return f"{self.message} ({details})"


class ConfigError(RPA3003Error):
    exit_code: ClassVar[int] = 4


class InvalidProjectStructureError(ConfigError):
    def __init__(self, message: str, problems: Sequence[str]) -> None:
        super().__init__(message, context={"problemas": len(problems)})
        self.problems: list[str] = list(problems)


class BusinessError(RPA3003Error):
    """Violação de regra de negócio (dados inválidos, item não elegível). Nunca retentada."""
    exit_code: ClassVar[int] = 3


class ProjectLockedError(RPA3003Error):
    exit_code: ClassVar[int] = 5


class RPASystemError(RPA3003Error):
    """Falha técnica recuperável (sistema indisponível, timeout). Retentável por `retry`."""
    exit_code: ClassVar[int] = 1

# Demais classes: declaradas conforme a hierarquia acima, cada uma com docstring de uma
# linha e sem atributos extras; subclasses herdam `exit_code` da classe-mãe.
```

**Exemplo de uso:**

```python
from rpa_3003.core.exceptions import BusinessError

def validar_total(total: float, esperado: float) -> None:
    if round(total, 2) != round(esperado, 2):
        raise BusinessError("Total divergente", context={"total": total, "esperado": esperado})
```

#### 8.1.6 `rpa_3003/core/config.py`

- **Responsabilidade:** enum de ambientes, configurações do framework (variáveis de ambiente), caminhos e validação estrutural de projetos.
- **Dependências:** `pydantic`, `pydantic-settings`, `ast`, `keyword`, `re`, `functools`, `rpa_3003.core.exceptions`.

Variáveis de ambiente suportadas (prefixo `RPA3003_`, *case-insensitive*):

| Variável | Campo | Tipo | Padrão |
|---|---|---|---|
| `RPA3003_PROJECTS_DIR` | `projects_dir` | `Path` | `projects` (relativo ao CWD) |
| `RPA3003_ENV` | `env` | `Environment \| None` | `None` (→ `dev`) |
| `RPA3003_LOG_LEVEL` | `log_level` | literal de níveis | `INFO` |
| `RPA3003_CONSOLE_LOG` | `console_log` | `bool` | `True` |
| `RPA3003_STDLIB_LOG_LEVEL` | `stdlib_log_level` | literal de níveis | `WARNING` |
| `RPA3003_DRIVERS_DIR` | `drivers_dir` | `Path \| None` | `None` |
| `RPA3003_CREDENTIAL_PROVIDER` | `credential_provider` | `"windows" \| "env" \| "memory" \| None` | `None` (automático) |
| `RPA3003_TIMEZONE` | `timezone` | `str` | `America/Sao_Paulo` |

```python
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, Literal, TypeAlias

from pydantic_settings import BaseSettings, SettingsConfigDict

StrPath: TypeAlias = str | os.PathLike[str]
LogLevel: TypeAlias = Literal["TRACE", "DEBUG", "INFO", "SUCCESS", "WARNING", "ERROR", "CRITICAL"]

STEP_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]*$")
ON_ERROR_STEP: Final[str] = "on_error"     # único step de nome fixo (P-38), chamado pelo framework
STEPS_PARAMETER: Final[str] = "steps"      # nome obrigatório do 2º parâmetro de orchestrate (P-37)
PROJECT_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]{2,49}$")
RUNTIME_DIRS: Final[tuple[str, ...]] = ("logs", "data/input", "data/output", "data/temp")


class Environment(StrEnum):
    DEV = "dev"
    PRD = "prd"

    @classmethod
    def from_value(cls, value: str | Environment) -> Environment:
        """Converte (case-insensitive, com strip). Valor inválido → ConfigError
        `Ambiente inválido: '<valor>'. Valores aceitos: dev, prd`."""
        ...


class FrameworkSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RPA3003_", case_sensitive=False, extra="ignore")

    projects_dir: Path = Path("projects")
    env: Environment | None = None
    log_level: LogLevel = "INFO"
    console_log: bool = True
    stdlib_log_level: LogLevel = "WARNING"
    drivers_dir: Path | None = None
    credential_provider: Literal["windows", "env", "memory"] | None = None
    timezone: str = "America/Sao_Paulo"


def get_settings() -> FrameworkSettings:
    """Retorna a instância única (decorada com functools.cache). Erro de validação do
    pydantic → ConfigError com o nome da variável inválida."""
    ...


def reset_settings_cache() -> None:
    """Limpa o cache de get_settings (uso em testes)."""
    ...


@dataclass(frozen=True, slots=True)
class ProjectPaths:
    root: Path
    workflows: Path
    logs: Path
    data: Path
    input: Path
    output: Path
    temp: Path
    main_py: Path
    global_vars_py: Path

    @classmethod
    def from_root(cls, root: StrPath) -> ProjectPaths:
        """Monta todos os caminhos absolutos a partir de `Path(root).resolve()`:
        workflows=root/'workflows', logs=root/'logs', data=root/'data',
        input=data/'input', output=data/'output', temp=data/'temp',
        main_py=root/'main.py', global_vars_py=root/'global_vars.py'."""
        ...

    @property
    def name(self) -> str:
        """Nome do projeto (= root.name)."""
        ...

    def env_workflow_dir(self, env: Environment) -> Path:
        """workflows/<env>."""
        ...

    def step_file(self, env: Environment, step: str) -> Path:
        """workflows/<env>/<step>.py; `step` deve casar com STEP_NAME_PATTERN, senão ConfigError
        `Nome de step inválido: '<step>' (use letras minúsculas, dígitos e '_', começando por
        letra)`."""
        ...

    def lock_file(self, env: Environment) -> Path:
        """root/'.rpa3003_<env>.lock'."""
        ...

    def ensure_runtime_dirs(self) -> None:
        """Cria (parents=True, exist_ok=True) os diretórios self.logs, self.input, self.output e
        self.temp (usa os atributos, e não RUNTIME_DIRS, para respeitar caminhos redirecionados
        por rpa_3003.testing)."""
        ...


def validate_project_name(name: str) -> str:
    """Valida conforme RF-004; retorna o nome; senão InvalidProjectNameError com a regra violada:
    'deve casar com ^[a-z][a-z0-9_]{2,49}$', 'é palavra reservada do Python' ou
    'conflita com módulo da biblioteca padrão'."""
    ...


def resolve_projects_dir(projects_dir: StrPath | None = None) -> Path:
    """Argumento explícito > get_settings().projects_dir; resolvido para absoluto a partir do CWD."""
    ...


def resolve_project_root(name: str, projects_dir: StrPath | None = None) -> Path:
    """Retorna <projects_dir>/<name> absoluto; diretório inexistente → ProjectNotFoundError
    `Projeto '<name>' não encontrado em <projects_dir>`."""
    ...


def find_projects(projects_dir: StrPath | None = None) -> list[str]:
    """Nomes (ordenados) dos subdiretórios que contêm main.py; diretório inexistente → []."""
    ...


def find_step_names(main_py: StrPath) -> list[str]:
    """Steps chamados pelo main.py, por análise estática (ast, sem importar): o atributo de
    cada acesso `steps.<nome>` (ast.Attribute sobre ast.Name com id == STEPS_PARAMETER), sem
    repetição, na ordem de aparição no código (linha, coluna). Não valida os nomes.
    Arquivo ilegível → ConfigError '<arquivo>: não foi possível ler o arquivo: <erro>';
    erro de sintaxe → ConfigError '<arquivo>: erro de sintaxe na linha <n>: <msg>'."""
    ...


def validate_project_structure(root: StrPath, *, env: Environment | None = None) -> list[str]:
    """Valida estrutura (RF-003) sem importar código. Retorna lista de problemas, cada um
    no formato '<caminho_relativo_posix>: <descrição>', nesta ordem:
    1. Itens obrigatórios: '<rel>: ausente' para cada um inexistente entre workflows/__init__.py,
       workflows/dev/__init__.py, workflows/prd/__init__.py, logs/, data/, main.py e
       global_vars.py.
    2. main.py (se existir), com os nomes de find_step_names (main.py ausente, ilegível ou com
       erro de sintaxe → nenhum nome; a etapa 3 verifica só o on_error.py):
      - 'main.py: erro de sintaxe na linha <n>: <msg>' ou 'main.py: não foi possível ler o
        arquivo: <erro>';
      - 'main.py: nenhum step chamado (use steps.<nome>.run(context, ...))';
      - "main.py: nome de step inválido '<nome>' (use letras minúsculas, dígitos e '_',
        começando por letra)";
      - "main.py: 'on_error' é chamado automaticamente pelo framework; não o chame em main.py".
    3. Para cada ambiente validado (`env` ou, se None, dev e prd, nessa ordem) e cada step
       válido de main.py, em workflows/<env>/<nome>.py:
      - '<rel>: ausente';
      - '<rel>: erro de sintaxe na linha <n>: <msg>' (via ast.parse) ou
        '<rel>: não foi possível ler o arquivo: <erro>';
      - "<rel>: função 'run(context)' não encontrada" se não houver `def run` no nível do módulo;
      - "<rel>: função 'run' deve receber 'context' como primeiro parâmetro" se `run` não tiver
        parâmetro posicional (posonlyargs + args vazios e sem *args).
       Em seguida, se workflows/<env>/on_error.py existir: as mesmas verificações de leitura,
       sintaxe e `def run`, e "<rel>: função 'run' deve receber exatamente 1 parâmetro
       (context)" se posonlyargs + args ≠ 1.
    Ignora módulos auxiliares não chamados, .deploy_backups/, workflows/.prd_staging_* e
    tests/ (opcional)."""
    ...
```

**Exemplo de uso:**

```python
from rpa_3003.core.config import (
    Environment, ProjectPaths, find_step_names, validate_project_structure,
)

paths = ProjectPaths.from_root("projects/conciliacao_bancaria")
problems: list[str] = validate_project_structure(paths.root)
dev_problems: list[str] = validate_project_structure(paths.root, env=Environment.DEV)
env: Environment = Environment.from_value("PRD")
names: list[str] = find_step_names(paths.main_py)  # ["prepara_ambiente", "concilia_lancamentos", ...]
step_path = paths.step_file(env, "concilia_lancamentos")
```

#### 8.1.7 `rpa_3003/core/logger.py`

- **Responsabilidade:** configuração única dos sinks do loguru, formato obrigatório, parametrização do usuário, rotação/retenção, interceptação do `logging` padrão e mascaramento de segredos (detalhes normativos em §10).
- **Dependências:** `loguru`, `getpass`, `logging` (somente interno, no `InterceptHandler`), `sys`, `threading`, `time`, `pathlib`, `rpa_3003.core.exceptions`.

```python
from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Final

if TYPE_CHECKING:
    from loguru import Logger, Record

LOG_FORMAT: Final[str] = (
    "[{time:YYYY-MM-DD HH:mm:ss}] [{level}] [{file.name}] [{line}] [{extra[user]}] {message}"
)
LOG_ROTATION: Final[str] = "00:00"
LOG_RETENTION_DAYS: Final[int] = 180
DEFAULT_FILE_PREFIX: Final[str] = "rpa3003"
UNKNOWN_USER: Final[str] = "desconhecido"
INTERCEPTED_LOGGERS: Final[tuple[str, ...]] = ("selenium", "urllib3", "pywinauto", "PIL", "pdfminer")


def resolve_user(user: str | None = None) -> str:
    """`user` não vazio (após strip) ou getpass.getuser(); em falha (OSError, KeyError,
    ImportError) retorna UNKNOWN_USER. Substitui '[', ']', '\\r', '\\n' por '_'."""
    ...


def register_secret(value: str) -> None:
    """Registra segredo para mascaramento (ignora valores com menos de 4 caracteres).
    Armazenamento em set protegido por threading.Lock."""
    ...


def clear_secrets() -> None:
    """Remove todos os segredos registrados (uso em testes)."""
    ...


def cleanup_old_logs(logs_dir: Path, retention_days: int = LOG_RETENTION_DAYS,
                     pattern: str = "*.log") -> int:
    """Remove arquivos `pattern` em logs_dir com st_mtime < agora - retention_days.
    PermissionError/OSError por arquivo: registra WARNING e continua. Retorna a quantidade removida."""
    ...


class InterceptHandler(logging.Handler):
    """Redireciona registros do `logging` padrão ao loguru preservando nível e origem
    (algoritmo oficial da documentação do loguru: localizar o frame fora de logging/__init__.py
    e usar logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage()))."""

    def emit(self, record: logging.LogRecord) -> None: ...


class LoggerFactory:
    """Singleton que controla os sinks do `loguru.logger` global."""

    _instance: ClassVar[LoggerFactory | None] = None

    @classmethod
    def instance(cls) -> LoggerFactory:
        """Retorna (criando se necessário) a instância única; thread-safe (threading.Lock)."""
        ...

    @property
    def is_configured(self) -> bool:
        """True após configure() com logs_dir (sink de arquivo ativo)."""
        ...

    @property
    def default_user(self) -> str: ...

    @property
    def log_file_pattern(self) -> Path | None:
        """Caminho-modelo do sink de arquivo (<logs_dir>/<prefix>_{time:YYYY-MM-DD}.log) ou None."""
        ...

    def bootstrap(self) -> None:
        """Idempotente. Na primeira chamada: remove o handler padrão do loguru (id 0),
        reconfigura stdout/stderr para UTF-8 em Windows, chama
        logger.configure(extra={'user': resolve_user()}, patcher=_patch_record) e adiciona
        o sink de console (sys.stderr, LOG_FORMAT, nível INFO, colorize=None)."""
        ...

    def configure(self, *, logs_dir: Path | None = None, user: str | None = None,
                  level: str = "INFO", file_prefix: str = DEFAULT_FILE_PREFIX,
                  console: bool = True, stdlib_level: str = "WARNING") -> None:
        """Remove os sinks adicionados anteriormente por esta fábrica e recria:
        - default_user = resolve_user(user); logger.configure(extra={'user': default_user},
          patcher=_patch_record);
        - console (se console=True): sys.stderr, LOG_FORMAT, level;
        - arquivo (se logs_dir): mkdir; cleanup_old_logs(logs_dir); logger.add(
            logs_dir / f'{file_prefix}_{{time:YYYY-MM-DD}}.log', format=LOG_FORMAT, level=level,
            rotation=LOG_ROTATION, retention=_safe_retention, encoding='utf-8',
            enqueue=True, backtrace=True, diagnose=False, catch=True);
        - intercept_standard_logging(stdlib_level)."""
        ...

    def get_logger(self, user: str | None = None) -> Logger:
        """bootstrap(); user None/vazio → loguru.logger (usa o usuário padrão);
        senão logger.bind(user=resolve_user(user))."""
        ...

    def shutdown(self) -> None:
        """logger.complete() (esvazia a fila do enqueue)."""
        ...

    def reset(self) -> None:
        """Remove todos os sinks da fábrica, limpa segredos e volta ao estado inicial (testes)."""
        ...


def _patch_record(record: Record) -> None:
    """Patcher global: substitui '\\r\\n', '\\n', '\\r' da mensagem por '\\\\n' literal e cada
    segredo registrado por '****'; garante record['extra'].setdefault('user', default_user)."""
    ...


def _safe_retention(files: list[str]) -> None:
    """Retenção chamada pelo loguru: remove dos `files` os que têm st_mtime mais antigo que
    LOG_RETENTION_DAYS dias; nunca lança exceção."""
    ...


def intercept_standard_logging(level: str = "WARNING",
                               loggers: Sequence[str] = INTERCEPTED_LOGGERS) -> None:
    """logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True) e define o
    nível de cada logger de `loggers` como `level`."""
    ...


def setup_logging(logs_dir: Path | None = None, *, user: str | None = None,
                  level: str = "INFO", file_prefix: str = DEFAULT_FILE_PREFIX,
                  console: bool = True) -> Logger:
    """Atalho: LoggerFactory.instance().configure(...) e retorna get_logger()."""
    ...


def get_logger(user: str | None = None) -> Logger:
    """Atalho: LoggerFactory.instance().get_logger(user)."""
    ...


def shutdown_logging() -> None:
    """Atalho: LoggerFactory.instance().shutdown()."""
    ...
```

**Exemplo de uso:**

```python
from pathlib import Path

from rpa_3003.core.logger import get_logger, setup_logging

log = setup_logging(Path("projects/demo_proj/logs"), user="robo01", file_prefix="demo_proj")
log.info("Processando lote {}", 42)
get_logger(user="ana").warning("Mensagem atribuída a outro usuário")
```

#### 8.1.8 `rpa_3003/core/credentials.py`

- **Responsabilidade:** obter, gravar, verificar e excluir credenciais; provider padrão Windows Credential Manager.
- **Dependências:** `pywin32` (`win32cred`, `pywintypes`; import tardio), `os`, `re`, `rpa_3003.core.config`, `rpa_3003.core.exceptions`, `rpa_3003.core.logger`.

```python
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final, Protocol, runtime_checkable

from rpa_3003.core.config import Environment

ERROR_NOT_FOUND: Final[int] = 1168  # winerror do CredRead para credencial inexistente
TARGET_PREFIX: Final[str] = "rpa3003"


@dataclass(frozen=True, slots=True)
class Credential:
    target: str
    username: str
    password: str = field(repr=False)

    def __str__(self) -> str:
        """Credential(target='...', username='...', password='****')."""
        ...


@runtime_checkable
class CredentialProvider(Protocol):
    def get(self, target: str) -> Credential: ...
    def set(self, target: str, username: str, password: str) -> None: ...
    def delete(self, target: str) -> None: ...
    def exists(self, target: str) -> bool: ...


class WindowsCredentialProvider:
    """Credenciais genéricas do Gerenciador de Credenciais do Windows.

    get: win32cred.CredRead(TargetName=target, Type=CRED_TYPE_GENERIC); blob decodificado
         UTF-16-LE (fallback UTF-8); pywintypes.error com winerror 1168 → CredentialNotFoundError
         `Credencial '<target>' não encontrada no Gerenciador de Credenciais do Windows do usuário
         '<usuário>'. Cadastre com: rpa3003 cred set <target>`; outros erros → CredentialError.
    set: CredWrite({'Type': CRED_TYPE_GENERIC, 'TargetName': target, 'UserName': username,
         'CredentialBlob': password, 'Persist': CRED_PERSIST_LOCAL_MACHINE,
         'Comment': 'Gerenciado por rpa3003'}, 0).
    delete: CredDelete(TargetName=target, Type=CRED_TYPE_GENERIC); inexistente → CredentialNotFoundError.
    Instanciar fora de Windows → CredentialError('WindowsCredentialProvider requer Windows').
    """

    def __init__(self) -> None: ...
    def get(self, target: str) -> Credential: ...
    def set(self, target: str, username: str, password: str) -> None: ...
    def delete(self, target: str) -> None: ...
    def exists(self, target: str) -> bool: ...


class EnvCredentialProvider:
    """Lê RPA3003_CRED_<NORM>_USERNAME e RPA3003_CRED_<NORM>_PASSWORD, onde
    NORM = re.sub(r'[^A-Za-z0-9]', '_', target).upper(). set/delete alteram os.environ
    do processo atual."""

    @staticmethod
    def env_names(target: str) -> tuple[str, str]: ...
    def get(self, target: str) -> Credential: ...
    def set(self, target: str, username: str, password: str) -> None: ...
    def delete(self, target: str) -> None: ...
    def exists(self, target: str) -> bool: ...


class MemoryCredentialProvider:
    """Armazena em dicionário interno (testes)."""

    def __init__(self, initial: dict[str, tuple[str, str]] | None = None) -> None: ...
    def get(self, target: str) -> Credential: ...
    def set(self, target: str, username: str, password: str) -> None: ...
    def delete(self, target: str) -> None: ...
    def exists(self, target: str) -> bool: ...


def build_target(project: str, env: Environment | str, alias: str) -> str:
    """'rpa3003/<project>/<env>/<alias.lower()>'."""
    ...


def get_credential_provider(name: str | None = None) -> CredentialProvider:
    """Ordem: provider definido por set_default_provider > `name` > settings.credential_provider >
    'windows' se sys.platform == 'win32' senão 'env'. Nome desconhecido → ConfigError
    `Provider de credenciais inválido: '<nome>'. Valores aceitos: env, memory, windows`.
    'memory' retorna uma instância única por processo."""
    ...


def set_default_provider(provider: CredentialProvider | None) -> None:
    """Força o provider padrão do processo (None restaura a resolução automática)."""
    ...


def get_credential(target: str, *, provider: CredentialProvider | None = None) -> Credential:
    """Obtém a credencial; username ou password vazio → CredentialError; chama
    register_secret(password); registra INFO 'Credencial obtida: target=<t> usuário=<u>'."""
    ...
```

**Exemplo de uso:**

```python
from rpa_3003.core.credentials import MemoryCredentialProvider, get_credential

provider = MemoryCredentialProvider({"rpa3003/demo/dev/portal": ("ana", "S3nh@Forte")})
cred = get_credential("rpa3003/demo/dev/portal", provider=provider)
print(cred)  # Credential(target='rpa3003/demo/dev/portal', username='ana', password='****')
```

#### 8.1.9 `rpa_3003/core/workflow.py`

- **Responsabilidade:** contexto de execução, carregamento dos steps do ambiente com falha rápida, objeto `steps` entregue ao `orchestrate` do `main.py` (Proxy que registra cada step), execução da orquestração com classificação de erros e chamada do `on_error`, lock de instância única, decorator `retry`, cabeçalho/rodapé de log e ponto de entrada `run_project` usado pelo `main.py`.
- **Dependências:** `argparse`, `importlib`, `inspect`, `json`, `os`, `platform`, `secrets`, `socket`, `sys`, `time`, `psutil`, `rpa_3003` (versão), `rpa_3003.core.config`, `rpa_3003.core.exceptions`, `rpa_3003.core.logger`.

```python
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from types import ModuleType, TracebackType
from typing import TYPE_CHECKING, Any, ParamSpec, Protocol, Self, TypeVar

from rpa_3003.core.config import Environment, LogLevel, ProjectPaths, StrPath
from rpa_3003.core.exceptions import RPASystemError

if TYPE_CHECKING:
    from loguru import Logger

P = ParamSpec("P")
R = TypeVar("R")


class RunStatus(StrEnum):
    SUCCESS = "success"            # exit 0
    BUSINESS_ERROR = "business_error"  # exit 3 (BusinessError)
    SYSTEM_ERROR = "system_error"  # exit 1 (qualquer outra exceção)
    CONFIG_ERROR = "config_error"  # exit 4 (ConfigError, CredentialError)
    INTERRUPTED = "interrupted"    # exit 130 (KeyboardInterrupt)


EXIT_CODES: dict[RunStatus, int] = {
    RunStatus.SUCCESS: 0, RunStatus.SYSTEM_ERROR: 1, RunStatus.BUSINESS_ERROR: 3,
    RunStatus.CONFIG_ERROR: 4, RunStatus.INTERRUPTED: 130,
}


@dataclass(slots=True)
class ExecutionContext:
    project_name: str
    env: Environment
    paths: ProjectPaths
    user: str
    run_id: str
    started_at: datetime
    logger: Logger
    extra_args: list[str] = field(default_factory=list)
    shared: dict[str, Any] = field(default_factory=dict)
    status: RunStatus = RunStatus.SUCCESS
    error: BaseException | None = None
    failed_step: str | None = None

    @property
    def is_success(self) -> bool:
        """status == RunStatus.SUCCESS."""
        ...


class Step:
    """Proxy de um módulo de step do ambiente selecionado, obtido por `steps.<nome>`."""

    def run(self, *args: Any, **kwargs: Any) -> Any:
        """Log INFO 'Iniciando step '<nome>'', chama `run(*args, **kwargs)` do módulo e
        registra INFO 'Step '<nome>' finalizado em <s:.2f>s'; devolve o retorno do módulo sem
        alterá-lo. Exceção (BaseException): marca este step como a origem da exceção (para
        `context.failed_step`) e a propaga, sem log de erro (o runner registra a falha se ela
        sair de `orchestrate`)."""
        ...

    def __getattr__(self, name: str) -> Any:
        """Os demais atributos são lidos do próprio módulo (constantes, funções auxiliares)."""
        ...


class Steps:
    """Steps do ambiente selecionado, entregues a `orchestrate(context, steps)`.
    Não tem atributos públicos próprios: todo acesso `steps.<nome>` é um step."""

    def __getattr__(self, name: str) -> Step:
        """Nome iniciado por '_' ou que não casa com STEP_NAME_PATTERN → AttributeError.
        name == ON_ERROR_STEP → ConfigError "'on_error' é chamado automaticamente pelo
        framework; não o chame em main.py". Step pré-carregado por load_steps → seu Step (o
        mesmo objeto a cada acesso); senão importa `workflows.<env>.<nome>` no primeiro acesso,
        com as mesmas verificações de load_steps (StepLoadError)."""
        ...


class Orchestrator(Protocol):
    """Contrato da função `orchestrate(context, steps)` do main.py."""

    def __call__(self, context: ExecutionContext, steps: Steps, /) -> None: ...


def load_steps(context: ExecutionContext) -> Steps:
    """Falha rápida (RF-006): insere str(context.paths.root) em sys.path[0] (se ausente),
    importlib.invalidate_caches() e, antes de qualquer step rodar, importa
    `workflows.<env>.<nome>` para cada nome de find_step_names(context.paths.main_py) que
    case com STEP_NAME_PATTERN e seja ≠ ON_ERROR_STEP (main.py inexistente → nenhum;
    ConfigError → StepLoadError com a mesma mensagem) e `workflows.<env>.on_error` se
    paths.step_file(env, ON_ERROR_STEP) existir. Qualquer exceção no import, ausência de
    `run` chamável ou assinatura inválida (step: nenhum parâmetro posicional; on_error:
    número de parâmetros ≠ 1) → StepLoadError `Falha ao carregar step '<modulo>': <motivo>`
    (com `from exc`)."""
    ...


@dataclass(frozen=True, slots=True)
class WorkflowResult:
    status: RunStatus
    run_id: str
    env: Environment
    started_at: datetime
    finished_at: datetime
    failed_step: str | None
    error_message: str | None

    @property
    def duration_seconds(self) -> float: ...

    @property
    def exit_code(self) -> int:
        """EXIT_CODES[self.status]."""
        ...


def classify_error(exc: BaseException) -> RunStatus:
    """match/case: BusinessError → BUSINESS_ERROR; ConfigError | CredentialError → CONFIG_ERROR;
    KeyboardInterrupt → INTERRUPTED; demais → SYSTEM_ERROR."""
    ...


class WorkflowRunner:
    def __init__(self, context: ExecutionContext, orchestrate: Orchestrator,
                 steps: Steps) -> None:
        """`orchestrate` não chamável → ConfigError 'A orquestração deve ser uma função
        orchestrate(context, steps)'."""
        ...

    def run(self) -> WorkflowResult:
        """1. Chama orchestrate(context, steps).
        2. Exceção que sai de orchestrate (BaseException, exceto SystemExit com code 0 ou None,
           tratado como sucesso): _register_failure(step, exc), em que `step` é o nome do step
           cujo Step.run lançou a exceção ou outra da cadeia __cause__/__context__ dela (a mais
           externa primeiro) ou, se nenhum, o __name__ da função de orquestração; em seguida
           _run_on_error().
        3. Retorna WorkflowResult com finished_at = datetime.now()."""
        ...

    def _register_failure(self, step: str, exc: BaseException) -> None:
        """Define context.status = classify_error(exc), context.error, context.failed_step.
        BusinessError → log ERROR 'Erro de negócio no step '<s>': <exc>' (sem traceback);
        KeyboardInterrupt → WARNING 'Execução interrompida pelo usuário no step '<s>'';
        demais → logger.exception('Falha no step '<s>': <Tipo>: <exc>')."""
        ...

    def _run_on_error(self) -> None:
        """Somente se on_error.py foi carregado: log INFO 'Iniciando step 'on_error'',
        on_error.run(context) e INFO 'Step 'on_error' finalizado em <s:.2f>s'. Qualquer
        exceção (BaseException) → logger.exception('Falha no step 'on_error': <Tipo>: <exc>'),
        sem alterar context.status, context.error nem context.failed_step."""
        ...


class ProjectLock:
    """Lock de instância única (ADR-07). Arquivo JSON: {"pid", "create_time", "started_at", "user"}."""

    def __init__(self, path: Path, *, enabled: bool = True) -> None: ...

    def acquire(self) -> None:
        """os.open(O_CREAT|O_EXCL|O_WRONLY). Se existir: lê o JSON; processo vivo com mesmo
        create_time (tolerância 1 s) → ProjectLockedError `Projeto já em execução (pid=<pid>,
        início=<started_at>)`; caso contrário (ou JSON inválido) remove, registra WARNING
        'Lock obsoleto removido: <path>' e tenta novamente uma vez."""
        ...

    def release(self) -> None:
        """Remove o arquivo se pertencer ao PID atual; idempotente; nunca lança."""
        ...

    def __enter__(self) -> Self: ...

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: TracebackType | None) -> None: ...


def retry(times: int = 3, delay_s: float = 2.0, backoff: float = 2.0,
          exceptions: tuple[type[BaseException], ...] = (RPASystemError,)
          ) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Decorator. times ≥ 1 (senão ValueError). Espera delay_s * backoff**(tentativa-1) entre
    tentativas. Log WARNING 'Tentativa <i>/<times> de <func.__qualname__> falhou: <exc>.
    Nova tentativa em <d:.1f>s'. BusinessError é sempre propagada imediatamente.
    Usa functools.wraps."""
    ...


def generate_run_id(now: datetime | None = None) -> str:
    """'<AAAAMMDD>-<HHMMSS>-<6 hex>' (secrets.token_hex(3))."""
    ...


@dataclass(frozen=True, slots=True)
class RunArguments:
    env: Environment | None
    user: str | None
    log_level: LogLevel | None
    allow_concurrent: bool
    extra_args: list[str]


def parse_run_args(argv: Sequence[str] | None = None) -> RunArguments:
    """argv é dividido no primeiro '--': a parte anterior é analisada por argparse
    (prog='main.py') com --env {dev,prd} (type=str.lower), --user, --log-level
    {TRACE..CRITICAL} (type=str.upper) e --allow-concurrent; a parte posterior vira extra_args.
    Opção desconhecida → SystemExit(2) do argparse."""
    ...


def run_project(project_root: StrPath, orchestrate: Orchestrator,
                argv: Sequence[str] | None = None) -> int:
    """Ponto de entrada de main.py. Passos:
    1. paths = ProjectPaths.from_root(project_root); args = parse_run_args(argv).
    2. env = args.env or get_settings().env or Environment.DEV.
    3. paths.ensure_runtime_dirs().
    4. log = setup_logging(paths.logs, user=args.user, level=args.log_level or
       settings.log_level, file_prefix=paths.name, console=settings.console_log).
    5. Cria ExecutionContext (user=resolve_user(args.user), run_id=generate_run_id()).
    6. Cabeçalho (INFO): 'Iniciando execução | projeto=<p> env=<e> run_id=<id>' e
       'Ambiente de execução | usuário=<u> host=<h> pid=<pid> python=<x.y.z> rpa_3003=<v>';
       se houver extra_args: 'Argumentos extras | <lista>'.
    7. with ProjectLock(paths.lock_file(env), enabled=not args.allow_concurrent):
           steps = load_steps(ctx); result = WorkflowRunner(ctx, orchestrate, steps).run()
       ProjectLockedError → WARNING e exit 5; StepLoadError → ERROR e exit 4 (nenhum step
       executado e on_error não chamado).
    8. Rodapé (INFO se sucesso, ERROR caso contrário): 'Execução finalizada | status=<s>
       duração=<HH:MM:SS> exit_code=<n> failed_step=<step ou ->'.
    9. shutdown_logging(); retorna o exit code."""
    ...
```

**Exemplo de uso (`main.py` e dois steps):**

```python
# main.py
from rpa_3003.core.workflow import ExecutionContext, Steps, run_project


def orchestrate(context: ExecutionContext, steps: Steps) -> None:
    steps.prepara_ambiente.run(context)
    registros = steps.chama_api.run(context)
    inseridos = steps.insere_dados_sistema.run(context, registros)
    steps.envia_notificacao.run(context, inseridos)
    steps.finaliza_processo.run(context)
```

```python
# workflows/dev/chama_api.py
from rpa_3003.core.exceptions import RPASystemError
from rpa_3003.core.workflow import ExecutionContext, retry


@retry(times=3, delay_s=5.0)
def consultar_portal(context: ExecutionContext) -> list[dict[str, str]]:
    context.logger.info("Consultando portal")
    raise RPASystemError("Portal indisponível")


def run(context: ExecutionContext) -> list[dict[str, str]]:
    return consultar_portal(context)
```

```python
# workflows/dev/insere_dados_sistema.py
from rpa_3003.core.workflow import ExecutionContext


def run(context: ExecutionContext, registros: list[dict[str, str]]) -> int:
    context.logger.info("Inserindo {} registros", len(registros))
    return len(registros)
```

#### 8.1.10 `rpa_3003/core/deploy.py`

- **Responsabilidade:** promoção do código de `workflows/dev` para `workflows/prd` (RF-055), usada pelo comando `rpa3003 deploy` (RF-056).
- **Dependências:** `hashlib`, `json`, `os`, `shutil`, `secrets`, `time`, `fnmatch`, `datetime`, `rpa_3003` (versão), `rpa_3003.core.config`, `rpa_3003.core.exceptions`, `rpa_3003.core.logger`, `rpa_3003.core.workflow` (`ProjectLock`). Por ADR-01, não importa `rpa_3003.utils` (hash e cópia usam a biblioteca padrão).

```python
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Final

from rpa_3003.core.config import Environment, StrPath

SOURCE_ENV: Final[Environment] = Environment.DEV
TARGET_ENV: Final[Environment] = Environment.PRD
BACKUP_DIR_NAME: Final[str] = ".deploy_backups"
BACKUP_KEEP: Final[int] = 10
MANIFEST_NAME: Final[str] = "deploy.json"
IGNORED_DIR_NAMES: Final[frozenset[str]] = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache"})
IGNORED_FILE_PATTERNS: Final[tuple[str, ...]] = (
    "*.pyc", "*.pyo", "*.tmp", "*.bak", "~*", "Thumbs.db", ".DS_Store",
)
PRESERVED_ROOT_FILES: Final[frozenset[str]] = frozenset({"__init__.py"})
RENAME_RETRIES: Final[int] = 3
RENAME_RETRY_DELAY_S: Final[float] = 0.5


class ChangeAction(StrEnum):
    ADDED = "adicionado"        # existe só em dev → copiado
    MODIFIED = "modificado"     # hash diferente → sobrescrito
    REMOVED = "removido"        # existe só em prd e prune=True → excluído
    KEPT = "mantido"            # existe só em prd e prune=False → preservado
    UNCHANGED = "inalterado"    # hash igual → nada a fazer


@dataclass(frozen=True, slots=True)
class FileChange:
    path: str                   # caminho POSIX relativo a workflows/<env>, ex.: "helpers/banco.py"
    action: ChangeAction
    source_sha256: str | None   # None quando não existe em dev
    target_sha256: str | None   # None quando não existe em prd


@dataclass(frozen=True, slots=True)
class DeployPlan:
    project_name: str
    project_root: Path
    source_dir: Path
    target_dir: Path
    prune: bool
    changes: tuple[FileChange, ...]   # ordenado por path

    @property
    def has_changes(self) -> bool:
        """True se houver ADDED, MODIFIED ou REMOVED."""
        ...

    def count(self, action: ChangeAction) -> int: ...

    def pending(self) -> tuple[FileChange, ...]:
        """Somente ADDED, MODIFIED e REMOVED."""
        ...

    def summary(self) -> str:
        """'adicionados=<n> modificados=<n> removidos=<n> mantidos=<n> inalterados=<n>'."""
        ...


@dataclass(frozen=True, slots=True)
class DeployResult:
    plan: DeployPlan
    applied: bool
    backup_dir: Path | None
    user: str
    started_at: datetime
    finished_at: datetime


def plan_deploy(project_root: StrPath, *, prune: bool = False) -> DeployPlan:
    """1. ProjectPaths.from_root; validate_project_structure(root) descartando problemas cujo
       caminho começa com 'workflows/prd/'; restantes → InvalidProjectStructureError
       ('Projeto inválido; deploy cancelado', problems).
    2. Lista arquivos de workflows/dev e workflows/prd (rglob), ignorando IGNORED_DIR_NAMES,
       IGNORED_FILE_PATTERNS (fnmatch) e PRESERVED_ROOT_FILES na raiz de cada ambiente.
    3. Classifica cada caminho pela união dos dois conjuntos, com SHA-256 em blocos de 1 MiB.
    Não altera nenhum arquivo."""
    ...


def apply_deploy(plan: DeployPlan, *, backup: bool = True, user: str | None = None) -> DeployResult:
    """Sem alterações pendentes → DeployResult(applied=False, backup_dir=None) sem tocar no disco.
    Caso contrário, dentro de `with ProjectLock(paths.lock_file(TARGET_ENV))`:
    1. Log INFO 'Deploy iniciado | projeto=<p> origem=dev destino=prd usuário=<u>'.
    2. Recalcula o SHA-256 dos arquivos de origem do plano; divergência → DeployError
       ('workflows/dev foi alterado após o planejamento; execute o deploy novamente').
    3. staging = workflows/.prd_staging_<token_hex(4)>: shutil.copytree(prd, staging);
       aplica ADDED/MODIFIED com shutil.copy2 (criando subpastas) e REMOVED com unlink;
       remove subpastas vazias; log INFO 'Deploy: <ação> <caminho>' por arquivo.
    4. backup_path = <raiz>/.deploy_backups/prd_<AAAAMMDD-HHMMSS> (sufixo _2, _3 se existir).
       os.rename(prd, backup_path) e os.rename(staging, prd), cada um com até RENAME_RETRIES
       tentativas em PermissionError (intervalo RENAME_RETRY_DELAY_S).
    5. validate_project_structure(root) após a troca; qualquer problema → rollback.
    6. Rollback (falha nos passos 4–5): remove prd parcial, renomeia backup_path de volta para
       prd, remove staging e lança DeployError('Falha no deploy; workflows/prd restaurado: <erro>')
       com `from exc`.
    7. Sucesso: grava backup_path/deploy.json ({'deployed_at', 'user', 'framework_version',
       'prune', 'changes': [{'path', 'action', 'source_sha256', 'target_sha256'}]}); se
       backup=False remove backup_path; prune_backups(root); log INFO 'Deploy concluído | ...'.
    O staging é sempre removido ao final (finally)."""
    ...


def deploy_project(project_root: StrPath, *, prune: bool = False, backup: bool = True,
                   dry_run: bool = False, user: str | None = None,
                   confirm: Callable[[DeployPlan], bool] | None = None) -> DeployResult:
    """Fachada usada pelo CLI: plan_deploy → se dry_run ou sem alterações, retorna applied=False →
    se `confirm` informado e retornar False, retorna applied=False (log INFO 'Deploy cancelado
    pelo usuário') → apply_deploy. Não configura sinks de log (responsabilidade do chamador)."""
    ...


def list_backups(project_root: StrPath) -> list[Path]:
    """Diretórios 'prd_*' de .deploy_backups, do mais recente para o mais antigo (pelo nome)."""
    ...


def prune_backups(project_root: StrPath, keep: int = BACKUP_KEEP) -> int:
    """Remove os backups além dos `keep` mais recentes; retorna a quantidade removida;
    erros de remoção viram WARNING."""
    ...
```

**Exemplo de uso:**

```python
from rpa_3003.core.deploy import ChangeAction, deploy_project, plan_deploy

plano = plan_deploy("projects/conciliacao_bancaria")
for mudanca in plano.pending():
    print(f"{mudanca.action}: {mudanca.path}")

if plano.has_changes:
    resultado = deploy_project("projects/conciliacao_bancaria", user="ana")
    print(resultado.backup_dir, plano.count(ChangeAction.MODIFIED))
```

#### 8.1.11 `rpa_3003/testing.py`

- **Responsabilidade:** apoio a testes de projetos RPA (RF-057), consumido pelo `tests/conftest.py` gerado pelo template. Não importa `pytest`, permitindo uso com qualquer runner.
- **Dependências:** `contextlib`, `dataclasses`, `importlib`, `os`, `sys`, `datetime`, `rpa_3003.core.config`, `rpa_3003.core.credentials`, `rpa_3003.core.exceptions`, `rpa_3003.core.logger`, `rpa_3003.core.workflow`. Não importa `utils` nem `bots`.

```python
from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any, Final

from rpa_3003.core.config import Environment, LogLevel, StrPath
from rpa_3003.core.credentials import MemoryCredentialProvider
from rpa_3003.core.workflow import ExecutionContext, Orchestrator, WorkflowResult

TEST_USER: Final[str] = "teste"

__all__ = [
    "TEST_USER", "build_test_context", "env_from_environment", "load_step",
    "prepare_project_imports", "read_test_logs", "reset_test_state", "run_test_workflow",
    "use_memory_credentials",
]


def prepare_project_imports(project_root: StrPath) -> Path:
    """Insere a raiz absoluta do projeto em sys.path[0] (idempotente) e chama
    importlib.invalidate_caches(); permite `import global_vars` e `import workflows.<env>...`.
    Retorna a raiz absoluta."""
    ...


def env_from_environment(default: Environment = Environment.DEV) -> Environment:
    """Environment.from_value(os.environ['RPA3003_ENV']) se definida e não vazia; senão default."""
    ...


def build_test_context(project_root: StrPath, *, runtime_dir: StrPath,
                       env: Environment = Environment.DEV, user: str = TEST_USER,
                       extra_args: Sequence[str] | None = None,
                       shared: Mapping[str, Any] | None = None,
                       log_level: LogLevel = "DEBUG") -> ExecutionContext:
    """1. prepare_project_imports(project_root).
    2. paths = dataclasses.replace(ProjectPaths.from_root(project_root), logs=rt/'logs',
       data=rt/'data', input=rt/'data'/'input', output=rt/'data'/'output', temp=rt/'data'/'temp'),
       com rt = Path(runtime_dir).resolve(); paths.ensure_runtime_dirs().
    3. setup_logging(paths.logs, user=user, level=log_level, file_prefix=paths.name, console=False).
    4. Retorna ExecutionContext(project_name=paths.name, env=env, paths=paths, user=user,
       run_id=generate_run_id(), started_at=datetime.now(), logger=get_logger(),
       extra_args=list(extra_args or []), shared=dict(shared or {})).
    Nunca grava nas pastas logs/ e data/ reais do projeto."""
    ...


def load_step(project_root: StrPath, env: Environment, name: str) -> ModuleType:
    """prepare_project_imports e importlib.import_module(f'workflows.{env}.{name}').
    `name` pode ser um step, o on_error ou qualquer módulo auxiliar do ambiente. Retorna o
    próprio módulo (sem o Proxy `Step`): o teste chama `run(context, ...)` diretamente.
    ImportError → StepLoadError com `from exc`."""
    ...


def run_test_workflow(project_root: StrPath, orchestrate: Orchestrator, *,
                      runtime_dir: StrPath, env: Environment = Environment.DEV,
                      user: str = TEST_USER,
                      extra_args: Sequence[str] | None = None) -> WorkflowResult:
    """build_test_context(...), steps = load_steps(ctx) e
    WorkflowRunner(ctx, orchestrate, steps).run(). `orchestrate` é a função do main.py do
    projeto (`from main import orchestrate`). Não adquire ProjectLock e não chama
    shutdown_logging (use read_test_logs para ler os logs)."""
    ...


@contextmanager
def use_memory_credentials(
    initial: Mapping[str, tuple[str, str]] | None = None,
) -> Iterator[MemoryCredentialProvider]:
    """Cria MemoryCredentialProvider(dict(initial or {})), registra com set_default_provider e,
    ao sair (inclusive com exceção), chama set_default_provider(None) e clear_secrets()."""
    ...


def read_test_logs(context: ExecutionContext) -> list[str]:
    """shutdown_logging() e retorna as linhas (UTF-8) de todos os *.log de context.paths.logs,
    em ordem de nome de arquivo."""
    ...


def reset_test_state() -> None:
    """LoggerFactory.instance().reset(); reset_settings_cache(); set_default_provider(None);
    clear_secrets(); remove de sys.modules 'global_vars', 'workflows' e toda chave iniciada
    por 'workflows.' (evita vazamento de estado entre testes e entre ambientes)."""
    ...
```

**Exemplo de uso (teste de um módulo auxiliar do projeto):**

```python
from pathlib import Path

from rpa_3003.core.config import Environment
from rpa_3003.testing import build_test_context, load_step

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_calcula_desconto(tmp_path: Path) -> None:
    calculos = load_step(PROJECT_ROOT, Environment.DEV, "calculos")  # workflows/dev/calculos.py
    context = build_test_context(PROJECT_ROOT, runtime_dir=tmp_path)
    assert calculos.aplicar_desconto(100.0, 0.1) == 90.0
    assert context.paths.output.is_relative_to(tmp_path)
```

### 8.2 `utils`

Regras comuns a todos os utilitários: funções puras de nível de módulo; parâmetros de caminho do tipo `StrPath`; retorno de `Path` absoluto quando produzem arquivo; criação automática do diretório-pai de arquivos de saída; erros encapsulados na exceção do módulo; log `DEBUG` para cada operação de escrita (`'<função>: <destino>'`).

#### 8.2.1 `rpa_3003/utils/__init__.py`

```python
from __future__ import annotations

import importlib
from types import ModuleType
from typing import Final

_LAZY_MODULES: Final[frozenset[str]] = frozenset({
    "archive_utils", "calendar_utils", "crypt_utils", "csv_utils", "email_utils",
    "filesystem_utils", "images_utils", "json_utils", "pdf_utils", "txt_utils",
})
__all__ = sorted(_LAZY_MODULES)


def __getattr__(name: str) -> ModuleType:
    """Permite `from rpa_3003.utils import json_utils` importando o submódulo sob demanda."""
    if name in _LAZY_MODULES:
        return importlib.import_module(f"rpa_3003.utils.{name}")
    raise AttributeError(f"module 'rpa_3003.utils' has no attribute {name!r}")
```

#### 8.2.2 `rpa_3003/utils/filesystem_utils.py`

- **Responsabilidade:** operações de arquivos e diretórios robustas para Windows.
- **Dependências:** `os`, `shutil`, `stat`, `hashlib`, `tempfile`, `time`, `fnmatch`, `contextlib`, `rpa_3003.core`.

```python
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

from rpa_3003.core.config import StrPath

WINDOWS_RESERVED_NAMES: Final[frozenset[str]] = frozenset(
    {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
)
TEMP_DOWNLOAD_SUFFIXES: Final[tuple[str, ...]] = (".crdownload", ".tmp", ".partial", ".part")


def ensure_dir(path: StrPath) -> Path:
    """mkdir(parents=True, exist_ok=True); retorna absoluto."""
def list_files(directory: StrPath, pattern: str = "*", *, recursive: bool = False,
               include_dirs: bool = False) -> list[Path]:
    """glob/rglob ordenado por nome; diretório inexistente → FileOperationError."""
def get_latest_file(directory: StrPath, pattern: str = "*") -> Path | None:
    """Arquivo com maior st_mtime que casa com pattern, ou None."""
def copy_file(src: StrPath, dst: StrPath, *, overwrite: bool = False) -> Path:
    """dst pode ser diretório (mantém o nome). shutil.copy2. Destino existente sem overwrite → erro."""
def move_file(src: StrPath, dst: StrPath, *, overwrite: bool = False) -> Path:
    """shutil.move com as mesmas regras de copy_file."""
def delete_file(path: StrPath, *, missing_ok: bool = True) -> bool:
    """Remove atributo somente leitura antes de excluir; retorna True se removeu."""
def copy_dir(src: StrPath, dst: StrPath, *, overwrite: bool = False) -> Path:
    """shutil.copytree(dirs_exist_ok=overwrite)."""
def delete_dir(path: StrPath, *, missing_ok: bool = True) -> bool:
    """shutil.rmtree(onexc=handler que aplica os.chmod(stat.S_IWRITE) e repete a operação)."""
def clean_dir(path: StrPath, pattern: str = "*", *, older_than_days: float | None = None) -> int:
    """Remove conteúdo (arquivos e subdiretórios) que casa com pattern; mantém o diretório e
    arquivos '.gitkeep'. Retorna a quantidade removida."""
def atomic_write_bytes(path: StrPath, data: bytes) -> Path:
    """Escreve em '<path>.<token>.tmp' no mesmo diretório, flush + os.fsync e os.replace;
    até 3 tentativas com 0,2 s em PermissionError; remove o temporário em erro."""
def atomic_write_text(path: StrPath, text: str, *, encoding: str = "utf-8",
                      newline: str | None = "\n") -> Path:
    """Codifica o texto (normalizando fins de linha para `newline` quando não None) e delega
    para atomic_write_bytes."""
def wait_for_file(directory: StrPath, pattern: str = "*", *, timeout: float = 60.0,
                  poll_interval: float = 0.5, stable_seconds: float = 1.0,
                  newer_than: float | None = None) -> Path:
    """Aguarda arquivo que case com pattern (ignorando TEMP_DOWNLOAD_SUFFIXES e, se informado,
    com st_mtime > newer_than) cujo tamanho permaneça igual por stable_seconds e que não esteja
    bloqueado. Timeout → FileOperationError 'Arquivo '<pattern>' não encontrado em <dir> após
    <timeout>s (timeout)'."""
def is_file_locked(path: StrPath) -> bool:
    """Tenta os.rename(path, path); PermissionError → True. Arquivo inexistente → False."""
def file_hash(path: StrPath, algorithm: str = "sha256", *, chunk_size: int = 1_048_576) -> str:
    """hashlib.new(algorithm) em blocos; retorna hexdigest."""
def get_size(path: StrPath) -> int:
    """Bytes de um arquivo ou soma recursiva de um diretório."""
def safe_filename(name: str, *, replacement: str = "_", max_length: int = 200) -> str:
    """Substitui <>:"/\\|?* e caracteres de controle por replacement; remove pontos/espaços
    finais; prefixa '_' se o stem (maiúsculo) estiver em WINDOWS_RESERVED_NAMES; trunca
    preservando a extensão; nome vazio → 'arquivo'."""
def unique_path(path: StrPath) -> Path:
    """Se existir, retorna '<stem> (1)<suffix>', '<stem> (2)<suffix>', ... primeiro livre."""
@contextmanager
def temp_dir(prefix: str = "rpa3003_", base_dir: StrPath | None = None) -> Iterator[Path]:
    """tempfile.mkdtemp; remove com delete_dir ao sair (erros de remoção viram WARNING)."""
```

**Exemplo de uso:**

```python
from pathlib import Path

from rpa_3003.utils import filesystem_utils as fs

output: Path = fs.ensure_dir("projects/demo_proj/data/output")
arquivo: Path = fs.wait_for_file(output, "*.xlsx", timeout=120)
destino: Path = fs.move_file(arquivo, output / fs.safe_filename("Relatório 11/2026.xlsx"))
```

#### 8.2.3 `rpa_3003/utils/txt_utils.py`

- **Responsabilidade:** leitura e escrita de arquivos texto com tratamento de encoding.
- **Dependências:** `codecs`, `rpa_3003.utils.filesystem_utils`, `rpa_3003.core`.

```python
from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Final

from rpa_3003.core.config import StrPath

FALLBACK_ENCODINGS: Final[tuple[str, ...]] = ("utf-8", "utf-8-sig", "cp1252", "latin-1")


def detect_encoding(path: StrPath, candidates: Sequence[str] = FALLBACK_ENCODINGS) -> str:
    """BOM UTF-8 → 'utf-8-sig'; BOM UTF-16 LE/BE → 'utf-16'; senão o primeiro candidato que
    decodifica o arquivo inteiro sem erro ('latin-1' sempre decodifica)."""
def read_text(path: StrPath, encoding: str | None = None) -> str:
    """encoding None → detect_encoding. Arquivo inexistente → TextFileError."""
def read_lines(path: StrPath, encoding: str | None = None, *, strip: bool = True,
               skip_empty: bool = False) -> list[str]:
    ...
def write_text(path: StrPath, content: str, *, encoding: str = "utf-8", atomic: bool = True) -> Path:
    ...
def write_lines(path: StrPath, lines: Iterable[str], *, encoding: str = "utf-8",
                atomic: bool = True) -> Path:
    """Une com '\\n' e termina com '\\n'."""
def append_text(path: StrPath, content: str, *, encoding: str = "utf-8") -> Path:
    ...
def replace_in_file(path: StrPath, old: str, new: str, *, count: int = -1,
                    encoding: str | None = None) -> int:
    """Substitui e regrava (atômico) preservando o encoding detectado; retorna nº de substituições."""
```

**Exemplo de uso:**

```python
from rpa_3003.utils import txt_utils

linhas: list[str] = txt_utils.read_lines("data/input/contas.txt", skip_empty=True)
txt_utils.write_lines("data/output/contas_processadas.txt", (l.upper() for l in linhas))
```

#### 8.2.4 `rpa_3003/utils/json_utils.py`

- **Responsabilidade:** serialização/deserialização JSON e acesso a dados aninhados.
- **Dependências:** `json`, `dataclasses`, `decimal`, `enum`, `uuid`, `pydantic`, `rpa_3003.utils.filesystem_utils`, `rpa_3003.utils.txt_utils`.

```python
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from rpa_3003.core.config import StrPath

M = TypeVar("M", bound=BaseModel)


def json_default(value: Any) -> Any:
    """Serializador para json.dumps(default=...): datetime/date/time → isoformat();
    Decimal → str; Path → str(path); Enum → value; UUID → str;
    set/frozenset → sorted list; dataclass → dataclasses.asdict; BaseModel → model_dump(mode='json');
    outros → TypeError."""
def dumps(data: Any, *, indent: int | None = 2, sort_keys: bool = False) -> str:
    """ensure_ascii=False, default=json_default."""
def loads(text: str | bytes) -> Any:
    """json.JSONDecodeError → JsonError com context {'linha', 'coluna'}."""
def read_json(path: StrPath, *, encoding: str = "utf-8-sig") -> Any:
    ...
def write_json(path: StrPath, data: Any, *, indent: int | None = 2, sort_keys: bool = False,
               atomic: bool = True) -> Path:
    """UTF-8 sem BOM, termina com '\\n'."""
def get_by_path(data: Any, path: str, default: Any = None, *, separator: str = ".") -> Any:
    """Segmentos numéricos indexam listas; chave/índice inexistente → default."""
def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Novo dict; dicts aninhados são mesclados recursivamente; demais valores de override vencem."""
def validate_json(data: Any, model: type[M]) -> M:
    """model.model_validate(data); ValidationError → JsonError com os erros formatados."""
```

**Exemplo de uso:**

```python
from pydantic import BaseModel

from rpa_3003.utils import json_utils


class Pedido(BaseModel):
    numero: int
    cliente: str


dados = json_utils.read_json("data/input/pedido.json")
pedido: Pedido = json_utils.validate_json(dados, Pedido)
cidade: str | None = json_utils.get_by_path(dados, "entrega.endereco.cidade")
```

#### 8.2.5 `rpa_3003/utils/csv_utils.py`

- **Responsabilidade:** leitura e escrita de CSV no padrão brasileiro.
- **Dependências:** `csv`, `rpa_3003.utils.filesystem_utils`, `rpa_3003.utils.txt_utils`.

```python
from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from rpa_3003.core.config import StrPath

DEFAULT_DELIMITER: Final[str] = ";"
DEFAULT_ENCODING: Final[str] = "utf-8-sig"


def detect_delimiter(path: StrPath, candidates: str = ";,\t|", *, encoding: str | None = None) -> str:
    """csv.Sniffer sobre os primeiros 8 KiB; falha → candidato mais frequente na 1ª linha;
    nenhum → DEFAULT_DELIMITER."""
def read_csv(path: StrPath, *, delimiter: str = DEFAULT_DELIMITER,
             encoding: str = DEFAULT_ENCODING, strip_values: bool = True) -> list[dict[str, str]]:
    """csv.DictReader; cabeçalhos com strip; linhas totalmente vazias ignoradas;
    cabeçalho duplicado → CsvError."""
def iter_csv(path: StrPath, *, delimiter: str = DEFAULT_DELIMITER,
             encoding: str = DEFAULT_ENCODING) -> Iterator[dict[str, str]]:
    ...
def read_csv_rows(path: StrPath, *, delimiter: str = DEFAULT_DELIMITER,
                  encoding: str = DEFAULT_ENCODING) -> list[list[str]]:
    ...
def write_csv(path: StrPath, rows: Iterable[Mapping[str, Any]], *,
              fieldnames: Sequence[str] | None = None, delimiter: str = DEFAULT_DELIMITER,
              encoding: str = DEFAULT_ENCODING) -> Path:
    """fieldnames None → chaves da 1ª linha na ordem de inserção; chave extra em linhas
    posteriores → CsvError; None vira ''; newline='' no open; quoting=QUOTE_MINIMAL."""
def append_csv(path: StrPath, rows: Iterable[Mapping[str, Any]], *, fieldnames: Sequence[str],
               delimiter: str = DEFAULT_DELIMITER, encoding: str = DEFAULT_ENCODING) -> Path:
    """Escreve cabeçalho apenas se o arquivo não existir ou estiver vazio (BOM só nesse caso)."""
def write_csv_rows(path: StrPath, rows: Iterable[Sequence[Any]], *,
                   delimiter: str = DEFAULT_DELIMITER, encoding: str = DEFAULT_ENCODING) -> Path:
    ...
```

**Exemplo de uso:**

```python
from rpa_3003.utils import csv_utils

registros: list[dict[str, str]] = csv_utils.read_csv("data/input/titulos.csv")
pendentes = [r for r in registros if r["status"] == "PENDENTE"]
csv_utils.write_csv("data/output/pendentes.csv", pendentes)
```

#### 8.2.6 `rpa_3003/utils/archive_utils.py`

- **Responsabilidade:** criação, extração e listagem seguras de ZIP e TAR.
- **Dependências:** `zipfile`, `tarfile`, `rpa_3003.utils.filesystem_utils`.

```python
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Literal, TypeAlias

from rpa_3003.core.config import StrPath

ZipCompression: TypeAlias = Literal["stored", "deflated", "bzip2", "lzma"]
TarCompression: TypeAlias = Literal["", "gz", "bz2", "xz"]


def create_zip(sources: StrPath | Sequence[StrPath], zip_path: StrPath, *,
               compression: ZipCompression = "deflated", base_dir: StrPath | None = None) -> Path:
    """Diretórios são adicionados recursivamente. arcname relativo a base_dir (padrão: pai de cada
    fonte), sempre com '/'. Nomes UTF-8. Arquivo zip_path não é incluído em si mesmo."""
def add_to_zip(zip_path: StrPath, files: Sequence[StrPath], *, arc_dir: str = "") -> Path:
    """Modo 'a'; membro com mesmo nome já existente → ArchiveError."""
def list_zip(zip_path: StrPath, *, metadata_encoding: str | None = None) -> list[str]:
    ...
def extract_zip(zip_path: StrPath, dest_dir: StrPath, *, password: str | None = None,
                members: Sequence[str] | None = None, metadata_encoding: str | None = None
                ) -> list[Path]:
    """Valida cada membro: caminho absoluto, unidade (C:), '..' ou destino resolvido fora de
    dest_dir → UnsafeArchiveError. Senha incorreta → ArchiveError. BadZipFile → ArchiveError.
    Retorna os arquivos extraídos (sem diretórios)."""
def create_tar(sources: StrPath | Sequence[StrPath], tar_path: StrPath, *,
               compression: TarCompression = "gz", base_dir: StrPath | None = None) -> Path:
    ...
def list_tar(tar_path: StrPath) -> list[str]:
    ...
def extract_tar(tar_path: StrPath, dest_dir: StrPath, *,
                members: Sequence[str] | None = None) -> list[Path]:
    """tarfile.extractall(filter='data'); tarfile.FilterError → UnsafeArchiveError."""
def detect_archive_type(path: StrPath) -> Literal["zip", "tar"] | None:
    """zipfile.is_zipfile / tarfile.is_tarfile (conteúdo, não extensão)."""
def extract_archive(path: StrPath, dest_dir: StrPath, *, password: str | None = None) -> list[Path]:
    """Despacha para extract_zip/extract_tar; tipo desconhecido → ArchiveError."""
```

**Exemplo de uso:**

```python
from rpa_3003.utils import archive_utils

zip_path = archive_utils.create_zip("data/output", "data/temp/entrega.zip")
arquivos = archive_utils.extract_archive("data/input/retorno_banco.zip", "data/temp/retorno")
```

#### 8.2.7 `rpa_3003/utils/calendar_utils.py`

- **Responsabilidade:** datas, horários, dias úteis e feriados brasileiros.
- **Dependências:** `datetime`, `zoneinfo`, `tzdata`, `calendar`, `holidays`, `rpa_3003.core.config` (timezone padrão).

```python
from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta
from typing import Final

DEFAULT_DATE_FORMATS: Final[tuple[str, ...]] = ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%Y%m%d")
DEFAULT_DATETIME_FORMATS: Final[tuple[str, ...]] = (
    "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
)
MONTH_NAMES_PT: Final[tuple[str, ...]] = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)
WEEKDAY_NAMES_PT: Final[tuple[str, ...]] = (
    "segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo",
)


def now(tz: str | None = None) -> datetime:
    """datetime aware no fuso `tz` (padrão get_settings().timezone)."""
def today(tz: str | None = None) -> date:
    ...
def format_date(value: date | datetime, fmt: str = "%d/%m/%Y") -> str:
    ...
def parse_date(text: str, formats: Sequence[str] = DEFAULT_DATE_FORMATS) -> date:
    """strip; tenta cada formato; nenhum → DateParseError com os formatos tentados."""
def parse_datetime(text: str, formats: Sequence[str] = DEFAULT_DATETIME_FORMATS,
                   tz: str | None = None) -> datetime:
    """Retorna aware no fuso tz."""
def is_weekend(value: date) -> bool:
    ...
def is_business_day(value: date, holidays: Iterable[date] | None = None) -> bool:
    ...
def add_business_days(value: date, days: int, holidays: Iterable[date] | None = None) -> date:
    """days pode ser negativo; days == 0 retorna value se útil, senão o próximo dia útil."""
def next_business_day(value: date, holidays: Iterable[date] | None = None) -> date:
    """Estritamente posterior."""
def previous_business_day(value: date, holidays: Iterable[date] | None = None) -> date:
    ...
def business_days_between(start: date, end: date, holidays: Iterable[date] | None = None) -> int:
    """Conta dias úteis no intervalo (start, end]; start > end → valor negativo."""
def brazil_holidays(year: int | Iterable[int], state: str | None = None) -> set[date]:
    """holidays.Brazil(years=..., subdiv=state); UF inválida → ConfigError."""
def first_day_of_month(value: date) -> date:
    ...
def last_day_of_month(value: date) -> date:
    ...
def add_months(value: date, months: int) -> date:
    """Ajusta o dia ao último dia do mês destino quando necessário."""
def month_name_pt(month: int) -> str:
    """1..12; fora → ValueError."""
def weekday_name_pt(value: date) -> str:
    ...
def format_duration(seconds: float) -> str:
    """'HH:MM:SS' (arredonda para baixo; horas podem exceder 99)."""
def elapsed_seconds(start: datetime) -> float:
    """(datetime.now(start.tzinfo) - start).total_seconds()."""
```

**Exemplo de uso:**

```python
from datetime import date

from rpa_3003.utils import calendar_utils as cal

feriados = cal.brazil_holidays(2026, state="SP")
vencimento: date = cal.add_business_days(cal.today(), 3, holidays=feriados)
texto: str = f"Vencimento em {cal.format_date(vencimento)} ({cal.weekday_name_pt(vencimento)})"
```

#### 8.2.8 `rpa_3003/utils/crypt_utils.py`

- **Responsabilidade:** criptografia simétrica, derivação de chaves, hash, tokens e DPAPI.
- **Dependências:** `cryptography` (Fernet, PBKDF2HMAC), `hashlib`, `secrets`, `base64`, `pywin32` (`win32crypt`, import tardio).

```python
from __future__ import annotations

from pathlib import Path
from typing import Final, Literal

from rpa_3003.core.config import StrPath

PBKDF2_ITERATIONS: Final[int] = 600_000
MAX_FILE_SIZE_BYTES: Final[int] = 256 * 1024 * 1024  # limite de encrypt_file/decrypt_file


def generate_key() -> bytes:
    """Fernet.generate_key()."""
def generate_salt(nbytes: int = 16) -> bytes:
    ...
def derive_key_from_password(password: str, salt: bytes, *,
                             iterations: int = PBKDF2_ITERATIONS) -> bytes:
    """PBKDF2-HMAC-SHA256, 32 bytes, base64 urlsafe (compatível com Fernet)."""
def encrypt_text(plain: str, key: bytes) -> str:
    """Token Fernet como str ASCII."""
def decrypt_text(token: str, key: bytes) -> str:
    """InvalidToken → CryptoError('Token inválido ou chave incorreta')."""
def encrypt_bytes(data: bytes, key: bytes) -> bytes:
    ...
def decrypt_bytes(token: bytes, key: bytes) -> bytes:
    ...
def encrypt_file(src: StrPath, dst: StrPath, key: bytes) -> Path:
    """Arquivo > MAX_FILE_SIZE_BYTES → CryptoError. Escrita atômica."""
def decrypt_file(src: StrPath, dst: StrPath, key: bytes) -> Path:
    ...
def hash_text(text: str, algorithm: Literal["sha256", "sha512", "md5", "sha1"] = "sha256") -> str:
    ...
def hash_file(path: StrPath, algorithm: str = "sha256") -> str:
    """Delegação a filesystem_utils.file_hash."""
def generate_token(nbytes: int = 32) -> str:
    """secrets.token_urlsafe(nbytes)."""
def constant_time_equals(a: str | bytes, b: str | bytes) -> bool:
    """hmac.compare_digest."""
def dpapi_protect(data: bytes, *, entropy: bytes | None = None,
                  scope: Literal["user", "machine"] = "user") -> bytes:
    """win32crypt.CryptProtectData (flag CRYPTPROTECT_LOCAL_MACHINE se scope='machine').
    Fora de Windows → CryptoError('DPAPI disponível apenas no Windows')."""
def dpapi_unprotect(data: bytes, *, entropy: bytes | None = None) -> bytes:
    ...
```

**Exemplo de uso:**

```python
from rpa_3003.utils import crypt_utils

salt: bytes = crypt_utils.generate_salt()
key: bytes = crypt_utils.derive_key_from_password("frase-secreta", salt)
token: str = crypt_utils.encrypt_text("dado sensível", key)
assert crypt_utils.decrypt_text(token, key) == "dado sensível"
```

#### 8.2.9 `rpa_3003/utils/email_utils.py`

- **Responsabilidade:** **exclusivamente envio** de e-mails via SMTP (texto ou HTML, com anexos). O módulo NÃO DEVE conter leitura de caixa postal (IMAP/POP3), integração com Outlook/COM, MAPI, EWS ou Microsoft Graph.
- **Dependências:** apenas biblioteca padrão — `smtplib`, `ssl`, `email.message`, `email.utils`, `mimetypes`, `string` — e `rpa_3003.core`, `rpa_3003.utils.filesystem_utils`. Nenhuma dependência de `pywin32` neste módulo.

```python
from __future__ import annotations

from dataclasses import dataclass, field
from email.message import EmailMessage as MimeMessage
from pathlib import Path
from typing import Final

from rpa_3003.core.credentials import Credential

DEFAULT_MAX_ATTACHMENTS_MB: Final[float] = 25.0
DEFAULT_SMTP_PORT: Final[int] = 587


@dataclass(slots=True)
class EmailMessage:
    to: list[str]
    subject: str
    body: str
    cc: list[str] = field(default_factory=list)
    bcc: list[str] = field(default_factory=list)
    html: bool = False
    attachments: list[Path] = field(default_factory=list)
    from_addr: str | None = None
    reply_to: str | None = None

    def validate(self, max_attachments_mb: float = DEFAULT_MAX_ATTACHMENTS_MB) -> None:
        """Sem destinatário em to+cc+bcc → EmailError('Ao menos um destinatário deve ser
        informado'); endereço sem '@' (validação por email.utils.parseaddr) → EmailError;
        assunto vazio → EmailError; anexo inexistente → EmailError; soma dos anexos > limite
        → EmailError('Anexos excedem o limite de <n> MB')."""
        ...


@dataclass(frozen=True, slots=True)
class SmtpConfig:
    host: str
    port: int = DEFAULT_SMTP_PORT
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    use_starttls: bool = True
    use_ssl: bool = False
    timeout_s: float = 30.0
    default_from: str | None = None
    max_attachments_mb: float = DEFAULT_MAX_ATTACHMENTS_MB

    def __post_init__(self) -> None:
        """use_ssl e use_starttls simultâneos → ConfigError; host vazio → ConfigError;
        username sem password (ou o inverso) → ConfigError; password registrada com
        register_secret."""
        ...

    @classmethod
    def from_credential(cls, host: str, credential: Credential, **kwargs: object) -> SmtpConfig:
        """Monta a configuração usando username/password de uma Credential do Gerenciador de
        Credenciais (kwargs repassados aos demais campos)."""
        ...


def build_mime_message(message: EmailMessage, *, from_addr: str) -> MimeMessage:
    """Cria email.message.EmailMessage: cabeçalhos From, To, Cc (Bcc NUNCA nos cabeçalhos),
    Reply-To, Subject, Date (email.utils.formatdate(localtime=True)) e Message-ID
    (email.utils.make_msgid); corpo set_content(body, subtype='html' se html senão 'plain',
    charset='utf-8'); cada anexo via add_attachment com MIME de mimetypes.guess_type
    (padrão application/octet-stream) e filename = nome do arquivo."""
    ...


class SmtpEmailSender:
    """Envio SMTP. Uma conexão por chamada de send(), ou reutilizada quando usado como
    gerenciador de contexto (`with SmtpEmailSender(cfg) as s: s.send(m1); s.send(m2)`).

    Conexão: use_ssl → smtplib.SMTP_SSL(host, port, timeout, context=ssl.create_default_context());
    senão smtplib.SMTP(host, port, timeout) + ehlo() + starttls(context=ssl.create_default_context())
    + ehlo() quando use_starttls; login(username, password) quando username informado.
    Envio: send_message(mime, from_addr, to_addrs=to+cc+bcc).
    from_addr = message.from_addr or config.default_from or config.username; nenhum → EmailError.
    Erros: SMTPAuthenticationError → EmailError('Falha de autenticação SMTP para <usuario>@<host>');
    SMTPRecipientsRefused → EmailError com os destinatários recusados; demais SMTPException,
    OSError e ssl.SSLError → EmailError('Falha ao enviar e-mail via <host>:<port>: <erro>').
    Encerramento: quit() em finally (erros no quit são ignorados)."""

    def __init__(self, config: SmtpConfig) -> None: ...
    def __enter__(self) -> SmtpEmailSender: ...
    def __exit__(self, *exc_info: object) -> None: ...
    def send(self, message: EmailMessage) -> None: ...


def render_template(template: str, **values: object) -> str:
    """string.Template(template).substitute(values); variável ausente → EmailError."""
    ...


def send_email(message: EmailMessage, config: SmtpConfig) -> None:
    """Atalho: message.validate(config.max_attachments_mb) e SmtpEmailSender(config).send(message);
    log INFO 'E-mail enviado: assunto=<s> destinatários=<n> anexos=<n>' (sem listar endereços
    em BCC e sem a senha)."""
    ...
```

**Exemplo de uso:**

```python
from pathlib import Path

import global_vars
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils.email_utils import EmailMessage, SmtpConfig, render_template, send_email


def notificar(context: ExecutionContext) -> None:
    cred = global_vars.get_credential("SMTP", context.env)
    config = SmtpConfig.from_credential("smtp.empresa.com.br", cred, default_from="rpa@empresa.com.br")
    corpo: str = render_template("Relatório de ${data} em anexo.", data="24/11/2026")
    mensagem = EmailMessage(to=["financeiro@empresa.com.br"], subject="Conciliação diária",
                            body=corpo, attachments=[Path("data/output/conciliacao.pdf")])
    send_email(mensagem, config)
```

O alias `SMTP` do exemplo deve ser acrescentado pelo projeto em `CREDENTIAL_TARGETS` do `global_vars.py` (ex.: `build_target(PROJECT_NAME, Environment.PRD, "smtp")`). Relay interno sem autenticação (comum em redes corporativas): `SmtpConfig(host="relay.empresa.local", port=25, use_starttls=False, default_from="rpa@empresa.com.br")`.

#### 8.2.10 `rpa_3003/utils/images_utils.py`

- **Responsabilidade:** manipulação de imagens e OCR opcional.
- **Dependências:** `Pillow`, `base64`, `io`, `pytesseract` (opcional, extra `ocr`).

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TypeAlias

from PIL import Image

from rpa_3003.core.config import StrPath

ImageSource: TypeAlias = StrPath | Image.Image


@dataclass(frozen=True, slots=True)
class ImageInfo:
    width: int
    height: int
    format: str | None
    mode: str
    size_bytes: int | None


def open_image(source: ImageSource) -> Image.Image:
    """Caminho → Image.open + load() (libera o arquivo); Image → cópia. Erro → ImageProcessingError."""
def save_image(image: Image.Image, path: StrPath, *, quality: int = 90,
               format: str | None = None) -> Path:
    """JPEG com modo RGBA/P é convertido para RGB; optimize=True."""
def get_image_info(source: ImageSource) -> ImageInfo:
    ...
def resize(source: ImageSource, *, width: int | None = None, height: int | None = None,
           keep_aspect: bool = True) -> Image.Image:
    """Ao menos uma dimensão; LANCZOS."""
def crop(source: ImageSource, box: tuple[int, int, int, int]) -> Image.Image:
    """box = (left, top, right, bottom); fora dos limites → ImageProcessingError."""
def rotate(source: ImageSource, degrees: float, *, expand: bool = True) -> Image.Image:
    ...
def to_grayscale(source: ImageSource) -> Image.Image:
    ...
def convert_format(src: StrPath, target_format: str, dst: StrPath | None = None) -> Path:
    """dst None → mesmo stem com extensão do formato (JPEG → .jpg)."""
def compress_image(src: StrPath, dst: StrPath, *, quality: int = 70,
                   max_size: tuple[int, int] | None = (1920, 1080)) -> Path:
    """thumbnail(max_size) e salva com quality."""
def compare_images(a: ImageSource, b: ImageSource) -> float:
    """Similaridade 0..1 = 1 - (média de ImageChops.difference em L) / 255; b redimensionada ao tamanho de a."""
def to_base64(source: ImageSource, *, format: str = "PNG") -> str:
    ...
def from_base64(data: str) -> Image.Image:
    ...
def ocr_image(source: ImageSource, *, lang: str = "por",
              tesseract_cmd: StrPath | None = None) -> str:
    """Could. pytesseract.image_to_string; pytesseract ausente ou TesseractNotFoundError →
    ImageProcessingError('Tesseract não encontrado. Instale o Tesseract OCR para Windows
    e informe tesseract_cmd ou adicione-o ao PATH')."""
```

**Exemplo de uso:**

```python
from rpa_3003.utils import images_utils

img = images_utils.resize("logs/screenshots/tela.png", width=800)
images_utils.save_image(img, "data/output/tela_reduzida.jpg", quality=80)
```

#### 8.2.11 `rpa_3003/utils/pdf_utils.py`

- **Responsabilidade:** leitura, criação e edição de PDFs.
- **Dependências:** `pypdf`, `pdfplumber`, `reportlab`, `Pillow`, `rpa_3003.utils.images_utils`, `rpa_3003.utils.filesystem_utils`.

```python
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from rpa_3003.core.config import StrPath
from rpa_3003.utils.images_utils import ImageSource

Table = list[list[str | None]]


def get_page_count(path: StrPath, *, password: str | None = None) -> int:
    ...
def get_metadata(path: StrPath, *, password: str | None = None) -> dict[str, str]:
    """Chaves sem '/' inicial (Title, Author, Producer, CreationDate)."""
def extract_text(path: StrPath, *, pages: Sequence[int] | None = None,
                 password: str | None = None) -> str:
    """pypdf; páginas 1-based; páginas unidas por '\\n\\f\\n'. Criptografado sem senha →
    PdfError('PDF protegido por senha'); senha incorreta → PdfError."""
def extract_text_by_page(path: StrPath, *, password: str | None = None) -> list[str]:
    ...
def extract_tables(path: StrPath, *, pages: Sequence[int] | None = None,
                   password: str | None = None) -> list[Table]:
    """pdfplumber page.extract_tables(); tabelas de todas as páginas em ordem."""
def is_scanned(path: StrPath, *, min_chars_per_page: int = 20) -> bool:
    """True se a média de caracteres extraídos por página < min_chars_per_page."""
def merge_pdfs(paths: Sequence[StrPath], output: StrPath) -> Path:
    """Menos de 1 caminho → PdfError."""
def split_pdf(path: StrPath, output_dir: StrPath, *,
              ranges: Sequence[tuple[int, int]] | None = None) -> list[Path]:
    """ranges None → uma página por arquivo '<stem>_p001.pdf'; com ranges (inclusivos, 1-based)
    → '<stem>_p<ini:03d>-<fim:03d>.pdf'."""
def extract_pages(path: StrPath, pages: Sequence[int], output: StrPath) -> Path:
    ...
def rotate_pages(path: StrPath, output: StrPath, degrees: Literal[90, 180, 270, -90],
                 *, pages: Sequence[int] | None = None) -> Path:
    """Valor fora de múltiplos de 90 → PdfError (validação em runtime além do Literal)."""
def encrypt_pdf(path: StrPath, output: StrPath, user_password: str, *,
                owner_password: str | None = None) -> Path:
    """writer.encrypt(user_password, owner_password or user_password, algorithm='AES-256')."""
def decrypt_pdf(path: StrPath, output: StrPath, password: str) -> Path:
    ...
def add_watermark(path: StrPath, output: StrPath, text: str, *, font_size: int = 48,
                  opacity: float = 0.15, angle: float = 45.0) -> Path:
    """Gera overlay com reportlab do tamanho de cada página e aplica page.merge_page."""
def create_pdf_from_text(output: StrPath, text: str | Sequence[str], *, title: str | None = None,
                         font_size: int = 11, page_size: Literal["A4", "LETTER"] = "A4",
                         margin_mm: float = 20.0) -> Path:
    """reportlab SimpleDocTemplate + Paragraph (fonte Helvetica; caracteres pt-BR suportados);
    sequência → um parágrafo por item; quebra de página automática."""
def images_to_pdf(images: Sequence[ImageSource], output: StrPath) -> Path:
    """Pillow save(save_all=True, append_images=...) com conversão para RGB."""
```

**Exemplo de uso:**

```python
from rpa_3003.utils import pdf_utils

texto: str = pdf_utils.extract_text("data/input/extrato.pdf", pages=[1])
tabelas = pdf_utils.extract_tables("data/input/extrato.pdf")
pdf_utils.merge_pdfs(["data/output/a.pdf", "data/output/b.pdf"], "data/output/consolidado.pdf")
```

### 8.3 `bots`

#### 8.3.0 `rpa_3003/bots/__init__.py`

```python
from __future__ import annotations

import importlib
from typing import Any, Final

_LAZY_EXPORTS: Final[dict[str, str]] = {
    "Browser": "rpa_3003.bots.browser_selenium",
    "BrowserOptions": "rpa_3003.bots.browser_selenium",
    "BrowserType": "rpa_3003.bots.browser_selenium",
    "DriverFactory": "rpa_3003.bots.browser_selenium",
    "DesktopBot": "rpa_3003.bots.desktop_bot",
    "Match": "rpa_3003.bots.desktop_bot",
}
__all__ = sorted(_LAZY_EXPORTS)


def __getattr__(name: str) -> Any:
    if name in _LAZY_EXPORTS:
        return getattr(importlib.import_module(_LAZY_EXPORTS[name]), name)
    raise AttributeError(f"module 'rpa_3003.bots' has no attribute {name!r}")
```

#### 8.3.1 `rpa_3003/bots/browser_selenium.py`

- **Responsabilidade:** abstração única de navegador sobre Selenium 4 para Chrome, Edge e Edge em modo IE (RF-022 a RF-030).
- **Dependências:** `selenium>=4.25`, `psutil`, `rpa_3003.core`, `rpa_3003.utils.filesystem_utils`.

```python
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Any, ClassVar, Final, Protocol, Self, TypeAlias

from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement

Locator: TypeAlias = tuple[str, str]   # (By.<estratégia>, valor), ex.: (By.ID, "usuario")

EDGE_DEFAULT_PATHS: Final[tuple[Path, ...]] = (
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
)
DRIVER_EXECUTABLES: Final[dict[str, str]] = {
    "chrome": "chromedriver.exe", "edge": "msedgedriver.exe", "edge_ie": "IEDriverServer.exe",
}
STALE_RETRIES: Final[int] = 3
IE_MODE_CHECKLIST: Final[str] = (
    "Verifique: (1) IEDriverServer.exe 32 bits compatível com o Selenium; "
    "(2) zoom do navegador em 100%; (3) Modo Protegido igual (ativado ou desativado) em todas "
    "as zonas de segurança das Opções da Internet; (4) Microsoft Edge instalado; "
    "(5) em Windows Server, Configuração de Segurança Aprimorada do IE desativada; "
    "(6) chave de registro FEATURE_BFCACHE (iexplore.exe=0) configurada."
)


class BrowserType(StrEnum):
    CHROME = "chrome"
    EDGE = "edge"
    EDGE_IE = "edge_ie"


@dataclass(slots=True)
class BrowserOptions:
    headless: bool = False
    window_size: tuple[int, int] | None = None   # None → maximizar
    page_load_timeout_s: float = 60.0
    default_timeout_s: float = 30.0
    download_dir: Path | None = None
    driver_path: Path | None = None
    binary_path: Path | None = None              # Chrome/Edge: binário; EDGE_IE: msedge.exe
    user_data_dir: Path | None = None
    profile_directory: str | None = None
    arguments: list[str] = field(default_factory=list)
    preferences: dict[str, Any] = field(default_factory=dict)
    accept_insecure_certs: bool = False
    proxy: str | None = None                     # "host:porta"
    screenshot_dir: Path | None = None
    screenshot_on_error: bool = True
    driver_log_path: Path | None = None
    # Exclusivos de EDGE_IE
    ie_initial_url: str | None = None
    ie_ignore_zoom_level: bool = False
    ie_ignore_protected_mode: bool = False
    ie_require_window_focus: bool = False
    ie_ensure_clean_session: bool = True
    ie_attach_timeout_ms: int = 30_000
    ie_file_upload_dialog_timeout_ms: int = 3_000


class DriverBuilder(Protocol):
    def build(self, options: BrowserOptions) -> WebDriver: ...


def resolve_driver_path(executable: str, explicit: Path | None) -> Path | None:
    """RF-028: explicit (deve existir, senão DriverInitializationError) →
    get_settings().drivers_dir / executable (se existir) → None (Selenium Manager)."""
    ...


def find_edge_executable(explicit: Path | None = None) -> Path:
    """explicit (se existir) ou o primeiro de EDGE_DEFAULT_PATHS existente; nenhum →
    DriverInitializationError com os caminhos verificados."""
    ...


class ChromeDriverBuilder:
    def build_options(self, options: BrowserOptions) -> Any:
        """Retorna selenium.webdriver.ChromeOptions (RF-023). Também adiciona
        '--disable-notifications' e '--no-first-run'; preferências do usuário sobrescrevem
        as de download."""
        ...

    def build(self, options: BrowserOptions) -> WebDriver: ...


class EdgeDriverBuilder:
    def build_options(self, options: BrowserOptions) -> Any:
        """selenium.webdriver.EdgeOptions com as mesmas regras do Chrome."""
        ...

    def build(self, options: BrowserOptions) -> WebDriver: ...


class EdgeIEModeDriverBuilder:
    def build_options(self, options: BrowserOptions) -> Any:
        """selenium.webdriver.IeOptions (RF-025): attach_to_edge_chrome=True,
        edge_executable_path=str(find_edge_executable(binary_path)), ignore_zoom_level,
        ignore_protected_mode_settings, require_window_focus, ensure_clean_session,
        initial_browser_url, browser_attach_timeout, file_upload_dialog_timeout.
        headless=True → ConfigError('O modo IE não suporta headless')."""
        ...

    def build(self, options: BrowserOptions) -> WebDriver:
        """Qualquer exceção de inicialização → DriverInitializationError cuja mensagem termina
        com IE_MODE_CHECKLIST."""
        ...


class DriverFactory:
    _registry: ClassVar[dict[str, DriverBuilder]] = {
        BrowserType.CHROME.value: ChromeDriverBuilder(),
        BrowserType.EDGE.value: EdgeDriverBuilder(),
        BrowserType.EDGE_IE.value: EdgeIEModeDriverBuilder(),
    }

    @classmethod
    def register(cls, name: str, builder: DriverBuilder, *, override: bool = False) -> None:
        """Nome normalizado para minúsculas; existente sem override → ConfigError."""
        ...

    @classmethod
    def unregister(cls, name: str) -> None: ...

    @classmethod
    def available(cls) -> list[str]:
        """Nomes registrados ordenados."""
        ...

    @classmethod
    def create(cls, browser_type: BrowserType | str, options: BrowserOptions) -> WebDriver:
        """Nome não registrado → BrowserNotSupportedError `Navegador '<n>' não suportado.
        Disponíveis: <lista>`. Após build: driver.implicitly_wait(0),
        set_page_load_timeout(options.page_load_timeout_s), window_size/maximize
        (exceto headless)."""
        ...


class Browser:
    """Facade sobre WebDriver. Não inicia o driver no __init__ (inicialização tardia)."""

    def __init__(self, browser_type: BrowserType | str = BrowserType.CHROME,
                 options: BrowserOptions | None = None) -> None: ...

    # Ciclo de vida
    def start(self) -> Self:
        """Cria o driver via DriverFactory; já iniciado → retorna self. Log INFO
        'Navegador iniciado: <tipo> (headless=<bool>)'."""
        ...
    def quit(self) -> None:
        """RF-030; log INFO 'Navegador encerrado'."""
        ...
    def __enter__(self) -> Self:
        """Chama start()."""
        ...
    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: TracebackType | None) -> None:
        """Chama quit(); nunca suprime a exceção."""
        ...

    @property
    def driver(self) -> WebDriver: ...
    @property
    def is_running(self) -> bool: ...
    @property
    def browser_type(self) -> str: ...
    @property
    def options(self) -> BrowserOptions: ...
    @property
    def current_url(self) -> str: ...
    @property
    def title(self) -> str: ...

    # Navegação
    def open(self, url: str, *, wait_for: Locator | None = None, timeout: float | None = None) -> None:
        """driver.get(url); wait_page_loaded(); se wait_for, wait_visible(wait_for)."""
        ...
    def refresh(self) -> None: ...
    def back(self) -> None: ...
    def wait_page_loaded(self, timeout: float | None = None) -> None:
        """document.readyState == 'complete'; timeout → BrowserTimeoutError."""
        ...
    def wait_url_contains(self, fragment: str, timeout: float | None = None) -> None: ...

    # Elementos
    def find(self, locator: Locator, *, timeout: float | None = None,
             visible: bool = False) -> WebElement:
        """presence_of_element_located (ou visibility_of_element_located se visible).
        TimeoutException → ElementNotFoundError `Elemento <locator> não encontrado em
        <timeout>s` (+ ' | screenshot: <caminho>' quando capturado)."""
        ...
    def find_all(self, locator: Locator, *, timeout: float | None = None,
                 min_count: int = 1) -> list[WebElement]:
        """Aguarda até haver min_count elementos; min_count=0 retorna imediatamente a lista atual."""
        ...
    def exists(self, locator: Locator, *, timeout: float = 0.0) -> bool: ...
    def wait_visible(self, locator: Locator, timeout: float | None = None) -> WebElement: ...
    def wait_clickable(self, locator: Locator, timeout: float | None = None) -> WebElement: ...
    def wait_invisible(self, locator: Locator, timeout: float | None = None) -> None:
        """invisibility_of_element_located; timeout → BrowserTimeoutError."""
        ...

    # Interações
    def click(self, target: Locator | WebElement, *, timeout: float | None = None,
              js_fallback: bool = True) -> None: ...
    def double_click(self, target: Locator | WebElement, *, timeout: float | None = None) -> None: ...
    def hover(self, target: Locator | WebElement, *, timeout: float | None = None) -> None: ...
    def type_text(self, target: Locator | WebElement, text: str, *, clear: bool = True,
                  press_enter: bool = False, sensitive: bool = False,
                  timeout: float | None = None) -> None:
        """clear() seguido de Ctrl+A/Delete quando o valor persistir; send_keys(text);
        Keys.ENTER se press_enter. Log DEBUG 'Digitando em <locator>: <texto ou ****>'."""
        ...
    def select_option(self, target: Locator | WebElement, *, text: str | None = None,
                      value: str | None = None, index: int | None = None,
                      timeout: float | None = None) -> None:
        """Exatamente um de text/value/index, senão ValueError. Usa selenium Select."""
        ...
    def get_text(self, target: Locator | WebElement, *, timeout: float | None = None) -> str:
        """element.text com strip."""
        ...
    def get_attribute(self, target: Locator | WebElement, name: str, *,
                      timeout: float | None = None) -> str | None: ...
    def upload_file(self, target: Locator | WebElement, file_path: Path) -> None:
        """send_keys(str(file_path.resolve())); arquivo inexistente → FileOperationError."""
        ...

    # Frames, janelas e alertas
    def switch_to_frame(self, frame: Locator | int | str, *, timeout: float | None = None) -> None:
        """frame_to_be_available_and_switch_to_it."""
        ...
    def switch_to_default_content(self) -> None: ...
    def switch_to_window(self, *, title: str | None = None, url_contains: str | None = None,
                         index: int | None = None, timeout: float | None = None) -> str:
        """Exatamente um critério; aguarda até timeout a janela aparecer (polling 0,5 s);
        retorna o handle. Não encontrada → BrowserTimeoutError."""
        ...
    def new_tab(self, url: str | None = None) -> str: ...
    def close_current_tab(self) -> None:
        """Fecha a aba e muda para a última restante."""
        ...
    def handle_alert(self, *, accept: bool = True, text: str | None = None,
                     timeout: float | None = None) -> str:
        """Aguarda alert_is_present; envia text (prompt); aceita/rejeita; retorna o texto do alerta."""
        ...

    # Utilidades
    def execute_script(self, script: str, *args: Any) -> Any: ...
    def screenshot(self, path: Path | str | None = None) -> Path:
        """path None → <screenshot_dir ou CWD>/<AAAAMMDD-HHMMSS>.png."""
        ...
    def wait_download(self, pattern: str = "*", *, timeout: float = 120.0) -> Path:
        """RF-027; considera apenas arquivos com st_mtime posterior ao início da chamada
        (delegando a filesystem_utils.wait_for_file com newer_than). Timeout → DownloadTimeoutError."""
        ...
    def get_cookies(self) -> list[dict[str, Any]]: ...
    def add_cookie(self, cookie: dict[str, Any]) -> None: ...

    # Interno (testável)
    def _with_stale_retry(self, action: Callable[[], Any]) -> Any:
        """Executa action até STALE_RETRIES vezes em StaleElementReferenceException."""
        ...
    def _resolve(self, target: Locator | WebElement, timeout: float | None, *,
                 clickable: bool = False) -> WebElement: ...
    def _capture_error_screenshot(self) -> Path | None:
        """Somente se screenshot_on_error e screenshot_dir; nome '<AAAAMMDD-HHMMSS>_erro.png';
        falhas ao capturar são registradas em WARNING e retornam None."""
        ...
```

**Exemplo de uso:**

```python
from pathlib import Path

from selenium.webdriver.common.by import By

from rpa_3003.bots.browser_selenium import Browser, BrowserOptions, BrowserType

opcoes = BrowserOptions(download_dir=Path("data/temp"), screenshot_dir=Path("logs/screenshots"))
with Browser(BrowserType.EDGE, opcoes) as browser:
    browser.open("https://portal.empresa.com.br", wait_for=(By.ID, "usuario"))
    browser.type_text((By.ID, "usuario"), "ana")
    browser.type_text((By.ID, "senha"), "segredo", sensitive=True)
    browser.click((By.CSS_SELECTOR, "button[type=submit]"))
    browser.click((By.LINK_TEXT, "Exportar CSV"))
    arquivo: Path = browser.wait_download("*.csv", timeout=90)
```

#### 8.3.2 `rpa_3003/bots/desktop_bot.py`

- **Responsabilidade:** automação GUI de aplicações desktop (RF-031 a RF-033).
- **Dependências:** `pyautogui`, `opencv-python` (usado pelo pyautogui para `confidence`), `pywinauto`, `pyperclip`, `Pillow`, `psutil`, `ctypes`, `rpa_3003.core`, `rpa_3003.utils.filesystem_utils`. Imports de `pyautogui` e `pywinauto` são feitos no `__init__` do `DesktopBot` (ADR-10).

```python
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any, Final, Literal, Self

from PIL import Image

from rpa_3003.core.config import StrPath

MouseButton = Literal["left", "right", "middle"]
POLL_INTERVAL_S: Final[float] = 0.25


@dataclass(frozen=True, slots=True)
class Match:
    left: int
    top: int
    width: int
    height: int

    @property
    def center(self) -> tuple[int, int]:
        """(left + width // 2, top + height // 2)."""
        ...


class DesktopBot:
    def __init__(self, *, images_dir: StrPath | None = None, default_timeout_s: float = 10.0,
                 default_confidence: float = 0.9, action_pause_s: float = 0.1,
                 failsafe: bool = True, backend: Literal["uia", "win32"] = "uia") -> None:
        """Ativa DPI awareness (ctypes.windll.shcore.SetProcessDpiAwareness(2); em falha,
        user32.SetProcessDPIAware()); define pyautogui.PAUSE = action_pause_s e
        pyautogui.FAILSAFE = failsafe. Fora de Windows → DesktopError."""
        ...

    def __enter__(self) -> Self: ...
    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: TracebackType | None) -> None: ...

    # Visão computacional
    def find_image(self, image: StrPath, *, confidence: float | None = None,
                   region: tuple[int, int, int, int] | None = None, grayscale: bool = False,
                   timeout: float = 0.0) -> Match | None:
        """Resolve caminho relativo em images_dir; arquivo inexistente → FileOperationError;
        polling a cada POLL_INTERVAL_S até timeout; trata ImageNotFoundException e None como
        'não encontrado'."""
        ...
    def wait_image(self, image: StrPath, *, confidence: float | None = None,
                   region: tuple[int, int, int, int] | None = None, grayscale: bool = False,
                   timeout: float | None = None) -> Match:
        """Como find_image com timeout padrão; não encontrada → ImageNotFoundError
        `Imagem '<arquivo>' não encontrada na tela (confidence=<c>, timeout=<t>s)`."""
        ...
    def wait_image_vanish(self, image: StrPath, *, confidence: float | None = None,
                          timeout: float | None = None) -> None:
        """Ainda visível no timeout → DesktopError."""
        ...
    def exists(self, image: StrPath, *, confidence: float | None = None,
               timeout: float = 0.0) -> bool: ...
    def click_image(self, image: StrPath, *, offset: tuple[int, int] = (0, 0),
                    button: MouseButton = "left", clicks: int = 1,
                    confidence: float | None = None, timeout: float | None = None) -> Match:
        """wait_image e clique em center + offset."""
        ...

    # Mouse
    def click(self, x: int, y: int, *, button: MouseButton = "left", clicks: int = 1) -> None: ...
    def double_click(self, x: int, y: int) -> None: ...
    def right_click(self, x: int, y: int) -> None: ...
    def move_to(self, x: int, y: int, *, duration_s: float = 0.0) -> None: ...
    def drag_to(self, x: int, y: int, *, duration_s: float = 0.3,
                button: MouseButton = "left") -> None: ...
    def scroll(self, clicks: int, *, x: int | None = None, y: int | None = None) -> None:
        """Positivo = para cima."""
        ...

    # Teclado
    def type_text(self, text: str, *, interval_s: float = 0.02,
                  use_clipboard: bool | None = None, sensitive: bool = False) -> None:
        """RF-032: use_clipboard None → automático (True se algum caractere não ASCII)."""
        ...
    def press(self, key: str, *, presses: int = 1, interval_s: float = 0.05) -> None: ...
    def hotkey(self, *keys: str) -> None: ...

    # Tela
    def screenshot(self, path: StrPath | None = None, *,
                   region: tuple[int, int, int, int] | None = None) -> Path | Image.Image:
        """path informado → salva PNG e retorna Path; senão retorna Image."""
        ...
    def screen_size(self) -> tuple[int, int]: ...

    # Área de transferência
    def get_clipboard(self) -> str: ...
    def set_clipboard(self, text: str) -> None: ...

    # Janelas e processos (pywinauto)
    def start_application(self, path: StrPath, *, args: Sequence[str] = (),
                          title_re: str | None = None, timeout: float = 30.0,
                          work_dir: StrPath | None = None) -> Any:
        """Application(backend).start(cmd_line, work_dir); se title_re, retorna wait_window(title_re).
        Executável inexistente → FileOperationError. Retorno: pywinauto WindowSpecification
        (ou Application quando title_re é None)."""
        ...
    def wait_window(self, title_re: str, *, timeout: float = 30.0) -> Any:
        """Desktop(backend).window(title_re=...).wait('exists visible', timeout);
        timeout → WindowNotFoundError `Janela '<regex>' não encontrada em <t>s`."""
        ...
    def connect_window(self, title_re: str, *, timeout: float = 10.0) -> Any:
        """Application(backend).connect(title_re=..., timeout=...) e retorna a janela principal."""
        ...
    def activate_window(self, title_re: str, *, timeout: float = 10.0) -> None:
        """wait_window + restore se minimizada + set_focus."""
        ...
    def close_window(self, title_re: str, *, timeout: float = 10.0) -> None: ...
    def window_exists(self, title_re: str) -> bool: ...
    def kill_process(self, pid: int, *, include_children: bool = True,
                     timeout: float = 5.0) -> None:
        """psutil: terminate → wait(timeout) → kill. Processo inexistente → sem erro."""
        ...
```

**Exemplo de uso:**

```python
from pathlib import Path

from rpa_3003.bots.desktop_bot import DesktopBot

bot = DesktopBot(images_dir=Path("data/input/images"))
janela = bot.start_application(Path(r"C:\ERP\erp.exe"), title_re=".*ERP Login.*")
bot.click_image("campo_usuario.png", offset=(80, 0))
bot.type_text("usuário.teste")
bot.hotkey("ctrl", "s")
bot.wait_image("msg_sucesso.png", timeout=20)
```

### 8.4 `templates`

#### 8.4.1 `rpa_3003/templates/__init__.py`

```python
from rpa_3003.templates.scaffold import (
    TemplateInfo,
    build_template_variables,
    get_template,
    list_templates,
    render_project,
)

__all__ = ["TemplateInfo", "build_template_variables", "get_template", "list_templates", "render_project"]
```

#### 8.4.2 `rpa_3003/templates/scaffold.py`

- **Responsabilidade:** descobrir templates empacotados e gerar projetos de forma transacional (RF-044, RF-052).
- **Dependências:** `importlib.resources`, `string`, `json`, `shutil`, `datetime`, `getpass`, `rpa_3003` (versão), `rpa_3003.core`.

```python
from __future__ import annotations

from dataclasses import dataclass
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Final

from rpa_3003.core.config import StrPath

TEMPLATE_SUFFIX: Final[str] = ".tpl"
MANIFEST_NAME: Final[str] = "template.json"
IGNORED_NAMES: Final[frozenset[str]] = frozenset({MANIFEST_NAME, "__pycache__", ".DS_Store"})


@dataclass(frozen=True, slots=True)
class TemplateInfo:
    name: str
    description: str
    version: str
    runtime_dirs: tuple[str, ...]
    root: Traversable


def list_templates() -> list[TemplateInfo]:
    """Subdiretórios de importlib.resources.files('rpa_3003.templates') que contêm template.json,
    ordenados por nome. Manifesto inválido → ConfigError."""
    ...


def get_template(name: str) -> TemplateInfo:
    """Inexistente → TemplateNotFoundError `Template '<n>' não encontrado. Disponíveis: <lista>`."""
    ...


def build_template_variables(project_name: str) -> dict[str, str]:
    """{'project_name': nome, 'project_title': nome.replace('_', ' ').title(),
        'created_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'framework_version': rpa_3003.__version__, 'author': resolve_user()}."""
    ...


def render_project(project_name: str, *, template: str = "example",
                   projects_dir: StrPath | None = None) -> Path:
    """1. validate_project_name; 2. destino = resolve_projects_dir(projects_dir) / nome; existente
    → ProjectAlreadyExistsError; 3. staging = destino.parent / f'.{nome}.tmp-<token>';
    4. percorre o template recursivamente: ignora IGNORED_NAMES; '.tpl' → render com
    string.Template.substitute (KeyError → ConfigError 'Variável de template ausente:
    <nome> em <arquivo>'), grava UTF-8 '\\n' sem o sufixo; demais → cópia binária;
    5. cria runtime_dirs com '.gitkeep'; 6. os.replace(staging, destino);
    7. em qualquer erro remove staging; OSError é convertido em ConfigError('Falha ao criar
    projeto: <erro>') e RPA3003Error é relançada. Retorna destino absoluto."""
    ...
```

**Exemplo de uso:**

```python
from pathlib import Path

from rpa_3003.templates import render_project

projeto: Path = render_project("conciliacao_bancaria", projects_dir="projects")
```

#### 8.4.3 `rpa_3003/templates/example/`

Conteúdo integral especificado em §11.

### 8.5 Diretórios `projects/` e `tests/`

- **`projects/`:** contém somente `.gitkeep` no repositório do framework. Projetos reais podem ser versionados em repositórios próprios, clonados dentro de `projects/`.
- **`tests/`:** estrutura e regras em §12.

### 8.6 Arquivos de distribuição

#### 8.6.1 `requirements.txt`

```text
loguru>=0.7.2,<0.8
selenium>=4.25,<5
pydantic>=2.8,<3
pydantic-settings>=2.4,<3
psutil>=6.0
pywin32>=306; sys_platform == "win32"
pywinauto>=0.6.8; sys_platform == "win32"
pyautogui>=0.9.54
opencv-python>=4.10
pyperclip>=1.9
Pillow>=10.4
pypdf>=5.0
pdfplumber>=0.11
reportlab>=4.2
cryptography>=43.0
holidays>=0.58
tzdata>=2024.1
```

#### 8.6.2 `requirements-dev.txt`

```text
-r requirements.txt
pytest>=8.3
pytest-cov>=5.0
pytest-mock>=3.14
pytest-timeout>=2.3
freezegun>=1.5
mypy>=1.11
ruff>=0.6
types-pywin32>=306; sys_platform == "win32"
types-pyautogui>=0.9
build>=1.2
```

#### 8.6.3 `setup.py`

```python
"""Empacotamento do rpa_3003."""
from __future__ import annotations

import re
from pathlib import Path

from setuptools import find_packages, setup

ROOT = Path(__file__).parent


def read_version() -> str:
    """Lê __version__ de rpa_3003/__init__.py via regex (sem importar o pacote)."""
    text = (ROOT / "rpa_3003" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__: Final\[str\] = "([^"]+)"', text, re.MULTILINE)
    if match is None:
        raise RuntimeError("Versão não encontrada em rpa_3003/__init__.py")
    return match.group(1)


def read_requirements(name: str) -> list[str]:
    lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith(("#", "-r"))]


setup(
    name="rpa-3003",
    version=read_version(),
    description="Framework RPA padronizado para automações Python em Windows",
    long_description=(ROOT / "README.md").read_text(encoding="utf-8"),
    long_description_content_type="text/markdown",
    python_requires=">=3.12",
    packages=find_packages(exclude=["tests", "tests.*", "projects", "projects.*"]),
    include_package_data=True,
    package_data={"rpa_3003": ["templates/**/*", "templates/**/.*"]},
    install_requires=read_requirements("requirements.txt"),
    extras_require={
        "dev": read_requirements("requirements-dev.txt"),
        "ocr": ["pytesseract>=0.3.13"],
        "test": ["pytest>=8.3", "pytest-mock>=3.14"],
    },
    entry_points={"console_scripts": ["rpa3003=rpa_3003.cli:main"]},
    classifiers=[
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Operating System :: Microsoft :: Windows",
    ],
)
```

#### 8.6.4 `README.md` do framework

Seções obrigatórias, nesta ordem: **1.** Visão geral · **2.** Requisitos (Windows, Python 3.12+, navegadores) · **3.** Instalação (`python -m venv .venv`, `.venv\Scripts\activate`, `pip install -e .[dev]`, `python .venv\Scripts\pywin32_postinstall.py -install` quando necessário) · **4.** Quickstart (`rpa3003 create`, `rpa3003 run`) · **5.** Referência do CLI (tabela de §9) · **6.** Estrutura de um projeto, contrato dos steps e testes do projeto (`tests/`, fixtures, `rpa3003 test`) · **7.** Ambientes dev/prd e promoção de código com `rpa3003 deploy` (incluindo restauração manual de um backup de `.deploy_backups/`) · **8.** Credenciais (cadastro com `rpa3003 cred set`, conta de serviço) · **9.** Logging (formato, local, retenção) · **10.** Navegadores e checklist do modo IE (texto de `IE_MODE_CHECKLIST`) · **11.** Automação desktop (requisitos de sessão desbloqueada e DPI) · **12.** Utilitários (um exemplo por módulo) · **13.** Agendamento no Agendador de Tarefas · **14.** Como estender (§7.6) · **15.** Códigos de saída.

#### 8.6.5 `pyproject.toml`

```toml
[build-system]
requires = ["setuptools>=69", "wheel"]
build-backend = "setuptools.build_meta"

[tool.pytest.ini_options]
minversion = "8.0"
testpaths = ["tests"]
norecursedirs = ["projects", ".*", "build", "dist", "*.egg-info"]
addopts = "-ra --strict-markers -m 'not integration and not gui' --cov=rpa_3003 --cov-report=term-missing --cov-fail-under=85"
markers = [
    "integration: requer navegador real ou serviços externos",
    "gui: requer sessão de desktop interativa",
    "windows: requer Windows",
    "performance: medições de tempo",
]
timeout = 120

[tool.coverage.run]
branch = true
source = ["rpa_3003"]
omit = ["rpa_3003/templates/example/*"]

[tool.mypy]
python_version = "3.12"
strict = true
packages = ["rpa_3003"]

[[tool.mypy.overrides]]
module = ["pywinauto.*", "pyperclip.*", "pdfplumber.*", "reportlab.*", "holidays.*", "win32cred", "win32crypt", "pywintypes", "pytesseract.*", "cv2.*"]
ignore_missing_imports = true

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "W", "I", "N", "UP", "B", "S", "SIM", "PTH", "RUF", "ANN"]
ignore = ["S101"]

[tool.ruff.lint.per-file-ignores]
"tests/**" = ["S", "ANN"]
```

#### 8.6.6 `.gitignore`

```text
__pycache__/
*.py[cod]
.venv/
build/
dist/
*.egg-info/
.coverage
htmlcov/
.mypy_cache/
.ruff_cache/
.pytest_cache/
projects/*/logs/*
projects/*/data/**/*
!projects/**/.gitkeep
projects/*/.rpa3003_*.lock
projects/*/.deploy_backups/
projects/*/workflows/.prd_staging_*/
```

---

## 9. Especificação do CLI

### 9.1 Invocação

- Executável: `rpa3003` (console script) ou `python -m rpa_3003`.
- Programa: `prog="rpa3003"`, descrição `Framework RPA rpa_3003`.
- Opções globais: `-h/--help`, `--version` (imprime `rpa3003 <__version__>`).
- Saída normal em `stdout`; mensagens de erro (`Erro: ...`) em `stderr`.
- O CLI chama `LoggerFactory.instance().bootstrap()` (somente console) antes de executar o handler.

### 9.2 Comandos

| Comando | Argumentos e flags | Comportamento | Códigos de saída |
|---|---|---|---|
| `create <nome>` | `--template NOME` (padrão `example`) · `--projects-dir DIR` | `render_project(...)`; imprime `Projeto '<nome>' criado em <caminho>`, a árvore (diretórios e arquivos, ordenados) e `Próximo passo: rpa3003 run <nome> --env dev` | `0` sucesso · `4` nome inválido, projeto existente, template inexistente ou falha de renderização |
| `run <nome>` | `--env {dev,prd}` (sem padrão no parser; ausente → regra P-09 aplicada pelo `run_project`) · `--user USER` · `--log-level NIVEL` · `--allow-concurrent` · `--projects-dir DIR` · `-- <args extras>` | Resolve raiz; valida a estrutura só do ambiente efetivo, `validate_project_structure(root, env=<--env ou RPA3003_ENV ou dev>)`, para que um step novo ainda não implantado em `prd` não bloqueie a execução em `dev` (problemas → imprime e retorna `4`); `subprocess.run(cmd, cwd=root, env=os.environ \| {"PYTHONIOENCODING": "utf-8"})` com `cmd = [sys.executable, "-X", "utf8", str(root / "main.py"), *flags, *("--", *extras) if extras]`; não captura saída (herda o console); retorna `returncode` | Código do subprocesso (`0`, `1`, `2`, `3`, `4`, `5`, `130`) · `4` projeto inexistente/inválido |
| `deploy <nome>` | `--dry-run` · `--prune` · `--no-backup` · `--yes` · `--user USER` · `--projects-dir DIR` | Resolve a raiz; configura `setup_logging(root/"logs", user=..., file_prefix=<nome>)` para auditoria; `plan_deploy(root, prune=...)`. Sem alterações → `Nenhuma alteração para implantar: workflows/prd já está igual a workflows/dev.` Com alterações → imprime `Plano de deploy dev → prd do projeto '<nome>':` e uma linha por arquivo pendente ou mantido: `  + <caminho>` (adicionado), `  ~ <caminho>` (modificado), `  - <caminho>` (removido), `  = <caminho> (somente em prd; use --prune para remover)` (mantido), seguidas do resumo `plan.summary()`. `--dry-run` → `Simulação (--dry-run): nenhuma alteração aplicada.` Sem `--yes`: se `sys.stdin.isatty()` for falso → `Erro: confirmação necessária; use --yes em execuções não interativas` e `2`; senão pergunta `Aplicar <n> alteração(ões) em workflows/prd do projeto '<nome>'? [s/N]: ` (diferente de `s`/`S` → `Deploy cancelado.`). Confirmado → `apply_deploy(plan, backup=not no_backup, user=...)` e `Deploy concluído: <resumo>. Backup: <caminho ou 'não gerado (--no-backup)'>` | `0` sucesso, sem alterações, simulação ou cancelado · `1` `DeployError` (com rollback) · `2` confirmação ausente em modo não interativo · `4` projeto inexistente ou `dev` inválido · `5` execução em `prd` em andamento |
| `test <nome>` | `--env {dev,prd}` (padrão `dev`) · `--projects-dir DIR` · `-- <argumentos do pytest>` | Resolve a raiz; sem `tests/` → `Projeto '<nome>' não possui a pasta tests/` e `4`; `importlib.util.find_spec("pytest") is None` → `Erro: pytest não instalado. Instale com: pip install "rpa-3003[test]"` e `4`. Imprime `Executando testes do projeto '<nome>' (env=<env>)` e chama `subprocess.run([sys.executable, "-X", "utf8", "-m", "pytest", str(root / "tests"), *extras], cwd=root, env=os.environ \| {"RPA3003_ENV": env, "PYTHONIOENCODING": "utf-8"})`, herdando o console. Argumentos após `--` vão direto ao pytest (arquivo ou teste específico, `-k`, `-m`, `-x`, `-vv`) | Código do pytest repassado: `0` todos passaram · `1` falhas · `2` interrompido · `3` erro interno · `4` uso incorreto do pytest · `5` nenhum teste coletado; antes de chamar o pytest: `4` projeto inexistente, sem `tests/` ou pytest ausente |
| `list` | `--projects-dir DIR` | Tabela `NOME  STATUS` com `válido`/`inválido (<n> problemas)`; sem projetos → `Nenhum projeto encontrado em <caminho>` | `0` |
| `validate <nome>` | `--env {dev,prd}` (opcional; ausente → valida os dois ambientes) · `--projects-dir DIR` | `validate_project_structure(root, env=...)`; `Projeto '<nome>' válido.` ou `Projeto '<nome>' inválido:` seguido de `- <problema>` por linha | `0` válido · `4` inválido ou inexistente |
| `templates` | — | Uma linha por template: `<nome> — <descrição> (v<versão>)` | `0` |
| `cred set <target>` | `--username USER` (obrigatório) · `--password-stdin` · `--provider {windows,env,memory}` | Lê senha (prompt `Senha: ` via `getpass`, depois `Confirme a senha: `; divergência → `Erro: As senhas não conferem` e `4`; senha vazia → `4`); grava; imprime `Credencial '<target>' gravada para o usuário '<username>'` | `0` · `4` |
| `cred check <target>` | `--provider ...` | `Credencial encontrada: usuário=<username>` | `0` encontrada · `4` não encontrada |
| `cred delete <target>` | `--yes` · `--provider ...` | Sem `--yes`: pergunta `Remover a credencial '<target>'? [s/N]: `; resposta diferente de `s`/`S` → `Operação cancelada.` e `0` | `0` · `4` inexistente |

Observações:
- Na conversão de `run`, as flags são repassadas somente quando informadas: `--env`, `--user`, `--log-level`, `--allow-concurrent`.
- `--projects-dir` tem precedência sobre `RPA3003_PROJECTS_DIR`, que tem precedência sobre `projects` relativo ao CWD.
- O CLI nunca aceita senha como argumento.
- `test` não altera o projeto: contexto, logs e `data/` dos testes ficam em diretórios temporários do pytest (RF-057). Os códigos de saída de `test` seguem a convenção do **pytest**, e não a tabela de §9.4.
- `deploy` tem direção fixa `dev → prd`; não há flag para inverter a direção nem para escolher outros ambientes.
- `deploy` não executa o robô; recomenda-se `rpa3003 run <nome> --env dev` antes e `rpa3003 validate <nome>` depois (o próprio deploy já valida a estrutura).

### 9.3 Exemplos de invocação

```powershell
# Criar projeto com o template padrão
rpa3003 create conciliacao_bancaria

# Criar em outro diretório de projetos
rpa3003 create cobranca_mensal --projects-dir D:\rpa\projects

# Executar em desenvolvimento (padrão) e em produção
rpa3003 run conciliacao_bancaria
rpa3003 run conciliacao_bancaria --env prd

# Executar com usuário de log explícito, nível DEBUG e argumentos extras para os steps
rpa3003 run conciliacao_bancaria --env dev --user robo01 --log-level DEBUG -- --data-ref 2026-11

# Promover dev → prd: simular, aplicar com confirmação, aplicar sem perguntar (CI/agendado) e remover arquivos só de prd
rpa3003 deploy conciliacao_bancaria --dry-run
rpa3003 deploy conciliacao_bancaria
rpa3003 deploy conciliacao_bancaria --yes --user ana
rpa3003 deploy conciliacao_bancaria --prune --yes

# Testes do projeto: todos (dev), contra prd, um arquivo, um teste e por palavra-chave
rpa3003 test conciliacao_bancaria
rpa3003 test conciliacao_bancaria --env prd
rpa3003 test conciliacao_bancaria -- tests/test_steps.py
rpa3003 test conciliacao_bancaria -- tests/test_steps.py::test_execute_task_generates_report -vv
rpa3003 test conciliacao_bancaria -- -k credencial
rpa3003 test conciliacao_bancaria -- -m integration

# Listar, validar e ver templates
rpa3003 list
rpa3003 validate conciliacao_bancaria
rpa3003 templates

# Credenciais (executar logado com a conta que rodará o robô)
rpa3003 cred set rpa3003/conciliacao_bancaria/prd/portal_banco --username usuario_banco
rpa3003 cred check rpa3003/conciliacao_bancaria/prd/portal_banco
rpa3003 cred delete rpa3003/conciliacao_bancaria/prd/portal_banco --yes

# Execução direta (equivalente ao run, usada pelo Agendador de Tarefas se preferível)
cd projects\conciliacao_bancaria
python main.py --env prd
```

### 9.4 Códigos de saída

| Código | Significado | Origem |
|---|---|---|
| `0` | Sucesso | `RunStatus.SUCCESS`; comandos concluídos |
| `1` | Erro de sistema/inesperado | `RunStatus.SYSTEM_ERROR`; `RPASystemError` (incluindo `DeployError`) e exceções não classificadas |
| `2` | Uso incorreto do CLI / argumentos inválidos | `argparse` (inclui `--env` inválido) |
| `3` | Erro de negócio | `RunStatus.BUSINESS_ERROR` (`BusinessError`) |
| `4` | Configuração, estrutura, template ou credencial | `ConfigError`, `CredentialError`, `StepLoadError`, `RunStatus.CONFIG_ERROR` |
| `5` | Projeto já em execução (inclusive `deploy` com execução em `prd` em andamento) | `ProjectLockedError` |
| `130` | Interrompido pelo usuário | `KeyboardInterrupt` |

### 9.5 Exemplo de teste do CLI

```python
from pathlib import Path

import pytest

from rpa_3003.cli import main


def test_create_and_validate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["create", "demo_proj", "--projects-dir", str(tmp_path)]) == 0
    assert main(["validate", "demo_proj", "--projects-dir", str(tmp_path)]) == 0
    assert "válido" in capsys.readouterr().out
```

---

## 10. Especificação do Sistema de Logging

### 10.1 Formato

Formato obrigatório de cada linha (reproduzido exatamente da especificação):

```text
[YYYY-MM-DD HH:MM:SS] [LEVEL] [nome_script] [linha] [user] mensagem
```

Implementação com tokens do loguru (constante `LOG_FORMAT`):

```python
LOG_FORMAT: Final[str] = (
    "[{time:YYYY-MM-DD HH:mm:ss}] [{level}] [{file.name}] [{line}] [{extra[user]}] {message}"
)
```

| Campo | Token loguru | Regra |
|---|---|---|
| `YYYY-MM-DD HH:MM:SS` | `{time:YYYY-MM-DD HH:mm:ss}` | Horário local, 24 h (no loguru, `mm` = minutos) |
| `LEVEL` | `{level}` | Nome do nível, sem padding |
| `nome_script` | `{file.name}` | Nome do arquivo com extensão da chamada de origem |
| `linha` | `{line}` | Linha da chamada de origem |
| `user` | `{extra[user]}` | Ver §10.3 |
| `mensagem` | `{message}` | Uma linha; `\n` literal no lugar de quebras; segredos mascarados |

Mesmo formato para console (`sys.stderr`) e arquivo. Não há campos adicionais. Exceções registradas com `logger.exception()` têm o traceback anexado após a linha (comportamento nativo do loguru, com `diagnose=False` para não expor valores de variáveis).

### 10.2 Regex de conformidade (usada nos testes)

```python
import re
from typing import Final

LOG_LINE_REGEX: Final[re.Pattern[str]] = re.compile(
    r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] "
    r"\[(TRACE|DEBUG|INFO|SUCCESS|WARNING|ERROR|CRITICAL)\] "
    r"\[[^\[\]]+\.py\] \[\d+\] \[[^\[\]\r\n]+\] .*$"
)
```

### 10.3 Parametrização do `user`

Ordem de resolução para cada registro:

1. `get_logger(user="x")` → `logger.bind(user="x")` (vale só para essa instância vinculada).
2. Usuário padrão definido por `setup_logging(user="y")` / `configure(user="y")` → `logger.configure(extra={"user": "y"})`.
3. Sem `user` informado → `getpass.getuser()` (na conta de serviço do Agendador, o nome dessa conta).
4. Falha de `getpass.getuser()` → `desconhecido`.

No fluxo `run`, o valor vem de `--user` (CLI ou `main.py`). Sanitização: `[`, `]`, `\r`, `\n` → `_`; espaços nas extremidades removidos.

### 10.4 Arquivos, rotação e retenção

| Item | Valor |
|---|---|
| Diretório | `<raiz_do_projeto>/logs/` (criado automaticamente) |
| Nome | `<nome_projeto>_{time:YYYY-MM-DD}.log` → ex.: `conciliacao_bancaria_2026-11-24.log` |
| Rotação | Diária, `rotation="00:00"` (novo arquivo datado na primeira mensagem após a meia-noite) |
| Retenção | 180 dias por `st_mtime`, via `_safe_retention` (no fluxo do loguru) e `cleanup_old_logs` (na inicialização) |
| Encoding | UTF-8 sem BOM |
| Concorrência | `enqueue=True` (thread-safe, não bloqueante); `logger.complete()` antes do fim do processo |
| Erros do sink | `catch=True` (falha de escrita não interrompe o robô; é reportada em `stderr`) |
| Screenshots | `logs/screenshots/` (fora da retenção automática; limpeza a cargo do projeto) |
| Nível padrão | `INFO` (alterável por `--log-level` ou `RPA3003_LOG_LEVEL`) |

### 10.5 Interceptação e mascaramento

- `InterceptHandler` instalado com `logging.basicConfig(handlers=[InterceptHandler()], level=0, force=True)`; loggers `selenium`, `urllib3`, `pywinauto`, `PIL` e `pdfminer` com nível `RPA3003_STDLIB_LOG_LEVEL` (padrão `WARNING`).
- Segredos registrados por `register_secret` (automático em `get_credential`) são substituídos por `****` em toda mensagem antes da formatação.
- `Browser.type_text(..., sensitive=True)` e `DesktopBot.type_text(..., sensitive=True)` registram `****`.

### 10.6 Exemplos de saída

Execução bem-sucedida em produção (arquivo `projects/conciliacao_bancaria/logs/conciliacao_bancaria_2026-11-24.log`):

```text
[2026-11-24 08:00:01] [INFO] [workflow.py] [301] [svc_rpa] Iniciando execução | projeto=conciliacao_bancaria env=prd run_id=20261124-080001-a1b2c3
[2026-11-24 08:00:01] [INFO] [workflow.py] [302] [svc_rpa] Ambiente de execução | usuário=svc_rpa host=SRVRPA01 pid=10432 python=3.12.7 rpa_3003=1.0.0
[2026-11-24 08:00:01] [INFO] [workflow.py] [188] [svc_rpa] Iniciando step 'prepara_ambiente'
[2026-11-24 08:00:01] [INFO] [prepara_ambiente.py] [21] [svc_rpa] Preparando ambiente do projeto conciliacao_bancaria
[2026-11-24 08:00:04] [INFO] [browser_selenium.py] [412] [svc_rpa] Navegador iniciado: edge (headless=True)
[2026-11-24 08:00:04] [INFO] [workflow.py] [192] [svc_rpa] Step 'prepara_ambiente' finalizado em 3.12s
[2026-11-24 08:00:04] [INFO] [workflow.py] [188] [svc_rpa] Iniciando step 'baixa_extrato'
[2026-11-24 08:00:05] [INFO] [credentials.py] [233] [svc_rpa] Credencial obtida: target=rpa3003/conciliacao_bancaria/prd/portal_banco usuário=usuario_banco
[2026-11-24 08:00:19] [INFO] [baixa_extrato.py] [38] [svc_rpa] Extrato baixado: 128 lançamentos
[2026-11-24 08:00:19] [INFO] [workflow.py] [192] [svc_rpa] Step 'baixa_extrato' finalizado em 15.02s
[2026-11-24 08:00:19] [INFO] [workflow.py] [188] [svc_rpa] Iniciando step 'concilia_lancamentos'
[2026-11-24 08:00:31] [SUCCESS] [concilia_lancamentos.py] [47] [svc_rpa] 128 lançamentos conciliados
[2026-11-24 08:00:31] [INFO] [workflow.py] [192] [svc_rpa] Step 'concilia_lancamentos' finalizado em 11.85s
[2026-11-24 08:00:31] [INFO] [workflow.py] [188] [svc_rpa] Iniciando step 'finaliza_processo'
[2026-11-24 08:00:32] [INFO] [browser_selenium.py] [455] [svc_rpa] Navegador encerrado
[2026-11-24 08:00:32] [INFO] [workflow.py] [192] [svc_rpa] Step 'finaliza_processo' finalizado em 0.91s
[2026-11-24 08:00:32] [INFO] [workflow.py] [340] [svc_rpa] Execução finalizada | status=success duração=00:00:31 exit_code=0 failed_step=-
```

Falha técnica com screenshot e traceback:

```text
[2026-11-24 09:15:12] [ERROR] [workflow.py] [241] [svc_rpa] Falha no step 'baixa_extrato': ElementNotFoundError: Elemento ('id', 'btnExportar') não encontrado em 30.0s | screenshot: C:\rpa\rpa-framework\projects\conciliacao_bancaria\logs\screenshots\20261124-091512_erro.png
Traceback (most recent call last):
  ...
rpa_3003.core.exceptions.ElementNotFoundError: Elemento ('id', 'btnExportar') não encontrado em 30.0s
[2026-11-24 09:15:12] [INFO] [workflow.py] [262] [svc_rpa] Iniciando step 'on_error'
[2026-11-24 09:15:13] [INFO] [browser_selenium.py] [455] [svc_rpa] Navegador encerrado
[2026-11-24 09:15:13] [WARNING] [on_error.py] [19] [svc_rpa] Execução finalizada com status system_error no step baixa_extrato: Elemento ('id', 'btnExportar') não encontrado em 30.0s
[2026-11-24 09:15:13] [INFO] [workflow.py] [266] [svc_rpa] Step 'on_error' finalizado em 0.88s
[2026-11-24 09:15:13] [ERROR] [workflow.py] [340] [svc_rpa] Execução finalizada | status=system_error duração=00:00:42 exit_code=1 failed_step=baixa_extrato
```

Erro de negócio, mensagem multilinha e segredo mascarado:

```text
[2026-11-24 10:02:07] [WARNING] [concilia_lancamentos.py] [58] [ana] Linhas rejeitadas:\nlinha 12: CNPJ inválido\nlinha 40: valor zerado
[2026-11-24 10:02:07] [DEBUG] [concilia_lancamentos.py] [61] [ana] Tentando login com senha=****
[2026-11-24 10:02:08] [ERROR] [workflow.py] [236] [ana] Erro de negócio no step 'concilia_lancamentos': Total divergente (total=1520.4, esperado=1530.4)
```

Instância concorrente bloqueada:

```text
[2026-11-24 08:00:02] [WARNING] [workflow.py] [318] [svc_rpa] Projeto já em execução (pid=10432, início=2026-11-24T08:00:01)
```

### 10.7 Exemplo de uso em código de projeto

```python
from rpa_3003.core.logger import get_logger
from rpa_3003.core.workflow import ExecutionContext

log = get_logger()  # herda o usuário padrão configurado pelo run_project


def run(context: ExecutionContext) -> None:
    context.logger.info("Usando o logger do contexto")
    log.debug("Equivalente: logger do módulo, mesmo sink e mesmo formato")
    get_logger(user="auditoria").info("Registro atribuído explicitamente ao usuário 'auditoria'")
```

---

## 11. Template de Projeto

### 11.1 Árvore gerada por `rpa3003 create meu_projeto`

23 arquivos (18 de código/configuração/documentação + 5 `.gitkeep`) e 10 diretórios. Os nomes dos steps são apenas os do exemplo: cada projeto cria os seus (P-28).

```text
meu_projeto/
├── README.md
├── main.py
├── global_vars.py
├── workflows/
│   ├── __init__.py
│   ├── dev/
│   │   ├── __init__.py
│   │   ├── prepara_ambiente.py
│   │   ├── gera_relatorio.py
│   │   ├── finaliza_processo.py
│   │   └── on_error.py
│   └── prd/
│       ├── __init__.py
│       ├── prepara_ambiente.py
│       ├── gera_relatorio.py
│       ├── finaliza_processo.py
│       └── on_error.py
├── tests/
│   ├── pytest.ini
│   ├── conftest.py
│   ├── test_global_vars.py
│   ├── test_steps.py
│   └── fixtures/.gitkeep
├── logs/.gitkeep
└── data/
    ├── input/.gitkeep
    ├── output/.gitkeep
    └── temp/.gitkeep
```

### 11.2 Variáveis de template

| Variável | Valor | Exemplo |
|---|---|---|
| `${project_name}` | Nome validado | `conciliacao_bancaria` |
| `${project_title}` | `project_name.replace("_", " ").title()` | `Conciliacao Bancaria` |
| `${created_at}` | `datetime.now().strftime("%Y-%m-%d %H:%M:%S")` | `2026-11-24 14:03:10` |
| `${framework_version}` | `rpa_3003.__version__` | `1.0.0` |
| `${author}` | `resolve_user()` | `ana.souza` |

Regra: nenhum arquivo `.tpl` pode conter `$` fora de placeholders; um `$` literal deve ser escrito como `$$`.

### 11.3 Conteúdo dos arquivos do template

#### `template.json` (não copiado para o projeto)

```json
{
  "name": "example",
  "description": "Projeto RPA de exemplo com workflows dev/prd, relatório JSON e navegador opcional",
  "version": "1.0.0",
  "runtime_dirs": ["logs", "data/input", "data/output", "data/temp", "tests/fixtures"]
}
```

#### `main.py.tpl`

```python
"""Orquestrador do projeto ${project_name}.

`orchestrate` define a ordem do processo: cada step é um módulo de workflows/<env>/ chamado
com `steps.<nome>.run(context, ...)`, e o retorno de um step pode ser repassado ao seguinte.
Se uma exceção sair de `orchestrate`, o framework chama workflows/<env>/on_error.py e
encerra com o código de saída da falha. Este arquivo vale para dev e prd: um step novo
chamado aqui só roda em prd depois de `rpa3003 deploy`.

Uso:
    python main.py [--env {dev,prd}] [--user USUARIO] [--log-level NIVEL]
                   [--allow-concurrent] [-- argumentos extras para os steps]

Gerado por rpa_3003 ${framework_version} em ${created_at} por ${author}.
"""
from __future__ import annotations

import sys
from pathlib import Path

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

#### `global_vars.py.tpl`

```python
"""Variáveis globais, configurações por ambiente e credenciais do projeto ${project_name}.

Credenciais NUNCA são escritas neste arquivo: apenas os aliases e os nomes de destino
(targets) no Gerenciador de Credenciais do Windows. Cadastre cada target com:
    rpa3003 cred set <target> --username <usuario>
logado com a conta do Windows que executará o robô.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from rpa_3003.bots.browser_selenium import BrowserType
from rpa_3003.core.config import Environment
from rpa_3003.core.credentials import Credential, build_target
from rpa_3003.core.credentials import get_credential as _read_credential
from rpa_3003.core.exceptions import ConfigError

PROJECT_NAME: Final[str] = "${project_name}"
PROJECT_TITLE: Final[str] = "${project_title}"


@dataclass(frozen=True, slots=True)
class EnvSettings:
    """Configurações que variam entre ambientes."""

    base_url: str
    use_browser: bool
    browser: BrowserType
    headless: bool
    default_timeout_s: float
    email_recipients: tuple[str, ...]


SETTINGS: Final[dict[Environment, EnvSettings]] = {
    Environment.DEV: EnvSettings(
        base_url="https://example.com",
        use_browser=False,
        browser=BrowserType.CHROME,
        headless=False,
        default_timeout_s=30.0,
        email_recipients=(),
    ),
    Environment.PRD: EnvSettings(
        base_url="https://example.com",
        use_browser=False,
        browser=BrowserType.EDGE,
        headless=True,
        default_timeout_s=60.0,
        email_recipients=(),
    ),
}

CREDENTIAL_TARGETS: Final[dict[Environment, dict[str, str]]] = {
    Environment.DEV: {"SISTEMA_ALVO": build_target(PROJECT_NAME, Environment.DEV, "sistema_alvo")},
    Environment.PRD: {"SISTEMA_ALVO": build_target(PROJECT_NAME, Environment.PRD, "sistema_alvo")},
}


def get_settings(env: Environment) -> EnvSettings:
    """Retorna as configurações do ambiente."""
    return SETTINGS[env]


def get_credential(alias: str, env: Environment) -> Credential:
    """Obtém sob demanda a credencial do alias no ambiente (Gerenciador de Credenciais do Windows)."""
    targets = CREDENTIAL_TARGETS[env]
    if alias not in targets:
        disponiveis = ", ".join(sorted(targets)) or "nenhum"
        raise ConfigError(
            f"Alias de credencial '{alias}' não definido para o ambiente '{env}'. "
            f"Disponíveis: {disponiveis}"
        )
    return _read_credential(targets[alias])
```

#### `workflows/__init__.py.tpl`

```python
"""Workflows do projeto ${project_name}: ambientes dev/ e prd/ isolados."""
```

#### `workflows/dev/__init__.py.tpl` e `workflows/prd/__init__.py.tpl`

```python
"""Steps do ambiente de desenvolvimento (DEV) do projeto ${project_name}."""
# Em prd/__init__.py.tpl: """Steps do ambiente de produção (PRD) do projeto ${project_name}."""
```

#### `workflows/dev/prepara_ambiente.py.tpl`

```python
"""Step prepara_ambiente — preparação do ambiente.

Projeto: ${project_name} · Ambiente: definido em tempo de execução (`context.env`)
Cria diretórios de trabalho, limpa temporários e inicia os recursos (navegador, aplicações)
usados pelos próximos steps. Recursos que precisam durar a execução inteira (e ser fechados
por finaliza_processo ou on_error) vão para `context.shared`.
"""
from __future__ import annotations

import global_vars
from rpa_3003.bots.browser_selenium import Browser, BrowserOptions
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils import filesystem_utils


def run(context: ExecutionContext) -> None:
    log = context.logger
    settings = global_vars.get_settings(context.env)
    log.info("Preparando ambiente do projeto {}", context.project_name)

    context.paths.ensure_runtime_dirs()
    removidos = filesystem_utils.clean_dir(context.paths.temp)
    log.debug("Itens temporários removidos: {}", removidos)

    if settings.use_browser:
        options = BrowserOptions(
            headless=settings.headless,
            default_timeout_s=settings.default_timeout_s,
            download_dir=context.paths.temp,
            screenshot_dir=context.paths.logs / "screenshots",
        )
        context.shared["browser"] = Browser(settings.browser, options).start()
```

#### `workflows/dev/gera_relatorio.py.tpl`

```python
"""Step gera_relatorio — execução da tarefa principal.

Projeto: ${project_name} · Ambiente: definido em tempo de execução (`context.env`)
Lance `BusinessError` para violações de regra de negócio (código de saída 3) e deixe
exceções técnicas propagarem (código de saída 1); nos dois casos o framework chama on_error.
Retorna o caminho do relatório, que o main.py repassa a finaliza_processo.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import global_vars
from rpa_3003.bots.browser_selenium import Browser
from rpa_3003.core.exceptions import BusinessError
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils import calendar_utils, json_utils


def run(context: ExecutionContext) -> Path:
    log = context.logger
    settings = global_vars.get_settings(context.env)
    log.info("Executando tarefa principal (env={})", context.env)

    if settings.use_browser:
        browser: Browser = context.shared["browser"]
        browser.open(settings.base_url)
        log.info("Página aberta: {}", browser.title)
        # Exemplo de credencial:
        # cred = global_vars.get_credential("SISTEMA_ALVO", context.env)
        # browser.type_text(("id", "usuario"), cred.username)
        # browser.type_text(("id", "senha"), cred.password, sensitive=True)

    itens: list[dict[str, Any]] = [{"id": i, "valor": i * 10} for i in range(1, 4)]
    if not itens:
        raise BusinessError("Nenhum item disponível para processamento")

    relatorio: dict[str, Any] = {
        "projeto": context.project_name,
        "ambiente": context.env.value,
        "run_id": context.run_id,
        "gerado_em": calendar_utils.now(),
        "itens": itens,
        "total": sum(item["valor"] for item in itens),
    }
    destino = json_utils.write_json(
        context.paths.output / f"relatorio_{context.run_id}.json", relatorio
    )
    log.success("Relatório gerado: {}", destino)
    return destino
```

#### `workflows/dev/finaliza_processo.py.tpl`

```python
"""Step finaliza_processo — finalização após o sucesso dos steps anteriores.

Projeto: ${project_name} · Ambiente: definido em tempo de execução (`context.env`)
Libera recursos, limpa temporários e registra o resumo. Recebe do main.py o relatório
gerado por gera_relatorio. Em caso de falha este step não roda: quem libera os recursos
é o on_error.
"""
from __future__ import annotations

from pathlib import Path

from rpa_3003.bots.browser_selenium import Browser
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils import filesystem_utils


def run(context: ExecutionContext, relatorio: Path) -> None:
    log = context.logger

    browser = context.shared.pop("browser", None)
    if isinstance(browser, Browser):
        browser.quit()

    removidos = filesystem_utils.clean_dir(context.paths.temp)
    log.debug("Itens temporários removidos: {}", removidos)
    log.info("Execução concluída com sucesso. Relatório: {}", relatorio)
```

#### `workflows/dev/on_error.py.tpl`

```python
"""Tratamento de erro — chamado pelo framework somente quando um step falha.

Projeto: ${project_name} · Ambiente: definido em tempo de execução (`context.env`)
`context.status`, `context.failed_step` e `context.error` descrevem a falha. Libere os
recursos abertos (navegador, aplicações) e notifique quem for preciso; os temporários são
mantidos para diagnóstico. Uma exceção lançada aqui é registrada no log sem mascarar o erro
original nem alterar o código de saída.
"""
from __future__ import annotations

from rpa_3003.bots.browser_selenium import Browser
from rpa_3003.core.workflow import ExecutionContext


def run(context: ExecutionContext) -> None:
    log = context.logger

    browser = context.shared.pop("browser", None)
    if isinstance(browser, Browser):
        browser.quit()

    log.warning(
        "Execução finalizada com status {} no step {}: {}",
        context.status,
        context.failed_step,
        context.error,
    )
```

#### `workflows/prd/*.py.tpl`

Os quatro módulos de step de `prd/` (`prepara_ambiente`, `gera_relatorio`, `finaliza_processo` e `on_error`) têm **conteúdo idêntico, byte a byte,** aos de `dev/` (por isso as docstrings não citam o ambiente). Assim, em um projeto recém-criado, `rpa3003 deploy <nome> --dry-run` não encontra alterações. A duplicação é intencional (ADR-05): `prd/` recebe código somente por `rpa3003 deploy` (ADR-13). Apenas os `__init__.py` de `dev/` e `prd/` diferem (identificam o ambiente) e não são copiados pelo deploy.

#### `tests/pytest.ini.tpl`

```ini
[pytest]
testpaths = .
addopts = -ra --strict-markers -m "not integration and not gui"
markers =
    integration: requer sistemas externos, navegador ou credenciais reais
    gui: requer sessão de desktop interativa
```

#### `tests/conftest.py.tpl`

```python
"""Fixtures de teste do projeto ${project_name}.

Execute com `rpa3003 test ${project_name}` (steps de dev) ou
`rpa3003 test ${project_name} --env prd` (os mesmos testes contra os steps de prd).
Arquivos de entrada para os testes ficam em tests/fixtures/.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType

import pytest

from rpa_3003.core.config import Environment
from rpa_3003.core.credentials import MemoryCredentialProvider
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.testing import (
    build_test_context,
    env_from_environment,
    load_step,
    prepare_project_imports,
    reset_test_state,
    use_memory_credentials,
)

PROJECT_ROOT: Path = Path(__file__).resolve().parents[1]
FIXTURES_DIR: Path = PROJECT_ROOT / "tests" / "fixtures"

prepare_project_imports(PROJECT_ROOT)  # habilita `import global_vars`, `main` e `workflows...`


@pytest.fixture
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES_DIR


@pytest.fixture
def project_env() -> Environment:
    """Ambiente sob teste: RPA3003_ENV (definido por `rpa3003 test --env`) ou dev."""
    return env_from_environment()


@pytest.fixture
def context(tmp_path: Path, project_env: Environment) -> ExecutionContext:
    """Contexto isolado: logs/ e data/ dentro de tmp_path, nunca nas pastas reais do projeto."""
    return build_test_context(PROJECT_ROOT, runtime_dir=tmp_path, env=project_env)


@pytest.fixture
def step(project_env: Environment) -> Callable[[str], ModuleType]:
    """Importa um step ou módulo auxiliar do ambiente sob teste: step("gera_relatorio")."""
    return lambda name: load_step(PROJECT_ROOT, project_env, name)


@pytest.fixture
def credentials() -> Iterator[MemoryCredentialProvider]:
    """Credenciais em memória; o Gerenciador de Credenciais real nunca é acessado."""
    with use_memory_credentials() as provider:
        yield provider


@pytest.fixture(autouse=True)
def _isolate_framework_state() -> Iterator[None]:
    yield
    reset_test_state()
```

#### `tests/test_global_vars.py.tpl`

```python
"""Testes de configuração do projeto ${project_name}."""
from __future__ import annotations

import pytest

import global_vars
from rpa_3003.core.config import Environment
from rpa_3003.core.credentials import MemoryCredentialProvider
from rpa_3003.core.exceptions import ConfigError


@pytest.mark.parametrize("env", list(Environment))
def test_settings_defined_for_every_env(env: Environment) -> None:
    assert global_vars.get_settings(env).default_timeout_s > 0


@pytest.mark.parametrize("env", list(Environment))
def test_credential_targets_follow_convention(env: Environment) -> None:
    for alias, target in global_vars.CREDENTIAL_TARGETS[env].items():
        assert target == f"rpa3003/{global_vars.PROJECT_NAME}/{env}/{alias.lower()}"


def test_get_credential_uses_target_of_env(credentials: MemoryCredentialProvider) -> None:
    target = global_vars.CREDENTIAL_TARGETS[Environment.DEV]["SISTEMA_ALVO"]
    credentials.set(target, "usuario_teste", "senha_teste")
    assert global_vars.get_credential("SISTEMA_ALVO", Environment.DEV).username == "usuario_teste"


def test_unknown_alias_raises_config_error() -> None:
    with pytest.raises(ConfigError):
        global_vars.get_credential("INEXISTENTE", Environment.DEV)
```

#### `tests/test_steps.py.tpl`

```python
"""Testes dos steps do projeto ${project_name} no ambiente sob teste (padrão: dev)."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import ModuleType

from main import orchestrate
from rpa_3003.core.config import Environment
from rpa_3003.core.workflow import ExecutionContext, RunStatus
from rpa_3003.testing import run_test_workflow
from rpa_3003.utils import json_utils


def test_gera_relatorio_returns_report(context: ExecutionContext, tmp_path: Path,
                                       step: Callable[[str], ModuleType]) -> None:
    step("prepara_ambiente").run(context)
    report_path: Path = step("gera_relatorio").run(context)

    report = json_utils.read_json(report_path)
    assert report["total"] == 60
    assert report["ambiente"] == context.env.value
    assert report_path.is_relative_to(tmp_path)


def test_full_workflow_succeeds(project_root: Path, project_env: Environment,
                                tmp_path: Path) -> None:
    result = run_test_workflow(project_root, orchestrate, runtime_dir=tmp_path, env=project_env)
    assert result.status is RunStatus.SUCCESS
    assert result.exit_code == 0
```

Cada step é testado isoladamente chamando `step("<nome>").run(context, ...)` com os argumentos que o `main.py` repassaria (por exemplo, `step("finaliza_processo").run(context, tmp_path / "relatorio.json")`). Para testar uma função de um módulo auxiliar (por exemplo, `workflows/dev/calculos.py`), use `step("calculos")` ou `load_step` (§8.1.11), e coloque arquivos de entrada de exemplo em `tests/fixtures/`.

#### `README.md.tpl`

```markdown
# ${project_title}

Projeto RPA `${project_name}` criado com rpa_3003 ${framework_version} em ${created_at} por ${author}.

## Execução

- Desenvolvimento: `rpa3003 run ${project_name} --env dev`
- Produção: `rpa3003 run ${project_name} --env prd`
- Direta: `python main.py --env prd` (a partir desta pasta)

## Estrutura

- `main.py`: `orchestrate` chama os steps na ordem do processo e repassa os dados entre eles
- `workflows/dev` e `workflows/prd`: steps `prepara_ambiente`, `gera_relatorio` e `finaliza_processo`, e o tratador de erro `on_error` (chamado pelo framework quando um step falha)
- `global_vars.py`: configurações por ambiente e aliases de credenciais
- `data/input`, `data/output`, `data/temp`: dados de entrada, saída e temporários
- `logs/`: logs diários (`${project_name}_AAAA-MM-DD.log`, retenção de 180 dias)

## Steps

1. Crie `workflows/dev/<nome>.py` com `def run(context: ExecutionContext, ...) -> ...` (o contexto é sempre o primeiro parâmetro).
2. Chame-o em `orchestrate` (`main.py`): `resultado = steps.<nome>.run(context, ...)`.
3. Teste em dev (`rpa3003 run ${project_name} --env dev`) e promova com `rpa3003 deploy ${project_name}`.

O `main.py` vale para dev e prd: até o deploy, um step novo chamado nele faz `--env prd` encerrar com código 4, sem executar nenhum step.

## Testes

- Todos os testes (steps de dev): `rpa3003 test ${project_name}`
- Mesmos testes contra prd: `rpa3003 test ${project_name} --env prd`
- Um arquivo ou teste: `rpa3003 test ${project_name} -- tests/test_steps.py::test_full_workflow_succeeds`
- Sem o CLI (a partir desta pasta): `python -m pytest tests`

Crie novos testes em `tests/test_<assunto>.py`, use as fixtures de `tests/conftest.py` (`context`, `step`, `credentials`, `fixtures_dir`) e coloque arquivos de exemplo em `tests/fixtures/`. Testes que acessam sistemas reais devem ser marcados com `@pytest.mark.integration`.

## Credenciais

| Alias | Target DEV | Target PRD |
|---|---|---|
| SISTEMA_ALVO | rpa3003/${project_name}/dev/sistema_alvo | rpa3003/${project_name}/prd/sistema_alvo |

Cadastro (na conta que executa o robô): `rpa3003 cred set <target> --username <usuario>`

## Promoção dev → prd

1. Validar em `dev`: `rpa3003 test ${project_name}` e `rpa3003 run ${project_name} --env dev`.
2. Revisar o plano: `rpa3003 deploy ${project_name} --dry-run`.
3. Aplicar: `rpa3003 deploy ${project_name}` (confirmar com `s`).
4. Conferir `prd`: `rpa3003 test ${project_name} --env prd`.
5. Backups da versão anterior de `prd` ficam em `.deploy_backups/`.

Nunca edite `workflows/prd` diretamente: a próxima promoção sobrescreve os arquivos alterados.
```

### 11.4 Regras do scaffold

1. O conteúdo dos arquivos gerados é o resultado da substituição das variáveis de §11.2 nos `.tpl` acima.
2. O projeto gerado DEVE passar em `rpa3003 validate` e executar com código `0` em `dev` e `prd` (RF-053).
3. Os testes gerados DEVEM passar em `rpa3003 test <nome>` para `dev` e `prd` (RF-058).
4. Os arquivos `.py` gerados DEVEM passar em `ruff check` com a configuração do framework, permitindo apenas a regra de ordenação de imports (`I001`) relativa ao `import global_vars` e ao `from main import orchestrate`.

---

## 12. Estratégia de Testes

### 12.1 Abordagem

| Nível | Escopo | Ambiente | Execução padrão |
|---|---|---|---|
| Unidade | Funções e classes isoladas; Selenium, pyautogui, pywinauto, win32 e SMTP simulados com `pytest-mock` | Windows e Linux | Sim |
| Integração (`integration`) | Chrome/Edge reais em `about:blank` e páginas HTML locais (`file://`), Credential Manager real (`windows`) | Windows com navegadores | Não (`pytest -m integration`) |
| GUI (`gui`) | `DesktopBot` com Bloco de Notas (`notepad.exe`) | Windows com sessão interativa | Não (`pytest -m gui`) |
| End-to-end | `rpa3003 create` → `validate` → `run` (dev e prd) em subprocesso, sobre `tmp_path` | Windows e Linux | Sim |
| Performance (`performance`) | Tempos de RNF-003 | Windows | Sim |

Regras: testes de unidade não acessam rede, tela, navegador nem credenciais reais; cada teste de unidade termina em menos de 5 s; testes `windows` são ignorados automaticamente fora de Windows (hook `pytest_collection_modifyitems` no `conftest.py`); arquivos binários de teste (PDF, imagens, ZIP) são **gerados em fixtures**, nunca versionados.

### 12.2 Ferramentas

`pytest` (execução), `pytest-cov` (cobertura de linhas e ramos), `pytest-mock` (mocks), `pytest-timeout` (limite de 120 s por teste), `freezegun` (datas em `calendar_utils` e `generate_run_id`), `mypy --strict` (tipagem), `ruff` (lint e formatação).

### 12.3 Estrutura

```text
tests/
├── conftest.py
├── unit/
│   ├── core/
│   │   ├── test_exceptions.py
│   │   ├── test_config.py
│   │   ├── test_logger.py
│   │   ├── test_credentials.py
│   │   ├── test_workflow.py
│   │   └── test_deploy.py
│   ├── utils/
│   │   ├── test_filesystem_utils.py
│   │   ├── test_txt_utils.py
│   │   ├── test_json_utils.py
│   │   ├── test_csv_utils.py
│   │   ├── test_archive_utils.py
│   │   ├── test_calendar_utils.py
│   │   ├── test_crypt_utils.py
│   │   ├── test_email_utils.py
│   │   ├── test_images_utils.py
│   │   └── test_pdf_utils.py
│   ├── bots/
│   │   ├── test_browser_selenium.py
│   │   └── test_desktop_bot.py
│   ├── templates/
│   │   └── test_scaffold.py
│   ├── test_cli.py
│   └── test_testing.py
├── integration/
│   ├── test_browser_real.py
│   ├── test_credentials_windows.py
│   └── test_desktop_notepad.py
├── e2e/
│   └── test_create_and_run.py
└── performance/
    └── test_startup_times.py
```

### 12.4 Cobertura mínima exigida

| Escopo | Mínimo (linhas + ramos) | Comando de verificação |
|---|---|---|
| Global `rpa_3003` | 85% | `pytest` (via `--cov-fail-under=85` no `pyproject.toml`) |
| `rpa_3003/core` | 90% | `coverage report --include="rpa_3003/core/*" --fail-under=90` |
| `rpa_3003/utils` | 85% | `coverage report --include="rpa_3003/utils/*" --fail-under=85` |
| `rpa_3003/cli.py` + `rpa_3003/templates` + `rpa_3003/testing.py` | 85% | `coverage report --include="rpa_3003/cli.py,rpa_3003/templates/*,rpa_3003/testing.py" --fail-under=85` |
| `rpa_3003/bots` | 70% | `coverage report --include="rpa_3003/bots/*" --fail-under=70` |

### 12.5 Fixtures obrigatórias (`tests/conftest.py`)

```python
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from rpa_3003.core.credentials import MemoryCredentialProvider


@pytest.fixture(autouse=True)
def reset_framework_state() -> Iterator[None]:
    """Antes e depois de cada teste: LoggerFactory.instance().reset(), reset_settings_cache(),
    set_default_provider(None), clear_secrets(), restauração do registro de DriverFactory e
    remoção de módulos 'workflows*' e 'global_vars' de sys.modules."""
    ...


@pytest.fixture
def tmp_project(tmp_path: Path) -> Path:
    """Projeto gerado por render_project('demo_proj', projects_dir=tmp_path)."""
    ...


@pytest.fixture
def memory_credentials() -> MemoryCredentialProvider:
    """Provider em memória registrado como padrão via set_default_provider."""
    ...


@pytest.fixture
def fake_driver() -> MagicMock:
    """MagicMock(spec=WebDriver) com service.process.pid definido e find_element configurável."""
    ...


@pytest.fixture
def read_log_lines(tmp_path: Path) -> object:
    """Função que chama shutdown_logging() e retorna as linhas dos arquivos .log de um diretório."""
    ...


@pytest.fixture
def sample_pdf(tmp_path: Path) -> Path:
    """PDF de 5 páginas gerado com reportlab, cada página com o texto 'Página <n>'."""
    ...
```

### 12.6 Casos de teste obrigatórios

| Arquivo de teste | Casos mínimos (todos os critérios de aceitação dos RFs citados) |
|---|---|
| `test_exceptions.py` | `exit_code` de cada classe da hierarquia; `__str__` com e sem contexto |
| `test_config.py` | RF-002, RF-003 (incluindo `find_step_names` e o filtro `env`), RF-004, RF-005 (`Environment.from_value`), leitura de variáveis `RPA3003_*` com `monkeypatch` |
| `test_logger.py` | RF-012 a RF-017; regex de §10.2; ausência de handlers duplicados; `enqueue` esvaziado por `shutdown_logging` |
| `test_credentials.py` | RF-018 (com `win32cred` simulado: sucesso, erro 1168, outro erro, blob UTF-16/UTF-8), RF-019, RF-020; `str`/`repr` mascarados |
| `test_deploy.py` | RF-055: plano (todas as `ChangeAction`), arquivos ignorados, preservação do `__init__.py`, backup e `deploy.json`, poda de backups, lock, alteração de `dev` após o plano, rollback com `os.rename` simulado falhando |
| `test_testing.py` | RF-057: redirecionamento de caminhos, ausência de escrita nas pastas reais, `load_step` dev/prd, `env_from_environment`, `use_memory_credentials`, `run_test_workflow` sem lock, `reset_test_state`, `pytest` não importado |
| `test_workflow.py` | RF-006 a RF-011; tabela de §9.4; `orchestrate` e steps falsos registrando a ordem de chamada, os argumentos recebidos e os retornos; `on_error` presente, ausente e falhando; `failed_step` por cadeia de exceções; `parse_run_args` com `--` |
| `test_<util>.py` | RF-034 a RF-043 (um teste por critério de aceitação) e encapsulamento de exceções |
| `test_browser_selenium.py` | RF-022 a RF-030 com `fake_driver` e builders falsos; construção de `ChromeOptions`/`EdgeOptions`/`IeOptions` sem iniciar driver |
| `test_desktop_bot.py` | RF-031 a RF-033 com `pyautogui`, `pyperclip` e `pywinauto` simulados |
| `test_scaffold.py` | RF-051, RF-052, criação transacional (RF-044), template de teste adicional criado em `tmp_path` via monkeypatch de `importlib.resources.files` |
| `test_cli.py` | RF-044 a RF-050, RF-056, RF-059 (argumentos repassados ao pytest, `RPA3003_ENV`, pasta `tests/` ausente, pytest ausente simulado; plano impresso, `--dry-run`, confirmação `s`/`n`, `stdin` não interativo, códigos de saída); `subprocess.run` simulado em `run`; prompts com `monkeypatch` de `getpass`/`input` |
| `test_create_and_run.py` | RF-001, RF-053, fluxo `create → alterar dev → deploy --yes → run --env prd` (RF-056), `rpa3003 test` em `dev` e `prd` sobre o projeto gerado com 8 testes aprovados (RF-058), OBJ-03, OBJ-04 (100% das linhas conformes), OBJ-05 (credencial `memory` via `RPA3003_CREDENTIAL_PROVIDER` não aparece no log) |
| `test_startup_times.py` | RNF-003 |

### 12.7 Exemplo de teste de referência

```python
from __future__ import annotations

import re
from pathlib import Path

from rpa_3003.core.logger import get_logger, setup_logging, shutdown_logging

LOG_LINE_REGEX = re.compile(
    r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] \[(TRACE|DEBUG|INFO|SUCCESS|WARNING|ERROR|CRITICAL)\] "
    r"\[[^\[\]]+\.py\] \[\d+\] \[[^\[\]\r\n]+\] .*$"
)


def test_log_format_and_user(tmp_path: Path) -> None:
    setup_logging(tmp_path, user="robo01", file_prefix="demo", console=False)
    get_logger().info("linha 1\nlinha 2")
    get_logger(user="ana").warning("outro usuário")
    shutdown_logging()

    [log_file] = list(tmp_path.glob("demo_*.log"))
    lines = log_file.read_text(encoding="utf-8").splitlines()

    assert all(LOG_LINE_REGEX.match(line) for line in lines)
    assert "[INFO] [test_logger.py]" in lines[0]
    assert "[robo01] linha 1\\nlinha 2" in lines[0]
    assert "[WARNING]" in lines[1] and "[ana] outro usuário" in lines[1]
```

### 12.8 Gates de qualidade (todos obrigatórios para concluir uma sprint)

```powershell
ruff check rpa_3003 tests
ruff format --check rpa_3003 tests
mypy
pytest
```

---

## 13. Plano de Implementação para Agentic Coding

### 13.1 Regras gerais para o agente

1. Implementar **na ordem das sprints**; dentro de cada sprint, na ordem dos itens (ordenados por dependência técnica: core → utils → bots → CLI → templates → testes).
2. Cada item de código é entregue **com seus testes de unidade** na mesma sprint; a Sprint 6 consolida integração, E2E, performance e gates finais.
3. Não criar arquivos fora de §7.1 sem registrar a justificativa no `README.md` (seção "Como estender").
4. Seguir exatamente nomes, assinaturas, mensagens e códigos de saída deste documento; mensagens entre aspas neste PRD são literais.
5. Ao final de cada sprint, executar os gates de §12.8 restritos ao escopo já implementado (`pytest --no-cov tests/unit/<pacote>` e `mypy`), e o gate completo nas Sprints 5 e 6.

### 13.2 Sprints

#### Sprint 0 — Fundação do repositório
- [x] Criar a árvore de diretórios de §7.1.1 com `__init__.py` vazios (docstring de módulo) e `projects/.gitkeep`.
- [x] `rpa_3003/__init__.py` (§8.1.1) com `__version__ = "1.0.0"` e verificação de Python.
- [x] `requirements.txt`, `requirements-dev.txt`, `pyproject.toml`, `.gitignore` (§8.6).
- [x] `setup.py` (§8.6.3) com entry point apontando para `rpa_3003.cli:main` (o módulo `cli.py` contém temporariamente `def main(argv=None) -> int: return 0`).
- [x] `README.md` com o esqueleto das 15 seções de §8.6.4.
- **Definition of Done:** `pip install -e .[dev]` conclui em venv limpo com Python 3.12; `python -c "import rpa_3003; print(rpa_3003.__version__)"` imprime `1.0.0`; `ruff check` e `mypy` sem erros.

#### Sprint 1 — Core
- [x] `core/exceptions.py` completo (§8.1.5) + `test_exceptions.py`.
- [x] `core/config.py` (§8.1.6) + `test_config.py` (RF-002 a RF-005).
- [x] `core/logger.py` (§8.1.7, §10) + `test_logger.py` (RF-012 a RF-017).
- [x] `core/credentials.py` (§8.1.8) + `test_credentials.py` (RF-018 a RF-020).
- [x] `core/workflow.py` (§8.1.9) + `test_workflow.py` (RF-006 a RF-011), usando um projeto mínimo criado manualmente em `tmp_path`.
- [x] `core/deploy.py` (§8.1.10) + `test_deploy.py` (RF-055).
- [x] `core/__init__.py` (§8.1.4).
- [x] `rpa_3003/testing.py` (§8.1.11) + `test_testing.py` (RF-057), usando o mesmo projeto mínimo em `tmp_path`.
- **Definition of Done:** todos os critérios de RF-002 a RF-020, RF-055 e RF-057 cobertos por testes verdes; cobertura de `rpa_3003/core` ≥ 90%; `mypy --strict` sem erros; um projeto manual em `tmp_path`, com steps de nome livre chamados por `orchestrate` e um `on_error.py`, executa via `run_project` e gera log conforme a regex de §10.2.

#### Sprint 2 — Utils
- [x] `utils/__init__.py` com imports preguiçosos (§8.2.1).
- [x] `filesystem_utils.py` + testes (RF-034).
- [x] `txt_utils.py` + testes (RF-035).
- [x] `json_utils.py` + testes (RF-036).
- [x] `csv_utils.py` + testes (RF-037).
- [x] `archive_utils.py` + testes (RF-038), incluindo ZIP/TAR maliciosos gerados em fixture.
- [x] `calendar_utils.py` + testes (RF-039) com `freezegun`.
- [x] `crypt_utils.py` + testes (RF-040); DPAPI com marcador `windows`.
- [x] `images_utils.py` + testes (RF-042).
- [x] `pdf_utils.py` + testes (RF-043).
- [x] `email_utils.py` (somente SMTP) + testes (RF-041) com `smtplib` simulado.
- **Definition of Done:** critérios de RF-034 a RF-043 verdes; cobertura de `rpa_3003/utils` ≥ 85%; `import rpa_3003.utils` não importa `PIL`, `pypdf`, `reportlab`, `cryptography` (verificado por `sys.modules` em teste).

#### Sprint 3 — Bots
- [x] `bots/__init__.py` com imports preguiçosos (§8.3.0).
- [x] `browser_selenium.py`: `BrowserType`, `BrowserOptions`, `resolve_driver_path`, `find_edge_executable`, builders, `DriverFactory`, `Browser` + `test_browser_selenium.py` (RF-022 a RF-030).
- [x] `desktop_bot.py`: `Match`, `DesktopBot` + `test_desktop_bot.py` (RF-031 a RF-033).
- [x] `tests/integration/test_browser_real.py` (Chrome e Edge em `file://` local; Edge IE marcado `windows` + `integration`).
- [x] `tests/integration/test_desktop_notepad.py` (`gui`).
- **Definition of Done:** testes de unidade verdes; cobertura de `rpa_3003/bots` ≥ 70%; teste de integração Chrome e Edge verde em uma máquina Windows de referência; nenhum processo de driver órfão após a suíte de integração (verificado com `psutil`).

#### Sprint 4 — CLI
- [x] `templates/scaffold.py` e `templates/__init__.py` (§8.4) + `test_scaffold.py` com um template de teste mínimo (o template `example` real chega na Sprint 5).
- [x] `cli.py` completo (§8.1.3, §9), incluindo `deploy` e `test` + `test_cli.py` (RF-044 a RF-050, RF-056, RF-059).
- [x] `__main__.py` (§8.1.2).
- **Definition of Done:** todos os comandos de §9.2 implementados com os códigos de saída de §9.4; `rpa3003 --version` e `python -m rpa_3003 --version` imprimem `rpa3003 1.0.0`; cobertura de `cli.py` + `templates` ≥ 85%.

#### Sprint 5 — Templates
- [x] `templates/example/template.json` e todos os `.tpl` com o conteúdo exato de §11.3.
- [x] Ajustar `setup.py`/`package_data` e verificar a presença do template na wheel (`python -m build` e inspeção do `.whl`).
- [x] `README.md` completo (§8.6.4).
- [x] `templates/example/tests/*.tpl` com o conteúdo exato de §11.3 e `tests/fixtures` em `runtime_dirs`.
- [x] Teste: projeto gerado passa em `validate`, `ruff check` (regra §11.4), executa em `dev` e `prd` com código `0` e `rpa3003 test` aprova os 8 testes em `dev` e `prd`.
- **Definition of Done:** RF-001, RF-051, RF-052, RF-053, RF-054 e RF-058 verdes; `pip install dist/*.whl` em venv limpo seguido de `rpa3003 create x && rpa3003 run x` retorna `0`.

#### Sprint 6 — Testes, consolidação e gates finais
- [x] `tests/e2e/test_create_and_run.py` (OBJ-03, OBJ-04, OBJ-05 e fluxo de deploy do RF-056).
- [x] `tests/performance/test_startup_times.py` (RNF-003).
- [x] `tests/integration/test_credentials_windows.py` (RF-018 real com `cmdkey`).
- [ ] Executar a suíte completa em Windows Server 2022 e Windows 11 com Python 3.12 e 3.13.
- [x] Verificar todos os mínimos de cobertura de §12.4.
- [x] Revisão final contra o checklist de §13.3.
- **Definition of Done:** gates de §12.8 verdes; cobertura global ≥ 85%; todos os RF Must e Should implementados e testados; RF Could (OCR) implementado ou registrado no `README.md` como pendente com o motivo.

### 13.3 Checklist final de aceite do framework

- [x] Todos os 8 recursos de §5.13 implementados e rastreados aos testes.
- [x] Todos os arquivos de §7.1 existem e seguem §8.
- [x] Toda linha de log gerada no E2E casa com a regex de §10.2 (formato `[YYYY-MM-DD HH:MM:SS] [LEVEL] [nome_script] [linha] [user] mensagem`).
- [x] Nenhuma senha em logs, exceções ou argumentos de linha de comando.
- [x] O `on_error.py` do projeto executa em todos os cenários de falha testados, e nunca em execuções bem-sucedidas.
- [x] Códigos de saída conforme §9.4.
- [x] `mypy --strict` e `ruff` sem erros.

---

## 14. Riscos e Mitigações

| ID | Risco | Probabilidade | Impacto | Mitigação |
|---|---|---|---|---|
| R-01 | IEDriver falha ao iniciar o Edge em modo IE (zoom ≠ 100%, Modo Protegido divergente entre zonas, IE ESC em Windows Server, chave FEATURE_BFCACHE ausente) | Alta | Alto | `IE_MODE_CHECKLIST` anexado à mensagem de erro; opções `ie_ignore_zoom_level`/`ie_ignore_protected_mode` disponíveis (desligadas por padrão); seção do README com o passo a passo; teste de integração dedicado |
| R-02 | Digitação lenta/instável no IEDriver 64 bits | Média | Médio | Recomendar e documentar IEDriverServer **32 bits**; `RPA3003_DRIVERS_DIR` permite fixar a versão |
| R-03 | Janelas novas no modo IE demoram a aparecer em `window_handles` | Média | Médio | `switch_to_window` com polling até o timeout |
| R-04 | Selenium Manager bloqueado por proxy/firewall corporativo | Alta | Alto | Precedência de `driver_path` e `RPA3003_DRIVERS_DIR` (RF-028); RNF-014; documentação de `SE_OFFLINE=true` |
| R-05 | Atualização automática do navegador quebra compatibilidade com driver fixo | Média | Alto | Selenium Manager por padrão (resolve a versão correta); quando houver driver fixo, a falha gera `DriverInitializationError` com versões detectadas |
| R-06 | Bloqueio de arquivo de log no Windows durante rotação/retenção | Média | Médio | Nome datado sem renomeação (ADR-03); `_safe_retention` ignora arquivos bloqueados; `catch=True` |
| R-07 | Execuções concorrentes do mesmo projeto intercalando logs e disputando o sistema-alvo | Média | Alto | Lock de instância única (RF-011); `run_id` no cabeçalho |
| R-08 | Credenciais cadastradas em conta diferente da conta de serviço do Agendador | Alta | Alto | Mensagem de `CredentialNotFoundError` cita o usuário atual e o comando de cadastro; UC-03 e README orientam executar `rpa3003 cred set` com `runas /user:<conta_servico>` |
| R-09 | Automação desktop falha com sessão bloqueada/RDP minimizado | Alta | Alto | Fora de escopo declarado; README orienta manter sessão ativa (auto-logon dedicado ou `tscon` para console); `DesktopError` com mensagem explicativa quando `screenshot` retorna imagem preta |
| R-10 | Escala de DPI diferente de 100% desalinha coordenadas e imagens | Alta | Médio | DPI awareness per-monitor no `DesktopBot`; imagens de referência capturadas na mesma escala do servidor; documentação |
| R-11 | Servidor SMTP corporativo recusa a conexão ou a autenticação (porta bloqueada, TLS exigido, autenticação básica desativada no Microsoft 365) | Média | Médio | `SmtpConfig` suporta STARTTLS, SSL e relay interno sem autenticação; mensagens de `EmailError` indicam host, porta e tipo de falha; README orienta solicitar à infraestrutura um relay SMTP liberado para o servidor de robôs |
| R-12 | Caminhos acima de 260 caracteres | Média | Médio | RNF-008; `safe_filename` com `max_length`; mensagem com instrução de `LongPathsEnabled` |
| R-13 | Arquivos CSV/TXT legados em `cp1252` | Alta | Baixo | Detecção de encoding com cadeia de fallback (RF-035) |
| R-14 | Antivírus bloqueia ou coloca em quarentena drivers baixados | Média | Alto | `RPA3003_DRIVERS_DIR` em pasta liberada pela equipe de segurança |
| R-15 | `pywin32` sem DLLs registradas após instalação em venv | Média | Médio | Instrução de `pywin32_postinstall.py -install` no README; teste de fumaça `import win32cred` na Sprint 0 |
| R-16 | `zoneinfo` sem base de fusos no Windows | Alta | Médio | Dependência obrigatória `tzdata` |
| R-17 | Vazamento de senha em log por concatenação manual | Média | Alto | Mascaramento automático (RF-017); `sensitive=True` nos métodos de digitação; teste OBJ-05 |
| R-18 | Path traversal em arquivos compactados recebidos | Baixa | Alto | Validação de membros no ZIP e `filter="data"` no TAR (RF-038) |
| R-19 | Processos órfãos de `chromedriver`/`msedgedriver`/`IEDriverServer` acumulando em servidores | Média | Médio | `quit()` idempotente com encerramento por PID do serviço (RF-030); o template chama `quit` em `finaliza_processo` (sucesso) e em `on_error` (falha) |
| R-20 | `pyautogui.FAILSAFE` interrompe o robô quando o mouse vai ao canto | Baixa | Baixo | Mantido ativo por segurança; `DesktopBot(failsafe=False)` para servidores dedicados |
| R-21 | Divergência entre `dev` e `prd` por promoção incompleta ou edição direta em `prd` | Média | Médio | `rpa3003 deploy` copia todo `workflows/dev` com plano por hash (RF-055); `--dry-run` mostra arquivos só de `prd` (`=`); README proíbe editar `prd` diretamente; revisão de código antes do deploy |
| R-22 | Incompatibilidade de `pywinauto` com novas versões do Python | Baixa | Médio | Import tardio (só afeta `DesktopBot`); CI em 3.12 e 3.13 |
| R-23 | Deploy durante uma execução em `prd`, ou rename bloqueado por arquivo aberto (editor, antivírus, Explorer) no Windows | Média | Alto | Lock de `prd` compartilhado com o `run_project` (código `5`); retentativas de rename; staging + backup + rollback automático garantem que `prd` nunca fique parcial (RF-055) |
| R-24 | Deploy de código não testado ou alteração indevida em `global_vars.py` afetando `prd` sem deploy | Média | Alto | Confirmação obrigatória e `--dry-run`; README orienta `run --env dev` antes do deploy; diferenças por ambiente restritas a `SETTINGS`/`CREDENTIAL_TARGETS`; backups dos 10 últimos deploys para restauração |
| R-25 | Pytest executado na pasta do projeto herda o `pyproject.toml` do framework (cobertura de `rpa_3003`, `--cov-fail-under`) e falha | Média | Médio | `tests/pytest.ini` próprio em cada projeto; `rpa3003 test` sempre passa o caminho `tests` como argumento; `norecursedirs` inclui `projects` no framework; README orienta `python -m pytest tests` |
| R-26 | Testes de projeto gravando em `data/`/`logs/` reais, usando credenciais reais ou acionando sistemas-alvo | Média | Alto | `build_test_context` redireciona pastas para `tmp_path`; fixture `credentials` em memória; marcadores `integration`/`gui` desativados por padrão (RF-057, RF-058) |
| R-27 | `pytest` ausente em servidores de produção | Alta | Baixo | Extra `rpa-3003[test]`; `rpa3003 test` informa o comando de instalação e retorna `4` |

---

## 15. Glossário

| Termo | Definição |
|---|---|
| **Agendador de Tarefas** | Serviço nativo do Windows (Task Scheduler) usado para disparar execuções em `prd`. |
| **Alias de credencial** | Nome lógico (ex.: `SISTEMA_ALVO`) usado no código, mapeado para um *target* por ambiente em `global_vars.py`. |
| **Backup de deploy** | Cópia da versão anterior de `workflows/prd` guardada em `.deploy_backups/prd_<AAAAMMDD-HHMMSS>/`, com o manifesto `deploy.json`. |
| **BusinessError** | Exceção para violação de regra de negócio; gera código de saída `3` e não é retentada. |
| **Conta de serviço** | Usuário do Windows dedicado à execução de robôs; dono das credenciais no Credential Manager. |
| **Credential Manager** | Gerenciador de Credenciais do Windows; armazena credenciais genéricas por usuário. |
| **Deploy** | Comando `rpa3003 deploy <nome_projeto>`: promoção planejada, atômica e auditada de `workflows/dev` para `workflows/prd`. |
| **DPAPI** | Data Protection API do Windows; criptografa dados vinculados ao usuário ou à máquina. |
| **DPI awareness** | Configuração do processo para usar coordenadas físicas de tela, evitando desalinhamento em escalas diferentes de 100%. |
| **Driver** | Executável que traduz comandos WebDriver para o navegador (`chromedriver.exe`, `msedgedriver.exe`, `IEDriverServer.exe`). |
| **Dry-run** | Simulação do deploy (`--dry-run`) que exibe o plano sem alterar arquivos. |
| **Edge em modo IE** | Recurso do Microsoft Edge que renderiza páginas com o motor do Internet Explorer 11 (MSHTML), controlado via IEDriver com `attach_to_edge_chrome`. |
| **ExecutionContext** | Objeto compartilhado entre os steps de uma execução (ambiente, caminhos, logger, `run_id`, `shared`). |
| **Fernet** | Esquema de criptografia simétrica autenticada (AES-128-CBC + HMAC-SHA256) da biblioteca `cryptography`. |
| **Fixture** | Recurso preparado pelo pytest para um teste (ex.: `context`, `step`, `credentials` no `conftest.py` do projeto). |
| **IEDriver / IEDriverServer** | Driver do Selenium para o motor do Internet Explorer, usado no modo IE do Edge. |
| **Lock de instância única** | Arquivo `.rpa3003_<env>.lock` que impede execuções simultâneas do mesmo projeto e ambiente. |
| **loguru** | Biblioteca de logging adotada como interface única do framework. |
| **MoSCoW** | Priorização em Must, Should, Could e Won't. |
| **on_error** | Módulo opcional `workflows/<env>/on_error.py` com `run(context)`, chamado pelo framework somente quando uma exceção sai de `orchestrate` (P-38). |
| **orchestrate** | Função `orchestrate(context, steps)` do `main.py` que chama os steps na ordem do processo e repassa os dados entre eles (P-37). |
| **Promoção** | Atualização revisada de `workflows/prd` com o código de `workflows/dev`, realizada por `rpa3003 deploy`. |
| **Retenção** | Período (180 dias) após o qual arquivos de log são excluídos automaticamente. |
| **Rotação** | Abertura de um novo arquivo de log a cada dia (meia-noite local). |
| **RPA** | Robotic Process Automation: automação de tarefas repetitivas por software que opera interfaces de sistemas. |
| **RPASystemError** | Exceção para falha técnica (sistema indisponível, timeout); gera código de saída `1` e é retentável. |
| **run_id** | Identificador único de execução no formato `AAAAMMDD-HHMMSS-xxxxxx`. |
| **Scaffold** | Geração da estrutura inicial de um projeto a partir de um template. |
| **Selenium Manager** | Componente do Selenium 4 que localiza ou baixa automaticamente o driver compatível com o navegador instalado. |
| **Sink** | Destino de saída de logs no loguru (console ou arquivo). |
| **Staging** | Diretório temporário `workflows/.prd_staging_<token>/` onde o deploy monta a nova versão de `prd` antes da troca. |
| **Step** | Módulo Python de workflow, de nome livre, com a função `run(context, ...)`; chamado pelo `main.py` com `steps.<nome>.run(context, ...)` (P-28). |
| **Target** | Nome de uma credencial genérica no Credential Manager (ex.: `rpa3003/conciliacao_bancaria/prd/portal_banco`). |
| **Testes de projeto** | Testes pytest em `projects/<nome>/tests/`, executados com `rpa3003 test`, que validam funções, módulos e steps do projeto em `dev` ou `prd` de forma isolada. |
| **Workflow** | Sequência de steps de um projeto em um ambiente, definida pelo `orchestrate` do `main.py`. |
| **Zip slip** | Ataque em que um arquivo compactado contém caminhos (`../`) que gravam arquivos fora do diretório de extração. |

