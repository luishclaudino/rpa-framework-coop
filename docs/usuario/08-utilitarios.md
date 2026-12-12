# Utilitários

`rpa_3003.utils` reúne funções para as tarefas mais comuns de um robô. Os módulos são carregados
sob demanda: `from rpa_3003.utils import pdf_utils` só importa `pypdf` nesse momento.

```python
from rpa_3003.utils import (archive_utils, calendar_utils, crypt_utils, csv_utils,
                            email_utils, filesystem_utils, images_utils, json_utils,
                            pdf_utils, txt_utils)
```

Regras comuns a todos os módulos:

- Parâmetros de caminho aceitam `str` ou `Path`. Os caminhos devolvidos são absolutos.
- **Escritas são atômicas**: o conteúdo vai para um arquivo temporário no mesmo diretório e
  troca de lugar com o destino por `os.replace` (com até 3 tentativas em `PermissionError`). Um
  arquivo nunca fica pela metade com o nome final, e o anterior fica intacto se a escrita falhar.
  Diretórios-pai são criados quando preciso.
- Texto em UTF-8 por padrão.
- Toda falha vira uma exceção derivada de `UtilsError` (que é um `RPASystemError`: código `1`,
  retentável por `@retry`), com a exceção original encadeada (`from exc`). As exceções de cada
  módulo estão no fim de cada seção.
- Caminhos com mais de 260 caracteres exigem `LongPathsEnabled=1` em
  `HKLM\SYSTEM\CurrentControlSet\Control\FileSystem`. Sem isso, a mensagem de erro traz a
  instrução.

## `filesystem_utils`: arquivos e diretórios

```python
planilha = filesystem_utils.wait_for_file(context.paths.temp, "*.xlsx", timeout=120)
destino = context.paths.input / filesystem_utils.safe_filename("extrato 11/2026.xlsx")
filesystem_utils.move_file(planilha, destino, overwrite=True)
```

| Função | Descrição |
|---|---|
| `ensure_dir(path) -> Path` | Cria o diretório e os pais |
| `list_files(directory, pattern="*", *, recursive=False, include_dirs=False) -> list[Path]` | Lista ordenada; diretório inexistente é erro |
| `get_latest_file(directory, pattern="*") -> Path \| None` | Arquivo mais recente (por data de modificação) |
| `copy_file(src, dst, *, overwrite=False) -> Path` | Copia com metadados; `dst` pode ser um diretório existente. Destino existente sem `overwrite`: erro |
| `move_file(src, dst, *, overwrite=False) -> Path` | Move, com as mesmas regras. Se a movimentação falhar (origem aberta em outro programa), o destino existente é mantido |
| `delete_file(path, *, missing_ok=True) -> bool` | Remove (inclusive somente leitura); `False` se não existia |
| `copy_dir(src, dst, *, overwrite=False) -> Path` | Copia uma árvore; `overwrite` mescla com o destino |
| `delete_dir(path, *, missing_ok=True) -> bool` | Remove uma árvore, inclusive arquivos somente leitura |
| `clean_dir(path, pattern="*", *, older_than_days=None) -> int` | Esvazia o diretório (mantém o próprio diretório e os `.gitkeep`); devolve a quantidade removida |
| `atomic_write_bytes(path, data)` / `atomic_write_text(path, text, *, encoding="utf-8", newline="\n")` | Escrita atômica |
| `wait_for_file(directory, pattern="*", *, timeout=60.0, poll_interval=0.5, stable_seconds=1.0, newer_than=None) -> Path` | Espera um arquivo pronto: sem sufixo temporário (`.crdownload`, `.tmp`, `.partial`, `.part`), tamanho estável e não bloqueado |
| `is_file_locked(path) -> bool` | Outro processo mantém o arquivo aberto? (sempre `False` fora do Windows) |
| `file_hash(path, algorithm="sha256") -> str` | Hash em blocos |
| `get_size(path) -> int` | Tamanho de um arquivo ou soma de um diretório |
| `safe_filename(name, *, replacement="_", max_length=200) -> str` | Nome válido no Windows: troca `<>:"/\|?*`, remove pontos e espaços finais, prefixa nomes reservados (`CON`, `NUL.txt`), trunca preservando a extensão |
| `unique_path(path) -> Path` | `arquivo.txt`, senão `arquivo (1).txt`, `arquivo (2).txt`... |
| `temp_dir(prefix="rpa3003_", base_dir=None)` | Gerenciador de contexto com um diretório temporário removido na saída |

