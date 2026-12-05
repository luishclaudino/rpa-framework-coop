"""Interface de linha de comando `rpa3003` (§9).

Comandos: `create`, `run`, `deploy`, `test`, `list`, `validate`, `templates` e
`cred set|check|delete`. Cada subcomando tem um handler privado `_cmd_<nome>(args) -> int`
registrado com `set_defaults(handler=...)`; `main` converte exceções do framework em
`Erro: <mensagem>` (stderr) e no código de saída da exceção (§9.4).
"""

from __future__ import annotations

import argparse
import getpass
import importlib.util
import os
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from rpa_3003 import __version__
from rpa_3003.core.config import (
    Environment,
    find_projects,
    get_settings,
    resolve_project_root,
    resolve_projects_dir,
    validate_project_structure,
)
from rpa_3003.core.credentials import get_credential_provider
from rpa_3003.core.deploy import ChangeAction, DeployPlan, apply_deploy, plan_deploy
from rpa_3003.core.exceptions import (
    ConfigError,
    CredentialError,
    InvalidProjectStructureError,
    RPA3003Error,
)
from rpa_3003.core.logger import (
    LoggerFactory,
    get_logger,
    register_secret,
    setup_logging,
    shutdown_logging,
)
from rpa_3003.templates.scaffold import list_templates, render_project

__all__ = ["build_parser", "main"]

Handler = Callable[[argparse.Namespace], int]

_EXIT_OK: Final[int] = 0
_EXIT_USAGE: Final[int] = 2
_EXIT_CONFIG: Final[int] = ConfigError.exit_code
_EXIT_INTERRUPTED: Final[int] = 130
_EXTRA_SEPARATOR: Final[str] = "--"
_ENV_CHOICES: Final[tuple[str, ...]] = tuple(env.value for env in Environment)
_LEVEL_CHOICES: Final[tuple[str, ...]] = (
    "TRACE",
    "DEBUG",
    "INFO",
    "SUCCESS",
    "WARNING",
    "ERROR",
    "CRITICAL",
)
_PROVIDER_CHOICES: Final[tuple[str, ...]] = ("windows", "env", "memory")
_YES_ANSWERS: Final[frozenset[str]] = frozenset({"s", "S"})
_PLAN_SYMBOLS: Final[dict[ChangeAction, str]] = {
    ChangeAction.ADDED: "+",
    ChangeAction.MODIFIED: "~",
    ChangeAction.REMOVED: "-",
}
# Opções do pytest que consomem o argumento seguinte: esse argumento nunca é caminho de teste.
_PYTEST_VALUE_OPTIONS: Final[frozenset[str]] = frozenset(
    {
        "-k",
        "-m",
        "-p",
        "-W",
        "-c",
        "-o",
        "-r",
        "--basetemp",
        "--capture",
        "--confcutdir",
        "--config-file",
        "--deselect",
        "--durations",
        "--ignore",
        "--ignore-glob",
        "--import-mode",
        "--junit-xml",
        "--junitxml",
        "--log-file",
        "--log-level",
        "--maxfail",
        "--override-ini",
        "--rootdir",
        "--tb",
    }
)

log = get_logger()


# --- parser -----------------------------------------------------------------------------


def _choice(
    label: str, choices: Sequence[str], normalize: Callable[[str], str]
) -> Callable[[str], str]:
    """Tipo do argparse que normaliza o valor e rejeita opções inválidas em português."""

    def convert(value: str) -> str:
        normalized = normalize(value.strip())
        if normalized not in choices:
            accepted = ", ".join(choices)
            raise argparse.ArgumentTypeError(
                f"{label} inválido: '{value}'. Valores aceitos: {accepted}"
            )
        return normalized

    return convert


def _add_help(parser: argparse.ArgumentParser) -> None:
    """Adiciona `-h/--help` com texto em português."""
    parser.add_argument("-h", "--help", action="help", help="mostra esta ajuda e sai")


def _add_projects_dir(parser: argparse.ArgumentParser) -> None:
    """Adiciona `--projects-dir` (precede RPA3003_PROJECTS_DIR e `projects` no CWD)."""
    parser.add_argument(
        "--projects-dir",
        dest="projects_dir",
        metavar="DIR",
        help="diretório de projetos (padrão: RPA3003_PROJECTS_DIR ou ./projects)",
    )


