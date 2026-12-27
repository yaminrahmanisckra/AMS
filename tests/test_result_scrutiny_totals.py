"""Results import the rounded totals shown on the scrutiny sheet, unchanged."""
import json

import pytest

from blueprints.class_management.models import ExamPaperEvaluation, ExamScrutinizerInvite
from blueprints.course_management.models import Course, StudentCourseRegistration
from blueprints.result_management.models import RMark, RSession, RStudent, RSubject
from blueprints.student_management.models import Student
from extensions import db
from tests.conftest import login_client

CODE = 'LAW 4201'


def _entry(teacher_id, window_id, section, rows, complete=True, year='Fourth'):
    entry = ExamPaperEvaluation(
        course_name='Law of Taxation', course_code=CODE, academic_session='2024-25',
        year=year, term='Second', section=section, program_level='ug', window_id=window_id,
        owner_teacher_id=teacher_id,
        marks_data=json.dumps({
            'questions': [{'label': 'Question 1'}, {'label': 'Question 2'}],
            'rows': [
                {'student_id': sid, 'code': f'C{i}', 'total': total,
                 'marks': {'Question 1': {'Marks': first}, 'Question 2': {'Marks': second}}}
                for i, (sid, first, second, total) in enumerate(rows)
            ],
        }),
    )
    db.session.add(entry)
    db.session.flush()
    db.session.add(ExamScrutinizerInvite(
        exam_entry_id=entry.id, inviter_teacher_id=teacher_id, scrutinizer_teacher_id=teacher_id,
        status='accepted', is_complete=complete, window_id=window_id,
    ))
    db.session.flush()
    return entry


def _result(window_id, subject_type='Theory (UG)', sid='900001', year='Fourth', **marks):
    session = RSession(name='2024-25', year=year, term='Second', window_id=window_id)
    db.session.add(session)
    db.session.flush()
    subject = RSubject(code=CODE, name='Law of Taxation', credit=4,
                       subject_type=subject_type, session_id=session.id)
    student = RStudent(student_id=sid, name='Student', session_id=session.id)
    db.session.add_all([subject, student])
    db.session.flush()
    mark = RMark(student_id=student.id, subject_id=subject.id, **marks)
    db.session.add(mark)
    db.session.commit()
    return session, subject, student, mark


@pytest.fixture
def ctx(app, teacher_user, windows):
    with app.test_request_context():
        from flask import session
        session['active_window_id'] = windows['w1_id']
        yield teacher_user['teacher_id'], windows['w1_id']


@pytest.mark.parametrize('subject_type', ['Theory (UG)', 'Theory (PG)'])
def test_sync_uses_scrutiny_total_and_keeps_other_part(ctx, subject_type):
    from blueprints.result_management.routes import sync_exam_marks_to_result_management

    teacher_id, window_id = ctx
    *_, mark = _result(window_id, subject_type, part_a=20, part_b=20)
    entry = _entry(teacher_id, window_id, 'Part A', [('900001', '10', '12.5', '23')])

    assert sync_exam_marks_to_result_management(entry.id)['success']
    assert (mark.part_a, mark.part_b) == (23, 20)


def test_sync_does_not_cut_marks_above_25(ctx):
    from blueprints.result_management.routes import sync_exam_marks_to_result_management

    teacher_id, window_id = ctx
    *_, mark = _result(window_id)
    entry = _entry(teacher_id, window_id, 'B', [('900001', '14', '13.5', '28')])

    assert sync_exam_marks_to_result_management(entry.id)['success']
    assert mark.part_b == 28


def test_only_completed_scrutiny_is_read_and_blank_rows_are_skipped(ctx):
    from blueprints.result_management.routes import _scrutinized_part_totals

    teacher_id, window_id = ctx
    session, subject, *_ = _result(window_id)
    _entry(teacher_id, window_id, 'Part A', [('900001', '10', '12.5', '23'), ('900002', '', '', '0')])
    _entry(teacher_id, window_id, 'Part B', [('900001', '10', '15', '25')], complete=False)

    assert _scrutinized_part_totals(session, subject) == {'part_a': {'900001': 23}, 'part_b': {}}


