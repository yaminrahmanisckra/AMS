"""LCDP learning cycle: diagnostic -> AI + teacher scoring -> adaptive plan -> tasks -> mastery."""
import json
import re
from urllib.parse import urlparse

import pytest
from flask import g
from flask.testing import FlaskClient

from blueprints.blcdp import cycle as lcdp_cycle
from extensions import db


@pytest.fixture(autouse=True)
def _fresh_login_user_per_request(monkeypatch):
    # The test app keeps one app context open for the whole test, so Flask-Login
    # would reuse the first logged-in user across clients. Reset it per request.
    original_open = FlaskClient.open

    def open_without_cached_user(self, *args, **kwargs):
        g.pop('_login_user', None)
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(FlaskClient, 'open', open_without_cached_user)


# ---------------------------------------------------------------------------
# Adaptive sizing and mastery rules
# ---------------------------------------------------------------------------

def test_weaker_competencies_get_more_tasks():
    assert lcdp_cycle.severity_for_ratio(0.0)[:3] == ('severe', 3, 4)
    assert lcdp_cycle.severity_for_ratio(0.4)[:3] == ('developing', 2, 2)
    assert lcdp_cycle.severity_for_ratio(0.6)[:3] == ('near', 1, 1)
    assert lcdp_cycle.severity_for_ratio(None)[:3] == ('not_measured', 1, 1)
    assert lcdp_cycle.severity_for_ratio(0.67) is None
    assert lcdp_cycle.severity_for_ratio(1.0) is None


def test_plan_budget_keeps_weakest_areas_within_cap():
    priorities = [
        {'subcompetency_code': f'severe-{index}', 'completion_ratio': 0.0} for index in range(4)
    ] + [
        {'subcompetency_code': 'near', 'completion_ratio': 0.6},
        {'subcompetency_code': 'strong', 'completion_ratio': 0.9},
    ]
    allocation = lcdp_cycle.allocate_plan_budget(priorities)
    codes = [row['subcompetency_code'] for row in allocation]
    assert 'strong' not in codes
    assert sum(row['max_tasks'] for row in allocation) <= lcdp_cycle.MAX_PLAN_TASKS
    assert all(row['min_tasks'] <= row['max_tasks'] for row in allocation)
    # Severe areas come first and keep at least three tasks each.
    assert codes[:4] == [f'severe-{index}' for index in range(4)]
    assert all(row['max_tasks'] >= 3 for row in allocation[:4])


def _task(code, difficulty='foundation'):
    return {
        'subcompetency_code': code, 'title': 'T', 'learning_objective': 'O',
        'instructions': 'I', 'difficulty': difficulty, 'estimated_minutes': 20, 'reason': 'R',
    }


def test_ai_plan_must_match_task_counts_and_order():
    allocation = lcdp_cycle.allocate_plan_budget([
        {'subcompetency_code': 'weak', 'completion_ratio': 0.0},
        {'subcompetency_code': 'near', 'completion_ratio': 0.6},
    ])
    good = {'overview': 'Start with weak.', 'tasks': [
        _task('weak'), _task('weak', 'developing'), _task('weak', 'advanced'), _task('near', 'developing'),
    ]}
    overview, grouped = lcdp_cycle.validate_ai_plan(good, allocation, lambda value: [])
    assert overview == 'Start with weak.'
    assert len(grouped['weak']) == 3 and len(grouped['near']) == 1

    too_few = {'overview': 'x', 'tasks': [_task('weak'), _task('near')]}
    with pytest.raises(ValueError):
        lcdp_cycle.validate_ai_plan(too_few, allocation, lambda value: [])

    harder_then_easier = {'overview': 'x', 'tasks': [
        _task('weak', 'advanced'), _task('weak'), _task('weak'), _task('near'),
    ]}
    with pytest.raises(ValueError):
        lcdp_cycle.validate_ai_plan(harder_then_easier, allocation, lambda value: [])


def test_mastery_needs_threshold_and_no_zero_criterion():
    maxima = {'a': 4, 'b': 4}
    assert lcdp_cycle.mastery_from_scores({'a': 3, 'b': 3}, maxima) == 'mastered'
    assert lcdp_cycle.mastery_from_scores({'a': 4, 'b': 0}, maxima) == 'more_practice'
    assert lcdp_cycle.mastery_from_scores({'a': 2, 'b': 2}, maxima) == 'more_practice'


# ---------------------------------------------------------------------------
# End-to-end cycle
# ---------------------------------------------------------------------------

def _fake_plan_generator(_system_prompt, user_prompt, **_kwargs):
    rows = json.loads(re.search(r'Competencies: (\[.*\])', user_prompt, re.S).group(1))
    tasks = []
    for row in rows:
        count = row['number_of_tasks']
        count = int(str(count).split(' ')[0])
        for step in range(count):
            tasks.append({
                'subcompetency_code': row['subcompetency_code'],
                'title': f'{row["subcompetency_code"]} step {step + 1}',
                'learning_objective': 'Build the skill.',
                'instructions': 'Write a short answer.',
                'difficulty': ['foundation', 'developing', 'advanced', 'advanced'][step],
                'estimated_minutes': 20,
                'reason': 'The diagnosis showed this area needs work.',
            })
    return {
        'text': json.dumps({'overview': 'Work on your weakest areas first.', 'tasks': tasks}),
        'provider': 'test-provider',
        'model_name': 'test-model',
    }


