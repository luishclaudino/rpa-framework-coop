"""Serialização e desserialização de JSON e acesso a dados aninhados (RF-036).

Grava em UTF-8 com `ensure_ascii=False` e serializa os tipos comuns em robôs (`datetime`,
`date`, `Decimal`, `Path`, `Enum`, `UUID`, `set`, dataclasses e modelos pydantic). Oferece
acesso por caminho pontuado (`"a.0.b"`), merge profundo e validação por modelo pydantic.

Pela ADR-01, entre os utilitários só depende de `filesystem_utils` (escrita atômica).
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from pathlib import Path, PurePath
from typing import Any, TypeVar
from uuid import UUID

from pydantic import BaseModel, ValidationError

from rpa_3003.core.config import StrPath
from rpa_3003.core.exceptions import FileOperationError, JsonError
from rpa_3003.core.logger import get_logger
from rpa_3003.utils import filesystem_utils

__all__ = [
    "deep_merge",
    "dumps",
    "get_by_path",
    "json_default",
    "loads",
    "read_json",
    "validate_json",
    "write_json",
]

M = TypeVar("M", bound=BaseModel)

log = get_logger()


def json_default(value: Any) -> Any:  # noqa: ANN401 - contrato de json.dumps(default=...)
    """Serializador para `json.dumps(default=...)`.

    `datetime`/`date`/`time` → `isoformat()`; `Decimal` → `str`; `Path` → `str(path)`;
    `Enum` → `value`; `UUID` → `str`; `set`/`frozenset` → lista ordenada; dataclass →
    `dataclasses.asdict`; `BaseModel` → `model_dump(mode='json')`.

    Args:
        value: objeto que o `json` não serializa nativamente.

    Returns:
        Representação serializável.

    Raises:
        TypeError: tipo não suportado (protocolo do `json`; `dumps` converte em JsonError).
    """
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, PurePath):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, set | frozenset):
        try:
            return sorted(value)
        except TypeError:
            return sorted(value, key=repr)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    raise TypeError(f"Objeto do tipo {type(value).__name__} não é serializável em JSON")


def dumps(data: Any, *, indent: int | None = 2, sort_keys: bool = False) -> str:  # noqa: ANN401
    """Serializa em texto JSON (`ensure_ascii=False`, `default=json_default`).

    Args:
        data: dados a serializar.
        indent: indentação; None gera uma única linha.
        sort_keys: ordena as chaves dos objetos.

    Returns:
        Texto JSON.

    Raises:
        JsonError: tipo não serializável ou referência circular.
    """
    try:
        return json.dumps(
            data, ensure_ascii=False, indent=indent, sort_keys=sort_keys, default=json_default
        )
    except (TypeError, ValueError) as exc:
        raise JsonError(f"Falha ao serializar JSON: {exc}") from exc


def loads(text: str | bytes) -> Any:  # noqa: ANN401 - JSON arbitrário
    """Desserializa texto JSON.

    Args:
        text: JSON em `str` ou `bytes` (UTF-8/16/32).

    Returns:
        Objeto Python correspondente.

    Raises:
        JsonError: JSON inválido, com `context={'linha', 'coluna'}`.
    """
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise JsonError(
            f"JSON inválido: {exc.msg}", context={"linha": exc.lineno, "coluna": exc.colno}
        ) from exc
    except UnicodeDecodeError as exc:
        raise JsonError(f"JSON com bytes inválidos: {exc.reason}") from exc


def read_json(path: StrPath, *, encoding: str = "utf-8-sig") -> Any:  # noqa: ANN401
    """Lê um arquivo JSON.

    Args:
        path: arquivo JSON.
        encoding: encoding do arquivo (`utf-8-sig` aceita arquivos com e sem BOM).

    Returns:
        Objeto Python correspondente.

    Raises:
        JsonError: arquivo inexistente, ilegível ou JSON inválido (com `arquivo`, `linha` e
            `coluna` no contexto).
    """
    source = Path(path)
    try:
        text = source.read_text(encoding=encoding)
    except FileNotFoundError as exc:
        raise JsonError(f"Arquivo não encontrado: '{source}'") from exc
    except LookupError as exc:
        raise JsonError(f"Encoding desconhecido: '{encoding}'") from exc
    except UnicodeDecodeError as exc:
        raise JsonError(
            f"Falha ao decodificar '{source}' como {encoding} (byte {exc.start})"
        ) from exc
    except OSError as exc:
        raise JsonError(f"Falha ao ler '{source}': {exc.strerror or exc}") from exc
    try:
        return loads(text)
    except JsonError as exc:
        raise JsonError(exc.message, context={"arquivo": str(path), **exc.context}) from exc


def write_json(
    path: StrPath,
    data: Any,  # noqa: ANN401 - dados arbitrários
    *,
    indent: int | None = 2,
    sort_keys: bool = False,
    atomic: bool = True,
) -> Path:
    """Grava um arquivo JSON em UTF-8 sem BOM, terminado com `\\n`.

    Args:
        path: arquivo de destino (o diretório-pai é criado se preciso).
        data: dados a serializar (ver `json_default`).
        indent: indentação; None gera uma única linha.
        sort_keys: ordena as chaves dos objetos.
        atomic: grava via arquivo temporário + `os.replace` (padrão).

    Returns:
        Caminho absoluto do arquivo gravado.

    Raises:
        JsonError: dados não serializáveis ou falha de escrita.
    """
    data_bytes = (dumps(data, indent=indent, sort_keys=sort_keys) + "\n").encode("utf-8")
    try:
        if atomic:
            target = filesystem_utils.atomic_write_bytes(path, data_bytes)
        else:
            target = filesystem_utils.ensure_dir(Path(path).parent) / Path(path).name
            target.write_bytes(data_bytes)
    except FileOperationError as exc:
        raise JsonError(exc.message, context=exc.context) from exc
    except OSError as exc:
        raise JsonError(f"Falha ao gravar '{path}': {exc.strerror or exc}") from exc
    log.debug("write_json: {}", target)
    return target


def get_by_path(
    data: Any,  # noqa: ANN401 - dados arbitrários
    path: str,
    default: Any = None,  # noqa: ANN401 - valor devolvido como está
    *,
    separator: str = ".",
) -> Any:  # noqa: ANN401 - valor encontrado é arbitrário
    """Acessa um valor aninhado por caminho pontuado (ex.: `"entrega.itens.0.sku"`).

    Segmentos numéricos indexam listas (inclusive negativos, como `-1`). Caminho vazio
    devolve `data`.

    Args:
        data: estrutura de dicionários e listas.
        path: caminho com segmentos separados por `separator`.
        default: valor devolvido quando uma chave ou índice não existe.
        separator: separador dos segmentos.

    Returns:
        Valor encontrado ou `default`.
    """
    if not path:
        return data
    current = data
    for segment in path.split(separator):
        if isinstance(current, Mapping):
            if segment not in current:
                return default
            current = current[segment]
        elif isinstance(current, Sequence) and not isinstance(current, str | bytes | bytearray):
            try:
                current = current[int(segment)]
            except (ValueError, IndexError):
                return default
        else:
            return default
    return current


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Mescla dois mapeamentos sem alterar nenhum deles.

    Dicionários presentes nos dois lados são mesclados recursivamente; nos demais casos, o
    valor de `override` vence.

    Args:
        base: valores de partida.
        override: valores que prevalecem.

    Returns:
        Novo dicionário mesclado.
    """
    merged: dict[str, Any] = dict(base)
    for key, value in override.items():
        current = merged.get(key)
        if isinstance(current, Mapping) and isinstance(value, Mapping):
            merged[key] = deep_merge(current, value)
        else:
            merged[key] = value
    return merged


def validate_json(data: Any, model: type[M]) -> M:  # noqa: ANN401, UP047 - contrato do PRD (TypeVar M)
    """Valida dados contra um modelo pydantic (`model.model_validate`).

    Args:
        data: dados já desserializados.
        model: classe do modelo pydantic.

    Returns:
        Instância validada do modelo.

    Raises:
        JsonError: dados incompatíveis, com cada erro como `'<campo>: <mensagem>'`.
    """
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(part) for part in error['loc']) or '<raiz>'}: {error['msg']}"
            for error in exc.errors()
        )
        raise JsonError(
            f"Dados JSON não correspondem ao modelo {model.__name__}: {details}",
            context={"erros": exc.error_count()},
        ) from exc
