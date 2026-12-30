"""The student-first retake page suggests what it can and saves like the course-wise page."""
import pytest

from blueprints.class_management.models import ClassStudent, Session
from blueprints.course_management.models import (
    ActiveSemesterConfig, Course, Curriculum, CurriculumYearTerm, StudentCourseRegistration)
from blueprints.student_management.models import Student
from extensions import db
from tests.conftest import login_client

URL = '/course-management/coordinator/retake-registration'
NOW = {'session': '2025-26', 'year': 'Fourth', 'term': 'First'}


@pytest.fixture
def ctx(client, teacher_user, windows):
    from user_models import User

    db.session.get(User, teacher_user['user_id']).role = 'head'
    w1 = windows['w1_id']
    curriculum = Curriculum(name='New')
    db.session.add(curriculum)
    db.session.flush()

    def course(code, year, curriculum_id=None):
        row = Course(course_code=code, course_name=f'Name {code}', credit=3, course_type='Theory',
                     category='ug', year=year, term='First', curriculum_id=curriculum_id)
        db.session.add(row)
        db.session.flush()
        return row.id

    ids = {
        'same': course('LAW 3101', 'Third', curriculum.id),     # still running
        'new': course('LAW 3103', 'Third', curriculum.id),
        'old': course('LAW 3199', 'Third'),                     # old code, not running
    }
    for year in ('Third', 'Fourth'):
        db.session.add_all([
            CurriculumYearTerm(curriculum_id=curriculum.id, year=year, term='First', batch='22',
                               academic_session='2025-26', window_id=w1),
            ActiveSemesterConfig(window_id=w1, academic_session='2025-26', year=year, term='First', is_active=True),
        ])
    student = Student(student_id='900001', name='Retaker', batch='21')
    db.session.add(student)
    db.session.flush()
    db.session.add(StudentCourseRegistration(
        student_id=student.id, course_code='LAW 4101', course_name='LAW 4101', credit=3, course_type='Theory',
        academic_session='2025-26', year='Fourth', term='First', status='finalized', window_id=w1))
    for code in ('LAW 3101', 'LAW 3103'):
        db.session.add(Session(year='Third', term='First', academic_session='2025-26', window_id=w1, course_code=code,
                               course_name=code, teacher_id=teacher_user['teacher_id'], course_type='theory', category='ug'))
    ids['student'] = student.id
    db.session.commit()
    login_client(client, teacher_user['username'], role='head', window_id=w1)
    return ids


def _suggest(client, ctx, course):
    return client.get(f'{URL}/api/suggest', query_string={'student_id': ctx['student'], 'course_id': ctx[course], **NOW})


def _body(ctx, course, code, relevant=None, carry_on=False, merge=True, **extra):
    relevant = relevant or {}
    row = {
        'no_relevant_special': not relevant,
        'relevant_course_id': relevant.get('id'), 'relevant_course_code': relevant.get('code', ''),
        'relevant_academic_session': relevant.get('session', NOW['session']),
        'relevant_year': relevant.get('year', NOW['year']), 'relevant_term': relevant.get('term', NOW['term']),
    }
    return {
        'course_id': ctx[course], 'course_code': code, **NOW, 'source_year': 'Third', 'source_term': 'First', **row,
        'students': [{'student_id': ctx['student'], 'remark': 'Retake', 'carry_on': carry_on,
                      'use_relevant_for_committee': merge, **row}], **extra,
    }


def _classes():
    db.session.expire_all()
    return sorted(db.session.get(Session, row.session_id).course_code for row in ClassStudent.query.all())


def test_page_and_searches(client, ctx):
    page = client.get(URL).get_data(as_text=True)
    assert 'রিটেক রেজিস্ট্রেশন' in page and '2025-26' in page
    assert URL in client.get('/course-management/coordinator/registrations').get_data(as_text=True)
    assert [s['roll'] for s in client.get(f'{URL}/api/students?q=retak').get_json()['students']] == ['900001']
    assert [c['code'] for c in client.get(f'{URL}/api/courses?q=law3199').get_json()['courses']] == ['LAW 3199']


def test_semester_comes_from_regular_courses_and_is_not_guessed(client, ctx, windows):
    url = f"{URL}/api/student/{ctx['student']}"
    assert client.get(url).get_json()['semester'] == NOW
    # Two active semesters: the user must choose.
    db.session.add(StudentCourseRegistration(
        student_id=ctx['student'], course_code='LAW 3105', course_name='x', credit=3, course_type='Theory',
        academic_session='2025-26', year='Third', term='First', status='finalized', window_id=windows['w1_id']))
    db.session.commit()
    assert client.get(url).get_json()['semester'] is None


