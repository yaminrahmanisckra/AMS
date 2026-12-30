"""Course-wise tabulation PDF shows the UG or PG Theory mark distribution."""
from io import BytesIO

import pytest
from reportlab.platypus import Table

from blueprints.result_management.models import RSession, RSubject


@pytest.mark.parametrize('subject_type, year, expected', [
    ('Theory (UG)', 'Fourth', ['(10)', '(30)', '(30)', '(30)']),
    ('Theory (PG)', 'LLM', ['(10)', '(40)', '(25)', '(25)']),
    ('Theory', 'Fourth', ['(10)', '(30)', '(30)', '(30)']),
    ('Theory', 'LLM First', ['(10)', '(40)', '(25)', '(25)']),
])
def test_theory_pdf_headers_follow_category(app, subject_type, year, expected):
    from blueprints.result_management.routes import CourseTabulationPDF

    with app.test_request_context():
        session = RSession(name='2024-25', year=year, term='Second')
        subject = RSubject(code='LAW 4203', name='Conveyancing', credit=4, subject_type=subject_type)
        elements = CourseTabulationPDF(BytesIO(), subject, session)._elements_for_size([], 10, 1.7)

    marks_table = [e for e in elements if isinstance(e, Table)][1]
    headers = [cell.text for cell in marks_table._cellvalues[0][1:5]]
    assert [h.split('<br/>')[-1] for h in headers] == expected


@pytest.mark.parametrize('subject_type, dissertation_type, expected', [
    ('Dissertation', 'Type1', ['Supervisor (30)', 'Presentation (70)']),
    ('Dissertation', 'Type2', ['Supervisor (20)', 'Report (50)', 'Defense (30)']),
    ('Sessional', None, ['Attendance (10)', 'Report (60)', 'Viva (30)']),
    ('Thesis I (UG)', None, ['Contact (10)', 'Evaluation (60)', 'Presentation (30)']),
    ('Viva', None, ['Viva (100)']),
])
def test_other_course_headers_match_marks_and_rules(app, subject_type, dissertation_type, expected):
    from blueprints.result_management.routes import (
        CourseTabulationPDF, _course_mark_columns, _course_result_extra_columns,
    )

    with app.test_request_context():
        session = RSession(name='2025-26', year='LLM', term='Second')
        subject = RSubject(code='LAW 5202', name='Dissertation', credit=4,
                           subject_type=subject_type, dissertation_type=dissertation_type)
        elements = CourseTabulationPDF(BytesIO(), subject, session)._elements_for_size([], 10, 1.7)
        assert len(_course_mark_columns(subject, session)) == len(_course_result_extra_columns(subject))

    row = [e for e in elements if isinstance(e, Table)][1]._cellvalues[0]
    assert [cell.text.replace('<br/>', ' ') for cell in row[1:-4]] == expected
