"""Result sessions and their courses appear for active semesters, without duplicates."""
import pytest

from blueprints.course_management.models import ActiveSemesterConfig, Course, StudentCourseRegistration
from blueprints.result_management.models import RMark, RSession, RStudent, RSubject
from blueprints.student_management.models import Student
from extensions import db
from tests.conftest import login_client


@pytest.fixture
def admin(client, teacher_user, windows):
    from user_models import User

    db.session.get(User, teacher_user['user_id']).role = 'admin'
    w1, w2 = windows['w1_id'], windows['w2_id']
    db.session.add_all([
        ActiveSemesterConfig(window_id=w1, academic_session='2025-26', year='Fourth', term='First', is_active=True),
        # The same semester for another batch must not give a second session.
        ActiveSemesterConfig(window_id=w1, academic_session='2025-26', year='Fourth', term='First', batch='22', is_active=True),
        ActiveSemesterConfig(window_id=w1, academic_session='2025-26', year='LLM', term='First', is_active=True),
        ActiveSemesterConfig(window_id=w1, academic_session='2025-26', year='Third', term='First', is_active=False),
        ActiveSemesterConfig(window_id=w2, academic_session='2025-26', year='Second', term='First', is_active=True),
    ])
    student = Student(student_id='900001', name='Student')
    db.session.add(student)
    db.session.flush()
    for code, kind in (('LAW 4101', 'Theory'), ('LAW 4102', 'Sessional'), ('LAW 4104', 'Viva')):
        db.session.add(Course(course_code=code, course_name=code, credit=2, course_type=kind, category='ug',
                              year='Fourth', term='First'))
        db.session.add(StudentCourseRegistration(
            student_id=student.id, course_code=code, course_name=code, credit=2, course_type=kind,
            academic_session='2025-26', year='Fourth', term='First', status='finalized', window_id=w1))
    pg = Student(student_id='LLM 900009', name='PG Student')
    db.session.add(pg)
    db.session.flush()
    db.session.add(StudentCourseRegistration(
        student_id=pg.id, course_code='LAW 5101', course_name='LAW 5101', credit=3, course_type='Theory',
        academic_session='2025-26', year='LLM', term='First', status='finalized', window_id=w1))
    db.session.commit()
    login_client(client, teacher_user['username'], role='admin', window_id=w1)
    return w1


def _sessions():
    db.session.expire_all()
    return sorted((s.year, s.term, s.window_id) for s in RSession.query.all())


def test_sessions_and_courses_are_created_once(client, admin):
    for _ in range(2):
        assert client.get('/result-management/').status_code == 200
    assert _sessions() == [('Fourth', 'First', admin), ('LLM', 'First', admin)]
    subjects = {s.code: s.subject_type for s in RSubject.query.all()}
    assert subjects.pop('LAW 5101')
    assert subjects == {'LAW 4101': 'Theory (UG)', 'LAW 4102': 'Sessional', 'LAW 4104': 'Viva'}


def test_sessional_marks_entry_opens_without_scrutiny(client, admin):
    client.get('/result-management/')
    subject = RSubject.query.filter_by(code='LAW 4102').one()
    page = client.get(f'/result-management/add_marks/{subject.session_id}?subject_id={subject.id}')
    assert '900001' in page.get_data(as_text=True)


def test_existing_and_archived_sessions_are_not_repeated(client, admin):
    db.session.add_all([
        RSession(name='2025-26', year='Fifth', term='First', window_id=admin),          # same as LLM
        RSession(name='2025-26', year='Fourth', term='First', window_id=admin, is_archived=True),
    ])
    db.session.commit()
    client.get('/result-management/')
    assert _sessions() == [('Fifth', 'First', admin), ('Fourth', 'First', admin)]
    assert {s.code for s in RSubject.query.all()} == {'LAW 5101'}      # nothing is added to an archived session


