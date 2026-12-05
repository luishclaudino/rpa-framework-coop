"""Envio de e-mails via SMTP: texto ou HTML, com CC, BCC, Reply-To e anexos (RF-041, P-21).

O módulo faz **exclusivamente envio**, com STARTTLS (padrão), SSL implícito ou relay interno
sem autenticação. Por restrição corporativa, não há leitura de caixa postal (IMAP/POP3) nem
integração com Outlook (COM/MAPI), EWS ou Microsoft Graph. Usa só a biblioteca padrão.

A senha da `SmtpConfig` é registrada no mascaramento do logger e nunca entra em mensagens de
erro; os endereços em BCC vão só para o envelope SMTP, nunca para os cabeçalhos.
"""

from __future__ import annotations

import mimetypes
import smtplib
import ssl
import string
from collections.abc import Callable
from dataclasses import dataclass, field
from email.message import EmailMessage as MimeMessage
from email.utils import formatdate, make_msgid, parseaddr
from pathlib import Path
from typing import Final

from rpa_3003.core.credentials import Credential
from rpa_3003.core.exceptions import ConfigError, EmailError
from rpa_3003.core.logger import get_logger, register_secret

__all__ = [
    "DEFAULT_MAX_ATTACHMENTS_MB",
    "DEFAULT_SMTP_PORT",
    "EmailMessage",
    "SmtpConfig",
    "SmtpEmailSender",
    "build_mime_message",
    "render_template",
    "send_email",
]

DEFAULT_MAX_ATTACHMENTS_MB: Final[float] = 25.0
DEFAULT_SMTP_PORT: Final[int] = 587

_BYTES_PER_MB: Final[int] = 1024 * 1024
_FALLBACK_MIME: Final[str] = "application/octet-stream"
_MASK_TEXT: Final[str] = "****"

log = get_logger()


def _valid_address(address: str) -> bool:
    """Endereço com '@' segundo `email.utils.parseaddr` (aceita `'Nome <a@b.com>'`)."""
    _, parsed = parseaddr(address)
    local, at, domain = parsed.partition("@")
    return bool(local and at and domain)


def _recipients(message: EmailMessage) -> list[str]:
    """Todos os destinatários do envelope SMTP (`to + cc + bcc`)."""
    return [*message.to, *message.cc, *message.bcc]


@dataclass(slots=True)
class EmailMessage:
    """Mensagem a enviar.

    Atributos:
        to: destinatários principais.
        subject: assunto (não pode ser vazio).
        body: corpo, em texto ou HTML.
        cc: destinatários em cópia.
        bcc: destinatários em cópia oculta (nunca aparecem nos cabeçalhos).
        html: o corpo é HTML.
        attachments: arquivos anexados.
        from_addr: remetente; padrão: `SmtpConfig.default_from` ou o usuário SMTP.
        reply_to: endereço de resposta.
    """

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
        """Valida a mensagem antes de qualquer conexão.

        Args:
            max_attachments_mb: limite da soma dos anexos, em MB.

        Raises:
            EmailError: `'Ao menos um destinatário deve ser informado'`; endereço sem `@`;
                assunto vazio; anexo inexistente; `'Anexos excedem o limite de <n> MB'`.
        """
        if not _recipients(self):
            raise EmailError("Ao menos um destinatário deve ser informado")
        extra = [address for address in (self.from_addr, self.reply_to) if address]
        addresses = [*_recipients(self), *extra]
        invalid = [address for address in addresses if not _valid_address(address)]
        if invalid:
            raise EmailError(
                f"Endereço de e-mail inválido: {', '.join(invalid)}",
                context={"invalidos": len(invalid)},
            )
        if not self.subject.strip():
            raise EmailError("O assunto do e-mail não pode ser vazio")
        total = 0
        for attachment in self.attachments:
            path = Path(attachment)
            if not path.is_file():
                raise EmailError(f"Anexo não encontrado: '{path}'")
            total += path.stat().st_size
        if total > max_attachments_mb * _BYTES_PER_MB:
            raise EmailError(
                f"Anexos excedem o limite de {max_attachments_mb:g} MB",
                context={"tamanho_mb": round(total / _BYTES_PER_MB, 2)},
            )


