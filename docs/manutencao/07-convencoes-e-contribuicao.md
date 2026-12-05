# Convenções e contribuição

## O PRD é a fonte da verdade

`PRD_claude.md` é **normativo**:

- **DEVE/NÃO DEVE** seguem a RFC 2119.
- **Toda assinatura Python** do PRD é contrato: nomes, parâmetros, tipos, valores padrão e
  exceções exatos.
- **Mensagens entre aspas** no PRD são literais: copie sem alterar (os testes comparam o texto).
- As premissas **P-01 a P-38** (§1.5) resolvem ambiguidades e valem como requisito. Os ADRs
  ficam em §7.3.

Mapa útil:

| Seção | Conteúdo |
|---|---|
| §1.5 | Premissas |
| §5 | Requisitos funcionais (RF) com critérios de aceitação |
| §6 | Requisitos não funcionais (RNF) |
| §7 | Arquitetura, árvore de arquivos, ADRs, padrões, convenções |
| §8 | API de cada arquivo |
| §9 | CLI e códigos de saída |
| §10 | Logging |
| §11 | Conteúdo exato do template |
| §12 | Testes |
| §13 | Sprints e checklist de aceite |
| §14 | Riscos |

Antes de mexer num módulo, leia a seção dele em §8 e os RFs citados.

Quando o código precisa divergir do texto do PRD (um conflito com o lint, uma ambiguidade, um
erro do PRD), a divergência é registrada no `README.md`, §14, tabela "Ajustes em relação ao
texto do PRD", com o motivo.

## Convenções de código

Do PRD (§7.7, P-01, RNF-006):

| Tema | Regra |
|---|---|
| Idioma | Identificadores em inglês. Docstrings (estilo Google), mensagens de log, de exceção e saídas do CLI em português do Brasil |
| Cabeçalho de módulo | Docstring, linha em branco (exigida pelo `ruff format`), `from __future__ import annotations` |
| `__all__` | Exatamente os símbolos públicos listados em §8 |
| Caminhos | Parâmetros com o alias `StrPath` (`core/config.py`), convertidos com `Path(...)`; `pathlib`, nunca `/` fixo nem `os.path` |
| Tipos auxiliares | Constantes com `Final`; enums com `StrEnum`; dataclasses com `slots=True` (e `frozen=True` quando imutáveis) |
| Tempos | Segundos em `float`; sufixo `_s` quando houver ambiguidade (`delay_s`); `timeout` é sempre em segundos |
| Exceções de terceiros | Sempre encapsuladas: `except OSError as exc: raise FileOperationError(...) from exc` |
| Logger | `log = get_logger()` no nível do módulo |
| `print` | Só nos handlers do `cli.py` |
| Lint e tipos | `mypy --strict`; `ruff` com `E,F,W,I,N,UP,B,S,SIM,PTH,RUF,ANN`, linha de 100 colunas |
| `noqa` | Só com a regra e o motivo: `# noqa: ANN401 - PEP 562 devolve símbolos heterogêneos`. Quando uma assinatura contratual do PRD conflita com o lint, a assinatura vence |
| Segurança | Nenhuma senha em código, log, exceção ou argumento de CLI. `Credential` mascara a senha; o logger mascara segredos registrados |
| Arquivos | Escritas atômicas (temporário + `os.replace`, com retentativas para `PermissionError`); UTF-8; subprocessos com `-X utf8` |
| Windows | `pywin32`/`pywinauto` importados dentro das funções; o pacote deve importar em Linux |
| Imports pesados | Nunca no `__init__.py` dos pacotes; use os exports preguiçosos |

## Arquivos novos

Nenhum arquivo fora da árvore de §7.1 (pacote) e §12.3 (testes) sem registrar a justificativa no
`README.md`, seção 14, tabela "Arquivos adicionados fora de §7.1 / §12.3". Isso inclui módulos,
arquivos de teste, configuração de CI e documentação.

## Fluxo de uma mudança

