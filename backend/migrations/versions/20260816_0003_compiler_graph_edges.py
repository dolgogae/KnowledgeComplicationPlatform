"""persist immutable compiler graph edges

Revision ID: 20260816_0003
Revises: 20260816_0002
Create Date: 2026-08-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260816_0003"
down_revision: str | None = "20260816_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        "uq_group_brain_versions_group_input_checksum",
        "group_brain_versions",
        type_="unique",
    )
    op.create_index(
        "uq_group_brain_versions_ready_input",
        "group_brain_versions",
        ["group_brain_id", "input_checksum"],
        unique=True,
        postgresql_where=sa.text("state IN ('READY', 'READY_DEGRADED')"),
    )
    op.create_table(
        "graph_edges",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("group_version_id", sa.Uuid(), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(80), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.CheckConstraint("weight >= 0", name="ck_graph_edges_graph_edge_nonnegative_weight"),
        sa.ForeignKeyConstraint(
            ["group_version_id"], ["group_brain_versions.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint(
            "group_version_id",
            "source_id",
            "target_id",
            "kind",
            name="uq_graph_edges_group_source_target_kind",
        ),
    )
    op.create_index("ix_graph_edges_source", "graph_edges", ["group_version_id", "source_id"])
    op.create_index("ix_graph_edges_target", "graph_edges", ["group_version_id", "target_id"])

    for table in (
        "documents",
        "chunks",
        "entities",
        "claims",
        "evidence",
        "conflict_sets",
        "conflict_claims",
        "graph_edges",
    ):
        op.execute(
            f"""
            CREATE TRIGGER {table}_immutable
              BEFORE UPDATE OR DELETE ON {table}
              FOR EACH ROW EXECUTE FUNCTION prevent_immutable_row_change();
            """
        )


def downgrade() -> None:
    for table in (
        "documents",
        "chunks",
        "entities",
        "claims",
        "evidence",
        "conflict_sets",
        "conflict_claims",
        "graph_edges",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {table}_immutable ON {table}")
    op.drop_index("ix_graph_edges_target", table_name="graph_edges")
    op.drop_index("ix_graph_edges_source", table_name="graph_edges")
    op.drop_table("graph_edges")
    op.drop_index("uq_group_brain_versions_ready_input", table_name="group_brain_versions")
    op.create_unique_constraint(
        "uq_group_brain_versions_group_input_checksum",
        "group_brain_versions",
        ["group_brain_id", "input_checksum"],
    )
