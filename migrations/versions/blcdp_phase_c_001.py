"""Add Phase C BLCDP task and development plan tables.

Revision ID: blcdp_phase_c_001
Revises: blcdp_phase_b_001
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa


revision = 'blcdp_phase_c_001'
down_revision = 'blcdp_phase_b_001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'blcdp_task',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('framework_version_id', sa.Integer(), nullable=False),
        sa.Column('subcompetency_id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=70), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('instructions', sa.Text(), nullable=False),
        sa.Column('learning_objective', sa.Text(), nullable=True),
        sa.Column('difficulty', sa.String(length=20), nullable=False),
        sa.Column('estimated_minutes', sa.Integer(), nullable=False),
        sa.Column('submission_type', sa.String(length=30), nullable=False),
        sa.Column('completion_rule', sa.Text(), nullable=True),
        sa.Column('progression_rule', sa.Text(), nullable=True),
        sa.Column('version', sa.String(length=30), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['framework_version_id'], ['blcdp_framework_version.id']),
        sa.ForeignKeyConstraint(['subcompetency_id'], ['blcdp_subcompetency.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('window_id', 'framework_version_id', 'code', 'version', name='uq_blcdp_task'),
    )
    op.create_table(
        'blcdp_task_prerequisite',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('task_id', sa.Integer(), nullable=False),
        sa.Column('prerequisite_subcompetency_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['prerequisite_subcompetency_id'], ['blcdp_subcompetency.id']),
        sa.ForeignKeyConstraint(['task_id'], ['blcdp_task.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('task_id', 'prerequisite_subcompetency_id', name='uq_blcdp_task_prerequisite'),
    )
    op.create_table(
        'blcdp_development_plan',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('student_user_id', sa.Integer(), nullable=False),
        sa.Column('source_attempt_id', sa.Integer(), nullable=True),
        sa.Column('framework_version_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('rationale_json', sa.Text(), nullable=True),
        sa.Column('created_by_user_id', sa.Integer(), nullable=True),
        sa.Column('approved_by_user_id', sa.Integer(), nullable=True),
        sa.Column('approved_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['approved_by_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['framework_version_id'], ['blcdp_framework_version.id']),
        sa.ForeignKeyConstraint(['source_attempt_id'], ['blcdp_assessment_attempt.id']),
        sa.ForeignKeyConstraint(['student_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'blcdp_plan_entry',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('plan_id', sa.Integer(), nullable=False),
        sa.Column('task_id', sa.Integer(), nullable=False),
        sa.Column('sequence', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('due_at', sa.DateTime(), nullable=True),
        sa.Column('teacher_override', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['plan_id'], ['blcdp_development_plan.id']),
        sa.ForeignKeyConstraint(['task_id'], ['blcdp_task.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('plan_id', 'task_id', name='uq_blcdp_plan_task'),
    )


def downgrade():
    op.drop_table('blcdp_plan_entry')
    op.drop_table('blcdp_development_plan')
    op.drop_table('blcdp_task_prerequisite')
    op.drop_table('blcdp_task')
