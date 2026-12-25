"""Result Management fetches Sessional Report/Viva from the Class Management assessment."""
from blueprints.class_management.models import ClassStudent, Session
from blueprints.result_management.models import RMark, RSession, RStudent, RSubject
from extensions import db


def _class_session(teacher_id, window_id, scope, group):
    sess = Session(
        year='Fourth',
        term='Second',
        academic_session='2024-25',
        window_id=window_id,
        course_code='LAW 4208',
        course_name='Conveyancing Sessional',
        teacher_id=teacher_id,
        course_type='sessional',
        category='ug',
        course_scope=scope,
        split_group_id=group,
    )
    db.session.add(sess)
    db.session.flush()
    return sess


def _result_context(window_id):
    rsession = RSession(name='2024-25', year='Fourth', term='Second', window_id=window_id)
    db.session.add(rsession)
    db.session.flush()
    subject = RSubject(
        code='LAW 4208', name='Conveyancing Sessional', credit=2,
        subject_type='Sessional', session_id=rsession.id,
    )
    student = RStudent(student_id='S9001', name='Sessional Student', session_id=rsession.id)
    db.session.add_all([subject, student])
    db.session.flush()
    return rsession, subject, student


def test_sessional_marks_combined_across_split_sessions(app, teacher_user, windows):
    from blueprints.result_management.routes import _populate_class_management_marks

    window_id = windows['w1_id']
    with app.test_request_context():
        teacher_id = teacher_user['teacher_id']
        part_a = _class_session(teacher_id, window_id, 'part_a', 'grp-4208')
        part_b = _class_session(teacher_id, window_id, 'part_b', 'grp-4208')
        # Report entered in one partner session, Viva in the other.
        db.session.add_all([
            ClassStudent(student_id='S9001', name='Sessional Student', session_id=part_a.id,
                         teacher_id=teacher_id, sessional_report=50),
            ClassStudent(student_id='S9001', name='Sessional Student', session_id=part_b.id,
                         teacher_id=teacher_id, sessional_viva=22),
        ])
        rsession, subject, student = _result_context(window_id)
        mark = RMark(student_id=student.id, subject_id=subject.id)

        assert _populate_class_management_marks(mark, student, subject, rsession, refresh=False)
        assert mark.sessional_report == 50
        assert mark.sessional_viva == 22
        assert mark.total_marks == 72


def test_sessional_load_keeps_existing_result_mark(app, teacher_user, windows):
    from blueprints.result_management.routes import _populate_class_management_marks

    window_id = windows['w1_id']
    with app.test_request_context():
        teacher_id = teacher_user['teacher_id']
        sess = _class_session(teacher_id, window_id, 'full', None)
        db.session.add(ClassStudent(student_id='S9001', name='Sessional Student', session_id=sess.id,
                                    teacher_id=teacher_id, sessional_report=50, sessional_viva=22))
        rsession, subject, student = _result_context(window_id)
        mark = RMark(student_id=student.id, subject_id=subject.id, sessional_report=40)

        _populate_class_management_marks(mark, student, subject, rsession, refresh=False)
        assert mark.sessional_report == 40
        assert mark.sessional_viva == 22

        _populate_class_management_marks(mark, student, subject, rsession, refresh=True)
        assert mark.sessional_report == 50