def test_add_session_refuses_a_duplicate(client, admin):
    form = {'name': '2025-26', 'year': 'Fourth', 'term': 'First'}
    for _ in range(2):
        client.post('/result-management/add_session', data=form)
    assert _sessions() == [('Fourth', 'First', admin)]
    with client.session_transaction() as sess:
        assert any('already exists' in message for _category, message in sess['_flashes'])


def test_only_active_semesters_of_the_window_are_listed(client, admin, windows):
    db.session.add_all([
        RSession(name='2024-25', year='Third', term='First', window_id=admin),                   # not active
        RSession(name='2025-26', year='Second', term='First', window_id=windows['w2_id']),       # other window
    ])
    db.session.commit()

    page = client.get('/result-management/').get_data(as_text=True)
    assert 'Year: Fourth' in page and 'Year: LLM' in page
    assert 'Year: Third' not in page and 'Year: Second' not in page

    # Older results stay reachable.
    archive = client.get('/result-management/archived').get_data(as_text=True)
    assert 'Year: Third' in archive and 'Not a running semester' in archive
    assert 'Year: Fourth' not in archive and 'Year: Second' not in archive

    # Deactivating a semester removes it from the list without deleting anything.
    ActiveSemesterConfig.query.filter_by(year='LLM').update({'is_active': False})
    db.session.commit()
    assert 'Year: LLM' not in client.get('/result-management/').get_data(as_text=True)
    assert RSession.query.filter_by(year='LLM').count() == 1


@pytest.mark.parametrize('running_year', ['Fourth', 'Third'])
def test_retake_only_semester_gets_no_card(client, admin, running_year):
    """Third/First is active only for a retake, registered in either of the two ways."""
    ActiveSemesterConfig.query.filter_by(year='Third').update({'is_active': True})
    student = Student.query.filter_by(student_id='900001').one()
    db.session.add(StudentCourseRegistration(
        student_id=student.id, course_code='LAW 3101', course_name='LAW 3101', credit=3, course_type='Theory',
        academic_session='2025-26', year=running_year, term='First', source_year='Third', source_term='First',
        remark='Retake', status='finalized', window_id=admin))
    # The card opened earlier by mistake, with marks in it.
    third = RSession(name='2025-26', year='Third', term='First', window_id=admin)
    db.session.add(third)
    db.session.flush()
    visitor = RStudent(student_id='900001', name='Student', session_id=third.id)
    subject = RSubject(code='LAW 3101', name='LAW 3101', credit=3, subject_type='Theory (UG)', session_id=third.id)
    db.session.add_all([visitor, subject])
    db.session.flush()
    db.session.add(RMark(student_id=visitor.id, subject_id=subject.id, part_a=20, part_b=21))
    db.session.commit()

    page = client.get('/result-management/').get_data(as_text=True)
    assert 'Year: Fourth' in page and 'Year: Third' not in page
    assert 'Year: Third' in client.get('/result-management/archived').get_data(as_text=True)

    # The course and its marks are in the student's own card.
    fourth = RSession.query.filter_by(year='Fourth').one()
    client.get(f'/result-management/student_wise_result/{fourth.id}')
    home = RStudent.query.filter_by(session_id=fourth.id, student_id='900001').one()
    card = client.get(f'/result-management/student_wise_result/{fourth.id}?student_id={home.id}').get_data(as_text=True)
    assert 'LAW 3101' in card and 'LAW 4101' in card
    assert [(m.part_a, m.part_b) for m in RMark.query.filter_by(student_id=home.id)] == [(20, 21)]


def test_active_semester_with_regular_students_keeps_its_card(client, admin):
    ActiveSemesterConfig.query.filter_by(year='Third').update({'is_active': True})
    student = Student(student_id='900020', name='Regular Third')
    db.session.add(student)
    db.session.flush()
    db.session.add(StudentCourseRegistration(
        student_id=student.id, course_code='LAW 3101', course_name='LAW 3101', credit=3, course_type='Theory',
        academic_session='2025-26', year='Third', term='First', status='finalized', window_id=admin))
    db.session.commit()
    assert 'Year: Third' in client.get('/result-management/').get_data(as_text=True)
