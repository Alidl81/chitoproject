"""Generate the D1-compatible baseline schema from the source SQLAlchemy models."""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy.dialects import sqlite
from sqlalchemy.schema import CreateIndex, CreateTable

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

from app.models import Base  # noqa: E402


def generate() -> str:
    dialect = sqlite.dialect()
    statements = [
        "-- Generated from app.models.Base.metadata by scripts/generate_schema.py.",
        "-- Schema only: no source database rows or uploaded files are included.",
    ]
    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=dialect)).strip()
        statements.append("\n".join(line.rstrip() for line in ddl.splitlines()) + ";")
        for index in sorted(table.indexes, key=lambda value: value.name or ""):
            ddl = str(CreateIndex(index).compile(dialect=dialect)).strip()
            statements.append("\n".join(line.rstrip() for line in ddl.splitlines()) + ";")
    return "\n\n".join(statements) + "\n"


if __name__ == "__main__":
    target = Path(__file__).resolve().parents[1] / "migrations" / "0001_initial.sql"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(generate(), encoding="utf-8", newline="\n")
    print(f"Generated {len(Base.metadata.tables)} tables into {target.relative_to(REPO_ROOT)}")
