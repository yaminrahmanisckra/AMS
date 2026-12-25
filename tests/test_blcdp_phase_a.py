from blueprints.blcdp.models import (
    BLCDPDomain,
    BLCDPFrameworkVersion,
    BLCDPIndicator,
    BLCDPStage,
    BLCDPStageMapping,
    BLCDPSubCompetency,
)
from blueprints.blcdp.seed import seed_phase_a_framework
from extensions import db
from tests.test_lcdp_cycle import _fresh_login_user_per_request  # noqa: F401  (autouse fixture)


def _link_blcdp_teacher_roster(teacher_id, window_id, students):
    from blueprints.class_management.models import ClassStudent, Session

    session = Session(
        year='2025',
        term='BLCDP Test',
        academic_session='2025-26',
        window_id=window_id,
        course_code='BLCDP-TEST',
        course_name='BLCDP Test Roster',
        teacher_id=teacher_id,
    )
    db.session.add(session)
    db.session.flush()
    for student in students:
        db.session.add(ClassStudent(
            student_id=student.student_id,
            name=student.name,
            session_id=session.id,
            teacher_id=teacher_id,
        ))
    db.session.commit()


def test_phase_a_framework_seeds_four_domains(app):
    with app.app_context():
        version = seed_phase_a_framework(window_id=None)

        domains = BLCDPDomain.query.filter_by(
            framework_version_id=version.id,
            is_active=True,
        ).all()
        assert len(domains) == 4
        assert all(domain.is_mvp for domain in domains)


def test_phase_a_framework_is_idempotent(app):
    with app.app_context():
        first = seed_phase_a_framework(window_id=None)
        first_id = first.id
        second = seed_phase_a_framework(window_id=None)

        assert second.id == first_id
        assert BLCDPFrameworkVersion.query.count() == 1
        assert BLCDPStage.query.count() == 4
        assert BLCDPDomain.query.count() == 4
        assert BLCDPSubCompetency.query.count() == 12
        assert BLCDPIndicator.query.count() == 12
        assert BLCDPStageMapping.query.count() == 48


def test_phase_a_framework_view_requires_login(client):
    response = client.get('/blcdp/framework')
    assert response.status_code in (302, 401)


def test_phase_b_diagnostic_seeds_twelve_items(app):
    from blueprints.blcdp.models import BLCDPAssessment, BLCDPAssessmentItem
    from blueprints.blcdp.seed import seed_phase_b_assessment

    with app.app_context():
        assessment = seed_phase_b_assessment(window_id=None)
        assert assessment.status == 'published'
        assert BLCDPAssessment.query.count() == 1
        assert BLCDPAssessmentItem.query.filter_by(
            assessment_id=assessment.id,
            is_active=True,
        ).count() == 12


def test_phase_b_assessment_view_requires_login(client):
    response = client.get('/blcdp/assessments')
    assert response.status_code in (302, 401)


def test_phase_c_task_library_seeds_one_task_per_subcompetency(app):
    from blueprints.blcdp.models import BLCDPSubCompetency, BLCDPTask
    from blueprints.blcdp.seed import seed_phase_c_tasks

    with app.app_context():
        count = seed_phase_c_tasks(window_id=None)
        sub_count = BLCDPSubCompetency.query.filter_by(is_active=True).count()
        assert count == sub_count == 12
        assert BLCDPTask.query.filter_by(status='approved').count() == 12


def test_phase_d_submission_models_are_available(app):
    from blueprints.blcdp.models import BLCDPSubmission, BLCDPSubmissionVersion, BLCDPTaskAssignment

    with app.app_context():
        assert hasattr(BLCDPSubmission, 'versions')
        assert hasattr(BLCDPSubmissionVersion, 'version_number')
        assert hasattr(BLCDPTaskAssignment, 'due_at')


def test_phase_e_seed_creates_one_rubric_per_subcompetency(app):
    from blueprints.blcdp.models import BLCDPSubCompetency, BLCDPRubric
    from blueprints.blcdp.seed import seed_phase_e_rubrics

    with app.app_context():
        count = seed_phase_e_rubrics(window_id=None)
        sub_count = BLCDPSubCompetency.query.filter_by(is_active=True).count()
        assert count == sub_count == 12
        assert BLCDPRubric.query.filter_by(status='approved').count() == 12


