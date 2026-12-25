"""LCDP test and improvement reports (data and PDF)."""
from urllib.parse import urlparse

import pytest
from flask import g
from flask.testing import FlaskClient

from blueprints.blcdp import cycle as lcdp_cycle
from extensions import db


@pytest.fixture(autouse=True)
def _fresh_login_user_per_request(monkeypatch):
    original_open = FlaskClient.open

    def open_without_cached_user(self, *args, **kwargs):
        g.pop('_login_user', None)
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(FlaskClient, 'open', open_without_cached_user)


def run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=True,
                         student_code='LCDP-RPT-1'):
    """Assign, generate, take and score a foundation diagnostic; optionally submit one task."""
    from blueprints.blcdp.models import (
        BLCDPAssessmentItem,
        BLCDPDevelopmentPlan,
        BLCDPDiagnosticAssignment,
        BLCDPEvaluationJob,
        BLCDPStage,
    )
    from blueprints.blcdp.routes import _claim_and_execute_ai_job
    from blueprints.blcdp.seed import seed_law_framework
    from blueprints.student_management.models import Student
    from tests.conftest import TEST_PASSWORD, login_client
    from tests.test_blcdp_phase_a import _link_blcdp_teacher_roster
    from tests.test_lcdp_guideline import LawFakeAI
    from user_models import User

    w1 = windows['w1_id']
    with app.app_context():
        student = Student(student_id=student_code, name='Report Student', batch='Law Batch')
        user = User(username=student_code, email=f'{student_code.lower()}@test.example',
                    full_name=student.name, role='student')
        user.set_password(TEST_PASSWORD)
        db.session.add_all([student, user])
        db.session.commit()
        _link_blcdp_teacher_roster(teacher_user['teacher_id'], w1, [student])
        law = seed_law_framework(window_id=w1)
        stage_id = BLCDPStage.query.filter_by(framework_version_id=law.id, code='foundation').one().id
        student_user_id = user.id

    ai = LawFakeAI()
    monkeypatch.setattr('utils.ai.client.generate_outline_json_with_meta', ai)
    monkeypatch.setattr(lcdp_cycle, 'SAMPLE_RATE', 0.0)
    teacher = app.test_client()
    login_client(teacher, teacher_user['username'], role='teacher', window_id=w1)
    assert teacher.post('/blcdp/teacher/assign-assessment', data={
        'test_mode': 'ai_personalized', 'target': 'individual',
        'student_user_id': student_user_id, 'stage_id': stage_id,
    }).status_code == 302
    with app.app_context():
        assignment = BLCDPDiagnosticAssignment.query.filter_by(student_user_id=student_user_id).one()
        assignment_id, assessment_id = assignment.id, assignment.assessment_id
    teacher.post(f'/blcdp/teacher/diagnostic-assignments/{assignment_id}/generate')
    teacher.post(f'/blcdp/teacher/diagnostic-assignments/{assignment_id}/review')

    login_client(client, student_code, role='student', window_id=w1)
    start = client.post(f'/blcdp/assessments/{assessment_id}/start')
    attempt_id = int(urlparse(start.headers['Location']).path.rsplit('/', 1)[-1])
    with app.app_context():
        answers = {}
        for item in BLCDPAssessmentItem.query.filter_by(assessment_id=assessment_id).all():
            if item.item_type == 'multiple_choice':
                weak = item.subcompetency.code.startswith('problem_solving.')
                answers[f'item_{item.id}'] = 'Z' if weak else item.correct_answer
            else:
                answers[f'text_{item.id}'] = 'The defendant did it.'
    assert client.post(f'/blcdp/attempts/{attempt_id}/submit', data=answers).status_code == 302

    task_assignment_id = None
    with app.app_context():
        for job in BLCDPEvaluationJob.query.filter_by(status='pending').all():
            _claim_and_execute_ai_job(job.id)
        plan = BLCDPDevelopmentPlan.query.filter_by(source_attempt_id=attempt_id).one()
        entry = next(e for e in plan.entries if e.status == 'assigned')
        task_assignment_id = lcdp_cycle.entry_assignment(entry).id
    if submit_task:
        assert client.post(f'/blcdp/tasks/{task_assignment_id}/submit',
                           data={'text_content': 'Issue... Rule... Application... Conclusion.'}).status_code == 302
        with app.app_context():
            for job in BLCDPEvaluationJob.query.filter_by(status='pending').all():
                _claim_and_execute_ai_job(job.id)
    return {
        'w1': w1, 'attempt_id': attempt_id, 'student_user_id': student_user_id,
        'task_assignment_id': task_assignment_id, 'teacher': teacher, 'student': client,
    }


def test_test_report_data_has_dates_and_duration(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp import report_data
    from blueprints.blcdp.models import BLCDPAssessmentAttempt

    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=False)
    with app.app_context():
        data = report_data.test_report_data(BLCDPAssessmentAttempt.query.get(ids['attempt_id']))
    assert data['started_at_bd'] is not None and data['submitted_at_bd'] is not None
    assert data['duration_minutes'] >= 0
    assert data['scored'] is True
    assert data['level_name'] and data['bands']['overall'] is not None
    assert data['domains'] and all(domain['skills'] for domain in data['domains'])
    assert data['student_id'] == 'LCDP-RPT-1'


