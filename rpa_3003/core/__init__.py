"""Núcleo do rpa_3003: exceções, configuração, logging, credenciais, workflow e deploy.

Reexporta a API do core com imports diretos (o core é leve).
"""

from __future__ import annotations

from rpa_3003.core.config import Environment, FrameworkSettings, ProjectPaths, get_settings
from rpa_3003.core.credentials import Credential, get_credential
from rpa_3003.core.deploy import DeployPlan, DeployResult, deploy_project, plan_deploy
from rpa_3003.core.exceptions import BusinessError, ConfigError, RPA3003Error, RPASystemError
from rpa_3003.core.logger import get_logger, setup_logging
from rpa_3003.core.workflow import ExecutionContext, RunStatus, retry, run_project

__all__ = [
    "BusinessError",
    "ConfigError",
    "Credential",
    "DeployPlan",
    "DeployResult",
    "Environment",
    "ExecutionContext",
    "FrameworkSettings",
    "ProjectPaths",
    "RPA3003Error",
    "RPASystemError",
    "RunStatus",
    "deploy_project",
    "get_credential",
    "get_logger",
    "get_settings",
    "plan_deploy",
    "retry",
    "run_project",
    "setup_logging",
]
