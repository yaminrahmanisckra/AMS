"""Add the LCDP learning cycle, diagnostic scoring jobs and plan-entry mastery.

Revision ID: blcdp_phase_k_001
Revises: blcdp_phase_j_001
Create Date: 2026-12-18
"""
from alembic import op
import sqlalchemy as sa


revision = 'blcdp_phase_k_001'
down_revision = 'blcdp_phase_j_001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'blcdp_learning_cycle',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('window_id', sa.Integer(), sa.ForeignKey('operational_window.id'), nullable=True),
        sa.Column('student_user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('stage_id', sa.Integer(), sa.ForeignKey('blcdp_stage.id'), nullable=True),
        sa.Column('round_number', sa.Integer(), nullable=False, server_default='1'),
        sa.Column(
            'diagnostic_assignment_id', sa.Integer(),
            sa.ForeignKey('blcdp_diagnostic_assignment.id'), nullable=False,
        ),
        sa.Column('attempt_id', sa.Integer(), sa.ForeignKey('blcdp_assessment_attempt.id'), nullable=True),
        sa.Column('plan_id', sa.Integer(), sa.ForeignKey('blcdp_development_plan.id'), nullable=True),
        sa.Column('previous_cycle_id', sa.Integer(), sa.ForeignKey('blcdp_learning_cycle.id'), nullable=True),
        sa.Column('status', sa.String(30), nullable=False, server_default='test_preparing'),
        sa.Column('closure_note', sa.Text(), nullable=True),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('completed_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('diagnostic_assignment_id', name='uq_blcdp_cycle_diagnostic_assignment'),
    )
    for column in ('window_id', 'student_user_id', 'stage_id', 'attempt_id', 'plan_id', 'status'):
        op.create_index(f'ix_blcdp_learning_cycle_{column}', 'blcdp_learning_cycle', [column])

    with op.batch_alter_table('blcdp_evaluation_job') as batch:
        batch.add_column(sa.Column(
            'job_type', sa.String(20), nullable=False, server_default='submission',
        ))
        batch.add_column(sa.Column('attempt_id', sa.Integer(), nullable=True))
        batch.alter_column('submission_version_id', existing_type=sa.Integer(), nullable=True)
        batch.create_foreign_key(
            'fk_blcdp_evaluation_job_attempt', 'blcdp_assessment_attempt', ['attempt_id'], ['id'],
        )
        batch.create_index('ix_blcdp_evaluation_job_job_type', ['job_type'])
        batch.create_index('ix_blcdp_evaluation_job_attempt_id', ['attempt_id'])

    op.add_column('blcdp_plan_entry', sa.Column('mastery_status', sa.String(20), nullable=True))


def downgrade():
    op.drop_column('blcdp_plan_entry', 'mastery_status')
    with op.batch_alter_table('blcdp_evaluation_job') as batch:
        batch.drop_index('ix_blcdp_evaluation_job_attempt_id')
        batch.drop_index('ix_blcdp_evaluation_job_job_type')
        batch.drop_constraint('fk_blcdp_evaluation_job_attempt', type_='foreignkey')
        batch.alter_column('submission_version_id', existing_type=sa.Integer(), nullable=False)
        batch.drop_column('attempt_id')
        batch.drop_column('job_type')
    for column in ('window_id', 'student_user_id', 'stage_id', 'attempt_id', 'plan_id', 'status'):
        op.drop_index(f'ix_blcdp_learning_cycle_{column}', table_name='blcdp_learning_cycle')
    op.drop_table('blcdp_learning_cycle')