Exceção: `FileOperationError`.

## `txt_utils`: arquivos texto

Lê arquivos de sistemas legados detectando a codificação: BOM UTF-8/UTF-16 e, sem BOM, a cadeia
`utf-8`, `utf-8-sig`, `cp1252`, `latin-1`. Fins de linha são normalizados para `\n`.

```python
linhas = txt_utils.read_lines(context.paths.input / "retorno_banco.txt", skip_empty=True)
txt_utils.write_lines(context.paths.output / "remessa.txt", linhas_remessa, encoding="cp1252")
```

| Função | Descrição |
|---|---|
| `detect_encoding(path, candidates=FALLBACK_ENCODINGS) -> str` | Codificação detectada |
| `read_text(path, encoding=None) -> str` | Conteúdo inteiro (`None` detecta a codificação) |
| `read_lines(path, encoding=None, *, strip=True, skip_empty=False) -> list[str]` | Linhas sem o fim de linha |
| `write_text(path, content, *, encoding="utf-8", atomic=True)` | Grava (fim de linha `\n`) |
| `write_lines(path, lines, *, encoding="utf-8", atomic=True)` | Grava linhas, terminando com `\n` |
| `append_text(path, content, *, encoding="utf-8")` | Acrescenta ao fim (cria se não existir) |
| `replace_in_file(path, old, new, *, count=-1, encoding=None) -> int` | Substitui preservando a codificação e os fins de linha originais |

Exceção: `TextFileError`. Atenção: `latin-1` decodifica qualquer sequência de bytes, então um
arquivo binário "lido" como texto não gera erro.

## `json_utils`: JSON

```python
config = json_utils.read_json(context.paths.input / "parametros.json")
agencia = json_utils.get_by_path(config, "banco.agencia", default="0001")
json_utils.write_json(context.paths.output / "resultado.json", {"gerado_em": calendar_utils.now()})
```

| Função | Descrição |
|---|---|
| `read_json(path, *, encoding="utf-8-sig")` | Lê (com ou sem BOM). JSON inválido: erro com `arquivo`, `linha` e `coluna` |
| `write_json(path, data, *, indent=2, sort_keys=False, atomic=True)` | UTF-8 sem BOM, `ensure_ascii=False`, termina com `\n` |
| `dumps(data, *, indent=2, sort_keys=False) -> str` / `loads(text)` | Serializa / desserializa |
| `json_default(value)` | Serializador usado por `dumps`/`write_json`: `datetime`/`date`/`time` → ISO 8601, `Decimal` → texto, `Path`, `Enum`, `UUID`, `set` (lista ordenada), dataclasses e modelos pydantic |
| `get_by_path(data, path, default=None, *, separator=".")` | Acesso aninhado: `"entrega.itens.0.sku"` (índices negativos aceitos) |
| `deep_merge(base, override) -> dict` | Mescla recursiva, sem alterar as entradas |
| `validate_json(data, model)` | Valida com um modelo pydantic; erros listados como `<campo>: <mensagem>` |

Exceção: `JsonError`.

## `csv_utils`: CSV no padrão brasileiro

Padrões: delimitador `;` e codificação `utf-8-sig` (com BOM), o formato que o Excel pt-BR abre
direto.

```python
lancamentos = csv_utils.read_csv(context.paths.input / "lancamentos.csv")
for linha in csv_utils.iter_csv(arquivo_grande):          # sem carregar tudo na memória
    ...
csv_utils.write_csv(context.paths.output / "conciliados.csv", lancamentos)
csv_utils.append_csv(context.paths.output / "historico.csv", novas, fieldnames=["data", "valor"])
```

| Função | Descrição |
|---|---|
| `read_csv(path, *, delimiter=";", encoding="utf-8-sig", strip_values=True) -> list[dict[str, str]]` | Cabeçalho na primeira linha; linhas vazias ignoradas; colunas faltando no fim viram `""` |
| `iter_csv(path, *, delimiter=";", encoding="utf-8-sig")` | Iterador linha a linha |
| `read_csv_rows(path, ...) -> list[list[str]]` | Linhas brutas, com o cabeçalho |
| `write_csv(path, rows, *, fieldnames=None, delimiter=";", encoding="utf-8-sig")` | Grava dicionários; `fieldnames=None` usa as chaves da primeira linha. Chave ausente ou `None` vira `""` |
| `append_csv(path, rows, *, fieldnames, ...)` | Acrescenta; o cabeçalho só é escrito em arquivo novo ou vazio |
| `write_csv_rows(path, rows, ...)` | Grava listas de valores, sem cabeçalho implícito |
| `detect_delimiter(path, candidates=";,\t\|", *, encoding=None) -> str` | Detecta o delimitador |

