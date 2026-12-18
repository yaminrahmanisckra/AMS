"""Add Phase A BLCDP competency framework tables.

Revision ID: blcdp_phase_a_001
Revises: j0k1l2m3n4o5
Create Date: 2026-12-10
"""
from alembic import op
import sqlalchemy as sa


revision = 'blcdp_phase_a_001'
down_revision = 'j0k1l2m3n4o5'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'blcdp_framework_version',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('version', sa.String(length=30), nullable=False),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('effective_from', sa.DateTime(), nullable=True),
        sa.Column('published_at', sa.DateTime(), nullable=True),
        sa.Column('published_by_user_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['published_by_user_id'], ['users.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('window_id', 'version', name='uq_blcdp_framework_version'),
    )

    op.create_table(
        'blcdp_stage',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('framework_version_id', sa.Integer(), nullable=True),
        sa.Column('code', sa.String(length=30), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('name_bn', sa.String(length=100), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['framework_version_id'], ['blcdp_framework_version.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('window_id', 'framework_version_id', 'code', name='uq_blcdp_stage_code'),
    )

    op.create_table(
        'blcdp_domain',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('framework_version_id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=50), nullable=False),
        sa.Column('name', sa.String(length=150), nullable=False),
        sa.Column('name_bn', sa.String(length=150), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('is_mvp', sa.Boolean(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['framework_version_id'], ['blcdp_framework_version.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('window_id', 'framework_version_id', 'code', name='uq_blcdp_domain_code'),
    )

    op.create_table(
        'blcdp_subcompetency',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('framework_version_id', sa.Integer(), nullable=False),
        sa.Column('domain_id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=60), nullable=False),
        sa.Column('name', sa.String(length=180), nullable=False),
        sa.Column('name_bn', sa.String(length=180), nullable=True),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['domain_id'], ['blcdp_domain.id']),
        sa.ForeignKeyConstraint(['framework_version_id'], ['blcdp_framework_version.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('window_id', 'framework_version_id', 'code', name='uq_blcdp_subcompetency_code'),
    )

    op.create_table(
        'blcdp_indicator',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('framework_version_id', sa.Integer(), nullable=False),
        sa.Column('subcompetency_id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=70), nullable=False),
        sa.Column('observable_behavior', sa.Text(), nullable=False),
        sa.Column('observable_behavior_bn', sa.Text(), nullable=True),
        sa.Column('evidence_type', sa.String(length=100), nullable=True),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['framework_version_id'], ['blcdp_framework_version.id']),
        sa.ForeignKeyConstraint(['subcompetency_id'], ['blcdp_subcompetency.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('window_id', 'framework_version_id', 'code', name='uq_blcdp_indicator_code'),
    )

    op.create_table(
        'blcdp_stage_mapping',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('window_id', sa.Integer(), nullable=True),
        sa.Column('framework_version_id', sa.Integer(), nullable=False),
        sa.Column('stage_id', sa.Integer(), nullable=False),
        sa.Column('subcompetency_id', sa.Integer(), nullable=False),
        sa.Column('emphasis', sa.String(length=20), nullable=False),
        sa.Column('stage_descriptor', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['framework_version_id'], ['blcdp_framework_version.id']),
        sa.ForeignKeyConstraint(['stage_id'], ['blcdp_stage.id']),
        sa.ForeignKeyConstraint(['subcompetency_id'], ['blcdp_subcompetency.id']),
        sa.ForeignKeyConstraint(['window_id'], ['operational_window.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'window_id',
            'framework_version_id',
            'stage_id',
            'subcompetency_id',
            name='uq_blcdp_stage_subcompetency',
        ),
    )


def downgrade():
    op.drop_table('blcdp_stage_mapping')
    op.drop_table('blcdp_indicator')
    op.drop_table('blcdp_subcompetency')
    op.drop_table('blcdp_domain')
    op.drop_table('blcdp_stage')
    op.drop_table('blcdp_framework_version')
