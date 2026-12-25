"""LCDP v3: level-specific legal skills and the law discipline Answer Guideline."""
import json
import re
from urllib.parse import urlparse

import pytest
from flask import g
from flask.testing import FlaskClient

from blueprints.blcdp import cycle as lcdp_cycle
from blueprints.blcdp import guideline
from extensions import db


@pytest.fixture(autouse=True)
def _fresh_login_user_per_request(monkeypatch):
    original_open = FlaskClient.open

    def open_without_cached_user(self, *args, **kwargs):
        g.pop('_login_user', None)
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(FlaskClient, 'open', open_without_cached_user)


# ---------------------------------------------------------------------------
# Guideline data and framework seed
# ---------------------------------------------------------------------------

def test_every_level_uses_known_skills_structures_and_bloom_levels():
    for code, profile in guideline.LEVEL_PROFILE.items():
        assert 8 <= len(profile['skills']) <= 9, code
        assert set(profile['skills']) <= set(guideline.SKILLS)
        assert set(profile['structures']) <= set(guideline.STRUCTURES)
        assert all(level in guideline.BLOOM_ORDER for level in profile['bloom'])
        for skill in profile['skills']:
            assert guideline.structure_for(skill, code) in profile['structures']
    # Legal problem solving starts at foundation; critical argument only at advanced.
    assert not any(s.startswith('problem_solving.') for s in guideline.LEVEL_PROFILE['pre_law']['skills'])
    assert 'problem_solving.issue_spotting' in guideline.LEVEL_PROFILE['foundation']['skills']
    assert 'critical_analysis.creac_reasoning' in guideline.LEVEL_PROFILE['advanced']['skills']
    assert guideline.structure_for('problem_solving.application', 'advanced') == 'creac'
    assert guideline.structure_for('writing.argument_structure', 'pre_law') == 'general'


def test_irac_rubric_weights_application_most():
    criteria = {code: maximum for code, _title, _desc, maximum in guideline.rubric_for('irac')}
    assert list(criteria) == ['issue', 'rule', 'application', 'conclusion', 'authority']
    assert criteria['application'] == max(criteria.values())
    assert 'Retelling the facts' in guideline.rubric_for('irac')[2][2]


def test_law_framework_seed_is_idempotent_and_maps_each_level(app):
    from blueprints.blcdp.models import BLCDPStage, BLCDPStageMapping, BLCDPSubCompetency
    from blueprints.blcdp.seed import seed_law_framework

    with app.app_context():
        first = seed_law_framework(window_id=None)
        second = seed_law_framework(window_id=None)
        assert first.id == second.id and first.version == guideline.LAW_FRAMEWORK_VERSION
        assert BLCDPSubCompetency.query.filter_by(framework_version_id=first.id).count() == len(guideline.SKILLS)
        for stage in BLCDPStage.query.filter_by(framework_version_id=first.id).all():
            mapped = {
                m.subcompetency_id for m in BLCDPStageMapping.query.filter_by(stage_id=stage.id).all()
            }
            codes = {BLCDPSubCompetency.query.get(sub_id).code for sub_id in mapped}
            assert codes == set(guideline.LEVEL_PROFILE[stage.code]['skills'])


# ---------------------------------------------------------------------------
# Diagnostic: two items per skill
# ---------------------------------------------------------------------------

def _law_items(codes, structure='irac'):
    items = []
    for code in codes:
        items.append({
            'subcompetency_code': code, 'role': 'quick', 'item_type': 'multiple_choice',
            'bloom_level': 'understand', 'prompt': f'Which rule applies to {code}?',
            'options': ['One', 'Two', 'Three', 'Four'], 'correct_answer': 'B',
        })
        items.append({
            'subcompetency_code': code, 'role': 'applied', 'item_type': 'short_text',
            'bloom_level': 'apply', 'action_verb': 'Apply', 'answer_structure': structure,
            'prompt': f'Apply the rule in {code} to these facts.',
            'teacher_review_guidance': 'Check every part.', 'model_answer_outline': 'Issue; rule; application.',
        })
    return items


