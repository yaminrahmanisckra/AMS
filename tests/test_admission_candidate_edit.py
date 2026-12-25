"""Admin Edit on the candidate page: form replaces the view and saves every section."""
import json

from blueprints.admission_exam.models import AdmissionCandidate, AdmissionCycle
from extensions import db
from tests.conftest import TEST_PASSWORD, login_client


def _setup(app, payment_method='agrani_bank'):
    from user_models import User

    with app.app_context():
        admin = User(username='adm1', email='adm1@test.example', full_name='Admin', role='admin')
        admin.set_password(TEST_PASSWORD)
        cycle = AdmissionCycle(name='LLM Edit', public_token='llmedit', status='open', is_enabled=True)
        db.session.add_all([admin, cycle])
        db.session.flush()
        cand = AdmissionCandidate(
            cycle_id=cycle.id, application_id='E-1', pin_hash='x',
            full_name='OLD NAME', phone='0171', payment_method=payment_method,
            bank_slip_txn_no='111', rocket_txn_id='TX1', rocket_sender_phone='0180',
            extra_fields=json.dumps({
                'ssc_year': '2010',
                'academic_extra_rows': [{'exam_name': 'Diploma', 'year': '2015'}],
            }),
        )
        cand.set_pin('1234')
        db.session.add(cand)
        db.session.commit()
        return cand.id


def test_detail_page_edit_toggles_view_and_form(app, client):
    cid = _setup(app)
    login_client(client, 'adm1', role='admin', window_id=None)
    html = client.get(f'/admission-exam/candidate/{cid}').get_data(as_text=True)
    assert 'data-bs-target=".candidate-edit-toggle"' in html
    assert 'id="candidateView"' in html and 'id="editForm"' in html
    assert 'name="bank_slip_txn_no"' in html


def test_edit_saves_academic_and_payment(app, client):
    cid = _setup(app)
    login_client(client, 'adm1', role='admin', window_id=None)
    resp = client.post(f'/admission-exam/candidate/{cid}/edit', data={
        'full_name': 'new name', 'phone': '0199', 'email': '',
        'ssc_year': '2011', 'hsc_board': 'Jashore',
        'academic_extra_rows_present': '1',
        'bank_slip_txn_no': '0200017822799',
    })
    assert resp.status_code == 302
    with app.app_context():
        cand = db.session.get(AdmissionCandidate, cid)
        extra = json.loads(cand.extra_fields)
        assert cand.full_name == 'NEW NAME'
        assert cand.phone == '0199'
        assert extra['ssc_year'] == '2011'
        assert extra['hsc_board'] == 'Jashore'
        assert extra['academic_extra_rows'] == []  # all added rows removed
        assert cand.bank_slip_txn_no == '0200017822799'


def test_edit_saves_mfs_fields(app, client):
    cid = _setup(app, payment_method='bkash')
    login_client(client, 'adm1', role='admin', window_id=None)
    client.post(f'/admission-exam/candidate/{cid}/edit', data={
        'full_name': 'X', 'phone': '0171',
        'rocket_txn_id': 'TX2', 'rocket_sender_phone': '0181',
    })
    with app.app_context():
        cand = db.session.get(AdmissionCandidate, cid)
        assert cand.rocket_txn_id == 'TX2'
        assert cand.rocket_sender_phone == '0181'
        assert json.loads(cand.extra_fields)['academic_extra_rows'][0]['exam_name'] == 'Diploma'
