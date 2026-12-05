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
