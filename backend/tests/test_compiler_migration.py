from __future__ import annotations

import importlib.util
from pathlib import Path


def test_graph_migration_extends_oauth_state_revision() -> None:
    path = Path(__file__).parents[1] / "migrations/versions/20260816_0003_compiler_graph_edges.py"
    spec = importlib.util.spec_from_file_location("compiler_graph_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.revision == "20260816_0003"
    assert module.down_revision == "20260816_0002"
