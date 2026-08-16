from __future__ import annotations

import ast
from pathlib import Path

MIGRATION_VERSIONS = Path(__file__).parents[1] / "migrations" / "versions"


def test_migrations_do_not_batch_statements_for_asyncpg() -> None:
    for migration in MIGRATION_VERSIONS.glob("[0-9]*.py"):
        module = ast.parse(migration.read_text(encoding="utf-8"))
        for node in ast.walk(module):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "op"
                and node.func.attr == "execute"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                continue
            outside_dollar_quotes = "".join(node.args[0].value.split("$$")[::2])
            commands = [
                command.strip() for command in outside_dollar_quotes.split(";") if command.strip()
            ]
            assert len(commands) <= 1, (
                f"{migration.name}:{node.lineno} batches commands unsupported by asyncpg"
            )
