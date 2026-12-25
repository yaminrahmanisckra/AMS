"""Attendance sheets: written exam (Eligible list) and viva (Nominated for Viva list)."""
import fitz

from blueprints.admission_exam.models import (
    AdmissionCandidate, AdmissionCycle, AdmissionWaitingList, AdmissionWaitingListMember,
)
from extensions import db
from tests.conftest import TEST_PASSWORD, login_client
from user_models import User


def _seed(app, specs, viva=()):
    """specs: (application_id, name, roll, status); viva: application ids in merit order."""
    with app.app_context():
        admin = User(username='adm1', email='adm1@test.example', full_name='Admin', role='admin')
        admin.set_password(TEST_PASSWORD)
        cycle = AdmissionCycle(
            name='LLM Admission 2027', public_token='llmatt', status='open', is_enabled=True,
            exam_date='5 January 2027', exam_venue='Room 101',
        )
        db.session.add_all([admin, cycle])
        db.session.flush()
        ids = {}
        for app_id, name, roll, status in specs:
            c = AdmissionCandidate(
                cycle_id=cycle.id, application_id=app_id, pin_hash='x', full_name=name,
                phone='017', roll_no=roll, application_status=status,
            )
            db.session.add(c)
            db.session.flush()
            ids[app_id] = c.id
        wl = AdmissionWaitingList(cycle_id=cycle.id, name='Nominated for Viva', list_kind='viva')
        db.session.add(wl)
        db.session.flush()
        for position, app_id in enumerate(viva, start=1):
            db.session.add(AdmissionWaitingListMember(
                waiting_list_id=wl.id, candidate_id=ids[app_id], position=position,
            ))
        db.session.commit()
        return cycle.id, wl.id


def _pdf(client, cycle_id, exam):
    login_client(client, 'adm1', role='admin', window_id=None)
    resp = client.get(f'/admission-exam/cycle/{cycle_id}/attendance/{exam}.pdf')
    assert resp.status_code == 200
    assert resp.mimetype == 'application/pdf'
    return fitz.open(stream=resp.data, filetype='pdf')


def test_written_sheet_lists_all_eligible_in_roll_order(app, client):
    specs = [(f'A-{i}', f'PERSON {i:02d}', str(i), 'eligible') for i in range(13, 0, -1)]
    specs += [('A-90', 'WITHOUT ROLL', None, 'eligible'), ('A-91', 'REJECTED ONE', '91', 'rejected')]
    cycle_id, _ = _seed(app, specs)
    doc = _pdf(client, cycle_id, 'written')
    assert doc.page_count == 2
    first, second = doc[0].get_text(), doc[1].get_text()
    for page in (first, second):
        assert 'Written Examination' in page and '5 January 2027' in page and 'Room 101' in page
    assert first.index('PERSON 02') < first.index('PERSON 10') < first.index('PERSON 12')
    assert second.index('PERSON 13') < second.index('WITHOUT ROLL')
    assert 'REJECTED ONE' not in first + second


def test_viva_sheet_lists_only_viva_members_in_roll_order(app, client):
    cycle_id, _ = _seed(app, [
        ('A-1', 'PERSON ONE', '1', 'eligible'),
        ('A-2', 'PERSON TWO', '2', 'eligible'),
        ('A-3', 'PERSON THREE', '3', 'eligible'),
    ], viva=['A-3', 'A-1'])
    text = _pdf(client, cycle_id, 'viva')[0].get_text()
    assert 'Viva Voce' in text
    assert text.index('PERSON ONE') < text.index('PERSON THREE')
    assert 'PERSON TWO' not in text
    # The stored date and venue belong to the written exam.
    assert '5 January 2027' not in text


def test_empty_viva_list_shows_message(app, client):
    cycle_id, _ = _seed(app, [('A-1', 'PERSON ONE', '1', 'eligible')])
    login_client(client, 'adm1', role='admin', window_id=None)
    resp = client.get(f'/admission-exam/cycle/{cycle_id}/attendance/viva.pdf', follow_redirects=True)
    assert 'list is empty' in resp.get_data(as_text=True)
    assert client.get(f'/admission-exam/cycle/{cycle_id}/attendance/other.pdf').status_code == 404


def test_pages_link_to_attendance_sheets(app, client):
    cycle_id, list_id = _seed(app, [('A-1', 'PERSON ONE', '1', 'eligible')])
    login_client(client, 'adm1', role='admin', window_id=None)
    page = client.get(f'/admission-exam/cycle/{cycle_id}').get_data(as_text=True)
    assert 'attendance/written.pdf' in page and 'attendance/viva.pdf' in page
    page = client.get(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}').get_data(as_text=True)
    assert 'attendance/viva.pdf' in page
