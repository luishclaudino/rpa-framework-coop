# Limitações e pendências

Estado do framework na versão 1.0.0: o que está em aberto, os comportamentos conhecidos que podem
surpreender e as limitações assumidas pelo desenho.

## Pendências

| Item | Situação | Próximo passo |
|---|---|---|
| Validação em Windows Server 2022 (PRD §13.2, Sprint 6) | A suíte completa passou no Windows 11 com Python 3.12 e 3.13, inclusive `-m integration`. Falta uma máquina Windows Server 2022. O item segue desmarcado no PRD | Rodar os gates, `-m integration` e `-m gui` num Windows Server 2022 (máquina de homologação ou um runner de CI `windows-2022`; um arquivo de CI fica fora de §7.1 e precisa de registro no README §14) |
| Mascaramento no traceback | O patcher do logger mascara só a **mensagem** do registro (o RF-017 limita o mascaramento a ela). O traceback anexado por `logger.exception`/`logger.opt(exception=...)` não passa pelo patcher: `raise RPASystemError(f"... {senha}")` vaza a senha na última linha do traceback. O README (§9) e esta documentação alertam os desenvolvedores | Decidir se o framework deve mascarar também o traceback (por exemplo, formatando a exceção num `format` próprio ou num sink customizado em `core/logger.py`). Exige decisão do responsável pelo PRD |

## Comportamentos conhecidos

| Comportamento | Impacto | Contorno |
|---|---|---|
| `rpa3003 deploy` com a entrada redirecionada de `NUL` (`< NUL`) | No Windows, `isatty()` é verdadeiro para o dispositivo `NUL`. O comando mostra a pergunta, lê fim de arquivo como "não" e sai com `Deploy cancelado.` e código `0`, em vez do código `2` de execução não interativa. Uma automação pode achar que o deploy foi aplicado | Sempre usar `--yes` em automação. Correção possível no `cli.py`: tratar a leitura vazia (EOF) na confirmação como entrada não interativa |
| Nomes de projeto longos | Com mais de 25 caracteres, linhas de docstring do projeto gerado passam de 100 colunas e o `ruff` do projeto acusa `E501` (a regra §11.4.4 só vale para nomes curtos). A execução não é afetada | Preferir nomes até 25 caracteres, ou quebrar as linhas no template (exige ajuste do §11.3) |
| Lista de providers de credenciais repetida | `windows`/`env`/`memory` aparecem em `_PROVIDERS` (`credentials.py`), `_CREDENTIAL_PROVIDERS` e no `Literal` de `FrameworkSettings` (`config.py`) e em `_PROVIDER_CHOICES` (`cli.py`). O README §14 cita só `_PROVIDERS` | Ao adicionar um provider selecionável, alterar os quatro pontos (veja [Receitas](06-receitas-de-extensao.md#novo-provider-de-credenciais)); uma refatoração pode derivar os três últimos de `_PROVIDERS` sem violar as camadas, desde que `config.py` não importe `credentials.py` |
| Ordem de imports dentro do `core` sem teste | A ADR-01 é verificada por `ast` para `utils` e `bots`, mas não para `exceptions ← config ← logger ← credentials ← workflow ← deploy` | Revisar na mão; um teste no molde de `test_utils_init.py` cobriria |
| Modo IE depende de comandos nativos | `_IeModeWebElement` substitui `is_displayed`/`get_attribute` do Selenium (que falham no IE11). Uma atualização do Selenium ou uma refatoração do `Browser` pode reintroduzir os *atoms* JavaScript, e os testes de unidade não detectam | Rodar `pytest --no-cov -m integration tests/integration/test_browser_real.py` a cada atualização do Selenium |
| `getattr(steps, nome)` | Funciona em tempo de execução, mas escapa da validação estática e da falha rápida | Documentado; usar sempre `steps.<nome>` |
| `rpa3003 cred set --provider env` ou `memory` | Grava só no processo do CLI, que termina em seguida | Documentado; usar `windows` para cadastro persistente |
| Agendador encerrando a tarefa por tempo | O lock pertence ao processo `python main.py`, filho do `rpa3003`. Se o filho sobreviver ao encerramento do pai, as execuções seguintes saem com código `5` até ele terminar | Conferir e encerrar o processo; o lock de um processo morto é recuperado sozinho |

## Limitações do desenho

Decisões assumidas no PRD (com os trade-offs nos ADRs):

- **`main.py` e `global_vars.py` compartilhados** por `dev` e `prd`: alterações neles valem para
  produção sem deploy (ADR-04, ADR-13).
- **Deploy local ao projeto**: não publica em outros servidores nem integra com Git; não há
  comando de rollback (a restauração de um backup é manual).
- **Credential Manager por usuário**: credenciais precisam ser cadastradas na conta que executa
  o robô, em cada servidor (`CRED_PERSIST_LOCAL_MACHINE`).
- **Um pacote `workflows` por processo**: projetos rodam em subprocessos; não é possível executar
  dois projetos no mesmo interpretador.
- **Mesmo arquivo de log** para execuções do mesmo projeto no mesmo dia (inclusive `dev` e `prd`);
  as linhas podem intercalar. Separe pelo `run_id`.
- **Screenshots fora da retenção** de 180 dias dos logs.
- **E-mail só por envio SMTP**: sem leitura de caixa postal, Outlook, EWS ou Microsoft Graph.
- **ZIP com senha** só na extração (ZipCrypto); a criação não é suportada pela biblioteca
  padrão.
- **Automação desktop** exige sessão interativa desbloqueada, opera no monitor primário e depende
  de escala de exibição estável.
- **Downloads no modo IE** não são controlados pelo IEDriver.
- **OCR** depende do Tesseract instalado na máquina (extra `ocr`).
- **Testes de performance** só rodam em Windows.

## Como registrar uma nova pendência

1. Se for divergência do PRD, registre-a no README, §14 ("Ajustes em relação ao texto do PRD").
2. Se for limitação ou comportamento conhecido, acrescente-a aqui com impacto e contorno.
3. Se afetar quem escreve robôs, inclua-a também em
   [Solução de problemas](../usuario/11-solucao-de-problemas.md).