@dataclass(frozen=True, slots=True)
class SmtpConfig:
    """Configuração do servidor SMTP.

    Atributos:
        host: servidor SMTP.
        port: porta (587 para STARTTLS, 465 para SSL implícito, 25 para relay interno).
        username: usuário de autenticação; None envia sem `login()` (relay).
        password: senha (fora do `repr` e registrada no mascaramento do logger).
        use_starttls: eleva a conexão com STARTTLS (padrão; TLS obrigatório).
        use_ssl: usa SSL implícito (`SMTP_SSL`); exige `use_starttls=False`.
        timeout_s: tempo limite das operações de rede, em segundos.
        default_from: remetente padrão.
        max_attachments_mb: limite da soma dos anexos, em MB.
    """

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
        """Valida a combinação de opções e registra a senha para mascaramento.

        Raises:
            ConfigError: `use_ssl` e `use_starttls` juntos, host vazio, ou usuário sem senha
                (ou o inverso).
        """
        if not self.host.strip():
            raise ConfigError("SmtpConfig: o host SMTP não pode ser vazio")
        if self.use_ssl and self.use_starttls:
            raise ConfigError(
                "SmtpConfig: use_ssl e use_starttls não podem ser usados juntos; para SSL "
                "implícito (porta 465), informe use_ssl=True e use_starttls=False"
            )
        if bool(self.username) != bool(self.password):
            raise ConfigError("SmtpConfig: username e password devem ser informados juntos")
        if self.password:
            register_secret(self.password)

    @classmethod
    def from_credential(cls, host: str, credential: Credential, **kwargs: object) -> SmtpConfig:
        """Monta a configuração com usuário e senha de uma credencial do Gerenciador de
        Credenciais.

        Args:
            host: servidor SMTP.
            credential: credencial (ex.: `global_vars.get_credential("SMTP", context.env)`).
            **kwargs: demais campos de `SmtpConfig` (`port`, `default_from`...).

        Returns:
            Configuração pronta para `SmtpEmailSender`.

        Raises:
            ConfigError: `username`/`password` em `kwargs` ou combinação inválida de opções.
        """
        overlap = sorted({"username", "password"} & set(kwargs))
        if overlap:
            raise ConfigError(f"SmtpConfig.from_credential: {', '.join(overlap)} vêm da credencial")
        factory: Callable[..., SmtpConfig] = cls
        return factory(
            host=host, username=credential.username, password=credential.password, **kwargs
        )


def build_mime_message(message: EmailMessage, *, from_addr: str) -> MimeMessage:
    """Monta o `email.message.EmailMessage` (MIME) a partir de uma `EmailMessage`.

    Cabeçalhos From, To, Cc, Reply-To, Subject, Date e Message-ID (o BCC nunca entra nos
    cabeçalhos); corpo `text/plain` ou `text/html` em UTF-8; anexos com o MIME de
    `mimetypes.guess_type` (padrão `application/octet-stream`) e o nome do arquivo.

    Args:
        message: mensagem.
        from_addr: remetente.

    Returns:
        Mensagem MIME pronta para `send_message`.

    Raises:
        EmailError: falha ao ler um anexo.
    """
    mime = MimeMessage()
    mime["From"] = from_addr
    if message.to:
        mime["To"] = ", ".join(message.to)
    if message.cc:
        mime["Cc"] = ", ".join(message.cc)
    if message.reply_to:
        mime["Reply-To"] = message.reply_to
    mime["Subject"] = message.subject
    mime["Date"] = formatdate(localtime=True)
    domain = parseaddr(from_addr)[1].rpartition("@")[2] or None
    mime["Message-ID"] = make_msgid(domain=domain)
    mime.set_content(message.body, subtype="html" if message.html else "plain", charset="utf-8")
    for attachment in message.attachments:
        path = Path(attachment)
        content_type, encoding = mimetypes.guess_type(path.name)
        if content_type is None or encoding is not None:
            content_type = _FALLBACK_MIME
        maintype, subtype = content_type.split("/", 1)
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise EmailError(f"Falha ao ler o anexo '{path}': {exc.strerror or exc}") from exc
        mime.add_attachment(data, maintype=maintype, subtype=subtype, filename=path.name)
    return mime


