"""Testes de `utils/email_utils.py` (RF-041) com `smtplib` simulado (sem rede)."""

from __future__ import annotations

import ast
import smtplib
import ssl
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from rpa_3003.core.credentials import Credential
from rpa_3003.core.exceptions import ConfigError, EmailError
from rpa_3003.core.logger import setup_logging
from rpa_3003.utils import email_utils
from rpa_3003.utils.email_utils import (
    EmailMessage,
    SmtpConfig,
    SmtpEmailSender,
    build_mime_message,
    render_template,
    send_email,
)

ReadLines = Callable[[Path], list[str]]
SECRET = "S3nh@-Sup3r-Secreta"


@pytest.fixture
def smtp(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Substitui `smtplib.SMTP`; o servidor falso fica em `smtp.return_value`."""
    factory = MagicMock(name="SMTP")
    monkeypatch.setattr(smtplib, "SMTP", factory)
    return factory


@pytest.fixture
def smtp_ssl(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    factory = MagicMock(name="SMTP_SSL")
    monkeypatch.setattr(smtplib, "SMTP_SSL", factory)
    return factory


def _config(**overrides: Any) -> SmtpConfig:
    values: dict[str, Any] = {"host": "smtp.empresa.com.br", "username": "rpa", "password": SECRET}
    values.update(overrides)
    return SmtpConfig(**values)


def _message(**overrides: Any) -> EmailMessage:
    values: dict[str, Any] = {
        "to": ["financeiro@empresa.com.br"],
        "subject": "Conciliação diária",
        "body": "Relatório em anexo.",
        "from_addr": "rpa@empresa.com.br",
    }
    values.update(overrides)
    return EmailMessage(**values)


def _call_names(server: MagicMock) -> list[str]:
    return [call[0] for call in server.mock_calls]


# --- Critérios de aceitação de RF-041 -----------------------------------------------------


def test_starttls_login_send_order_and_all_recipients(smtp: MagicMock) -> None:
    message = _message(cc=["gestor@empresa.com.br"], bcc=["auditoria@empresa.com.br"])

    SmtpEmailSender(_config()).send(message)

    server = smtp.return_value
    smtp.assert_called_once_with("smtp.empresa.com.br", 587, timeout=30.0)
    names = _call_names(server)
    assert names.index("starttls") < names.index("login") < names.index("send_message")
    assert names == ["ehlo", "starttls", "ehlo", "login", "send_message", "quit"]
    assert isinstance(server.starttls.call_args.kwargs["context"], ssl.SSLContext)
    server.login.assert_called_once_with("rpa", SECRET)
    kwargs = server.send_message.call_args.kwargs
    assert kwargs["from_addr"] == "rpa@empresa.com.br"
    assert kwargs["to_addrs"] == [
        "financeiro@empresa.com.br",
        "gestor@empresa.com.br",
        "auditoria@empresa.com.br",
    ]


def test_attachments_over_default_limit_fail_before_connecting(
    smtp: MagicMock, tmp_path: Path
) -> None:
    big = tmp_path / "grande.zip"
    with big.open("wb") as handle:
        handle.truncate(26 * 1024 * 1024)  # 26 MB > 25 MB padrão

    with pytest.raises(EmailError, match="Anexos excedem o limite de 25 MB"):
        SmtpEmailSender(_config()).send(_message(attachments=[big]))
    with pytest.raises(EmailError, match="Anexos excedem o limite de 25 MB"):
        send_email(_message(attachments=[big]), _config())
    smtp.assert_not_called()


def test_validate_requires_a_recipient() -> None:
    with pytest.raises(EmailError, match="Ao menos um destinatário") as info:
        EmailMessage(to=[], subject="x", body="y").validate()
    assert str(info.value) == "Ao menos um destinatário deve ser informado"


def test_implicit_ssl_does_not_call_starttls(smtp: MagicMock, smtp_ssl: MagicMock) -> None:
    config = SmtpConfig(host="h", port=465, use_ssl=True, use_starttls=False)

    SmtpEmailSender(config).send(_message())

    smtp.assert_not_called()
    args, kwargs = smtp_ssl.call_args
    assert args == ("h", 465)
    assert kwargs["timeout"] == 30.0
    assert isinstance(kwargs["context"], ssl.SSLContext)
    server = smtp_ssl.return_value
    server.starttls.assert_not_called()
    server.send_message.assert_called_once()


def test_ssl_with_default_starttls_is_config_error() -> None:
    with pytest.raises(ConfigError, match="use_ssl e use_starttls"):
        SmtpConfig(host="h", use_ssl=True)


def test_relay_without_authentication(smtp: MagicMock) -> None:
    config = SmtpConfig(host="relay", port=25, use_starttls=False)

    SmtpEmailSender(config).send(_message())

    server = smtp.return_value
    smtp.assert_called_once_with("relay", 25, timeout=30.0)
    server.login.assert_not_called()
    server.starttls.assert_not_called()
    server.send_message.assert_called_once()


def test_bcc_is_not_a_header_but_is_in_envelope(smtp: MagicMock) -> None:
    message = _message(bcc=["oculto@empresa.com.br"])

    mime = build_mime_message(message, from_addr="rpa@empresa.com.br")
    assert "Bcc" not in mime
    assert "oculto@empresa.com.br" not in mime.as_string()

    SmtpEmailSender(_config()).send(message)
    sent_mime = smtp.return_value.send_message.call_args.args[0]
    assert "Bcc" not in sent_mime
    assert "oculto@empresa.com.br" in smtp.return_value.send_message.call_args.kwargs["to_addrs"]


def test_authentication_error_does_not_leak_password(smtp: MagicMock) -> None:
    smtp.return_value.login.side_effect = smtplib.SMTPAuthenticationError(
        535, f"5.7.8 credenciais invalidas: {SECRET}".encode()
    )
    with pytest.raises(EmailError) as info:
        SmtpEmailSender(_config()).send(_message())
    assert str(info.value) == "Falha de autenticação SMTP para rpa@smtp.empresa.com.br"
    assert SECRET not in str(info.value)
    assert isinstance(info.value.__cause__, smtplib.SMTPAuthenticationError)
    smtp.return_value.quit.assert_called_once()
    smtp.return_value.send_message.assert_not_called()


def test_module_does_not_import_mail_reading_or_outlook() -> None:
    tree = ast.parse(Path(email_utils.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint({"imaplib", "poplib", "win32com", "pythoncom"})
    assert "smtplib" in imported


# --- EmailMessage.validate ----------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"to": ["sem-arroba"]},
        {"to": ["ok@empresa.com.br"], "cc": ["@dominio"]},
        {"bcc": ["usuario@"]},
        {"from_addr": "remetente"},
        {"reply_to": "responder"},
    ],
)
def test_validate_rejects_invalid_addresses(overrides: dict[str, Any]) -> None:
    with pytest.raises(EmailError, match="Endereço de e-mail inválido"):
        _message(**overrides).validate()


def test_validate_accepts_display_names_and_only_bcc() -> None:
    _message(to=["Financeiro <financeiro@empresa.com.br>"]).validate()
    EmailMessage(to=[], bcc=["a@b.com"], subject="x", body="y").validate()


def test_validate_subject_and_attachments(tmp_path: Path) -> None:
    with pytest.raises(EmailError, match="assunto do e-mail não pode ser vazio"):
        _message(subject="   ").validate()
    with pytest.raises(EmailError, match="Anexo não encontrado"):
        _message(attachments=[tmp_path / "nao.pdf"]).validate()
    small = tmp_path / "a.txt"
    small.write_bytes(b"x" * 2048)
    _message(attachments=[small]).validate()
    with pytest.raises(EmailError, match=r"Anexos excedem o limite de 0\.001 MB") as info:
        _message(attachments=[small, small]).validate(max_attachments_mb=0.001)
    assert info.value.context == {"tamanho_mb": 0.0}


# --- SmtpConfig ---------------------------------------------------------------------------


def test_smtp_config_validation() -> None:
    with pytest.raises(ConfigError, match="host SMTP não pode ser vazio"):
        SmtpConfig(host=" ")
    with pytest.raises(ConfigError, match="username e password"):
        SmtpConfig(host="h", username="rpa")
    with pytest.raises(ConfigError, match="username e password"):
        SmtpConfig(host="h", password="segredo")
    assert SmtpConfig(host="h", port=465, use_ssl=True, use_starttls=False).use_ssl


def test_smtp_config_hides_and_masks_password(tmp_path: Path, read_log_lines: ReadLines) -> None:
    setup_logging(tmp_path / "logs", console=False)
    config = _config()
    assert SECRET not in repr(config)
    email_utils.log.info("senha vazada? {}", SECRET)
    lines = read_log_lines(tmp_path / "logs")
    assert SECRET not in "\n".join(lines)
    assert any("****" in line for line in lines)


def test_from_credential() -> None:
    credential = Credential(
        target="rpa3003/demo/prd/smtp", username="rpa@empresa.com.br", password=SECRET
    )
    config = SmtpConfig.from_credential(
        "smtp.empresa.com.br", credential, port=2525, default_from="robo@empresa.com.br"
    )
    assert (config.host, config.port, config.username, config.password) == (
        "smtp.empresa.com.br",
        2525,
        "rpa@empresa.com.br",
        SECRET,
    )
    assert config.default_from == "robo@empresa.com.br"
    with pytest.raises(ConfigError, match="password vêm da credencial"):
        SmtpConfig.from_credential("h", credential, password="outra")


# --- SmtpEmailSender ----------------------------------------------------------------------


def test_from_address_fallbacks(smtp: MagicMock) -> None:
    sender = SmtpEmailSender(_config(default_from="padrao@empresa.com.br"))
    sender.send(_message(from_addr=None))
    assert smtp.return_value.send_message.call_args.kwargs["from_addr"] == "padrao@empresa.com.br"

    SmtpEmailSender(_config(username="rpa@empresa.com.br")).send(_message(from_addr=None))
    assert smtp.return_value.send_message.call_args.kwargs["from_addr"] == "rpa@empresa.com.br"

    relay = SmtpConfig(host="relay", port=25, use_starttls=False)
    with pytest.raises(EmailError, match="Remetente não informado"):
        SmtpEmailSender(relay).send(_message(from_addr=None))


def test_context_manager_reuses_connection(smtp: MagicMock) -> None:
    with SmtpEmailSender(_config()) as sender:
        sender.send(_message(subject="Primeiro"))
        sender.send(_message(subject="Segundo"))
        smtp.return_value.quit.assert_not_called()

    smtp.assert_called_once()
    assert smtp.return_value.send_message.call_count == 2
    smtp.return_value.quit.assert_called_once()


def test_context_manager_without_sends_does_not_connect(smtp: MagicMock) -> None:
    with SmtpEmailSender(_config()):
        pass
    smtp.assert_not_called()


def test_one_connection_per_send_outside_context(smtp: MagicMock) -> None:
    sender = SmtpEmailSender(_config())
    sender.send(_message())
    sender.send(_message())
    assert smtp.call_count == 2
    assert smtp.return_value.quit.call_count == 2


def test_recipients_refused(smtp: MagicMock) -> None:
    smtp.return_value.send_message.side_effect = smtplib.SMTPRecipientsRefused(
        {"x@empresa.com.br": (550, b"no such user"), "a@empresa.com.br": (550, b"no")}
    )
    with pytest.raises(
        EmailError, match=r"recusados pelo servidor SMTP: a@empresa\.com\.br, x@"
    ) as info:
        SmtpEmailSender(_config()).send(_message())
    assert info.value.context == {"recusados": 2}


@pytest.mark.parametrize(
    "error",
    [
        smtplib.SMTPServerDisconnected(f"conexão perdida {SECRET}"),
        ConnectionRefusedError(10061, "Nenhuma conexão pôde ser feita"),
        ssl.SSLError("CERTIFICATE_VERIFY_FAILED"),
        TimeoutError("timed out"),
        smtplib.SMTPNotSupportedError("STARTTLS extension not supported by server."),
    ],
)
def test_other_errors_are_wrapped_without_password(smtp: MagicMock, error: Exception) -> None:
    smtp.return_value.starttls.side_effect = error
    with pytest.raises(EmailError) as info:
        SmtpEmailSender(_config()).send(_message())
    text = str(info.value)
    assert text.startswith("Falha ao enviar e-mail via smtp.empresa.com.br:587: ")
    assert SECRET not in text
    assert info.value.__cause__ is error


def test_connection_failure_before_server_object(smtp: MagicMock) -> None:
    smtp.side_effect = OSError(11001, "getaddrinfo failed")
    with pytest.raises(EmailError, match=r"smtp\.empresa\.com\.br:587: .*getaddrinfo"):
        SmtpEmailSender(_config()).send(_message())


def test_quit_errors_are_ignored(smtp: MagicMock) -> None:
    smtp.return_value.quit.side_effect = smtplib.SMTPServerDisconnected("já fechada")
    SmtpEmailSender(_config()).send(_message())
    smtp.return_value.send_message.assert_called_once()


def test_error_without_message_uses_type_name() -> None:
    sender = SmtpEmailSender(SmtpConfig(host="relay", port=25, use_starttls=False))
    assert sender._safe(smtplib.SMTPException()) == "SMTPException"


# --- build_mime_message -------------------------------------------------------------------


def test_build_mime_message_headers_and_html(tmp_path: Path) -> None:
    message = _message(
        to=["a@empresa.com.br", "b@empresa.com.br"],
        cc=["c@empresa.com.br"],
        reply_to="suporte@empresa.com.br",
        body="<p>Olá, <b>ação</b></p>",
        html=True,
    )
    mime = build_mime_message(message, from_addr="RPA <rpa@empresa.com.br>")
    assert mime["From"] == "RPA <rpa@empresa.com.br>"
    assert mime["To"] == "a@empresa.com.br, b@empresa.com.br"
    assert mime["Cc"] == "c@empresa.com.br"
    assert mime["Reply-To"] == "suporte@empresa.com.br"
    assert mime["Subject"] == "Conciliação diária"
    assert mime["Date"]
    assert mime["Message-ID"].endswith("@empresa.com.br>")
    assert mime.get_content_type() == "text/html"
    assert mime.get_content_charset() == "utf-8"
    assert "<b>ação</b>" in mime.get_content()


def test_build_mime_message_plain_without_optional_headers() -> None:
    mime = build_mime_message(
        EmailMessage(to=[], bcc=["x@y.com"], subject="s", body="b"), from_addr="z"
    )
    assert mime.get_content_type() == "text/plain"
    assert "To" not in mime and "Cc" not in mime and "Reply-To" not in mime
    assert mime["Message-ID"]


def test_build_mime_message_attachments(tmp_path: Path) -> None:
    pdf = tmp_path / "conciliação.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    unknown = tmp_path / "dados.xyz123"
    unknown.write_bytes(b"\x00\x01")
    gzipped = tmp_path / "backup.tar.gz"
    gzipped.write_bytes(b"\x1f\x8b")

    mime = build_mime_message(_message(attachments=[pdf, unknown, gzipped]), from_addr="a@b.com")

    parts = list(mime.iter_attachments())
    assert [part.get_filename() for part in parts] == [
        "conciliação.pdf",
        "dados.xyz123",
        "backup.tar.gz",
    ]
    assert [part.get_content_type() for part in parts] == [
        "application/pdf",
        "application/octet-stream",
        "application/octet-stream",
    ]
    assert parts[0].get_content() == b"%PDF-1.4"


def test_build_mime_message_attachment_read_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "a.pdf"
    file.write_bytes(b"x")

    def denied(self: Path) -> bytes:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "read_bytes", denied)
    with pytest.raises(EmailError, match="Falha ao ler o anexo"):
        build_mime_message(_message(attachments=[file]), from_addr="a@b.com")


# --- render_template / send_email ---------------------------------------------------------


def test_render_template() -> None:
    assert render_template("Relatório de ${data} em anexo.", data="24/11/2026") == (
        "Relatório de 24/11/2026 em anexo."
    )
    assert render_template("Total: $$ ${total}", total=10) == "Total: $ 10"
    with pytest.raises(EmailError, match="Variável ausente no template do e-mail: data"):
        render_template("Relatório de ${data}")
    with pytest.raises(EmailError, match="Template de e-mail inválido"):
        render_template("valor ${", x=1)


def test_send_email_logs_counts_only(
    smtp: MagicMock, tmp_path: Path, read_log_lines: ReadLines
) -> None:
    setup_logging(tmp_path / "logs", console=False)
    attachment = tmp_path / "a.pdf"
    attachment.write_bytes(b"%PDF")
    message = _message(
        cc=["c@empresa.com.br"], bcc=["oculto@empresa.com.br"], attachments=[attachment]
    )

    send_email(message, _config())

    smtp.return_value.send_message.assert_called_once()
    lines = read_log_lines(tmp_path / "logs")
    [line] = [line for line in lines if "E-mail enviado" in line]
    assert "[INFO]" in line
    assert line.endswith("E-mail enviado: assunto=Conciliação diária destinatários=3 anexos=1")
    text = "\n".join(lines)
    assert "oculto@empresa.com.br" not in text
    assert SECRET not in text
