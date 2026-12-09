"""External exam subjects are deleted by the owner and keep their chosen metadata."""
import json

from blueprints.class_management.models import ExamPaperEvaluation
from extensions import db
from tests.conftest import login_client


def test_external_subject_form_does_not_preset_year_or_term(client, teacher_user, windows):
    login_client(client, teacher_user['username'], window_id=windows['w1_id'])
    page = client.get('/exam-evaluation')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'id="entry_year"' in html
    assert 'id="entry_term"' in html
    assert 'name="year"' in html
    assert '<select class="form-select" id="entry_year"' not in html
    assert '<select class="form-select" id="entry_term"' not in html
    assert 'value="First" selected' not in html
    assert 'value="Second" selected' not in html
    assert 'name="university_name"' in html
    assert 'name="discipline_label"' in html
    assert 'value="Department"' in html
    assert 'name="school_label"' in html
    assert 'value="Faculty"' in html


def test_teacher_sets_external_subject_year_and_term(app, client, teacher_user, windows):
    login_client(client, teacher_user['username'], window_id=windows['w1_id'])
    response = client.post(
        '/exam-evaluation',
        data={
            'is_external_subject': '1',
            'course_name': 'Jurisprudence',
            'course_code': '0421 28 Law 1101',
            'academic_session': '2024-25',
            'year': 'Fourth',
            'term': 'First',
            'section': 'A',
            'university_name': 'Example University',
            'discipline': 'Law',
            'school': 'Law',
            'discipline_label': 'Department',
            'school_label': 'Faculty',
            'program_level': 'ug',
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'Jurisprudence' in html
    assert 'Fourth/First' in html
    with app.app_context():
        entry = ExamPaperEvaluation.query.filter_by(course_code='0421 28 Law 1101').one()
        assert entry.is_external_subject is True
        assert entry.year == 'Fourth'
        assert entry.term == 'First'
        assert entry.university_name == 'Example University'
        assert entry.discipline_label == 'Department'
        assert entry.school_label == 'Faculty'
        assert entry.owner_teacher_id == teacher_user['teacher_id']


def test_external_subject_pdf_uses_custom_university_and_field_labels(
    app, client, teacher_user, windows
):
    with app.app_context():
        entry = ExamPaperEvaluation(
            course_name='Jurisprudence',
            course_code='0421 28 Law 1101',
            academic_session='2024-25',
            year='Fourth',
            term='First',
            section='A',
            program_level='ug',
            is_external_subject=True,
            owner_teacher_id=teacher_user['teacher_id'],
            window_id=windows['w1_id'],
            university_name='Example University',
            discipline='Law Department',
            school='Faculty of Law',
            discipline_label='Institute',
            school_label='College',
        )
        db.session.add(entry)
        db.session.commit()
        entry_id = entry.id

    login_client(client, teacher_user['username'], window_id=windows['w1_id'])
    response = client.post(
        f'/exam-evaluation/{entry_id}/marks',
        data={
            'action_type': 'pdf',
            'marks_payload': json.dumps({'questions': [], 'rows': []}),
        },
    )
    assert response.status_code == 200
    assert response.mimetype == 'application/pdf'
    assert b'Example University' in response.data
    assert b'Institute' in response.data
    assert b'College' in response.data
    assert b'Law Department' in response.data
    assert b'Faculty of Law' in response.data


def test_owner_can_delete_external_subject(app, client, teacher_user, windows):
    with app.app_context():
        entry = ExamPaperEvaluation(
            course_name='Jurisprudence',
            course_code='0421 28 Law 1101',
            academic_session='2024-25',
            year='First',
            term='Second',
            section='Part A',
            program_level='ug',
            is_external_subject=True,
            owner_teacher_id=teacher_user['teacher_id'],
            window_id=windows['w1_id'],
        )
        db.session.add(entry)
        db.session.commit()
        entry_id = entry.id

    login_client(client, teacher_user['username'], window_id=windows['w1_id'])
    page = client.get('/exam-evaluation')
    html = page.get_data(as_text=True)
    assert f'/exam-evaluation/{entry_id}/delete' in html
    assert 'Delete' in html

    deleted = client.post(f'/exam-evaluation/{entry_id}/delete', follow_redirects=True)
    assert deleted.status_code == 200
    assert 'Jurisprudence' not in deleted.get_data(as_text=True).split('External Subject Evaluation', 1)[-1]
    with app.app_context():
        assert db.session.get(ExamPaperEvaluation, entry_id) is None
