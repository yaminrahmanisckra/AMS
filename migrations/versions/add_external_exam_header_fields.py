"""Add university and configurable labels to external exam entries."""
from alembic import op
import sqlalchemy as sa


revision = 'external_exam_header_001'
down_revision = ('add_adm_notice_files', 'add_dash_card_order')
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    existing_columns = {
        column['name'] for column in inspector.get_columns('exam_paper_evaluation')
    }
    with op.batch_alter_table('exam_paper_evaluation', schema=None) as batch_op:
        if 'university_name' not in existing_columns:
            batch_op.add_column(sa.Column('university_name', sa.String(length=200), nullable=True))
        if 'discipline_label' not in existing_columns:
            batch_op.add_column(sa.Column('discipline_label', sa.String(length=100), nullable=True))
        if 'school_label' not in existing_columns:
            batch_op.add_column(sa.Column('school_label', sa.String(length=100), nullable=True))


def downgrade():
    with op.batch_alter_table('exam_paper_evaluation', schema=None) as batch_op:
        batch_op.drop_column('school_label')
        batch_op.drop_column('discipline_label')
        batch_op.drop_column('university_name')