def test_refresh_button_replaces_old_rounded_marks(app, client, teacher_user, windows):
    from user_models import User

    window_id = windows['w1_id']
    teacher_id = teacher_user['teacher_id']
    db.session.get(User, teacher_user['user_id']).role = 'admin'
    session, subject, _student, mark = _result(
        window_id, attendance=10, attendance_manual=True, continuous_assessment=24, part_a=22, part_b=25)
    _entry(teacher_id, window_id, 'Part A', [('900001', '10', '12.5', '23')])
    _entry(teacher_id, window_id, 'Part B', [('900001', '14', '12.5', '27')])
    profile = Student(student_id='900001', name='Student')
    course = Course(course_code=CODE, course_name='Law of Taxation', credit=4, course_type='Theory',
                    category='ug', year='Fourth', term='Second')
    db.session.add_all([profile, course])
    db.session.flush()
    db.session.add(StudentCourseRegistration(
        student_id=profile.id, course_id=course.id, course_code=CODE, course_name='Law of Taxation',
        credit=4, course_type='Theory', academic_session='2024-25', year='Fourth', term='Second',
        status='finalized', window_id=window_id,
    ))
    db.session.commit()
    ids = (session.id, subject.id, mark.id)

    login_client(client, teacher_user['username'], role='admin', window_id=window_id)
    response = client.post(f'/result-management/refresh_marks/{ids[0]}?subject_id={ids[1]}')

    assert response.status_code == 200, response.get_data(as_text=True)[:500]
    assert response.get_json()['updated_count'] == 1
    db.session.expire_all()
    mark = db.session.get(RMark, ids[2])
    assert (mark.part_a, mark.part_b, mark.total_marks, mark.grade_letter) == (23, 27, 84, 'A+')


@pytest.mark.parametrize('typed', ['900005', 'LLM900005', 'llm-900005', 'LLM 900005'])
@pytest.mark.parametrize('entry_year', ['LLM', 'Fifth'])
def test_pg_student_matches_without_llm_prefix(ctx, typed, entry_year):
    from blueprints.result_management.routes import (
        _apply_scrutinized_part_totals, _scrutinized_part_totals, sync_exam_marks_to_result_management,
    )

    teacher_id, window_id = ctx
    session, subject, student, mark = _result(window_id, 'Theory (PG)', sid='LLM 900005', year='LLM')
    db.session.add(Student(student_id='LLM 900005', name='PG Student'))
    entry = _entry(teacher_id, window_id, 'Part A', [(typed, '10', '8.5', '19')], year=entry_year)

    # Refresh path
    _apply_scrutinized_part_totals(mark, student, _scrutinized_part_totals(session, subject))
    assert mark.part_a == 19

    # Scrutiny completion path: no duplicate student or session
    mark.part_a = None
    assert sync_exam_marks_to_result_management(entry.id)['success']
    assert mark.part_a == 19
    assert (RStudent.query.count(), RSession.query.count()) == (1, 1)


def test_scrutiny_of_another_year_is_not_used(ctx):
    from blueprints.result_management.routes import _scrutinized_part_totals

    teacher_id, window_id = ctx
    session, subject, *_ = _result(window_id, 'Theory (PG)', year='LLM')
    _entry(teacher_id, window_id, 'Part A', [('900001', '10', '9', '19')], year='Fourth')

    assert _scrutinized_part_totals(session, subject) == {'part_a': {}, 'part_b': {}}


@pytest.mark.parametrize('sid, year, subject_type', [
    ('LLM 900004', 'LLM', 'Theory (PG)'),
    ('900004', 'Fourth', 'Theory (UG)'),
])
def test_same_number_in_ug_and_pg_is_not_mixed_up(ctx, sid, year, subject_type):
    from blueprints.result_management.routes import sync_exam_marks_to_result_management

    teacher_id, window_id = ctx
    *_, mark = _result(window_id, subject_type, sid=sid, year=year)
    db.session.add_all([
        Student(student_id='900004', name='UG Student'),
        Student(student_id='LLM 900004', name='PG Student'),
    ])
    entry = _entry(teacher_id, window_id, 'Part A', [('900004', '10', '8.5', '19')], year=year)

    assert sync_exam_marks_to_result_management(entry.id)['success']
    assert mark.part_a == 19
    assert [s.student_id for s in RStudent.query.all()] == [sid]


