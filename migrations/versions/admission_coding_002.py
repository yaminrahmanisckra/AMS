"""Admission: optional roll bubbles (OMR) on coded answer-script covers.

Revision ID: admission_coding_002
Revises: admission_coding_001
Create Date: 2026-12-24
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = 'admission_coding_002'
down_revision = 'admission_coding_001'
branch_labels = None
depends_on = None


def upgrade():
    inspector = inspect(op.get_bind())
    if 'admission_cycle' not in inspector.get_table_names():
        return
    cols = {c['name'] for c in inspector.get_columns('admission_cycle')}
    if 'coding_omr_enabled' not in cols:
        with op.batch_alter_table('admission_cycle') as batch:
            batch.add_column(sa.Column('coding_omr_enabled', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    inspector = inspect(op.get_bind())
    cols = {c['name'] for c in inspector.get_columns('admission_cycle')}
    if 'coding_omr_enabled' in cols:
        with op.batch_alter_table('admission_cycle') as batch:
            batch.drop_column('coding_omr_enabled')