Todos os valores lidos são `str`: converta números e datas explicitamente (veja
`calendar_utils.parse_date` e o `para_decimal` do [tutorial](02-tutorial-robo-completo.md)).
Exceção: `CsvError` (inclusive cabeçalho duplicado e linha com colunas a mais).

## `archive_utils`: ZIP e TAR

A extração é protegida contra *path traversal*: todos os membros são validados **antes** de
gravar qualquer arquivo. Membros com caminho absoluto, unidade (`C:`), `..` ou destino fora da
pasta lançam `UnsafeArchiveError`. Em TAR vale o filtro `"data"` do `tarfile`.

```python
arquivos = archive_utils.extract_archive(context.paths.input / "lote.zip", context.paths.temp)
archive_utils.create_zip([relatorio, planilha], context.paths.output / "entrega.zip")
```

| Função | Descrição |
|---|---|
| `extract_archive(path, dest_dir, *, password=None) -> list[Path]` | ZIP ou TAR, detectado pelo conteúdo (não pela extensão) |
| `extract_zip(zip_path, dest_dir, *, password=None, members=None, metadata_encoding=None)` | Extrai ZIP (senha ZipCrypto suportada). `metadata_encoding="cp850"` para nomes antigos sem a flag UTF-8 |
| `extract_tar(tar_path, dest_dir, *, members=None)` | Extrai TAR (sem compressão, gz, bz2, xz) |
| `create_zip(sources, zip_path, *, compression="deflated", base_dir=None)` | Cria ZIP de arquivos e pastas (nomes relativos ao pai de cada fonte, ou a `base_dir`) |
| `create_tar(sources, tar_path, *, compression="gz", base_dir=None)` | Cria TAR |
| `add_to_zip(zip_path, files, *, arc_dir="")` | Acrescenta a um ZIP (membro repetido é erro) |
| `list_zip(zip_path, ...)`, `list_tar(tar_path)` | Nomes dos membros |
| `detect_archive_type(path) -> "zip" \| "tar" \| None` | Tipo pelo conteúdo |

Criar ZIP com senha não é suportado (limitação da biblioteca padrão). Exceções: `ArchiveError` e
`UnsafeArchiveError`.

## `calendar_utils`: datas e dias úteis

O fuso padrão vem de `RPA3003_TIMEZONE` (`America/Sao_Paulo`). Dia útil é de segunda a sexta,
excluindo **só** os feriados passados explicitamente. As funções de dias úteis aceitam `date` ou
`datetime` (como o devolvido por `now()`); o horário não influencia a contagem.

```python
feriados = calendar_utils.brazil_holidays(2026, state="SP")
vencimento = calendar_utils.add_business_days(calendar_utils.today(), 3, holidays=feriados)
data = calendar_utils.parse_date("24/11/2026")
texto = calendar_utils.format_date(data)                  # "24/11/2026"
```

| Função | Descrição |
|---|---|
| `now(tz=None) -> datetime` | Data e hora com fuso (*aware*) |
| `today(tz=None) -> date` | Data de hoje no fuso |
| `format_date(value, fmt="%d/%m/%Y")` | Formata |
| `parse_date(text, formats=DEFAULT_DATE_FORMATS) -> date` | Tenta `%d/%m/%Y`, `%Y-%m-%d`, `%d-%m-%Y`, `%d.%m.%Y`, `%Y%m%d` |
| `parse_datetime(text, formats=DEFAULT_DATETIME_FORMATS, tz=None) -> datetime` | Data e hora, devolvida no fuso pedido |
| `is_weekend(d)`, `is_business_day(d, holidays=None)` | Fim de semana / dia útil |
| `add_business_days(d, days, holidays=None)` | Soma ou subtrai dias úteis (`0` devolve `d` se for útil, senão o próximo) |
| `next_business_day(d, holidays=None)`, `previous_business_day(d, holidays=None)` | Próximo / anterior, estritamente |
| `business_days_between(start, end, holidays=None) -> int` | Dias úteis em `(start, end]` |
| `brazil_holidays(year, state=None) -> set[date]` | Feriados nacionais (e estaduais com a UF) de um ou mais anos |
| `first_day_of_month(d)`, `last_day_of_month(d)`, `add_months(d, months)` | Aritmética de meses (31/01 + 1 mês = 28 ou 29/02) |
| `month_name_pt(month)`, `weekday_name_pt(d)` | `"março"`, `"sexta-feira"` |
| `format_duration(seconds) -> str` | `"01:02:05"` |
| `elapsed_seconds(start) -> float` | Segundos desde `start` |