def test_running_course_with_same_code_is_suggested_and_saved(client, ctx):
    data = _suggest(client, ctx, 'same').get_json()
    relevant = data['running_courses'][data['relevant_index']]
    assert (relevant['code'], relevant['year'], data['relevant_reason']) == ('LAW 3101', 'Third', 'same_code')
    assert data['source'] == {'year': 'Third', 'term': 'First'}
    assert (data['remark'], data['has_old_marks']) == ('Retake', False)

    response = client.post(f'{URL}/save', json=_body(ctx, 'same', 'LAW 3101', relevant))
    assert response.get_json()['success'], response.get_json()
    reg = StudentCourseRegistration.query.filter_by(course_code='LAW 3101').one()
    assert (reg.academic_session, reg.year, reg.term, reg.source_year, reg.source_term) == (
        '2025-26', 'Fourth', 'First', 'Third', 'First')
    assert (reg.remark, reg.carry_on, reg.use_relevant_for_committee, reg.status) == ('Retake', False, True, 'finalized')
    assert _classes() == ['LAW 3101']


def test_second_registration_is_refused(client, ctx):
    data = _suggest(client, ctx, 'same').get_json()
    body = _body(ctx, 'same', 'LAW 3101', data['running_courses'][data['relevant_index']])
    assert client.post(f'{URL}/save', json=body).status_code == 200
    assert _suggest(client, ctx, 'same').status_code == 409
    changed = {**body, 'year': 'Third'}         # the same retake under another semester
    for repeat in (body, changed):
        assert client.post(f'{URL}/save', json=repeat).status_code == 409
    assert StudentCourseRegistration.query.filter_by(course_code='LAW 3101').count() == 1


def test_old_code_is_asked_once_then_remembered(client, ctx, windows):
    data = _suggest(client, ctx, 'old').get_json()
    assert (data['relevant_index'], data['relevant_reason']) == (None, None)
    assert data['source'] == {'year': 'Third', 'term': 'First'}
    new = next(c for c in data['running_courses'] if c['code'] == 'LAW 3103')
    assert client.post(f'{URL}/save', json=_body(ctx, 'old', 'LAW 3199', new)).get_json()['success']
    assert _classes() == ['LAW 3103']

    other = Student(student_id='900002', name='Other')
    db.session.add(other)
    db.session.commit()
    data = _suggest(client, {**ctx, 'student': other.id}, 'old').get_json()
    assert data['running_courses'][data['relevant_index']]['code'] == 'LAW 3103'
    assert data['relevant_reason'] == 'earlier'


def test_no_relevant_course_and_keeping_old_marks(client, ctx):
    body = _body(ctx, 'old', 'LAW 3199', None, carry_on=True, merge=True)
    assert client.post(f'{URL}/save', json=body).get_json()['success']
    reg = StudentCourseRegistration.query.filter_by(course_code='LAW 3199').one()
    # Separate paper under the committee of the running semester.
    assert (reg.use_relevant_for_committee, reg.relevant_course_code, reg.relevant_year, reg.carry_on) == (
        False, None, 'Fourth', True)


@pytest.mark.parametrize('change', [
    {'source_year': ''}, {'session': ''}, {'students': []}, {'course_code': 'LAW 9999'}, {'remove_student_ids': [1]},
])
def test_incomplete_requests_are_refused(client, ctx, change):
    body = {**_body(ctx, 'same', 'LAW 3101'), **change}
    assert client.post(f'{URL}/save', json=body).status_code == 400
    assert StudentCourseRegistration.query.count() == 1


def test_students_cannot_use_it(client, ctx, teacher_user, windows):
    from user_models import User

    db.session.get(User, teacher_user['user_id']).role = 'student'
    db.session.commit()
    login_client(client, teacher_user['username'], role='student', window_id=windows['w1_id'])
    assert client.get(f'{URL}/api/students?q=900').status_code == 403
    assert client.post(f'{URL}/save', json=_body(ctx, 'same', 'LAW 3101')).status_code == 403


def test_each_curriculum_of_a_course_is_listed(client, ctx):
    older = Curriculum(name='Older')
    db.session.add(older)
    db.session.flush()
    db.session.add(Course(course_code='LAW 3101', course_name='Name LAW 3101', credit=3, course_type='Theory',
                          category='ug', year='Third', term='First', curriculum_id=older.id))
    db.session.commit()
    found = client.get(f'{URL}/api/courses?q=3101').get_json()['courses']
    assert sorted(c['curriculum'] for c in found) == ['New', 'Older']
    assert client.get(f'{URL}/api/courses?q=3199').get_json()['courses'][0]['curriculum'] == ''
    assert {c['curriculum'] for c in _suggest(client, ctx, 'same').get_json()['running_courses']} == {'New'}
