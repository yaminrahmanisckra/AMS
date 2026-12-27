"""Student-wise result page has Previous/Next links in list order."""
import re

from blueprints.result_management.models import RMark, RSession, RStudent, RSubject
from extensions import db
from tests.conftest import login_client


def test_previous_and_next_links(client, teacher_user, windows):
    from user_models import User

    window_id = windows['w1_id']
    db.session.get(User, teacher_user['user_id']).role = 'admin'
    session = RSession(name='2025-26', year='Fourth', term='Second', window_id=window_id)
    db.session.add(session)
    db.session.flush()
    subject = RSubject(code='LAW 4201', name='Tax', credit=4, subject_type='Theory (UG)', session_id=session.id)
    students = [RStudent(student_id=f'90010{i}', name=f'Student {i}', session_id=session.id) for i in (1, 2, 3)]
    db.session.add_all([subject, *students])
    db.session.flush()
    db.session.add_all([RMark(student_id=s.id, subject_id=subject.id, part_a=20) for s in students])
    db.session.commit()
    first, middle, last = (s.id for s in students)
    url = f'/result-management/student_wise_result/{session.id}'

    login_client(client, teacher_user['username'], role='admin', window_id=window_id)

    def links(student_id=None):
        page = client.get(url, query_string={'student_id': student_id} if student_id else {}).get_data(as_text=True)
        return {rel: int(sid) for sid, rel in re.findall(r'student_id=(\d+)"\s+class="[^"]*" rel="(prev|next)"', page)}

    assert links() == {}
    assert links(first) == {'next': middle}
    assert links(middle) == {'prev': first, 'next': last}
    assert links(last) == {'prev': middle}
