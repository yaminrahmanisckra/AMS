"""Add Phase E BLCDP AI evaluation tables.

Revision ID: blcdp_phase_e_001
Revises: blcdp_phase_d_001
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa


revision = 'blcdp_phase_e_001'
down_revision = 'blcdp_phase_d_001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'blcdp_rubric',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('framework_version_id', sa.Integer(), nullable=False),
        sa.Column('subcompetency_id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=70), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('version', sa.String(length=30), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['framework_version_id'], ['blcdp_framework_version.id']),
        sa.ForeignKeyConstraint(['subcompetency_id'], ['blcdp_subcompetency.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('window_id', 'framework_version_id', 'code', 'version', name='uq_blcdp_rubric'),
    )
    op.create_table(
        'blcdp_rubric_criterion',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('rubric_id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=50), nullable=False),
        sa.Column('title', sa.String(length=150), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('max_score', sa.Integer(), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['rubric_id'], ['blcdp_rubric.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('rubric_id', 'code', name='uq_blcdp_rubric_criterion'),
    )
    op.create_table(
        'blcdp_evaluation_job',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('submission_version_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('provider', sa.String(length=30), nullable=True),
        sa.Column('model_name', sa.String(length=100), nullable=True),
        sa.Column('prompt_version', sa.String(length=30), nullable=False),
        sa.Column('rubric_id', sa.Integer(), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['rubric_id'], ['blcdp_rubric.id']),
        sa.ForeignKeyConstraint(['submission_version_id'], ['blcdp_submission_version.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_table(
        'blcdp_evaluation',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('job_id', sa.Integer(), nullable=False),
        sa.Column('submission_version_id', sa.Integer(), nullable=False),
        sa.Column('rubric_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('score_json', sa.Text(), nullable=False),
        sa.Column('feedback_json', sa.Text(), nullable=False),
        sa.Column('confidence', sa.String(length=20), nullable=True),
        sa.Column('provider', sa.String(length=30), nullable=True),
        sa.Column('model_name', sa.String(length=100), nullable=True),
        sa.Column('prompt_version', sa.String(length=30), nullable=False),
        sa.Column('rubric_version', sa.String(length=30), nullable=False),
        sa.Column('reviewed_by_user_id', sa.Integer(), nullable=True),
        sa.Column('reviewed_at', sa.DateTime(), nullable=True),
        sa.Column('teacher_override_json', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['job_id'], ['blcdp_evaluation_job.id']),
        sa.ForeignKeyConstraint(['rubric_id'], ['blcdp_rubric.id']),
        sa.ForeignKeyConstraint(['submission_version_id'], ['blcdp_submission_version.id']),
        sa.ForeignKeyConstraint(['reviewed_by_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('job_id', name='uq_blcdp_evaluation_job'),
    )


def downgrade():
    op.drop_table('blcdp_evaluation')
    op.drop_table('blcdp_evaluation_job')
    op.drop_table('blcdp_rubric_criterion')
    op.drop_table('blcdp_rubric')
