"""Add teacher-assigned BLCDP diagnostic tests.

Revision ID: blcdp_phase_i_001
Revises: blcdp_phase_h_001
Create Date: 2026-12-11
"""
from alembic import op
import sqlalchemy as sa


revision = 'blcdp_phase_i_001'
down_revision = 'blcdp_phase_h_001'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'blcdp_assessment',
        sa.Column('generated_for_user_id', sa.Integer(), nullable=True),
    )
    op.add_column('blcdp_assessment', sa.Column('ai_provider', sa.String(length=30), nullable=True))
    op.add_column('blcdp_assessment', sa.Column('ai_model_name', sa.String(length=100), nullable=True))
    op.create_foreign_key(
        'fk_blcdp_assessment_generated_for_user',
        'blcdp_assessment',
        'users',
        ['generated_for_user_id'],
        ['id'],
    )
    op.create_index(
        'ix_blcdp_assessment_generated_for_user_id',
        'blcdp_assessment',
        ['generated_for_user_id'],
    )
    op.add_column('blcdp_task', sa.Column('student_user_id', sa.Integer(), nullable=True))
    op.add_column('blcdp_task', sa.Column('ai_provider', sa.String(length=30), nullable=True))
    op.add_column('blcdp_task', sa.Column('ai_model_name', sa.String(length=100), nullable=True))
    op.create_foreign_key(
        'fk_blcdp_task_student_user',
        'blcdp_task',
        'users',
        ['student_user_id'],
        ['id'],
    )
    op.create_index(
        'ix_blcdp_task_student_user_id',
        'blcdp_task',
        ['student_user_id'],
    )

    op.create_table(
        'blcdp_diagnostic_assignment',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('assessment_id', sa.Integer(), nullable=False),
        sa.Column('student_user_id', sa.Integer(), nullable=False),
        sa.Column('assigned_by_user_id', sa.Integer(), nullable=True),
        sa.Column('attempt_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('generation_error', sa.Text(), nullable=True),
        sa.Column('due_at', sa.DateTime(), nullable=True),
        sa.Column('assigned_at', sa.DateTime(), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=True),
        sa.Column('completed_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['assessment_id'], ['blcdp_assessment.id']),
        sa.ForeignKeyConstraint(['assigned_by_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['attempt_id'], ['blcdp_assessment_attempt.id']),
        sa.ForeignKeyConstraint(['student_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('attempt_id', name='uq_blcdp_diagnostic_assignment_attempt'),
    )
    op.create_index(
        'ix_blcdp_diagnostic_assignment_window_id',
        'blcdp_diagnostic_assignment',
        ['window_id'],
    )
    op.create_index(
        'ix_blcdp_diagnostic_assignment_assessment_id',
        'blcdp_diagnostic_assignment',
        ['assessment_id'],
    )
    op.create_index(
        'ix_blcdp_diagnostic_assignment_student_user_id',
        'blcdp_diagnostic_assignment',
        ['student_user_id'],
    )
    op.create_index(
        'ix_blcdp_diagnostic_assignment_status',
        'blcdp_diagnostic_assignment',
        ['status'],
    )


def downgrade():
    op.drop_table('blcdp_diagnostic_assignment')
    op.drop_index('ix_blcdp_task_student_user_id', table_name='blcdp_task')
    op.drop_constraint('fk_blcdp_task_student_user', 'blcdp_task', type_='foreignkey')
    op.drop_column('blcdp_task', 'ai_model_name')
    op.drop_column('blcdp_task', 'ai_provider')
    op.drop_column('blcdp_task', 'student_user_id')
    op.drop_index('ix_blcdp_assessment_generated_for_user_id', table_name='blcdp_assessment')
    op.drop_constraint(
        'fk_blcdp_assessment_generated_for_user',
        'blcdp_assessment',
        type_='foreignkey',
    )
    op.drop_column('blcdp_assessment', 'ai_model_name')
    op.drop_column('blcdp_assessment', 'ai_provider')
    op.drop_column('blcdp_assessment', 'generated_for_user_id')