1. **Entenda o contrato**: leia o RF, a seção de §8 e os testes existentes do módulo.
2. **Crie um branch** a partir do branch principal.
3. **Implemente com testes** na mesma mudança (estrutura de §12.3; casos mínimos de §12.6).
4. **Rode os gates** (Python 3.12 ou 3.13):

   ```powershell
   ruff check rpa_3003 tests
   ruff format --check rpa_3003 tests
   mypy
   pytest
   ```

   E os mínimos de cobertura por pacote, se tocou no pacote (veja
   [Ambiente de desenvolvimento](02-ambiente-de-desenvolvimento.md#gates-de-qualidade)).
5. **Rode as suítes especiais quando cabível**:
   - mexeu em `browser_selenium.py` ou atualizou o Selenium: `pytest --no-cov -m integration
     tests/integration/test_browser_real.py`;
   - mexeu em `credentials.py`: `pytest --no-cov -m integration
     tests/integration/test_credentials_windows.py`;
   - mexeu em `setup.py`, `MANIFEST.in` ou nos templates: `pytest --no-cov -m integration
     tests/integration/test_packaging.py`;
   - mexeu em `desktop_bot.py`: `pytest --no-cov -m gui`, com o Bloco de Notas fechado e sem
     usar o computador durante o teste.
6. **Atualize a documentação**: README (seções afetadas e §14), `docs/`, os agentes do Copilot
   (veja abaixo) e, se for o caso, o PRD.
7. **Abra o pull request** com a checklist abaixo.

## Checklist de revisão

- [ ] Assinaturas, mensagens e códigos de saída conferem com o PRD (ou o ajuste está no README §14)
- [ ] Camadas respeitadas (ADR-01), inclusive a ordem interna do `core`, que não tem teste automático
- [ ] Nenhum import pesado ou de Windows no nível de módulo de `__init__.py`
- [ ] Exceções de terceiros encapsuladas, com a categoria certa (negócio × sistema × configuração)
- [ ] Nenhum segredo em log, exceção ou argumento
- [ ] Escritas em disco atômicas
- [ ] `__all__` atualizado
- [ ] Testes cobrindo sucesso, erro e bordas; gates verdes; cobertura mínima mantida
- [ ] Arquivos novos registrados no README §14
- [ ] `docs/` atualizado (guia do usuário, referência ou manutenção)
- [ ] Catálogo e regras do agente `rpa-developer` atualizados, se a API pública ou o fluxo do robô mudou
- [ ] Projetos existentes continuam funcionando (ou a quebra está descrita nas notas da versão)

## Agentes do GitHub Copilot

`.github/agents/rpa-developer.agent.md` e `.github/agents/fw-developer.agent.md` são agentes
personalizados do Copilot: um cabeçalho YAML (`name`, `description`, `argument-hint`,
`handoffs`...) e um corpo em Markdown com as instruções. Eles são documentação executável: se
ficarem desatualizados, o `rpa-developer` reimplementa nos robôs o que o framework já oferece,
ou chama funções que não existem mais.

O que manter:

| Mudança no framework | Atualize no agente |
|---|---|
| `__all__` de um módulo de `utils`, métodos públicos de `Browser`/`DesktopBot`, API de `core` ou de `testing` | A linha do módulo na seção "Catálogo do framework" do `rpa-developer` |
| Exceção nova ou renomeada | A lista de exceções do catálogo |
| Algo que os robôs costumavam escrever à mão e agora o framework faz | Uma linha na tabela "Em vez de escrever isto, use aquilo" |
| Estrutura do projeto, regras de steps, template, CLI | As seções "Como um projeto funciona", "Testes do projeto" e "Fluxo de trabalho" |
| Limitação removida ou nova | "Limitações conhecidas" do `rpa-developer` e [Limitações e pendências](09-limitacoes-e-pendencias.md) |
| Arquitetura, convenções, gates, comandos de desenvolvimento | O `fw-developer`, o `.github/copilot-instructions.md` (e o `CLAUDE.md`) |
| Layout do repositório, regras que valem para qualquer mudança, critérios de revisão | `.github/copilot-instructions.md` |

`.github/copilot-instructions.md` é aplicado a todo pedido ao Copilot, com ou sem agente
selecionado, inclusive na revisão de código do GitHub.com. Quando há agente, as instruções dele
são somadas às do arquivo e prevalecem em caso de conflito. Por isso o arquivo traz só o que vale
para qualquer mudança (resumo, layout, comandos, regras comuns e o que verificar na revisão) e
deve continuar curto: a recomendação do GitHub é no máximo duas páginas.

Regras de forma:

- o corpo de cada agente fica abaixo de 30.000 caracteres (limite do GitHub.com);
- arquivos são citados como caminhos entre crases (`docs/usuario/08-utilitarios.md`), não como
  links Markdown, para não serem anexados ao contexto do chat a cada mensagem;
- o catálogo traz nomes (e parâmetros só quando ajudam a escolher); as assinaturas completas
  ficam em `docs/`;
- `handoffs` e `argument-hint` só têm efeito no VS Code; o GitHub.com os ignora, e as instruções
  do corpo cobrem a passagem de um agente para o outro;
- `disable-model-invocation: true` no `fw-developer` impede que outro agente o acione sozinho.

Para conferir um módulo do catálogo contra o código:

```powershell
python -X utf8 -c "import importlib; m = importlib.import_module('rpa_3003.utils.csv_utils'); print(sorted(m.__all__))"
```

## Sprints do PRD

A implementação inicial seguiu as sprints de §13.2 (0 a 6). Ao concluir uma sprint, depois de
verificar a Definition of Done, os itens entregues e verificados são marcados como `- [x]` no
PRD; itens pendentes ficam desmarcados e são relatados. No estado atual, só o item "Executar a
suíte completa em Windows Server 2022 e Windows 11 com Python 3.12 e 3.13" da Sprint 6 está em
aberto (veja [Limitações e pendências](09-limitacoes-e-pendencias.md)).

## Mensagens de commit

O histórico usa mensagens curtas em português, descrevendo o que foi entregue. Para mudanças
depois das sprints, prefira uma linha de resumo no imperativo (`Adiciona xlsx_utils`,
`Corrige rollback do deploy quando prd está bloqueado`) e, no corpo, o porquê e o RF/ADR
afetado.
