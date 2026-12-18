"""Add Phase B BLCDP diagnostic assessment tables.

Revision ID: blcdp_phase_b_001
Revises: blcdp_phase_a_001
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa


revision = 'blcdp_phase_b_001'
down_revision = 'blcdp_phase_a_001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'blcdp_assessment',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('framework_version_id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=60), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('title_bn', sa.String(length=200), nullable=True),
        sa.Column('assessment_type', sa.String(length=30), nullable=False),
        sa.Column('instructions', sa.Text(), nullable=True),
        sa.Column('stage_id', sa.Integer(), nullable=True),
        sa.Column('version', sa.String(length=30), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['framework_version_id'], ['blcdp_framework_version.id']),
        sa.ForeignKeyConstraint(['stage_id'], ['blcdp_stage.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('window_id', 'framework_version_id', 'code', 'version', name='uq_blcdp_assessment'),
    )

    op.create_table(
        'blcdp_assessment_item',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('framework_version_id', sa.Integer(), nullable=False),
        sa.Column('assessment_id', sa.Integer(), nullable=False),
        sa.Column('subcompetency_id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=70), nullable=False),
        sa.Column('item_type', sa.String(length=30), nullable=False),
        sa.Column('prompt', sa.Text(), nullable=False),
        sa.Column('prompt_bn', sa.Text(), nullable=True),
        sa.Column('options_json', sa.Text(), nullable=True),
        sa.Column('correct_answer', sa.Text(), nullable=True),
        sa.Column('rubric_json', sa.Text(), nullable=True),
        sa.Column('max_score', sa.Integer(), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['assessment_id'], ['blcdp_assessment.id']),
        sa.ForeignKeyConstraint(['framework_version_id'], ['blcdp_framework_version.id']),
        sa.ForeignKeyConstraint(['subcompetency_id'], ['blcdp_subcompetency.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('assessment_id', 'code', name='uq_blcdp_assessment_item'),
    )

    op.create_table(
        'blcdp_assessment_attempt',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('assessment_id', sa.Integer(), nullable=False),
        sa.Column('student_user_id', sa.Integer(), nullable=False),
        sa.Column('stage_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('started_at', sa.DateTime(), nullable=False),
        sa.Column('submitted_at', sa.DateTime(), nullable=True),
        sa.Column('scored_at', sa.DateTime(), nullable=True),
        sa.Column('scoring_version', sa.String(length=30), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['assessment_id'], ['blcdp_assessment.id']),
        sa.ForeignKeyConstraint(['stage_id'], ['blcdp_stage.id']),
        sa.ForeignKeyConstraint(['student_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
    )

    op.create_table(
        'blcdp_assessment_response',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('attempt_id', sa.Integer(), nullable=False),
        sa.Column('item_id', sa.Integer(), nullable=False),
        sa.Column('response_text', sa.Text(), nullable=True),
        sa.Column('selected_option', sa.String(length=100), nullable=True),
        sa.Column('score', sa.Float(), nullable=True),
        sa.Column('max_score', sa.Integer(), nullable=True),
        sa.Column('score_status', sa.String(length=20), nullable=False),
        sa.Column('evidence_json', sa.Text(), nullable=True),
        sa.Column('submitted_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['attempt_id'], ['blcdp_assessment_attempt.id']),
        sa.ForeignKeyConstraint(['item_id'], ['blcdp_assessment_item.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('attempt_id', 'item_id', name='uq_blcdp_attempt_item'),
    )

    op.create_table(
        'blcdp_competency_evidence',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('attempt_id', sa.Integer(), nullable=False),
        sa.Column('response_id', sa.Integer(), nullable=False),
        sa.Column('subcompetency_id', sa.Integer(), nullable=False),
        sa.Column('indicator_id', sa.Integer(), nullable=True),
        sa.Column('score', sa.Float(), nullable=True),
        sa.Column('max_score', sa.Integer(), nullable=True),
        sa.Column('evidence_type', sa.String(length=30), nullable=False),
        sa.Column('evidence_summary', sa.Text(), nullable=True),
        sa.Column('measurement_status', sa.String(length=20), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['attempt_id'], ['blcdp_assessment_attempt.id']),
        sa.ForeignKeyConstraint(['indicator_id'], ['blcdp_indicator.id']),
        sa.ForeignKeyConstraint(['response_id'], ['blcdp_assessment_response.id']),
        sa.ForeignKeyConstraint(['subcompetency_id'], ['blcdp_subcompetency.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
    )

    op.create_table(
        'blcdp_competency_profile',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('student_user_id', sa.Integer(), nullable=False),
        sa.Column('attempt_id', sa.Integer(), nullable=False),
        sa.Column('framework_version_id', sa.Integer(), nullable=False),
        sa.Column('profile_json', sa.Text(), nullable=False),
        sa.Column('development_priorities_json', sa.Text(), nullable=True),
        sa.Column('measurement_notes', sa.Text(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['attempt_id'], ['blcdp_assessment_attempt.id']),
        sa.ForeignKeyConstraint(['framework_version_id'], ['blcdp_framework_version.id']),
        sa.ForeignKeyConstraint(['student_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('attempt_id', name='uq_blcdp_profile_attempt'),
    )


def downgrade():
    op.drop_table('blcdp_competency_profile')
    op.drop_table('blcdp_competency_evidence')
    op.drop_table('blcdp_assessment_response')
    op.drop_table('blcdp_assessment_attempt')
    op.drop_table('blcdp_assessment_item')
    op.drop_table('blcdp_assessment')