Feriados municipais não estão em `brazil_holidays`: some-os ao conjunto. Exceções:
`DateParseError` (texto que nenhum formato aceita, inclusive datas inexistentes como `31/02`) e
`ConfigError` (fuso ou UF inválidos, código `4`).

## `crypt_utils`: criptografia

```python
chave = crypt_utils.generate_key()                       # guarde num lugar seguro
token = crypt_utils.encrypt_text("dado sensível", chave)
texto = crypt_utils.decrypt_text(token, chave)

protegido = crypt_utils.dpapi_protect(b"token de sessao")  # só o mesmo usuário do Windows abre
original = crypt_utils.dpapi_unprotect(protegido)
```

| Função | Descrição |
|---|---|
| `generate_key()` | Chave Fernet aleatória |
| `generate_salt(nbytes=16)`, `derive_key_from_password(password, salt, *, iterations=600_000)` | Chave derivada de senha (PBKDF2-HMAC-SHA256). Guarde o salt junto com o dado |
| `encrypt_text` / `decrypt_text`, `encrypt_bytes` / `decrypt_bytes` | Fernet (AES-128-CBC + HMAC-SHA256) |
| `encrypt_file(src, dst, key)` / `decrypt_file(src, dst, key)` | Arquivos de até 256 MiB |
| `hash_text(text, algorithm="sha256")`, `hash_file(path, algorithm="sha256")` | Hash (`md5`/`sha1` só para integridade, nunca segurança) |
| `generate_token(nbytes=32)` | Token aleatório seguro para URLs |
| `constant_time_equals(a, b)` | Comparação em tempo constante |
| `dpapi_protect(data, *, entropy=None, scope="user")` / `dpapi_unprotect(data, *, entropy=None)` | DPAPI do Windows: sem gerenciar chave; `scope="machine"` libera para qualquer usuário da máquina |

Exceção: `CryptoError` (`Token inválido ou chave incorreta`, DPAPI fora do Windows...).

## `email_utils`: envio por SMTP

Somente **envio** por SMTP (STARTTLS por padrão, SSL implícito ou relay sem autenticação). Não há
leitura de caixa postal, Outlook, EWS nem Microsoft Graph.

```python
from rpa_3003.utils.email_utils import EmailMessage, SmtpConfig, SmtpEmailSender, send_email

smtp = SmtpConfig.from_credential(
    "smtp.empresa.com.br", global_vars.get_credential("SMTP", context.env),
    default_from="robo.rpa@empresa.com.br",
)
send_email(EmailMessage(to=["financeiro@empresa.com.br"], subject="Conciliação 11/2026",
                        body="Segue o relatório.", attachments=[relatorio]), smtp)

with SmtpEmailSender(smtp) as sender:      # uma conexão para vários envios
    for mensagem in mensagens:
        sender.send(mensagem)
```

`EmailMessage`: `to`, `subject`, `body`, `cc=[]`, `bcc=[]`, `html=False`, `attachments=[]`,
`from_addr=None`, `reply_to=None`. A mensagem é validada antes de conectar: ao menos um
destinatário, endereços com `@`, assunto não vazio, anexos existentes e soma dos anexos até
`max_attachments_mb` (25 MB). Endereços em `bcc` vão só para o envelope SMTP, nunca para os
cabeçalhos.

`SmtpConfig`: `host`, `port=587`, `username=None`, `password=None`, `use_starttls=True`,
`use_ssl=False`, `timeout_s=30.0`, `default_from=None`, `max_attachments_mb=25.0`.

| Cenário | Configuração |
|---|---|
| STARTTLS com autenticação (porta 587) | `SmtpConfig.from_credential(host, cred)` |
| SSL implícito (porta 465) | `SmtpConfig.from_credential(host, cred, port=465, use_ssl=True, use_starttls=False)` |
| Relay interno sem autenticação (porta 25) | `SmtpConfig(host, port=25, use_starttls=False, default_from="robo@empresa.com.br")` |

Combinações inválidas (`use_ssl` com `use_starttls`, usuário sem senha) lançam `ConfigError`
(código `4`) na criação. A senha é registrada no mascaramento do log e nunca aparece nas
mensagens. `render_template(template, **valores)` renderiza corpos com `${variavel}`.
`send_email` registra `E-mail enviado: assunto=<s> destinatários=<n> anexos=<n>` (só contagens).

