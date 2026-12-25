"""LCDP v2: AI tutor messages and auto-applied, flagged AI evaluations.

Revision ID: blcdp_phase_l_001
Revises: blcdp_phase_k_001
Create Date: 2026-12-18
"""
from alembic import op
import sqlalchemy as sa


revision = 'blcdp_phase_l_001'
down_revision = 'blcdp_phase_k_001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'blcdp_tutor_message',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('window_id', sa.Integer(), sa.ForeignKey('operational_window.id'), nullable=True),
        sa.Column('assignment_id', sa.Integer(), sa.ForeignKey('blcdp_task_assignment.id'), nullable=False),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('role', sa.String(10), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_index('ix_blcdp_tutor_message_window_id', 'blcdp_tutor_message', ['window_id'])
    op.create_index('ix_blcdp_tutor_message_assignment_id', 'blcdp_tutor_message', ['assignment_id'])
    with op.batch_alter_table('blcdp_evaluation') as batch:
        batch.add_column(sa.Column('auto_applied', sa.Boolean(), nullable=False, server_default=sa.text('0')))
        batch.add_column(sa.Column('flag_reason', sa.String(30), nullable=True))
        batch.create_index('ix_blcdp_evaluation_flag_reason', ['flag_reason'])


def downgrade():
    with op.batch_alter_table('blcdp_evaluation') as batch:
        batch.drop_index('ix_blcdp_evaluation_flag_reason')
        batch.drop_column('flag_reason')
        batch.drop_column('auto_applied')
    op.drop_index('ix_blcdp_tutor_message_assignment_id', table_name='blcdp_tutor_message')
    op.drop_index('ix_blcdp_tutor_message_window_id', table_name='blcdp_tutor_message')
    op.drop_table('blcdp_tutor_message')
