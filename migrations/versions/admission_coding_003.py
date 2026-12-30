"""Admission: an examiner per question for marks by code.

Revision ID: admission_coding_003
Revises: admission_coding_002
Create Date: 2026-12-27
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = 'admission_coding_003'
down_revision = 'admission_coding_002'
branch_labels = None
depends_on = None


def upgrade():
    inspector = inspect(op.get_bind())
    if 'admission_question_examiner' in inspector.get_table_names():
        return
    op.create_table(
        'admission_question_examiner',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('cycle_id', sa.Integer(), sa.ForeignKey('admission_cycle.id'), nullable=False),
        sa.Column('question_id', sa.String(40), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('invited_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('status', sa.String(20), nullable=False, server_default='invited'),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.Column('responded_at', sa.DateTime(), nullable=True),
    )
    op.create_index('ix_admission_question_examiner_cycle_id', 'admission_question_examiner', ['cycle_id'])
    op.create_index('ix_admission_question_examiner_user_id', 'admission_question_examiner', ['user_id'])


def downgrade():
    inspector = inspect(op.get_bind())
    if 'admission_question_examiner' in inspector.get_table_names():
        op.drop_table('admission_question_examiner')