def _add_provider(parser: argparse.ArgumentParser) -> None:
    """Adiciona `--provider {windows,env,memory}`."""
    parser.add_argument(
        "--provider",
        type=_choice("Provider de credenciais", _PROVIDER_CHOICES, str.lower),
        choices=_PROVIDER_CHOICES,
        help="provider de credenciais (padrão: RPA3003_CREDENTIAL_PROVIDER ou windows)",
    )


def _subparser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
    name: str,
    description: str,
    handler: Handler | None,
    *,
    usage: str | None = None,
) -> argparse.ArgumentParser:
    """Cria um subcomando com ajuda em português, sem abreviação de opções."""
    parser = subparsers.add_parser(
        name,
        help=description,
        description=description,
        usage=usage,
        add_help=False,
        allow_abbrev=False,
    )
    _add_help(parser)
    parser.set_defaults(handler=handler, command_parser=parser, accepts_extra_args=False)
    return parser


def _build_cred_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Subcomandos `cred set`, `cred check` e `cred delete` (RF-021, RF-049)."""
    cred = _subparser(subparsers, "cred", "Gerencia credenciais do projeto.", None)
    actions = cred.add_subparsers(dest="cred_command", metavar="<subcomando>", title="subcomandos")

    cred_set = _subparser(
        actions, "set", "Grava uma credencial (senha lida sem eco).", _cmd_cred_set
    )
    cred_set.add_argument("target", help="target, ex.: rpa3003/<projeto>/<env>/<alias>")
    cred_set.add_argument("--username", required=True, metavar="USER", help="usuário da credencial")
    cred_set.add_argument(
        "--password-stdin",
        dest="password_stdin",
        action="store_true",
        help="lê a senha da primeira linha de stdin (nunca por argumento)",
    )
    _add_provider(cred_set)

    cred_check = _subparser(
        actions, "check", "Verifica se a credencial existe (mostra só o usuário).", _cmd_cred_check
    )
    cred_check.add_argument("target", help="target da credencial")
    _add_provider(cred_check)

    cred_delete = _subparser(actions, "delete", "Remove uma credencial.", _cmd_cred_delete)
    cred_delete.add_argument("target", help="target da credencial")
    cred_delete.add_argument("--yes", action="store_true", help="remove sem pedir confirmação")
    _add_provider(cred_delete)


def build_parser() -> argparse.ArgumentParser:
    """Constrói o parser com prog='rpa3003', --version e os subcomandos
    create, run, deploy, test, list, validate, templates e cred (set/check/delete), conforme §9.
    Cada subparser define `handler` via `set_defaults(handler=_cmd_<nome>)`.

    Os argumentos após `--` (de `run` e `test`) não passam pelo parser: `main` os separa antes
    da análise e os entrega ao handler em `args.extra_args`."""
    parser = argparse.ArgumentParser(
        prog="rpa3003",
        description="Framework RPA rpa_3003",
        add_help=False,
        allow_abbrev=False,
    )
    _add_help(parser)
    parser.add_argument(
        "--version",
        action="version",
        version=f"rpa3003 {__version__}",
        help="mostra a versão e sai",
    )
    parser.set_defaults(handler=None, command_parser=parser, accepts_extra_args=False)
    subparsers = parser.add_subparsers(dest="command", metavar="<comando>", title="comandos")
    env_type = _choice("Ambiente", _ENV_CHOICES, str.lower)

    create = _subparser(
        subparsers, "create", "Cria um projeto a partir de um template.", _cmd_create
    )
    create.add_argument("name", metavar="nome", help="nome do projeto (snake_case)")
    create.add_argument(
        "--template", default="example", metavar="NOME", help="template (padrão: example)"
    )
    _add_projects_dir(create)

    run = _subparser(
        subparsers,
        "run",
        "Executa o main.py do projeto em subprocesso.",
        _cmd_run,
        usage="rpa3003 run [opções] nome [-- argumentos extras]",
    )
    run.add_argument("name", metavar="nome", help="nome do projeto")
    run.add_argument(
        "--env",
        type=env_type,
        choices=_ENV_CHOICES,
        help="ambiente (padrão: RPA3003_ENV ou dev)",
    )
    run.add_argument("--user", metavar="USER", help="usuário registrado no campo [user] do log")
    run.add_argument(
        "--log-level",
        dest="log_level",
        type=_choice("Nível de log", _LEVEL_CHOICES, str.upper),
        choices=_LEVEL_CHOICES,
        metavar="NIVEL",
        help="nível mínimo de log (padrão: RPA3003_LOG_LEVEL ou INFO)",
    )
    run.add_argument(
        "--allow-concurrent",
        dest="allow_concurrent",
        action="store_true",
        help="permite execuções simultâneas do projeto no mesmo ambiente",
    )
    _add_projects_dir(run)
    run.set_defaults(accepts_extra_args=True)

    deploy = _subparser(
        subparsers, "deploy", "Promove workflows/dev para workflows/prd.", _cmd_deploy
    )
    deploy.add_argument("name", metavar="nome", help="nome do projeto")
    deploy.add_argument(
        "--dry-run", dest="dry_run", action="store_true", help="mostra o plano sem aplicar"
    )
    deploy.add_argument(
        "--prune", action="store_true", help="remove de prd os arquivos que não existem em dev"
    )
    deploy.add_argument(
        "--no-backup",
        dest="no_backup",
        action="store_true",
        help="não guarda a versão anterior de prd em .deploy_backups/",
    )
    deploy.add_argument("--yes", action="store_true", help="aplica sem pedir confirmação")
    deploy.add_argument("--user", metavar="USER", help="usuário registrado na auditoria do deploy")
    _add_projects_dir(deploy)

    test = _subparser(
        subparsers,
        "test",
        "Executa os testes do projeto (pasta tests/) com pytest.",
        _cmd_test,
        usage="rpa3003 test [opções] nome [-- argumentos do pytest]",
    )
    test.add_argument("name", metavar="nome", help="nome do projeto")
    test.add_argument(
        "--env",
        type=env_type,
        choices=_ENV_CHOICES,
        default=Environment.DEV.value,
        help="ambiente sob teste (padrão: dev)",
    )
    _add_projects_dir(test)
    test.set_defaults(accepts_extra_args=True)

    list_parser = _subparser(
        subparsers, "list", "Lista os projetos e o status de cada um.", _cmd_list
    )
    _add_projects_dir(list_parser)

    validate = _subparser(
        subparsers, "validate", "Valida a estrutura de um projeto.", _cmd_validate
    )
    validate.add_argument("name", metavar="nome", help="nome do projeto")
    validate.add_argument(
        "--env",
        type=env_type,
        choices=_ENV_CHOICES,
        help="valida só os steps deste ambiente (padrão: dev e prd)",
    )
    _add_projects_dir(validate)

    _subparser(subparsers, "templates", "Lista os templates disponíveis.", _cmd_templates)
    _build_cred_parser(subparsers)
    return parser


# --- handlers ---------------------------------------------------------------------------


def _tree_lines(root: Path) -> list[str]:
    """Árvore do projeto (diretórios primeiro, depois arquivos, em ordem alfabética)."""
    lines = [f"{root.name}/"]

    def walk(directory: Path, prefix: str) -> None:
        entries = sorted(directory.iterdir(), key=lambda item: (item.is_file(), item.name.lower()))
        for index, entry in enumerate(entries):
            last = index == len(entries) - 1
            suffix = "/" if entry.is_dir() else ""
            lines.append(f"{prefix}{'└── ' if last else '├── '}{entry.name}{suffix}")
            if entry.is_dir():
                walk(entry, prefix + ("    " if last else "│   "))

    walk(root, "")
    return lines


def _print_problems(name: str, problems: Sequence[str], *, error: bool = False) -> None:
    """Imprime `Projeto '<nome>' inválido:` e uma linha `- <problema>` por problema."""
    stream = sys.stderr if error else sys.stdout
    print(f"Projeto '{name}' inválido:", file=stream)
    for problem in problems:
        print(f"- {problem}", file=stream)


def _child_environment(**overrides: str) -> dict[str, str]:
    """Ambiente do subprocesso: o do processo atual com UTF-8 e as variáveis informadas."""
    return os.environ | {"PYTHONIOENCODING": "utf-8", **overrides}


def _cmd_create(args: argparse.Namespace) -> int:
    """`rpa3003 create <nome>`: gera o projeto e imprime a árvore criada (RF-044)."""
    destination = render_project(args.name, template=args.template, projects_dir=args.projects_dir)
    print(f"Projeto '{args.name}' criado em {destination}")
    for line in _tree_lines(destination):
        print(line)
    print(f"Próximo passo: rpa3003 run {args.name} --env dev")
    return _EXIT_OK


def _cmd_run(args: argparse.Namespace) -> int:
    """`rpa3003 run <nome>`: valida o ambiente efetivo e executa o main.py (RF-045)."""
    root = resolve_project_root(args.name, args.projects_dir)
    env = Environment(args.env) if args.env else (get_settings().env or Environment.DEV)
    problems = validate_project_structure(root, env=env)
    if problems:
        _print_problems(args.name, problems, error=True)
        return _EXIT_CONFIG

    command = [sys.executable, "-X", "utf8", str(root / "main.py")]
    if args.env is not None:
        command += ["--env", args.env]
    if args.user is not None:
        command += ["--user", args.user]
    if args.log_level is not None:
        command += ["--log-level", args.log_level]
    if args.allow_concurrent:
        command.append("--allow-concurrent")
    if args.extra_args:
        command += [_EXTRA_SEPARATOR, *args.extra_args]
    completed = subprocess.run(  # noqa: S603 - interpretador atual e main.py do projeto
        command, cwd=root, env=_child_environment(), check=False
    )
    return completed.returncode


def _print_plan(name: str, plan: DeployPlan) -> None:
    """Imprime o plano de deploy: uma linha por arquivo pendente ou mantido e o resumo."""
    print(f"Plano de deploy dev → prd do projeto '{name}':")
    for change in plan.changes:
        if change.action is ChangeAction.KEPT:
            print(f"  = {change.path} (somente em prd; use --prune para remover)")
        elif change.action in _PLAN_SYMBOLS:
            print(f"  {_PLAN_SYMBOLS[change.action]} {change.path}")
    print(plan.summary())


def _confirm(prompt: str) -> bool:
    """Pergunta s/N; somente `s`/`S` confirma (fim de entrada equivale a não)."""
    try:
        answer = input(prompt)
    except EOFError:
        return False
    return answer.strip() in _YES_ANSWERS


def _deploy(args: argparse.Namespace, root: Path) -> int:
    """Plano, confirmação e aplicação do deploy (com o log do projeto já configurado)."""
    try:
        plan = plan_deploy(root, prune=args.prune)
    except InvalidProjectStructureError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        for problem in exc.problems:
            print(f"- {problem}", file=sys.stderr)
        return exc.exit_code
    if not plan.has_changes:
        print("Nenhuma alteração para implantar: workflows/prd já está igual a workflows/dev.")
        return _EXIT_OK

    _print_plan(args.name, plan)
    if args.dry_run:
        print("Simulação (--dry-run): nenhuma alteração aplicada.")
        return _EXIT_OK
    if not args.yes:
        if sys.stdin is None or not sys.stdin.isatty():
            print(
                "Erro: confirmação necessária; use --yes em execuções não interativas",
                file=sys.stderr,
            )
            return _EXIT_USAGE
        prompt = (
            f"Aplicar {len(plan.pending())} alteração(ões) em workflows/prd do projeto "
            f"'{args.name}'? [s/N]: "
        )
        if not _confirm(prompt):
            log.info("Deploy cancelado pelo usuário")
            print("Deploy cancelado.")
            return _EXIT_OK

    result = apply_deploy(plan, backup=not args.no_backup, user=args.user)
    backup = str(result.backup_dir) if result.backup_dir is not None else None
    print(f"Deploy concluído: {plan.summary()}. Backup: {backup or 'não gerado (--no-backup)'}")
    return _EXIT_OK


def _cmd_deploy(args: argparse.Namespace) -> int:
    """`rpa3003 deploy <nome>`: promove dev → prd com plano e confirmação (RF-056).

    O log do projeto (`logs/<nome>_AAAA-MM-DD.log`) recebe a trilha de auditoria (P-07)."""
    root = resolve_project_root(args.name, args.projects_dir)
    setup_logging(
        root / "logs",
        user=args.user,
        file_prefix=args.name,
        console=get_settings().console_log,
    )
    try:
        return _deploy(args, root)
    finally:
        shutdown_logging()


def _is_test_target(root: Path, argument: str) -> bool:
    """True se o argumento é caminho de teste ou node id existente (ex.: tests/test_x.py::t)."""
    path_part = argument.split("::", 1)[0]
    if not path_part:
        return False
    try:
        return (root / path_part).exists()
    except (OSError, ValueError):
        return False


def _selects_tests(root: Path, extras: Sequence[str]) -> bool:
    """Indica se os argumentos do pytest já escolhem arquivos ou testes (caminhos posicionais)."""
    skip_next = False
    for argument in extras:
        if skip_next:
            skip_next = False
            continue
        if argument.startswith("-"):
            skip_next = argument in _PYTEST_VALUE_OPTIONS
            continue
        if _is_test_target(root, argument):
            return True
    return False


def _cmd_test(args: argparse.Namespace) -> int:
    """`rpa3003 test <nome>`: executa o pytest do projeto em subprocesso (RF-059).

    O caminho `<raiz>/tests` vai ao pytest quando os argumentos extras não escolhem arquivos ou
    testes; se escolhem (ex.: `-- tests/test_steps.py::test_x`), só eles são executados, e o
    pytest continua usando `tests/pytest.ini` como configuração."""
    root = resolve_project_root(args.name, args.projects_dir)
    tests_dir = root / "tests"
    if not tests_dir.is_dir():
        print(f"Projeto '{args.name}' não possui a pasta tests/", file=sys.stderr)
        return _EXIT_CONFIG
    if importlib.util.find_spec("pytest") is None:
        raise ConfigError('pytest não instalado. Instale com: pip install "rpa-3003[test]"')

    extras = list(args.extra_args)
    targets = [] if _selects_tests(root, extras) else [str(tests_dir)]
    command = [sys.executable, "-X", "utf8", "-m", "pytest", *targets, *extras]
    print(f"Executando testes do projeto '{args.name}' (env={args.env})", flush=True)
    completed = subprocess.run(  # noqa: S603 - interpretador atual executando o pytest
        command, cwd=root, env=_child_environment(RPA3003_ENV=args.env), check=False
    )
    return completed.returncode


def _cmd_list(args: argparse.Namespace) -> int:
    """`rpa3003 list`: tabela `NOME  STATUS` dos projetos (RF-046)."""
    projects_root = resolve_projects_dir(args.projects_dir)
    names = find_projects(projects_root)
    if not names:
        print(f"Nenhum projeto encontrado em {projects_root}")
        return _EXIT_OK
    rows: list[tuple[str, str]] = []
    for name in names:
        problems = validate_project_structure(projects_root / name)
        rows.append((name, f"inválido ({len(problems)} problemas)" if problems else "válido"))
    width = max(len("NOME"), *(len(name) for name, _ in rows))
    print(f"{'NOME':<{width}}  STATUS")
    for name, status in rows:
        print(f"{name:<{width}}  {status}")
    return _EXIT_OK


def _cmd_validate(args: argparse.Namespace) -> int:
    """`rpa3003 validate <nome>`: valida um ou os dois ambientes (RF-047)."""
    root = resolve_project_root(args.name, args.projects_dir)
    env = Environment(args.env) if args.env else None
    problems = validate_project_structure(root, env=env)
    if problems:
        _print_problems(args.name, problems)
        return _EXIT_CONFIG
    print(f"Projeto '{args.name}' válido.")
    return _EXIT_OK


def _cmd_templates(args: argparse.Namespace) -> int:
    """`rpa3003 templates`: uma linha `<nome> — <descrição> (v<versão>)` por template (RF-048)."""
    templates = list_templates()
    if not templates:
        print("Nenhum template disponível.")
    for info in templates:
        print(f"{info.name} — {info.description} (v{info.version})")
    return _EXIT_OK


def _read_password(from_stdin: bool) -> str:
    """Lê a senha da primeira linha de stdin ou por `getpass`, com confirmação."""
    if from_stdin:
        line = sys.stdin.readline() if sys.stdin is not None else ""
        password = line.rstrip("\r\n")
    else:
        password = getpass.getpass("Senha: ")
        if password and getpass.getpass("Confirme a senha: ") != password:
            raise CredentialError("As senhas não conferem")
    if not password:
        raise CredentialError("A senha não pode ser vazia")
    return password


def _cmd_cred_set(args: argparse.Namespace) -> int:
    """`rpa3003 cred set <target>`: grava a credencial; a senha nunca vem de argumento (RF-021)."""
    username = args.username.strip()
    if not username:
        raise CredentialError("O usuário não pode ser vazio")
    password = _read_password(args.password_stdin)
    register_secret(password)
    get_credential_provider(args.provider).set(args.target, username, password)
    print(f"Credencial '{args.target}' gravada para o usuário '{username}'")
    return _EXIT_OK


def _cmd_cred_check(args: argparse.Namespace) -> int:
    """`rpa3003 cred check <target>`: mostra apenas o usuário da credencial (RF-021)."""
    credential = get_credential_provider(args.provider).get(args.target)
    print(f"Credencial encontrada: usuário={credential.username}")
    return _EXIT_OK


def _cmd_cred_delete(args: argparse.Namespace) -> int:
    """`rpa3003 cred delete <target>`: remove a credencial, com confirmação s/N (RF-021)."""
    provider = get_credential_provider(args.provider)
    if not args.yes and not _confirm(f"Remover a credencial '{args.target}'? [s/N]: "):
        print("Operação cancelada.")
        return _EXIT_OK
    provider.delete(args.target)
    print(f"Credencial '{args.target}' removida")
    return _EXIT_OK


# --- ponto de entrada -------------------------------------------------------------------


def _split_extra_args(arguments: list[str]) -> tuple[list[str], list[str]]:
    """Divide no primeiro `--`: (argumentos do CLI, argumentos extras)."""
    if _EXTRA_SEPARATOR not in arguments:
        return arguments, []
    index = arguments.index(_EXTRA_SEPARATOR)
    return arguments[:index], arguments[index + 1 :]


def _exit_status(exc: SystemExit) -> int:
    """Código de saída de um `SystemExit` do argparse (ajuda, versão ou erro de uso)."""
    if exc.code is None:
        return _EXIT_OK
    return exc.code if isinstance(exc.code, int) else _EXIT_USAGE


def main(argv: Sequence[str] | None = None) -> int:
    """Ponto de entrada do console script `rpa3003`.

    Fluxo: parse dos argumentos → sem subcomando: imprime ajuda em stderr e retorna 2 →
    chama `args.handler(args)` → retorna o int do handler.
    `RPA3003Error` não tratada: imprime `Erro: <str(exc)>` em stderr e retorna `exc.exit_code`.
    `KeyboardInterrupt`: imprime `Operação cancelada pelo usuário.` e retorna 130.
    Outras exceções: `get_logger().exception(...)` e retorna 1.
    """
    LoggerFactory.instance().bootstrap()
    arguments = list(sys.argv[1:] if argv is None else argv)
    own, extras = _split_extra_args(arguments)
    parser = build_parser()
    try:
        args = parser.parse_args(own)
    except SystemExit as exc:
        return _exit_status(exc)

    handler: Handler | None = args.handler
    if handler is None:
        args.command_parser.print_help(sys.stderr)
        return _EXIT_USAGE
    if extras and not args.accepts_extra_args:
        args.command_parser.print_usage(sys.stderr)
        print(
            "Erro: argumentos após '--' são aceitos apenas pelos comandos run e test",
            file=sys.stderr,
        )
        return _EXIT_USAGE
    args.extra_args = extras

    try:
        return handler(args)
    except RPA3003Error as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        print("Operação cancelada pelo usuário.", file=sys.stderr)
        return _EXIT_INTERRUPTED
    except Exception as exc:
        get_logger().exception("Erro inesperado no comando {}: {}", args.command, exc)
        return 1