def test_phase_f_dashboard_views_require_login(client):
    for path in ('/blcdp/dashboard', '/blcdp/teacher/dashboard'):
        response = client.get(path)
        assert response.status_code in (302, 401)


def test_phase_g_pilot_views_require_login(client):
    response = client.get('/blcdp/pilot')
    assert response.status_code in (302, 401)


def test_phase_h_validation_views_require_login(client):
    response = client.get('/blcdp/validation')
    assert response.status_code in (302, 401)


def test_student_dashboard_shows_blcdp_card(app, client):
    from user_models import User
    from tests.conftest import TEST_PASSWORD, login_client

    with app.app_context():
        user = User(
            username='blcdp_student',
            email='blcdp_student@test.example',
            full_name='BLCDP Student',
            role='student',
        )
        user.set_password(TEST_PASSWORD)
        db.session.add(user)
        db.session.commit()

    login_client(client, 'blcdp_student', role='student', window_id=None)
    response = client.get('/student/dashboard')
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'BLCDP' in html
    assert '/blcdp/dashboard' in html


def test_teacher_dashboard_shows_blcdp_card(client, teacher_user, windows):
    from tests.conftest import login_client

    login_client(client, teacher_user['username'], role='teacher', window_id=windows['w1_id'])
    response = client.get('/')
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'BLCDP' in html
    assert '/blcdp/teacher/dashboard' in html


def test_teacher_can_assign_task_to_individual_student(app, client, teacher_user, windows):
    from blueprints.blcdp.models import BLCDPTask, BLCDPTaskAssignment
    from blueprints.blcdp.seed import seed_phase_c_tasks
    from blueprints.student_management.models import Student
    from tests.conftest import TEST_PASSWORD, login_client
    from user_models import User

    with app.app_context():
        student = Student(student_id='BLCDP-IND-1', name='Individual Student', batch='Batch A')
        user = User(
            username=student.student_id,
            email='blcdp-individual@test.example',
            full_name=student.name,
            role='student',
        )
        user.set_password(TEST_PASSWORD)
        db.session.add_all([student, user])
        db.session.commit()
        _link_blcdp_teacher_roster(teacher_user['teacher_id'], windows['w1_id'], [student])
        seed_phase_c_tasks(window_id=windows['w1_id'])
        task_id = BLCDPTask.query.filter_by(
            window_id=windows['w1_id'],
            status='approved',
        ).first().id
        student_user_id = user.id

    login_client(client, teacher_user['username'], role='teacher', window_id=windows['w1_id'])
    response = client.post('/blcdp/teacher/assign-task', data={
        'target': 'individual',
        'student_user_id': student_user_id,
        'task_id': task_id,
    })

    assert response.status_code == 302
    with app.app_context():
        assignment = BLCDPTaskAssignment.query.filter_by(
            window_id=windows['w1_id'],
            task_id=task_id,
            student_user_id=student_user_id,
        ).one()
        assert assignment.plan_entry_id is None
        assert assignment.assigned_by_user_id == teacher_user['user_id']

    client.post('/blcdp/teacher/assign-task', data={
        'target': 'individual',
        'student_user_id': student_user_id,
        'task_id': task_id,
    })
    with app.app_context():
        assert BLCDPTaskAssignment.query.filter_by(
            window_id=windows['w1_id'],
            task_id=task_id,
            student_user_id=student_user_id,
        ).count() == 1


