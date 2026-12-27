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
        elements = CourseTabulationPDF(BytesIO(), subject, session).generate_elements([])

    marks_table = [e for e in elements if isinstance(e, Table)][1]
    headers = [cell.text for cell in marks_table._cellvalues[0][1:5]]
    assert [h.split('<br/>')[-1] for h in headers] == expected
