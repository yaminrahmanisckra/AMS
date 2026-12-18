"""Support live diagnostic monitoring and clipboard settings.

Revision ID: blcdp_phase_j_001
Revises: blcdp_phase_i_001
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa


revision = 'blcdp_phase_j_001'
down_revision = 'blcdp_phase_i_001'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'blcdp_diagnostic_assignment',
        sa.Column(
            'clipboard_allowed',
            sa.Boolean(),
            server_default=sa.text('1'),
            nullable=False,
        ),
    )


def downgrade():
    op.drop_column('blcdp_diagnostic_assignment', 'clipboard_allowed')
