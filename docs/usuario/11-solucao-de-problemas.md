# Solução de problemas

Organizado por sintoma. Comece sempre pelo código de saída e pelas linhas `[ERROR]` do log do dia
(`logs\<projeto>_AAAA-MM-DD.log`).

## Instalação e CLI

| Sintoma | Causa | Solução |
|---|---|---|
| `rpa3003` não é reconhecido como comando | `Scripts` do venv fora do `PATH` | Ative o venv ou use `python -m rpa_3003` |
| `rpa3003` falha com `No module named '...'` de um pacote que você não usa | Outro `rpa3003.exe` (de outro venv ou projeto) aparece antes no `PATH` | Use `python -m rpa_3003`, ou o caminho completo `C:\rpa\venv\Scripts\rpa3003.exe` |
| `Projeto 'x' não encontrado em <dir>` (código `4`) | O CLI está olhando outro diretório de projetos | Passe `--projects-dir` ou defina `RPA3003_PROJECTS_DIR` com caminho absoluto. O padrão é `projects` relativo ao diretório **atual** |
| `Nome de projeto inválido 'x': ...` | Nome fora da regra (`^[a-z][a-z0-9_]{2,49}$`), palavra reservada ou nome de módulo da biblioteca padrão (`email`, `csv`, `json`, `test`...) | Escolha outro nome |
| `Erro: argumentos após '--' são aceitos apenas pelos comandos run e test` (código `2`) | `--` usado em outro comando | Remova |
| `Configuração inválida do framework: RPA3003_X: ...` (código `4`) | Variável `RPA3003_*` com valor inválido | Corrija ou apague a variável citada |
| `ImportError: DLL load failed` ao importar `win32cred` | `pywin32` instalado sem o pós-instalação | `python <venv>\Scripts\pywin32_postinstall.py -install` |

## Estrutura e carga dos steps (código 4)

`rpa3003 run` valida o projeto antes de executar e lista os problemas:

```text
Projeto 'conciliacao_bancaria' inválido:
- workflows/prd/baixa_extrato.py: ausente
```

| Problema | Causa | Solução |
|---|---|---|
| `workflows/prd/<step>.py: ausente` | O `main.py` chama um step que ainda não foi promovido | `rpa3003 deploy <proj>` |
| `workflows/dev/<step>.py: ausente` | Nome do step no `main.py` diferente do nome do arquivo | Corrija o nome (são sensíveis a maiúsculas) |
| `main.py: nenhum step chamado (use steps.<nome>.run(context, ...))` | O parâmetro de `orchestrate` não se chama `steps`, ou não há chamadas | Renomeie o parâmetro para `steps` |
| `main.py: nome de step inválido '<nome>' ...` | Maiúsculas, hífen ou início com dígito | Use `^[a-z][a-z0-9_]*$` |
| `main.py: 'on_error' é chamado automaticamente...` | `steps.on_error.run(...)` no `main.py` | Remova a chamada |
| `<arquivo>: erro de sintaxe na linha N: ...` | Erro de sintaxe | Corrija |
| `<arquivo>: função 'run(context)' não encontrada` | O step não tem `def run` no nível do módulo (está dentro de classe ou tem outro nome) | Crie `def run(context, ...)` no nível do módulo |
| `<arquivo>: função 'run' deve receber 'context' como primeiro parâmetro` | `def run():` sem parâmetros | `def run(context: ExecutionContext) -> ...` |
| `workflows/<env>/on_error.py: função 'run' deve receber exatamente 1 parâmetro (context)` | O `on_error` aceita outros parâmetros | `def run(context: ExecutionContext) -> None` |
| `logs/: ausente`, `data/: ausente`, `workflows/__init__.py: ausente`... | Estrutura incompleta (pasta copiada sem os itens vazios, por exemplo) | Recrie os itens; `logs/` e `data/` podem ficar vazios |

Passando pela validação estática, a execução ainda importa todos os steps antes de rodar o
primeiro. Um erro nessa fase sai no log como `Falha ao carregar step 'workflows.<env>.<nome>':
<Tipo>: <mensagem>`, com o traceback do import:

- `ModuleNotFoundError: No module named 'x'`: dependência não instalada no venv que executa o
  robô, ou import absoluto de um módulo auxiliar (`import regras` em vez de `from . import
  regras`).
- `ImportError` vindo de `workflows.dev...` numa execução `prd`: um step de `prd` importa
  `workflows.dev` explicitamente. Use import relativo.
- Exceção qualquer no import: código executado no nível do módulo (leitura de arquivo, conexão,
  credencial) que falhou. Mova esse código para dentro de `run`.

## Execução

