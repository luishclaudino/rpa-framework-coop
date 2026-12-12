"""Testes ponta a ponta sobre o template `example` empacotado (§12.1, §12.6).

O CLI roda em subprocesso (`python -X utf8 -m rpa_3003 ...`), como no uso real: `create` →
`validate` → `run` em dev e prd → `test` em dev e prd → `deploy`. Cobrem RF-001, RF-013, RF-053,
RF-056 (fluxos E2E), RF-058, RNF-009, OBJ-03, OBJ-04, OBJ-05 e as regras do scaffold de §11.4.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

from rpa_3003 import __version__

CreateProject = Callable[..., Path]

FRAMEWORK_ROOT = Path(__file__).resolve().parents[2]
SUBPROCESS_TIMEOUT_S = 120

# §10.2: regex oficial de conformidade das linhas de log.
LOG_LINE_REGEX = re.compile(
    r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] "
    r"\[(TRACE|DEBUG|INFO|SUCCESS|WARNING|ERROR|CRITICAL)\] "
    r"\[[^\[\]]+\.py\] \[\d+\] \[[^\[\]\r\n]+\] .*$"
)
# §10.1: o traceback de `logger.exception()` é anexado após a linha do registro (RF-013 exige a
# regex em 100% das linhas não-traceback).
TRACEBACK_HEADER = "Traceback (most recent call last):"
# OBJ-03: do `create` à primeira execução bem-sucedida em até 15 min.
OBJ03_MAX_ONBOARDING_S = 15 * 60
RUN_ID_PATTERN = r"\d{8}-\d{6}-[0-9a-f]{6}"

# OBJ-05: senha de teste (≥ 4 caracteres, mascarável pelo RF-017) servida pelo provider em memória.
TEST_PASSWORD = "S3nh@E2E-OBJ05"
TASK_ANCHOR = '    log.info("Executando tarefa principal (env={})", context.env)\n'
CREDENTIAL_SNIPPET = """\
    from rpa_3003.core.credentials import MemoryCredentialProvider, get_credential_provider
    from rpa_3003.core.exceptions import ConfigError

    provider = get_credential_provider()
    if not isinstance(provider, MemoryCredentialProvider):
        raise ConfigError("teste OBJ-05 exige RPA3003_CREDENTIAL_PROVIDER=memory")
    target = global_vars.CREDENTIAL_TARGETS[context.env]["SISTEMA_ALVO"]
    provider.set(target, "ana", "<SENHA>")
    cred = global_vars.get_credential("SISTEMA_ALVO", context.env)
    log.info("Login no sistema alvo: usuário={} senha={}", cred.username, cred.password)
    log.debug(f"Concatenação manual: {cred.username}:{cred.password}")
    log.warning("Credencial em uso: {} | {!r}", cred, cred)
    if context.extra_args == ["--falhar"]:
        raise BusinessError(f"Login recusado para {cred.username} com a senha {cred.password}")
    if context.extra_args == ["--falhar-tecnico"]:
        raise ConnectionError(f"401 em http://{cred.username}:{cred.password}@sistema")
