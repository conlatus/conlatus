"""Add access_code to interviews and create interview_telemetry table

Revision ID: c7d1e89f412a
Revises: 'bac96f606f7d'
Create Date: 2026-11-02 01:30:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7d1e89f412a'
down_revision: Union[str, None] = 'bac96f606f7d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Add access code columns to interviews
    with op.batch_alter_table('interviews', schema=None) as batch_op:
        batch_op.add_column(sa.Column('access_code', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('access_code_expires_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('access_code_used', sa.Boolean(), server_default=sa.false(), nullable=False))
        batch_op.add_column(sa.Column('access_code_used_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index(batch_op.f('ix_interviews_access_code'), ['access_code'], unique=True)

    # 2. Create interview_telemetry table
    op.create_table(
        'interview_telemetry',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('interview_id', sa.UUID(), nullable=False),
        sa.Column('event_type', sa.String(length=50), nullable=False),
        sa.Column('severity', sa.String(length=20), nullable=False),
        sa.Column('duration_seconds', sa.Float(), nullable=False),
        sa.Column('timestamp', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('metadata_json', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(['interview_id'], ['interviews.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id')
    )
    op.create_index(op.f('ix_interview_telemetry_interview_id'), 'interview_telemetry', ['interview_id'], unique=False)
    op.create_index(op.f('ix_interview_telemetry_event_type'), 'interview_telemetry', ['event_type'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_interview_telemetry_event_type'), table_name='interview_telemetry')
    op.drop_index(op.f('ix_interview_telemetry_interview_id'), table_name='interview_telemetry')
    op.drop_table('interview_telemetry')

    with op.batch_alter_table('interviews', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_interviews_access_code'))
        batch_op.drop_column('access_code_used_at')
        batch_op.drop_column('access_code_used')
        batch_op.drop_column('access_code_expires_at')
        batch_op.drop_column('access_code')

