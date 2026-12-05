# ${project_title}

Projeto RPA `${project_name}` criado com rpa_3003 ${framework_version} em ${created_at} por ${author}.

## Execução

- Desenvolvimento: `rpa3003 run ${project_name} --env dev`
- Produção: `rpa3003 run ${project_name} --env prd`
- Direta: `python main.py --env prd` (a partir desta pasta)

## Estrutura

- `main.py`: `orchestrate` chama os steps na ordem do processo e repassa os dados entre eles
- `workflows/dev` e `workflows/prd`: steps `prepara_ambiente`, `gera_relatorio` e `finaliza_processo`, e o tratador de erro `on_error` (chamado pelo framework quando um step falha)
- `global_vars.py`: configurações por ambiente e aliases de credenciais
- `data/input`, `data/output`, `data/temp`: dados de entrada, saída e temporários
- `logs/`: logs diários (`${project_name}_AAAA-MM-DD.log`, retenção de 180 dias)

## Steps

1. Crie `workflows/dev/<nome>.py` com `def run(context: ExecutionContext, ...) -> ...` (o contexto é sempre o primeiro parâmetro).
2. Chame-o em `orchestrate` (`main.py`): `resultado = steps.<nome>.run(context, ...)`.
3. Teste em dev (`rpa3003 run ${project_name} --env dev`) e promova com `rpa3003 deploy ${project_name}`.

O `main.py` vale para dev e prd: até o deploy, um step novo chamado nele faz `--env prd` encerrar com código 4, sem executar nenhum step.

## Testes

- Todos os testes (steps de dev): `rpa3003 test ${project_name}`
- Mesmos testes contra prd: `rpa3003 test ${project_name} --env prd`
- Um arquivo ou teste: `rpa3003 test ${project_name} -- tests/test_steps.py::test_full_workflow_succeeds`
- Sem o CLI (a partir desta pasta): `python -m pytest tests`

Crie novos testes em `tests/test_<assunto>.py`, use as fixtures de `tests/conftest.py` (`context`, `step`, `credentials`, `fixtures_dir`) e coloque arquivos de exemplo em `tests/fixtures/`. Testes que acessam sistemas reais devem ser marcados com `@pytest.mark.integration`.

## Credenciais

| Alias | Target DEV | Target PRD |
|---|---|---|
| SISTEMA_ALVO | rpa3003/${project_name}/dev/sistema_alvo | rpa3003/${project_name}/prd/sistema_alvo |

Cadastro (na conta que executa o robô): `rpa3003 cred set <target> --username <usuario>`

## Promoção dev → prd

1. Validar em `dev`: `rpa3003 test ${project_name}` e `rpa3003 run ${project_name} --env dev`.
2. Revisar o plano: `rpa3003 deploy ${project_name} --dry-run`.
3. Aplicar: `rpa3003 deploy ${project_name}` (confirmar com `s`).
4. Conferir `prd`: `rpa3003 test ${project_name} --env prd`.
5. Backups da versão anterior de `prd` ficam em `.deploy_backups/`.

Nunca edite `workflows/prd` diretamente: a próxima promoção sobrescreve os arquivos alterados.
