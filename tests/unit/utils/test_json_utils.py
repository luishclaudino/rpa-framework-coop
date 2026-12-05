"""Testes de `utils/json_utils.py` (RF-036)."""

from __future__ import annotations

import codecs
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from pydantic import BaseModel

from rpa_3003.core.exceptions import FileOperationError, JsonError
from rpa_3003.utils import filesystem_utils, json_utils


class Status(Enum):
    ATIVO = "ativo"


@dataclass
class Item:
    sku: str
    preco: Decimal


class Pedido(BaseModel):
    numero: int
    cliente: str


def test_dumps_date_and_decimal() -> None:
    text = json_utils.dumps({"d": date(2026, 11, 24), "v": Decimal("1.10")})
    assert text == '{\n  "d": "2026-11-24",\n  "v": "1.10"\n}'
    assert json.loads(text) == {"d": "2026-11-24", "v": "1.10"}


def test_dumps_supported_types() -> None:
    data = {
        "dt": datetime(2026, 11, 24, 8, 30, tzinfo=UTC),
        "t": time(8, 30),
        "p": Path("data") / "a.csv",
        "e": Status.ATIVO,
        "u": UUID("12345678-1234-5678-1234-567812345678"),
        "s": {3, 1, 2},
        "f": frozenset({"b", "a"}),
        "mix": {1, "a"},
        "dc": Item("x1", Decimal("9.90")),
        "m": Pedido(numero=1, cliente="Ana"),
        "texto": "ação",
    }
    decoded = json.loads(json_utils.dumps(data, indent=None, sort_keys=True))
    assert decoded == {
        "dc": {"preco": "9.90", "sku": "x1"},
        "dt": "2026-11-24T08:30:00+00:00",
        "e": "ativo",
        "f": ["a", "b"],
        "m": {"cliente": "Ana", "numero": 1},
        "mix": sorted([1, "a"], key=repr),
        "p": str(Path("data") / "a.csv"),
        "s": [1, 2, 3],
        "t": "08:30:00",
        "texto": "ação",
        "u": "12345678-1234-5678-1234-567812345678",
    }
    assert "ação" in json_utils.dumps({"texto": "ação"})  # ensure_ascii=False


def test_json_default_unsupported_type() -> None:
    with pytest.raises(TypeError, match="não é serializável"):
        json_utils.json_default(object())
    with pytest.raises(TypeError):
        json_utils.json_default(Item)  # a classe, não uma instância
    with pytest.raises(JsonError, match="Falha ao serializar") as info:
        json_utils.dumps({"x": object()})
    assert isinstance(info.value.__cause__, TypeError)


def test_dumps_circular_reference() -> None:
    data: dict[str, Any] = {}
    data["eu"] = data
    with pytest.raises(JsonError, match="Falha ao serializar"):
        json_utils.dumps(data)


def test_loads_valid_and_invalid() -> None:
    assert json_utils.loads('{"a": [1, 2]}') == {"a": [1, 2]}
    assert json_utils.loads('{"a": "ç"}'.encode()) == {"a": "ç"}
    with pytest.raises(JsonError, match="JSON inválido") as info:
        json_utils.loads('{\n  "a": 1,\n  "b": }')
    assert info.value.context == {"linha": 3, "coluna": 8}
    with pytest.raises(JsonError, match="bytes inválidos"):
        json_utils.loads(b'"\xe7"')


def test_read_json_invalid_reports_line_and_column(tmp_path: Path) -> None:
    file = tmp_path / "pedido.json"
    file.write_text('{\n  "numero": 1,\n  "cliente": \n}', encoding="utf-8")
    with pytest.raises(JsonError) as info:
        json_utils.read_json(file)
    assert info.value.context["linha"] == 4
    assert info.value.context["coluna"] == 1
    assert info.value.context["arquivo"] == str(file)
    assert "linha=4" in str(info.value) and "coluna=1" in str(info.value)


def test_read_json_with_bom_and_missing_file(tmp_path: Path) -> None:
    file = tmp_path / "bom.json"
    file.write_bytes(codecs.BOM_UTF8 + '{"a": "ação"}'.encode())
    assert json_utils.read_json(file) == {"a": "ação"}
    with pytest.raises(JsonError, match="Arquivo não encontrado") as info:
        json_utils.read_json(tmp_path / "nao.json")
    assert isinstance(info.value.__cause__, FileNotFoundError)


