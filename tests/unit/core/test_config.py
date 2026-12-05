"""Testes de `core/config.py`: RF-002, RF-003, RF-004, RF-005 e variáveis `RPA3003_*`."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path

import pytest

from rpa_3003.core.config import (
    ON_ERROR_STEP,
    PROJECT_NAME_PATTERN,
    RUNTIME_DIRS,
    STEP_NAME_PATTERN,
    STEPS_PARAMETER,
    Environment,
    FrameworkSettings,
    ProjectPaths,
    find_projects,
    find_step_names,
    get_settings,
    reset_settings_cache,
    resolve_project_root,
    resolve_projects_dir,
    validate_project_name,
    validate_project_structure,
)
from rpa_3003.core.exceptions import ConfigError, InvalidProjectNameError, ProjectNotFoundError

MakeProject = Callable[..., Path]


# --- Environment (RF-005) ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("dev", Environment.DEV),
        ("prd", Environment.PRD),
        ("PRD", Environment.PRD),
        ("  Dev ", Environment.DEV),
        (Environment.PRD, Environment.PRD),
    ],
)
def test_environment_from_value_is_case_insensitive(
    value: str | Environment, expected: Environment
) -> None:
    assert Environment.from_value(value) is expected


@pytest.mark.parametrize("value", ["hml", "", "produção"])
def test_environment_from_value_rejects_unknown(value: str) -> None:
    with pytest.raises(ConfigError) as info:
        Environment.from_value(value)
    assert str(info.value) == f"Ambiente inválido: '{value}'. Valores aceitos: dev, prd"


def test_environment_values_and_str() -> None:
    assert [env.value for env in Environment] == ["dev", "prd"]
    assert str(Environment.PRD) == "prd"
    assert ON_ERROR_STEP == "on_error"
    assert STEPS_PARAMETER == "steps"
    assert STEP_NAME_PATTERN.pattern == r"^[a-z][a-z0-9_]*$"
    assert RUNTIME_DIRS == ("logs", "data/input", "data/output", "data/temp")


# --- FrameworkSettings / get_settings ------------------------------------------------------


def test_settings_defaults_without_variables() -> None:
    settings = get_settings()
    assert settings.projects_dir == Path("projects")
    assert settings.env is None
    assert settings.log_level == "INFO"
    assert settings.console_log is True
    assert settings.stdlib_log_level == "WARNING"
    assert settings.drivers_dir is None
    assert settings.credential_provider is None
    assert settings.timezone == "America/Sao_Paulo"


def test_settings_read_rpa3003_variables(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("RPA3003_PROJECTS_DIR", str(tmp_path / "p"))
    monkeypatch.setenv("RPA3003_ENV", "PRD")
    monkeypatch.setenv("RPA3003_LOG_LEVEL", "debug")
    monkeypatch.setenv("RPA3003_CONSOLE_LOG", "false")
    monkeypatch.setenv("RPA3003_STDLIB_LOG_LEVEL", "error")
    monkeypatch.setenv("RPA3003_DRIVERS_DIR", str(tmp_path / "drivers"))
    monkeypatch.setenv("RPA3003_CREDENTIAL_PROVIDER", "Memory")
    monkeypatch.setenv("RPA3003_TIMEZONE", "UTC")
    settings = get_settings()
    assert settings.projects_dir == tmp_path / "p"
    assert settings.env is Environment.PRD
    assert settings.log_level == "DEBUG"
    assert settings.console_log is False
    assert settings.stdlib_log_level == "ERROR"
    assert settings.drivers_dir == tmp_path / "drivers"
    assert settings.credential_provider == "memory"
    assert settings.timezone == "UTC"


def test_settings_variable_names_are_case_insensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("rpa3003_env", "prd")
    assert get_settings().env is Environment.PRD


@pytest.mark.parametrize(
    "name", ["RPA3003_ENV", "RPA3003_CREDENTIAL_PROVIDER", "RPA3003_DRIVERS_DIR"]
)
def test_settings_empty_variable_means_not_defined(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setenv(name, "  ")
    settings = get_settings()
    assert settings.env is None
    assert settings.credential_provider is None
    assert settings.drivers_dir is None


def test_settings_invalid_env_raises_config_error_with_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RPA3003_ENV", "hml")
    with pytest.raises(ConfigError) as info:
        get_settings()
    message = str(info.value)
    assert "RPA3003_ENV" in message
    assert "Ambiente inválido: 'hml'. Valores aceitos: dev, prd" in message


def test_settings_invalid_level_raises_config_error_with_variable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RPA3003_LOG_LEVEL", "verbose")
    with pytest.raises(ConfigError) as info:
        get_settings()
    assert "RPA3003_LOG_LEVEL" in str(info.value)


def test_settings_invalid_bool_raises_config_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RPA3003_CONSOLE_LOG", "talvez")
    with pytest.raises(ConfigError, match="RPA3003_CONSOLE_LOG"):
        get_settings()


def test_settings_invalid_provider_lists_accepted_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RPA3003_CREDENTIAL_PROVIDER", "vault")
    with pytest.raises(ConfigError) as info:
        get_settings()
    assert "RPA3003_CREDENTIAL_PROVIDER" in str(info.value)
    assert "Valores aceitos: env, memory, windows" in str(info.value)


def test_get_settings_is_cached_until_reset(monkeypatch: pytest.MonkeyPatch) -> None:
    first = get_settings()
    monkeypatch.setenv("RPA3003_ENV", "prd")
    assert get_settings() is first
    assert first.env is None
    reset_settings_cache()
    second = get_settings()
    assert second is not first
    assert second.env is Environment.PRD


def test_framework_settings_accepts_explicit_values() -> None:
    settings = FrameworkSettings(env=Environment.DEV, log_level="TRACE")
    assert settings.env is Environment.DEV
    assert settings.log_level == "TRACE"


# --- ProjectPaths (RF-002) ---------------------------------------------------------------


def test_project_paths_from_relative_root_are_absolute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    paths = ProjectPaths.from_root(Path("projects/demo_proj"))
    root = (tmp_path / "projects" / "demo_proj").resolve()
    for value in dataclasses.astuple(paths):
        assert isinstance(value, Path)
        assert value.is_absolute()
    assert paths.root == root
    assert paths.workflows == root / "workflows"
    assert paths.logs == paths.root / "logs"
    assert paths.data == root / "data"
    assert paths.input == paths.root / "data" / "input"
    assert paths.output == root / "data" / "output"
    assert paths.temp == root / "data" / "temp"
    assert paths.main_py == root / "main.py"
    assert paths.global_vars_py == root / "global_vars.py"
    assert paths.name == "demo_proj"


def test_project_paths_accept_str(tmp_path: Path) -> None:
    assert ProjectPaths.from_root(str(tmp_path)) == ProjectPaths.from_root(tmp_path)


def test_project_paths_is_immutable(tmp_path: Path) -> None:
    paths = ProjectPaths.from_root(tmp_path)
    with pytest.raises(dataclasses.FrozenInstanceError):
        paths.root = tmp_path  # type: ignore[misc]


def test_env_workflow_dir_step_file_and_lock_file(tmp_path: Path) -> None:
    paths = ProjectPaths.from_root(tmp_path)
    assert paths.env_workflow_dir(Environment.PRD) == paths.workflows / "prd"
    assert paths.step_file(Environment.DEV, "chama_api") == paths.workflows / "dev" / "chama_api.py"
    assert paths.step_file(Environment.PRD, "on_error") == paths.workflows / "prd" / "on_error.py"
    assert paths.lock_file(Environment.PRD) == paths.root / ".rpa3003_prd.lock"
    assert paths.lock_file(Environment.DEV).name == ".rpa3003_dev.lock"


@pytest.mark.parametrize("step", ["ChamaApi", "1passo", "chama-api", "", "_interno"])
def test_step_file_rejects_invalid_step_name(tmp_path: Path, step: str) -> None:
    paths = ProjectPaths.from_root(tmp_path)
    with pytest.raises(ConfigError) as info:
        paths.step_file(Environment.DEV, step)
    assert str(info.value) == (
        f"Nome de step inválido: '{step}' (use letras minúsculas, dígitos e '_', começando por "
        "letra)"
    )


def test_ensure_runtime_dirs_creates_and_is_idempotent(tmp_path: Path) -> None:
    paths = ProjectPaths.from_root(tmp_path / "novo")
    paths.ensure_runtime_dirs()
    paths.ensure_runtime_dirs()
    for directory in (paths.logs, paths.input, paths.output, paths.temp):
        assert directory.is_dir()


def test_ensure_runtime_dirs_respects_redirected_attributes(tmp_path: Path) -> None:
    runtime = tmp_path / "rt"
    paths = dataclasses.replace(
        ProjectPaths.from_root(tmp_path / "proj"),
        logs=runtime / "logs",
        input=runtime / "in",
        output=runtime / "out",
        temp=runtime / "tmp",
    )
    paths.ensure_runtime_dirs()
    assert sorted(p.name for p in runtime.iterdir()) == ["in", "logs", "out", "tmp"]
    assert not (tmp_path / "proj").exists()


# --- validate_project_name (RF-004) ------------------------------------------------------


def test_validate_project_name_accepts_valid_name() -> None:
    assert validate_project_name("conciliacao_bancaria") == "conciliacao_bancaria"
    assert validate_project_name("xyz") == "xyz"
    assert validate_project_name("a" * 50) == "a" * 50


@pytest.mark.parametrize(
    ("name", "rule"),
    [
        ("Conciliacao", f"deve casar com {PROJECT_NAME_PATTERN.pattern}"),
        ("1projeto", f"deve casar com {PROJECT_NAME_PATTERN.pattern}"),
        ("ab", f"deve casar com {PROJECT_NAME_PATTERN.pattern}"),
        ("meu-projeto", f"deve casar com {PROJECT_NAME_PATTERN.pattern}"),
        ("a" * 51, f"deve casar com {PROJECT_NAME_PATTERN.pattern}"),
        ("class", "é palavra reservada do Python"),
        ("json", "conflita com módulo da biblioteca padrão"),
    ],
)
def test_validate_project_name_rejects_with_rule(name: str, rule: str) -> None:
    with pytest.raises(InvalidProjectNameError) as info:
        validate_project_name(name)
    assert rule in str(info.value)
    assert name in str(info.value)


# --- resolução de diretórios -------------------------------------------------------------


def test_resolve_projects_dir_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert resolve_projects_dir() == (tmp_path / "projects").resolve()
    monkeypatch.setenv("RPA3003_PROJECTS_DIR", str(tmp_path / "via_env"))
    reset_settings_cache()
    assert resolve_projects_dir() == (tmp_path / "via_env").resolve()
    assert resolve_projects_dir("explicito") == (tmp_path / "explicito").resolve()


def test_resolve_project_root_found_and_missing(make_project: MakeProject, tmp_path: Path) -> None:
    root = make_project("demo_proj")
    assert resolve_project_root("demo_proj", tmp_path / "projects") == root.resolve()
    with pytest.raises(ProjectNotFoundError) as info:
        resolve_project_root("inexistente", tmp_path / "projects")
    assert str(info.value) == (
        f"Projeto 'inexistente' não encontrado em {(tmp_path / 'projects').resolve()}"
    )


def test_find_projects_lists_only_dirs_with_main(make_project: MakeProject, tmp_path: Path) -> None:
    make_project("zeta_proj")
    make_project("alfa_proj")
    (tmp_path / "projects" / "sem_main").mkdir()
    (tmp_path / "projects" / "arquivo.txt").write_text("x", encoding="utf-8")
    assert find_projects(tmp_path / "projects") == ["alfa_proj", "zeta_proj"]


def test_find_projects_missing_dir_returns_empty(tmp_path: Path) -> None:
    assert find_projects(tmp_path / "nao_existe") == []


# --- validate_project_structure e find_step_names (RF-003) ------------------------------


def _main_source(body: str) -> str:
    return f"def orchestrate(context, steps):\n{body}"


def test_valid_project_has_no_problems(make_project: MakeProject) -> None:
    assert validate_project_structure(make_project()) == []


def test_missing_step_is_reported_as_absent(make_project: MakeProject) -> None:
    main = _main_source(
        "    steps.prepara_ambiente.run(context)\n    steps.chama_api.run(context)\n"
    )
    root = make_project(
        files={"main.py": main, "workflows/dev/chama_api.py": "def run(context):\n    pass\n"}
    )
    assert validate_project_structure(root) == ["workflows/prd/chama_api.py: ausente"]
    assert validate_project_structure(root, env=Environment.DEV) == []
    assert validate_project_structure(root, env=Environment.PRD) == [
        "workflows/prd/chama_api.py: ausente"
    ]


def test_problems_follow_env_order(make_project: MakeProject) -> None:
    root = make_project(
        files={
            "workflows/prd/processa_dados.py": None,
            "workflows/dev/prepara_ambiente.py": "def executar(context):\n    pass\n",
        }
    )
    assert validate_project_structure(root) == [
        "workflows/dev/prepara_ambiente.py: função 'run(context)' não encontrada",
        "workflows/prd/processa_dados.py: ausente",
    ]


def test_missing_required_items_are_all_reported(tmp_path: Path) -> None:
    assert validate_project_structure(tmp_path) == [
        "workflows/__init__.py: ausente",
        "workflows/dev/__init__.py: ausente",
        "workflows/prd/__init__.py: ausente",
        "logs/: ausente",
        "data/: ausente",
        "main.py: ausente",
        "global_vars.py: ausente",
    ]


def test_step_without_run_function(make_project: MakeProject) -> None:
    root = make_project(
        files={"workflows/dev/prepara_ambiente.py": "def execute(context):\n    pass\n"}
    )
    assert validate_project_structure(root) == [
        "workflows/dev/prepara_ambiente.py: função 'run(context)' não encontrada"
    ]


def test_run_inside_class_does_not_count(make_project: MakeProject) -> None:
    source = "class Step:\n    def run(self, context):\n        pass\n"
    root = make_project(files={"workflows/dev/prepara_ambiente.py": source})
    assert "função 'run(context)' não encontrada" in validate_project_structure(root)[0]


@pytest.mark.parametrize("signature", ["def run():", "def run(*, context):"])
def test_step_run_without_positional_parameter(make_project: MakeProject, signature: str) -> None:
    root = make_project(files={"workflows/dev/processa_dados.py": f"{signature}\n    pass\n"})
    assert validate_project_structure(root) == [
        "workflows/dev/processa_dados.py: função 'run' deve receber 'context' como primeiro "
        "parâmetro"
    ]


@pytest.mark.parametrize(
    "signature",
    [
        "def run(context, registros):",
        "def run(ctx, /):",
        "def run(*args):",
        "def run(context, registros, *, limite=10):",
    ],
)
def test_free_step_signatures_are_valid(make_project: MakeProject, signature: str) -> None:
    root = make_project(files={"workflows/dev/processa_dados.py": f"{signature}\n    pass\n"})
    assert validate_project_structure(root) == []


@pytest.mark.parametrize("signature", ["def run(context, extra):", "def run():"])
def test_on_error_must_receive_only_context(make_project: MakeProject, signature: str) -> None:
    root = make_project(files={"workflows/prd/on_error.py": f"{signature}\n    pass\n"})
    assert validate_project_structure(root) == [
        "workflows/prd/on_error.py: função 'run' deve receber exatamente 1 parâmetro (context)"
    ]


def test_on_error_is_optional_but_checked_when_present(make_project: MakeProject) -> None:
    root = make_project(files={"workflows/dev/on_error.py": "def run(context):\n    pass\n"})
    assert validate_project_structure(root) == []
    (root / "workflows" / "dev" / "on_error.py").write_text("x = 1\n", encoding="utf-8")
    assert validate_project_structure(root) == [
        "workflows/dev/on_error.py: função 'run(context)' não encontrada"
    ]
    (root / "workflows" / "dev" / "on_error.py").write_text("def run(c)\n", encoding="utf-8")
    [problem] = validate_project_structure(root)
    assert problem.startswith("workflows/dev/on_error.py: erro de sintaxe na linha 1")


def test_helper_module_not_called_is_ignored(make_project: MakeProject) -> None:
    root = make_project(files={"workflows/dev/calculos.py": "VALOR = 1\n"})
    assert validate_project_structure(root) == []


def test_syntax_error_is_reported_with_line_without_raising(make_project: MakeProject) -> None:
    source = '"""Step."""\n\n\ndef run(context)\n    pass\n'
    root = make_project(files={"workflows/prd/finaliza_processo.py": source})
    [problem] = validate_project_structure(root)
    assert problem.startswith("workflows/prd/finaliza_processo.py: erro de sintaxe na linha 4")


def test_null_byte_is_reported_as_syntax_error(make_project: MakeProject) -> None:
    root = make_project(files={"workflows/dev/prepara_ambiente.py": "def run(context):\n    \0\n"})
    [problem] = validate_project_structure(root)
    assert "erro de sintaxe" in problem


def test_value_error_from_parser_is_reported(
    make_project: MakeProject, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = make_project()

    def fake_parse(*args: object, **kwargs: object) -> None:
        raise ValueError("source code string cannot contain null bytes")

    monkeypatch.setattr("rpa_3003.core.config.ast.parse", fake_parse)
    assert validate_project_structure(root) == [
        "main.py: erro de sintaxe na linha 1: source code string cannot contain null bytes"
    ]


def test_unreadable_step_is_reported(make_project: MakeProject) -> None:
    root = make_project()
    (root / "workflows" / "dev" / "prepara_ambiente.py").write_bytes(b"\xff\xfe\x00def run(c): 1")
    [problem] = validate_project_structure(root)
    assert problem.startswith("workflows/dev/prepara_ambiente.py: não foi possível ler o arquivo")


def test_main_py_syntax_error_skips_step_checks(make_project: MakeProject) -> None:
    root = make_project(
        files={
            "main.py": "def orchestrate(context, steps)\n    pass\n",
            "workflows/prd/processa_dados.py": None,
            "workflows/dev/on_error.py": "def run():\n    pass\n",
        }
    )
    problems = validate_project_structure(root)
    assert problems[0].startswith("main.py: erro de sintaxe na linha 1")
    assert problems[1:] == [
        "workflows/dev/on_error.py: função 'run' deve receber exatamente 1 parâmetro (context)"
    ]


def test_unreadable_main_py_is_reported(make_project: MakeProject) -> None:
    root = make_project()
    (root / "main.py").write_bytes(b"\xff\xfe\x00orchestrate")
    [problem] = validate_project_structure(root)
    assert problem.startswith("main.py: não foi possível ler o arquivo")


def test_main_py_without_steps(make_project: MakeProject) -> None:
    root = make_project(files={"main.py": _main_source("    pass\n")})
    assert validate_project_structure(root) == [
        "main.py: nenhum step chamado (use steps.<nome>.run(context, ...))"
    ]


def test_main_py_must_not_call_on_error(make_project: MakeProject) -> None:
    main = _main_source(
        "    steps.prepara_ambiente.run(context)\n    steps.on_error.run(context)\n"
    )
    root = make_project(files={"main.py": main})
    assert validate_project_structure(root) == [
        "main.py: 'on_error' é chamado automaticamente pelo framework; não o chame em main.py"
    ]


def test_main_py_invalid_step_name(make_project: MakeProject) -> None:
    main = _main_source(
        "    steps.prepara_ambiente.run(context)\n    steps.ChamaApi.run(context)\n"
    )
    root = make_project(files={"main.py": main})
    assert validate_project_structure(root) == [
        "main.py: nome de step inválido 'ChamaApi' (use letras minúsculas, dígitos e '_', "
        "começando por letra)"
    ]


def test_tests_dir_backups_and_staging_are_optional_and_ignored(make_project: MakeProject) -> None:
    root = make_project()
    (root / ".deploy_backups" / "prd_20260101-000000").mkdir(parents=True)
    (root / "workflows" / ".prd_staging_abcd1234").mkdir()
    (root / "workflows" / ".prd_staging_abcd1234" / "prepara_ambiente.py").write_text(
        "quebrado(", encoding="utf-8"
    )
    assert validate_project_structure(root) == []
    (root / "tests").mkdir()
    (root / "tests" / "test_x.py").write_text("quebrado(", encoding="utf-8")
    assert validate_project_structure(root) == []


def test_directory_in_place_of_file_is_absent(make_project: MakeProject) -> None:
    root = make_project(files={"main.py": None})
    (root / "main.py").mkdir()
    assert validate_project_structure(root) == ["main.py: ausente"]


def test_find_step_names_order_and_dedup(tmp_path: Path) -> None:
    main = tmp_path / "main.py"
    main.write_text(
        "def orchestrate(context, steps):\n"
        "    steps.prepara_ambiente.run(context)\n"
        "    try:\n"
        "        registros = steps.chama_api.run(context)\n"
        "    finally:\n"
        "        steps.finaliza_processo.run(context)\n"
        "    outro.ignorado.run(context)\n"
        "    steps.prepara_ambiente.run(context, registros)\n",
        encoding="utf-8",
    )
    assert find_step_names(main) == ["prepara_ambiente", "chama_api", "finaliza_processo"]


def test_find_step_names_errors_are_config_errors(tmp_path: Path) -> None:
    main = tmp_path / "main.py"
    main.write_text("def orchestrate(context, steps)\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="erro de sintaxe na linha 1"):
        find_step_names(main)
    with pytest.raises(ConfigError, match="não foi possível ler o arquivo"):
        find_step_names(tmp_path / "inexistente.py")
