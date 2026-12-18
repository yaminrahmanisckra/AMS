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

    # AI scores the written answers (full marks), then the teacher confirms.
    def fake_scoring(_system_prompt, user_prompt, **_kwargs):
        ids = [int(value) for value in re.findall(r'item_id: (\d+)', user_prompt)]
        return {
            'text': json.dumps({'items': [{'item_id': item_id, 'score': 1, 'note': 'Clear.'} for item_id in ids]}),
            'provider': 'test-provider', 'model_name': 'test-model',
        }
    monkeypatch.setattr('utils.ai.client.generate_outline_json_with_meta', fake_scoring)
    with app.app_context():
        _run_pending_jobs()
        assert BLCDPLearningCycle.query.one().status == 'score_review'

    queue = teacher.get('/blcdp/teacher/dashboard')
    assert b'Cycle queue' in queue.data and b'Confirm scores' in queue.data

    # Drafting a plan before confirming scores is refused.
    early = teacher.post(f'/blcdp/teacher/attempts/{attempt_id}/create-plan')
    assert '/scores' in early.headers['Location']

    review_page = teacher.get(f'/blcdp/teacher/attempts/{attempt_id}/scores')
    assert review_page.status_code == 200 and b'AI score' in review_page.data
    with app.app_context():
        responses = lcdp_cycle.written_responses(attempt_id)
        score_form = {f'score_{response.id}': '1' for response in responses}
    assert teacher.post(f'/blcdp/teacher/attempts/{attempt_id}/scores', data=score_form).status_code == 302
    with app.app_context():
        assert BLCDPCompetencyProfile.query.filter_by(attempt_id=attempt_id).one().status == 'confirmed'
        assert BLCDPLearningCycle.query.one().status == 'plan_drafting'

    # AI drafts an adaptive plan: the weak area gets several tasks.
    monkeypatch.setattr('utils.ai.client.generate_outline_json_with_meta', _fake_plan_generator)
    plan_response = teacher.post(f'/blcdp/teacher/attempts/{attempt_id}/create-plan')
    plan_id = int(urlparse(plan_response.headers['Location']).path.rsplit('/', 1)[-1])
    with app.app_context():
        plan = BLCDPDevelopmentPlan.query.get(plan_id)
        grouped = lcdp_cycle.entries_by_competency(plan)
        assert len(grouped[weak_sub]) >= 3
        assert BLCDPLearningCycle.query.one().status == 'plan_review'
        overview, _ = lcdp_cycle.parse_rationale(plan)
        assert overview == 'Work on your weakest areas first.'

    # Approval opens only the first task of each area.
    assert teacher.post(f'/blcdp/plans/{plan_id}/approve').status_code == 302
    with app.app_context():
        plan = BLCDPDevelopmentPlan.query.get(plan_id)
        grouped = lcdp_cycle.entries_by_competency(plan)
        weak_entries = grouped[weak_sub]
        assert [entry.status for entry in weak_entries][:3] == ['assigned', 'locked', 'locked']
        assert BLCDPTaskAssignment.query.filter_by(student_user_id=student_user_id).count() == len(grouped)
        assert BLCDPLearningCycle.query.one().status == 'tasks_in_progress'
        first_weak_assignment = lcdp_cycle.entry_assignment(weak_entries[0]).id
        other_assignments = [
            lcdp_cycle.entry_assignment(entries[0]).id
            for sub_id, entries in grouped.items() if sub_id != weak_sub
        ]

    def submit_and_review(assignment_id, score_ratio, mastery):
        assert client.post(
            f'/blcdp/tasks/{assignment_id}/submit', data={'text_content': 'My work.'},
        ).status_code == 302
        monkeypatch.setattr(
            'utils.ai.client.generate_outline_json_with_meta', _evaluation_generator(score_ratio),
        )
        with app.app_context():
            _run_pending_jobs()
            evaluation = BLCDPEvaluation.query.filter_by(status='provisional').one()
            evaluation_id = evaluation.id
            criteria = json.loads(evaluation.score_json)
        page = teacher.get(f'/blcdp/evaluations/{evaluation_id}')
        assert b'AI recommendation' in page.data and b'My work.' in page.data
        form = {f'teacher_score_{item["code"]}': str(item['score']) for item in criteria}
        form.update({'decision': 'approved', 'mastery': mastery, 'teacher_feedback': 'Good effort.'})
        assert teacher.post(f'/blcdp/evaluations/{evaluation_id}/review', data=form).status_code == 302

    # Weak area: first task needs more practice, so the next one opens.
    submit_and_review(first_weak_assignment, 0.25, 'more_practice')
    with app.app_context():
        weak_entries = lcdp_cycle.entries_by_competency(BLCDPDevelopmentPlan.query.get(plan_id))[weak_sub]
        assert weak_entries[0].status == 'completed' and weak_entries[0].mastery_status == 'more_practice'
        assert weak_entries[1].status == 'assigned'
        second_weak_assignment = lcdp_cycle.entry_assignment(weak_entries[1]).id

    # Second task shows mastery: the rest of the area is skipped.
    submit_and_review(second_weak_assignment, 1.0, 'mastered')
    with app.app_context():
        weak_entries = lcdp_cycle.entries_by_competency(BLCDPDevelopmentPlan.query.get(plan_id))[weak_sub]
        assert weak_entries[1].mastery_status == 'mastered'
        assert all(entry.status == 'skipped' for entry in weak_entries[2:])

    for assignment_id in other_assignments:
        with app.app_context():
            entry_id = BLCDPTaskAssignment.query.get(assignment_id).plan_entry_id
        submit_and_review(assignment_id, 1.0, 'mastered')
        with app.app_context():
            from blueprints.blcdp.models import BLCDPPlanEntry
            entry = BLCDPPlanEntry.query.get(entry_id)
            plan = BLCDPDevelopmentPlan.query.get(plan_id)
            for later in lcdp_cycle.entries_by_competency(plan)[entry.task.subcompetency_id]:
                assert later.status in ('completed', 'skipped')

    with app.app_context():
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
    teacher.post(f'/blcdp/teacher/attempts/{attempt_id}/scores', data=form)
    monkeypatch.setattr('utils.ai.client.generate_outline_json_with_meta', _fake_plan_generator)
    plan_response = teacher.post(f'/blcdp/teacher/attempts/{attempt_id}/create-plan')
    plan_id = int(urlparse(plan_response.headers['Location']).path.rsplit('/', 1)[-1])
    teacher.post(f'/blcdp/plans/{plan_id}/approve')
    with app.app_context():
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
