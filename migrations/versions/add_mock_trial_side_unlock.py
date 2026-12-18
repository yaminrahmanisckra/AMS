"""Mock trial: unlock score per viewing side, and which side produces an exhibit.

Each witness and exhibit gets the quiz score the prosecution team needs to see it
and the score the defence team needs. NULL keeps the old single unlock_min_score.

Revision ID: add_mts_side_unlock
Revises: external_exam_header_001
Create Date: 2026-12-16
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = 'add_mts_side_unlock'
down_revision = 'external_exam_header_001'
branch_labels = None
depends_on = None


SIDE_SCORE_COLUMNS = ('prosecution_unlock_score', 'defence_unlock_score')


def _columns(conn, table):
    if table not in set(inspect(conn).get_table_names()):
        return set()
    return {col['name'] for col in inspect(conn).get_columns(table)}


def upgrade():
    conn = op.get_bind()
    for table in ('mock_trial_witness', 'mock_trial_exhibit'):
        cols = _columns(conn, table)
        if not cols:
            continue
        for name in SIDE_SCORE_COLUMNS:
            if name not in cols:
                op.add_column(table, sa.Column(name, sa.Integer(), nullable=True))
    exhibit_cols = _columns(conn, 'mock_trial_exhibit')
    if exhibit_cols and 'produced_by' not in exhibit_cols:
        op.add_column(
            'mock_trial_exhibit',
            sa.Column('produced_by', sa.String(20), nullable=False, server_default='prosecution'),
        )


def downgrade():
    conn = op.get_bind()
    if 'produced_by' in _columns(conn, 'mock_trial_exhibit'):
        op.drop_column('mock_trial_exhibit', 'produced_by')
    for table in ('mock_trial_witness', 'mock_trial_exhibit'):
        cols = _columns(conn, table)
        for name in SIDE_SCORE_COLUMNS:
            if name in cols:
                op.drop_column(table, name)
