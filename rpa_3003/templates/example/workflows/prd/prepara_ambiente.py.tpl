"""Step prepara_ambiente — preparação do ambiente.

Projeto: ${project_name} · Ambiente: definido em tempo de execução (`context.env`)
Cria diretórios de trabalho, limpa temporários e inicia os recursos (navegador, aplicações)
usados pelos próximos steps. Recursos que precisam durar a execução inteira (e ser fechados
por finaliza_processo ou on_error) vão para `context.shared`.
"""
from __future__ import annotations

import global_vars
from rpa_3003.bots.browser_selenium import Browser, BrowserOptions
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils import filesystem_utils


def run(context: ExecutionContext) -> None:
    log = context.logger
    settings = global_vars.get_settings(context.env)
    log.info("Preparando ambiente do projeto {}", context.project_name)

    context.paths.ensure_runtime_dirs()
    removidos = filesystem_utils.clean_dir(context.paths.temp)
    log.debug("Itens temporários removidos: {}", removidos)

    if settings.use_browser:
        options = BrowserOptions(
            headless=settings.headless,
            default_timeout_s=settings.default_timeout_s,
            download_dir=context.paths.temp,
            screenshot_dir=context.paths.logs / "screenshots",
        )
        context.shared["browser"] = Browser(settings.browser, options).start()
