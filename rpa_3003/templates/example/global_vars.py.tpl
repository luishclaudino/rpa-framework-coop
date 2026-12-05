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
    """Obtém sob demanda a credencial do alias no ambiente (Gerenciador de Credenciais do
    Windows)."""
    targets = CREDENTIAL_TARGETS[env]
    if alias not in targets:
        disponiveis = ", ".join(sorted(targets)) or "nenhum"
        raise ConfigError(
            f"Alias de credencial '{alias}' não definido para o ambiente '{env}'. "
            f"Disponíveis: {disponiveis}"
        )
    return _read_credential(targets[alias])
