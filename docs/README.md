# Documentação do rpa_3003

Documentação para desenvolvedores do framework RPA `rpa_3003` (versão 1.0.0). Ela segue duas
trilhas: quem **constrói robôs** com o framework e quem **mantém ou modifica** o próprio
framework. O [`README.md`](../README.md) da raiz continua sendo o resumo de consulta rápida. Os
documentos abaixo detalham cada assunto com o comportamento real do código, os motivos das
decisões e as armadilhas conhecidas.

## Por onde começar

| Você quer... | Comece por |
|---|---|
| Instalar o framework e rodar o primeiro projeto | [Instalação e primeiro projeto](usuario/01-instalacao-e-primeiro-projeto.md) |
| Construir um robô real, do zero ao agendamento | [Tutorial: um robô completo](usuario/02-tutorial-robo-completo.md) |
| Entender um erro, um código de saída ou um log | [Solução de problemas](usuario/11-solucao-de-problemas.md) e [Exceções e códigos de saída](referencia/excecoes-e-codigos-de-saida.md) |
| Consultar a assinatura de uma função | [Referência da API](referencia/api.md) |
| Corrigir um bug ou mudar o comportamento do framework | [Arquitetura](manutencao/01-arquitetura.md), [Ambiente de desenvolvimento](manutencao/02-ambiente-de-desenvolvimento.md) e [Convenções e contribuição](manutencao/07-convencoes-e-contribuicao.md) |
| Adicionar navegador, utilitário, template, provider ou comando | [Receitas de extensão](manutencao/06-receitas-de-extensao.md) |

## Guia do usuário: construir robôs

1. [Instalação e primeiro projeto](usuario/01-instalacao-e-primeiro-projeto.md): requisitos,
   instalação na estação e no servidor, criação de um projeto e anatomia de cada arquivo gerado.
2. [Tutorial: um robô completo](usuario/02-tutorial-robo-completo.md): portal web, CSV, regra de
   negócio, PDF e e-mail, com testes, deploy e agendamento.
3. [Workflow, steps e tratamento de erros](usuario/03-workflow-steps-e-erros.md): `orchestrate`,
   steps de nome livre, `ExecutionContext`, retentativas, `on_error.py`, lock e códigos de saída.
4. [Configuração e credenciais](usuario/04-configuracao-e-credenciais.md): `global_vars.py`,
   variáveis `RPA3003_*`, providers de credencial e conta de serviço.
5. [Logging](usuario/05-logging.md): formato, arquivos, rotação, mascaramento de segredos e uso
   no código.
6. [Navegadores](usuario/06-navegadores.md): `Browser`, `BrowserOptions`, drivers, downloads e
   modo IE.
7. [Automação desktop](usuario/07-automacao-desktop.md): `DesktopBot`, imagens, teclado, janelas
   e requisitos de sessão.
8. [Utilitários](usuario/08-utilitarios.md): arquivos, TXT, JSON, CSV, ZIP/TAR, datas,
   criptografia, e-mail, imagens e PDF.
9. [Testes do projeto](usuario/09-testes-do-projeto.md): fixtures, helpers de
   `rpa_3003.testing`, marcadores e testes de `dev` e `prd`.
10. [Deploy e operação](usuario/10-deploy-e-operacao.md): promoção `dev → prd`, backups,
    Agendador de Tarefas, monitoramento e atualização do framework.
11. [Solução de problemas](usuario/11-solucao-de-problemas.md): sintomas, causas e correções.

## Referência

- [CLI `rpa3003`](referencia/cli.md): todos os comandos, opções, saídas e códigos de saída.
- [API pública](referencia/api.md): assinaturas de `core`, `templates` e exports do pacote (os
  módulos de `bots`, `utils` e `testing` têm a referência nos seus guias).
- [Exceções e códigos de saída](referencia/excecoes-e-codigos-de-saida.md): hierarquia
  completa, classificação e quem lança o quê.

## Guia do mantenedor: manter e modificar o framework

