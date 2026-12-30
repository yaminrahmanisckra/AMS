"""Bulk result downloads: one combined PDF by default, separate files with format=zip."""
import io
import zipfile

import fitz
import pytest

from blueprints.result_management.models import RMark, RSession, RStudent, RSubject
from extensions import db
from tests.conftest import login_client


@pytest.fixture
def result_url(client, teacher_user, windows):
    from user_models import User

    window_id = windows['w1_id']
    db.session.get(User, teacher_user['user_id']).role = 'admin'
    session = RSession(name='2025-26', year='Fourth', term='Second', window_id=window_id)
    db.session.add(session)
    db.session.flush()
    # Added out of order on purpose; LAW 4299 has no marks.
    subjects = [RSubject(code=f'LAW 42{n}', name=f'Course {n}', credit=4, subject_type='Theory (UG)',
                         session_id=session.id) for n in ('03', '01', '99')]
    students = [RStudent(student_id=f'90010{i}', name=f'Student {i}', session_id=session.id) for i in (2, 1)]
    db.session.add_all(subjects + students)
    db.session.flush()
    db.session.add_all([
        RMark(student_id=st.id, subject_id=su.id, attendance=10, continuous_assessment=20, part_a=20, part_b=20)
        for st in students for su in subjects[:2]
    ])
    db.session.commit()
    login_client(client, teacher_user['username'], role='admin', window_id=window_id)
    return lambda kind: f'/result-management/download/all_{kind}_results/{session.id}'


def _pages(data):
    return [page.get_text() for page in fitz.open(stream=data, filetype='pdf')]


@pytest.mark.parametrize('kind, expected', [
    ('course', ['LAW 4201', 'LAW 4203']),
    ('student', ['900101', '900102']),
])
def test_bulk_download_is_one_pdf_in_order(client, result_url, kind, expected):
    response = client.get(result_url(kind))
    assert response.mimetype == 'application/pdf'
    pages = _pages(response.data)
    assert len(pages) == 2
    for page, own, other in zip(pages, expected, expected[::-1]):
        assert 'Tabulation Sheet' in page and own in page
        assert other not in page


def test_zip_is_still_available(client, result_url):
    response = client.get(result_url('course') + '?format=zip')
    assert response.mimetype == 'application/zip'
    archive = zipfile.ZipFile(io.BytesIO(response.data))
    assert archive.namelist() == ['Course_LAW 4201_Result.pdf', 'Course_LAW 4203_Result.pdf']
    assert all(archive.read(name).startswith(b'%PDF') for name in archive.namelist())


def test_course_without_results_is_reported(client, result_url):
    client.get(result_url('course'))
    with client.session_transaction() as sess:
        assert any('LAW 4299' in message for _category, message in sess['_flashes'])
