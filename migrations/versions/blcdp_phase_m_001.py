"""LCDP v3: Answer Guideline structure and Bloom level on tasks.

Revision ID: blcdp_phase_m_001
Revises: blcdp_phase_l_001
Create Date: 2026-12-18
"""
from alembic import op
import sqlalchemy as sa


revision = 'blcdp_phase_m_001'
down_revision = 'blcdp_phase_l_001'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('blcdp_task') as batch:
        batch.add_column(sa.Column('answer_structure', sa.String(30), nullable=True))
        batch.add_column(sa.Column('bloom_level', sa.String(20), nullable=True))


def downgrade():
    with op.batch_alter_table('blcdp_task') as batch:
        batch.drop_column('bloom_level')
        batch.drop_column('answer_structure')