def test_read_json_encoding_and_read_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = tmp_path / "legado.json"
    legacy.write_bytes('{"a": "ação"}'.encode("cp1252"))
    with pytest.raises(JsonError, match="Falha ao decodificar"):
        json_utils.read_json(legacy)
    assert json_utils.read_json(legacy, encoding="cp1252") == {"a": "ação"}
    with pytest.raises(JsonError, match="Encoding desconhecido"):
        json_utils.read_json(legacy, encoding="nao-existe")

    def denied(self: Path, *args: object, **kwargs: object) -> str:
        raise PermissionError(13, "Acesso negado")

    monkeypatch.setattr(Path, "read_text", denied)
    with pytest.raises(JsonError, match=r"Falha ao ler .*Acesso negado"):
        json_utils.read_json(legacy)


def test_write_json_round_trip(tmp_path: Path) -> None:
    data = {"gerado_em": datetime(2026, 11, 24, 10, 0), "itens": [{"id": 1}], "nome": "ação"}
    target = json_utils.write_json(tmp_path / "out" / "relatorio.json", data)
    raw = target.read_bytes()
    assert target.is_absolute()
    assert not raw.startswith(codecs.BOM_UTF8)
    assert raw.endswith(b"}\n")
    assert json_utils.read_json(target) == {
        "gerado_em": "2026-11-24T10:00:00",
        "itens": [{"id": 1}],
        "nome": "ação",
    }
    json_utils.write_json(target, [1], indent=None, atomic=False)
    assert target.read_bytes() == b"[1]\n"


def test_write_json_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(JsonError, match="Falha ao serializar"):
        json_utils.write_json(tmp_path / "a.json", {"x": object()})

    blocker = tmp_path / "arquivo"
    blocker.write_text("x", encoding="utf-8")
    with pytest.raises(JsonError, match="não é um diretório") as info:
        json_utils.write_json(blocker / "a.json", {}, atomic=False)
    assert isinstance(info.value.__cause__, FileOperationError)

    def denied(self: Path, data: bytes) -> int:
        raise PermissionError(13, "Acesso negado")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", denied)
        with pytest.raises(JsonError, match=r"Falha ao gravar .*Acesso negado"):
            json_utils.write_json(tmp_path / "a.json", {}, atomic=False)

    def boom(*args: object, **kwargs: object) -> Path:
        raise FileOperationError("Falha ao gravar 'a.json'")

    monkeypatch.setattr(filesystem_utils, "atomic_write_bytes", boom)
    with pytest.raises(JsonError, match="Falha ao gravar"):
        json_utils.write_json(tmp_path / "a.json", {})


def test_get_by_path() -> None:
    data = {"a": [{"b": 1}], "entrega": {"endereco": {"cidade": "Recife"}}, "s": "texto"}
    assert json_utils.get_by_path({"a": [{"b": 1}]}, "a.0.b") == 1
    assert json_utils.get_by_path(data, "entrega.endereco.cidade") == "Recife"
    assert json_utils.get_by_path(data, "a.-1.b") == 1
    assert json_utils.get_by_path(data, "") is data
    assert json_utils.get_by_path(data, "entrega/endereco", separator="/") == {"cidade": "Recife"}


@pytest.mark.parametrize("path", ["x", "a.1.b", "a.zero", "a.0.b.c", "s.0", "entrega.cep"])
def test_get_by_path_missing_returns_default(path: str) -> None:
    data = {"a": [{"b": 1}], "entrega": {"endereco": {}}, "s": "texto"}
    assert json_utils.get_by_path(data, path) is None
    assert json_utils.get_by_path(data, path, default="padrao") == "padrao"


def test_deep_merge() -> None:
    base = {"a": 1, "b": {"c": 2, "d": {"e": 3}}, "lista": [1]}
    override = {"b": {"d": {"f": 4}, "c": 20}, "lista": [2], "novo": True}
    merged = json_utils.deep_merge(base, override)
    assert merged == {"a": 1, "b": {"c": 20, "d": {"e": 3, "f": 4}}, "lista": [2], "novo": True}
    assert base == {"a": 1, "b": {"c": 2, "d": {"e": 3}}, "lista": [1]}  # base intacta
    assert json_utils.deep_merge({"a": {"x": 1}}, {"a": 5}) == {"a": 5}


def test_validate_json() -> None:
    pedido = json_utils.validate_json({"numero": "7", "cliente": "Ana"}, Pedido)
    assert pedido == Pedido(numero=7, cliente="Ana")
    with pytest.raises(JsonError, match="modelo Pedido") as info:
        json_utils.validate_json({"numero": "x"}, Pedido)
    message = str(info.value)
    assert "numero:" in message and "cliente:" in message
    assert info.value.context == {"erros": 2}
    with pytest.raises(JsonError, match="<raiz>"):
        json_utils.validate_json([1], Pedido)
