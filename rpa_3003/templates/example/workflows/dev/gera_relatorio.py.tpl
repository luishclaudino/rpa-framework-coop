"""Step gera_relatorio — execução da tarefa principal.

Projeto: ${project_name} · Ambiente: definido em tempo de execução (`context.env`)
Lance `BusinessError` para violações de regra de negócio (código de saída 3) e deixe
exceções técnicas propagarem (código de saída 1); nos dois casos o framework chama on_error.
Retorna o caminho do relatório, que o main.py repassa a finaliza_processo.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import global_vars
from rpa_3003.bots.browser_selenium import Browser
from rpa_3003.core.exceptions import BusinessError
from rpa_3003.core.workflow import ExecutionContext
from rpa_3003.utils import calendar_utils, json_utils


def run(context: ExecutionContext) -> Path:
    log = context.logger
    settings = global_vars.get_settings(context.env)
    log.info("Executando tarefa principal (env={})", context.env)

    if settings.use_browser:
        browser: Browser = context.shared["browser"]
        browser.open(settings.base_url)
        log.info("Página aberta: {}", browser.title)
        # Exemplo de credencial:
        # cred = global_vars.get_credential("SISTEMA_ALVO", context.env)
        # browser.type_text(("id", "usuario"), cred.username)
        # browser.type_text(("id", "senha"), cred.password, sensitive=True)

    itens: list[dict[str, Any]] = [{"id": i, "valor": i * 10} for i in range(1, 4)]
    if not itens:
        raise BusinessError("Nenhum item disponível para processamento")

    relatorio: dict[str, Any] = {
        "projeto": context.project_name,
        "ambiente": context.env.value,
        "run_id": context.run_id,
        "gerado_em": calendar_utils.now(),
        "itens": itens,
        "total": sum(item["valor"] for item in itens),
    }
    destino = json_utils.write_json(
        context.paths.output / f"relatorio_{context.run_id}.json", relatorio
    )
    log.success("Relatório gerado: {}", destino)
    return destino
