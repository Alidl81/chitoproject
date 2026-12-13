"""Verify the generated schema stays aligned with source models and SQLite DDL."""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from generate_schema import generate

target = Path(__file__).resolve().parents[1] / "migrations" / "0001_initial.sql"
actual = target.read_text(encoding="utf-8")
expected = generate()
if actual != expected:
    raise SystemExit("D1 migration drifted; regenerate it with scripts/generate_schema.py")

connection = sqlite3.connect(":memory:")
connection.executescript(actual)
tables = connection.execute(
    "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
).fetchone()[0]
indexes = connection.execute(
    "SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
).fetchone()[0]
connection.execute("PRAGMA foreign_keys = ON")
violations = connection.execute("PRAGMA foreign_key_check").fetchall()
if tables != 24 or violations:
    raise SystemExit(f"schema validation failed: tables={tables}, foreign_key_violations={len(violations)}")
print(f"Schema OK: {tables} tables, {indexes} indexes, 0 foreign-key violations")
