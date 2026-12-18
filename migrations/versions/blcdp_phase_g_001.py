"""Add Phase G BLCDP controlled pilot tables.

Revision ID: blcdp_phase_g_001
Revises: blcdp_phase_e_001
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa


revision = 'blcdp_phase_g_001'
down_revision = 'blcdp_phase_e_001'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'blcdp_pilot',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('code', sa.String(length=50), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('stage_id', sa.Integer(), nullable=True),
        sa.Column('framework_version_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('starts_at', sa.DateTime(), nullable=True),
        sa.Column('ends_at', sa.DateTime(), nullable=True),
        sa.Column('target_participants', sa.Integer(), nullable=False),
        sa.Column('protocol_version', sa.String(length=30), nullable=False),
        sa.Column('readiness_json', sa.Text(), nullable=True),
        sa.Column('created_by_user_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['framework_version_id'], ['blcdp_framework_version.id']),
        sa.ForeignKeyConstraint(['stage_id'], ['blcdp_stage.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('window_id', 'code', name='uq_blcdp_pilot_code'),
    )
    op.create_table(
        'blcdp_pilot_participant',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('pilot_id', sa.Integer(), nullable=False),
        sa.Column('student_user_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('consent_status', sa.String(length=20), nullable=False),
        sa.Column('consented_at', sa.DateTime(), nullable=True),
        sa.Column('withdrawn_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['pilot_id'], ['blcdp_pilot.id']),
        sa.ForeignKeyConstraint(['student_user_id'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('pilot_id', 'student_user_id', name='uq_blcdp_pilot_student'),
    )


def downgrade():
    op.drop_table('blcdp_pilot_participant')
    op.drop_table('blcdp_pilot')
