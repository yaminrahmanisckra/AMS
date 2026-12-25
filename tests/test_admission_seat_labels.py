"""Seat label PDF: roll, photo and name for each eligible candidate."""
import fitz
from PIL import Image

from blueprints.admission_exam import routes as adm_routes
from blueprints.admission_exam.models import AdmissionCandidate, AdmissionCycle
from extensions import db
from tests.conftest import TEST_PASSWORD, login_client
from user_models import User


def _seed(app, specs):
    """specs: (application_id, name, roll, status). Returns the cycle id."""
    with app.app_context():
        admin = User(username='adm1', email='adm1@test.example', full_name='Admin', role='admin')
        admin.set_password(TEST_PASSWORD)
        cycle = AdmissionCycle(name='LLM Admission 2027', public_token='llmseat', status='open', is_enabled=True)
        db.session.add_all([admin, cycle])
        db.session.flush()
        for app_id, name, roll, status in specs:
            db.session.add(AdmissionCandidate(
                cycle_id=cycle.id, application_id=app_id, pin_hash='x', full_name=name,
                phone='017', roll_no=roll, application_status=status, photo_path=f'{app_id}.jpg',
            ))
        db.session.commit()
        return cycle.id


def _get(client, cycle_id):
    login_client(client, 'adm1', role='admin', window_id=None)
    return client.get(f'/admission-exam/cycle/{cycle_id}/seat-labels.pdf')


def test_labels_for_eligible_with_roll_in_roll_order(app, client, monkeypatch, tmp_path):
    photo = tmp_path / 'p.jpg'
    Image.new('RGB', (300, 360), (40, 90, 160)).save(photo)
    # Only S-1 has a photo on disk; the others must not borrow it.
    monkeypatch.setattr(
        adm_routes, '_resolve_upload_path',
        lambda p: str(photo) if p == 'S-1.jpg' else None,
    )
    specs = [(f'S-{i}', f'CANDIDATE {i}', str(i), 'eligible') for i in range(1, 12)]
    specs += [('S-90', 'NO ROLL', None, 'eligible'), ('S-91', 'REJECTED ONE', '91', 'rejected')]
    resp = _get(client, _seed(app, specs))
    assert resp.status_code == 200
    assert resp.mimetype == 'application/pdf'

    doc = fitz.open(stream=resp.data, filetype='pdf')
    assert doc.page_count == 2
    first, second = doc[0].get_text(), doc[1].get_text()
    assert 'CANDIDATE 10' in first and 'CANDIDATE 11' not in first
    assert 'CANDIDATE 11' in second
    assert 'NO ROLL' not in first + second and 'REJECTED ONE' not in first + second
    assert len(doc[0].get_images()) == 1
    assert first.count('No photo') == 9


def test_no_rolls_redirects_with_message(app, client):
    cycle_id = _seed(app, [('S-1', 'NO ROLL', None, 'eligible')])
    resp = _get(client, cycle_id)
    assert resp.status_code == 302
    page = client.get(resp.headers['Location']).get_data(as_text=True)
    assert 'Assign roll numbers first' in page
    assert '1 eligible candidate(s) have no roll yet' in page
    assert 'seat-labels.pdf' not in page


def test_cycle_page_links_to_seat_labels(app, client):
    cycle_id = _seed(app, [('S-1', 'ONE', '101', 'eligible')])
    login_client(client, 'adm1', role='admin', window_id=None)
    page = client.get(f'/admission-exam/cycle/{cycle_id}').get_data(as_text=True)
    assert 'seat-labels.pdf' in page
    assert 'Seat Labels PDF (1)' in page


def test_bangla_name_still_renders_without_shaping_engines(app, client, monkeypatch):
    monkeypatch.setattr(adm_routes, '_bangla_weasy_image_flowable', lambda *a, **k: None)
    monkeypatch.setattr(adm_routes, '_shaped_bangla_flowable', lambda *a, **k: None)
    cycle_id = _seed(app, [('S-1', 'রহিম', '101', 'eligible'), ('S-2', 'KARIM', '102', 'eligible')])
    resp = _get(client, cycle_id)
    assert resp.mimetype == 'application/pdf'
    text = fitz.open(stream=resp.data, filetype='pdf')[0].get_text()
    assert '101' in text and 'KARIM' in text