def test_teacher_can_assign_task_to_a_batch(app, client, teacher_user, windows):
    from blueprints.blcdp.models import BLCDPTask, BLCDPTaskAssignment
    from blueprints.blcdp.seed import seed_phase_c_tasks
    from blueprints.student_management.models import Student
    from tests.conftest import login_client
    from user_models import User

    with app.app_context():
        students = [
            Student(student_id='BLCDP-BATCH-1', name='Batch Student One', batch='Batch B'),
            Student(student_id='BLCDP-BATCH-2', name='Batch Student Two', batch='Batch B'),
            Student(student_id='BLCDP-OTHER-1', name='Other Batch Student', batch='Batch C'),
        ]
        users = [
            User(
                username=student.student_id,
                email=f'{student.student_id.lower()}@test.example',
                full_name=student.name,
                role='student',
                password_hash='test-hash',
            )
            for student in students
        ]
        db.session.add_all(students + users)
        db.session.commit()
        _link_blcdp_teacher_roster(teacher_user['teacher_id'], windows['w1_id'], students)
        seed_phase_c_tasks(window_id=windows['w1_id'])
        task_id = BLCDPTask.query.filter_by(
            window_id=windows['w1_id'],
            status='approved',
        ).first().id

    login_client(client, teacher_user['username'], role='teacher', window_id=windows['w1_id'])
    response = client.post('/blcdp/teacher/assign-task', data={
        'target': 'cohort',
        'batch': 'Batch B',
        'task_id': task_id,
    })

    assert response.status_code == 302
    with app.app_context():
        assignments = BLCDPTaskAssignment.query.filter_by(
            window_id=windows['w1_id'],
            task_id=task_id,
        ).all()
        assert {assignment.student.username for assignment in assignments} == {
            'BLCDP-BATCH-1',
            'BLCDP-BATCH-2',
        }


def test_teacher_can_assign_diagnostic_test_to_a_batch(app, client, teacher_user, windows):
    from blueprints.blcdp.models import BLCDPAssessment, BLCDPDiagnosticAssignment
    from blueprints.blcdp.seed import seed_phase_b_assessment
    from blueprints.student_management.models import Student
    from tests.conftest import login_client
    from user_models import User

    with app.app_context():
        students = [
            Student(student_id='BLCDP-TEST-B1', name='Test Batch One', batch='Test Batch'),
            Student(student_id='BLCDP-TEST-B2', name='Test Batch Two', batch='Test Batch'),
            Student(student_id='BLCDP-TEST-C1', name='Other Test Batch', batch='Other Batch'),
        ]
        users = [
            User(
                username=student.student_id,
                email=f'{student.student_id.lower()}@test.example',
                full_name=student.name,
                role='student',
                password_hash='test-hash',
            )
            for student in students
        ]
        db.session.add_all(students + users)
        db.session.commit()
        _link_blcdp_teacher_roster(teacher_user['teacher_id'], windows['w1_id'], students)
        assessment = seed_phase_b_assessment(window_id=windows['w1_id'])
        assessment_id = assessment.id

    login_client(client, teacher_user['username'], role='teacher', window_id=windows['w1_id'])
    response = client.post('/blcdp/teacher/assign-assessment', data={
        'target': 'cohort',
        'batch': 'Test Batch',
        'assessment_id': assessment_id,
    })

    assert response.status_code == 302
    with app.app_context():
        assignments = BLCDPDiagnosticAssignment.query.filter_by(
            window_id=windows['w1_id'],
            assessment_id=assessment_id,
        ).all()
        assert {assignment.student.username for assignment in assignments} == {
            'BLCDP-TEST-B1',
            'BLCDP-TEST-B2',
        }