def _evaluation_generator(score_ratio):
    def generate(_system_prompt, user_prompt, **_kwargs):
        criteria = []
        for code, maximum in re.findall(r'- (\S+): .*?\(0–(\d+)\)', user_prompt):
            criteria.append({
                'code': code, 'score': round(int(maximum) * score_ratio, 1),
                'evidence': 'e', 'deficiency': 'd', 'recommended_action': 'r',
            })
        return {
            'text': json.dumps({
                'criteria': criteria,
                'feedback': {'strengths': 's', 'further_practice': 'Practise one more case.'},
                'confidence': 'medium',
            }),
            'provider': 'test-provider',
            'model_name': 'test-model',
        }
    return generate


class FakeAI:
    """Answers every LCDP AI prompt: diagnostic scoring, plans, task evaluation, practice, tutor."""

    def __init__(self, score_ratio=1.0, confidence='high', eval_confidence='medium'):
        self.score_ratio = score_ratio
        self.confidence = confidence
        self.eval_confidence = eval_confidence
        self.calls = []

    def __call__(self, system_prompt, user_prompt, **kwargs):
        self.calls.append(user_prompt)
        if 'item_id: ' in user_prompt:
            ids = [int(value) for value in re.findall(r'item_id: (\d+)', user_prompt)]
            text = json.dumps({'items': [{'item_id': i, 'score': 1, 'note': 'Clear.'} for i in ids],
                               'confidence': self.confidence})
        elif 'Competencies: [' in user_prompt:
            return _fake_plan_generator(system_prompt, user_prompt)
        elif 'Return JSON only: {"reply"' in user_prompt:
            text = json.dumps({'reply': 'What is the first element you must prove?'})
        elif 'Competency: ' in user_prompt and 'Previous task:' in user_prompt:
            code = re.search(r'Competency: (\S+)', user_prompt).group(1)
            text = json.dumps({
                'subcompetency_code': code, 'title': 'Next step', 'learning_objective': 'Transfer the skill.',
                'instructions': 'Analyse this new scenario.', 'difficulty': 'advanced',
                'estimated_minutes': 20, 'reason': 'Check transfer.', 'resources': [],
            })
        else:
            result = _evaluation_generator(self.score_ratio)(system_prompt, user_prompt)
            payload = json.loads(result['text'])
            payload['confidence'] = self.eval_confidence
            text = json.dumps(payload)
        return {'text': text, 'provider': 'test-provider', 'model_name': 'test-model'}


def _has_open(app, plan_id, sub_id):
    from blueprints.blcdp.models import BLCDPDevelopmentPlan

    with app.app_context():
        plan = BLCDPDevelopmentPlan.query.get(plan_id)
        return any(e.status == 'assigned' for e in lcdp_cycle.entries_by_competency(plan)[sub_id])


def _run_pending_jobs():
    from blueprints.blcdp.models import BLCDPEvaluationJob
    from blueprints.blcdp.routes import _claim_and_execute_ai_job

    for job in BLCDPEvaluationJob.query.filter_by(status='pending').all():
        _claim_and_execute_ai_job(job.id)


