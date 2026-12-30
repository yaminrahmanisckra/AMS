"""Admission: merit lists can be shown in merit order or roll order.

Revision ID: admission_list_order_001
Revises: admission_coding_003
Create Date: 2026-12-28
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = 'admission_list_order_001'
down_revision = 'admission_coding_003'
branch_labels = None
depends_on = None


def upgrade():
    inspector = inspect(op.get_bind())
    columns = {c['name'] for c in inspector.get_columns('admission_waiting_list')}
    if 'display_order' not in columns:
        op.add_column('admission_waiting_list', sa.Column(
            'display_order', sa.String(10), nullable=False, server_default='merit'))


def downgrade():
    op.drop_column('admission_waiting_list', 'display_order')