def test_assigned_test_result_generates_teacher_reviewable_task_plan(
    app,
    client,
    teacher_user,
    windows,
    monkeypatch,
):
    import json
    from urllib.parse import urlparse

    from blueprints.blcdp.models import (
        BLCDPAssessmentItem,
        BLCDPAssessmentResponse,
        BLCDPCompetencyProfile,
        BLCDPDiagnosticAssignment,
        BLCDPDevelopmentPlan,
        BLCDPTaskAssignment,
    )
    from blueprints.blcdp.seed import seed_phase_b_assessment
    from blueprints.student_management.models import Student
    from tests.conftest import TEST_PASSWORD, login_client
    from user_models import User

    with app.app_context():
        student = Student(student_id='BLCDP-TEST-RESULT', name='Test Result Student', batch='Result Batch')
        user = User(
            username=student.student_id,
            email='blcdp-test-result@test.example',
            full_name=student.name,
            role='student',
        )
        user.set_password(TEST_PASSWORD)
        db.session.add_all([student, user])
        db.session.commit()
        _link_blcdp_teacher_roster(teacher_user['teacher_id'], windows['w1_id'], [student])
        assessment = seed_phase_b_assessment(window_id=windows['w1_id'])
        assessment_id = assessment.id
        student_user_id = user.id

    teacher_client = app.test_client()
    login_client(teacher_client, teacher_user['username'], role='teacher', window_id=windows['w1_id'])
    assign_response = teacher_client.post('/blcdp/teacher/assign-assessment', data={
        'target': 'individual',
        'student_user_id': student_user_id,
        'assessment_id': assessment_id,
        'clipboard_allowed': '0',
    })
    assert assign_response.status_code == 302

    login_client(client, 'BLCDP-TEST-RESULT', role='student', window_id=windows['w1_id'])
    assigned_tests_response = client.get('/blcdp/assessments')
    assert assigned_tests_response.status_code == 200
    assert b'Tests assigned by your teacher' in assigned_tests_response.data
    dashboard_response = client.get('/blcdp/dashboard')
    assert dashboard_response.status_code == 200
    assert b'Tests assigned by your teacher' in dashboard_response.data
    assert b'BLCDP Initial MVP Diagnostic' in dashboard_response.data
    assert b'Take test' in dashboard_response.data
    start_response = client.post(f'/blcdp/assessments/{assessment_id}/start')
    attempt_id = int(urlparse(start_response.headers['Location']).path.rsplit('/', 1)[-1])
    take_response = client.get(start_response.headers['Location'])
    assert take_response.status_code == 200
    assert b'blocked in answer fields' in take_response.data

    with app.app_context():
        items = BLCDPAssessmentItem.query.filter_by(
            assessment_id=assessment_id,
            is_active=True,
        ).all()
        answers = {}
        short_text_item_id = None
        for item in items:
            if item.item_type == 'multiple_choice':
                answers[f'item_{item.id}'] = item.correct_answer
            elif item.item_type == 'short_text':
                answers[f'text_{item.id}'] = 'A specific response with supporting evidence.'
                if short_text_item_id is None:
                    short_text_item_id = item.id

        diagnostic_assignment_id = BLCDPDiagnosticAssignment.query.one().id

    autosave_response = client.post(
        f'/blcdp/attempts/{attempt_id}/autosave',
        json={
            'item_id': short_text_item_id,
            'response_text': 'A live draft the teacher can review.',
            'paste_events': 1,
        },
    )
    assert autosave_response.status_code == 200
    live_monitor = teacher_client.get(
        f'/blcdp/teacher/diagnostic-assignments/{diagnostic_assignment_id}/monitor',
    )
    assert live_monitor.status_code == 200, live_monitor.headers.get('Location')
    assert b'A live draft the teacher can review.' in live_monitor.data
    assert b'Paste events reported for this answer: 1' in live_monitor.data

    submit_response = client.post(f'/blcdp/attempts/{attempt_id}/submit', data=answers)
    assert submit_response.status_code == 302

    with app.app_context():
        diagnostic_assignment = BLCDPDiagnosticAssignment.query.one()
        assert diagnostic_assignment.status == 'completed'
        assert diagnostic_assignment.attempt_id == attempt_id
        response = BLCDPAssessmentResponse.query.filter_by(
            attempt_id=attempt_id,
            item_id=short_text_item_id,
        ).one()
        evidence = json.loads(response.evidence_json)
        assert evidence['paste_events'] == 1
        assert evidence['clipboard_allowed'] is False

    result_response = teacher_client.get(f'/blcdp/attempts/{attempt_id}/report')
    assert result_response.status_code == 200
    # Written answers must be confirmed before the plan can be drafted.
    assert b'Confirm scores' in result_response.data

    from blueprints.blcdp import cycle as lcdp_cycle
    from tests.test_lcdp_cycle import _fake_plan_generator

    with app.app_context():
        score_form = {
            # Weak written answers give the plan development priorities.
            f'score_{response.id}': '0' for response in lcdp_cycle.written_responses(attempt_id)
        }
    assert teacher_client.post(
        f'/blcdp/teacher/attempts/{attempt_id}/scores', data=score_form,
    ).status_code == 302
    result_response = teacher_client.get(f'/blcdp/attempts/{attempt_id}/report')
    assert b'Generate AI task plan for teacher review' in result_response.data
    monkeypatch.setattr('utils.ai.client.generate_outline_json_with_meta', _fake_plan_generator)

    plan_response = teacher_client.post(f'/blcdp/teacher/attempts/{attempt_id}/create-plan')
    assert plan_response.status_code == 302
    plan_id = int(urlparse(plan_response.headers['Location']).path.rsplit('/', 1)[-1])
    with app.app_context():
        plan = BLCDPDevelopmentPlan.query.get(plan_id)
        assert plan.status == 'proposed'
        assert len(plan.entries) > 0
        assert all(entry.task.student_user_id == student_user_id for entry in plan.entries)
        assert all(entry.task.status == 'draft' for entry in plan.entries)
    hidden_plan = client.get(f'/blcdp/plans/{plan_id}')
    assert hidden_plan.status_code == 302

    approve_response = teacher_client.post(f'/blcdp/plans/{plan_id}/approve')
    assert approve_response.status_code == 302
    with app.app_context():
        assert BLCDPTaskAssignment.query.filter_by(
            window_id=windows['w1_id'],
            student_user_id=student_user_id,
        ).count() > 0
        plan = BLCDPDevelopmentPlan.query.get(plan_id)
        assert all(entry.task.status == 'approved' for entry in plan.entries)
    visible_plan = client.get(f'/blcdp/plans/{plan_id}')
    assert visible_plan.status_code == 200