def test_test_report_data_unscored_attempt(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp import report_data
    from blueprints.blcdp.models import BLCDPAssessmentAttempt, BLCDPCompetencyEvidence, BLCDPCompetencyProfile

    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=False)
    with app.app_context():
        BLCDPCompetencyProfile.query.filter_by(attempt_id=ids['attempt_id']).delete()
        BLCDPCompetencyEvidence.query.filter_by(attempt_id=ids['attempt_id']).delete()
        db.session.commit()
        data = report_data.test_report_data(BLCDPAssessmentAttempt.query.get(ids['attempt_id']))
    assert data['scored'] is False
    assert data['bands']['skills'] == []


def test_improvement_data_single_round(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp import report_data

    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=False)
    with app.app_context():
        data = report_data.improvement_report_data(ids['student_user_id'], ids['w1'])
    assert len(data['rounds']) == 1
    assert data['rounds'][0]['overall'] is not None
    assert data['skill_compare'] == []
    assert any(row['event'].startswith('Diagnostic') for row in data['timeline'])


def test_improvement_data_task_points(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp import report_data

    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=True)
    with app.app_context():
        data = report_data.improvement_report_data(ids['student_user_id'], ids['w1'])
    assert len(data['task_points']) == 1
    assert 0 <= data['task_points'][0]['percent'] <= 100
    assert data['mastered']  # the fake AI gives full marks


def test_student_downloads_own_test_pdf(app, client, teacher_user, windows, monkeypatch):
    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=False)
    response = ids['student'].get(f"/blcdp/attempts/{ids['attempt_id']}/report.pdf")
    assert response.status_code == 200
    assert response.content_type == 'application/pdf'
    assert response.data.startswith(b'%PDF')
    assert 'attachment' in response.headers['Content-Disposition']


def test_student_cannot_download_other_students_pdf(app, client, teacher_user, windows, monkeypatch):
    from blueprints.student_management.models import Student
    from tests.conftest import TEST_PASSWORD, login_client
    from user_models import User

    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=False)
    with app.app_context():
        other = User(username='LCDP-RPT-2', email='rpt2@test.example', full_name='Other', role='student')
        other.set_password(TEST_PASSWORD)
        db.session.add_all([Student(student_id='LCDP-RPT-2', name='Other', batch='Law Batch'), other])
        db.session.commit()
    intruder = app.test_client()
    login_client(intruder, 'LCDP-RPT-2', role='student', window_id=ids['w1'])
    response = intruder.get(f"/blcdp/attempts/{ids['attempt_id']}/report.pdf")
    assert not response.data.startswith(b'%PDF')
    response = intruder.get(f"/blcdp/teacher/students/{ids['student_user_id']}/progress.pdf")
    assert not response.data.startswith(b'%PDF')


def test_unscored_attempt_pdf_renders(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import BLCDPCompetencyEvidence, BLCDPCompetencyProfile

    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=False)
    with app.app_context():
        BLCDPCompetencyProfile.query.filter_by(attempt_id=ids['attempt_id']).delete()
        BLCDPCompetencyEvidence.query.filter_by(attempt_id=ids['attempt_id']).delete()
        db.session.commit()
    response = ids['student'].get(f"/blcdp/attempts/{ids['attempt_id']}/report.pdf")
    assert response.status_code == 200 and response.data.startswith(b'%PDF')


def test_my_progress_pdf(app, client, teacher_user, windows, monkeypatch):
    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=True)
    response = ids['student'].get('/blcdp/me/progress.pdf')
    assert response.status_code == 200 and response.data.startswith(b'%PDF')
    journey = ids['student'].get('/blcdp/dashboard').data.decode()
    assert '/blcdp/me/progress.pdf' in journey


def test_teacher_progress_pdf_requires_access(app, client, teacher_user, windows, monkeypatch):
    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=False)
    response = ids['teacher'].get(f"/blcdp/teacher/students/{ids['student_user_id']}/progress.pdf")
    assert response.status_code == 200 and response.data.startswith(b'%PDF')
    test_pdf = ids['teacher'].get(f"/blcdp/attempts/{ids['attempt_id']}/report.pdf")
    assert test_pdf.status_code == 200 and test_pdf.data.startswith(b'%PDF')
    response = ids['teacher'].get('/blcdp/teacher/students/999999/progress.pdf')
    assert response.status_code == 403


def test_pdf_shows_submitted_date(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp import report_data, report_pdf
    from blueprints.blcdp.models import BLCDPAssessmentAttempt

    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=False)
    with app.app_context():
        data = report_data.test_report_data(BLCDPAssessmentAttempt.query.get(ids['attempt_id']))
    lines = report_pdf.test_report_header_rows(data)
    submitted = dict(lines)['Submitted']
    assert submitted == data['submitted_at_bd'].strftime('%d %b %Y, %I:%M %p')


def test_pending_written_answer_is_not_scored(app, client, teacher_user, windows, monkeypatch):
    """A written answer still awaiting scoring must not leave a band built from MCQs only."""
    from blueprints.blcdp import report_data
    from blueprints.blcdp.models import BLCDPAssessmentAttempt, BLCDPCompetencyEvidence

    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=False)
    with app.app_context():
        evidence = BLCDPCompetencyEvidence.query.filter(
            BLCDPCompetencyEvidence.attempt_id == ids['attempt_id'],
            BLCDPCompetencyEvidence.max_score == 4,
        ).first()
        evidence.score = None
        db.session.commit()
        data = report_data.test_report_data(BLCDPAssessmentAttempt.query.get(ids['attempt_id']))
        progress = report_data.improvement_report_data(ids['student_user_id'], ids['w1'])
    assert data['scored'] is False and data['bands']['overall'] is None
    assert progress['rounds'] == []
    page = ids['student'].get(f"/blcdp/attempts/{ids['attempt_id']}/report").data.decode()
    assert 'Overall band' not in page
