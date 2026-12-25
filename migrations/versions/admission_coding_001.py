"""Admission: QR-coded answer scripts (codes, marks by code, roll reveal).

Revision ID: admission_coding_001
Revises: add_mts_side_unlock
Create Date: 2026-12-24
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql


revision = 'admission_coding_001'
down_revision = 'add_mts_side_unlock'
branch_labels = None
depends_on = None


def _columns(inspector, table):
    return {c['name'] for c in inspector.get_columns(table)}


def upgrade():
    inspector = inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if 'admission_cycle' not in tables:
        return

    cycle_cols = _columns(inspector, 'admission_cycle')
    with op.batch_alter_table('admission_cycle') as batch:
        if 'coding_enabled' not in cycle_cols:
            batch.add_column(sa.Column('coding_enabled', sa.Boolean(), nullable=False, server_default=sa.false()))
        if 'rolls_revealed_at' not in cycle_cols:
            batch.add_column(sa.Column('rolls_revealed_at', sa.DateTime(), nullable=True))
        if 'rolls_revealed_by' not in cycle_cols:
            batch.add_column(sa.Column('rolls_revealed_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True))

    if 'coding_duty' not in _columns(inspector, 'admission_committee_member'):
        with op.batch_alter_table('admission_committee_member') as batch:
            batch.add_column(sa.Column('coding_duty', sa.String(20), nullable=True))

    if 'admission_script_code' not in tables:
        op.create_table(
            'admission_script_code',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('cycle_id', sa.Integer(), sa.ForeignKey('admission_cycle.id'), nullable=False),
            sa.Column('code', sa.String(16), nullable=False),
            sa.Column('candidate_id', sa.Integer(), sa.ForeignKey('admission_candidate.id'), nullable=True),
            sa.Column('linked_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('linked_at', sa.DateTime(), nullable=True),
            sa.Column('created_at', sa.DateTime(), nullable=True),
            sa.UniqueConstraint('cycle_id', 'candidate_id', name='uq_admission_script_code_candidate'),
        )
        op.create_index('ix_admission_script_code_code', 'admission_script_code', ['code'], unique=True)
        op.create_index('ix_admission_script_code_cycle_id', 'admission_script_code', ['cycle_id'])

    if 'admission_written_sheet' not in tables:
        op.create_table(
            'admission_written_sheet',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('cycle_id', sa.Integer(), sa.ForeignKey('admission_cycle.id'), nullable=False, unique=True),
            sa.Column('marks_data', sa.Text().with_variant(mysql.LONGTEXT(), 'mysql'), nullable=True),
            sa.Column('updated_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
            sa.Column('updated_at', sa.DateTime(), nullable=True),
        )


def downgrade():
    inspector = inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if 'admission_written_sheet' in tables:
        op.drop_table('admission_written_sheet')
    if 'admission_script_code' in tables:
        op.drop_table('admission_script_code')
    if 'admission_committee_member' in tables and 'coding_duty' in _columns(inspector, 'admission_committee_member'):
        with op.batch_alter_table('admission_committee_member') as batch:
            batch.drop_column('coding_duty')
    if 'admission_cycle' in tables:
        cols = _columns(inspector, 'admission_cycle')
        with op.batch_alter_table('admission_cycle') as batch:
            for name in ('rolls_revealed_by', 'rolls_revealed_at', 'coding_enabled'):
                if name in cols:
                    batch.drop_column(name)
