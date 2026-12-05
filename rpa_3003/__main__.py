"""Permite executar o CLI com `python -m rpa_3003 <comando>`."""

from __future__ import annotations

from rpa_3003.cli import main

__all__: list[str] = []

if __name__ == "__main__":
    raise SystemExit(main())
