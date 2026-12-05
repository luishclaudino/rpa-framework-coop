"""Orquestrador do projeto ${project_name}.

`orchestrate` define a ordem do processo: cada step é um módulo de workflows/<env>/ chamado
com `steps.<nome>.run(context, ...)`, e o retorno de um step pode ser repassado ao seguinte.
Se uma exceção sair de `orchestrate`, o framework chama workflows/<env>/on_error.py e
encerra com o código de saída da falha. Este arquivo vale para dev e prd: um step novo
chamado aqui só roda em prd depois de `rpa3003 deploy`.

Uso:
    python main.py [--env {dev,prd}] [--user USUARIO] [--log-level NIVEL]
                   [--allow-concurrent] [-- argumentos extras para os steps]

Gerado por rpa_3003 ${framework_version} em ${created_at} por ${author}.
"""
from __future__ import annotations

import sys
from pathlib import Path

from rpa_3003.core.workflow import ExecutionContext, Steps, run_project

PROJECT_ROOT: Path = Path(__file__).resolve().parent


def orchestrate(context: ExecutionContext, steps: Steps) -> None:
    """Chama os steps na ordem do processo, repassando os dados de um para o outro."""
    steps.prepara_ambiente.run(context)
    relatorio = steps.gera_relatorio.run(context)
    steps.finaliza_processo.run(context, relatorio)


if __name__ == "__main__":
    raise SystemExit(run_project(PROJECT_ROOT, orchestrate, sys.argv[1:]))