class SmtpEmailSender:
    """Envio SMTP. Uma conexão por chamada de `send()`, ou reutilizada quando usado como
    gerenciador de contexto (`with SmtpEmailSender(cfg) as s: s.send(m1); s.send(m2)`).

    Conexão (em `_connect()`): `use_ssl` → `smtplib.SMTP_SSL(host, port, timeout,
    context=ssl.create_default_context())`; senão `smtplib.SMTP(host, port, timeout)` e, com
    `use_starttls`, `ehlo()` + `starttls(context=...)` + `ehlo()`; `login(username, password)`
    quando há usuário. Envio: `send_message(mime, from_addr, to_addrs=to+cc+bcc)`. A mensagem é
    validada antes de conectar. Encerramento: `quit()` em `finally` (erros do `quit` são
    ignorados).
    """

    def __init__(self, config: SmtpConfig) -> None:
        """Guarda a configuração; nenhuma conexão é aberta aqui.

        Args:
            config: configuração do servidor.
        """
        self._config = config
        self._connection: smtplib.SMTP | None = None
        self._in_context = False

    def __enter__(self) -> SmtpEmailSender:
        """Ativa a reutilização da conexão (aberta no primeiro `send`)."""
        self._in_context = True
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Encerra a conexão reutilizada, se houver."""
        self._in_context = False
        self._close()

    def send(self, message: EmailMessage) -> None:
        """Valida e envia uma mensagem.

        Args:
            message: mensagem a enviar.

        Raises:
            EmailError: mensagem inválida, remetente ausente,
                `'Falha de autenticação SMTP para <usuario>@<host>'`, destinatários recusados
                ou `'Falha ao enviar e-mail via <host>:<port>: <erro>'`.
        """
        config = self._config
        message.validate(config.max_attachments_mb)
        from_addr = message.from_addr or config.default_from or config.username
        if not from_addr:
            raise EmailError(
                "Remetente não informado: defina EmailMessage.from_addr ou SmtpConfig.default_from"
            )
        mime = build_mime_message(message, from_addr=from_addr)
        try:
            connection = self._connection or self._connect()
            self._connection = connection
            connection.send_message(mime, from_addr=from_addr, to_addrs=_recipients(message))
        except smtplib.SMTPAuthenticationError as exc:
            self._close()
            raise EmailError(
                f"Falha de autenticação SMTP para {config.username}@{config.host}"
            ) from exc
        except smtplib.SMTPRecipientsRefused as exc:
            self._close()
            refused = sorted(exc.recipients)
            raise EmailError(
                f"Destinatários recusados pelo servidor SMTP: {', '.join(refused)}",
                context={"recusados": len(refused)},
            ) from exc
        except (smtplib.SMTPException, OSError) as exc:  # inclui ssl.SSLError e timeouts
            self._close()
            raise EmailError(
                f"Falha ao enviar e-mail via {config.host}:{config.port}: {self._safe(exc)}"
            ) from exc
        if not self._in_context:
            self._close()

    def _connect(self) -> smtplib.SMTP:
        """Abre a conexão, aplica TLS e autentica conforme a configuração."""
        config = self._config
        context = ssl.create_default_context()
        connection: smtplib.SMTP
        if config.use_ssl:
            connection = smtplib.SMTP_SSL(
                config.host, config.port, timeout=config.timeout_s, context=context
            )
        else:
            connection = smtplib.SMTP(config.host, config.port, timeout=config.timeout_s)
        self._connection = connection
        if config.use_starttls:
            connection.ehlo()
            connection.starttls(context=context)
            connection.ehlo()
        if config.username:
            connection.login(config.username, config.password or "")
        return connection

    def _close(self) -> None:
        """`quit()` na conexão aberta, ignorando erros."""
        connection, self._connection = self._connection, None
        if connection is None:
            return
        try:
            connection.quit()
        except (smtplib.SMTPException, OSError):
            log.debug("Erro ignorado ao encerrar a conexão SMTP com {}", self._config.host)

    def _safe(self, exc: BaseException) -> str:
        """Texto do erro com a senha mascarada (defesa extra: o servidor pode ecoar dados)."""
        text = str(exc) or type(exc).__name__
        password = self._config.password
        return text.replace(password, _MASK_TEXT) if password else text


def render_template(template: str, **values: object) -> str:
    """Renderiza o corpo do e-mail com `string.Template` (sintaxe `${variavel}`).

    Args:
        template: texto com variáveis `${nome}`.
        **values: valores das variáveis.

    Returns:
        Texto renderizado.

    Raises:
        EmailError: variável ausente ou marcador inválido.
    """
    try:
        return string.Template(template).substitute(values)
    except KeyError as exc:
        raise EmailError(f"Variável ausente no template do e-mail: {exc.args[0]}") from exc
    except ValueError as exc:
        raise EmailError(f"Template de e-mail inválido: {exc}") from exc


def send_email(message: EmailMessage, config: SmtpConfig) -> None:
    """Atalho: valida e envia uma mensagem com uma conexão própria.

    Registra em INFO `'E-mail enviado: assunto=<s> destinatários=<n> anexos=<n>'` (só
    contagens: nenhum endereço, nem os de BCC, e nunca a senha).

    Args:
        message: mensagem.
        config: configuração do servidor.

    Raises:
        EmailError: mesmas condições de `SmtpEmailSender.send`.
    """
    message.validate(config.max_attachments_mb)
    SmtpEmailSender(config).send(message)
    log.info(
        "E-mail enviado: assunto={} destinatários={} anexos={}",
        message.subject,
        len(_recipients(message)),
        len(message.attachments),
    )
