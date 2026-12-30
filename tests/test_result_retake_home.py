"""Retake courses are recorded in the result of the semester the student is running in."""
import pytest

from blueprints.course_management.models import StudentCourseRegistration
from blueprints.result_management.models import RMark, RSession, RStudent, RSubject
from blueprints.student_management.models import Student
from extensions import db
from tests.conftest import login_client
from tests.test_result_scrutiny_totals import CODE, _entry

RUNNING = 'LAW 4101'


@pytest.fixture
def ctx(app, teacher_user, windows):
    from user_models import User

    db.session.get(User, teacher_user['user_id']).role = 'admin'
    window_id = windows['w1_id']

    def register(sid, code, year, term, **extra):
        student = Student.query.filter_by(student_id=sid).first()
        if not student:
            student = Student(student_id=sid, name=f'Name {sid}')
            db.session.add(student)
            db.session.flush()
        db.session.add(StudentCourseRegistration(
            student_id=student.id, course_code=code, course_name=code, credit=3, course_type='Theory',
            academic_session='2024-25', year=year, term=term, status='finalized', window_id=window_id, **extra))
        db.session.commit()

    # CODE is a Third/Second course here; 900002 runs in Fourth/Second and retakes it.
    register('900001', CODE, 'Third', 'Second')
    register('900002', RUNNING, 'Fourth', 'Second')
    register('900002', CODE, 'Fourth', 'Second', source_year='Third', source_term='Second', remark='Retake')
    with app.test_request_context():
        from flask import session
        session['active_window_id'] = window_id
        yield teacher_user['teacher_id'], window_id, register


def _session(window_id, year, *codes):
    session = RSession(name='2024-25', year=year, term='Second', window_id=window_id)
    db.session.add(session)
    db.session.flush()
    for code in codes:
        db.session.add(RSubject(code=code, name=code, credit=3, subject_type='Theory (UG)', session_id=session.id))
    db.session.commit()
    return session


def _marks():
    db.session.expire_all()
    return {
        (db.session.get(RSession, m.student.session_id).year,
         m.student.student_id, db.session.get(RSubject, m.subject_id).code): (m.part_a, m.part_b)
        for m in RMark.query.all()
    }


def test_scrutiny_marks_go_to_the_running_semester_and_are_cleared_there(ctx):
    from blueprints.result_management.routes import (
        clear_exam_marks_from_result_management, sync_exam_marks_to_result_management)

    teacher_id, window_id, _register = ctx
    entry = _entry(teacher_id, window_id, 'Part A',
                   [('900001', '10', '9', '19'), ('900002', '10', '11', '21')], year='Third')
    assert sync_exam_marks_to_result_management(entry.id)['success']
    assert _marks() == {('Third', '900001', CODE): (19, None), ('Fourth', '900002', CODE): (21, None)}

    assert clear_exam_marks_from_result_management(entry.id)['marks_cleared'] == 2
    assert set(_marks().values()) == {(None, None)}


def test_a_sheet_with_only_retake_students_opens_no_other_result(ctx):
    from blueprints.result_management.routes import sync_exam_marks_to_result_management

    teacher_id, window_id, _register = ctx
    entry = _entry(teacher_id, window_id, 'Part A', [('900002', '10', '11', '21')], year='Third')
    assert sync_exam_marks_to_result_management(entry.id)['success']
    assert [s.year for s in RSession.query.all()] == ['Fourth']


def test_marks_of_a_relevant_course_sheet_stay_on_the_registered_code(ctx):
    from blueprints.result_management.routes import _scrutinized_part_totals, sync_exam_marks_to_result_management

    teacher_id, window_id, register = ctx
    register('900003', 'LAW 3299', 'Fourth', 'Second', source_year='Third', source_term='Second',
             remark='Retake', relevant_course_code=CODE)
    entry = _entry(teacher_id, window_id, 'Part B', [('900003', '10', '8', '18')], year='Third')
    assert sync_exam_marks_to_result_management(entry.id)['success']
    assert _marks() == {('Fourth', '900003', 'LAW 3299'): (None, 18)}
    subject = RSubject.query.filter_by(code='LAW 3299').one()
    assert _scrutinized_part_totals(db.session.get(RSession, subject.session_id), subject)['part_b'] == {'900003': 18}


def test_refresh_reads_the_sheet_of_the_course_semester(ctx):
    from blueprints.result_management.routes import _scrutinized_part_totals

    teacher_id, window_id, _register = ctx
    fourth = _session(window_id, 'Fourth', CODE)
    _entry(teacher_id, window_id, 'Part A',
           [('900001', '10', '9', '19'), ('900002', '10', '11', '21')], year='Third')
    # Only the retake student of this semester is read from the other semester's sheet.
    assert _scrutinized_part_totals(fourth, fourth_subject(fourth))['part_a'] == {'900002': 21}


def fourth_subject(session):
    return RSubject.query.filter_by(session_id=session.id, code=CODE).one()


def test_separate_card_disappears_and_its_marks_move(ctx, client, teacher_user):
    _teacher_id, window_id, _register = ctx
    third = _session(window_id, 'Third', CODE)
    fourth = _session(window_id, 'Fourth', CODE, RUNNING)
    # Saved earlier under the semester of the course.
    old = RStudent(student_id='900002', name='Name 900002', session_id=third.id)
    db.session.add(old)
    db.session.flush()
    db.session.add(RMark(student_id=old.id, subject_id=fourth_subject(third).id,
                         attendance=9, continuous_assessment=20, part_a=21, part_b=20))
    db.session.commit()
    third_id, fourth_id = third.id, fourth.id
    third_code, fourth_code = fourth_subject(third).id, fourth_subject(fourth).id

    login_client(client, teacher_user['username'], role='admin', window_id=window_id)
    base = '/result-management'

    def page(path):
        response = client.get(base + path)
        assert response.status_code == 200
        return response.get_data(as_text=True)

    for path in (f'/student_wise_result/{third_id}', f'/course_wise_result/{third_id}?subject_id={third_code}',
                 f'/add_marks/{third_id}?subject_id={third_code}'):
        assert '900002' not in page(path)
    assert '900001' in page(f'/student_wise_result/{third_id}')
    for path in (f'/student_wise_result/{fourth_id}', f'/add_marks/{fourth_id}?subject_id={fourth_code}',
                 f'/course_wise_result/{fourth_id}?subject_id={fourth_code}'):
        assert '900002' in page(path)

    home = RStudent.query.filter_by(session_id=fourth_id, student_id='900002').one()
    card = page(f'/student_wise_result/{fourth_id}?student_id={home.id}')
    assert CODE in card and RUNNING in card
    assert _marks()[('Fourth', '900002', CODE)] == (21, 20)
    assert _marks()[('Third', '900002', CODE)] == (21, 20)      # kept, only hidden