1. [Arquitetura](manutencao/01-arquitetura.md): camadas, decisões (ADRs), padrões por módulo,
   fluxos e invariantes que não podem quebrar.
2. [Ambiente de desenvolvimento](manutencao/02-ambiente-de-desenvolvimento.md): Python 3.12,
   venv, gates de qualidade e problemas conhecidos do ambiente Windows.
3. [Por dentro do core](manutencao/03-por-dentro-do-core.md): `exceptions`, `config`, `logger`,
   `credentials`, `workflow` e `deploy`.
4. [Por dentro de bots, utils, CLI e templates](manutencao/04-por-dentro-de-bots-utils-cli-e-templates.md):
   inclui o `testing.py`.
5. [Testes do framework](manutencao/05-testes-do-framework.md): estrutura, fixtures,
   marcadores, cobertura e cuidados com testes reais.
6. [Receitas de extensão](manutencao/06-receitas-de-extensao.md): passo a passo para cada ponto
   de extensão.
7. [Convenções e contribuição](manutencao/07-convencoes-e-contribuicao.md): regras de código,
   relação com o PRD e checklist de revisão.
8. [Versionamento e distribuição](manutencao/08-versionamento-e-distribuicao.md): versão,
   build, wheel e publicação interna.
9. [Limitações conhecidas e pendências](manutencao/09-limitacoes-e-pendencias.md).

## Agentes do GitHub Copilot

O repositório traz dois agentes personalizados em `.github/agents/`, usados no chat do Copilot
(VS Code: seletor de agentes; GitHub.com e Copilot CLI: escolha do agente na tarefa):

| Agente | Para quê | Edita |
|---|---|---|
| `rpa-developer` | Construir e manter robôs reaproveitando `core`, `utils` e `bots`; usa bibliotecas de terceiros só para necessidades específicas do robô. Quando falta algo genérico, escreve um "Pedido de mudança no framework" | Só `projects/<nome>/` (nunca `workflows/prd/`) |
| `fw-developer` | Evoluir o framework (utils, bots, core, CLI, templates) seguindo o PRD, as camadas e os gates, e manter `docs/` e o catálogo do `rpa-developer` em dia | `rpa_3003/`, `tests/`, `docs/`, README, empacotamento e os próprios agentes |

Além dos agentes, `.github/copilot-instructions.md` é aplicado automaticamente a todo pedido ao
Copilot no repositório (chat, agente de código e revisão de código): resume o framework, o
layout, os comandos e as regras que valem para qualquer mudança, e indica qual agente usar.

O `fw-developer` não é acionado automaticamente por outro agente: mudanças no framework afetam
todos os robôs instalados, então o usuário escolhe esse agente de forma explícita (no VS Code,
pelo botão de handoff que o `rpa-developer` oferece). Como manter os agentes atualizados está em
[Convenções e contribuição](manutencao/07-convencoes-e-contribuicao.md#agentes-do-github-copilot).

## Fonte da verdade

O [`PRD_claude.md`](../PRD_claude.md) é **normativo**: assinaturas, mensagens entre aspas e
códigos de saída descritos nele são contrato. Estes documentos explicam o PRD e o código, mas não
os substituem. Se encontrar divergência entre um documento daqui e o código, o código (validado
pelos testes) e o PRD prevalecem: corrija o documento. Os desvios intencionais em relação ao
texto do PRD ficam na seção 14 do `README.md` ("Ajustes em relação ao texto do PRD").

## Convenções desta documentação

- Comandos em **PowerShell**, no Windows. `rpa3003 <comando>` e `python -m rpa_3003 <comando>`
  são equivalentes.
- Os exemplos usam o projeto `conciliacao_bancaria` e a instalação em `C:\rpa\rpa-framework`
  (com o venv em `C:\rpa\venv`). Ajuste para o seu ambiente.
- Saídas de console e de log seguem as de execuções reais do framework 1.0.0. Horários, usuários,
  caminhos e números de linha variam.
- "Projeto" é um robô (uma pasta em `projects/`); "framework" é o pacote `rpa_3003`.