def test_ai_diagnostic_drafts_are_individual_reviewed_and_student_scoped(
    app,
    client,
    teacher_user,
    windows,
    monkeypatch,
):
    import json

    from blueprints.blcdp.models import (
        BLCDPAssessment,
        BLCDPAssessmentItem,
        BLCDPDiagnosticAssignment,
        BLCDPStage,
        BLCDPSubCompetency,
    )
    from blueprints.blcdp.seed import seed_phase_b_assessment
    from blueprints.student_management.models import Student
    from tests.conftest import TEST_PASSWORD, login_client
    from user_models import User

    with app.app_context():
        students = [
            Student(student_id='BLCDP-AI-1', name='AI Test One', batch='AI Test Batch'),
            Student(student_id='BLCDP-AI-2', name='AI Test Two', batch='AI Test Batch'),
        ]
        users = [
            User(
                username=student.student_id,
                email=f'{student.student_id.lower()}@test.example',
                full_name=student.name,
                role='student',
            )
            for student in students
        ]
        for user in users:
            user.set_password(TEST_PASSWORD)
        db.session.add_all(students + users)
        db.session.commit()
        _link_blcdp_teacher_roster(teacher_user['teacher_id'], windows['w1_id'], students)
        from blueprints.blcdp import guideline
        from blueprints.blcdp.seed import seed_law_framework

        law = seed_law_framework(window_id=windows['w1_id'])
        selected_stage = BLCDPStage.query.filter_by(
            framework_version_id=law.id,
            is_active=True,
        ).order_by(BLCDPStage.sort_order.desc()).first()
        # A level tests only its own skills.
        subcompetency_codes = list(guideline.LEVEL_PROFILE[selected_stage.code]['skills'])
        assert BLCDPSubCompetency.query.filter(
            BLCDPSubCompetency.framework_version_id == law.id,
            BLCDPSubCompetency.code.in_(subcompetency_codes),
        ).count() == len(subcompetency_codes)
        selected_stage_id = selected_stage.id
        selected_stage_name = selected_stage.name
        user_ids = [user.id for user in users]

    teacher_client = app.test_client()
    login_client(teacher_client, teacher_user['username'], role='teacher', window_id=windows['w1_id'])
    queue_response = teacher_client.post('/blcdp/teacher/assign-assessment', data={
        'test_mode': 'ai_personalized',
        'target': 'selected',
        'student_user_ids': user_ids,
        'stage_id': selected_stage_id,
    })
    assert queue_response.status_code == 302
    with app.app_context():
        assignments = BLCDPDiagnosticAssignment.query.filter(
            BLCDPDiagnosticAssignment.student_user_id.in_(user_ids),
        ).order_by(BLCDPDiagnosticAssignment.student_user_id.asc()).all()
        assert len(assignments) == 2
        assert all(item.status == 'pending_generation' for item in assignments)
        assignment_ids = [item.id for item in assignments]
        assessment_ids = [item.assessment_id for item in assignments]
        assert all(item.assessment.stage_id == selected_stage_id for item in assignments)

    calls = []

    def fake_generate(_system_prompt, user_prompt, **_kwargs):
        calls.append(user_prompt)
        call_number = len(calls)
        items = []
        for index, code in enumerate(subcompetency_codes):
            items.append({
                'subcompetency_code': code,
                'role': 'quick',
                'item_type': 'multiple_choice',
                'bloom_level': 'analyze',
                'prompt': f'Question {index} in draft {call_number}.',
                'options': [f'Choice {key}' for key in ('A', 'B', 'C', 'D')],
                'correct_answer': 'A',
            })
            items.append({
                'subcompetency_code': code,
                'role': 'applied',
                'item_type': 'short_text',
                'bloom_level': 'evaluate',
                'action_verb': 'Evaluate',
                'answer_structure': 'creac',
                'prompt': f'Evaluate the problem {index} in draft {call_number}.',
                'teacher_review_guidance': 'Check each CREAC part.',
                'model_answer_outline': ['Conclusion first', 'Rule', 'Explanation', 'Application'],
            })
        return {
            'text': json.dumps({
                'title': f'Individual AI diagnostic {call_number}',
                'instructions': 'Answer each item carefully.',
                'items': items,
            }),
            'provider': 'test-provider',
            'model_name': 'test-model',
        }

    monkeypatch.setattr('utils.ai.client.generate_outline_json_with_meta', fake_generate)
    for assignment_id in assignment_ids:
        generation_response = teacher_client.post(
            f'/blcdp/teacher/diagnostic-assignments/{assignment_id}/generate',
        )
        assert generation_response.status_code == 302
        with app.app_context():
            assignment = BLCDPDiagnosticAssignment.query.get(assignment_id)
            assert assignment.status == 'review'
            assert assignment.assessment.status == 'draft'
            assert BLCDPAssessmentItem.query.filter_by(
                assessment_id=assignment.assessment_id,
                is_active=True,
            ).count() == 2 * len(subcompetency_codes)

    assert len(calls) == 2
    assert 'CREAC' in calls[0] and 'Bloom levels analyze, evaluate, create' in calls[0]
    assert calls[0] != calls[1]
    assert all(f'Target educational level: {selected_stage_name}' in prompt for prompt in calls)
    with app.app_context():
        titles = [BLCDPAssessment.query.get(item).title for item in assessment_ids]
        assert titles == ['Individual AI diagnostic 1', 'Individual AI diagnostic 2']

    login_client(client, 'BLCDP-AI-1', role='student', window_id=windows['w1_id'])
    before_approval = client.get('/blcdp/assessments')
    assert b'Individual AI diagnostic' not in before_approval.data
    denied_start = client.post(f'/blcdp/assessments/{assessment_ids[0]}/start')
    assert '/blcdp/assessments' in denied_start.headers['Location']

    review_response = teacher_client.get(
        f'/blcdp/teacher/diagnostic-assignments/{assignment_ids[0]}/review',
    )
    assert review_response.status_code == 200
    approve_response = teacher_client.post(
        f'/blcdp/teacher/diagnostic-assignments/{assignment_ids[0]}/review',
    )
    assert approve_response.status_code == 302
    with app.app_context():
        approved = BLCDPDiagnosticAssignment.query.get(assignment_ids[0])
        assert approved.status == 'assigned'
        assert approved.assessment.status == 'published'

    visible_test = client.get('/blcdp/assessments')
    assert b'Individual AI diagnostic 1' in visible_test.data
    started = client.post(f'/blcdp/assessments/{assessment_ids[0]}/start')
    assert '/blcdp/attempts/' in started.headers['Location']
    denied_other_student = client.post(f'/blcdp/assessments/{assessment_ids[1]}/start')
    assert '/blcdp/assessments' in denied_other_student.headers['Location']
