"""Admission notices are emailed to every recipient applicant with an email."""
from blueprints.admission_exam import routes as adm_routes
from blueprints.admission_exam.models import AdmissionCandidate, AdmissionCycle
from extensions import db


def _setup(app):
    cycle = AdmissionCycle(name='LLM 2027', public_token='llmnotice', status='open', is_enabled=True)
    db.session.add(cycle)
    db.session.flush()
    cands = []
    for i, email in enumerate(['a@example.com', None, 'A@example.com', 'b@example.com'], start=1):
        c = AdmissionCandidate(
            cycle_id=cycle.id, application_id=f'N-{i}', pin_hash='x',
            full_name=f'Cand {i}', phone=f'017{i}', email=email,
        )
        c.set_pin('1111')
        cands.append(c)
    db.session.add_all(cands)
    db.session.commit()
    return cycle, cands


def test_notice_emails_all_applicants_with_email(app, monkeypatch):
    sent = []
    monkeypatch.setattr(
        'utils.notification_email._notification_smtp_configured', lambda: True
    )
    monkeypatch.setattr(
        'utils.notification_email.send_notification_batch',
        lambda subject, entries: sent.extend(entries) or len(entries),
    )
    with app.test_request_context():
        cycle, cands = _setup(app)
        notice, n = adm_routes._create_admission_notice(
            cycle, 'Exam date <changed>', 'Exam moved to 5 Jan.', cands, audience='all'
        )
        db.session.commit()
        queued = adm_routes._email_admission_notice(cycle, notice, cands)

    assert n == 4
    # No-email candidate skipped; duplicate address (case-insensitive) sent once.
    assert queued == 2
    assert [e['recipient'] for e in sent] == ['a@example.com', 'b@example.com']
    entry = sent[0]
    assert 'Exam date <changed>' in entry['subject']
    assert 'Exam moved to 5 Jan.' in entry['text_body']
    assert '/apply/llmnotice/login' in entry['text_body']
    assert '&lt;changed&gt;' in entry['html_body']
    assert '<changed>' not in entry['html_body']


def test_notice_email_skipped_when_smtp_not_configured(app, monkeypatch):
    monkeypatch.setattr(
        'utils.notification_email._notification_smtp_configured', lambda: False
    )
    with app.test_request_context():
        cycle, cands = _setup(app)
        notice, _ = adm_routes._create_admission_notice(
            cycle, 'Hello', 'Body', cands, audience='all'
        )
        db.session.commit()
        assert adm_routes._email_admission_notice(cycle, notice, cands) == 0


def test_pin_reset_emails_application_id_and_new_pin(app, monkeypatch):
    sent = []
    monkeypatch.setattr(
        'utils.notification_email._notification_smtp_configured', lambda: True
    )
    monkeypatch.setattr(
        'utils.notification_email.send_notification_batch',
        lambda subject, entries: sent.extend(entries) or len(entries),
    )
    with app.test_request_context():
        cycle, cands = _setup(app)
        assert adm_routes._email_new_pin(cands[0], '482913') is True
        # No email on file: nothing sent.
        assert adm_routes._email_new_pin(cands[1], '111111') is False

    assert len(sent) == 1
    entry = sent[0]
    assert entry['recipient'] == 'a@example.com'
    assert 'N-1' in entry['text_body'] and '482913' in entry['text_body']
    assert 'N-1' in entry['html_body'] and '482913' in entry['html_body']
    assert '/apply/llmnotice/login' in entry['text_body']
    assert '482913' not in entry['subject']