Exceção: `EmailError`. Servidores corporativos costumam bloquear a porta ou exigir
autenticação moderna (o Microsoft 365 pode ter a autenticação básica desligada): peça à
infraestrutura um relay SMTP liberado para o servidor de robôs.

## `images_utils`: imagens

Toda função aceita um caminho ou uma imagem do Pillow. Imagens lidas de arquivo são carregadas na
memória e o arquivo é liberado em seguida (no Windows, um arquivo aberto não pode ser movido).

```python
images_utils.compress_image(context.paths.temp / "tela.png", context.paths.output / "tela.jpg")
semelhanca = images_utils.compare_images("esperado.png", "atual.png")   # 1.0 = idênticas
```

| Função | Descrição |
|---|---|
| `open_image(source)`, `save_image(image, path, *, quality=90, format=None)` | Abre / grava (atômica; JPEG converte modos com transparência para RGB) |
| `get_image_info(source) -> ImageInfo` | `width`, `height`, `format`, `mode`, `size_bytes` |
| `resize(source, *, width=None, height=None, keep_aspect=True)`, `crop(source, box)`, `rotate(source, degrees, *, expand=True)`, `to_grayscale(source)` | Transformações (devolvem nova imagem) |
| `convert_format(src, target_format, dst=None)` | Converte (`"JPEG"`, `"PNG"`, `"WEBP"`...) |
| `compress_image(src, dst, *, quality=70, max_size=(1920, 1080))` | Reduz dimensão e qualidade |
| `compare_images(a, b) -> float` | Similaridade de 0 a 1 |
| `to_base64(source, *, format="PNG")`, `from_base64(data)` | Base64 (aceita o prefixo `data:image/...`) |
| `ocr_image(source, *, lang="por", tesseract_cmd=None) -> str` | OCR com Tesseract: exige o extra `[ocr]` e o Tesseract com o idioma instalado |

Exceção: `ImageProcessingError`.

## `pdf_utils`: PDF

Páginas são numeradas **a partir de 1** em toda a API.

```python
texto = pdf_utils.extract_text(context.paths.input / "fatura.pdf", pages=[1])
tabelas = pdf_utils.extract_tables(context.paths.input / "fatura.pdf")
pdf_utils.merge_pdfs([a, b], context.paths.output / "lote.pdf")
```

| Função | Descrição |
|---|---|
| `get_page_count(path, *, password=None)`, `get_metadata(path, *, password=None)` | Páginas / metadados (`Title`, `Author`...) |
| `extract_text(path, *, pages=None, password=None) -> str` | Texto (páginas unidas por `"\n\f\n"`) |
| `extract_text_by_page(path, *, password=None) -> list[str]` | Um texto por página |
| `extract_tables(path, *, pages=None, password=None)` | Tabelas (`pdfplumber`); células vazias podem vir `None` |
| `is_scanned(path, *, min_chars_per_page=20) -> bool` | PDF digitalizado (sem camada de texto)? Nesse caso, use OCR |
| `merge_pdfs(paths, output)`, `split_pdf(path, output_dir, *, ranges=None)`, `extract_pages(path, pages, output)` | Juntar, dividir (`<stem>_p001.pdf` ou por intervalos), extrair páginas |
| `rotate_pages(path, output, degrees, *, pages=None)` | Gira (90, 180, 270, -90) no sentido horário |
| `encrypt_pdf(path, output, user_password, *, owner_password=None)`, `decrypt_pdf(path, output, password)` | Proteção AES-256 |
| `add_watermark(path, output, text, *, font_size=48, opacity=0.15, angle=45.0)` | Marca d'água centralizada |
| `create_pdf_from_text(output, text, *, title=None, font_size=11, page_size="A4", margin_mm=20.0)` | PDF a partir de texto ou lista de parágrafos |
| `images_to_pdf(images, output)` | Uma imagem por página |

Exceção: `PdfError` (inclusive `PDF protegido por senha` quando falta a senha).

## Quando o utilitário não existe

Use a biblioteca padrão ou uma dependência do projeto, encapsulando as exceções em
`RPASystemError` (ou `BusinessError`, se for regra de dado). Se a função for útil para vários
robôs, proponha-a ao framework: a receita está em
[Receitas de extensão](../manutencao/06-receitas-de-extensao.md#novo-utilitário).