| Sintoma | Causa | Solução |
|---|---|---|
| `Projeto já em execução (pid=..., início=...)` e código `5` | Outra execução viva no mesmo projeto e ambiente, ou um deploy em andamento | Espere. Se o processo estiver travado, encerre-o (o PID está na mensagem); a próxima execução remove o lock obsoleto |
| `Lock obsoleto removido: ...` (`WARNING`) | A execução anterior morreu sem remover o lock | Nada; é informativo. Investigue por que a anterior morreu |
| `Não foi possível remover o lock obsoleto ...` e código `1` | O dono do lock morreu, mas outro programa mantém o arquivo aberto ou a conta atual não pode apagá-lo | Feche o programa ou apague o `.rpa3003_<env>.lock` com uma conta que tenha permissão |
| Rodapé com `status=system_error` e `failed_step=orchestrate` | A exceção nasceu no próprio `main.py`, fora de um step | Veja o traceback; mova lógica do `main.py` para steps |
| `exit_code=1` mas o `on_error` não fez o que devia | O `on_error` também falhou (procure `Falha no step 'on_error'`) | Corrija o `on_error`; a falha dele não muda o código original |
| O robô "não faz nada" em `prd` | Rodou em `dev` (o padrão) | Passe `--env prd`; confira `env=` no cabeçalho do log |
| Saída com acentos quebrados no console | Console sem UTF-8 | O arquivo de log está correto (UTF-8). No console, `chcp 65001` |
| Execução passa no seu usuário e falha no Agendador | Diretório atual, variáveis de ambiente ou credenciais diferentes para a conta de serviço | Use `--projects-dir` e `--env prd` explícitos; cadastre credenciais como a conta de serviço |

## Credenciais