def test_law_diagnostic_validator_needs_two_items_per_skill():
    from blueprints.blcdp.routes import _validate_ai_law_diagnostic

    skills = {'problem_solving.issue_spotting': 'irac', 'legal_knowledge.legal_concepts': 'general'}
    payload = {'title': 'T', 'instructions': 'I', 'items': _law_items(skills)}
    result = _validate_ai_law_diagnostic(payload, skills, 'foundation')
    roles = [json.loads(item['rubric_json'])['role'] for item in result['items']]
    assert roles == ['quick', 'quick', 'applied', 'applied']
    assert [item['max_score'] for item in result['items']] == [1, 1, 4, 4]
    applied = json.loads(result['items'][2]['rubric_json'])
    assert applied['answer_structure'] == 'irac' and applied['action_verb'] == 'Apply'

    one_each = {'title': 'T', 'instructions': 'I', 'items': _law_items(skills)[::2]}
    with pytest.raises(ValueError):
        _validate_ai_law_diagnostic(one_each, skills, 'foundation')
    two_quick = _law_items(skills)
    two_quick[1]['role'] = 'quick'
    with pytest.raises(ValueError):
        _validate_ai_law_diagnostic({'title': 'T', 'instructions': 'I', 'items': two_quick}, skills, 'foundation')

    # An unknown structure falls back to the skill's structure at this level.
    odd = _law_items(skills, structure='poem')
    result = _validate_ai_law_diagnostic({'title': 'T', 'instructions': 'I', 'items': odd}, skills, 'foundation')
    assert json.loads(result['items'][3]['rubric_json'])['answer_structure'] == 'general'


def test_scoring_guidance_names_the_structure_parts():
    from types import SimpleNamespace

    from blueprints.blcdp.routes import _diagnostic_rubric_text

    item = SimpleNamespace(rubric_json=json.dumps({'role': 'applied', 'answer_structure': 'irac'}))
    text = _diagnostic_rubric_text(item)
    assert 'IRAC' in text and 'Application / analysis' in text and 'weakest or missing' in text


def test_plan_validator_keeps_guideline_fields():
    allocation = [{'subcompetency_code': 'a', 'min_tasks': 1, 'max_tasks': 1}]
    payload = {'overview': 'Go.', 'tasks': [{
        'subcompetency_code': 'a', 'title': 'T', 'instructions': 'I', 'learning_objective': 'L',
        'difficulty': 'foundation', 'estimated_minutes': 20, 'reason': 'R',
        'bloom_level': 'apply', 'answer_structure': 'irac', 'action_verb': 'Apply',
    }]}
    _overview, grouped = lcdp_cycle.validate_ai_plan(payload, allocation, lambda value: [])
    task = grouped['a'][0]
    assert (task['bloom_level'], task['answer_structure'], task['action_verb']) == ('apply', 'irac', 'Apply')
    payload['tasks'][0].update(bloom_level='genius', answer_structure='poem')
    _overview, grouped = lcdp_cycle.validate_ai_plan(payload, allocation, lambda value: [])
    assert grouped['a'][0]['bloom_level'] is None and grouped['a'][0]['answer_structure'] is None


# ---------------------------------------------------------------------------
# End to end: foundation level -> 2-item test -> guideline plan -> IRAC task feedback
# ---------------------------------------------------------------------------