""".replace("<SENHA>", TEST_PASSWORD)

DEPLOY_MARKER = "Versão promovida por deploy (E2E)"
NEW_STEP_SOURCE = '''"""Step novo criado em dev e chamado pelo main.py (RF-056)."""

from __future__ import annotations

from rpa_3003.core.workflow import ExecutionContext


def run(context: ExecutionContext) -> None:
    context.logger.info("novo_step executado em {}", context.env.value)
'''
FINAL_STEP_CALL = "    steps.finaliza_processo.run(context, relatorio)\n"

# Árvore de §11.1: 23 arquivos (18 de código/configuração/documentação + 5 `.gitkeep`) e 10
# diretórios.
EXPECTED_FILES = frozenset(
    {
        "README.md",
        "main.py",
        "global_vars.py",
        "workflows/__init__.py",
        *(
            f"workflows/{env}/{name}.py"
            for env in ("dev", "prd")
            for name in (
                "__init__",
                "prepara_ambiente",
                "gera_relatorio",
                "finaliza_processo",
                "on_error",
            )
        ),
        "tests/pytest.ini",
        "tests/conftest.py",
        "tests/test_global_vars.py",
        "tests/test_steps.py",
        "tests/fixtures/.gitkeep",
        "logs/.gitkeep",
        "data/input/.gitkeep",
        "data/output/.gitkeep",
        "data/temp/.gitkeep",
    }
)
EXPECTED_DIRS = frozenset(
    {
        "workflows",
        "workflows/dev",
        "workflows/prd",
        "tests",
        "tests/fixtures",
        "logs",
        "data",
        "data/input",
        "data/output",
        "data/temp",
    }
)
RUNTIME_SNAPSHOT = {
    "logs": ["logs/.gitkeep"],
    "data": ["data/input/.gitkeep", "data/output/.gitkeep", "data/temp/.gitkeep"],
}
# §11.4.4: o único I001 permitido vem destes imports (módulos do projeto, que o isort do
# framework classifica como de terceiros, separados de `rpa_3003`).
ALLOWED_ISORT_IMPORTS = ("import global_vars", "from main import orchestrate")
SYNTAX_CHECK = "import ast,sys; ast.parse(open(sys.argv[1],encoding='utf-8').read())"
INTEGRATION_TEST = '''"""Teste que acessaria um sistema real."""

from __future__ import annotations

import pytest


@pytest.mark.integration
def test_sistema_real() -> None:
    assert True
'''


def _run(
    command: Sequence[str], *, cwd: Path | None = None, env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    child_env = {**os.environ, "PYTHONIOENCODING": "utf-8", **(env or {})}
    return subprocess.run(
        list(command),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env,
        cwd=cwd,
        timeout=SUBPROCESS_TIMEOUT_S,
        check=False,
    )


def _cli(*args: str, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return _run([sys.executable, "-X", "utf8", "-m", "rpa_3003", *args], env=env)


def _relative(root: Path, *, files: bool) -> set[str]:
    return {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if (path.is_file() if files else path.is_dir())
    }


def _log_lines(root: Path) -> list[str]:
    """Linhas de todos os arquivos de log do projeto, em ordem cronológica (nome datado)."""
    return [
        line
        for path in sorted((root / "logs").glob(f"{root.name}_*.log"))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def _records(lines: Sequence[str]) -> list[str]:
    """Linhas de registro (as que casam com a regex de §10.2), sem os tracebacks anexados."""
    return [line for line in lines if LOG_LINE_REGEX.match(line)]


def _assert_log_conformant(lines: Sequence[str]) -> None:
    """RF-013/OBJ-04: toda linha casa com a regex de §10.2, exceto o traceback que o loguru anexa
    (§10.1) logo após um registro ERROR/CRITICAL, que vai até o registro seguinte."""
    assert lines, "nenhuma linha de log gerada"
    level: str | None = None
    in_traceback = False
    for number, line in enumerate(lines, start=1):
        match = LOG_LINE_REGEX.match(line)
        if match:
            level, in_traceback = match.group(1), False
            continue
        if not in_traceback:
            assert level in ("ERROR", "CRITICAL"), f"linha {number} fora da regex: {line!r}"
            assert line == TRACEBACK_HEADER, f"linha {number} fora da regex: {line!r}"
            in_traceback = True


def _message(record: str) -> str:
    """Mensagem de uma linha de registro (o que vem depois de `[user] `)."""
    return record.split("] ", 5)[5]


def _source_snapshot(root: Path) -> dict[str, str]:
    """SHA-256 dos arquivos do projeto fora de logs/, data/ e __pycache__/."""
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file()
        and path.relative_to(root).parts[0] not in ("logs", "data")
        and "__pycache__" not in path.parts
    }


def _insert_after(path: Path, anchor: str, addition: str) -> None:
    source = path.read_text(encoding="utf-8")
    assert source.count(anchor) == 1, f"âncora ausente ou repetida em {path}"
    path.write_text(source.replace(anchor, anchor + addition), encoding="utf-8")


def _insert_before(path: Path, anchor: str, addition: str) -> None:
    source = path.read_text(encoding="utf-8")
    assert source.count(anchor) == 1, f"âncora ausente ou repetida em {path}"
    path.write_text(source.replace(anchor, addition + anchor), encoding="utf-8")


@pytest.fixture
def projects_dir(tmp_path: Path) -> Path:
    return tmp_path / "projects"


@pytest.fixture
def create_project(projects_dir: Path) -> CreateProject:
    """Cria um projeto com `rpa3003 create` (subprocesso) e devolve a raiz."""

    def _create(name: str = "demo_proj") -> Path:
        completed = _cli("create", name, "--projects-dir", str(projects_dir))
        assert completed.returncode == 0, completed.stderr
        assert completed.stdout.splitlines()[-1] == f"Próximo passo: rpa3003 run {name} --env dev"
        return projects_dir / name

    return _create


# --- RF-001: estrutura gerada --------------------------------------------------------------


def test_create_generates_tree_of_section_11_1(create_project: CreateProject) -> None:
    root = create_project()
    files = _relative(root, files=True)
    assert len(EXPECTED_FILES) == 23
    assert len(EXPECTED_DIRS) == 10
    assert files == EXPECTED_FILES
    assert _relative(root, files=False) == EXPECTED_DIRS
    assert not [name for name in files if name.endswith(".tpl")]


def test_generated_python_files_have_valid_syntax(create_project: CreateProject) -> None:
    root = create_project()
    python_files = sorted(root.rglob("*.py"))
    assert len(python_files) == 16
    for path in python_files:
        completed = _run([sys.executable, "-c", SYNTAX_CHECK, str(path)])
        assert completed.returncode == 0, f"{path}: {completed.stderr}"


# --- §11.4: validate e ruff ----------------------------------------------------------------


def test_generated_project_passes_validate(create_project: CreateProject) -> None:
    root = create_project()
    completed = _cli("validate", "demo_proj", "--projects-dir", str(root.parent))
    assert completed.returncode == 0, completed.stdout
    assert completed.stdout == "Projeto 'demo_proj' válido.\n"


@pytest.mark.skipif(importlib.util.find_spec("ruff") is None, reason="ruff não instalado")
def test_generated_python_passes_ruff_except_project_imports(create_project: CreateProject) -> None:
    root = create_project()
    ruff = [
        sys.executable,
        "-m",
        "ruff",
        "check",
        "--no-cache",
        "--output-format",
        "json",
        "--config",
        str(FRAMEWORK_ROOT / "pyproject.toml"),
    ]

    completed = _run([*ruff, str(root)], cwd=FRAMEWORK_ROOT)
    diagnostics = json.loads(completed.stdout)
    for diagnostic in diagnostics:
        source = Path(diagnostic["filename"]).read_text(encoding="utf-8").splitlines()
        block = source[diagnostic["location"]["row"] - 1 : diagnostic["end_location"]["row"]]
        assert diagnostic["code"] == "I001", diagnostic
        assert any(line in ALLOWED_ISORT_IMPORTS for line in block), diagnostic

    # Com `global_vars` e `main` reconhecidos como módulos do projeto, nada resta.
    isort_project = "lint.isort.known-first-party = ['global_vars', 'main']"
    completed = _run([*ruff, "--config", isort_project, str(root)], cwd=FRAMEWORK_ROOT)
    assert completed.returncode == 0, completed.stdout
    assert json.loads(completed.stdout) == []


# --- RF-053: execução sem alterações -------------------------------------------------------


def test_run_in_dev_and_prd_returns_0_and_writes_two_reports(create_project: CreateProject) -> None:
    root = create_project("e2e_proj")
    projects = str(root.parent)

    dev = _cli("run", "e2e_proj", "--projects-dir", projects)
    assert dev.returncode == 0, dev.stderr
    prd = _cli("run", "e2e_proj", "--env", "prd", "--projects-dir", projects)
    assert prd.returncode == 0, prd.stderr

    reports = sorted((root / "data" / "output").glob("relatorio_*.json"))
    assert len(reports) == 2
    contents = [json.loads(path.read_text(encoding="utf-8")) for path in reports]
    assert sorted(content["ambiente"] for content in contents) == ["dev", "prd"]
    for path, content in zip(reports, contents, strict=True):
        assert path.name == f"relatorio_{content['run_id']}.json"
        assert content["total"] == 60
    assert not list(root.glob(".rpa3003_*.lock"))


# --- RF-058: testes do projeto -------------------------------------------------------------


@pytest.mark.parametrize(
    ("env_args", "env"), [((), "dev"), (("--env", "prd"), "prd")], ids=["dev", "prd"]
)
def test_rpa3003_test_passes_the_8_template_tests(
    create_project: CreateProject, env_args: tuple[str, ...], env: str
) -> None:
    root = create_project()
    completed = _cli("test", "demo_proj", *env_args, "--projects-dir", str(root.parent))
    assert completed.returncode == 0, completed.stdout
    assert f"Executando testes do projeto 'demo_proj' (env={env})" in completed.stdout
    assert "collected 8 items" in completed.stdout
    assert " 8 passed" in completed.stdout
    for directory, expected in RUNTIME_SNAPSHOT.items():
        assert sorted(_relative(root / directory, files=True)) == [
            name.removeprefix(f"{directory}/") for name in expected
        ]


def test_pytest_from_project_root_uses_project_ini(create_project: CreateProject) -> None:
    root = create_project()
    completed = _run([sys.executable, "-X", "utf8", "-m", "pytest", "tests"], cwd=root)
    assert completed.returncode == 0, completed.stdout
    assert "configfile: pytest.ini" in completed.stdout
    assert f"rootdir: {root / 'tests'}" in completed.stdout
    assert "pyproject.toml" not in completed.stdout
    assert "coverage" not in completed.stdout.lower()
    assert " 8 passed" in completed.stdout


def test_integration_tests_run_only_when_selected(create_project: CreateProject) -> None:
    root = create_project()
    (root / "tests" / "test_integracao.py").write_text(INTEGRATION_TEST, encoding="utf-8")
    projects = str(root.parent)

    default = _cli("test", "demo_proj", "--projects-dir", projects)
    assert default.returncode == 0, default.stdout
    assert "8 passed, 1 deselected" in default.stdout

    selected = _cli("test", "demo_proj", "--projects-dir", projects, "--", "-m", "integration")
    assert selected.returncode == 0, selected.stdout
    assert "1 passed, 8 deselected" in selected.stdout


# --- OBJ-03 e RNF-009: onboarding create → run --------------------------------------------


def test_onboarding_create_then_first_run_needs_no_code_change(projects_dir: Path) -> None:
    start = time.perf_counter()
    created = _cli("create", "e2e_proj", "--projects-dir", str(projects_dir))
    assert created.returncode == 0, created.stderr
    root = projects_dir / "e2e_proj"
    sources = _source_snapshot(root)

    completed = _cli("run", "e2e_proj", "--projects-dir", str(projects_dir))
    elapsed = time.perf_counter() - start

    assert completed.returncode == 0, completed.stderr
    assert elapsed <= OBJ03_MAX_ONBOARDING_S
    assert _source_snapshot(root) == sources
    assert not list(root.glob(".rpa3003_*.lock"))

    # RNF-009: cabeçalho (projeto, env, run_id, usuário, host, pid, python, rpa_3003) e rodapé.
    messages = [_message(record) for record in _records(_log_lines(root))]
    assert re.fullmatch(
        rf"Iniciando execução \| projeto=e2e_proj env=dev run_id={RUN_ID_PATTERN}", messages[0]
    )
    assert re.fullmatch(
        r"Ambiente de execução \| usuário=.+ host=\S+ pid=\d+ python=\d+\.\d+\.\d+ "
        rf"rpa_3003={re.escape(__version__)}",
        messages[1],
    )
    assert re.fullmatch(
        r"Execução finalizada \| status=success duração=\d{2}:\d{2}:\d{2} exit_code=0 "
        r"failed_step=-",
        messages[-1],
    )
    started = [message for message in messages if message.startswith("Iniciando step ")]
    assert started == [
        "Iniciando step 'prepara_ambiente'",
        "Iniciando step 'gera_relatorio'",
        "Iniciando step 'finaliza_processo'",
    ]


# --- OBJ-04 e RF-013/RF-014: 100% das linhas no formato oficial ----------------------------


def test_every_log_line_of_dev_and_prd_runs_matches_official_regex(
    create_project: CreateProject,
) -> None:
    root = create_project("e2e_proj")
    projects = str(root.parent)

    dev = _cli("run", "e2e_proj", "--user", "robo01", "--projects-dir", projects)
    assert dev.returncode == 0, dev.stderr
    dev_lines = _log_lines(root)
    prd = _cli(
        "run", "e2e_proj", "--env", "prd", "--log-level", "DEBUG", "--projects-dir", projects
    )
    assert prd.returncode == 0, prd.stderr

    lines = _log_lines(root)
    assert len(lines) > len(dev_lines) > 0
    assert [line for line in lines if not LOG_LINE_REGEX.match(line)] == []
    assert all("] [robo01] " in line for line in dev_lines)
    assert any("[DEBUG] [prepara_ambiente.py]" in line for line in lines[len(dev_lines) :])
    # §13.3: o on_error nunca roda em execuções bem-sucedidas.
    assert not [line for line in lines if "on_error" in line]
    # O console (stderr) usa o mesmo formato (RF-013).
    for completed in (dev, prd):
        console = completed.stderr.splitlines()
        assert console
        assert [line for line in console if not LOG_LINE_REGEX.match(line)] == []


# --- OBJ-05: senha de credencial nunca chega ao log ----------------------------------------


def test_memory_credential_password_never_reaches_log_or_console(
    create_project: CreateProject,
) -> None:
    root = create_project("e2e_proj")
    projects = str(root.parent)
    _insert_after(root / "workflows" / "dev" / "gera_relatorio.py", TASK_ANCHOR, CREDENTIAL_SNIPPET)
    memory = {"RPA3003_CREDENTIAL_PROVIDER": "memory"}
    run = ("run", "e2e_proj", "--log-level", "DEBUG", "--projects-dir", projects)

    success = _cli(*run, env=memory)
    assert success.returncode == 0, success.stderr
    success_lines = _log_lines(root)
    failure = _cli(*run, "--", "--falhar", env=memory)
    assert failure.returncode == 3, failure.stderr
    business_lines = _log_lines(root)
    # Falha técnica: o traceback anexado ao registro também traria a mensagem com a senha.
    technical = _cli(*run, "--", "--falhar-tecnico", env=memory)
    assert technical.returncode == 1, technical.stderr

    lines = _log_lines(root)
    _assert_log_conformant(lines)
    assert "ConnectionError: 401 em http://ana:****@sistema" in lines
    assert TEST_PASSWORD not in "\n".join(lines)
    for completed in (success, failure, technical):
        assert TEST_PASSWORD not in completed.stdout + completed.stderr
    for run_lines in (
        success_lines,
        business_lines[len(success_lines) :],
        lines[len(business_lines) :],
    ):
        messages = [_message(record) for record in _records(run_lines)]
        assert "Credencial obtida: target=rpa3003/e2e_proj/dev/sistema_alvo usuário=ana" in messages
        assert "Login no sistema alvo: usuário=ana senha=****" in messages
        assert "Concatenação manual: ana:****" in messages
    assert any("[INFO] [credentials.py]" in line and "Credencial obtida:" in line for line in lines)
    # §13.3: o on_error roda só na falha; a mensagem do erro e a dele também saem mascaradas.
    assert not [line for line in success_lines if "on_error" in line]
    failure_messages = [_message(record) for record in _records(lines[len(success_lines) :])]
    assert "Iniciando step 'on_error'" in failure_messages
    assert (
        "Erro de negócio no step 'gera_relatorio': Login recusado para ana com a senha ****"
        in failure_messages
    )
    assert (
        "Execução finalizada com status business_error no step gera_relatorio: "
        "Login recusado para ana com a senha ****" in failure_messages
    )
    _assert_log_conformant(lines)


# --- RF-056: fluxos E2E do deploy ----------------------------------------------------------


def test_deploy_promotes_changed_step_and_prd_run_reflects_it(
    create_project: CreateProject,
) -> None:
    root = create_project("e2e_proj")
    projects = str(root.parent)
    dev_step = root / "workflows" / "dev" / "gera_relatorio.py"
    prd_step = root / "workflows" / "prd" / "gera_relatorio.py"
    _insert_after(dev_step, TASK_ANCHOR, f'    log.info("{DEPLOY_MARKER}")\n')
    prd_before = prd_step.read_bytes()

    before = _cli("run", "e2e_proj", "--env", "prd", "--projects-dir", projects)
    assert before.returncode == 0, before.stderr
    assert DEPLOY_MARKER not in "\n".join(_log_lines(root))

    dry_run = _cli("deploy", "e2e_proj", "--dry-run", "--projects-dir", projects)
    assert dry_run.returncode == 0, dry_run.stderr
    assert dry_run.stdout.splitlines() == [
        "Plano de deploy dev → prd do projeto 'e2e_proj':",
        "  ~ gera_relatorio.py",
        "adicionados=0 modificados=1 removidos=0 mantidos=0 inalterados=3",
        "Simulação (--dry-run): nenhuma alteração aplicada.",
    ]
    assert prd_step.read_bytes() == prd_before
    assert not (root / ".deploy_backups").exists()

    deploy = _cli("deploy", "e2e_proj", "--yes", "--projects-dir", projects)
    assert deploy.returncode == 0, deploy.stderr
    [backup_dir] = (root / ".deploy_backups").iterdir()
    assert deploy.stdout.splitlines()[-1] == (
        "Deploy concluído: adicionados=0 modificados=1 removidos=0 mantidos=0 inalterados=3. "
        f"Backup: {backup_dir}"
    )
    assert prd_step.read_bytes() == dev_step.read_bytes()
    assert (backup_dir / "gera_relatorio.py").read_bytes() == prd_before
    manifest = json.loads((backup_dir / "deploy.json").read_text(encoding="utf-8"))
    assert manifest["framework_version"] == __version__

    lines_before_run = len(_log_lines(root))
    after = _cli("run", "e2e_proj", "--env", "prd", "--projects-dir", projects)
    assert after.returncode == 0, after.stderr
    lines = _log_lines(root)
    prd_run = [_message(record) for record in _records(lines[lines_before_run:])]
    assert DEPLOY_MARKER in prd_run
    assert prd_run[-1].startswith("Execução finalizada | status=success")

    messages = [_message(record) for record in _records(lines)]
    assert any(
        re.fullmatch(r"Deploy iniciado \| projeto=e2e_proj origem=dev destino=prd usuário=.+", m)
        for m in messages
    )
    assert "Deploy: modificado gera_relatorio.py" in messages
    assert (
        "Deploy concluído | adicionados=0 modificados=1 removidos=0 mantidos=0 "
        f"backup={backup_dir}" in messages
    )
    _assert_log_conformant(lines)

    again = _cli("deploy", "e2e_proj", "--yes", "--projects-dir", projects)
    assert again.returncode == 0, again.stderr
    assert again.stdout == (
        "Nenhuma alteração para implantar: workflows/prd já está igual a workflows/dev.\n"
    )


def test_new_step_called_in_main_runs_in_prd_only_after_deploy(
    create_project: CreateProject,
) -> None:
    root = create_project("e2e_proj")
    projects = str(root.parent)
    (root / "workflows" / "dev" / "novo_step.py").write_text(NEW_STEP_SOURCE, encoding="utf-8")
    _insert_before(root / "main.py", FINAL_STEP_CALL, "    steps.novo_step.run(context)\n")
    output = root / "data" / "output"

    dev = _cli("run", "e2e_proj", "--projects-dir", projects)
    assert dev.returncode == 0, dev.stderr
    assert "novo_step executado em dev" in [_message(r) for r in _records(_log_lines(root))]
    reports_after_dev = sorted(output.glob("relatorio_*.json"))
    assert len(reports_after_dev) == 1

    # `rpa3003 run --env prd` valida só o ambiente efetivo e para antes de chamar o main.py.
    lines_before = len(_log_lines(root))
    blocked = _cli("run", "e2e_proj", "--env", "prd", "--projects-dir", projects)
    assert blocked.returncode == 4
    assert blocked.stderr == "Projeto 'e2e_proj' inválido:\n- workflows/prd/novo_step.py: ausente\n"
    assert len(_log_lines(root)) == lines_before

    # O main.py chamado direto falha rápido no carregamento dos steps (código 4, nenhum step).
    direct = _run([sys.executable, "-X", "utf8", "main.py", "--env", "prd"], cwd=root)
    assert direct.returncode == 4, direct.stderr
    direct_run = [_message(record) for record in _records(_log_lines(root)[lines_before:])]
    assert not [message for message in direct_run if message.startswith("Iniciando step")]
    assert any(
        message.startswith("Falha ao carregar step 'workflows.prd.novo_step'")
        for message in direct_run
    )
    assert re.fullmatch(
        r"Execução finalizada \| status=config_error duração=\d{2}:\d{2}:\d{2} exit_code=4 "
        r"failed_step=-",
        direct_run[-1],
    )
    assert sorted(output.glob("relatorio_*.json")) == reports_after_dev

    deploy = _cli("deploy", "e2e_proj", "--yes", "--projects-dir", projects)
    assert deploy.returncode == 0, deploy.stderr
    assert "  + novo_step.py" in deploy.stdout.splitlines()

    lines_before = len(_log_lines(root))
    prd = _cli("run", "e2e_proj", "--env", "prd", "--projects-dir", projects)
    assert prd.returncode == 0, prd.stderr
    prd_run = [_message(record) for record in _records(_log_lines(root)[lines_before:])]
    assert "Iniciando step 'novo_step'" in prd_run
    assert "novo_step executado em prd" in prd_run
    assert len(sorted(output.glob("relatorio_*.json"))) == 2
    _assert_log_conformant(_log_lines(root))
