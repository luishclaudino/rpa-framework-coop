# Automação desktop

`rpa_3003.bots.desktop_bot.DesktopBot` automatiza aplicações Windows por reconhecimento de imagem,
mouse, teclado, área de transferência, janelas e processos. É uma fachada sobre `pyautogui` (com
OpenCV para a busca de imagens), `pyperclip`, `pywinauto` e `psutil`.

## Requisitos de operação

Leia antes de colocar um robô desktop em produção:

- **Sessão do Windows ativa e desbloqueada.** Com a sessão bloqueada ou uma conexão RDP
  minimizada, a captura de tela falha ou volta preta. O bot detecta a captura inteira preta e
  lança `DesktopError` ("A captura de tela voltou preta: a sessão do Windows pode estar bloqueada
  ou a conexão RDP minimizada..."). Em servidores, use auto-logon de uma conta dedicada ou
  devolva a sessão RDP ao console com `tscon` antes de desconectar. No Agendador, a tarefa deve
  rodar "somente quando o usuário estiver conectado".
- **Monitor primário e DPI.** O bot opera no monitor primário e ativa o DPI awareness
  per-monitor ao ser criado. Capture as imagens de referência na mesma escala de exibição (de
  preferência 100%) e na mesma resolução da máquina que executa o robô.
- **FAILSAFE.** Levar o mouse a um canto da tela interrompe o robô (proteção do `pyautogui`). Use
  `DesktopBot(failsafe=False)` só em servidores dedicados, sem ninguém usando a sessão.
- **Ninguém usando a máquina.** Teclado e mouse são reais: qualquer interação humana durante a
  execução atrapalha o robô (e o robô pode digitar na janela errada).
- Só funciona no Windows: criar o bot em outro sistema lança `DesktopError`.

## Uso básico

```python
from rpa_3003.bots.desktop_bot import DesktopBot

with DesktopBot(images_dir=context.paths.root / "imagens") as bot:
    janela = bot.start_application(r"C:\ERP\erp.exe", title_re=".*ERP - Login.*")
    bot.type_text(cred.username)
    bot.press("tab")
    bot.type_text(cred.password, sensitive=True)
    bot.press("enter")
    bot.wait_window(".*ERP - Principal.*", timeout=60)
    bot.click_image("btn_relatorios.png")
    bot.hotkey("ctrl", "p")
```

O `with` restaura, na saída, o `PAUSE` e o `FAILSAFE` globais do `pyautogui`. As imagens de
referência ficam numa pasta do projeto (aqui, `imagens/` na raiz), e caminhos relativos são
resolvidos a partir de `images_dir`.

## Parâmetros do construtor

| Parâmetro | Padrão | Descrição |
|---|---|---|
| `images_dir` | `None` | Pasta base dos caminhos relativos de imagem |
| `default_timeout_s` | `10.0` | Espera padrão de `wait_image`, `wait_image_vanish` e `click_image` |
| `default_confidence` | `0.9` | Semelhança mínima (0 a 1) na busca de imagens |
| `action_pause_s` | `0.1` | Pausa automática depois de cada ação do `pyautogui` |
| `failsafe` | `True` | Mantém o FAILSAFE do `pyautogui` |
| `backend` | `"uia"` | Backend do `pywinauto`: `"uia"` (aplicações modernas) ou `"win32"` (aplicações legadas Win32/MFC/VB6) |

## Imagens na tela

| Método | Descrição |
|---|---|
| `find_image(image, *, confidence=None, region=None, grayscale=False, timeout=0.0) -> Match \| None` | Procura a imagem; `timeout=0` faz uma tentativa. Não encontrada: `None` |
| `wait_image(image, *, confidence=None, region=None, grayscale=False, timeout=None) -> Match` | Espera a imagem aparecer. Não encontrada: `ImageNotFoundError` `Imagem '<arquivo>' não encontrada na tela (confidence=<c>, timeout=<t>s)` |
| `wait_image_vanish(image, *, confidence=None, timeout=None)` | Espera a imagem sumir (ex.: um "Processando..."); ainda visível: `DesktopError` |
| `exists(image, *, confidence=None, timeout=0.0) -> bool` | Verifica sem lançar erro |
| `click_image(image, *, offset=(0, 0), button="left", clicks=1, confidence=None, timeout=None) -> Match` | Espera e clica no centro da imagem, deslocado por `offset` |

`Match` tem `left`, `top`, `width`, `height` (pixels físicos) e a propriedade `center`.
`region=(left, top, width, height)` restringe a busca e a torna mais rápida; `grayscale=True`
também acelera, com risco de confundir elementos que só diferem pela cor. A busca é refeita a
cada 0,25 s até o tempo limite. Um arquivo de imagem inexistente lança `FileOperationError`.

Dicas para imagens de referência estáveis:

- Recorte o **menor trecho único** (o texto e o ícone de um botão, sem bordas que mudam com foco
  ou hover).
- Salve em PNG, sem compressão com perdas.
- Evite capturar áreas com conteúdo variável (datas, contadores, cursores piscando).
- Se a busca falhar por pouco, reduza `confidence` aos poucos (0,85, 0,8) em vez de usar valores
  baixos, que geram falsos positivos.

## Mouse e teclado

| Método | Descrição |
|---|---|
| `click(x, y, *, button="left", clicks=1)` | Clique em coordenadas |
| `double_click(x, y)`, `right_click(x, y)` | Clique duplo / botão direito |
| `move_to(x, y, *, duration_s=0.0)` | Move o mouse |
| `drag_to(x, y, *, duration_s=0.3, button="left")` | Arrasta da posição atual até `(x, y)` |
| `scroll(clicks, *, x=None, y=None)` | Rola (positivo = para cima) |
| `type_text(text, *, interval_s=0.02, use_clipboard=None, sensitive=False)` | Digita texto (veja abaixo) |
| `press(key, *, presses=1, interval_s=0.05)` | Tecla pelo nome do `pyautogui`: `"enter"`, `"tab"`, `"esc"`, `"f5"`... |
| `hotkey(*keys)` | Atalho: `hotkey("ctrl", "s")` |

`type_text` digita tecla a tecla quando o texto é ASCII. Com algum caractere não ASCII (acentos,
`ç`), usa a área de transferência automaticamente: copia, cola com `ctrl+v` e restaura o conteúdo
anterior. Force um modo com `use_clipboard=True`/`False`. Com `sensitive=True`, o log mostra
`****`, o texto é registrado no mascaramento e a área de transferência é limpa se o conteúdo
anterior não pôde ser lido. Se a limpeza falhar (outro programa ocupando a área de transferência),
o log registra `ERROR` avisando que o texto sensível ainda pode estar nela.

## Tela e área de transferência

| Método | Descrição |
|---|---|
| `screenshot(path=None, *, region=None)` | Com `path`, salva PNG e devolve o caminho; sem `path`, devolve a imagem do Pillow. Captura inteira preta: `DesktopError` |
| `screen_size() -> (largura, altura)` | Resolução do monitor primário |
| `get_clipboard() -> str`, `set_clipboard(text)` | Lê e grava texto na área de transferência |

Para extrair texto de uma tela sem campo copiável, combine `screenshot` com
`images_utils.ocr_image` (extra `[ocr]` e Tesseract instalado).

## Janelas e aplicações

Janelas são localizadas por **expressão regular do título** (`title_re`), via `pywinauto`:

| Método | Descrição |
|---|---|
| `start_application(path, *, args=(), title_re=None, timeout=30.0, work_dir=None)` | Inicia o executável. Com `title_re`, espera a janela e devolve a `WindowSpecification`; sem, devolve a `Application`. Executável inexistente: `FileOperationError` |
| `wait_window(title_re, *, timeout=30.0)` | Espera a janela existir e ficar visível. Timeout: `WindowNotFoundError` `Janela '<regex>' não encontrada em <t>s` |
| `connect_window(title_re, *, timeout=10.0)` | Conecta a uma aplicação já aberta e devolve a janela principal |
| `activate_window(title_re, *, timeout=10.0)` | Restaura (se minimizada) e põe em foco |
| `close_window(title_re, *, timeout=10.0)` | Fecha a janela |
| `window_exists(title_re) -> bool` | Verifica sem esperar |
| `kill_process(pid, *, include_children=True, timeout=5.0)` | Encerra um processo (terminate, espera, kill). Processo inexistente não é erro |

Os objetos devolvidos são do `pywinauto` e permitem automação por controles (mais robusta que
imagens quando a aplicação expõe a árvore de acessibilidade):

```python
janela = bot.wait_window(".*Cadastro de Clientes.*")
janela.child_window(auto_id="txtCnpj", control_type="Edit").set_edit_text("12345678000190")
janela.child_window(title="Salvar", control_type="Button").click_input()
```

Ancore as expressões no início do título (`^Cadastro.*`) quando houver risco de outra janela
casar, por exemplo um navegador com uma aba de mesmo nome.

## Erros

| Exceção | Quando |
|---|---|
| `ImageNotFoundError` | Imagem não apareceu no tempo limite |
| `WindowNotFoundError` | Janela não apareceu no tempo limite |
| `DesktopError` | Sessão bloqueada (captura preta), imagem que não some, sistema não Windows, dependência ausente, outras falhas de `pyautogui`/`pywinauto` |
| `FileOperationError` | Imagem de referência ou executável inexistente |

Todas são `RPASystemError` (código `1`, retentáveis por `@retry`).

## Liberação de recursos

Aplicações abertas pelo robô devem ser fechadas no último step **e** no `on_error.py`, como o
navegador. Guarde o PID (ou a `Application`) em `context.shared`:

```python
# prepara_ambiente.py
app = bot.start_application(r"C:\ERP\erp.exe")
context.shared["erp_pid"] = app.process

# on_error.py e finaliza_processo.py
pid = context.shared.pop("erp_pid", None)
if pid is not None:
    DesktopBot().kill_process(pid)
```