def test_ug_sheet_never_picks_a_pg_student(ctx):
    from blueprints.result_management.routes import _find_student_profile_for_exam_id

    teacher_id, window_id = ctx
    db.session.add(Student(student_id='LLM 900004', name='PG Student'))
    entry = _entry(teacher_id, window_id, 'Part A', [], year='Fourth')

    assert _find_student_profile_for_exam_id('900004', entry) is None


def test_prefixless_duplicates_are_hidden_from_results(app, client, teacher_user, windows):
    from flask import session as flask_session

    from blueprints.result_management.routes import _get_registered_students_for_session, _query_course_result_rows
    from user_models import User

    window_id = windows['w1_id']
    db.session.get(User, teacher_user['user_id']).role = 'admin'
    session, subject, _student, _mark = _result(
        window_id, 'Theory (PG)', sid='LLM 900004', year='LLM', part_a=20, part_b=20)
    # A bare-number duplicate, and a bare number without any prefixed counterpart.
    for sid in ('900004', '900099'):
        extra = RStudent(student_id=sid, name=f'Bare {sid}', session_id=session.id)
        db.session.add(extra)
        db.session.flush()
        db.session.add(RMark(student_id=extra.id, subject_id=subject.id, part_a=20, part_b=20))
    db.session.commit()
    url = f'/result-management/course_wise_result/{session.id}?subject_id={subject.id}'

    with app.test_request_context():
        flask_session['active_window_id'] = window_id
        assert [r.student_id for r in _query_course_result_rows(session.id, subject)] == ['900099', 'LLM 900004']
        assert [s.student_id for s in _get_registered_students_for_session(session.id)] == ['900099', 'LLM 900004']

    login_client(client, teacher_user['username'], role='admin', window_id=window_id)
    page = client.get(url).get_data(as_text=True)
    assert 'LLM 900004' in page and 'Bare 900099' in page
    assert 'Bare 900004' not in page
    assert RStudent.query.count() == 3     # hidden, not deleted


@pytest.mark.parametrize('running_term', ['Second', 'First'])
def test_pg_retake_student_gets_own_name_and_appears_in_marks_entry(app, client, teacher_user, windows, running_term):
    from user_models import User

    window_id = windows['w1_id']
    db.session.get(User, teacher_user['user_id']).role = 'admin'
    # An earlier sync saved the retake student under the UG number and name.
    session, subject, student, mark = _result(
        window_id, 'Theory (PG)', sid='900003', year='LLM', part_a=18, part_b=17)
    student.name = 'UG Person'
    pg = Student(student_id='LLM 900003', name='PG Retaker')
    db.session.add_all([Student(student_id='900003', name='UG Person'), pg])
    db.session.flush()
    db.session.add(StudentCourseRegistration(
        student_id=pg.id, course_code=CODE, course_name='Law of Taxation', credit=4, course_type='Theory',
        academic_session='2024-25', year='LLM', term=running_term, source_year='LLM', source_term='Second',
        remark='Retake', status='finalized', window_id=window_id,
    ))
    db.session.commit()
    session_id, subject_id, student_pk, mark_id = session.id, subject.id, student.id, mark.id

    login_client(client, teacher_user['username'], role='admin', window_id=window_id)
    students_page = client.get(f'/result-management/student_wise_result/{session_id}').get_data(as_text=True)
    marks_page = client.get(
        f'/result-management/add_marks/{session_id}?subject_id={subject_id}').get_data(as_text=True)
    course_page = client.get(
        f'/result-management/course_wise_result/{session_id}?subject_id={subject_id}').get_data(as_text=True)

    for page in (students_page, marks_page, course_page):
        assert 'LLM 900003' in page and 'PG Retaker' in page
        assert 'UG Person' not in page
    assert 'Retake' in course_page
    db.session.expire_all()
    assert RStudent.query.count() == 1
    assert db.session.get(RStudent, student_pk).student_id == 'LLM 900003'
    mark = db.session.get(RMark, mark_id)
    assert (mark.part_a, mark.part_b) == (18, 17)


def test_ug_students_are_never_renamed(ctx):
    from blueprints.result_management.routes import _prepare_result_students

    _teacher_id, window_id = ctx
    session, _subject, student, _mark = _result(window_id, sid='900004', year='Fourth')
    db.session.add(Student(student_id='LLM 900004', name='PG Student'))
    db.session.commit()
    _prepare_result_students(session)
    assert (student.student_id, student.name) == ('900004', 'Student')
