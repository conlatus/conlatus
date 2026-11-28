"""Add interview_telemetry table and performance indexes

The proctoring telemetry model was added to the ORM without a matching
migration, so any database created via `alembic upgrade head` (the documented
production path) was missing the `interview_telemetry` table entirely. This
revision closes that gap and adds covering indexes for the two hottest admin
queries (candidate pipeline ordering and per-session telemetry lookup).

Revision ID: f1a7c2d94b10
Revises: bac96f606f7d
Create Date: 2026-11-28 14:40:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f1a7c2d94b10"
down_revision: Union[str, None] = "bac96f606f7d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(inspector: sa.Inspector, name: str) -> bool:
    return name in inspector.get_table_names()


def _index_names(inspector: sa.Inspector, table: str) -> set:
    try:
        return {ix["name"] for ix in inspector.get_indexes(table)}
    except Exception:  # pragma: no cover - defensive across dialects
        return set()


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # 1. interview_telemetry (idempotent: some environments already have it via create_all)
    if not _has_table(inspector, "interview_telemetry"):
        op.create_table(
            "interview_telemetry",
            sa.Column("id", sa.UUID(), nullable=False),
            sa.Column("interview_id", sa.UUID(), nullable=False),
            sa.Column("event_type", sa.String(length=50), nullable=False),
            sa.Column("severity", sa.String(length=20), nullable=False),
            sa.Column("duration_seconds", sa.Float(), nullable=False),
            sa.Column("timestamp", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.Column("metadata_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
            sa.ForeignKeyConstraint(["interview_id"], ["interviews.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_interview_telemetry_id", "interview_telemetry", ["id"], unique=False)
        op.create_index("ix_interview_telemetry_interview_id", "interview_telemetry", ["interview_id"], unique=False)
        op.create_index("ix_interview_telemetry_event_type", "interview_telemetry", ["event_type"], unique=False)

    # 2. Composite index for the candidate pipeline (filter by status, order by recency)
    interview_indexes = _index_names(sa.inspect(bind), "interviews")
    if "ix_interviews_status_created_at" not in interview_indexes:
        try:
            op.create_index(
                "ix_interviews_status_created_at",
                "interviews",
                ["status", "created_at"],
                unique=False,
            )
        except Exception:  # pragma: no cover - index may already exist under a different name
            pass

    # 3. Telemetry scan index (session timeline queries)
    telemetry_indexes = _index_names(sa.inspect(bind), "interview_telemetry")
    if "ix_telemetry_interview_timestamp" not in telemetry_indexes:
        try:
            op.create_index(
                "ix_telemetry_interview_timestamp",
                "interview_telemetry",
                ["interview_id", "timestamp"],
                unique=False,
            )
        except Exception:  # pragma: no cover
            pass


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    for index_name, table in (
        ("ix_telemetry_interview_timestamp", "interview_telemetry"),
        ("ix_interviews_status_created_at", "interviews"),
    ):
        if index_name in _index_names(sa.inspect(bind), table):
            try:
                op.drop_index(index_name, table_name=table)
            except Exception:  # pragma: no cover
                pass

    if _has_table(sa.inspect(bind), "interview_telemetry"):
        op.drop_table("interview_telemetry")