class LawFakeAI:
    def __init__(self):
        self.calls = []

    def __call__(self, system_prompt, user_prompt, **_kwargs):
        self.calls.append(user_prompt)
        if 'Skills: [' in user_prompt:
            codes = [row['subcompetency_code'] for row in json.loads(
                re.search(r'Skills: (\[.*?\])\n', user_prompt, re.S).group(1))]
            payload = {'title': 'Foundation diagnostic', 'instructions': 'Answer all.', 'items': _law_items(codes)}
        elif 'item_id: ' in user_prompt:
            ids = [int(value) for value in re.findall(r'item_id: (\d+)', user_prompt)]
            payload = {'items': [{'item_id': i, 'score': 1, 'note': 'Application retells facts.'} for i in ids],
                       'confidence': 'high'}
        elif 'Previous task:' in user_prompt:
            code = re.search(r'Competency: (\S+)', user_prompt).group(1)
            payload = {
                'subcompetency_code': code, 'title': 'New facts', 'learning_objective': 'Transfer.',
                'instructions': 'Apply IRAC to these new facts.', 'difficulty': 'advanced',
                'estimated_minutes': 20, 'reason': 'Check transfer.', 'resources': [],
            }
        elif 'Competencies: [' in user_prompt:
            rows = json.loads(re.search(r'Competencies: (\[.*\])', user_prompt, re.S).group(1))
            tasks = []
            for row in rows:
                for step in range(int(str(row['number_of_tasks']).split(' ')[0])):
                    tasks.append({
                        'subcompetency_code': row['subcompetency_code'], 'title': f'Step {step + 1}',
                        'learning_objective': 'Build the skill.', 'instructions': 'Solve this problem.',
                        'difficulty': ['foundation', 'developing', 'advanced', 'advanced'][step],
                        'estimated_minutes': 20, 'reason': 'Weak in diagnosis.',
                        'bloom_level': ['understand', 'apply', 'apply', 'analyze'][step],
                        'action_verb': 'Apply', 'answer_structure': row['answer_structure'],
                    })
            payload = {'overview': 'Start with the basics.', 'tasks': tasks}
        else:
            criteria = [
                {'code': code, 'score': int(maximum), 'evidence': 'e', 'deficiency': 'd', 'recommended_action': 'r'}
                for code, maximum in re.findall(r'- (\S+): .*?\(0–(\d+)\)', user_prompt)
            ]
            payload = {'criteria': criteria, 'feedback': {'strengths': 's'}, 'confidence': 'high'}
        return {'text': json.dumps(payload), 'provider': 'test-provider', 'model_name': 'test-model'}


