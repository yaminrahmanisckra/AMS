"""Tabulation PDFs fill one page with the largest font that fits."""
from collections import namedtuple
from io import BytesIO

import fitz
import pytest

from blueprints.result_management.models import RSession, RStudent, RSubject

Row = namedtuple('Row', 'student_id name total_marks grade_letter grade_point is_retake att ca a b')


def course_pdf(count, year='Fourth', subject_type='Theory (UG)'):
    from blueprints.result_management.routes import _build_course_result_pdf_bytes

    session = RSession(name='2024-25', year=year, term='Second')
    subject = RSubject(code='0421 28 Law 4203', credit=4, subject_type=subject_type,
                       name='Conveyancing, Drafting, Trial Advocacy & Professional Ethics')
    rows = [Row(f'LLM 9{i:05d}', 'N', 70, 'A-', 3.5, i == 0, 10, 20, 20, 20) for i in range(count)]
    return _build_course_result_pdf_bytes(subject, session, rows, {rows[0].student_id: 'Re-Retake'})


def student_pdf(count):
    from blueprints.result_management.routes import _build_student_result_pdf_bytes

    session = RSession(name='2024-25', year='Fourth', term='Second')
    student = RStudent(student_id='LLM 900001', name='A Student With Quite A Long Name')
    rows = [{
        'subject_code': f'0421 28 Law 42{i:02d}', 'registered_credits': 4.0, 'grade_letter': 'A-',
        'subject_name': 'Conveyancing, Drafting, Trial Advocacy and Professional Ethics' if i % 2 else 'Law of Taxation',
        'grade_point': 3.5, 'earned_credits': 4.0, 'earned_credit_points': 14.0, 'remarks': 'Re-Retake' if i == 0 else '',
    } for i in range(count)]
    return _build_student_result_pdf_bytes(student, session, rows, {
        'total_earned_credits': 4.0 * count, 'total_registered_credits': 4.0 * count,
        'total_earned_credit_points': 14.0 * count, 'tgpa': 3.5,
    })


def body_size(document, text):
    return next(
        span['size'] for block in document[0].get_text('dict')['blocks'] for line in block.get('lines', [])
        for span in line['spans'] if text in span['text']
    )


@pytest.mark.parametrize('count, smallest', [(5, 12), (25, 12), (39, 9.5), (45, 8.5), (55, 7)])
def test_course_sheet_is_one_page_with_larger_font(app, count, smallest):
    document = fitz.open(stream=course_pdf(count), filetype='pdf')
    assert document.page_count == 1
    assert body_size(document, 'LLM 900000') >= smallest
    text = ' '.join(document[0].get_text().split())
    assert 'Attendance (10)' in text and 'Re-Retake' in text     # no word is broken
    assert f'LLM 9{count - 1:05d}' in text and 'Signature of the Second Tabulator' in text


def test_very_large_course_repeats_header(app):
    document = fitz.open(stream=course_pdf(100), filetype='pdf')
    assert document.page_count > 1
    assert 'Attendance' in document[1].get_text()


@pytest.mark.parametrize('count, smallest', [(1, 13), (5, 12), (8, 10), (12, 7)])
def test_student_sheet_is_one_page_with_larger_font(app, count, smallest):
    document = fitz.open(stream=student_pdf(count), filetype='pdf')
    assert document.page_count == 1
    assert body_size(document, '4200') >= smallest
    assert 'Signature of the Second Tabulator' in ' '.join(document[0].get_text().split())


@pytest.mark.parametrize('build, count', [(course_pdf, 10), (course_pdf, 39), (course_pdf, 55), (student_pdf, 5), (student_pdf, 10)])
def test_there_is_room_to_sign(app, build, count):
    page = fitz.open(stream=build(count), filetype='pdf')[0]
    title_top = page.search_for('Signature of the First')[0].y0
    above = [block[3] for block in page.get_text('blocks') if block[3] < title_top]
    assert title_top - max(above) >= 0.75 * 72