def test_full_learning_cycle(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import (
        BLCDPAssessmentItem,
        BLCDPCompetencyProfile,
        BLCDPDevelopmentPlan,
        BLCDPEvaluation,
        BLCDPEvaluationJob,
        BLCDPLearningCycle,
        BLCDPTaskAssignment,
    )
    from blueprints.blcdp.seed import seed_phase_b_assessment
    from blueprints.student_management.models import Student
    from tests.conftest import TEST_PASSWORD, login_client
    from user_models import User

    w1 = windows['w1_id']
    with app.app_context():
        student = Student(student_id='LCDP-CYCLE-1', name='Cycle Student', batch='Cycle Batch')
        user = User(
            username=student.student_id, email='lcdp-cycle@test.example',
            full_name=student.name, role='student',
        )
        user.set_password(TEST_PASSWORD)
        db.session.add_all([student, user])
        db.session.commit()
        from tests.test_blcdp_phase_a import _link_blcdp_teacher_roster
        _link_blcdp_teacher_roster(teacher_user['teacher_id'], w1, [student])
        assessment_id = seed_phase_b_assessment(window_id=w1).id
        student_user_id = user.id

    teacher = app.test_client()
    login_client(teacher, teacher_user['username'], role='teacher', window_id=w1)
    assert teacher.post('/blcdp/teacher/assign-assessment', data={
        'target': 'individual', 'student_user_id': student_user_id,
        'assessment_id': assessment_id, 'clipboard_allowed': '1',
    }).status_code == 302

    with app.app_context():
        cycle = BLCDPLearningCycle.query.one()
        assert cycle.round_number == 1 and cycle.status == 'test_ready'

    # Student sees the journey and takes the test.
    login_client(client, 'LCDP-CYCLE-1', role='student', window_id=w1)
    journey = client.get('/blcdp/dashboard')
    assert journey.status_code == 200
    assert b'My journey' in journey.data and b'Take test' in journey.data

    start = client.post(f'/blcdp/assessments/{assessment_id}/start')
    attempt_id = int(urlparse(start.headers['Location']).path.rsplit('/', 1)[-1])
    with app.app_context():
        items = BLCDPAssessmentItem.query.filter_by(assessment_id=assessment_id, is_active=True).all()
        # Get the first competency's objective items wrong so it becomes a weak area.
        weak_sub = next(item.subcompetency_id for item in items if item.item_type == 'multiple_choice')
        answers = {}
        written_ids = []
        for item in items:
            if item.item_type == 'multiple_choice':
                wrong = 'Z' if item.subcompetency_id == weak_sub else item.correct_answer
                answers[f'item_{item.id}'] = wrong
            else:
                answers[f'text_{item.id}'] = 'My reasoned answer.'
                written_ids.append(item.id)
    assert written_ids, 'seeded diagnostic should include written items'
    assert client.post(f'/blcdp/attempts/{attempt_id}/submit', data=answers).status_code == 302

    with app.app_context():
        job = BLCDPEvaluationJob.query.filter_by(job_type='diagnostic', attempt_id=attempt_id).one()
        assert job.status == 'pending'
        assert BLCDPLearningCycle.query.one().status == 'scoring'

    # AI scores the written answers with confidence: no teacher step is needed.
    ai = FakeAI(score_ratio=0.25)
    monkeypatch.setattr('utils.ai.client.generate_outline_json_with_meta', ai)
    monkeypatch.setattr(lcdp_cycle, 'SAMPLE_RATE', 0.0)
    with app.app_context():
        _run_pending_jobs()
        assert BLCDPCompetencyProfile.query.filter_by(attempt_id=attempt_id).one().status == 'confirmed'
        plan = BLCDPDevelopmentPlan.query.filter_by(source_attempt_id=attempt_id).one()
        plan_id = plan.id
        assert plan.status == 'approved'
        grouped = lcdp_cycle.entries_by_competency(plan)
        weak_entries = grouped[weak_sub]
        assert len(weak_entries) >= 3
        assert [entry.status for entry in weak_entries][:3] == ['assigned', 'locked', 'locked']
        assert BLCDPTaskAssignment.query.filter_by(student_user_id=student_user_id).count() == len(grouped)
        assert BLCDPLearningCycle.query.one().status == 'tasks_in_progress'
        first_weak_assignment = lcdp_cycle.entry_assignment(weak_entries[0]).id
        other_subs = [sub_id for sub_id in grouped if sub_id != weak_sub]

    def submit(assignment_id, score_ratio):
        assert client.post(
            f'/blcdp/tasks/{assignment_id}/submit', data={'text_content': 'My work.'},
        ).status_code == 302
        ai.score_ratio = score_ratio
        with app.app_context():
            _run_pending_jobs()

    def open_assignment(sub_id):
        with app.app_context():
            plan = BLCDPDevelopmentPlan.query.get(plan_id)
            entry = next(e for e in lcdp_cycle.entries_by_competency(plan)[sub_id] if e.status == 'assigned')
            return lcdp_cycle.entry_assignment(entry).id, lcdp_cycle.is_check_task(entry.task)

    # Weak area: a low score applies at once and opens the next task.
    submit(first_weak_assignment, 0.25)
    with app.app_context():
        weak_entries = lcdp_cycle.entries_by_competency(BLCDPDevelopmentPlan.query.get(plan_id))[weak_sub]
        assert weak_entries[0].status == 'completed' and weak_entries[0].mastery_status == 'more_practice'
        assert weak_entries[1].status == 'assigned'
        evaluation = BLCDPEvaluation.query.one()
        assert evaluation.status == 'ai_applied' and evaluation.auto_applied and evaluation.flag_reason is None

    # A strong practice does not close the area: a mastery check opens instead.
    assignment_id, is_check = open_assignment(weak_sub)
    assert not is_check
    submit(assignment_id, 1.0)
    with app.app_context():
        weak_entries = lcdp_cycle.entries_by_competency(BLCDPDevelopmentPlan.query.get(plan_id))[weak_sub]
        assert weak_entries[1].mastery_status == 'passed_practice'
        assert all(entry.status == 'skipped' for entry in weak_entries[2:-1])
        assert lcdp_cycle.is_check_task(weak_entries[-1].task) and weak_entries[-1].status == 'assigned'
        assert BLCDPLearningCycle.query.one().status == 'tasks_in_progress'

    # Passing the check closes it; every other area goes practice, then check.
    for sub_id in [weak_sub] + other_subs:
        while True:
            assignment_id, is_check = open_assignment(sub_id) if _has_open(app, plan_id, sub_id) else (None, None)
            if assignment_id is None:
                break
            submit(assignment_id, 1.0)

    with app.app_context():
        plan = BLCDPDevelopmentPlan.query.get(plan_id)
        for sub_id, entries in lcdp_cycle.entries_by_competency(plan).items():
            assert any(e.mastery_status == 'mastered' and lcdp_cycle.is_check_task(e.task) for e in entries)
        cycle = BLCDPLearningCycle.query.one()
        assert cycle.status == 'completed'

    done_page = client.get('/blcdp/dashboard')
    assert b'this round is complete' in done_page.data
    assert b'Mastered' in done_page.data

    # Starting the next round links it to the first.
    queue = teacher.get('/blcdp/teacher/dashboard?show=all')
    assert b'Start next round' in queue.data
    assert teacher.post('/blcdp/teacher/assign-assessment', data={
        'target': 'individual', 'student_user_id': student_user_id,
        'assessment_id': assessment_id, 'clipboard_allowed': '1',
    }).status_code == 302
    with app.app_context():
        rounds = BLCDPLearningCycle.query.order_by(BLCDPLearningCycle.round_number).all()
        assert [row.round_number for row in rounds] == [1, 2]
        assert rounds[1].previous_cycle_id == rounds[0].id


def test_failed_ai_scoring_lets_teacher_score_manually(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import BLCDPAssessmentItem, BLCDPEvaluationJob, BLCDPLearningCycle
    from blueprints.blcdp.seed import seed_phase_b_assessment
    from blueprints.student_management.models import Student
    from tests.conftest import TEST_PASSWORD, login_client
    from user_models import User

    w1 = windows['w1_id']
    with app.app_context():
        student = Student(student_id='LCDP-CYCLE-2', name='Manual Score Student', batch='Cycle Batch')
        user = User(username=student.student_id, email='lcdp-cycle-2@test.example', full_name=student.name, role='student')
        user.set_password(TEST_PASSWORD)
        db.session.add_all([student, user])
        db.session.commit()
        from tests.test_blcdp_phase_a import _link_blcdp_teacher_roster
        _link_blcdp_teacher_roster(teacher_user['teacher_id'], w1, [student])
        assessment_id = seed_phase_b_assessment(window_id=w1).id
        student_user_id = user.id

    teacher = app.test_client()
    login_client(teacher, teacher_user['username'], role='teacher', window_id=w1)
    teacher.post('/blcdp/teacher/assign-assessment', data={
        'target': 'individual', 'student_user_id': student_user_id,
        'assessment_id': assessment_id, 'clipboard_allowed': '1',
    })
    login_client(client, 'LCDP-CYCLE-2', role='student', window_id=w1)
    start = client.post(f'/blcdp/assessments/{assessment_id}/start')
    attempt_id = int(urlparse(start.headers['Location']).path.rsplit('/', 1)[-1])
    with app.app_context():
        answers = {}
        for item in BLCDPAssessmentItem.query.filter_by(assessment_id=assessment_id, is_active=True).all():
            if item.item_type == 'multiple_choice':
                answers[f'item_{item.id}'] = item.correct_answer
            else:
                answers[f'text_{item.id}'] = 'Answer.'
    client.post(f'/blcdp/attempts/{attempt_id}/submit', data=answers)

    def broken(*_args, **_kwargs):
        raise ValueError('provider unavailable')
    monkeypatch.setattr('utils.ai.client.generate_outline_json_with_meta', broken)
    with app.app_context():
        _run_pending_jobs()
        assert BLCDPEvaluationJob.query.filter_by(job_type='diagnostic').one().status == 'failed'
        assert BLCDPLearningCycle.query.one().status == 'score_review'

    page = teacher.get(f'/blcdp/teacher/attempts/{attempt_id}/scores')
    assert b'AI scoring failed' in page.data
    with app.app_context():
        form = {f'score_{response.id}': '1' for response in lcdp_cycle.written_responses(attempt_id)}
    teacher.post(f'/blcdp/teacher/attempts/{attempt_id}/scores', data=form)
    with app.app_context():
        # All answers right: nothing to develop, so the round completes without a plan.
        assert BLCDPLearningCycle.query.one().status == 'completed'


# ---------------------------------------------------------------------------
# Deleting tests, plans and tasks
# ---------------------------------------------------------------------------

def _approved_plan_setup(app, client, teacher_user, windows, monkeypatch, username):
    """Run a student up to an approved plan. Returns ids and the teacher client."""
    from blueprints.blcdp.models import BLCDPAssessmentItem, BLCDPDiagnosticAssignment
    from blueprints.blcdp.seed import seed_phase_b_assessment
    from blueprints.student_management.models import Student
    from tests.conftest import TEST_PASSWORD, login_client
    from tests.test_blcdp_phase_a import _link_blcdp_teacher_roster
    from user_models import User

    w1 = windows['w1_id']
    with app.app_context():
        student = Student(student_id=username, name='Delete Student', batch='Delete Batch')
        user = User(username=username, email=f'{username.lower()}@test.example', full_name=student.name, role='student')
        user.set_password(TEST_PASSWORD)
        db.session.add_all([student, user])
        db.session.commit()
        _link_blcdp_teacher_roster(teacher_user['teacher_id'], w1, [student])
        assessment_id = seed_phase_b_assessment(window_id=w1).id
        student_user_id = user.id

    teacher = app.test_client()
    login_client(teacher, teacher_user['username'], role='teacher', window_id=w1)
    teacher.post('/blcdp/teacher/assign-assessment', data={
        'target': 'individual', 'student_user_id': student_user_id,
        'assessment_id': assessment_id, 'clipboard_allowed': '1',
    })
    login_client(client, username, role='student', window_id=w1)
    start = client.post(f'/blcdp/assessments/{assessment_id}/start')
    attempt_id = int(urlparse(start.headers['Location']).path.rsplit('/', 1)[-1])
    with app.app_context():
        answers = {}
        for item in BLCDPAssessmentItem.query.filter_by(assessment_id=assessment_id, is_active=True).all():
            if item.item_type == 'multiple_choice':
                answers[f'item_{item.id}'] = 'Z'  # every objective answer wrong
            else:
                answers[f'text_{item.id}'] = 'Answer.'
    client.post(f'/blcdp/attempts/{attempt_id}/submit', data=answers)
    with app.app_context():
        form = {f'score_{response.id}': '0' for response in lcdp_cycle.written_responses(attempt_id)}
    # Confirming scores lets AI draft and open the plan.
    monkeypatch.setattr('utils.ai.client.generate_outline_json_with_meta', _fake_plan_generator)
    teacher.post(f'/blcdp/teacher/attempts/{attempt_id}/scores', data=form)
    with app.app_context():
        from blueprints.blcdp.models import BLCDPDevelopmentPlan
        plan_id = BLCDPDevelopmentPlan.query.filter_by(source_attempt_id=attempt_id).one().id
        diagnostic_id = BLCDPDiagnosticAssignment.query.filter_by(student_user_id=student_user_id).one().id
    return {
        'teacher': teacher, 'plan_id': plan_id, 'attempt_id': attempt_id,
        'diagnostic_id': diagnostic_id, 'student_user_id': student_user_id,
    }


def _other_teacher_client(app, windows):
    from blueprints.class_management.models import Teacher
    from tests.conftest import TEST_PASSWORD, login_client
    from user_models import User

    with app.app_context():
        teacher = Teacher(name='Other Teacher', short_name='OT2', institute='Test Institute')
        db.session.add(teacher)
        db.session.flush()
        user = User(username='teacher2', email='teacher2@test.example', full_name='Other Teacher',
                    role='teacher', teacher_id=teacher.id)
        user.set_password(TEST_PASSWORD)
        db.session.add(user)
        db.session.commit()
    other = app.test_client()
    login_client(other, 'teacher2', role='teacher', window_id=windows['w1_id'])
    return other


def test_only_the_teacher_who_gave_it_can_delete(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import BLCDPDevelopmentPlan, BLCDPDiagnosticAssignment, BLCDPTaskAssignment

    ids = _approved_plan_setup(app, client, teacher_user, windows, monkeypatch, 'LCDP-DEL-1')
    other = _other_teacher_client(app, windows)
    with app.app_context():
        task_assignment_id = BLCDPTaskAssignment.query.filter_by(student_user_id=ids['student_user_id']).first().id

    other.post(f'/blcdp/tasks/{task_assignment_id}/delete')
    other.post(f'/blcdp/plans/{ids["plan_id"]}/delete')
    other.post(f'/blcdp/teacher/diagnostic-assignments/{ids["diagnostic_id"]}/delete')
    client.post(f'/blcdp/tasks/{task_assignment_id}/delete')  # the student
    with app.app_context():
        assert BLCDPTaskAssignment.query.get(task_assignment_id) is not None
        assert BLCDPDevelopmentPlan.query.get(ids['plan_id']) is not None
        assert BLCDPDiagnosticAssignment.query.get(ids['diagnostic_id']) is not None

    # The giving teacher sees the delete buttons; the other teacher does not.
    assert b'Delete plan' in ids['teacher'].get(f'/blcdp/plans/{ids["plan_id"]}').data
    assert b'Delete task' in ids['teacher'].get(f'/blcdp/tasks/{task_assignment_id}').data


def test_deleting_a_task_opens_the_next_one_in_its_area(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import BLCDPDevelopmentPlan, BLCDPSubmission, BLCDPTaskAssignment

    ids = _approved_plan_setup(app, client, teacher_user, windows, monkeypatch, 'LCDP-DEL-2')
    with app.app_context():
        plan = BLCDPDevelopmentPlan.query.get(ids['plan_id'])
        area_id, entries = next(
            (sub_id, rows) for sub_id, rows in lcdp_cycle.entries_by_competency(plan).items() if len(rows) >= 2
        )
        first_assignment_id = lcdp_cycle.entry_assignment(entries[0]).id
        second_entry_id = entries[1].id
    client.post(f'/blcdp/tasks/{first_assignment_id}/submit', data={'text_content': 'Work to lose.'})

    ids['teacher'].post(f'/blcdp/tasks/{first_assignment_id}/delete')
    with app.app_context():
        assert BLCDPTaskAssignment.query.get(first_assignment_id) is None
        assert BLCDPSubmission.query.filter_by(assignment_id=first_assignment_id).count() == 0
        plan = BLCDPDevelopmentPlan.query.get(ids['plan_id'])
        second = next(entry for entry in plan.entries if entry.id == second_entry_id)
        assert second.status == 'assigned'
        assert lcdp_cycle.entry_assignment(second) is not None


def test_deleting_a_plan_returns_the_round_to_plan_drafting(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import (
        BLCDPDevelopmentPlan, BLCDPLearningCycle, BLCDPPlanEntry, BLCDPTask, BLCDPTaskAssignment,
    )

    ids = _approved_plan_setup(app, client, teacher_user, windows, monkeypatch, 'LCDP-DEL-3')
    response = ids['teacher'].post(f'/blcdp/plans/{ids["plan_id"]}/delete')
    assert response.status_code == 302
    with app.app_context():
        assert BLCDPDevelopmentPlan.query.get(ids['plan_id']) is None
        assert BLCDPPlanEntry.query.filter_by(plan_id=ids['plan_id']).count() == 0
        assert BLCDPTaskAssignment.query.filter_by(student_user_id=ids['student_user_id']).count() == 0
        assert BLCDPTask.query.filter_by(student_user_id=ids['student_user_id']).count() == 0
        cycle = BLCDPLearningCycle.query.one()
        assert cycle.status == 'plan_drafting' and cycle.plan_id is None


def test_deleting_a_test_removes_the_round(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import (
        BLCDPAssessmentAttempt, BLCDPCompetencyProfile, BLCDPDevelopmentPlan,
        BLCDPDiagnosticAssignment, BLCDPLearningCycle, BLCDPTaskAssignment,
    )

    ids = _approved_plan_setup(app, client, teacher_user, windows, monkeypatch, 'LCDP-DEL-4')
    assert b'Delete test' in ids['teacher'].get('/blcdp/teacher/dashboard?show=all').data
    ids['teacher'].post(f'/blcdp/teacher/diagnostic-assignments/{ids["diagnostic_id"]}/delete')
    with app.app_context():
        assert BLCDPDiagnosticAssignment.query.get(ids['diagnostic_id']) is None
        assert BLCDPAssessmentAttempt.query.get(ids['attempt_id']) is None
        assert BLCDPCompetencyProfile.query.filter_by(attempt_id=ids['attempt_id']).count() == 0
        assert BLCDPDevelopmentPlan.query.get(ids['plan_id']) is None
        assert BLCDPTaskAssignment.query.filter_by(student_user_id=ids['student_user_id']).count() == 0
        assert BLCDPLearningCycle.query.count() == 0
    assert client.get('/blcdp/dashboard').status_code == 200


def test_every_lcdp_page_has_a_back_button(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import BLCDPTaskAssignment

    ids = _approved_plan_setup(app, client, teacher_user, windows, monkeypatch, 'LCDP-BACK-1')
    teacher = ids['teacher']
    with app.app_context():
        task_id = BLCDPTaskAssignment.query.filter_by(student_user_id=ids['student_user_id']).first().id

    teacher_pages = {
        '/blcdp/teacher/dashboard': b'Back to main dashboard',
        f'/blcdp/plans/{ids["plan_id"]}': b'Back to cycle queue',
        f'/blcdp/tasks/{task_id}': b'Back to cycle queue',
        f'/blcdp/attempts/{ids["attempt_id"]}/report': b'Back to cycle queue',
        '/blcdp/teacher/assign-assessment': b'Back to cycle queue',
        '/blcdp/teacher/tasks': b'Back to cycle queue',
    }
    for path, label in teacher_pages.items():
        response = teacher.get(path)
        assert response.status_code == 200, path
        assert label in response.data, path

    student_pages = {
        '/blcdp/dashboard': b'Back to main dashboard',
        f'/blcdp/plans/{ids["plan_id"]}': b'Back to my journey',
        f'/blcdp/tasks/{task_id}': b'Back to my journey',
        '/blcdp/tasks': b'Back to my journey',
        '/blcdp/assessments': b'Back to my journey',
    }
    for path, label in student_pages.items():
        response = client.get(path)
        assert response.status_code == 200, path
        assert label in response.data, path


# ---------------------------------------------------------------------------
# v2: AI decides, teacher reviews a sample; AI tutor; mastery check
# ---------------------------------------------------------------------------

def test_flag_reason_rules():
    assert lcdp_cycle.flag_reason_for('low', 0.9) == 'low_confidence'
    assert lcdp_cycle.flag_reason_for('high', 0.70) == 'borderline'
    assert lcdp_cycle.flag_reason_for('high', 0.95, rng=lambda: 0.01) == 'sample'
    assert lcdp_cycle.flag_reason_for('high', 0.95, rng=lambda: 0.99) is None


def _student_to_tasks(app, client, teacher_user, windows, monkeypatch, username, ai):
    """Student takes the test; AI scores it and opens the plan. Returns ids and teacher client."""
    from blueprints.blcdp.models import BLCDPAssessmentItem, BLCDPDevelopmentPlan
    from blueprints.blcdp.seed import seed_phase_b_assessment
    from blueprints.student_management.models import Student
    from tests.conftest import TEST_PASSWORD, login_client
    from tests.test_blcdp_phase_a import _link_blcdp_teacher_roster
    from user_models import User

    w1 = windows['w1_id']
    with app.app_context():
        student = Student(student_id=username, name='V2 Student', batch='V2 Batch')
        user = User(username=username, email=f'{username.lower()}@test.example', full_name=student.name, role='student')
        user.set_password(TEST_PASSWORD)
        db.session.add_all([student, user])
        db.session.commit()
        _link_blcdp_teacher_roster(teacher_user['teacher_id'], w1, [student])
        assessment_id = seed_phase_b_assessment(window_id=w1).id
        student_user_id = user.id
    teacher = app.test_client()
    login_client(teacher, teacher_user['username'], role='teacher', window_id=w1)
    teacher.post('/blcdp/teacher/assign-assessment', data={
        'target': 'individual', 'student_user_id': student_user_id,
        'assessment_id': assessment_id, 'clipboard_allowed': '1',
    })
    login_client(client, username, role='student', window_id=w1)
    start = client.post(f'/blcdp/assessments/{assessment_id}/start')
    attempt_id = int(urlparse(start.headers['Location']).path.rsplit('/', 1)[-1])
    with app.app_context():
        answers = {}
        for item in BLCDPAssessmentItem.query.filter_by(assessment_id=assessment_id, is_active=True).all():
            if item.item_type == 'multiple_choice':
                answers[f'item_{item.id}'] = 'Z'
            else:
                answers[f'text_{item.id}'] = 'Answer.'
    client.post(f'/blcdp/attempts/{attempt_id}/submit', data=answers)
    monkeypatch.setattr('utils.ai.client.generate_outline_json_with_meta', ai)
    with app.app_context():
        _run_pending_jobs()
        plan = BLCDPDevelopmentPlan.query.filter_by(source_attempt_id=attempt_id).first()
        plan_id = plan.id if plan else None
    return {'teacher': teacher, 'attempt_id': attempt_id, 'plan_id': plan_id, 'student_user_id': student_user_id}


def _first_open_assignment(app, plan_id):
    from blueprints.blcdp.models import BLCDPDevelopmentPlan

    with app.app_context():
        plan = BLCDPDevelopmentPlan.query.get(plan_id)
        for entries in lcdp_cycle.entries_by_competency(plan).values():
            if entries[0].status == 'assigned':
                return lcdp_cycle.entry_assignment(entries[0]).id, entries[0].id


def test_low_confidence_diagnostic_waits_for_teacher(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import BLCDPLearningCycle

    setup = _student_to_tasks(app, client, teacher_user, windows, monkeypatch, 'LCDP-V2-LOW', FakeAI(confidence='low'))
    assert setup['plan_id'] is None
    with app.app_context():
        assert BLCDPLearningCycle.query.one().status == 'score_review'


def test_borderline_decision_is_flagged_and_teacher_can_correct_it(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import BLCDPEvaluation, BLCDPPlanEntry, BLCDPTaskAssignment

    ai = FakeAI()
    setup = _student_to_tasks(app, client, teacher_user, windows, monkeypatch, 'LCDP-V2-FLAG', ai)
    monkeypatch.setattr(lcdp_cycle, 'SAMPLE_RATE', 0.0)
    assignment_id, entry_id = _first_open_assignment(app, setup['plan_id'])
    client.post(f'/blcdp/tasks/{assignment_id}/submit', data={'text_content': 'Borderline work.'})
    ai.score_ratio = 0.7  # just above the mastery line
    with app.app_context():
        _run_pending_jobs()
        evaluation = BLCDPEvaluation.query.one()
        assert evaluation.status == 'ai_applied' and evaluation.flag_reason == 'borderline'
        assert BLCDPPlanEntry.query.get(entry_id).mastery_status == 'passed_practice'
        check_entries = [e for e in BLCDPPlanEntry.query.filter_by(plan_id=setup['plan_id']).all()
                         if lcdp_cycle.is_check_task(e.task)]
        assert len(check_entries) == 1
        evaluation_id = evaluation.id
        criteria = json.loads(evaluation.score_json)

    teacher = setup['teacher']
    sample = teacher.get('/blcdp/teacher/review-sample')
    assert sample.status_code == 200 and b'Close to the mastery line' in sample.data
    assert b'Flagged for you (1)' in teacher.get('/blcdp/teacher/dashboard').data

    # The teacher disagrees: more practice. The unstarted mastery check is withdrawn.
    form = {f'teacher_score_{c["code"]}': '1' for c in criteria}
    form.update({'decision': 'amended', 'mastery': 'more_practice', 'teacher_feedback': 'Not yet.'})
    assert teacher.post(f'/blcdp/evaluations/{evaluation_id}/review', data=form).status_code == 302
    with app.app_context():
        evaluation = BLCDPEvaluation.query.get(evaluation_id)
        assert evaluation.reviewed_at is not None and evaluation.status == 'amended'
        assert BLCDPPlanEntry.query.get(entry_id).mastery_status == 'more_practice'
        assert not [e for e in BLCDPPlanEntry.query.filter_by(plan_id=setup['plan_id']).all()
                    if lcdp_cycle.is_check_task(e.task)]
        sub_id = BLCDPTaskAssignment.query.get(assignment_id).task.subcompetency_id
        plan_entries = [e for e in BLCDPPlanEntry.query.filter_by(plan_id=setup['plan_id']).all()
                        if e.task.subcompetency_id == sub_id]
        assert any(e.status == 'assigned' for e in plan_entries)
    assert b'Nothing to review' in teacher.get('/blcdp/teacher/review-sample').data


def test_teacher_can_confirm_a_sampled_decision(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import BLCDPEvaluation

    ai = FakeAI()
    setup = _student_to_tasks(app, client, teacher_user, windows, monkeypatch, 'LCDP-V2-SAMPLE', ai)
    monkeypatch.setattr(lcdp_cycle, 'SAMPLE_RATE', 1.0)
    assignment_id, _ = _first_open_assignment(app, setup['plan_id'])
    client.post(f'/blcdp/tasks/{assignment_id}/submit', data={'text_content': 'Work.'})
    ai.score_ratio = 0.2
    with app.app_context():
        _run_pending_jobs()
        evaluation = BLCDPEvaluation.query.one()
        assert evaluation.flag_reason == 'sample'
        evaluation_id = evaluation.id
    assert setup['teacher'].post(f'/blcdp/evaluations/{evaluation_id}/confirm').status_code == 302
    with app.app_context():
        evaluation = BLCDPEvaluation.query.get(evaluation_id)
        assert evaluation.status == 'approved' and evaluation.reviewed_at is not None
    # Students cannot confirm.
    assert client.post(f'/blcdp/evaluations/{evaluation_id}/confirm').status_code == 403


def test_ai_tutor_hints_and_draft_checks_are_limited_and_stored(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import BLCDPTutorMessage

    ai = FakeAI()
    setup = _student_to_tasks(app, client, teacher_user, windows, monkeypatch, 'LCDP-V2-TUTOR', ai)
    assignment_id, _ = _first_open_assignment(app, setup['plan_id'])
    for _ in range(lcdp_cycle.HINT_LIMIT + 1):
        client.post(f'/blcdp/tasks/{assignment_id}/tutor/hint', data={'text_content': ''})
    client.post(f'/blcdp/tasks/{assignment_id}/tutor/check', data={'text_content': ''})  # empty: refused
    for _ in range(lcdp_cycle.DRAFT_CHECK_LIMIT + 1):
        client.post(f'/blcdp/tasks/{assignment_id}/tutor/check', data={'text_content': 'My draft so far.'})
    with app.app_context():
        replies = BLCDPTutorMessage.query.filter_by(assignment_id=assignment_id, role='ai').all()
        assert sum(1 for m in replies if m.kind == 'hint') == lcdp_cycle.HINT_LIMIT
        assert sum(1 for m in replies if m.kind == 'check') == lcdp_cycle.DRAFT_CHECK_LIMIT
    page = client.get(f'/blcdp/tasks/{assignment_id}')
    assert b'What is the first element you must prove?' in page.data
    assert b'My draft so far.' in page.data  # draft kept in the box
    assert b'Give me a hint (0 left)' in page.data
    # Only the student who owns the task can use its tutor.
    assert setup['teacher'].post(f'/blcdp/tasks/{assignment_id}/tutor/hint').status_code == 302
    with app.app_context():
        assert BLCDPTutorMessage.query.filter_by(assignment_id=assignment_id, role='ai').count() == (
            lcdp_cycle.HINT_LIMIT + lcdp_cycle.DRAFT_CHECK_LIMIT)
    # Deleting the task removes its tutor log too.
    assert setup['teacher'].post(f'/blcdp/tasks/{assignment_id}/delete').status_code == 302
    with app.app_context():
        assert BLCDPTutorMessage.query.filter_by(assignment_id=assignment_id).count() == 0