def test_foundation_round_follows_the_answer_guideline(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import (
        BLCDPAssessmentItem,
        BLCDPCompetencyProfile,
        BLCDPDevelopmentPlan,
        BLCDPDiagnosticAssignment,
        BLCDPEvaluation,
        BLCDPEvaluationJob,
        BLCDPRubricCriterion,
        BLCDPStage,
    )
    from blueprints.blcdp.routes import _claim_and_execute_ai_job
    from blueprints.blcdp.seed import seed_law_framework
    from blueprints.student_management.models import Student
    from tests.conftest import TEST_PASSWORD, login_client
    from tests.test_blcdp_phase_a import _link_blcdp_teacher_roster
    from user_models import User

    w1 = windows['w1_id']
    with app.app_context():
        student = Student(student_id='LCDP-LAW-1', name='Law Student', batch='Law Batch')
        user = User(username=student.student_id, email='lcdp-law@test.example', full_name=student.name, role='student')
        user.set_password(TEST_PASSWORD)
        db.session.add_all([student, user])
        db.session.commit()
        _link_blcdp_teacher_roster(teacher_user['teacher_id'], w1, [student])
        law = seed_law_framework(window_id=w1)
        stage_id = BLCDPStage.query.filter_by(framework_version_id=law.id, code='foundation').one().id
        student_user_id = user.id
    foundation_skills = list(guideline.LEVEL_PROFILE['foundation']['skills'])

    ai = LawFakeAI()
    monkeypatch.setattr('utils.ai.client.generate_outline_json_with_meta', ai)
    monkeypatch.setattr(lcdp_cycle, 'SAMPLE_RATE', 0.0)
    teacher = app.test_client()
    login_client(teacher, teacher_user['username'], role='teacher', window_id=w1)

    # The assign page explains what each level tests.
    page = teacher.get('/blcdp/teacher/assign-assessment').data.decode()
    assert 'Issue spotting' in page and 'IRAC' in page and 'data-stage-profile' in page

    assert teacher.post('/blcdp/teacher/assign-assessment', data={
        'test_mode': 'ai_personalized', 'target': 'individual',
        'student_user_id': student_user_id, 'stage_id': stage_id,
    }).status_code == 302
    with app.app_context():
        assignment = BLCDPDiagnosticAssignment.query.filter_by(student_user_id=student_user_id).one()
        assignment_id, assessment_id = assignment.id, assignment.assessment_id
    assert teacher.post(f'/blcdp/teacher/diagnostic-assignments/{assignment_id}/generate').status_code == 302
    assert 'Answer Guideline' in ai.calls[-1] and 'IRAC' in ai.calls[-1]
    with app.app_context():
        items = BLCDPAssessmentItem.query.filter_by(assessment_id=assessment_id).all()
        assert BLCDPDiagnosticAssignment.query.get(assignment_id).generation_error is None
        assert len(items) == 2 * len(foundation_skills)
    assert teacher.post(f'/blcdp/teacher/diagnostic-assignments/{assignment_id}/review').status_code == 302

    # Student: applied answers weak (1 of 4); quick checks right except in problem solving.
    login_client(client, 'LCDP-LAW-1', role='student', window_id=w1)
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

    with app.app_context():
        for job in BLCDPEvaluationJob.query.filter_by(status='pending').all():
            _claim_and_execute_ai_job(job.id)
        profile = BLCDPCompetencyProfile.query.filter_by(attempt_id=attempt_id).one()
        priorities = json.loads(profile.development_priorities_json)
        reached = {row['subcompetency_code']: row['bloom_reached'] for row in priorities}
        assert reached['problem_solving.issue_spotting'] == 'basics_not_secure'
        assert reached['legal_knowledge.legal_concepts'] == 'knows_but_cannot_apply'
        plan = BLCDPDevelopmentPlan.query.filter_by(source_attempt_id=attempt_id).one()
        plan_id = plan.id
        assert plan.status == 'approved'
        tasks = [entry.task for entry in plan.entries]
        assert all(task.answer_structure in guideline.STRUCTURES and task.bloom_level for task in tasks)
        irac_task = next(task for task in tasks if task.answer_structure == 'irac')
        irac_sub_id = irac_task.subcompetency_id
    plan_prompt = next(call for call in ai.calls if 'Competencies: [' in call)
    assert 'knows the basics but cannot yet apply them' in plan_prompt and 'bloom_level' in plan_prompt

    with app.app_context():
        plan = BLCDPDevelopmentPlan.query.get(plan_id)
        entry = next(e for e in lcdp_cycle.entries_by_competency(plan)[irac_sub_id] if e.status == 'assigned')
        task_assignment_id = lcdp_cycle.entry_assignment(entry).id

    # The task page shows the IRAC checklist; feedback is scored on the IRAC parts.
    task_page = client.get(f'/blcdp/tasks/{task_assignment_id}').data.decode()
    assert 'What a good answer contains' in task_page and 'Application / analysis' in task_page
    assert client.post(f'/blcdp/tasks/{task_assignment_id}/submit',
                       data={'text_content': 'Issue... Rule... Application... Conclusion.'}).status_code == 302
    with app.app_context():
        for job in BLCDPEvaluationJob.query.filter_by(status='pending').all():
            _claim_and_execute_ai_job(job.id)
        evaluation = BLCDPEvaluation.query.one()
        codes = {c.code for c in BLCDPRubricCriterion.query.filter_by(rubric_id=evaluation.rubric_id).all()}
        assert codes == {'issue', 'rule', 'application', 'conclusion', 'authority'}
        assert evaluation.status == 'ai_applied'
        check = next(e.task for e in lcdp_cycle.entries_by_competency(BLCDPDevelopmentPlan.query.get(plan_id))[irac_sub_id]
                     if lcdp_cycle.is_check_task(e.task))
        assert check.answer_structure == 'irac'
    evaluation_prompt = next(call for call in ai.calls if 'Approved rubric version' in call)
    assert 'Answer Guideline 3.2.1' in evaluation_prompt
    # A strong answer opens a mastery check in the same structure, on new facts.
    assert 'MASTERY CHECK' in ai.calls[-1] and 'IRAC' in ai.calls[-1]

    # The framework page shows the level x skill matrix.
    framework_page = teacher.get('/blcdp/framework').data.decode()
    assert 'Which skills each level tests' in framework_page and 'Issue spotting' in framework_page


def test_core_skills_are_kept_first_when_the_plan_is_over_the_cap():
    priorities = [
        {'subcompetency_code': code, 'completion_ratio': 0.2}
        for code in ('reading.inference', 'reasoning.deductive', 'writing.academic_writing',
                     'writing.argument_structure', 'legal_knowledge.legal_concepts',
                     'problem_solving.issue_spotting')
    ]
    core = {'legal_knowledge.legal_concepts', 'problem_solving.issue_spotting'}
    kept = [row['subcompetency_code'] for row in lcdp_cycle.allocate_plan_budget(priorities, core_codes=core)]
    assert kept[:2] == ['legal_knowledge.legal_concepts', 'problem_solving.issue_spotting']
