"""Step finaliza_processo — finalização após o sucesso dos steps anteriores.

Projeto: ${project_name} · Ambiente: definido em tempo de execução (`context.env`)
Libera recursos, limpa temporários e registra o resumo. Recebe do main.py o relatório
gerado por gera_relatorio. Em caso de falha este step não roda: quem libera os recursos
é o on_error.
"""
from __future__ import annotations

from pathlib import Path

from rpa_3003.bots.browser_selenium import Browser
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils import filesystem_utils


def run(context: ExecutionContext, relatorio: Path) -> None:
    log = context.logger

    browser = context.shared.pop("browser", None)
    if isinstance(browser, Browser):
        browser.quit()

    removidos = filesystem_utils.clean_dir(context.paths.temp)
    log.debug("Itens temporários removidos: {}", removidos)
    log.info("Execução concluída com sucesso. Relatório: {}", relatorio)