| Mensagem | Causa | Solução |
|---|---|---|
| `Credencial '<target>' não encontrada no Gerenciador de Credenciais do Windows do usuário '<u>'...` | Credencial não cadastrada **para o usuário `<u>`** | Cadastre logado como `<u>` (`runas`); veja [Conta de serviço](04-configuracao-e-credenciais.md#conta-de-serviço) |
| `Alias de credencial 'X' não definido para o ambiente 'prd'...` | Alias ausente em `CREDENTIAL_TARGETS[Environment.PRD]` | Inclua o alias nos dois ambientes do `global_vars.py` |
| `Credencial '<target>' sem usuário ou senha cadastrados` | Cadastro incompleto | `rpa3003 cred set <target> --username ...` |
| `cred set --provider env` "funciona", mas o robô não encontra | O provider `env` grava só no processo do CLI | Defina as variáveis `RPA3003_CRED_...` no ambiente do robô, ou use o provider `windows` |
| Login falha depois de troca de senha | Senha antiga no Gerenciador de Credenciais | `rpa3003 cred set` com a senha nova, como a conta de serviço |

## Navegador

| Sintoma | Causa | Solução |
|---|---|---|
| `DriverInitializationError` com `This version of ChromeDriver only supports Chrome version N` (ou similar) | Driver fixo em `RPA3003_DRIVERS_DIR` incompatível com o navegador atualizado | Atualize o driver da pasta, ou remova a variável para o Selenium Manager resolver |
| `DriverInitializationError` sem acesso à internet | Selenium Manager não consegue baixar o driver | Defina `RPA3003_DRIVERS_DIR` e `SE_OFFLINE=true`; veja [Drivers](06-navegadores.md#drivers) |
| `Driver não encontrado em BrowserOptions.driver_path: '...'` | Caminho explícito errado | Corrija `driver_path` (ou remova para usar as outras fontes) |
| Driver some depois de baixado | Antivírus em quarentena | Peça a liberação da pasta dos drivers |
| `ElementNotFoundError: Elemento (...) não encontrado em 30s` | Localizador errado, elemento dentro de um `iframe`, página diferente da esperada, tempo insuficiente | Abra o screenshot citado na mensagem; use `switch_to_frame`; ajuste o localizador ou o `timeout` |
| Clique interceptado por outro elemento | Overlay, banner de cookies, carregamento | Espere o overlay sumir com `wait_invisible`; o `js_fallback` (padrão) já tenta o clique via JavaScript |
| `wait_download` estoura o tempo, mas o arquivo está na pasta | O arquivo já existia antes da chamada, ou o padrão não casa | `wait_download` só aceita arquivos novos; limpe `data/temp` antes e confira o `pattern` |
| Download vai para a pasta Downloads do usuário | `download_dir` não definido | Passe `download_dir` no `BrowserOptions` |
| Funciona com janela e falha em `headless` | Layout diferente (tamanho da janela) ou site que bloqueia headless | Defina `window_size=(1920, 1080)`; teste sem headless |
| Processos `chromedriver.exe` acumulados | `quit()` não chamado em todos os caminhos | Feche no último step **e** no `on_error` (ou num `finally` do `orchestrate`) |
| Modo IE: `DriverInitializationError` com checklist | Configuração do IE/Edge na máquina | Siga os 6 itens do checklist da mensagem; use o IEDriver **32 bits** |
| Modo IE: digitação muito lenta | IEDriver 64 bits | Troque pelo 32 bits |
| Modo IE: JavaScript não roda numa página `file://` | Bloqueio da zona "Meu Computador" do IE11 | Sirva a página por HTTP |

## Desktop

| Sintoma | Causa | Solução |
|---|---|---|
| `A captura de tela voltou preta...` | Sessão bloqueada ou RDP minimizado | Mantenha a sessão ativa (auto-logon, `tscon` ao desconectar o RDP) |
| `Imagem '<arquivo>' não encontrada na tela (...)` funcionando na sua máquina | Escala de exibição, resolução, tema ou fonte diferentes | Capture as imagens na máquina de produção, com escala 100% |
| `FAILSAFE do pyautogui acionado (mouse em um canto da tela)...` | Mouse num canto da tela | Não mexa no mouse durante a execução; desligue o FAILSAFE só em servidor dedicado |
| Texto com acento digitado errado | Digitação tecla a tecla em layout diferente | `type_text` já usa a área de transferência para texto não ASCII; force com `use_clipboard=True` |
| `Janela '<regex>' não encontrada em Ns` | Título diferente (versão, idioma) ou janela de outro usuário | Confira o título exato (com `pywinauto` ou o Inspect.exe); ajuste a regex |

## Utilitários e arquivos

| Sintoma | Causa | Solução |
|---|---|---|
| `FileOperationError` com instrução sobre `LongPathsEnabled` | Caminho com mais de 260 caracteres | Habilite `LongPathsEnabled=1` em `HKLM\SYSTEM\CurrentControlSet\Control\FileSystem` e reabra a sessão |
| `PermissionError` ao mover ou apagar | Arquivo aberto no Excel, no Explorer ou pelo antivírus | Feche o arquivo; `is_file_locked(path)` ajuda a detectar |
| Acentos errados ao ler um TXT legado | Arquivo em `cp1252`/`latin-1` lido como UTF-8 por outra ferramenta | Use `txt_utils.read_text` (detecta a codificação) |
| Excel abre o CSV com colunas juntas | Delimitador ou BOM | Mantenha os padrões do `csv_utils` (`;` e `utf-8-sig`) |
| `UnsafeArchiveError` | O arquivo compactado tem membros com caminho absoluto ou `..` | Não extraia; reporte a origem do arquivo |
| `PDF protegido por senha` | PDF criptografado | Passe `password=` |
| `extract_text` devolve texto vazio | PDF digitalizado (imagem) | Confira com `is_scanned`; use OCR (`images_utils.ocr_image`) |
| Erro de envio de e-mail com autenticação | Servidor exige outro método (por exemplo, Microsoft 365 sem autenticação básica) | Use um relay SMTP interno liberado para o servidor |

## Testes do projeto

| Sintoma | Causa | Solução |
|---|---|---|
| `pytest não instalado. Instale com: pip install "rpa-3003[test]"` | Venv sem pytest | Instale o extra `test` |
| `ModuleNotFoundError: No module named 'global_vars'` num arquivo de teste novo | O arquivo está fora de `tests/` e não passa pelo `conftest.py` do projeto | Coloque os testes em `tests/` (o `conftest.py` põe a raiz do projeto no `sys.path`) |
| Testes passam em `dev` e falham em `prd` | Steps novos ainda não promovidos | Esperado até o deploy |
| Um teste grava em `data/` ou `logs/` reais | Step monta caminhos a partir de `__file__` | Use `context.paths` |
| Teste afeta o seguinte (estado vazando) | Estado global alterado fora das fixtures | Use as fixtures do template; a `_isolate_framework_state` limpa logger, configuração e módulos |

## Ainda sem solução?

1. Rode de novo com `--log-level DEBUG` (e `RPA3003_STDLIB_LOG_LEVEL=DEBUG` para problemas de
   navegador).
2. Isole o step: crie um teste em `tests/` que chame só o step com dados fixos.
3. Reúna para quem mantém o framework: o trecho do log entre o cabeçalho e o rodapé da execução,
   o screenshot, a saída de `rpa3003 --version` e `python --version`. Remova dados sensíveis
   antes de compartilhar.
