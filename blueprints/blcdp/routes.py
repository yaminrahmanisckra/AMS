import json
import math
import re
import uuid
import time
from datetime import datetime, timedelta
from io import BytesIO

import click
from flask import abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import login_required, current_user
from sqlalchemy import or_

from extensions import db
from utils.audit import write_audit
from utils.window_utils import get_session_window_id
from role_utils import parse_roles

from . import blcdp_bp
from .models import (
    BLCDPDomain,
    BLCDPAssessment,
    BLCDPAssessmentAttempt,
    BLCDPDiagnosticAssignment,
    BLCDPAssessmentItem,
    BLCDPAssessmentResponse,
    BLCDPCompetencyEvidence,
    BLCDPCompetencyProfile,
    BLCDPFrameworkVersion,
    BLCDPStage,
    BLCDPStageMapping,
    BLCDPSubCompetency,
    BLCDPTask,
    BLCDPDevelopmentPlan,
    BLCDPPlanEntry,
    BLCDPTaskAssignment,
    BLCDPSubmission,
    BLCDPSubmissionVersion,
    BLCDPRubric,
    BLCDPRubricCriterion,
    BLCDPEvaluationJob,
    BLCDPEvaluation,
    BLCDPPilot,
    BLCDPPilotParticipant,
    BLCDPValidationStudy,
    BLCDPFairnessEvent,
    BLCDPExpansionGate,
    BLCDPMessage,
    BLCDPLearningCycle,
    BLCDPTutorMessage,
)
from . import cycle as lcdp_cycle
from . import deletion as lcdp_deletion
from . import bands as lcdp_bands
from . import report_data as lcdp_report_data
from . import report_pdf as lcdp_report_pdf
from . import guideline as lcdp_guideline
from . import progression as lcdp_progression
from .seed import (
    rubric_for_task,
    seed_law_framework,
    seed_phase_b_assessment,
    seed_phase_c_tasks,
    seed_phase_e_rubrics,
)
from user_models import User


def _blcdp_teacher_allowed():
    # BLCDP access is a capability of the account's assigned roles. Do not
    # rely on the session's active display role, which can change between
    # requests while a teacher works across multiple browser sessions.
    roles = set(parse_roles(current_user.role))
    return bool(roles & {'admin', 'head', 'dean', 'teacher'})


@blcdp_bp.context_processor
def _lcdp_back_link():
    """Default back target for LCDP pages: the learner's journey or the teacher's cycle queue."""
    from flask import session

    if not current_user.is_authenticated:
        return {'lcdp_back': {'url': url_for('auth.login'), 'label': 'Back'}}
    if session.get('active_role') != 'student' and _blcdp_teacher_allowed():
        return {'lcdp_back': {'url': url_for('blcdp.teacher_dashboard'), 'label': 'Back to cycle queue'}}
    return {'lcdp_back': {'url': url_for('blcdp.student_dashboard'), 'label': 'Back to my journey'}}


def _blcdp_teacher_student_ids():
    """Return the students linked to this teacher's active class sessions.

    Academic and platform leads retain tenant-wide access. A regular teacher
    must have a linked teacher record and class roster membership.
    """
    roles = set(parse_roles(current_user.role))
    if roles & {'admin', 'head', 'dean'}:
        return None
    teacher_id = getattr(current_user, 'teacher_id', None)
    if not teacher_id:
        return set()

    from blueprints.class_management.models import ClassStudent, Session
    from blueprints.student_management.models import Student

    window_id = get_session_window_id()
    student_ids = {
        student_id
        for (student_id,) in (
            db.session.query(ClassStudent.student_id)
            .join(Session, Session.id == ClassStudent.session_id)
            .filter(
                ClassStudent.teacher_id == teacher_id,
                Session.teacher_id == teacher_id,
                or_(Session.window_id == window_id, Session.window_id.is_(None)),
            )
            .distinct()
            .all()
        )
    }
    roster_user_ids = {
        user_id
        for (user_id,) in (
            db.session.query(User.id)
            .join(Student, User.username == Student.student_id)
            .filter(Student.student_id.in_(student_ids))
            .all()
        )
    }
    directly_assigned_user_ids = {
        user_id
        for query in (
            db.session.query(BLCDPDiagnosticAssignment.student_user_id).filter(
                BLCDPDiagnosticAssignment.assigned_by_user_id == current_user.id,
                or_(BLCDPDiagnosticAssignment.window_id == window_id, BLCDPDiagnosticAssignment.window_id.is_(None)),
            ),
            db.session.query(BLCDPTaskAssignment.student_user_id).filter(
                BLCDPTaskAssignment.assigned_by_user_id == current_user.id,
                or_(BLCDPTaskAssignment.window_id == window_id, BLCDPTaskAssignment.window_id.is_(None)),
            ),
        )
        for (user_id,) in query.all()
    }
    return roster_user_ids | directly_assigned_user_ids


def _blcdp_teacher_can_access_student(student_user_id):
    scope = _blcdp_teacher_student_ids()
    return scope is None or student_user_id in scope


def _blcdp_expansion_is_approved(target, window_id):
    framework = BLCDPFrameworkVersion.query.filter(
        BLCDPFrameworkVersion.status == 'published',
        or_(BLCDPFrameworkVersion.window_id == window_id, BLCDPFrameworkVersion.window_id.is_(None)),
    ).order_by(BLCDPFrameworkVersion.published_at.desc(), BLCDPFrameworkVersion.id.desc()).first()
    if framework is None:
        return False
    return BLCDPExpansionGate.query.filter_by(
        window_id=window_id,
        framework_version_id=framework.id,
        target=target,
        gate_status='approved',
    ).first() is not None


def _blcdp_evaluation_student_id(evaluation):
    version = BLCDPSubmissionVersion.query.get(evaluation.submission_version_id)
    submission = BLCDPSubmission.query.get(version.submission_id) if version else None
    return submission.student_user_id if submission else None


def _blcdp_assignable_students(*, include_all=False):
    from blueprints.student_management.models import Student

    rows = (
        db.session.query(Student, User)
        .join(User, User.username == Student.student_id)
        .order_by(Student.batch.asc(), Student.name.asc(), Student.student_id.asc())
        .all()
    )
    scope = None if include_all else _blcdp_teacher_student_ids()
    return [
        (student, user)
        for student, user in rows
        if 'student' in set(parse_roles(user.role))
        and (scope is None or user.id in scope)
    ]


@blcdp_bp.route('/messages', methods=['GET', 'POST'])
@login_required
def messages():
    roles = set(parse_roles(current_user.role))
    is_teacher = bool(roles & {'admin', 'head', 'dean', 'teacher'})
    window_id = get_session_window_id()
    from blueprints.student_management.models import Student

    thread_type = request.values.get('thread_type', 'student')
    student_user_id = request.values.get('student_user_id', type=int)
    batch_name = (request.values.get('batch_name') or '').strip()
    student_record = None
    if is_teacher:
        if thread_type == 'student' and student_user_id:
            selected = next(((st, u) for st, u in _blcdp_assignable_students(include_all=True) if u.id == student_user_id), None)
            student_record = selected[0] if selected else None
            if not student_record:
                abort(404)
            batch_name = student_record.batch or ''
        elif thread_type == 'batch' and batch_name:
            pass
        else:
            thread_type, student_user_id, batch_name = 'student', None, ''
    else:
        student_record = Student.query.filter_by(student_id=current_user.username).first()
        if not student_record:
            abort(403)
        student_user_id = current_user.id
        batch_name = student_record.batch or ''
        thread_type = request.values.get('thread_type', 'student')
        if thread_type not in ('student', 'batch') or (thread_type == 'batch' and not batch_name):
            abort(403)

    if request.method == 'POST':
        body = (request.form.get('message') or '').strip()
        if not body or len(body) > 5000:
            flash('Message must be between 1 and 5000 characters.', 'danger')
        elif (thread_type == 'student' and not student_user_id) or (thread_type == 'batch' and not batch_name):
            flash('Select a student or batch conversation first.', 'danger')
        else:
            db.session.add(BLCDPMessage(
                window_id=window_id,
                thread_type=thread_type,
                student_user_id=student_user_id if thread_type == 'student' else None,
                batch_name=batch_name if thread_type == 'batch' else None,
                sender_user_id=current_user.id,
                message=body,
            ))
            db.session.commit()
            return redirect(url_for('blcdp.messages', thread_type=thread_type,
                                    student_user_id=student_user_id, batch_name=batch_name))

    query = BLCDPMessage.query.filter(
        BLCDPMessage.window_id == window_id,
        BLCDPMessage.thread_type == thread_type,
    )
    if thread_type == 'student':
        query = query.filter(BLCDPMessage.student_user_id == student_user_id) if student_user_id else query.filter(BLCDPMessage.id == -1)
    else:
        query = query.filter(BLCDPMessage.batch_name == batch_name) if batch_name else query.filter(BLCDPMessage.id == -1)
    thread_messages = query.order_by(BLCDPMessage.created_at.asc()).all()
    students = _blcdp_assignable_students(include_all=True) if is_teacher else []
    batches = sorted({st.batch for st, _ in students if st.batch}) if is_teacher else []
    return render_template('blcdp/messages.html', is_teacher=is_teacher, students=students,
                           batches=batches, thread_type=thread_type, student_user_id=student_user_id,
                           batch_name=batch_name, thread_messages=thread_messages)


def _parse_ai_json_object(text):
    start = (text or '').find('{')
    end = (text or '').rfind('}')
    if start < 0 or end <= start:
        raise ValueError('AI response is not a JSON object.')
    payload = json.loads(text[start:end + 1])
    if not isinstance(payload, dict):
        raise ValueError('AI response is not a JSON object.')
    return payload


def _generated_text(value, field, limit):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'AI response is missing {field}.')
    value = value.strip()
    if len(value) > limit:
        raise ValueError(f'AI response {field} exceeds the allowed length.')
    return value


def _validate_ai_diagnostic(payload, subcompetencies):
    title = _generated_text(payload.get('title'), 'test title', 200)
    instructions = _generated_text(payload.get('instructions'), 'test instructions', 5000)
    items = payload.get('items')
    if not isinstance(items, list) or len(items) != len(subcompetencies):
        raise ValueError('AI must create exactly one test item per competency.')

    expected = {
        sub if isinstance(sub, str) else sub.code
        for sub in subcompetencies
    }
    validated = {}
    short_text_count = 0
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('AI returned an invalid test item.')
        code = item.get('subcompetency_code')
        if code not in expected or code in validated:
            raise ValueError('AI test items contain an unknown or duplicate competency.')
        item_type = item.get('item_type')
        prompt = _generated_text(item.get('prompt'), 'question prompt', 5000)
        prompt_bn = item.get('prompt_bn')
        if prompt_bn is not None:
            prompt_bn = _generated_text(prompt_bn, 'Bangla question prompt', 5000)
        if item_type == 'multiple_choice':
            options = item.get('options')
            if not isinstance(options, list) or len(options) != 4:
                raise ValueError('Each multiple-choice item must have four options.')
            normalized_options = []
            for key, option in zip(('A', 'B', 'C', 'D'), options):
                option_text = option.get('text') if isinstance(option, dict) else option
                normalized_options.append({
                    'key': key,
                    'text': _generated_text(option_text, 'answer option', 1000),
                })
            if len({option['text'].casefold() for option in normalized_options}) != 4:
                raise ValueError('Multiple-choice answer options must be distinct.')
            correct_answer = item.get('correct_answer')
            if correct_answer not in ('A', 'B', 'C', 'D'):
                raise ValueError('A multiple-choice item must have a valid answer key.')
            rubric_json = None
        elif item_type == 'short_text':
            short_text_count += 1
            normalized_options = None
            correct_answer = None
            rubric_text = item.get('teacher_review_guidance')
            rubric_json = json.dumps({
                'teacher_review_guidance': _generated_text(
                    rubric_text,
                    'teacher review guidance',
                    2000,
                ),
            }, ensure_ascii=False)
        else:
            raise ValueError('AI returned an unsupported question type.')
        validated[code] = {
            'item_type': item_type,
            'prompt': prompt,
            'prompt_bn': prompt_bn,
            'options_json': (
                json.dumps(normalized_options, ensure_ascii=False)
                if normalized_options is not None else None
            ),
            'correct_answer': correct_answer,
            'rubric_json': rubric_json,
        }

    if set(validated) != expected or not 1 <= short_text_count <= 4:
        raise ValueError('AI test must cover all competencies and include 1–4 written items.')
    return {'title': title, 'instructions': instructions, 'items': validated}


def _validate_ai_tasks(payload, priorities):
    if any(
        not isinstance(item, dict)
        or not isinstance(item.get('subcompetency_code'), str)
        or not item.get('subcompetency_code').strip()
        for item in priorities
    ):
        raise ValueError('The development profile contains an invalid competency priority.')
    tasks = payload.get('tasks')
    if not isinstance(tasks, list) or len(tasks) != len(priorities):
        raise ValueError('AI must create exactly one task per development priority.')

    expected = {item.get('subcompetency_code') for item in priorities}
    validated = {}
    for task in tasks:
        if not isinstance(task, dict):
            raise ValueError('AI returned an invalid task.')
        code = task.get('subcompetency_code')
        if code not in expected or code in validated:
            raise ValueError('AI tasks contain an unknown or duplicate competency.')
        difficulty = task.get('difficulty')
        if difficulty not in ('foundation', 'developing', 'advanced'):
            raise ValueError('AI task has an unsupported difficulty.')
        minutes = task.get('estimated_minutes')
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 5 <= minutes <= 240:
            raise ValueError('AI task workload must be between 5 and 240 minutes.')
        validated[code] = {
            'title': _generated_text(task.get('title'), 'task title', 200),
            'instructions': _generated_text(task.get('instructions'), 'task instructions', 10000),
            'learning_objective': _generated_text(
                task.get('learning_objective'),
                'task learning objective',
                2000,
            ),
            'difficulty': difficulty,
            'estimated_minutes': minutes,
            'reason': _generated_text(task.get('reason'), 'task rationale', 1000),
            'resources': _validated_task_resources(task.get('resources', [])),
        }

    if set(validated) != expected:
        raise ValueError('AI tasks do not cover every development priority.')
    return validated


def _validated_task_resources(value):
    if not isinstance(value, list) or len(value) > 5:
        raise ValueError('Each task may suggest up to five learning resources.')
    resources = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError('AI returned an invalid learning resource.')
        title = _generated_text(item.get('title'), 'resource title', 200)
        query = _generated_text(item.get('search_query'), 'resource search query', 300)
        url = item.get('url')
        if url not in (None, '') and (not isinstance(url, str) or not url.startswith(('https://', 'http://'))):
            url = ''
        resources.append({'title': title, 'search_query': query, 'url': url or ''})
    return resources


@blcdp_bp.route('/framework')
@login_required
def framework():
    window_id = get_session_window_id()
    # The law framework is the one new diagnostics use; show it.
    framework_version = seed_law_framework(window_id=window_id) or (
        BLCDPFrameworkVersion.query
        .filter(
            BLCDPFrameworkVersion.status == 'published',
            or_(
                BLCDPFrameworkVersion.window_id == window_id,
                BLCDPFrameworkVersion.window_id.is_(None),
            ),
        )
        .order_by(BLCDPFrameworkVersion.published_at.desc(), BLCDPFrameworkVersion.id.desc())
        .first()
    )

    if framework_version is None:
        stages = []
        domains = []
    else:
        stages = (
            BLCDPStage.query
            .filter_by(framework_version_id=framework_version.id, is_active=True)
            .order_by(BLCDPStage.sort_order.asc())
            .all()
        )
        domains = (
            BLCDPDomain.query
            .filter_by(framework_version_id=framework_version.id, is_active=True)
            .order_by(BLCDPDomain.sort_order.asc())
            .all()
        )

    level_matrix = None
    if framework_version is not None and lcdp_guideline.is_law_framework(framework_version):
        profiles = [lcdp_guideline.LEVEL_PROFILE.get(stage.code, {}) for stage in stages]
        level_matrix = {
            'rows': [
                {
                    'name': skill['name'],
                    'cells': [
                        (
                            {
                                'core': profile['skills'][code][0] == 'core',
                                'descriptor': profile['skills'][code][1],
                            }
                            if code in profile.get('skills', {}) else None
                        )
                        for profile in profiles
                    ],
                }
                for code, skill in lcdp_guideline.SKILLS.items()
            ],
            'bloom': [' → '.join(profile.get('bloom', ())) for profile in profiles],
            'structures': [
                ', '.join(lcdp_guideline.STRUCTURES[code]['name'].split(' (')[0] for code in profile.get('structures', ()))
                for profile in profiles
            ],
        }
    return render_template(
        'blcdp/framework.html',
        framework_version=framework_version,
        stages=stages,
        domains=domains,
        level_matrix=level_matrix,
    )


@blcdp_bp.route('/assessments')
@login_required
def assessments():
    window_id = get_session_window_id()
    baseline_assessment = seed_phase_b_assessment(window_id=window_id)
    stages = BLCDPStage.query.filter(
        BLCDPStage.framework_version_id == baseline_assessment.framework_version_id,
        BLCDPStage.is_active.is_(True),
        or_(BLCDPStage.window_id == window_id, BLCDPStage.window_id.is_(None)),
    ).order_by(BLCDPStage.sort_order.asc(), BLCDPStage.id.asc()).all()

    rows = (
        BLCDPAssessment.query
        .filter(
            BLCDPAssessment.status == 'published',
            or_(BLCDPAssessment.window_id == window_id, BLCDPAssessment.window_id.is_(None)),
            or_(
                BLCDPAssessment.generated_for_user_id.is_(None),
                BLCDPAssessment.generated_for_user_id == current_user.id,
            ),
        )
        .order_by(BLCDPAssessment.id.asc())
        .all()
    )
    attempts = BLCDPAssessmentAttempt.query.filter(
        BLCDPAssessmentAttempt.student_user_id == current_user.id,
        or_(BLCDPAssessmentAttempt.window_id == window_id, BLCDPAssessmentAttempt.window_id.is_(None)),
    ).order_by(BLCDPAssessmentAttempt.started_at.desc()).all()
    assigned_assessments = BLCDPDiagnosticAssignment.query.filter(
        BLCDPDiagnosticAssignment.student_user_id == current_user.id,
        BLCDPDiagnosticAssignment.status.in_(('assigned', 'in_progress', 'completed')),
        or_(
            BLCDPDiagnosticAssignment.window_id == window_id,
            BLCDPDiagnosticAssignment.window_id.is_(None),
        ),
    ).order_by(BLCDPDiagnosticAssignment.assigned_at.desc()).all()

    return render_template(
        'blcdp/assessments.html',
        assessments=rows,
        attempts=attempts,
        assigned_assessments=assigned_assessments,
    )


@blcdp_bp.route('/assessments/<int:assessment_id>/start', methods=['POST'])
@login_required
def start_assessment(assessment_id):
    window_id = get_session_window_id()
    assessment = BLCDPAssessment.query.filter(
        BLCDPAssessment.id == assessment_id,
        BLCDPAssessment.status == 'published',
        or_(BLCDPAssessment.window_id == window_id, BLCDPAssessment.window_id.is_(None)),
        or_(
            BLCDPAssessment.generated_for_user_id.is_(None),
            BLCDPAssessment.generated_for_user_id == current_user.id,
        ),
    ).first()
    if assessment is None:
        flash('Assessment not found.', 'danger')
        return redirect(url_for('blcdp.assessments'))

    diagnostic_assignment = BLCDPDiagnosticAssignment.query.filter(
        BLCDPDiagnosticAssignment.assessment_id == assessment.id,
        BLCDPDiagnosticAssignment.student_user_id == current_user.id,
        BLCDPDiagnosticAssignment.status.in_(('assigned', 'in_progress')),
        or_(
            BLCDPDiagnosticAssignment.window_id == window_id,
            BLCDPDiagnosticAssignment.window_id.is_(None),
        ),
    ).order_by(BLCDPDiagnosticAssignment.assigned_at.asc()).first()
    attempt = None
    if diagnostic_assignment and diagnostic_assignment.attempt_id:
        attempt = BLCDPAssessmentAttempt.query.filter_by(
            id=diagnostic_assignment.attempt_id,
            student_user_id=current_user.id,
            assessment_id=assessment.id,
        ).first()

    if attempt is None:
        attempt = (
            BLCDPAssessmentAttempt.query
            .filter_by(
                assessment_id=assessment.id,
                student_user_id=current_user.id,
                window_id=window_id,
            )
            .filter(BLCDPAssessmentAttempt.status != 'submitted')
            .order_by(BLCDPAssessmentAttempt.id.desc())
            .first()
        )
    created_attempt = False
    if attempt is None:
        attempt = BLCDPAssessmentAttempt(
            window_id=window_id,
            assessment_id=assessment.id,
            student_user_id=current_user.id,
            stage_id=assessment.stage_id,
            status='started',
        )
        db.session.add(attempt)
        db.session.flush()
        created_attempt = True

    if diagnostic_assignment:
        diagnostic_assignment.attempt_id = attempt.id
        diagnostic_assignment.status = 'in_progress'
        if diagnostic_assignment.started_at is None:
            diagnostic_assignment.started_at = datetime.utcnow()
    db.session.commit()

    if created_attempt:
        write_audit(
            'blcdp_assessment_started',
            'blcdp_assessment_attempt',
            str(attempt.id),
            after={'assessment_id': assessment.id, 'student_user_id': current_user.id},
        )

    return redirect(url_for('blcdp.take_assessment', attempt_id=attempt.id))


@blcdp_bp.route('/attempts/<int:attempt_id>')
@login_required
def take_assessment(attempt_id):
    window_id = get_session_window_id()
    attempt = BLCDPAssessmentAttempt.query.filter(
        BLCDPAssessmentAttempt.id == attempt_id,
        BLCDPAssessmentAttempt.student_user_id == current_user.id,
        or_(BLCDPAssessmentAttempt.window_id == window_id, BLCDPAssessmentAttempt.window_id.is_(None)),
    ).first()
    if attempt is None:
        flash('Assessment attempt not found.', 'danger')
        return redirect(url_for('blcdp.assessments'))

    assessment = BLCDPAssessment.query.get(attempt.assessment_id)
    if assessment is None or (
        assessment.generated_for_user_id is not None
        and assessment.generated_for_user_id != current_user.id
    ):
        flash('Assessment not found.', 'danger')
        return redirect(url_for('blcdp.assessments'))
    items = BLCDPAssessmentItem.query.filter(
        BLCDPAssessmentItem.assessment_id == assessment.id,
        BLCDPAssessmentItem.is_active.is_(True),
    ).order_by(BLCDPAssessmentItem.sort_order.asc()).all()
    for item in items:
        item.options_list = []
        if item.options_json:
            try:
                item.options_list = json.loads(item.options_json)
            except (TypeError, ValueError, json.JSONDecodeError):
                item.options_list = []
    response_map = {
        response.item_id: response
        for response in BLCDPAssessmentResponse.query.filter_by(attempt_id=attempt.id).all()
    }
    for response in response_map.values():
        try:
            response_metadata = json.loads(response.evidence_json or '{}')
        except (TypeError, ValueError, json.JSONDecodeError):
            response_metadata = {}
        if not isinstance(response_metadata, dict):
            response_metadata = {}
        try:
            response.paste_events_count = max(0, int(response_metadata.get('paste_events') or 0))
        except (TypeError, ValueError):
            response.paste_events_count = 0
    diagnostic_assignment = BLCDPDiagnosticAssignment.query.filter_by(
        attempt_id=attempt.id,
        student_user_id=current_user.id,
    ).first()

    if attempt.status == 'submitted':
        return redirect(url_for('blcdp.assessment_report', attempt_id=attempt.id))

    return render_template(
        'blcdp/take_assessment.html',
        attempt=attempt,
        assessment=assessment,
        items=items,
        response_map=response_map,
        clipboard_allowed=(
            diagnostic_assignment.clipboard_allowed
            if diagnostic_assignment is not None else True
        ),
    )


@blcdp_bp.route('/attempts/<int:attempt_id>/autosave', methods=['POST'])
@login_required
def autosave_assessment_response(attempt_id):
    window_id = get_session_window_id()
    attempt = BLCDPAssessmentAttempt.query.filter(
        BLCDPAssessmentAttempt.id == attempt_id,
        BLCDPAssessmentAttempt.student_user_id == current_user.id,
        BLCDPAssessmentAttempt.status == 'started',
        or_(BLCDPAssessmentAttempt.window_id == window_id, BLCDPAssessmentAttempt.window_id.is_(None)),
    ).first()
    if attempt is None:
        return jsonify({'error': 'Assessment attempt is not available.'}), 404

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({'error': 'Invalid answer update.'}), 400
    item_id = payload.get('item_id')
    if isinstance(item_id, bool) or not isinstance(item_id, int):
        return jsonify({'error': 'Invalid question.'}), 400
    item = BLCDPAssessmentItem.query.filter_by(
        id=item_id,
        assessment_id=attempt.assessment_id,
        is_active=True,
    ).first()
    if item is None:
        return jsonify({'error': 'Question not found.'}), 404

    if item.item_type == 'multiple_choice':
        selected = payload.get('selected_option')
        if selected in (None, ''):
            selected = None
        if selected is not None:
            try:
                options = json.loads(item.options_json or '[]')
            except (TypeError, ValueError, json.JSONDecodeError):
                return jsonify({'error': 'Question options are unavailable.'}), 400
            valid_options = {
                option.get('key')
                for option in options
                if isinstance(option, dict) and isinstance(option.get('key'), str)
            }
            if selected not in valid_options:
                return jsonify({'error': 'Choose a valid answer option.'}), 400
        response_text = None
    else:
        response_text = payload.get('response_text')
        if not isinstance(response_text, str) or len(response_text) > 5000:
            return jsonify({'error': 'Answer must be text of at most 5,000 characters.'}), 400
        selected = None

    paste_events = payload.get('paste_events', 0)
    if isinstance(paste_events, bool) or not isinstance(paste_events, int) or not 0 <= paste_events <= 1000:
        return jsonify({'error': 'Invalid paste-event count.'}), 400

    response = BLCDPAssessmentResponse.query.filter_by(
        attempt_id=attempt.id,
        item_id=item.id,
    ).first()
    if response is None:
        response = BLCDPAssessmentResponse(
            window_id=window_id,
            attempt_id=attempt.id,
            item_id=item.id,
            max_score=item.max_score,
        )
        db.session.add(response)

    response.selected_option = selected
    response.response_text = response_text
    response.score = None
    response.score_status = 'pending'
    try:
        evidence = json.loads(response.evidence_json or '{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        evidence = {}
    if not isinstance(evidence, dict):
        evidence = {}
    try:
        previous_paste_events = max(0, int(evidence.get('paste_events') or 0))
    except (TypeError, ValueError):
        previous_paste_events = 0
    evidence['paste_events'] = max(
        paste_events,
        previous_paste_events,
    )
    response.evidence_json = json.dumps(evidence, ensure_ascii=False)
    db.session.commit()
    return jsonify({
        'saved': True,
        'updated_at': response.updated_at.isoformat() if response.updated_at else None,
    })


@blcdp_bp.route('/attempts/<int:attempt_id>/submit', methods=['POST'])
@login_required
def submit_assessment(attempt_id):
    window_id = get_session_window_id()
    attempt = BLCDPAssessmentAttempt.query.filter(
        BLCDPAssessmentAttempt.id == attempt_id,
        BLCDPAssessmentAttempt.student_user_id == current_user.id,
        or_(BLCDPAssessmentAttempt.window_id == window_id, BLCDPAssessmentAttempt.window_id.is_(None)),
        BLCDPAssessmentAttempt.status != 'submitted',
    ).first()
    if attempt is None:
        flash('Assessment attempt is not available.', 'danger')
        return redirect(url_for('blcdp.assessments'))

    items = BLCDPAssessmentItem.query.filter_by(
        assessment_id=attempt.assessment_id,
        is_active=True,
    ).order_by(BLCDPAssessmentItem.sort_order.asc()).all()

    if not items:
        flash('This assessment has no active items.', 'danger')
        return redirect(url_for('blcdp.take_assessment', attempt_id=attempt.id))

    diagnostic_assignment = BLCDPDiagnosticAssignment.query.filter_by(
        attempt_id=attempt.id,
        student_user_id=current_user.id,
    ).first()
    for item in items:
        selected = request.form.get(f'item_{item.id}')
        response_text = request.form.get(f'text_{item.id}')
        if item.item_type == 'multiple_choice' and not selected:
            flash('Answer all multiple-choice items before submitting.', 'danger')
            return redirect(url_for('blcdp.take_assessment', attempt_id=attempt.id))
        if item.item_type == 'short_text' and not (response_text or '').strip():
            flash('Answer all short-text items before submitting.', 'danger')
            return redirect(url_for('blcdp.take_assessment', attempt_id=attempt.id))

    for item in items:
        response = BLCDPAssessmentResponse.query.filter_by(
            attempt_id=attempt.id,
            item_id=item.id,
        ).first()
        if response is None:
            response = BLCDPAssessmentResponse(
                window_id=window_id,
                attempt_id=attempt.id,
                item_id=item.id,
                max_score=item.max_score,
            )
            db.session.add(response)

        if item.item_type == 'multiple_choice':
            selected = request.form.get(f'item_{item.id}')
            response.selected_option = selected
            response.response_text = None
            correct = (selected or '').strip() == (item.correct_answer or '').strip()
            response.score = float(item.max_score if correct else 0)
            response.score_status = 'scored'
            evidence_summary = (
                f'Selected option {selected}; correct option was {item.correct_answer}.'
            )
        else:
            response_text = (request.form.get(f'text_{item.id}') or '').strip()
            response.response_text = response_text
            response.selected_option = None
            response.score = None
            response.score_status = 'needs_review'
            evidence_summary = 'Written response requires approved rubric or teacher review.'

        try:
            response_metadata = json.loads(response.evidence_json or '{}')
        except (TypeError, ValueError, json.JSONDecodeError):
            response_metadata = {}
        if not isinstance(response_metadata, dict):
            response_metadata = {}
        try:
            paste_events = max(0, int(response_metadata.get('paste_events') or 0))
        except (TypeError, ValueError):
            paste_events = 0
        submitted_paste_events = request.form.get(
            f'paste_events_{item.id}',
            default=0,
            type=int,
        )
        paste_events = max(paste_events, min(1000, max(0, submitted_paste_events or 0)))
        response.evidence_json = json.dumps({
            'item_code': item.code,
            'subcompetency_id': item.subcompetency_id,
            'selected_option': response.selected_option,
            'response_length': len(response.response_text or ''),
            'paste_events': paste_events,
            'clipboard_allowed': (
                diagnostic_assignment.clipboard_allowed
                if diagnostic_assignment is not None else True
            ),
        }, ensure_ascii=False)
        response.submitted_at = datetime.utcnow()
        db.session.flush()

        BLCDPCompetencyEvidence.query.filter_by(
            attempt_id=attempt.id,
            response_id=response.id,
        ).delete(synchronize_session=False)
        db.session.flush()
        db.session.add(BLCDPCompetencyEvidence(
            window_id=window_id,
            attempt_id=attempt.id,
            response_id=response.id,
            subcompetency_id=item.subcompetency_id,
            score=response.score,
            max_score=item.max_score,
            evidence_type='assessment_response',
            evidence_summary=evidence_summary,
            measurement_status='provisional',
        ))

    attempt.status = 'submitted'
    attempt.submitted_at = datetime.utcnow()
    attempt.scoring_version = 'phase-b-objective-v1'
    attempt.scored_at = datetime.utcnow()
    db.session.flush()

    profile = _build_competency_profile(attempt, window_id)
    db.session.add(profile)
    has_written_items = any(item.item_type != 'multiple_choice' for item in items)
    if has_written_items:
        # Written answers are scored by AI first, then confirmed by the teacher.
        db.session.add(BLCDPEvaluationJob(
            window_id=window_id,
            job_type='diagnostic',
            attempt_id=attempt.id,
            status='pending',
            prompt_version='lcdp-diagnostic-score-v1',
        ))
    else:
        profile.status = 'confirmed'
    if diagnostic_assignment:
        diagnostic_assignment.status = 'completed'
        diagnostic_assignment.completed_at = attempt.submitted_at
        db.session.flush()
        lcdp_cycle.refresh_cycle(lcdp_cycle.ensure_cycle_for_assignment(diagnostic_assignment))
    db.session.commit()

    write_audit(
        'blcdp_assessment_submitted',
        'blcdp_assessment_attempt',
        str(attempt.id),
        after={
            'assessment_id': attempt.assessment_id,
            'student_user_id': current_user.id,
            'item_count': len(items),
        },
    )
    return redirect(url_for('blcdp.assessment_report', attempt_id=attempt.id))


BLOOM_REACHED_LABELS = {
    'basics_not_secure': 'basics not yet secure',
    'knows_but_cannot_apply': 'knows the basics but cannot yet apply them',
    'applies_partly': 'applies the skill partly',
    'applies': 'applies the skill',
}


def _bloom_reached_by_skill(evidences):
    """Law diagnostics have a quick (basics) and an applied item per skill; compare them."""
    reached = {}
    for sub_id, roles in lcdp_bands.role_ratios(evidences).items():
        value = lcdp_bands.bloom_reached(roles, lcdp_cycle.MASTERY_THRESHOLD)
        if value:
            reached[sub_id] = value
    return reached


def _build_competency_profile(attempt, window_id):
    evidences = BLCDPCompetencyEvidence.query.filter_by(attempt_id=attempt.id).all()
    grouped = {}
    for evidence in evidences:
        sub = grouped.setdefault(evidence.subcompetency_id, {'earned': 0.0, 'maximum': 0.0, 'items': 0})
        if evidence.score is not None:
            sub['earned'] += float(evidence.score)
            sub['maximum'] += float(evidence.max_score or 0)
        sub['items'] += 1

    bloom_reached = _bloom_reached_by_skill(evidences)
    domain_results = {}
    priorities = []
    for sub_id, values in grouped.items():
        subcompetency = (
            BLCDPSubCompetency.query.filter_by(id=sub_id)
            .first()
        )
        if subcompetency is None:
            continue
        rate = (values['earned'] / values['maximum']) if values['maximum'] else None
        level = 'not_yet_measured'
        if rate is not None:
            level = 'developing' if rate < 0.67 else 'demonstrated'
        entry = {
            'subcompetency_code': subcompetency.code,
            'subcompetency_name': subcompetency.name,
            'earned': values['earned'],
            'maximum': values['maximum'],
            'completion_ratio': rate,
            'level': level,
        }
        if sub_id in bloom_reached:
            entry['bloom_reached'] = bloom_reached[sub_id]
        domain_results.setdefault(subcompetency.domain_id, []).append(entry)
        if level != 'demonstrated':
            priorities.append(entry)

    profile_json = {}
    for domain_id, entries in domain_results.items():
        domain = BLCDPDomain.query.get(domain_id)
        if domain:
            profile_json[domain.code] = {
                'domain_name': domain.name,
                'subcompetencies': entries,
            }

    existing = BLCDPCompetencyProfile.query.filter_by(attempt_id=attempt.id).first()
    if existing is None:
        existing = BLCDPCompetencyProfile(
            window_id=window_id,
            student_user_id=attempt.student_user_id,
            attempt_id=attempt.id,
            framework_version_id=BLCDPAssessment.query.get(attempt.assessment_id).framework_version_id,
        )
    existing.profile_json = json.dumps(profile_json, ensure_ascii=False)
    existing.development_priorities_json = json.dumps(priorities, ensure_ascii=False)
    existing.measurement_notes = (
        'Objective responses are scored provisionally. Written responses and missing evidence '
        'require approved rubric or teacher review. This profile is not a national benchmark.'
    )
    existing.status = 'provisional'
    return existing


def _attempt_for_report(attempt_id):
    """Return (attempt, is_teacher, diagnostic_assignment) the user may see, else None after a flash."""
    window_id = get_session_window_id()
    attempt = BLCDPAssessmentAttempt.query.filter(
        BLCDPAssessmentAttempt.id == attempt_id,
        or_(BLCDPAssessmentAttempt.window_id == window_id, BLCDPAssessmentAttempt.window_id.is_(None)),
    ).first()
    if attempt is None:
        flash('Assessment attempt not found.', 'danger')
        return None
    roles = set(parse_roles(current_user.role))
    is_teacher = bool(roles & {'admin', 'head', 'dean', 'teacher'})
    assessment = BLCDPAssessment.query.get(attempt.assessment_id)
    if assessment is None or (
        not is_teacher
        and assessment.generated_for_user_id not in (None, current_user.id)
    ):
        flash('Assessment attempt not found.', 'danger')
        return None
    diagnostic_assignment = BLCDPDiagnosticAssignment.query.filter_by(
        attempt_id=attempt.id,
    ).first()
    if attempt.student_user_id != current_user.id and not (
        is_teacher
        and diagnostic_assignment is not None
        and _blcdp_teacher_can_access_student(attempt.student_user_id)
    ):
        flash('You do not have permission to view this assessment report.', 'danger')
        return None
    return attempt, is_teacher, diagnostic_assignment



@blcdp_bp.route('/attempts/<int:attempt_id>/report')
@login_required
def assessment_report(attempt_id):
    window_id = get_session_window_id()
    found = _attempt_for_report(attempt_id)
    if found is None:
        return redirect(url_for('blcdp.assessments'))
    attempt, is_teacher, diagnostic_assignment = found

    profile = BLCDPCompetencyProfile.query.filter_by(attempt_id=attempt.id).first()
    response_review = []
    if is_teacher:
        items = BLCDPAssessmentItem.query.filter_by(
            assessment_id=attempt.assessment_id,
            is_active=True,
        ).order_by(BLCDPAssessmentItem.sort_order.asc(), BLCDPAssessmentItem.id.asc()).all()
        responses = {
            response.item_id: response
            for response in BLCDPAssessmentResponse.query.filter_by(attempt_id=attempt.id).all()
        }
        for item in items:
            response = responses.get(item.id)
            selected_text = None
            if response and response.selected_option:
                try:
                    options = json.loads(item.options_json or '[]')
                except (TypeError, ValueError, json.JSONDecodeError):
                    options = []
                selected_text = next((
                    option.get('text') for option in options
                    if isinstance(option, dict) and option.get('key') == response.selected_option
                ), None)
            response_review.append({
                'item': item,
                'response': response,
                'selected_text': selected_text,
            })
    profile_data = {}
    priorities = []
    if profile:
        try:
            profile_data = json.loads(profile.profile_json or '{}')
            priorities = json.loads(profile.development_priorities_json or '[]')
        except (TypeError, ValueError, json.JSONDecodeError):
            profile_data = {}
            priorities = []

    previous_attempt = BLCDPAssessmentAttempt.query.filter(
        BLCDPAssessmentAttempt.student_user_id == attempt.student_user_id,
        BLCDPAssessmentAttempt.id != attempt.id,
        BLCDPAssessmentAttempt.status == 'submitted',
        BLCDPAssessmentAttempt.started_at < attempt.started_at,
        or_(BLCDPAssessmentAttempt.window_id == window_id, BLCDPAssessmentAttempt.window_id.is_(None)),
    ).order_by(BLCDPAssessmentAttempt.started_at.desc()).first()
    previous_profile = (
        BLCDPCompetencyProfile.query.filter_by(attempt_id=previous_attempt.id).first()
        if previous_attempt else None
    )
    previous_data = {}
    if previous_profile:
        try:
            previous_data = json.loads(previous_profile.profile_json or '{}')
        except (TypeError, ValueError, json.JSONDecodeError):
            previous_data = {}
    previous_ratios = {
        entry.get('subcompetency_code'): entry.get('completion_ratio')
        for domain in previous_data.values()
        for entry in domain.get('subcompetencies', [])
        if isinstance(entry, dict)
    }
    for domain in profile_data.values():
        for entry in domain.get('subcompetencies', []):
            old_ratio = previous_ratios.get(entry.get('subcompetency_code'))
            entry['previous_completion_ratio'] = old_ratio
            entry['observed_change'] = (
                entry.get('completion_ratio') - old_ratio
                if entry.get('completion_ratio') is not None and old_ratio is not None
                else None
            )

    report_stage = BLCDPStage.query.get(attempt.stage_id) if attempt.stage_id else None
    band_result = (
        lcdp_bands.attempt_bands(attempt, report_stage.code if report_stage else None)
        if profile and lcdp_bands.attempt_is_scored(attempt) else None
    )
    return render_template(
        'blcdp/assessment_report.html',
        attempt=attempt,
        profile=profile,
        bands=band_result,
        band_by_code={row['code']: row for row in band_result['skills']} if band_result else {},
        band_descriptors=lcdp_bands.BAND_DESCRIPTORS,
        describe_band=lcdp_bands.describe,
        report_stage=report_stage,
        profile_data=profile_data,
        priorities=priorities,
        previous_attempt=previous_attempt,
        diagnostic_assignment=diagnostic_assignment,
        response_review=response_review,
        can_assign_recommended_tasks=(
            is_teacher
            and diagnostic_assignment is not None
            and diagnostic_assignment.status == 'completed'
        ),
    )


def _pdf_response(pdf_bytes, filename):
    return send_file(BytesIO(pdf_bytes), mimetype='application/pdf', as_attachment=True, download_name=filename)


@blcdp_bp.route('/attempts/<int:attempt_id>/report.pdf')
@login_required
def attempt_report_pdf(attempt_id):
    found = _attempt_for_report(attempt_id)
    if found is None:
        return redirect(url_for('blcdp.assessments'))
    attempt = found[0]
    data = lcdp_report_data.test_report_data(attempt)
    stamp = (data['submitted_at_bd'] or data['generated_at_bd']).strftime('%Y%m%d')
    return _pdf_response(lcdp_report_pdf.render_test_report(data), f'lcdp-test-{attempt.id}-{stamp}.pdf')


def _progress_pdf(student_user_id):
    data = lcdp_report_data.improvement_report_data(student_user_id, get_session_window_id())
    user = User.query.get(student_user_id)
    safe_name = re.sub(r'[^A-Za-z0-9_-]+', '-', user.username if user else str(student_user_id)).strip('-')
    stamp = data['generated_at_bd'].strftime('%Y%m%d')
    return _pdf_response(lcdp_report_pdf.render_improvement_report(data), f'lcdp-progress-{safe_name}-{stamp}.pdf')


@blcdp_bp.route('/me/progress.pdf')
@login_required
def my_progress_pdf():
    return _progress_pdf(current_user.id)


@blcdp_bp.route('/teacher/students/<int:student_user_id>/progress.pdf')
@login_required
def student_progress_pdf(student_user_id):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}) or not _blcdp_teacher_can_access_student(student_user_id):
        abort(403)
    return _progress_pdf(student_user_id)


def _create_development_plan_from_attempt(attempt, created_by_user_id, window_id):
    profile = BLCDPCompetencyProfile.query.filter_by(attempt_id=attempt.id).first()
    if profile is None:
        return None

    seed_phase_c_tasks(window_id=window_id)
    try:
        priorities = json.loads(profile.development_priorities_json or '[]')
    except (TypeError, ValueError, json.JSONDecodeError):
        priorities = []

    existing = BLCDPDevelopmentPlan.query.filter_by(
        student_user_id=attempt.student_user_id,
        source_attempt_id=attempt.id,
        window_id=window_id,
    ).first()
    if existing is None:
        assessment = BLCDPAssessment.query.get(attempt.assessment_id)
        existing = BLCDPDevelopmentPlan(
            window_id=window_id,
            student_user_id=attempt.student_user_id,
            source_attempt_id=attempt.id,
            framework_version_id=assessment.framework_version_id,
            status='proposed',
            created_by_user_id=created_by_user_id,
        )
        db.session.add(existing)
        db.session.flush()
    elif existing.status == 'approved':
        return existing
    elif existing.entries:
        return existing

    rationale = []
    for sequence, priority in enumerate(priorities[:5], start=1):
        sub = BLCDPSubCompetency.query.filter(
            BLCDPSubCompetency.code == priority.get('subcompetency_code'),
            or_(BLCDPSubCompetency.window_id == window_id, BLCDPSubCompetency.window_id.is_(None)),
        ).first()
        if sub is None:
            continue
        task = BLCDPTask.query.filter(
            BLCDPTask.subcompetency_id == sub.id,
            BLCDPTask.status == 'approved',
            BLCDPTask.student_user_id.is_(None),
            or_(BLCDPTask.window_id == window_id, BLCDPTask.window_id.is_(None)),
        ).first()
        if task is None:
            continue
        existing.entries.append(BLCDPPlanEntry(
            task_id=task.id,
            sequence=sequence,
            status='proposed',
            due_at=datetime.utcnow() + timedelta(days=7 * sequence),
        ))
        rationale.append({
            'subcompetency_code': sub.code,
            'reason': 'Not demonstrated by the diagnostic evidence.',
            'task_code': task.code,
        })

    existing.rationale_json = json.dumps(rationale, ensure_ascii=False)
    existing.status = 'proposed'
    existing.approved_by_user_id = None
    existing.approved_at = None
    return existing


def _create_ai_development_plan_from_attempt(attempt, created_by_user_id, window_id):
    """Draft an adaptive plan: more, easier-to-harder tasks where the diagnosis is weaker."""
    attempt_id = attempt.id
    student_user_id = attempt.student_user_id
    profile = BLCDPCompetencyProfile.query.filter_by(attempt_id=attempt_id).first()
    assessment = BLCDPAssessment.query.get(attempt.assessment_id)
    if profile is None or assessment is None:
        return None
    framework_version_id = assessment.framework_version_id
    try:
        priorities = json.loads(profile.development_priorities_json or '[]')
    except (TypeError, ValueError, json.JSONDecodeError):
        priorities = []
    if not isinstance(priorities, list):
        priorities = []
    stage_for_budget = BLCDPStage.query.get(assessment.stage_id) if assessment.stage_id else None
    level_skills = lcdp_guideline.LEVEL_PROFILE.get(stage_for_budget.code if stage_for_budget else None, {})
    core_codes = {
        code for code, (emphasis, _descriptor) in level_skills.get('skills', {}).items() if emphasis == 'core'
    }
    allocation = lcdp_cycle.allocate_plan_budget(priorities, core_codes=core_codes)
    if not allocation:
        return None

    existing = BLCDPDevelopmentPlan.query.filter_by(
        student_user_id=student_user_id,
        source_attempt_id=attempt_id,
        window_id=window_id,
    ).first()
    if existing is not None and (existing.status == 'approved' or existing.entries):
        return existing
    existing_plan_id = existing.id if existing else None

    stage = BLCDPStage.query.get(assessment.stage_id) if assessment.stage_id else None
    stage_code = stage.code if stage else None
    law_mode = lcdp_guideline.is_law_framework(BLCDPFrameworkVersion.query.get(framework_version_id))
    bloom_by_code = {
        row.get('subcompetency_code'): row.get('bloom_reached')
        for row in priorities if isinstance(row, dict)
    }
    from utils.ai.client import generate_outline_json_with_meta

    system_prompt = (
        'You are an experienced legal-skills teacher designing a personal development plan. '
        'Plan like a teacher who wants real improvement: start where the learner is, build '
        'step by step, and make every task produce work that shows the skill. Use only the '
        'supplied evidence; do not infer identity or personal details. Return valid JSON only.'
    )
    plan_rows = [
        {
            'subcompetency_code': row['subcompetency_code'],
            'subcompetency_name': row['subcompetency_name'],
            'diagnostic_score_ratio': row['completion_ratio'],
            'severity': row['severity'],
            'number_of_tasks': (
                row['min_tasks'] if row['min_tasks'] == row['max_tasks']
                else f'{row["min_tasks"]} to {row["max_tasks"]}'
            ),
            'start_difficulty': row['start_difficulty'],
            **({
                'answer_structure': lcdp_guideline.structure_for(row['subcompetency_code'], stage_code),
                'diagnosis': BLOOM_REACHED_LABELS.get(bloom_by_code.get(row['subcompetency_code']), 'not measured'),
            } if law_mode else {}),
        }
        for row in allocation
    ]
    guideline_text = ''
    if law_mode:
        guideline_text = (
            f'{lcdp_guideline.brief(stage=stage_code)}\n'
            'Each task must name its bloom_level (one of remember, understand, apply, analyze, '
            'evaluate, create), an action_verb of that level, and the answer_structure the student '
            'must use (general, statute_case, irac, creac or argumentative; normally the '
            'competency\'s answer_structure). Within a competency, climb the Bloom levels: if the '
            'diagnosis says the basics are not secure, begin at remember/understand; if the learner '
            'knows the basics but cannot apply them, begin at apply with a short fact pattern. '
            'Problem tasks must include the fact pattern itself. Write everything in English.\n'
        )
    user_prompt = (
        f'Learner level: {stage.name if stage else "not specified"}.\n'
        f'{guideline_text}'
        'For each competency below, create exactly the stated number of tasks. Weaker '
        'competencies have more tasks. Within a competency, order tasks from easier to harder '
        '(difficulty never goes down), starting at start_difficulty. Each task builds on the '
        'previous one and asks for a text submission. Difficulty is foundation, developing or '
        'advanced; estimated_minutes is an integer from 5 to 240. In "reason", say how the task '
        'addresses the diagnostic evidence. Suggest up to three readings per task as title and '
        'search_query; never invent a URL. Also write "overview": a short, encouraging note to '
        'the learner (4-6 sentences) explaining which areas need work, why, and the order to '
        'work in.\n'
        'Return JSON: {"overview":"...","tasks":[{"subcompetency_code":"...","title":"...",'
        '"learning_objective":"...","instructions":"...","difficulty":"foundation",'
        '"estimated_minutes":30,"reason":"...","resources":[{"title":"...","search_query":"..."}]'
        + (',"bloom_level":"apply","action_verb":"Apply","answer_structure":"irac"' if law_mode else '')
        + '}]}\n\n'
        f'Competencies: {json.dumps(plan_rows, ensure_ascii=False)}'
    )
    result = generate_outline_json_with_meta(
        system_prompt,
        user_prompt,
        max_tokens=8000,
        max_retries=1,
    )
    if not isinstance(result, dict):
        raise ValueError('AI generation returned an invalid response.')
    overview, generated = lcdp_cycle.validate_ai_plan(
        _parse_ai_json_object(result.get('text') or ''),
        allocation,
        _validated_task_resources,
    )

    existing = (
        BLCDPDevelopmentPlan.query.get(existing_plan_id)
        if existing_plan_id is not None else None
    )
    if existing is not None and (existing.status == 'approved' or existing.entries):
        return existing

    subcompetencies = {
        sub.code: sub
        for sub in BLCDPSubCompetency.query.filter(
            BLCDPSubCompetency.framework_version_id == framework_version_id,
            BLCDPSubCompetency.is_active.is_(True),
            BLCDPSubCompetency.code.in_(generated.keys()),
        ).all()
    }
    if len(subcompetencies) != len(generated):
        raise ValueError('One or more development competencies are no longer available.')

    if existing is None:
        existing = BLCDPDevelopmentPlan(
            window_id=window_id,
            student_user_id=student_user_id,
            source_attempt_id=attempt_id,
            framework_version_id=framework_version_id,
            status='proposed',
            created_by_user_id=created_by_user_id,
        )
        db.session.add(existing)
        db.session.flush()

    rationale_items = []
    sequence = 0
    for row in allocation:
        code = row['subcompetency_code']
        for step, task_data in enumerate(generated[code], start=1):
            sequence += 1
            task = BLCDPTask(
                window_id=window_id,
                framework_version_id=framework_version_id,
                subcompetency_id=subcompetencies[code].id,
                student_user_id=student_user_id,
                code=f'ai-{student_user_id}-{uuid.uuid4().hex[:12]}-{sequence}',
                title=task_data['title'],
                instructions=task_data['instructions'],
                learning_objective=task_data['learning_objective'],
                difficulty=task_data['difficulty'],
                estimated_minutes=task_data['estimated_minutes'],
                submission_type='text',
                completion_rule='Submit a complete response for AI and teacher review.',
                progression_rule='The next task in this area opens when this one is reviewed.',
                resources_json=json.dumps(task_data.get('resources', []), ensure_ascii=False),
                answer_structure=(
                    task_data.get('answer_structure')
                    or lcdp_guideline.structure_for(code, stage_code)
                ) if law_mode else task_data.get('answer_structure'),
                bloom_level=task_data.get('bloom_level'),
                version='ai-2.0',
                status='draft',
                ai_provider=result.get('provider'),
                ai_model_name=result.get('model_name'),
            )
            db.session.add(task)
            db.session.flush()
            existing.entries.append(BLCDPPlanEntry(
                task_id=task.id,
                sequence=sequence,
                status='proposed',
            ))
            rationale_items.append({
                'subcompetency_code': code,
                'severity': row['severity'],
                'step': step,
                'reason': task_data['reason'],
                'task_code': task.code,
            })

    existing.rationale_json = json.dumps(
        {'overview': overview, 'items': rationale_items},
        ensure_ascii=False,
    )
    existing.status = 'proposed'
    existing.approved_by_user_id = None
    existing.approved_at = None
    return existing


@blcdp_bp.route('/attempts/<int:attempt_id>/create-plan', methods=['POST'])
@login_required
def create_development_plan(attempt_id):
    window_id = get_session_window_id()
    attempt = BLCDPAssessmentAttempt.query.filter(
        BLCDPAssessmentAttempt.id == attempt_id,
        BLCDPAssessmentAttempt.student_user_id == current_user.id,
        or_(BLCDPAssessmentAttempt.window_id == window_id, BLCDPAssessmentAttempt.window_id.is_(None)),
    ).first()
    if attempt is None:
        flash('Assessment attempt not found.', 'danger')
        return redirect(url_for('blcdp.assessments'))

    existing = _create_development_plan_from_attempt(attempt, current_user.id, window_id)
    if existing is None:
        flash('No competency profile is available for plan creation.', 'danger')
        return redirect(url_for('blcdp.assessment_report', attempt_id=attempt.id))
    db.session.commit()

    write_audit(
        'blcdp_development_plan_created',
        'blcdp_development_plan',
        str(existing.id),
        after={
            'student_user_id': current_user.id,
            'source_attempt_id': attempt.id,
            'entry_count': len(existing.entries),
        },
    )
    flash('Development plan proposed from the diagnostic evidence.', 'success')
    return redirect(url_for('blcdp.development_plan', plan_id=existing.id))


@blcdp_bp.route('/plans/<int:plan_id>')
@login_required
def development_plan(plan_id):
    window_id = get_session_window_id()
    plan = BLCDPDevelopmentPlan.query.filter(
        BLCDPDevelopmentPlan.id == plan_id,
        or_(BLCDPDevelopmentPlan.window_id == window_id, BLCDPDevelopmentPlan.window_id.is_(None)),
    ).first()
    if plan is None:
        flash('Development plan not found.', 'danger')
        return redirect(url_for('blcdp.assessments'))

    roles = set(parse_roles(current_user.role))
    if plan.student_user_id != current_user.id and not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('You do not have permission to view this development plan.', 'danger')
        return redirect(url_for('blcdp.assessments'))
    if plan.student_user_id != current_user.id and not _blcdp_teacher_can_access_student(plan.student_user_id):
        flash('You do not have permission to view this development plan.', 'danger')
        return redirect(url_for('blcdp.assessments'))
    if plan.student_user_id == current_user.id and plan.status != 'approved' and not (
        roles & {'admin', 'head', 'dean', 'teacher'}
    ):
        flash('This development plan is awaiting teacher review.', 'info')
        return redirect(url_for('blcdp.assessments'))

    overview, rationale = lcdp_cycle.parse_rationale(plan)
    task_resources = {}
    for entry in plan.entries:
        try:
            task_resources[entry.id] = json.loads(entry.task.resources_json or '[]')
        except (TypeError, ValueError, json.JSONDecodeError):
            task_resources[entry.id] = []

    return render_template(
        'blcdp/development_plan.html',
        plan=plan,
        overview=overview,
        progress=lcdp_cycle.competency_progress(plan) if plan.status == 'approved' else [],
        rationale=rationale,
        can_delete_plan=lcdp_deletion.can_delete_plan(plan, current_user.id),
        plan_impact=lcdp_deletion.plan_impact(plan),
        entry_delete=_plan_entry_delete_info(plan),
        task_resources=task_resources,
        can_approve_plan=bool(roles & {'admin', 'head', 'dean', 'teacher'}),
    )


def _plan_entry_delete_info(plan):
    """Per entry: may the current teacher delete it, and how many submissions it has."""
    info = {}
    plan_owner = lcdp_deletion.can_delete_plan(plan, current_user.id)
    for entry in plan.entries:
        assignment = lcdp_cycle.entry_assignment(entry)
        allowed = (
            lcdp_deletion.can_delete_task(assignment, current_user.id) if assignment is not None
            else plan_owner
        )
        info[entry.id] = {
            'allowed': allowed,
            'submissions': lcdp_deletion.task_impact(assignment)['submissions'] if assignment else 0,
        }
    return info


@blcdp_bp.route('/plans/<int:plan_id>/edit', methods=['POST'])
@login_required
def edit_development_plan(plan_id):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        abort(403)
    window_id = get_session_window_id()
    plan = BLCDPDevelopmentPlan.query.filter(
        BLCDPDevelopmentPlan.id == plan_id,
        or_(BLCDPDevelopmentPlan.window_id == window_id, BLCDPDevelopmentPlan.window_id.is_(None)),
    ).first_or_404()
    if not _blcdp_teacher_can_access_student(plan.student_user_id):
        abort(403)
    if plan.status != 'proposed':
        flash('Only proposed plans can be edited. Approved plans are locked after assignment.', 'warning')
        return redirect(url_for('blcdp.development_plan', plan_id=plan.id))

    try:
        removed_entries = []
        for entry in list(plan.entries):
            prefix = f'entry_{entry.id}_'
            if request.form.get(prefix + 'remove') == '1':
                removed_entries.append(entry)
                continue
            task = entry.task
            title = (request.form.get(prefix + 'title') or '').strip()
            instructions = (request.form.get(prefix + 'instructions') or '').strip()
            objective = (request.form.get(prefix + 'objective') or '').strip()
            difficulty = request.form.get(prefix + 'difficulty', 'foundation')
            submission_type = request.form.get(prefix + 'submission_type', 'text')
            minutes = request.form.get(prefix + 'minutes', type=int)
            sequence = request.form.get(prefix + 'sequence', type=int)
            due_string = (request.form.get(prefix + 'due_at') or '').strip()
            if not title or len(title) > 200 or not instructions or len(instructions) > 20000:
                raise ValueError('Each task needs a title and instructions within the allowed length.')
            if len(objective) > 5000 or difficulty not in ('foundation', 'developing', 'advanced'):
                raise ValueError('Check the learning objective and difficulty values.')
            if submission_type not in ('text', 'file', 'text_or_file'):
                raise ValueError('Choose a supported submission type.')
            if minutes is None or not 5 <= minutes <= 240 or sequence is None or sequence < 1:
                raise ValueError('Workload must be 5–240 minutes and task order must be positive.')
            due_at = datetime.strptime(due_string, '%Y-%m-%d') if due_string else None

            # Clone shared catalogue tasks before changing them so another
            # learner's plan or task library is never modified by this edit.
            if task.student_user_id != plan.student_user_id:
                task = BLCDPTask(
                    window_id=task.window_id,
                    framework_version_id=task.framework_version_id,
                    subcompetency_id=task.subcompetency_id,
                    student_user_id=plan.student_user_id,
                    code=f'teacher-{plan.student_user_id}-{uuid.uuid4().hex[:20]}',
                    title=task.title,
                    instructions=task.instructions,
                    learning_objective=task.learning_objective,
                    difficulty=task.difficulty,
                    estimated_minutes=task.estimated_minutes,
                    submission_type=task.submission_type,
                    completion_rule=task.completion_rule,
                    progression_rule=task.progression_rule,
                    resources_json=task.resources_json,
                    version='teacher-edit-1',
                    status='draft',
                )
                db.session.add(task)
                db.session.flush()
                entry.task_id = task.id
            task.title = title
            task.instructions = instructions
            task.learning_objective = objective or None
            task.difficulty = difficulty
            task.estimated_minutes = minutes
            task.submission_type = submission_type
            task.completion_rule = (request.form.get(prefix + 'completion_rule') or '').strip() or None
            task.progression_rule = (request.form.get(prefix + 'progression_rule') or '').strip() or None
            resources = []
            for line in (request.form.get(prefix + 'resources') or '').splitlines()[:10]:
                line = line.strip()
                if not line:
                    continue
                title, separator, url = line.partition('|')
                url = url.strip()
                if not separator or not url.startswith(('https://', 'http://')):
                    raise ValueError('Each resource must use: title | https://link')
                resources.append({'title': title.strip()[:200], 'url': url[:1000]})
            task.resources_json = json.dumps(resources, ensure_ascii=False)
            entry.sequence = sequence
            entry.due_at = due_at
            entry.teacher_override = True
        if len(removed_entries) == len(plan.entries):
            raise ValueError('A plan needs at least one task.')
        for entry in removed_entries:
            task = entry.task
            plan.entries.remove(entry)
            db.session.delete(entry)
            if task.student_user_id == plan.student_user_id and task.status == 'draft':
                db.session.delete(task)
        if 'overview' in request.form:
            current_overview, rationale_items = lcdp_cycle.parse_rationale(plan)
            new_overview = (request.form.get('overview') or '').strip()[:3000]
            if new_overview != current_overview:
                plan.rationale_json = json.dumps(
                    {'overview': new_overview, 'items': rationale_items},
                    ensure_ascii=False,
                )
        db.session.commit()
    except (ValueError, TypeError):
        db.session.rollback()
        flash('Plan not saved. Check task fields, order, workload and deadlines.', 'danger')
        return redirect(url_for('blcdp.development_plan', plan_id=plan.id))

    write_audit('blcdp_development_plan_edited', 'blcdp_development_plan', str(plan.id),
                after={'edited_by_user_id': current_user.id, 'entry_count': len(plan.entries)})
    flash('Development plan saved. Review it before approval.', 'success')
    return redirect(url_for('blcdp.development_plan', plan_id=plan.id))


@blcdp_bp.route('/plans/<int:plan_id>/approve', methods=['POST'])
@login_required
def approve_development_plan(plan_id):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('Only an approved teacher or administrator can approve a development plan.', 'danger')
        return redirect(url_for('blcdp.development_plan', plan_id=plan_id))

    window_id = get_session_window_id()
    plan = BLCDPDevelopmentPlan.query.filter(
        BLCDPDevelopmentPlan.id == plan_id,
        or_(BLCDPDevelopmentPlan.window_id == window_id, BLCDPDevelopmentPlan.window_id.is_(None)),
    ).first()
    if plan is None:
        flash('Development plan not found.', 'danger')
        return redirect(url_for('blcdp.assessments'))

    if not _blcdp_teacher_can_access_student(plan.student_user_id):
        flash('You do not have permission to approve this development plan.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))

    if not plan.entries:
        flash('A plan must contain at least one task before it can be approved.', 'danger')
        return redirect(url_for('blcdp.development_plan', plan_id=plan.id))

    for entry in plan.entries:
        if entry.task.student_user_id not in (None, plan.student_user_id):
            flash('A task in this plan is scoped to a different student and cannot be approved.', 'danger')
            return redirect(url_for('blcdp.development_plan', plan_id=plan.id))

    plan.status = 'approved'
    plan.approved_by_user_id = current_user.id
    plan.approved_at = datetime.utcnow()
    # The first task of each area opens now; later tasks open as earlier ones are reviewed.
    lcdp_cycle.open_first_entries(plan, window_id, current_user.id)
    db.session.flush()
    lcdp_cycle.refresh_cycle_for_plan(plan)
    db.session.commit()

    write_audit(
        'blcdp_development_plan_approved',
        'blcdp_development_plan',
        str(plan.id),
        after={'approved_by_user_id': current_user.id, 'status': 'approved'},
    )
    flash('Development plan approved.', 'success')
    return redirect(url_for('blcdp.development_plan', plan_id=plan.id))


@blcdp_bp.route('/tasks')
@login_required
def student_tasks():
    window_id = get_session_window_id()
    assignments = BLCDPTaskAssignment.query.filter(
        BLCDPTaskAssignment.student_user_id == current_user.id,
        or_(BLCDPTaskAssignment.window_id == window_id, BLCDPTaskAssignment.window_id.is_(None)),
    ).order_by(BLCDPTaskAssignment.due_at.asc(), BLCDPTaskAssignment.id.asc()).all()
    return render_template('blcdp/student_tasks.html', assignments=assignments)


@blcdp_bp.route('/tasks/<int:assignment_id>/start', methods=['POST'])
@login_required
def start_task_assignment(assignment_id):
    window_id = get_session_window_id()
    assignment = BLCDPTaskAssignment.query.filter(
        BLCDPTaskAssignment.id == assignment_id,
        BLCDPTaskAssignment.student_user_id == current_user.id,
        or_(BLCDPTaskAssignment.window_id == window_id, BLCDPTaskAssignment.window_id.is_(None)),
    ).first()
    if assignment is None:
        flash('Task assignment not found.', 'danger')
        return redirect(url_for('blcdp.student_tasks'))
    if assignment.status == 'assigned':
        assignment.status = 'in_progress'
        assignment.started_at = datetime.utcnow()
        db.session.commit()
    return redirect(url_for('blcdp.task_assignment', assignment_id=assignment.id))


@blcdp_bp.route('/tasks/<int:assignment_id>')
@login_required
def task_assignment(assignment_id):
    window_id = get_session_window_id()
    assignment = BLCDPTaskAssignment.query.filter(
        BLCDPTaskAssignment.id == assignment_id,
        or_(BLCDPTaskAssignment.window_id == window_id, BLCDPTaskAssignment.window_id.is_(None)),
    ).first()
    if assignment is None:
        flash('Task assignment not found.', 'danger')
        return redirect(url_for('blcdp.student_tasks'))

    roles = set(parse_roles(current_user.role))
    if assignment.student_user_id != current_user.id and not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('You do not have permission to view this task.', 'danger')
        return redirect(url_for('blcdp.student_tasks'))
    if assignment.student_user_id != current_user.id and not _blcdp_teacher_can_access_student(assignment.student_user_id):
        flash('You do not have permission to view this task.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))

    submission = BLCDPSubmission.query.filter_by(assignment_id=assignment.id).first()
    try:
        task_resources = json.loads(assignment.task.resources_json or '[]')
    except (TypeError, ValueError, json.JSONDecodeError):
        task_resources = []
    tutor_messages = BLCDPTutorMessage.query.filter_by(assignment_id=assignment.id).order_by(
        BLCDPTutorMessage.id.asc()).all()
    last_version = submission.versions[-1] if submission is not None and submission.versions else None
    last_draft = next((m for m in reversed(tutor_messages) if m.role == 'student'
                       and not m.content.startswith('(asked for a hint')), None)
    if last_draft is not None and (last_version is None or last_draft.created_at > last_version.submitted_at):
        draft_text = last_draft.content
    else:
        draft_text = last_version.text_content if last_version else ''
    delete_kwargs = {
        'can_delete_task': lcdp_deletion.can_delete_task(assignment, current_user.id),
        'delete_submission_count': lcdp_deletion.task_impact(assignment)['submissions'],
        'tutor_messages': [m for m in tutor_messages if m.role == 'ai' or m.kind == 'check'],
        'tutor_usage': tutor_usage(assignment.id),
        'tutor_limits': TUTOR_LIMITS,
        'draft_text': draft_text,
        'is_check_task': lcdp_cycle.is_check_task(assignment.task),
        'answer_guide': _answer_guide(assignment.task),
    }
    if submission is None:
        return render_template(
            'blcdp/task_assignment.html',
            assignment=assignment,
            submission=None,
            is_teacher=bool(roles & {'admin', 'head', 'dean', 'teacher'}),
            task_resources=task_resources,
            **delete_kwargs,
        )
    return render_template(
        'blcdp/task_assignment.html',
        assignment=assignment,
        submission=submission,
        is_teacher=bool(roles & {'admin', 'head', 'dean', 'teacher'}),
        task_resources=task_resources,
        **delete_kwargs,
    )


def _answer_guide(task):
    """The Answer Guideline checklist for a task's answer structure, or None."""
    structure = task.answer_structure
    if structure not in lcdp_guideline.STRUCTURES:
        return None
    spec = lcdp_guideline.STRUCTURES[structure]
    return {
        'name': spec['name'],
        'section': spec['section'],
        'bloom': (task.bloom_level or '').title(),
        'checklist': lcdp_guideline.checklist(structure),
        'rules': lcdp_guideline.PRESENTATION_RULES[1:6],
    }


@blcdp_bp.route('/tasks/<int:assignment_id>/submit', methods=['POST'])
@login_required
def submit_task(assignment_id):
    window_id = get_session_window_id()
    assignment = BLCDPTaskAssignment.query.filter(
        BLCDPTaskAssignment.id == assignment_id,
        BLCDPTaskAssignment.student_user_id == current_user.id,
        or_(BLCDPTaskAssignment.window_id == window_id, BLCDPTaskAssignment.window_id.is_(None)),
    ).first()
    if assignment is None:
        flash('Task assignment not found.', 'danger')
        return redirect(url_for('blcdp.student_tasks'))

    content = (request.form.get('text_content') or '').strip()
    if not content:
        flash('Enter a submission before submitting.', 'danger')
        return redirect(url_for('blcdp.task_assignment', assignment_id=assignment.id))
    if len(content) > 50000:
        flash('Submission is too long.', 'danger')
        return redirect(url_for('blcdp.task_assignment', assignment_id=assignment.id))

    submission = BLCDPSubmission.query.filter_by(assignment_id=assignment.id).first()
    if submission is None:
        submission = BLCDPSubmission(
            window_id=window_id,
            assignment_id=assignment.id,
            student_user_id=current_user.id,
            status='submitted',
        )
        db.session.add(submission)
        db.session.flush()
        next_version = 1
    else:
        if submission.status == 'approved':
            flash('This submission is already approved.', 'warning')
            return redirect(url_for('blcdp.task_assignment', assignment_id=assignment.id))
        next_version = max([v.version_number for v in submission.versions] or [0]) + 1
        submission.status = 'submitted'

    version = BLCDPSubmissionVersion(
        window_id=window_id,
        submission_id=submission.id,
        version_number=next_version,
        text_content=content,
        submitted_by_user_id=current_user.id,
        submitted_at=datetime.utcnow(),
        source_status='submitted',
    )
    db.session.add(version)
    assignment.status = 'submitted'
    assignment.submitted_at = datetime.utcnow()
    db.session.flush()
    # AI evaluation starts automatically; the teacher reviews its result.
    queued_job = _queue_submission_evaluation(assignment, version, window_id)
    db.session.commit()

    write_audit(
        'blcdp_task_submitted',
        'blcdp_submission',
        str(submission.id),
        after={
            'assignment_id': assignment.id,
            'student_user_id': current_user.id,
            'version_number': next_version,
        },
    )
    flash(
        'Submission recorded. AI feedback is being prepared for your teacher to review.'
        if queued_job else 'Submission recorded.',
        'success',
    )
    return redirect(url_for('blcdp.task_assignment', assignment_id=assignment.id))


def _queue_submission_evaluation(assignment, version, window_id):
    """Queue background AI evaluation of a submission version. Returns the job or None."""
    rubric = rubric_for_task(assignment.task, window_id)
    if rubric is None:
        return None
    job = BLCDPEvaluationJob.query.filter_by(
        submission_version_id=version.id,
        rubric_id=rubric.id,
    ).first()
    if job is None:
        job = BLCDPEvaluationJob(
            window_id=window_id,
            job_type='submission',
            submission_version_id=version.id,
            rubric_id=rubric.id,
            status='pending',
        )
        db.session.add(job)
    return job


@blcdp_bp.route('/teacher/tasks')
@login_required
def teacher_task_queue():
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('You do not have permission to view the teacher task queue.', 'danger')
        return redirect(url_for('blcdp.assessments'))

    window_id = get_session_window_id()
    query = BLCDPTaskAssignment.query.filter(
        or_(BLCDPTaskAssignment.window_id == window_id, BLCDPTaskAssignment.window_id.is_(None)),
    )
    scope = _blcdp_teacher_student_ids()
    if scope is not None:
        query = query.filter(BLCDPTaskAssignment.student_user_id.in_(scope))
    assignments = query.order_by(BLCDPTaskAssignment.submitted_at.desc(), BLCDPTaskAssignment.due_at.asc()).all()
    return render_template('blcdp/teacher_task_queue.html', assignments=assignments)


@blcdp_bp.route('/submissions/<int:submission_id>/evaluation/request', methods=['POST'])
@login_required
def request_ai_evaluation(submission_id):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('Only a teacher or administrator can request AI evaluation.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))

    window_id = get_session_window_id()
    submission = BLCDPSubmission.query.filter(
        BLCDPSubmission.id == submission_id,
        or_(BLCDPSubmission.window_id == window_id, BLCDPSubmission.window_id.is_(None)),
    ).first()
    if submission is None:
        flash('Submission not found.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))
    if not _blcdp_teacher_can_access_student(submission.student_user_id):
        flash('You do not have permission to evaluate this submission.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))

    version = submission.versions[-1] if submission.versions else None
    if version is None:
        flash('The submission has no saved version.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))

    assignment = BLCDPTaskAssignment.query.get(submission.assignment_id)
    rubric = rubric_for_task(assignment.task, window_id)
    if rubric is None:
        flash('No approved rubric is available for this task.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))

    existing_job = BLCDPEvaluationJob.query.filter_by(
        submission_version_id=version.id,
        rubric_id=rubric.id,
    ).first()
    if existing_job is None:
        existing_job = BLCDPEvaluationJob(
            window_id=window_id,
            submission_version_id=version.id,
            rubric_id=rubric.id,
            status='awaiting_confirm',
        )
        db.session.add(existing_job)
        db.session.commit()

    write_audit(
        'blcdp_ai_evaluation_requested',
        'blcdp_evaluation_job',
        str(existing_job.id),
        after={'submission_id': submission.id, 'rubric_id': rubric.id},
    )
    flash('AI evaluation job queued.', 'success')
    return redirect(url_for('blcdp.confirm_ai_evaluation', job_id=existing_job.id))


@blcdp_bp.route('/evaluation/jobs/<int:job_id>', methods=['GET'])
@login_required
def confirm_ai_evaluation(job_id):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('You do not have permission to process AI evaluation.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))

    window_id = get_session_window_id()
    job = BLCDPEvaluationJob.query.filter(
        BLCDPEvaluationJob.id == job_id,
        or_(BLCDPEvaluationJob.window_id == window_id, BLCDPEvaluationJob.window_id.is_(None)),
    ).first()
    if job is None:
        flash('Evaluation job not found.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))
    version = BLCDPSubmissionVersion.query.get(job.submission_version_id)
    submission = BLCDPSubmission.query.get(version.submission_id) if version else None
    if submission is None or not _blcdp_teacher_can_access_student(submission.student_user_id):
        flash('You do not have permission to evaluate this submission.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))

    existing = BLCDPEvaluation.query.filter_by(job_id=job.id).first()
    if existing is not None:
        return redirect(url_for('blcdp.review_ai_evaluation', evaluation_id=existing.id))
    return render_template('blcdp/confirm_evaluation.html', job=job)


def _parse_evaluation_json(text, rubric_criteria):
    start = (text or '').find('{')
    end = (text or '').rfind('}')
    if start < 0 or end <= start:
        raise ValueError('AI response is not JSON')
    payload = json.loads((text or '')[start:end + 1])
    if not isinstance(payload, dict):
        raise ValueError('AI response is not a JSON object')
    criteria = payload.get('criteria')
    feedback = payload.get('feedback')
    confidence = payload.get('confidence')
    if not isinstance(criteria, list) or not isinstance(feedback, dict):
        raise ValueError('AI response is missing criteria or feedback')
    if confidence not in ('high', 'medium', 'low'):
        confidence = 'low'
    expected = {criterion.code: criterion.max_score for criterion in rubric_criteria}
    seen = set()
    for result in criteria:
        if not isinstance(result, dict):
            raise ValueError('Invalid criterion result')
        code = result.get('code')
        if code not in expected or code in seen:
            raise ValueError('AI response contains an unknown or duplicate rubric criterion')
        seen.add(code)
        score = result.get('score')
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
            raise ValueError('Criterion score must be numeric')
        if score < 0 or score > expected[code]:
            raise ValueError(f'Criterion score is outside 0–{expected[code]}')
    if seen != set(expected):
        raise ValueError('AI response is missing one or more rubric criteria')
    return {'criteria': criteria, 'feedback': feedback, 'confidence': confidence}


def _task_for_version(version):
    submission = BLCDPSubmission.query.get(version.submission_id)
    assignment = BLCDPTaskAssignment.query.get(submission.assignment_id) if submission else None
    return assignment.task if assignment is not None else None


def _execute_ai_evaluation_job(job):
    if job.job_type == 'diagnostic':
        return _execute_diagnostic_scoring_job(job)
    window_id = job.window_id
    version = BLCDPSubmissionVersion.query.get(job.submission_version_id)
    rubric = BLCDPRubric.query.get(job.rubric_id)
    if version is None or rubric is None:
        raise ValueError('Submission or approved rubric is unavailable.')

    from utils.ai.client import generate_outline_json_with_meta

    criteria = BLCDPRubricCriterion.query.filter_by(rubric_id=rubric.id).order_by(
        BLCDPRubricCriterion.sort_order.asc()
    ).all()
    if not criteria:
        raise ValueError('The approved rubric has no criteria.')
    system_prompt = (
        'You are an academic feedback evaluator. Assess only the submitted work against '
        'the approved rubric. Never invent facts, never claim human review, and produce '
        'constructive development feedback. Return valid JSON only.'
    )
    rubric_description = '\n'.join(
        f'- {criterion.code}: {criterion.title} — {criterion.description} (0–{criterion.max_score})'
        for criterion in criteria
    )
    task = _task_for_version(version)
    structure = task.answer_structure if task is not None else None
    guideline_note = ''
    if structure in lcdp_guideline.STRUCTURES:
        spec = lcdp_guideline.STRUCTURES[structure]
        guideline_note = (
            f'The student had to answer in the {spec["name"]} (Answer Guideline {spec["section"]}). '
            'The rubric criteria are the parts of that structure. In each deficiency and correction, '
            f'name the part (e.g. "{spec["parts"][0][1]}") and the guideline rule it misses. '
            f'Presentation rules: {" ".join(lcdp_guideline.PRESENTATION_RULES[2:6])}\n'
        )
    user_prompt = (
        f'Task competency: {rubric.title}\n'
        + (f'Task: {task.title}\nInstructions: {task.instructions[:4000]}\n' if task is not None else '')
        + guideline_note
        + f'Approved rubric version: {rubric.version}\n'
        f'{rubric_description}\n\n'
        'Student submission:\n'
        f'{version.text_content or ""}\n\n'
        'Return JSON with keys: criteria (array containing every rubric criterion exactly once, '
        'with its exact code and a numeric score within that criterion\'s stated range; include '
        'code, score, evidence, deficiency, recommended_action), feedback '
        '(strengths, deficiencies, why_it_matters, corrections, further_practice), confidence.'
    )
    result = generate_outline_json_with_meta(
        system_prompt,
        user_prompt,
        max_tokens=1800,
        max_retries=1,
    )
    payload = _parse_evaluation_json(result.get('text') or '', criteria)
    evaluation = BLCDPEvaluation(
        window_id=window_id,
        job_id=job.id,
        submission_version_id=version.id,
        rubric_id=rubric.id,
        status='provisional',
        score_json=json.dumps(payload['criteria'], ensure_ascii=False),
        feedback_json=json.dumps(payload['feedback'], ensure_ascii=False),
        confidence=payload['confidence'],
        provider=result.get('provider'),
        model_name=result.get('model_name'),
        prompt_version=job.prompt_version,
        rubric_version=rubric.version,
    )
    job.status = 'completed'
    job.provider = result.get('provider')
    job.model_name = result.get('model_name')
    db.session.add(evaluation)
    db.session.flush()
    # The AI decision applies at once; some are flagged for the teacher to look at.
    lcdp_progression.auto_apply_evaluation(evaluation, window_id)
    db.session.commit()
    write_audit(
        'blcdp_ai_evaluation_completed',
        'blcdp_evaluation',
        str(evaluation.id),
        after={
            'submission_version_id': version.id,
            'rubric_id': rubric.id,
            'provider': evaluation.provider,
            'model_name': evaluation.model_name,
        },
    )
    return evaluation


def _diagnostic_rubric_text(item):
    try:
        rubric = json.loads(item.rubric_json or '{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        rubric = {}
    if isinstance(rubric, dict) and rubric:
        text = json.dumps(rubric, ensure_ascii=False)[:3000]
        structure = rubric.get('answer_structure')
        if structure in lcdp_guideline.STRUCTURES:
            # Score the answer part by part of its guideline structure.
            text += (
                f'\nExpected answer structure: {lcdp_guideline.structure_text(structure)}\n'
                'Spread the marks over these parts and, in the note, name the part that is '
                'weakest or missing.'
            )
        return text
    return 'Score the clarity, accuracy and use of supporting reasons for the competency.'


def _parse_diagnostic_scores(text, items_by_id):
    payload = _parse_ai_json_object(text)
    results = payload.get('items') if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise ValueError('AI scoring did not return an items list.')
    scores = {}
    for result in results:
        if not isinstance(result, dict):
            raise ValueError('AI returned an invalid item score.')
        item_id = result.get('item_id')
        if isinstance(item_id, str) and item_id.isdigit():
            item_id = int(item_id)
        if item_id not in items_by_id or item_id in scores:
            raise ValueError('AI scored an unknown or duplicate item.')
        score = result.get('score')
        maximum = items_by_id[item_id].max_score
        if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
            raise ValueError('Item score must be numeric.')
        if not 0 <= score <= maximum:
            raise ValueError(f'Item score must be between 0 and {maximum}.')
        note = result.get('note')
        scores[item_id] = {
            'score': float(score),
            'note': note.strip()[:1500] if isinstance(note, str) else '',
        }
    if set(scores) != set(items_by_id):
        raise ValueError('AI did not score every written answer.')
    confidence = payload.get('confidence') if isinstance(payload, dict) else None
    scores['_confidence'] = confidence if confidence in ('high', 'medium', 'low') else 'medium'
    return scores


def _execute_diagnostic_scoring_job(job):
    """Score a diagnostic attempt's written answers. The teacher confirms them next."""
    attempt = BLCDPAssessmentAttempt.query.get(job.attempt_id)
    if attempt is None:
        raise ValueError('The diagnostic attempt is no longer available.')
    responses = lcdp_cycle.written_responses(attempt.id)
    if not responses:
        job.status = 'completed'
        db.session.commit()
        return None
    items_by_id = {
        item.id: item for item in BLCDPAssessmentItem.query.filter(
            BLCDPAssessmentItem.id.in_([response.item_id for response in responses]),
        ).all()
    }
    from utils.ai.client import generate_outline_json_with_meta

    blocks = []
    for response in responses:
        item = items_by_id[response.item_id]
        competency = item.subcompetency
        blocks.append(
            f'item_id: {item.id}\n'
            f'Competency: {competency.name if competency else ""}\n'
            f'Question: {item.prompt}\n'
            f'Scoring guidance: {_diagnostic_rubric_text(item)}\n'
            f'Maximum score: {item.max_score}\n'
            f'Student answer: {(response.response_text or "")[:6000]}'
        )
    system_prompt = (
        'You are a careful legal-education assessor scoring diagnostic answers. Score only '
        'what each answer shows against its guidance. Be fair to short but correct answers, '
        'never invent facts about the student, and return valid JSON only.'
    )
    user_prompt = (
        'Score every written answer below. Return JSON: {"items":[{"item_id":123,'
        '"score":1.5,"note":"one or two sentences: what the answer shows and what is missing"}],'
        '"confidence":"high|medium|low"}. Use low confidence when answers are ambiguous or the '
        'guidance does not fit them. '
        'Each score must be between 0 and that item\'s maximum score.\n\n'
        + '\n\n---\n\n'.join(blocks)
    )
    result = generate_outline_json_with_meta(system_prompt, user_prompt, max_tokens=2500, max_retries=1)
    scores = _parse_diagnostic_scores(result.get('text') or '', items_by_id)
    confidence = scores.pop('_confidence')
    auto_confirm = confidence != 'low'
    for response in responses:
        try:
            metadata = json.loads(response.evidence_json or '{}')
        except (TypeError, ValueError, json.JSONDecodeError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        metadata['ai_score'] = scores[response.item_id]['score']
        metadata['ai_note'] = scores[response.item_id]['note']
        metadata['ai_confidence'] = confidence
        response.evidence_json = json.dumps(metadata, ensure_ascii=False)
        if response.score_status == 'scored':
            continue
        if auto_confirm:
            item = items_by_id[response.item_id]
            response.score = scores[response.item_id]['score']
            response.score_status = 'scored'
            for evidence in BLCDPCompetencyEvidence.query.filter_by(
                attempt_id=attempt.id, response_id=response.id,
            ).all():
                evidence.score = response.score
                evidence.max_score = item.max_score
                evidence.measurement_status = 'ai_scored'
                evidence.evidence_summary = f'AI score {response.score:g}/{item.max_score}.'
        else:
            response.score_status = 'ai_scored'
    job.status = 'completed'
    job.provider = result.get('provider')
    job.model_name = result.get('model_name')
    if auto_confirm:
        db.session.flush()
        profile = _build_competency_profile(attempt, job.window_id)
        profile.status = 'confirmed'
        profile.measurement_notes = (
            'Objective answers are scored automatically; written answers were scored by AI. '
            'For learning guidance only.'
        )
        db.session.add(profile)
    lcdp_cycle.refresh_cycle_for_attempt(attempt.id)
    db.session.commit()
    if auto_confirm:
        _auto_plan_for_attempt(attempt.id, job.window_id)
    write_audit(
        'blcdp_cycle_diagnostic_ai_scored',
        'blcdp_assessment_attempt',
        str(attempt.id),
        after={'job_id': job.id, 'item_count': len(responses), 'provider': job.provider},
    )
    return None


def _auto_plan_for_attempt(attempt_id, window_id):
    """AI drafts the plan from a confirmed diagnosis and opens it at once.

    On failure the round stays at 'plan to draft' for the teacher.
    """
    attempt = BLCDPAssessmentAttempt.query.get(attempt_id)
    diagnostic = BLCDPDiagnosticAssignment.query.filter_by(attempt_id=attempt_id).first()
    if attempt is None or diagnostic is None:
        return None
    owner_id = diagnostic.assigned_by_user_id
    try:
        plan = _create_ai_development_plan_from_attempt(attempt, owner_id, window_id)
        if plan is None or plan.status == 'approved':
            db.session.commit()
            return plan
        db.session.flush()
        plan.status = 'approved'
        plan.approved_by_user_id = owner_id
        plan.approved_at = datetime.utcnow()
        lcdp_cycle.open_first_entries(plan, window_id, owner_id)
        db.session.flush()
        lcdp_cycle.refresh_cycle_for_plan(plan)
        db.session.commit()
    except Exception:  # noqa: BLE001 - the teacher can draft the plan instead
        db.session.rollback()
        current_app.logger.exception('LCDP automatic plan drafting failed for attempt %s', attempt_id)
        return None
    write_audit('blcdp_cycle_plan_auto_approved', 'blcdp_development_plan', str(plan.id),
                after={'source_attempt_id': attempt_id, 'entry_count': len(plan.entries)})
    return plan


def _claim_and_execute_ai_job(job_id):
    claimed = BLCDPEvaluationJob.query.filter(
        BLCDPEvaluationJob.id == job_id,
        BLCDPEvaluationJob.status == 'pending',
    ).update(
        {'status': 'running', 'error_message': None},
        synchronize_session=False,
    )
    db.session.commit()
    if claimed != 1:
        return False
    job = BLCDPEvaluationJob.query.get(job_id)
    try:
        _execute_ai_evaluation_job(job)
    except Exception as exc:
        db.session.rollback()
        job = BLCDPEvaluationJob.query.get(job_id)
        if job:
            job.status = 'failed'
            job.error_message = str(exc)[:1000]
            if job.job_type == 'diagnostic':
                lcdp_cycle.refresh_cycle_for_attempt(job.attempt_id)
            db.session.commit()
        current_app.logger.exception('BLCDP AI evaluation job %s failed', job_id)
    return True


@blcdp_bp.cli.command('evaluation-worker')
@click.option('--once', 'run_once', is_flag=True, help='Process one pending evaluation and exit.')
@click.option('--poll-interval', default=5, type=click.IntRange(min=1, max=300), show_default=True)
def blcdp_evaluation_worker(run_once, poll_interval):
    """Process queued BLCDP AI evaluation jobs from the database."""
    while True:
        stale_before = datetime.utcnow() - timedelta(minutes=30)
        stale_jobs = BLCDPEvaluationJob.query.filter(
            BLCDPEvaluationJob.status == 'running',
            BLCDPEvaluationJob.updated_at < stale_before,
        ).all()
        for stale_job in stale_jobs:
            stale_job.status = 'failed'
            stale_job.error_message = 'Worker stopped before completing the job; it can be retried.'
        if stale_jobs:
            db.session.commit()

        job_id = db.session.query(BLCDPEvaluationJob.id).filter_by(
            status='pending'
        ).order_by(BLCDPEvaluationJob.created_at.asc()).first()
        if job_id:
            _claim_and_execute_ai_job(job_id[0])
            continue
        if run_once:
            break
        time.sleep(poll_interval)


@blcdp_bp.route('/evaluation/jobs/<int:job_id>/process', methods=['POST'])
@login_required
def process_ai_evaluation(job_id):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('You do not have permission to process AI evaluation.', 'danger')
        return redirect(url_for('blcdp.assessments'))

    window_id = get_session_window_id()
    job = BLCDPEvaluationJob.query.filter(
        BLCDPEvaluationJob.id == job_id,
        or_(BLCDPEvaluationJob.window_id == window_id, BLCDPEvaluationJob.window_id.is_(None)),
    ).first()
    if job is None:
        flash('Evaluation job not found.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))
    version = BLCDPSubmissionVersion.query.get(job.submission_version_id)
    submission = BLCDPSubmission.query.get(version.submission_id) if version else None
    if submission is None or not _blcdp_teacher_can_access_student(submission.student_user_id):
        flash('You do not have permission to evaluate this submission.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))

    existing = BLCDPEvaluation.query.filter_by(job_id=job.id).first()
    if existing is not None:
        return redirect(url_for('blcdp.review_ai_evaluation', evaluation_id=existing.id))
    if job.status in ('awaiting_confirm', 'failed'):
        job.status = 'pending'
        job.error_message = None
        db.session.commit()
        flash('AI evaluation added to the background queue.', 'success')
    else:
        flash('This AI evaluation is already queued or running.', 'info')
        return redirect(url_for('blcdp.teacher_task_queue'))
    return redirect(url_for('blcdp.teacher_dashboard'))


@blcdp_bp.route('/evaluations/<int:evaluation_id>')
@login_required
def review_ai_evaluation(evaluation_id):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('You do not have permission to review AI evaluations.', 'danger')
        return redirect(url_for('blcdp.assessments'))

    window_id = get_session_window_id()
    evaluation = BLCDPEvaluation.query.filter(
        BLCDPEvaluation.id == evaluation_id,
        or_(BLCDPEvaluation.window_id == window_id, BLCDPEvaluation.window_id.is_(None)),
    ).first()
    if evaluation is None:
        flash('Evaluation not found.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))
    student_user_id = _blcdp_evaluation_student_id(evaluation)
    if student_user_id is None or not _blcdp_teacher_can_access_student(student_user_id):
        flash('You do not have permission to review this evaluation.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))

    try:
        criteria = json.loads(evaluation.score_json)
        feedback = json.loads(evaluation.feedback_json)
    except (TypeError, ValueError, json.JSONDecodeError):
        criteria = []
        feedback = {}
    rubric_criteria = BLCDPRubricCriterion.query.filter_by(
        rubric_id=evaluation.rubric_id
    ).all()
    criterion_max_scores = {criterion.code: criterion.max_score for criterion in rubric_criteria}
    ai_scores = {
        item.get('code'): item.get('score')
        for item in criteria
        if isinstance(item, dict) and isinstance(item.get('score'), (int, float))
    }
    version = BLCDPSubmissionVersion.query.get(evaluation.submission_version_id)
    submission = BLCDPSubmission.query.get(version.submission_id) if version else None
    assignment = BLCDPTaskAssignment.query.get(submission.assignment_id) if submission else None
    followups_left = None
    if assignment is not None and assignment.plan_entry_id:
        entry = BLCDPPlanEntry.query.get(assignment.plan_entry_id)
        if entry is not None:
            followups_left = max(0, lcdp_cycle.MAX_FOLLOWUPS_PER_COMPETENCY - lcdp_cycle.followup_count(
                entry.plan, assignment.task.subcompetency_id,
            ))

    return render_template(
        'blcdp/review_evaluation.html',
        evaluation=evaluation,
        criteria=criteria,
        feedback=feedback,
        criterion_max_scores=criterion_max_scores,
        ai_recommendation=lcdp_cycle.mastery_from_scores(ai_scores, criterion_max_scores),
        mastery_threshold=lcdp_cycle.MASTERY_THRESHOLD,
        assignment=assignment,
        submission_text=version.text_content if version else '',
        followups_left=followups_left,
        ai_outcome=lcdp_progression.stored_outcome(evaluation),
        tutor_counts=tutor_usage(assignment.id) if assignment else None,
        is_check_task=lcdp_cycle.is_check_task(assignment.task) if assignment else False,
    )


def _apply_teacher_review(evaluation, decision, mastery, teacher_feedback, window_id,
                          was_auto_applied, ai_outcome):
    """Make the plan match the teacher's decision, undoing an AI outcome where it differs."""
    version, submission, assignment, entry = lcdp_progression._context(evaluation)
    if submission is None or assignment is None:
        return
    same_as_ai = (
        was_auto_applied and decision in ('approved', 'amended')
        and ai_outcome.get('mastery') == mastery
    )
    if same_as_ai:
        return
    if was_auto_applied:
        kept = lcdp_progression.revert_task_outcome(evaluation, ai_outcome)
        if kept:
            flash('The student already started the task opened by AI, so it was kept.', 'info')
        if entry is not None:
            entry.status = 'assigned'
            entry.mastery_status = None
    if decision in ('approved', 'amended'):
        outcome = lcdp_progression.apply_task_outcome(
            evaluation, mastery, window_id, current_user.id, teacher_feedback,
        )
        if outcome.get('note'):
            flash(outcome['note'], 'warning')
        return
    # Revision: the student redoes this task. Rejected: the AI result is set aside.
    submission.status = 'revision_required' if decision == 'revision_required' else 'submitted'
    assignment.status = 'revision_required' if decision == 'revision_required' else 'submitted'
    assignment.completed_at = None
    if entry is not None:
        entry.status = 'assigned'
        entry.mastery_status = None
        db.session.flush()
        lcdp_cycle.refresh_cycle_for_plan(entry.plan)


@blcdp_bp.route('/evaluations/<int:evaluation_id>/confirm', methods=['POST'])
@login_required
def confirm_ai_decision(evaluation_id):
    """One-click teacher confirmation of a flagged AI decision."""
    if not _blcdp_teacher_allowed():
        abort(403)
    window_id = get_session_window_id()
    evaluation = BLCDPEvaluation.query.filter(
        BLCDPEvaluation.id == evaluation_id,
        or_(BLCDPEvaluation.window_id == window_id, BLCDPEvaluation.window_id.is_(None)),
    ).first()
    student_user_id = _blcdp_evaluation_student_id(evaluation) if evaluation else None
    if evaluation is None or student_user_id is None or not _blcdp_teacher_can_access_student(student_user_id):
        flash('Evaluation not found.', 'danger')
        return redirect(url_for('blcdp.review_sample'))
    if evaluation.status == 'ai_applied' and evaluation.reviewed_at is None:
        outcome = lcdp_progression.stored_outcome(evaluation)
        evaluation.status = 'approved'
        evaluation.reviewed_by_user_id = current_user.id
        evaluation.reviewed_at = datetime.utcnow()
        evaluation.teacher_override_json = json.dumps({
            'decision': 'approved', 'confirmed_ai': True,
            'mastery': outcome.get('mastery'), 'ai_outcome': outcome,
        }, ensure_ascii=False)
        db.session.commit()
        write_audit('blcdp_ai_decision_confirmed', 'blcdp_evaluation', str(evaluation.id),
                    after={'reviewed_by_user_id': current_user.id, 'flag_reason': evaluation.flag_reason})
        flash('AI decision confirmed.', 'success')
    return redirect(_safe_next('blcdp.review_sample'))


@blcdp_bp.route('/evaluations/<int:evaluation_id>/review', methods=['POST'])
@login_required
def finalize_ai_evaluation(evaluation_id):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('You do not have permission to review AI evaluations.', 'danger')
        return redirect(url_for('blcdp.assessments'))

    window_id = get_session_window_id()
    evaluation = BLCDPEvaluation.query.filter(
        BLCDPEvaluation.id == evaluation_id,
        or_(BLCDPEvaluation.window_id == window_id, BLCDPEvaluation.window_id.is_(None)),
    ).first()
    if evaluation is None:
        flash('Evaluation not found.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))
    student_user_id = _blcdp_evaluation_student_id(evaluation)
    if student_user_id is None or not _blcdp_teacher_can_access_student(student_user_id):
        flash('You do not have permission to review this evaluation.', 'danger')
        return redirect(url_for('blcdp.teacher_task_queue'))

    if evaluation.reviewed_at is not None or evaluation.status not in ('provisional', 'ai_applied'):
        flash('This evaluation has already been reviewed.', 'info')
        return redirect(url_for('blcdp.review_ai_evaluation', evaluation_id=evaluation.id))
    was_auto_applied = evaluation.status == 'ai_applied'
    ai_outcome = lcdp_progression.stored_outcome(evaluation) if was_auto_applied else {}

    decision = (request.form.get('decision') or '').strip()
    if decision not in ('approved', 'amended', 'rejected', 'revision_required'):
        flash('Choose a valid review decision.', 'danger')
        return redirect(url_for('blcdp.review_ai_evaluation', evaluation_id=evaluation.id))

    try:
        ai_criteria = json.loads(evaluation.score_json or '[]')
    except (TypeError, ValueError, json.JSONDecodeError):
        ai_criteria = []
    rubric_criteria = BLCDPRubricCriterion.query.filter_by(rubric_id=evaluation.rubric_id).all()
    criterion_limits = {criterion.code: criterion.max_score for criterion in rubric_criteria}
    teacher_scores = {}
    if len(ai_criteria) != len(criterion_limits):
        flash('The rubric score set is incomplete; request a new AI evaluation.', 'danger')
        return redirect(url_for('blcdp.review_ai_evaluation', evaluation_id=evaluation.id))
    for criterion in ai_criteria:
        code = criterion.get('code')
        raw_score = (request.form.get(f'teacher_score_{code}') or '').strip()
        try:
            score = float(raw_score)
        except (TypeError, ValueError):
            flash(f'Enter your score for rubric criterion {code}.', 'danger')
            return redirect(url_for('blcdp.review_ai_evaluation', evaluation_id=evaluation.id))
        if code not in criterion_limits or not math.isfinite(score) or not 0 <= score <= criterion_limits[code]:
            flash(f'Teacher score for {code} must be between 0 and {criterion_limits.get(code, 0)}.', 'danger')
            return redirect(url_for('blcdp.review_ai_evaluation', evaluation_id=evaluation.id))
        teacher_scores[code] = score

    score_differences = []
    for criterion in ai_criteria:
        code = criterion['code']
        maximum = criterion_limits[code]
        if maximum:
            ai_ratio = float(criterion['score']) / maximum
            teacher_ratio = teacher_scores[code] / maximum
            difference = abs(ai_ratio - teacher_ratio)
            if difference >= 0.25:
                score_differences.append({
                    'criterion_code': code,
                    'ai_score': criterion['score'],
                    'teacher_score': teacher_scores[code],
                    'normalized_difference': round(difference, 3),
                })

    teacher_feedback = (request.form.get('teacher_feedback') or '').strip()
    mastery = (request.form.get('mastery') or '').strip()
    if mastery not in ('mastered', 'more_practice'):
        mastery = lcdp_cycle.mastery_from_scores(teacher_scores, criterion_limits)
    evaluation.status = decision
    evaluation.reviewed_by_user_id = current_user.id
    evaluation.reviewed_at = datetime.utcnow()
    evaluation.teacher_override_json = json.dumps({
        'decision': decision,
        'feedback': teacher_feedback,
        'criterion_scores': teacher_scores,
        'mastery': mastery if decision in ('approved', 'amended') else None,
        'ai_outcome': ai_outcome or None,
    }, ensure_ascii=False)

    if score_differences:
        db.session.add(BLCDPFairnessEvent(
            window_id=window_id,
            evaluation_id=evaluation.id,
            event_type='ai_teacher_disagreement',
            severity='high' if any(item['normalized_difference'] >= 0.5 for item in score_differences) else 'review',
            details_json=json.dumps({
                'summary': 'AI and teacher rubric scores differ materially.',
                'criterion_differences': score_differences,
            }, ensure_ascii=False),
            disposition='open',
        ))

    _apply_teacher_review(evaluation, decision, mastery, teacher_feedback, window_id,
                          was_auto_applied, ai_outcome)
    db.session.commit()
    write_audit(
        'blcdp_ai_evaluation_reviewed',
        'blcdp_evaluation',
        str(evaluation.id),
        after={'decision': decision, 'reviewed_by_user_id': current_user.id},
    )
    flash('Evaluation review saved.', 'success')
    return redirect(url_for('blcdp.review_ai_evaluation', evaluation_id=evaluation.id))


@blcdp_bp.route('/dashboard')
@login_required
def student_dashboard():
    window_id = get_session_window_id()
    pilot_invitations = BLCDPPilotParticipant.query.join(
        BLCDPPilot, BLCDPPilot.id == BLCDPPilotParticipant.pilot_id
    ).filter(
        BLCDPPilotParticipant.student_user_id == current_user.id,
        BLCDPPilotParticipant.consent_status.in_(('pending', 'consented')),
        BLCDPPilotParticipant.status.in_(('invited', 'active')),
        or_(BLCDPPilot.window_id == window_id, BLCDPPilot.window_id.is_(None)),
    ).order_by(BLCDPPilotParticipant.created_at.desc()).all()
    for participant in pilot_invitations:
        try:
            pilot_readiness = json.loads(participant.pilot.readiness_json or '{}')
        except (TypeError, ValueError, json.JSONDecodeError):
            pilot_readiness = {}
        participant.evidence_retention_days = pilot_readiness.get('evidence_retention_days')
        participant.consent_notice = pilot_readiness.get('consent_notice', '')
    attempts = BLCDPAssessmentAttempt.query.filter(
        BLCDPAssessmentAttempt.student_user_id == current_user.id,
        or_(BLCDPAssessmentAttempt.window_id == window_id, BLCDPAssessmentAttempt.window_id.is_(None)),
    ).order_by(BLCDPAssessmentAttempt.started_at.desc()).all()
    diagnostic_assignments = BLCDPDiagnosticAssignment.query.filter(
        BLCDPDiagnosticAssignment.student_user_id == current_user.id,
        BLCDPDiagnosticAssignment.status.in_(('assigned', 'in_progress', 'completed')),
        or_(
            BLCDPDiagnosticAssignment.window_id == window_id,
            BLCDPDiagnosticAssignment.window_id.is_(None),
        ),
    ).order_by(BLCDPDiagnosticAssignment.assigned_at.desc()).all()
    assignments = BLCDPTaskAssignment.query.filter(
        BLCDPTaskAssignment.student_user_id == current_user.id,
        or_(BLCDPTaskAssignment.window_id == window_id, BLCDPTaskAssignment.window_id.is_(None)),
    ).order_by(BLCDPTaskAssignment.due_at.asc()).all()
    plans = BLCDPDevelopmentPlan.query.filter(
        BLCDPDevelopmentPlan.student_user_id == current_user.id,
        or_(BLCDPDevelopmentPlan.window_id == window_id, BLCDPDevelopmentPlan.window_id.is_(None)),
    ).order_by(BLCDPDevelopmentPlan.created_at.desc()).all()

    status_counts = {}
    overdue_count = 0
    now = datetime.utcnow()
    for assignment in assignments:
        status_counts[assignment.status] = status_counts.get(assignment.status, 0) + 1
        if assignment.due_at and assignment.due_at < now and assignment.status not in ('completed', 'approved'):
            overdue_count += 1

    # My journey: the student's current round and what to do next.
    lcdp_cycle.ensure_cycles(window_id, [current_user.id])
    cycles = lcdp_cycle.student_cycles(current_user.id, window_id)
    journey = lcdp_cycle.cycle_summary(cycles[0]) if cycles else None
    db.session.commit()
    journey_overview = ''
    open_tasks = []
    recent_feedback = []
    if journey and journey['cycle'].plan is not None and journey['cycle'].plan.status == 'approved':
        plan = journey['cycle'].plan
        journey_overview, _ = lcdp_cycle.parse_rationale(plan)
        entry_ids = [entry.id for entry in plan.entries]
        open_tasks = BLCDPTaskAssignment.query.filter(
            BLCDPTaskAssignment.plan_entry_id.in_(entry_ids or [-1]),
            BLCDPTaskAssignment.status != 'completed',
        ).order_by(BLCDPTaskAssignment.due_at.asc(), BLCDPTaskAssignment.id.asc()).all()
        reviewed = BLCDPEvaluation.query.join(
            BLCDPSubmissionVersion, BLCDPSubmissionVersion.id == BLCDPEvaluation.submission_version_id,
        ).join(
            BLCDPSubmission, BLCDPSubmission.id == BLCDPSubmissionVersion.submission_id,
        ).join(
            BLCDPTaskAssignment, BLCDPTaskAssignment.id == BLCDPSubmission.assignment_id,
        ).filter(
            BLCDPTaskAssignment.plan_entry_id.in_(entry_ids or [-1]),
            BLCDPEvaluation.status.in_(('approved', 'amended', 'revision_required', 'ai_applied')),
        ).order_by(BLCDPEvaluation.created_at.desc()).limit(3).all()
        for evaluation in reviewed:
            try:
                override = json.loads(evaluation.teacher_override_json or '{}')
                ai_feedback = json.loads(evaluation.feedback_json or '{}')
            except (TypeError, ValueError, json.JSONDecodeError):
                override, ai_feedback = {}, {}
            version = BLCDPSubmissionVersion.query.get(evaluation.submission_version_id)
            submission = BLCDPSubmission.query.get(version.submission_id) if version else None
            assignment = BLCDPTaskAssignment.query.get(submission.assignment_id) if submission else None
            recent_feedback.append({
                'task_title': assignment.task.title if assignment else 'Task',
                'assignment_id': assignment.id if assignment else None,
                'decision': evaluation.status,
                'mastery': override.get('mastery') or (override.get('ai_outcome') or {}).get('mastery'),
                'teacher_feedback': override.get('feedback') or '',
                'next_step': (
                    ai_feedback.get('further_practice') or ai_feedback.get('corrections') or ''
                    if isinstance(ai_feedback, dict) else ''
                ),
            })

    return render_template(
        'blcdp/student_dashboard.html',
        journey=journey,
        journey_overview=journey_overview,
        journey_steps=lcdp_cycle.STEPS,
        open_tasks=open_tasks,
        recent_feedback=recent_feedback,
        past_cycles=cycles[1:],
        attempts=attempts,
        diagnostic_assignments=diagnostic_assignments,
        assignments=assignments,
        plans=plans,
        pilot_invitations=pilot_invitations,
        status_counts=status_counts,
        overdue_count=overdue_count,
        is_student_account='student' in set(parse_roles(current_user.role)),
    )


@blcdp_bp.route('/teacher/dashboard')
@login_required
def teacher_dashboard():
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('You do not have permission to view the teacher dashboard.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    window_id = get_session_window_id()
    scope = _blcdp_teacher_student_ids()
    assignments_query = BLCDPTaskAssignment.query.filter(
        or_(BLCDPTaskAssignment.window_id == window_id, BLCDPTaskAssignment.window_id.is_(None)),
    )
    plans_query = BLCDPDevelopmentPlan.query.filter(
        BLCDPDevelopmentPlan.status == 'proposed',
        or_(BLCDPDevelopmentPlan.window_id == window_id, BLCDPDevelopmentPlan.window_id.is_(None)),
    )
    diagnostic_query = BLCDPDiagnosticAssignment.query.filter(
        or_(BLCDPDiagnosticAssignment.window_id == window_id, BLCDPDiagnosticAssignment.window_id.is_(None)),
    )
    evaluations_query = lcdp_progression.pending_teacher_evaluations(BLCDPEvaluation.query.filter(
        or_(BLCDPEvaluation.window_id == window_id, BLCDPEvaluation.window_id.is_(None)),
    ))
    if scope is not None:
        assignments_query = assignments_query.filter(BLCDPTaskAssignment.student_user_id.in_(scope))
        plans_query = plans_query.filter(BLCDPDevelopmentPlan.student_user_id.in_(scope))
        diagnostic_query = diagnostic_query.filter(BLCDPDiagnosticAssignment.student_user_id.in_(scope))
        evaluations_query = evaluations_query.join(
            BLCDPSubmissionVersion, BLCDPSubmissionVersion.id == BLCDPEvaluation.submission_version_id
        ).join(
            BLCDPSubmission, BLCDPSubmission.id == BLCDPSubmissionVersion.submission_id
        ).join(
            BLCDPTaskAssignment, BLCDPTaskAssignment.id == BLCDPSubmission.assignment_id
        ).filter(BLCDPTaskAssignment.student_user_id.in_(scope))
    assignments = assignments_query.order_by(
        BLCDPTaskAssignment.submitted_at.desc(), BLCDPTaskAssignment.due_at.asc()
    ).all()
    priority_now = datetime.utcnow()
    assignments.sort(key=lambda assignment: (
        0 if assignment.due_at and assignment.due_at < priority_now
        and assignment.status not in ('completed', 'approved')
        else 1 if assignment.status in ('submitted', 'revision_required') else 2,
        assignment.due_at or datetime.max,
    ))
    pending_evaluations = evaluations_query.order_by(BLCDPEvaluation.created_at.desc()).all()
    for evaluation in pending_evaluations:
        version = BLCDPSubmissionVersion.query.get(evaluation.submission_version_id)
        submission = BLCDPSubmission.query.get(version.submission_id) if version else None
        assignment = BLCDPTaskAssignment.query.get(submission.assignment_id) if submission else None
        evaluation.student_name = (
            assignment.student.full_name if assignment and assignment.student else 'Student'
        )
    queue_query = BLCDPEvaluationJob.query.filter(
        BLCDPEvaluationJob.job_type == 'submission',
        BLCDPEvaluationJob.status.in_(('awaiting_confirm', 'pending', 'running', 'failed')),
        or_(BLCDPEvaluationJob.window_id == window_id, BLCDPEvaluationJob.window_id.is_(None)),
    )
    if scope is not None:
        queue_query = queue_query.join(
            BLCDPSubmissionVersion,
            BLCDPSubmissionVersion.id == BLCDPEvaluationJob.submission_version_id,
        ).join(
            BLCDPSubmission,
            BLCDPSubmission.id == BLCDPSubmissionVersion.submission_id,
        ).filter(BLCDPSubmission.student_user_id.in_(scope))
    evaluation_jobs = queue_query.order_by(BLCDPEvaluationJob.created_at.asc()).limit(50).all()
    plans = plans_query.order_by(BLCDPDevelopmentPlan.created_at.desc()).all()
    diagnostic_assignments = diagnostic_query.order_by(
        BLCDPDiagnosticAssignment.status.in_(
            ('pending_generation', 'generating', 'generation_failed', 'review')
        ).desc(),
        BLCDPDiagnosticAssignment.assigned_at.desc(),
    ).limit(100).all()

    now = datetime.utcnow()
    overdue_count = sum(
        1 for assignment in assignments
        if assignment.due_at and assignment.due_at < now
        and assignment.status not in ('completed', 'approved')
    )
    status_counts = {}
    for assignment in assignments:
        status_counts[assignment.status] = status_counts.get(assignment.status, 0) + 1

    # Cycle queue: one row per student, at the student's latest round.
    lcdp_cycle.ensure_cycles(window_id, scope)
    cycle_rows = [lcdp_cycle.cycle_summary(cycle) for cycle in lcdp_cycle.latest_cycles(window_id, scope)]
    db.session.commit()
    for row in cycle_rows:
        diagnostic = row['cycle'].diagnostic_assignment
        row['can_delete_test'] = bool(diagnostic) and lcdp_deletion.can_delete_test(diagnostic, current_user.id)
        row['test_impact'] = lcdp_deletion.test_impact(diagnostic) if row['can_delete_test'] else None
        plan = row['cycle'].plan
        row['can_delete_plan'] = plan is not None and lcdp_deletion.can_delete_plan(plan, current_user.id)
        row['plan_impact'] = lcdp_deletion.plan_impact(plan) if row['can_delete_plan'] else None
    show = request.args.get('show', 'mine')
    if show not in ('mine', 'all'):
        show = 'mine'
    stage_filter = request.args.get('stage_id', type=int)
    waiting_count = sum(1 for row in cycle_rows if row['waiting_on'] == 'teacher')
    visible_rows = [
        row for row in cycle_rows
        if (show == 'all' or row['waiting_on'] == 'teacher')
        and (not stage_filter or row['cycle'].stage_id == stage_filter)
    ]
    visible_rows.sort(key=lambda row: (
        0 if row['waiting_on'] == 'teacher' else 1,
        row['step_index'],
        (row['cycle'].student.full_name or '') if row['cycle'].student else '',
    ))
    cycle_stages = BLCDPStage.query.filter(
        BLCDPStage.is_active.is_(True),
        or_(BLCDPStage.window_id == window_id, BLCDPStage.window_id.is_(None)),
    ).order_by(BLCDPStage.sort_order.asc(), BLCDPStage.id.asc()).all()

    return render_template(
        'blcdp/teacher_dashboard.html',
        cycle_rows=visible_rows,
        cycle_total=len(cycle_rows),
        cycle_waiting_count=waiting_count,
        flagged_count=sum(1 for e in pending_evaluations if e.status == 'ai_applied'),
        cycle_show=show,
        cycle_stage_filter=stage_filter,
        cycle_stages=cycle_stages,
        cycle_steps=lcdp_cycle.STEPS,
        can_see_governance=bool(roles & {'admin', 'head', 'dean'}),
        assignments=assignments,
        pending_evaluations=pending_evaluations,
        evaluation_jobs=evaluation_jobs,
        plans=plans,
        diagnostic_assignments=diagnostic_assignments,
        urgent_assignments=assignments[:10],
        overdue_count=overdue_count,
        status_counts=status_counts,
    )


@blcdp_bp.route('/teacher/diagnostic-assignments/<int:assignment_id>/monitor')
@login_required
def monitor_diagnostic_attempt(assignment_id):
    if not _blcdp_teacher_allowed():
        flash('Only a teacher or administrator can monitor BLCDP tests.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    window_id = get_session_window_id()
    assignment = BLCDPDiagnosticAssignment.query.filter(
        BLCDPDiagnosticAssignment.id == assignment_id,
        BLCDPDiagnosticAssignment.status.in_(('in_progress', 'completed')),
        or_(
            BLCDPDiagnosticAssignment.window_id == window_id,
            BLCDPDiagnosticAssignment.window_id.is_(None),
        ),
    ).first()
    if assignment is None or assignment.attempt_id is None:
        flash('There is no active test attempt to monitor.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    if not _blcdp_teacher_can_access_student(assignment.student_user_id):
        flash('You do not have permission to monitor this student.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    if assignment.status == 'completed':
        return redirect(url_for('blcdp.assessment_report', attempt_id=assignment.attempt_id))

    attempt = BLCDPAssessmentAttempt.query.filter_by(
        id=assignment.attempt_id,
        assessment_id=assignment.assessment_id,
        student_user_id=assignment.student_user_id,
        status='started',
    ).first()
    if attempt is None:
        flash('The test attempt is no longer active.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))

    items = BLCDPAssessmentItem.query.filter_by(
        assessment_id=assignment.assessment_id,
        is_active=True,
    ).order_by(BLCDPAssessmentItem.sort_order.asc()).all()
    responses = BLCDPAssessmentResponse.query.filter_by(attempt_id=attempt.id).all()
    response_map = {response.item_id: response for response in responses}
    answered_count = 0
    for item in items:
        response = response_map.get(item.id)
        item.live_response = response
        if item.item_type == 'multiple_choice':
            try:
                options = json.loads(item.options_json or '[]')
            except (TypeError, ValueError, json.JSONDecodeError):
                options = []
            selected = response.selected_option if response else None
            item.live_answer = next(
                (
                    option.get('text')
                    for option in options
                    if isinstance(option, dict) and option.get('key') == selected
                ),
                '',
            )
            item.paste_events_count = 0
            is_answered = bool(selected)
        else:
            item.live_answer = response.response_text if response else ''
            try:
                metadata = json.loads(response.evidence_json or '{}') if response else {}
            except (TypeError, ValueError, json.JSONDecodeError):
                metadata = {}
            try:
                item.paste_events_count = max(0, int(metadata.get('paste_events') or 0))
            except (AttributeError, TypeError, ValueError):
                item.paste_events_count = 0
            is_answered = bool((item.live_answer or '').strip())
        item.is_answered = is_answered
        if is_answered:
            answered_count += 1

    total_count = len(items)
    last_activity = max(
        (response.updated_at for response in responses if response.updated_at),
        default=attempt.started_at,
    )
    return render_template(
        'blcdp/teacher_monitor_diagnostic.html',
        assignment=assignment,
        attempt=attempt,
        items=items,
        answered_count=answered_count,
        total_count=total_count,
        progress_percent=round(answered_count * 100 / total_count) if total_count else 0,
        last_activity=last_activity,
    )


@blcdp_bp.route('/teacher/diagnostic-assignments/<int:assignment_id>/generate', methods=['POST'])
@login_required
def generate_diagnostic_draft(assignment_id):
    if not _blcdp_teacher_allowed():
        flash('Only a teacher or administrator can generate BLCDP tests.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    window_id = get_session_window_id()
    assignment = BLCDPDiagnosticAssignment.query.filter(
        BLCDPDiagnosticAssignment.id == assignment_id,
        BLCDPDiagnosticAssignment.status.in_(('pending_generation', 'generation_failed', 'review')),
        or_(
            BLCDPDiagnosticAssignment.window_id == window_id,
            BLCDPDiagnosticAssignment.window_id.is_(None),
        ),
    ).first()
    if assignment is None or assignment.assessment.generated_for_user_id != assignment.student_user_id:
        flash('AI test draft is not available for generation.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    if not _blcdp_teacher_can_access_student(assignment.student_user_id):
        flash('You do not have permission to generate this student\'s test.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))

    assessment = assignment.assessment
    assignment_id = assignment.id
    student_user_id = assignment.student_user_id
    assessment_id = assessment.id
    framework_version_id = assessment.framework_version_id
    assessment_code = assessment.code
    stage = BLCDPStage.query.filter_by(
        id=assessment.stage_id,
        framework_version_id=framework_version_id,
        is_active=True,
    ).first()
    if stage is None:
        flash('The selected educational level is no longer available.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    subcompetencies = BLCDPSubCompetency.query.filter_by(
        framework_version_id=framework_version_id,
        is_active=True,
    ).order_by(BLCDPSubCompetency.sort_order.asc(), BLCDPSubCompetency.id.asc()).all()
    if not subcompetencies:
        flash('No active competencies are available for this diagnostic.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    stage_mappings = {
        mapping.subcompetency_id: mapping
        for mapping in BLCDPStageMapping.query.filter_by(
            framework_version_id=framework_version_id,
            stage_id=stage.id,
        ).all()
    }
    law_mode = lcdp_guideline.is_law_framework(BLCDPFrameworkVersion.query.get(framework_version_id))
    if law_mode:
        # Only the skills this level tests.
        subcompetencies = [sub for sub in subcompetencies if sub.id in stage_mappings]
        if not subcompetencies:
            flash('This educational level has no skills to test.', 'danger')
            return redirect(url_for('blcdp.teacher_dashboard'))

    assignment.status = 'generating'
    assignment.generation_error = None
    db.session.commit()

    from utils.ai.client import AIClientError, generate_outline_json_with_meta

    competency_context = [
        {
            'code': sub.code,
            'name': sub.name,
            'description': sub.description or '',
            'stage_emphasis': (
                stage_mappings[sub.id].emphasis
                if sub.id in stage_mappings else 'expected'
            ),
            'stage_descriptor': (
                stage_mappings[sub.id].stage_descriptor or ''
                if sub.id in stage_mappings else ''
            ),
            'answer_structure': lcdp_guideline.structure_for(sub.code, stage.code),
        }
        for sub in subcompetencies
    ]
    subcompetency_codes = [item['code'] for item in competency_context]
    if law_mode:
        system_prompt, user_prompt = _law_diagnostic_prompts(stage, competency_context, assessment_code)
    else:
        system_prompt, user_prompt = _general_diagnostic_prompts(stage, competency_context, assessment_code)
    try:
        result = generate_outline_json_with_meta(
            system_prompt,
            user_prompt,
            max_tokens=9000 if law_mode else 5000,
            max_retries=1,
        )
        if not isinstance(result, dict):
            raise ValueError('AI generation returned an invalid response.')
        payload = _parse_ai_json_object(result.get('text') or '')
        if law_mode:
            generated = _validate_ai_law_diagnostic(
                payload,
                {row['code']: row['answer_structure'] for row in competency_context},
                stage.code,
            )
        else:
            generated = _validate_ai_diagnostic(payload, subcompetency_codes)
        assessment = BLCDPAssessment.query.get(assessment_id)
        assignment = BLCDPDiagnosticAssignment.query.get(assignment_id)
        subcompetencies = BLCDPSubCompetency.query.filter(
            BLCDPSubCompetency.framework_version_id == framework_version_id,
            BLCDPSubCompetency.code.in_(subcompetency_codes),
            BLCDPSubCompetency.is_active.is_(True),
        ).order_by(BLCDPSubCompetency.sort_order.asc(), BLCDPSubCompetency.id.asc()).all()
        if assessment is None or assignment is None or len(subcompetencies) != len(subcompetency_codes):
            raise ValueError('The assigned diagnostic or its competencies are no longer available.')
        BLCDPAssessmentItem.query.filter_by(assessment_id=assessment_id).delete(
            synchronize_session=False,
        )
        assessment.title = generated['title']
        assessment.instructions = generated['instructions']
        assessment.ai_provider = result.get('provider')
        assessment.ai_model_name = result.get('model_name')
        if law_mode:
            by_code = {sub.code: sub for sub in subcompetencies}
            ordered = [(by_code[item['subcompetency_code']], item) for item in generated['items']]
        else:
            ordered = [(sub, generated['items'][sub.code]) for sub in subcompetencies]
        for sort_order, (subcompetency, item_data) in enumerate(ordered, start=1):
            db.session.add(BLCDPAssessmentItem(
                window_id=window_id,
                framework_version_id=framework_version_id,
                assessment_id=assessment_id,
                subcompetency_id=subcompetency.id,
                code=f'q-{sort_order:02d}',
                item_type=item_data['item_type'],
                prompt=item_data['prompt'],
                prompt_bn=item_data['prompt_bn'],
                options_json=item_data['options_json'],
                correct_answer=item_data['correct_answer'],
                rubric_json=item_data['rubric_json'],
                max_score=item_data.get('max_score', 1),
                sort_order=sort_order,
                is_active=True,
            ))
        assignment.status = 'review'
        assignment.generation_error = None
        db.session.commit()
    except (AIClientError, ValueError, TypeError) as exc:
        db.session.rollback()
        assignment = BLCDPDiagnosticAssignment.query.get(assignment_id)
        if assignment is not None:
            assignment.status = 'generation_failed'
            assignment.generation_error = str(exc)[:1000]
            db.session.commit()
        flash(f'AI test generation failed: {exc}', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    write_audit(
        'blcdp_diagnostic_test_generated',
        'blcdp_assessment',
        str(assessment.id),
        after={
            'student_user_id': student_user_id,
            'provider': assessment.ai_provider,
            'model_name': assessment.ai_model_name,
            'item_count': len(generated['items']),
        },
    )
    flash('AI diagnostic draft generated. Review it before assigning it to the student.', 'success')
    return redirect(url_for('blcdp.review_diagnostic_draft', assignment_id=assignment.id))


def _general_diagnostic_prompts(stage, competency_context, assessment_code):
    """The original framework's diagnostic: one item per competency."""
    system_prompt = (
        'You are an educational assessment designer. Create a fair, age-appropriate diagnostic '
        'for formative learning, not high-stakes selection. Return valid JSON only. Do not '
        'include personally identifying information or assume facts about the student.'
    )
    user_prompt = (
        f'Target educational level: {stage.name} ({stage.code}). {stage.description or ""}\n'
        'Calibrate vocabulary, complexity, and expected reasoning for this level. Use the '
        'stage-specific competency emphasis and descriptors provided below.\n\n'
        'Create one individually generated diagnostic test for this student. Use exactly one '
        'item for each competency below, preserving every subcompetency_code exactly. Generate '
        'a mix of multiple_choice and short_text items, with 1 to 4 short_text items. Each '
        'multiple-choice item must contain exactly four distinct options and a correct_answer '
        'of A, B, C, or D. Short-text items need concise teacher_review_guidance and must not '
        'include a machine-scored answer. Keep language clear and culturally neutral. '
        'Make the questions distinct from generic examples and suitable for formative feedback.\n\n'
        f'Unique draft variation key: {assessment_code}\n'
        f'Stage-aligned competencies: {json.dumps(competency_context, ensure_ascii=False)}\n\n'
        'Return this JSON shape: {"title":"...","instructions":"...","items":[{'
        '"subcompetency_code":"...","item_type":"multiple_choice","prompt":"...",'
        '"prompt_bn":"... or null","options":["...","...","...","..."],'
        '"correct_answer":"A"} or {"subcompetency_code":"...","item_type":"short_text",'
        '"prompt":"...","prompt_bn":"... or null","teacher_review_guidance":"..."}]}'
    )
    return system_prompt, user_prompt


def _law_diagnostic_prompts(stage, competency_context, assessment_code):
    """Law framework diagnostic: two items per skill, built on the Answer Guideline."""
    profile = lcdp_guideline.LEVEL_PROFILE.get(stage.code, {})
    bloom = profile.get('bloom', ('understand', 'apply'))
    target = lcdp_guideline.target_bloom(stage.code)
    system_prompt = (
        'You are a legal-education assessment designer at a law school that follows an OBE answer '
        'guideline. Create a fair diagnostic for formative learning, not for grades. Write in clear '
        'English. Return valid JSON only. Do not include personally identifying information or '
        'assume facts about the student.'
    )
    skills = [
        {
            'subcompetency_code': row['code'],
            'name': row['name'],
            'description': row['description'],
            'emphasis': row['stage_emphasis'],
            'expected_at_this_level': row['stage_descriptor'],
            'answer_structure': row['answer_structure'],
        }
        for row in competency_context
    ]
    user_prompt = (
        f'Target educational level: {stage.name} ({stage.code}). {stage.description or ""}\n'
        f'{lcdp_guideline.brief(stage=stage.code)}\n\n'
        'Create one individually generated diagnostic test that takes 45-60 minutes in total. '
        'For EACH skill below write exactly TWO items:\n'
        f'1. role "quick": checks the basics at Bloom level {bloom[0]}. Either multiple_choice '
        '(exactly four distinct options, correct_answer A, B, C or D) or a 1-2 line short_text '
        'with teacher_review_guidance. Worth 1 mark.\n'
        f'2. role "applied": a short_text written task at Bloom level "{target}" that starts with '
        'an action verb of that level and is answered in the skill\'s answer_structure (for IRAC '
        'or CREAC give a short fact pattern; for argumentative give a debatable proposition). It '
        'must be answerable in 5-8 minutes. Give teacher_review_guidance and model_answer_outline '
        '(the points a good answer makes, part by part of the structure). Worth 4 marks.\n'
        'Where law is needed, use Bangladesh or general common-law context, and name a real '
        'provision or case only when you are sure it exists. Questions must be distinct, specific '
        'and suitable for formative feedback. Keep every subcompetency_code exactly.\n\n'
        f'Unique draft variation key: {assessment_code}\n'
        f'Skills: {json.dumps(skills, ensure_ascii=False)}\n\n'
        'Return this JSON shape: {"title":"...","instructions":"...","items":['
        '{"subcompetency_code":"...","role":"quick","item_type":"multiple_choice",'
        '"bloom_level":"remember","prompt":"...","options":["...","...","...","..."],"correct_answer":"A"},'
        '{"subcompetency_code":"...","role":"applied","item_type":"short_text","bloom_level":"apply",'
        '"action_verb":"Apply","answer_structure":"irac","prompt":"...",'
        '"teacher_review_guidance":"...","model_answer_outline":"..."}]}'
    )
    return system_prompt, user_prompt


def _mc_options(item):
    options = item.get('options')
    if not isinstance(options, list) or len(options) != 4:
        raise ValueError('Each multiple-choice item must have four options.')
    normalized = []
    for key, option in zip(('A', 'B', 'C', 'D'), options):
        option_text = option.get('text') if isinstance(option, dict) else option
        normalized.append({'key': key, 'text': _generated_text(option_text, 'answer option', 1000)})
    if len({option['text'].casefold() for option in normalized}) != 4:
        raise ValueError('Multiple-choice answer options must be distinct.')
    correct_answer = item.get('correct_answer')
    if correct_answer not in ('A', 'B', 'C', 'D'):
        raise ValueError('A multiple-choice item must have a valid answer key.')
    return normalized, correct_answer


def _validate_ai_law_diagnostic(payload, skills, stage_code):
    """Two items per skill: a 1-mark quick check and a 4-mark applied answer in a guideline structure.

    ``skills`` maps each subcompetency code to its answer structure at this level.
    Returns {'title', 'instructions', 'items': [...]}, quick checks first, then applied items.
    """
    title = _generated_text(payload.get('title'), 'test title', 200)
    instructions = _generated_text(payload.get('instructions'), 'test instructions', 5000)
    items = payload.get('items')
    if not isinstance(items, list) or len(items) != 2 * len(skills):
        raise ValueError('AI must create exactly two test items per skill.')
    profile = lcdp_guideline.LEVEL_PROFILE.get(stage_code, {})
    level_bloom = profile.get('bloom', lcdp_guideline.BLOOM_ORDER)
    target = lcdp_guideline.target_bloom(stage_code)
    seen = {}
    quick_items, applied_items = [], []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError('AI returned an invalid test item.')
        code = item.get('subcompetency_code')
        role = item.get('role')
        if code not in skills or role not in ('quick', 'applied') or role in seen.setdefault(code, set()):
            raise ValueError('Each skill needs exactly one quick and one applied item.')
        seen[code].add(role)
        prompt = _generated_text(item.get('prompt'), 'question prompt', 5000)
        bloom_level = item.get('bloom_level')
        if bloom_level not in lcdp_guideline.BLOOM_ORDER:
            bloom_level = level_bloom[0] if role == 'quick' else target
        rubric = {'role': role, 'bloom_level': bloom_level}
        options_json, correct_answer = None, None
        if role == 'quick':
            item_type = item.get('item_type')
            if item_type == 'multiple_choice':
                options, correct_answer = _mc_options(item)
                options_json = json.dumps(options, ensure_ascii=False)
            elif item_type == 'short_text':
                rubric['teacher_review_guidance'] = _generated_text(
                    item.get('teacher_review_guidance'), 'teacher review guidance', 2000)
            else:
                raise ValueError('AI returned an unsupported question type.')
            max_score = 1
        else:
            if item.get('item_type') != 'short_text':
                raise ValueError('An applied item must be a written answer.')
            item_type = 'short_text'
            structure = item.get('answer_structure')
            if structure not in lcdp_guideline.STRUCTURES:
                structure = skills[code]
            outline = item.get('model_answer_outline')
            if isinstance(outline, list):
                outline = '\n'.join(str(point) for point in outline)
            verb = item.get('action_verb')
            rubric.update({
                'answer_structure': structure,
                'action_verb': (
                    verb.strip()[:40] if isinstance(verb, str) and verb.strip()
                    else lcdp_guideline.BLOOM[bloom_level]['verbs'][0]
                ),
                'teacher_review_guidance': _generated_text(
                    item.get('teacher_review_guidance'), 'teacher review guidance', 2000),
                'model_answer_outline': _generated_text(outline, 'model answer outline', 3000),
            })
            max_score = 4
        row = {
            'subcompetency_code': code,
            'item_type': item_type,
            'prompt': prompt,
            'prompt_bn': None,
            'options_json': options_json,
            'correct_answer': correct_answer,
            'rubric_json': json.dumps(rubric, ensure_ascii=False),
            'max_score': max_score,
        }
        (quick_items if role == 'quick' else applied_items).append(row)
    if set(seen) != set(skills) or any(len(roles) != 2 for roles in seen.values()):
        raise ValueError('AI test must cover every skill with two items.')
    order = {code: index for index, code in enumerate(skills)}
    quick_items.sort(key=lambda row: order[row['subcompetency_code']])
    applied_items.sort(key=lambda row: order[row['subcompetency_code']])
    return {'title': title, 'instructions': instructions, 'items': quick_items + applied_items}


@blcdp_bp.route('/teacher/diagnostic-assignments/<int:assignment_id>/review', methods=['GET', 'POST'])
@login_required
def review_diagnostic_draft(assignment_id):
    if not _blcdp_teacher_allowed():
        flash('Only a teacher or administrator can review BLCDP tests.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    window_id = get_session_window_id()
    assignment = BLCDPDiagnosticAssignment.query.filter(
        BLCDPDiagnosticAssignment.id == assignment_id,
        BLCDPDiagnosticAssignment.status == 'review',
        or_(
            BLCDPDiagnosticAssignment.window_id == window_id,
            BLCDPDiagnosticAssignment.window_id.is_(None),
        ),
    ).first()
    if assignment is None or assignment.assessment.generated_for_user_id != assignment.student_user_id:
        flash('AI test draft is not available for review.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    if not _blcdp_teacher_can_access_student(assignment.student_user_id):
        flash('You do not have permission to review this student\'s test.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))

    items = BLCDPAssessmentItem.query.filter_by(
        assessment_id=assignment.assessment_id,
        is_active=True,
    ).order_by(BLCDPAssessmentItem.sort_order.asc()).all()
    stage = BLCDPStage.query.filter_by(
        id=assignment.assessment.stage_id,
        framework_version_id=assignment.assessment.framework_version_id,
    ).first()
    if request.method == 'POST':
        if not items:
            flash('This test has no active questions and cannot be approved.', 'danger')
            return redirect(url_for('blcdp.review_diagnostic_draft', assignment_id=assignment.id))
        assignment.assessment.status = 'published'
        assignment.status = 'assigned'
        db.session.commit()
        write_audit(
            'blcdp_diagnostic_test_approved',
            'blcdp_assessment',
            str(assignment.assessment_id),
            after={
                'approved_by_user_id': current_user.id,
                'student_user_id': assignment.student_user_id,
            },
        )
        flash('Diagnostic test approved and assigned to the student.', 'success')
        return redirect(url_for('blcdp.teacher_dashboard'))

    for item in items:
        item.options_list = json.loads(item.options_json or '[]')
        item.rubric_data = json.loads(item.rubric_json or '{}')
        structure = item.rubric_data.get('answer_structure') if isinstance(item.rubric_data, dict) else None
        item.structure_name = lcdp_guideline.STRUCTURES[structure]['name'] if structure in lcdp_guideline.STRUCTURES else None
    return render_template(
        'blcdp/teacher_review_diagnostic.html',
        assignment=assignment,
        items=items,
        stage=stage,
    )


@blcdp_bp.route('/teacher/assign-assessment', methods=['GET', 'POST'])
@login_required
def assign_assessment():
    if not _blcdp_teacher_allowed():
        flash('Only a teacher or administrator can assign BLCDP assessments.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    window_id = get_session_window_id()
    baseline_assessment = seed_phase_b_assessment(window_id=window_id)
    # AI diagnostics use the law framework: each level tests its own legal skills.
    law_framework = seed_law_framework(window_id=window_id)
    stages = BLCDPStage.query.filter(
        BLCDPStage.framework_version_id == law_framework.id,
        BLCDPStage.is_active.is_(True),
        or_(BLCDPStage.window_id == window_id, BLCDPStage.window_id.is_(None)),
    ).order_by(BLCDPStage.sort_order.asc(), BLCDPStage.id.asc()).all()
    assessments = BLCDPAssessment.query.filter(
        BLCDPAssessment.status == 'published',
        or_(BLCDPAssessment.window_id == window_id, BLCDPAssessment.window_id.is_(None)),
        BLCDPAssessment.generated_for_user_id.is_(None),
    ).order_by(BLCDPAssessment.title.asc()).all()
    # Diagnostic assignment is available to teachers for any student account,
    # independent of class-roster membership.
    students = _blcdp_assignable_students(include_all=True)
    # Show every existing batch, including batches without a linked roster.
    from blueprints.student_management.models import Student
    batches = [
        batch
        for (batch,) in db.session.query(Student.batch)
        .filter(Student.batch.isnot(None), Student.batch != '')
        .distinct()
        .order_by(Student.batch.asc())
        .all()
    ]

    if request.method == 'POST':
        test_mode = request.form.get('test_mode', 'shared')
        target = request.form.get('target', '')
        if target == 'individual':
            student_user_id = request.form.get('student_user_id', type=int)
            recipients = [user for _, user in students if user.id == student_user_id]
        elif target == 'selected':
            selected_ids = {
                student_user_id
                for student_user_id in request.form.getlist('student_user_ids', type=int)
                if student_user_id is not None
            }
            recipients = [user for _, user in students if user.id in selected_ids]
        elif target == 'cohort':
            batch = request.form.get('batch', '').strip()
            recipients = [
                user for student, user in students
                if batch and student.batch == batch
            ]
        else:
            recipients = []

        if not recipients:
            flash('Choose one student, at least one selected student, or a valid cohort.', 'danger')
            return redirect(url_for('blcdp.assign_assessment'))

        clipboard_choice = request.form.get('clipboard_allowed', '1')
        if clipboard_choice not in ('0', '1'):
            flash('Choose whether students may copy or paste in the test.', 'danger')
            return redirect(url_for('blcdp.assign_assessment'))
        clipboard_allowed = clipboard_choice == '1'

        assessment = None
        base_assessment = None
        selected_stage = None
        if test_mode == 'shared':
            assessment = BLCDPAssessment.query.filter(
                BLCDPAssessment.id == request.form.get('assessment_id', type=int),
                BLCDPAssessment.status == 'published',
                BLCDPAssessment.generated_for_user_id.is_(None),
                or_(BLCDPAssessment.window_id == window_id, BLCDPAssessment.window_id.is_(None)),
            ).first()
            if assessment is None:
                flash('Choose an available published diagnostic test.', 'danger')
                return redirect(url_for('blcdp.assign_assessment'))
        elif test_mode == 'ai_personalized':
            stage_id = request.form.get('stage_id', type=int)
            selected_stage = BLCDPStage.query.filter(
                BLCDPStage.id == stage_id,
                BLCDPStage.framework_version_id == law_framework.id,
                BLCDPStage.is_active.is_(True),
                or_(BLCDPStage.window_id == window_id, BLCDPStage.window_id.is_(None)),
            ).first()
            if selected_stage is None:
                flash('Choose an active educational level for the AI diagnostic.', 'danger')
                return redirect(url_for('blcdp.assign_assessment'))
            base_assessment = baseline_assessment
        else:
            flash('Choose a valid test-generation mode.', 'danger')
            return redirect(url_for('blcdp.assign_assessment'))

        due_at = None
        due_date = request.form.get('due_date', '').strip()
        if due_date:
            try:
                due_at = datetime.strptime(due_date, '%Y-%m-%d')
            except ValueError:
                flash('Enter a valid due date.', 'danger')
                return redirect(url_for('blcdp.assign_assessment'))

        created_count = 0
        for student_user in recipients:
            active_assignment = BLCDPDiagnosticAssignment.query.filter(
                BLCDPDiagnosticAssignment.student_user_id == student_user.id,
                BLCDPDiagnosticAssignment.status.in_(
                    ('pending_generation', 'generating', 'generation_failed', 'review', 'assigned', 'in_progress')
                ),
                or_(
                    BLCDPDiagnosticAssignment.window_id == window_id,
                    BLCDPDiagnosticAssignment.window_id.is_(None),
                ),
            ).first()
            if active_assignment:
                continue
            if test_mode == 'ai_personalized':
                draft_assessment = BLCDPAssessment(
                    window_id=window_id,
                    framework_version_id=law_framework.id,
                    generated_for_user_id=student_user.id,
                    code=f'ai-{student_user.id}-{uuid.uuid4().hex[:24]}',
                    title='Personalized BLCDP Diagnostic (AI draft)',
                    assessment_type='initial_diagnostic',
                    instructions='AI-generated diagnostic pending teacher review.',
                    stage_id=selected_stage.id,
                    version='ai-1.0',
                    status='draft',
                )
                db.session.add(draft_assessment)
                db.session.flush()
                diagnostic_assignment = BLCDPDiagnosticAssignment(
                    window_id=window_id,
                    assessment_id=draft_assessment.id,
                    student_user_id=student_user.id,
                    assigned_by_user_id=current_user.id,
                    status='pending_generation',
                    clipboard_allowed=clipboard_allowed,
                    due_at=due_at,
                )
                db.session.add(diagnostic_assignment)
            else:
                diagnostic_assignment = BLCDPDiagnosticAssignment(
                    window_id=window_id,
                    assessment_id=assessment.id,
                    student_user_id=student_user.id,
                    assigned_by_user_id=current_user.id,
                    status='assigned',
                    clipboard_allowed=clipboard_allowed,
                    due_at=due_at,
                )
                db.session.add(diagnostic_assignment)
            db.session.flush()
            # Each diagnostic starts a new round of the student's learning cycle.
            lcdp_cycle.refresh_cycle(lcdp_cycle.ensure_cycle_for_assignment(diagnostic_assignment))
            created_count += 1

        db.session.commit()
        write_audit(
            'blcdp_diagnostic_assignment_queued' if test_mode == 'ai_personalized' else 'blcdp_diagnostic_assigned',
            'blcdp_assessment',
            str(base_assessment.id if base_assessment else assessment.id),
            after={
                'assigned_by_user_id': current_user.id,
                'recipient_count': created_count,
                'target': target,
                'test_mode': test_mode,
                'clipboard_allowed': clipboard_allowed,
            },
        )
        skipped_count = len(recipients) - created_count
        if created_count:
            if test_mode == 'ai_personalized':
                flash(
                    f'AI test drafts queued for {created_count} student(s). Generate and review each draft from the teacher dashboard.',
                    'success',
                )
            else:
                flash(f'Diagnostic test assigned to {created_count} student(s).', 'success')
        if skipped_count:
            flash(f'{skipped_count} student(s) already have this test in progress.', 'info')
        return redirect(url_for('blcdp.assign_assessment'))

    return render_template(
        'blcdp/teacher_assign_assessment.html',
        assessments=assessments,
        students=students,
        batches=batches,
        stages=stages,
        level_profiles=_level_profiles_for(stages),
    )


def _level_profiles_for(stages):
    """What each level tests, for the assign page: {stage_id: {bloom, structures, skills}}."""
    profiles = {}
    for stage in stages:
        profile = lcdp_guideline.LEVEL_PROFILE.get(stage.code)
        if profile is None:
            continue
        profiles[stage.id] = {
            'bloom': [level.title() for level in profile['bloom']],
            'structures': [lcdp_guideline.STRUCTURES[code]['name'] for code in profile['structures']],
            'skills': [
                {
                    'name': lcdp_guideline.SKILLS[code]['name'],
                    'core': emphasis == 'core',
                    'descriptor': descriptor,
                }
                for code, (emphasis, descriptor) in profile['skills'].items()
            ],
        }
    return profiles


@blcdp_bp.route('/teacher/attempts/<int:attempt_id>/create-plan', methods=['POST'])
@login_required
def teacher_create_development_plan(attempt_id):
    if not _blcdp_teacher_allowed():
        flash('Only a teacher or administrator can create a task plan from test results.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    window_id = get_session_window_id()
    attempt = BLCDPAssessmentAttempt.query.filter(
        BLCDPAssessmentAttempt.id == attempt_id,
        BLCDPAssessmentAttempt.status == 'submitted',
        or_(BLCDPAssessmentAttempt.window_id == window_id, BLCDPAssessmentAttempt.window_id.is_(None)),
    ).first()
    diagnostic_assignment = BLCDPDiagnosticAssignment.query.filter(
        BLCDPDiagnosticAssignment.attempt_id == attempt_id,
        BLCDPDiagnosticAssignment.status == 'completed',
        or_(
            BLCDPDiagnosticAssignment.window_id == window_id,
            BLCDPDiagnosticAssignment.window_id.is_(None),
        ),
    ).first()
    if attempt is None or diagnostic_assignment is None:
        flash('A completed teacher-assigned test is required to create a task plan.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    if not _blcdp_teacher_can_access_student(attempt.student_user_id):
        flash('You do not have permission to create a plan for this student.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    confirmed_profile = BLCDPCompetencyProfile.query.filter_by(
        attempt_id=attempt.id, status='confirmed',
    ).first()
    if confirmed_profile is None:
        flash('Confirm the diagnostic scores before drafting the plan.', 'warning')
        return redirect(url_for('blcdp.review_diagnostic_scores', attempt_id=attempt.id))

    source_attempt_id = attempt.id
    student_user_id = attempt.student_user_id
    created_by_user_id = current_user.id
    from utils.ai.client import AIClientError

    try:
        plan = _create_ai_development_plan_from_attempt(attempt, created_by_user_id, window_id)
    except (AIClientError, ValueError, TypeError) as exc:
        db.session.rollback()
        flash(f'AI task generation failed: {exc}', 'danger')
        return redirect(url_for('blcdp.assessment_report', attempt_id=source_attempt_id))
    if plan is None:
        flash(
            'The confirmed diagnosis shows every measured competency at the expected level, '
            'so no development tasks are needed. You can close this round or start the next one.',
            'info',
        )
        return redirect(url_for('blcdp.teacher_dashboard'))
    if plan.status == 'approved':
        flash('A task plan from this test has already been approved.', 'info')
        return redirect(url_for('blcdp.development_plan', plan_id=plan.id))

    db.session.flush()
    lcdp_cycle.refresh_cycle_for_plan(plan)
    db.session.commit()
    write_audit(
        'blcdp_teacher_task_plan_created',
        'blcdp_development_plan',
        str(plan.id),
        after={
            'source_attempt_id': source_attempt_id,
            'student_user_id': student_user_id,
            'created_by_user_id': created_by_user_id,
        },
    )
    flash('AI-generated tasks are ready for teacher review. Approve the plan to assign them.', 'success')
    return redirect(url_for('blcdp.development_plan', plan_id=plan.id))


@blcdp_bp.route('/teacher/assign-task', methods=['GET', 'POST'])
@login_required
def assign_task():
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('Only a teacher or administrator can assign BLCDP tasks.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    window_id = get_session_window_id()
    seed_phase_c_tasks(window_id=window_id)
    tasks = (
        BLCDPTask.query
        .filter(
            BLCDPTask.status == 'approved',
            BLCDPTask.student_user_id.is_(None),
            or_(BLCDPTask.window_id == window_id, BLCDPTask.window_id.is_(None)),
        )
        .order_by(BLCDPTask.title.asc())
        .all()
    )
    students = _blcdp_assignable_students()
    batches = sorted({student.batch for student, _ in students if student.batch})

    if request.method == 'POST':
        task = BLCDPTask.query.filter(
            BLCDPTask.id == request.form.get('task_id', type=int),
            BLCDPTask.status == 'approved',
            BLCDPTask.student_user_id.is_(None),
            or_(BLCDPTask.window_id == window_id, BLCDPTask.window_id.is_(None)),
        ).first()
        if task is None:
            flash('Choose an available BLCDP task.', 'danger')
            return redirect(url_for('blcdp.assign_task'))

        target = request.form.get('target', '')
        if target == 'individual':
            student_user_id = request.form.get('student_user_id', type=int)
            recipients = [
                user for _, user in students
                if user.id == student_user_id
            ]
        elif target == 'cohort':
            batch = request.form.get('batch', '').strip()
            recipients = [
                user for student, user in students
                if batch and student.batch == batch
            ]
        else:
            recipients = []

        if not recipients:
            flash('Choose a valid student or cohort with student accounts.', 'danger')
            return redirect(url_for('blcdp.assign_task'))

        due_at = None
        due_date = request.form.get('due_date', '').strip()
        if due_date:
            try:
                due_at = datetime.strptime(due_date, '%Y-%m-%d')
            except ValueError:
                flash('Enter a valid due date.', 'danger')
                return redirect(url_for('blcdp.assign_task'))

        created_count = 0
        for student_user in recipients:
            active_assignment = BLCDPTaskAssignment.query.filter(
                BLCDPTaskAssignment.window_id == window_id,
                BLCDPTaskAssignment.task_id == task.id,
                BLCDPTaskAssignment.student_user_id == student_user.id,
                BLCDPTaskAssignment.status.in_(('assigned', 'in_progress', 'submitted')),
            ).first()
            if active_assignment:
                continue
            db.session.add(BLCDPTaskAssignment(
                window_id=window_id,
                task_id=task.id,
                student_user_id=student_user.id,
                assigned_by_user_id=current_user.id,
                status='assigned',
                due_at=due_at,
            ))
            created_count += 1

        db.session.commit()
        write_audit(
            'blcdp_tasks_manually_assigned',
            'blcdp_task',
            str(task.id),
            after={
                'assigned_by_user_id': current_user.id,
                'recipient_count': created_count,
                'target': target,
            },
        )
        skipped_count = len(recipients) - created_count
        if created_count:
            flash(f'Task assigned to {created_count} student(s).', 'success')
        if skipped_count:
            flash(f'{skipped_count} student(s) already have this task active; no duplicate was created.', 'info')
        return redirect(url_for('blcdp.assign_task'))

    return render_template(
        'blcdp/teacher_assign_task.html',
        tasks=tasks,
        students=students,
        batches=batches,
    )


@blcdp_bp.route('/reports/export.csv')
@login_required
def export_report_csv():
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('You do not have permission to export institutional reports.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    from flask import Response
    import csv
    from io import StringIO

    window_id = get_session_window_id()
    if not _blcdp_expansion_is_approved('institutional_analytics', window_id):
        flash('Institutional analytics export is unavailable until its expansion gate is approved.', 'warning')
        return redirect(url_for('blcdp.teacher_dashboard'))
    assignments_query = BLCDPTaskAssignment.query.filter(
        or_(BLCDPTaskAssignment.window_id == window_id, BLCDPTaskAssignment.window_id.is_(None)),
    )
    scope = _blcdp_teacher_student_ids()
    if scope is not None:
        assignments_query = assignments_query.filter(BLCDPTaskAssignment.student_user_id.in_(scope))
    assignments = assignments_query.order_by(BLCDPTaskAssignment.id.asc()).all()

    output = StringIO()
    writer = csv.writer(output)
    writer.writerow([
        'assignment_id',
        'student_user_id',
        'task_code',
        'status',
        'due_at',
        'submitted_at',
        'completed_at',
    ])
    for assignment in assignments:
        writer.writerow([
            assignment.id,
            assignment.student_user_id,
            assignment.task.code,
            assignment.status,
            assignment.due_at.isoformat() if assignment.due_at else '',
            assignment.submitted_at.isoformat() if assignment.submitted_at else '',
            assignment.completed_at.isoformat() if assignment.completed_at else '',
        ])

    response = Response(output.getvalue(), mimetype='text/csv')
    response.headers['Content-Disposition'] = 'attachment; filename=blcdp-development-report.csv'
    return response


PILOT_READINESS_ITEMS = (
    'competency_framework_approved',
    'diagnostic_blueprint_approved',
    'rubrics_approved',
    'teacher_workflow_ready',
    'privacy_notice_ready',
    'consent_process_ready',
    'pilot_protocol_approved',
    'backup_and_recovery_verified',
)


@blcdp_bp.route('/pilot')
@login_required
def pilot_status():
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('You do not have permission to view pilot status.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    window_id = get_session_window_id()
    pilots = BLCDPPilot.query.filter(
        or_(BLCDPPilot.window_id == window_id, BLCDPPilot.window_id.is_(None)),
    ).order_by(BLCDPPilot.created_at.desc()).all()
    readiness = {}
    participants = {}
    scope = _blcdp_teacher_student_ids()
    for pilot in pilots:
        try:
            readiness[pilot.id] = json.loads(pilot.readiness_json or '{}')
        except (TypeError, ValueError, json.JSONDecodeError):
            readiness[pilot.id] = {}
        participant_query = BLCDPPilotParticipant.query.filter_by(pilot_id=pilot.id)
        if scope is not None:
            participant_query = participant_query.filter(BLCDPPilotParticipant.student_user_id.in_(scope))
        participants[pilot.id] = participant_query.order_by(
            BLCDPPilotParticipant.created_at.desc()
        ).all()

    return render_template(
        'blcdp/pilot_status.html',
        pilots=pilots,
        readiness=readiness,
        readiness_items=PILOT_READINESS_ITEMS,
        participants=participants,
        assignable_students=_blcdp_assignable_students() if roles & {'admin', 'head', 'dean'} else [],
    )


@blcdp_bp.route('/pilot/<int:pilot_id>/readiness', methods=['POST'])
@login_required
def update_pilot_readiness(pilot_id):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean'}):
        flash('Only an academic or platform administrator can update pilot readiness.', 'danger')
        return redirect(url_for('blcdp.pilot_status'))

    window_id = get_session_window_id()
    pilot = BLCDPPilot.query.filter(
        BLCDPPilot.id == pilot_id,
        or_(BLCDPPilot.window_id == window_id, BLCDPPilot.window_id.is_(None)),
    ).first()
    if pilot is None:
        flash('Pilot not found.', 'danger')
        return redirect(url_for('blcdp.pilot_status'))

    readiness = {}
    for item in PILOT_READINESS_ITEMS:
        readiness[item] = request.form.get(item) == 'on'
    retention_days = request.form.get('evidence_retention_days', type=int)
    if retention_days is None or not 1 <= retention_days <= 3650:
        flash('Set an evidence retention period from 1 to 3650 days before marking the pilot ready.', 'warning')
        readiness['evidence_retention_days'] = 0
    else:
        readiness['evidence_retention_days'] = retention_days
    consent_notice = (request.form.get('consent_notice') or '').strip()
    if len(consent_notice) < 50 or len(consent_notice) > 5000:
        flash('Provide a 50–5000 character pilot privacy and consent notice before inviting participants.', 'warning')
        readiness['consent_notice'] = ''
    else:
        readiness['consent_notice'] = consent_notice
    pilot.readiness_json = json.dumps(readiness, ensure_ascii=False)
    pilot.status = (
        'ready'
        if retention_days is not None
        and 1 <= retention_days <= 3650
        and len(consent_notice) >= 50
        and all(readiness[item] for item in PILOT_READINESS_ITEMS)
        else 'draft'
    )
    db.session.commit()

    write_audit(
        'blcdp_pilot_readiness_updated',
        'blcdp_pilot',
        str(pilot.id),
        after={'status': pilot.status, 'readiness': readiness},
    )
    flash('Pilot readiness updated.', 'success')
    return redirect(url_for('blcdp.pilot_status'))


@blcdp_bp.route('/pilot/create', methods=['POST'])
@login_required
def create_pilot():
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean'}):
        flash('Only an academic or platform administrator can create a pilot.', 'danger')
        return redirect(url_for('blcdp.pilot_status'))

    window_id = get_session_window_id()
    assessment = (
        BLCDPAssessment.query
        .filter(
            BLCDPAssessment.status == 'published',
            or_(BLCDPAssessment.window_id == window_id, BLCDPAssessment.window_id.is_(None)),
        )
        .first()
    )
    framework = (
        BLCDPFrameworkVersion.query
        .filter(
            BLCDPFrameworkVersion.status == 'published',
            or_(BLCDPFrameworkVersion.window_id == window_id, BLCDPFrameworkVersion.window_id.is_(None)),
        )
        .first()
    )
    if assessment is None or framework is None:
        flash('A published framework and diagnostic assessment are required before creating a pilot.', 'danger')
        return redirect(url_for('blcdp.pilot_status'))

    code = (request.form.get('code') or 'mvp-pilot').strip()
    name = (request.form.get('name') or 'BLCDP Controlled MVP Pilot').strip()
    try:
        target_participants = max(0, int(request.form.get('target_participants') or 0))
    except (TypeError, ValueError):
        target_participants = 0

    existing = BLCDPPilot.query.filter_by(window_id=window_id, code=code).first()
    if existing is None:
        existing = BLCDPPilot(
            window_id=window_id,
            code=code,
            name=name,
            stage_id=assessment.stage_id,
            framework_version_id=framework.id,
            target_participants=target_participants,
            created_by_user_id=current_user.id,
        )
        db.session.add(existing)
        db.session.commit()

    write_audit(
        'blcdp_pilot_created',
        'blcdp_pilot',
        str(existing.id),
        after={'code': existing.code, 'target_participants': existing.target_participants},
    )
    flash('Controlled pilot record created.', 'success')
    return redirect(url_for('blcdp.pilot_status'))


@blcdp_bp.route('/pilot/<int:pilot_id>/invite', methods=['POST'])
@login_required
def invite_pilot_participants(pilot_id):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean'}):
        flash('Only an academic or platform administrator can invite pilot participants.', 'danger')
        return redirect(url_for('blcdp.pilot_status'))

    window_id = get_session_window_id()
    pilot = BLCDPPilot.query.filter(
        BLCDPPilot.id == pilot_id,
        or_(BLCDPPilot.window_id == window_id, BLCDPPilot.window_id.is_(None)),
    ).first()
    if pilot is None:
        flash('Pilot not found.', 'danger')
        return redirect(url_for('blcdp.pilot_status'))
    if pilot.status != 'ready':
        flash('Complete and approve the pilot readiness checklist before inviting participants.', 'danger')
        return redirect(url_for('blcdp.pilot_status'))

    assignable_ids = {
        user.id for _, user in _blcdp_assignable_students()
    }
    requested_ids = {
        user_id for user_id in request.form.getlist('student_user_ids', type=int)
        if user_id in assignable_ids
    }
    if not requested_ids:
        flash('Select at least one valid student account to invite.', 'danger')
        return redirect(url_for('blcdp.pilot_status'))

    invited_count = 0
    for student_user_id in requested_ids:
        participant = BLCDPPilotParticipant.query.filter_by(
            pilot_id=pilot.id,
            student_user_id=student_user_id,
        ).first()
        if participant is None:
            participant = BLCDPPilotParticipant(
                pilot_id=pilot.id,
                student_user_id=student_user_id,
            )
            db.session.add(participant)
            invited_count += 1
        elif participant.status == 'withdrawn':
            participant.status = 'invited'
            participant.consent_status = 'pending'
            participant.consented_at = None
            participant.withdrawn_at = None
            invited_count += 1

    db.session.commit()
    write_audit(
        'blcdp_pilot_participants_invited',
        'blcdp_pilot',
        str(pilot.id),
        after={'invited_by_user_id': current_user.id, 'recipient_count': invited_count},
    )
    flash(f'{invited_count} pilot invitation(s) created.', 'success')
    return redirect(url_for('blcdp.pilot_status'))


@blcdp_bp.route('/pilot/<int:pilot_id>/consent', methods=['POST'])
@login_required
def update_pilot_consent(pilot_id):
    window_id = get_session_window_id()
    pilot = BLCDPPilot.query.filter(
        BLCDPPilot.id == pilot_id,
        or_(BLCDPPilot.window_id == window_id, BLCDPPilot.window_id.is_(None)),
    ).first()
    if pilot is None:
        flash('Pilot not found.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    participant = BLCDPPilotParticipant.query.filter_by(
        pilot_id=pilot.id,
        student_user_id=current_user.id,
    ).first()
    if participant is None or participant.status not in ('invited', 'active'):
        flash('There is no active invitation for this pilot.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    decision = (request.form.get('consent') or '').strip()
    if decision == 'give':
        if pilot.status != 'ready':
            flash('This pilot is not open for participation.', 'danger')
            return redirect(url_for('blcdp.student_dashboard'))
        if participant.status != 'invited' or participant.consent_status != 'pending':
            flash('This pilot invitation has already been answered.', 'danger')
            return redirect(url_for('blcdp.student_dashboard'))
        participant.consent_status = 'consented'
        participant.status = 'active'
        participant.consented_at = datetime.utcnow()
        participant.withdrawn_at = None
        message = 'Pilot consent recorded.'
    elif decision == 'withdraw':
        if participant.consent_status != 'consented':
            flash('Only a participant who has consented can withdraw.', 'danger')
            return redirect(url_for('blcdp.student_dashboard'))
        participant.consent_status = 'withdrawn'
        participant.status = 'withdrawn'
        participant.withdrawn_at = datetime.utcnow()
        message = 'Pilot participation withdrawn.'
    elif decision == 'decline':
        if participant.status != 'invited' or participant.consent_status != 'pending':
            flash('This pilot invitation has already been answered.', 'danger')
            return redirect(url_for('blcdp.student_dashboard'))
        participant.consent_status = 'declined'
        participant.status = 'withdrawn'
        participant.withdrawn_at = datetime.utcnow()
        message = 'Pilot invitation declined.'
    else:
        flash('Choose a valid consent decision.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    db.session.commit()
    write_audit(
        'blcdp_pilot_consent_updated',
        'blcdp_pilot_participant',
        str(participant.id),
        after={'consent_status': participant.consent_status},
    )
    flash(message, 'success')
    return redirect(url_for('blcdp.student_dashboard'))


def _purge_blcdp_student_records(student_user_id):
    attempt_ids = [row[0] for row in db.session.query(BLCDPAssessmentAttempt.id).filter_by(
        student_user_id=student_user_id
    ).all()]
    assignment_ids = [row[0] for row in db.session.query(BLCDPTaskAssignment.id).filter_by(
        student_user_id=student_user_id
    ).all()]
    submission_ids = [row[0] for row in db.session.query(BLCDPSubmission.id).filter_by(
        student_user_id=student_user_id
    ).all()]
    version_ids = [row[0] for row in db.session.query(BLCDPSubmissionVersion.id).filter(
        BLCDPSubmissionVersion.submission_id.in_(submission_ids or [-1])
    ).all()]
    ai_task_ids = [row[0] for row in db.session.query(BLCDPTask.id).filter_by(
        student_user_id=student_user_id
    ).all()]
    plan_ids = [row[0] for row in db.session.query(BLCDPDevelopmentPlan.id).filter_by(
        student_user_id=student_user_id
    ).all()]
    evaluation_ids = [row[0] for row in db.session.query(BLCDPEvaluation.id).filter(
        BLCDPEvaluation.submission_version_id.in_(version_ids or [-1])
    ).all()]

    db.session.query(BLCDPFairnessEvent).filter(
        BLCDPFairnessEvent.evaluation_id.in_(evaluation_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPEvaluation).filter(
        BLCDPEvaluation.id.in_(evaluation_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPEvaluationJob).filter(or_(
        BLCDPEvaluationJob.submission_version_id.in_(version_ids or [-1]),
        BLCDPEvaluationJob.attempt_id.in_(attempt_ids or [-1]),
    )).delete(synchronize_session=False)
    db.session.query(BLCDPLearningCycle).filter_by(
        student_user_id=student_user_id
    ).update({'previous_cycle_id': None}, synchronize_session=False)
    db.session.query(BLCDPLearningCycle).filter_by(
        student_user_id=student_user_id
    ).delete(synchronize_session=False)
    db.session.query(BLCDPSubmissionVersion).filter(
        BLCDPSubmissionVersion.id.in_(version_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPSubmission).filter(
        BLCDPSubmission.id.in_(submission_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPCompetencyEvidence).filter(
        BLCDPCompetencyEvidence.attempt_id.in_(attempt_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPAssessmentResponse).filter(
        BLCDPAssessmentResponse.attempt_id.in_(attempt_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPCompetencyProfile).filter(
        BLCDPCompetencyProfile.attempt_id.in_(attempt_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPDiagnosticAssignment).filter_by(
        student_user_id=student_user_id
    ).delete(synchronize_session=False)
    db.session.query(BLCDPTutorMessage).filter(
        BLCDPTutorMessage.assignment_id.in_(assignment_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPTaskAssignment).filter(
        BLCDPTaskAssignment.id.in_(assignment_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPPlanEntry).filter(
        BLCDPPlanEntry.plan_id.in_(plan_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPDevelopmentPlan).filter(
        BLCDPDevelopmentPlan.id.in_(plan_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPTaskPrerequisite).filter(
        BLCDPTaskPrerequisite.task_id.in_(ai_task_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPTask).filter(
        BLCDPTask.id.in_(ai_task_ids or [-1])
    ).delete(synchronize_session=False)

    generated_assessment_ids = [row[0] for row in db.session.query(BLCDPAssessment.id).filter_by(
        generated_for_user_id=student_user_id
    ).all()]
    db.session.query(BLCDPAssessmentItem).filter(
        BLCDPAssessmentItem.assessment_id.in_(generated_assessment_ids or [-1])
    ).delete(synchronize_session=False)
    db.session.query(BLCDPAssessment).filter(
        BLCDPAssessment.id.in_(generated_assessment_ids or [-1])
    ).delete(synchronize_session=False)

    db.session.query(BLCDPPilotParticipant).filter_by(
        student_user_id=student_user_id
    ).delete(synchronize_session=False)


@blcdp_bp.cli.command('purge-expired-pilot-data')
def purge_expired_pilot_data_command():
    """Delete BLCDP student evidence after the configured post-withdrawal period."""
    now = datetime.utcnow()
    participants = BLCDPPilotParticipant.query.filter(
        BLCDPPilotParticipant.consent_status == 'withdrawn',
        BLCDPPilotParticipant.withdrawn_at.isnot(None),
    ).all()
    withdrawn_user_ids = {
        participant.student_user_id for participant in participants
    }
    for participant in participants:
        try:
            settings = json.loads(participant.pilot.readiness_json or '{}')
            retention_days = int(settings.get('evidence_retention_days') or 0)
        except (TypeError, ValueError, json.JSONDecodeError, AttributeError):
            retention_days = 0
    purged = 0
    for student_user_id in withdrawn_user_ids:
        participant_rows = BLCDPPilotParticipant.query.filter_by(
            student_user_id=student_user_id
        ).all()
        if any(
            participant.consent_status in ('pending', 'consented')
            or participant.status in ('invited', 'active')
            for participant in participant_rows
        ):
            continue
        withdrawn_rows = [
            participant for participant in participant_rows
            if participant.consent_status == 'withdrawn'
        ]
        retention_periods = []
        for participant in withdrawn_rows:
            try:
                settings = json.loads(participant.pilot.readiness_json or '{}')
                retention_days = int(settings.get('evidence_retention_days') or 0)
            except (TypeError, ValueError, json.JSONDecodeError, AttributeError):
                retention_days = 0
            if (
                retention_days <= 0
                or participant.withdrawn_at is None
                or participant.withdrawn_at + timedelta(days=retention_days) > now
            ):
                retention_periods = []
                break
            retention_periods.append(retention_days)
        if not withdrawn_rows or not retention_periods:
            continue
        _purge_blcdp_student_records(student_user_id)
        write_audit(
            'blcdp_retention_purge_completed',
            'blcdp_student_evidence',
            'retention-policy',
            after={'retention_periods_days': retention_periods},
        )
        purged += 1
    db.session.commit()
    print(f'Purged BLCDP records for {purged} withdrawn participant account(s).')


EXPANSION_TARGETS = (
    'additional_domains',
    'additional_stages',
    'bangla_and_english_parity',
    'audio_video_submissions',
    'institutional_analytics',
)


@blcdp_bp.route('/validation')
@login_required
def validation_status():
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('You do not have permission to view validation status.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))

    window_id = get_session_window_id()
    studies = BLCDPValidationStudy.query.filter(
        or_(BLCDPValidationStudy.window_id == window_id, BLCDPValidationStudy.window_id.is_(None)),
    ).order_by(BLCDPValidationStudy.created_at.desc()).all()
    fairness_events = BLCDPFairnessEvent.query.filter(
        or_(BLCDPFairnessEvent.window_id == window_id, BLCDPFairnessEvent.window_id.is_(None)),
    ).order_by(BLCDPFairnessEvent.created_at.desc()).all()
    for event in fairness_events:
        try:
            event_details = json.loads(event.details_json or '{}')
        except (TypeError, ValueError, json.JSONDecodeError):
            event_details = {}
        event.details_summary = event_details.get('summary', '')
    framework = (
        BLCDPFrameworkVersion.query
        .filter(
            BLCDPFrameworkVersion.status == 'published',
            or_(BLCDPFrameworkVersion.window_id == window_id, BLCDPFrameworkVersion.window_id.is_(None)),
        )
        .order_by(BLCDPFrameworkVersion.published_at.desc(), BLCDPFrameworkVersion.id.desc())
        .first()
    )
    gates = {}
    gate_evidence = {}
    if framework:
        gate_rows = BLCDPExpansionGate.query.filter_by(
            window_id=window_id,
            framework_version_id=framework.id,
        ).all()
        gates = {gate.target: gate for gate in gate_rows}
        for gate in gate_rows:
            try:
                gate_evidence[gate.id] = json.loads(gate.evidence_json or '{}')
            except (TypeError, ValueError, json.JSONDecodeError):
                gate_evidence[gate.id] = {}

    open_events = sum(1 for event in fairness_events if event.disposition == 'open')
    disagreement_count = sum(
        1 for event in fairness_events
        if event.event_type in ('ai_teacher_disagreement', 'low_confidence_evaluation')
    )
    return render_template(
        'blcdp/validation_status.html',
        studies=studies,
        fairness_events=fairness_events,
        open_events=open_events,
        disagreement_count=disagreement_count,
        expansion_targets=EXPANSION_TARGETS,
        expansion_gates=gates,
        expansion_gate_evidence=gate_evidence,
        can_manage_validation=bool(roles & {'admin', 'head', 'dean'}),
    )


@blcdp_bp.route('/validation/studies/create', methods=['POST'])
@login_required
def create_validation_study():
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean'}):
        flash('Only academic or platform administrators can create validation studies.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    window_id = get_session_window_id()
    framework = (
        BLCDPFrameworkVersion.query
        .filter(
            BLCDPFrameworkVersion.status == 'published',
            or_(BLCDPFrameworkVersion.window_id == window_id, BLCDPFrameworkVersion.window_id.is_(None)),
        )
        .first()
    )
    if framework is None:
        flash('A published framework is required before creating a validation study.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    code = (request.form.get('code') or '').strip()
    title = (request.form.get('title') or '').strip()
    study_type = (request.form.get('study_type') or '').strip()
    allowed_types = {
        'psychometric', 'usability', 'fairness', 'ai_scoring',
        'learning_effectiveness', 'language_accessibility', 'inter_rater',
    }
    if not code or not title or study_type not in allowed_types:
        flash('Provide a code, title and valid study type.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    pilot_id = None
    raw_pilot_id = (request.form.get('pilot_id') or '').strip()
    if raw_pilot_id:
        try:
            candidate = BLCDPPilot.query.get(int(raw_pilot_id))
            if candidate and (candidate.window_id in (None, window_id)):
                pilot_id = candidate.id
        except (TypeError, ValueError):
            pilot_id = None

    existing = BLCDPValidationStudy.query.filter_by(
        window_id=window_id,
        pilot_id=pilot_id,
        code=code,
    ).first()
    if existing is None:
        existing = BLCDPValidationStudy(
            window_id=window_id,
            pilot_id=pilot_id,
            framework_version_id=framework.id,
            code=code,
            title=title,
            study_type=study_type,
            status='planned',
        )
        db.session.add(existing)
        db.session.commit()

    write_audit(
        'blcdp_validation_study_created',
        'blcdp_validation_study',
        str(existing.id),
        after={'code': code, 'study_type': study_type},
    )
    flash('Validation study record created.', 'success')
    return redirect(url_for('blcdp.validation_status'))


@blcdp_bp.route('/validation/studies/<int:study_id>/complete', methods=['POST'])
@login_required
def complete_validation_study(study_id):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean'}):
        flash('Only an academic or platform administrator can complete a validation study.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    window_id = get_session_window_id()
    study = BLCDPValidationStudy.query.filter(
        BLCDPValidationStudy.id == study_id,
        or_(BLCDPValidationStudy.window_id == window_id, BLCDPValidationStudy.window_id.is_(None)),
    ).first()
    if study is None:
        flash('Validation study not found.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    summary = (request.form.get('summary') or '').strip()
    if len(summary) < 50 or len(summary) > 5000:
        flash('Provide a 50–5000 character summary of the study methods and results.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    study.summary_json = json.dumps({
        'summary': summary,
        'completed_by_user_id': current_user.id,
        'completed_at': datetime.utcnow().isoformat(),
    }, ensure_ascii=False)
    study.status = 'completed'
    study.completed_at = datetime.utcnow()
    db.session.commit()
    write_audit(
        'blcdp_validation_study_completed',
        'blcdp_validation_study',
        str(study.id),
        after={'study_type': study.study_type, 'completed_by_user_id': current_user.id},
    )
    flash('Validation study marked complete with its results recorded.', 'success')
    return redirect(url_for('blcdp.validation_status'))


@blcdp_bp.route('/validation/fairness', methods=['POST'])
@login_required
def create_fairness_event():
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean', 'teacher'}):
        flash('You do not have permission to record validation events.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    window_id = get_session_window_id()
    event_type = (request.form.get('event_type') or '').strip()
    allowed_types = {
        'ai_teacher_disagreement',
        'low_confidence_evaluation',
        'accessibility_issue',
        'language_or_fairness_concern',
        'score_pattern_anomaly',
    }
    if event_type not in allowed_types:
        flash('Choose a valid fairness or validation event type.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    details = (request.form.get('details') or '').strip()
    event = BLCDPFairnessEvent(
        window_id=window_id,
        event_type=event_type,
        severity=(request.form.get('severity') or 'review').strip(),
        details_json=json.dumps({'summary': details}, ensure_ascii=False),
        disposition='open',
    )
    db.session.add(event)
    db.session.commit()
    write_audit(
        'blcdp_fairness_event_created',
        'blcdp_fairness_event',
        str(event.id),
        after={'event_type': event_type, 'severity': event.severity},
    )
    flash('Validation concern recorded for review.', 'success')
    return redirect(url_for('blcdp.validation_status'))


@blcdp_bp.route('/validation/fairness/<int:event_id>/resolve', methods=['POST'])
@login_required
def resolve_fairness_event(event_id):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean'}):
        flash('Only an academic or platform administrator can resolve validation events.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    window_id = get_session_window_id()
    event = BLCDPFairnessEvent.query.filter(
        BLCDPFairnessEvent.id == event_id,
        or_(BLCDPFairnessEvent.window_id == window_id, BLCDPFairnessEvent.window_id.is_(None)),
    ).first()
    if event is None:
        flash('Validation event not found.', 'danger')
        return redirect(url_for('blcdp.validation_status'))
    if event.disposition != 'open':
        flash('This validation event has already been reviewed.', 'info')
        return redirect(url_for('blcdp.validation_status'))

    decision = (request.form.get('decision') or '').strip()
    resolution = (request.form.get('resolution') or '').strip()
    if decision not in ('resolved', 'dismissed') or len(resolution) < 20 or len(resolution) > 3000:
        flash('Choose a resolution and provide a 20–3000 character explanation.', 'danger')
        return redirect(url_for('blcdp.validation_status'))
    try:
        details = json.loads(event.details_json or '{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        details = {}
    details['resolution'] = {
        'decision': decision,
        'summary': resolution,
        'reviewed_by_user_id': current_user.id,
        'reviewed_at': datetime.utcnow().isoformat(),
    }
    event.details_json = json.dumps(details, ensure_ascii=False)
    event.disposition = decision
    event.reviewed_by_user_id = current_user.id
    event.reviewed_at = datetime.utcnow()
    db.session.commit()
    write_audit(
        'blcdp_validation_event_resolved',
        'blcdp_fairness_event',
        str(event.id),
        after={'disposition': decision, 'reviewed_by_user_id': current_user.id},
    )
    flash('Validation event review saved.', 'success')
    return redirect(url_for('blcdp.validation_status'))


@blcdp_bp.route('/validation/expansion/<string:target>/evidence', methods=['POST'])
@login_required
def submit_expansion_evidence(target):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean'}):
        flash('Only academic or platform administrators can submit expansion evidence.', 'danger')
        return redirect(url_for('blcdp.validation_status'))
    if target not in EXPANSION_TARGETS:
        flash('Unknown expansion target.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    evidence_summary = (request.form.get('evidence') or '').strip()
    if len(evidence_summary) < 50 or len(evidence_summary) > 5000:
        flash('Provide 50–5000 characters describing the validation evidence and its source.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    window_id = get_session_window_id()
    framework = (
        BLCDPFrameworkVersion.query
        .filter(
            BLCDPFrameworkVersion.status == 'published',
            or_(BLCDPFrameworkVersion.window_id == window_id, BLCDPFrameworkVersion.window_id.is_(None)),
        )
        .order_by(BLCDPFrameworkVersion.published_at.desc(), BLCDPFrameworkVersion.id.desc())
        .first()
    )
    if framework is None:
        flash('A published framework is required.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    gate = BLCDPExpansionGate.query.filter_by(
        window_id=window_id,
        framework_version_id=framework.id,
        target=target,
    ).first()
    if gate is None:
        gate = BLCDPExpansionGate(
            window_id=window_id,
            framework_version_id=framework.id,
            target=target,
        )
        db.session.add(gate)
    gate.gate_status = 'pending_review'
    gate.approved_by_user_id = None
    gate.approved_at = None
    gate.evidence_json = json.dumps({
        'summary': evidence_summary,
        'submitted_by_user_id': current_user.id,
        'submitted_at': datetime.utcnow().isoformat(),
    }, ensure_ascii=False)
    db.session.commit()

    write_audit(
        'blcdp_expansion_evidence_submitted',
        'blcdp_expansion_gate',
        str(gate.id),
        after={'target': target, 'submitted_by_user_id': current_user.id, 'gate_status': gate.gate_status},
    )
    flash('Expansion evidence submitted for review. The gate remains closed pending review.', 'success')
    return redirect(url_for('blcdp.validation_status'))


@blcdp_bp.route('/validation/expansion/<string:target>/review', methods=['POST'])
@login_required
def review_expansion_evidence(target):
    roles = set(parse_roles(current_user.role))
    if not (roles & {'admin', 'head', 'dean'}):
        flash('Only an academic or platform administrator can review expansion evidence.', 'danger')
        return redirect(url_for('blcdp.validation_status'))
    if target not in EXPANSION_TARGETS:
        flash('Unknown expansion target.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    window_id = get_session_window_id()
    framework = BLCDPFrameworkVersion.query.filter(
        BLCDPFrameworkVersion.status == 'published',
        or_(BLCDPFrameworkVersion.window_id == window_id, BLCDPFrameworkVersion.window_id.is_(None)),
    ).order_by(BLCDPFrameworkVersion.published_at.desc(), BLCDPFrameworkVersion.id.desc()).first()
    if framework is None:
        flash('A published framework is required.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    gate = BLCDPExpansionGate.query.filter_by(
        window_id=window_id,
        framework_version_id=framework.id,
        target=target,
    ).first()
    if gate is None or gate.gate_status != 'pending_review':
        flash('There is no submitted expansion evidence awaiting review.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    try:
        evidence = json.loads(gate.evidence_json or '{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        evidence = {}
    if evidence.get('submitted_by_user_id') == current_user.id:
        flash('A different administrator must review the submitted evidence.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    decision = (request.form.get('decision') or '').strip()
    review_note = (request.form.get('review_note') or '').strip()
    if decision not in ('approve', 'reject') or len(review_note) < 20 or len(review_note) > 3000:
        flash('Choose a review decision and provide a 20–3000 character explanation.', 'danger')
        return redirect(url_for('blcdp.validation_status'))

    if decision == 'approve':
        completed_study = BLCDPValidationStudy.query.filter(
            BLCDPValidationStudy.framework_version_id == framework.id,
            BLCDPValidationStudy.status == 'completed',
            or_(BLCDPValidationStudy.window_id == window_id, BLCDPValidationStudy.window_id.is_(None)),
        ).first()
        ready_pilot = BLCDPPilot.query.filter(
            BLCDPPilot.framework_version_id == framework.id,
            BLCDPPilot.status == 'ready',
            or_(BLCDPPilot.window_id == window_id, BLCDPPilot.window_id.is_(None)),
        ).first()
        consenting_participant = BLCDPPilotParticipant.query.join(
            BLCDPPilot, BLCDPPilot.id == BLCDPPilotParticipant.pilot_id
        ).filter(
            BLCDPPilot.framework_version_id == framework.id,
            BLCDPPilot.status == 'ready',
            BLCDPPilotParticipant.consent_status == 'consented',
            or_(BLCDPPilot.window_id == window_id, BLCDPPilot.window_id.is_(None)),
        ).first()
        open_issue = BLCDPFairnessEvent.query.filter(
            BLCDPFairnessEvent.disposition == 'open',
            or_(BLCDPFairnessEvent.window_id == window_id, BLCDPFairnessEvent.window_id.is_(None)),
        ).first()
        if not completed_study or not ready_pilot or not consenting_participant or open_issue:
            flash(
                'Approval is blocked until a validation study is complete, a ready pilot has a consenting participant, and all fairness issues are resolved.',
                'danger',
            )
            return redirect(url_for('blcdp.validation_status'))
        gate.gate_status = 'approved'
        gate.approved_by_user_id = current_user.id
        gate.approved_at = datetime.utcnow()
    else:
        gate.gate_status = 'rejected'
        gate.approved_by_user_id = None
        gate.approved_at = None

    evidence['review'] = {
        'decision': decision,
        'note': review_note,
        'reviewed_by_user_id': current_user.id,
        'reviewed_at': datetime.utcnow().isoformat(),
    }
    gate.evidence_json = json.dumps(evidence, ensure_ascii=False)
    db.session.commit()
    write_audit(
        'blcdp_expansion_evidence_reviewed',
        'blcdp_expansion_gate',
        str(gate.id),
        after={'target': target, 'decision': decision, 'reviewed_by_user_id': current_user.id},
    )
    flash('Expansion evidence approved.' if decision == 'approve' else 'Expansion evidence rejected.', 'success')
    return redirect(url_for('blcdp.validation_status'))


# ---------------------------------------------------------------------------
# Learning cycle: diagnostic score review, AI re-scoring and round closure
# ---------------------------------------------------------------------------

def _teacher_attempt_or_none(attempt_id):
    window_id = get_session_window_id()
    attempt = BLCDPAssessmentAttempt.query.filter(
        BLCDPAssessmentAttempt.id == attempt_id,
        BLCDPAssessmentAttempt.status == 'submitted',
        or_(BLCDPAssessmentAttempt.window_id == window_id, BLCDPAssessmentAttempt.window_id.is_(None)),
    ).first()
    if attempt is None or not _blcdp_teacher_can_access_student(attempt.student_user_id):
        return None
    return attempt


@blcdp_bp.route('/teacher/attempts/<int:attempt_id>/scores', methods=['GET', 'POST'])
@login_required
def review_diagnostic_scores(attempt_id):
    if not _blcdp_teacher_allowed():
        flash('Only a teacher or administrator can confirm diagnostic scores.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))
    attempt = _teacher_attempt_or_none(attempt_id)
    if attempt is None:
        flash('Diagnostic attempt not found.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    window_id = get_session_window_id()

    responses = lcdp_cycle.written_responses(attempt.id)
    items = {
        item.id: item for item in BLCDPAssessmentItem.query.filter(
            BLCDPAssessmentItem.id.in_([response.item_id for response in responses] or [-1]),
        ).all()
    }
    rows = []
    for response in responses:
        try:
            metadata = json.loads(response.evidence_json or '{}')
        except (TypeError, ValueError, json.JSONDecodeError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        rows.append({
            'response': response,
            'item': items.get(response.item_id),
            'ai_score': metadata.get('ai_score'),
            'ai_note': metadata.get('ai_note') or '',
            'metadata': metadata,
        })
    rows.sort(key=lambda row: (row['item'].sort_order if row['item'] else 0, row['response'].id))
    job = lcdp_cycle.latest_diagnostic_job(attempt.id)
    profile = BLCDPCompetencyProfile.query.filter_by(attempt_id=attempt.id).first()

    if request.method == 'POST':
        if profile is not None and profile.status == 'confirmed' and all(
            row['response'].score_status == 'scored' for row in rows
        ):
            flash('These scores are already confirmed.', 'info')
            return redirect(url_for('blcdp.teacher_dashboard'))
        teacher_scores = {}
        for row in rows:
            response = row['response']
            maximum = row['item'].max_score if row['item'] else (response.max_score or 0)
            raw = (request.form.get(f'score_{response.id}') or '').strip()
            try:
                score = float(raw)
            except (TypeError, ValueError):
                flash('Enter a score for every written answer.', 'danger')
                return redirect(url_for('blcdp.review_diagnostic_scores', attempt_id=attempt.id))
            if not math.isfinite(score) or not 0 <= score <= maximum:
                flash(f'Each score must be between 0 and the question maximum ({maximum}).', 'danger')
                return redirect(url_for('blcdp.review_diagnostic_scores', attempt_id=attempt.id))
            teacher_scores[response.id] = (score, maximum)

        disagreements = []
        for row in rows:
            response = row['response']
            score, maximum = teacher_scores[response.id]
            metadata = row['metadata']
            metadata['teacher_score'] = score
            metadata['teacher_scored_by_user_id'] = current_user.id
            response.evidence_json = json.dumps(metadata, ensure_ascii=False)
            response.score = score
            response.score_status = 'scored'
            ai_score = row['ai_score']
            if isinstance(ai_score, (int, float)) and maximum:
                difference = abs(float(ai_score) - score) / maximum
                if difference >= 0.25:
                    disagreements.append({
                        'item_code': row['item'].code if row['item'] else '',
                        'ai_score': ai_score,
                        'teacher_score': score,
                        'normalized_difference': round(difference, 3),
                    })
            for evidence in BLCDPCompetencyEvidence.query.filter_by(
                attempt_id=attempt.id, response_id=response.id,
            ).all():
                evidence.score = score
                evidence.max_score = maximum
                evidence.measurement_status = 'teacher_confirmed'
                evidence.evidence_summary = (
                    f'Teacher-confirmed score {score:g}/{maximum}'
                    + (f' (AI suggested {float(ai_score):g}).' if isinstance(ai_score, (int, float)) else '.')
                )
        if disagreements:
            db.session.add(BLCDPFairnessEvent(
                window_id=window_id,
                event_type='ai_teacher_diagnostic_disagreement',
                severity='high' if any(item['normalized_difference'] >= 0.5 for item in disagreements) else 'review',
                details_json=json.dumps({
                    'summary': 'AI and teacher diagnostic scores differ materially.',
                    'attempt_id': attempt.id,
                    'item_differences': disagreements,
                }, ensure_ascii=False),
                disposition='open',
            ))
        db.session.flush()
        profile = _build_competency_profile(attempt, window_id)
        profile.status = 'confirmed'
        profile.measurement_notes = (
            'Objective answers are scored automatically; written answers were scored by AI and '
            'confirmed by the teacher. This profile is not a national benchmark.'
        )
        db.session.add(profile)
        if job is not None and job.status in ('pending', 'failed', 'awaiting_confirm'):
            job.status = 'cancelled'
        db.session.flush()
        lcdp_cycle.refresh_cycle_for_attempt(attempt.id)
        db.session.commit()
        write_audit(
            'blcdp_cycle_diagnostic_scores_confirmed',
            'blcdp_assessment_attempt',
            str(attempt.id),
            after={
                'confirmed_by_user_id': current_user.id,
                'item_count': len(rows),
                'disagreement_count': len(disagreements),
            },
        )
        if _auto_plan_for_attempt(attempt.id, window_id) is not None:
            flash('Scores confirmed. AI drafted the plan and opened the first tasks.', 'success')
        else:
            flash('Scores confirmed. Draft the development plan from the cycle queue.', 'success')
        return redirect(url_for('blcdp.teacher_dashboard'))

    if not rows and (profile is None or profile.status != 'confirmed'):
        if profile is not None:
            profile.status = 'confirmed'
            lcdp_cycle.refresh_cycle_for_attempt(attempt.id)
            db.session.commit()
        flash('This test has no written answers to score.', 'info')
        return redirect(url_for('blcdp.teacher_dashboard'))
    return render_template(
        'blcdp/teacher_review_scores.html',
        attempt=attempt,
        rows=rows,
        job=job,
        profile=profile,
        student=User.query.get(attempt.student_user_id),
    )


@blcdp_bp.route('/teacher/attempts/<int:attempt_id>/scores/ai', methods=['POST'])
@login_required
def rerun_diagnostic_scoring(attempt_id):
    if not _blcdp_teacher_allowed():
        abort(403)
    attempt = _teacher_attempt_or_none(attempt_id)
    if attempt is None:
        flash('Diagnostic attempt not found.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    job = lcdp_cycle.latest_diagnostic_job(attempt.id)
    if job is not None and job.status in ('pending', 'running'):
        flash('AI scoring is already queued.', 'info')
    else:
        db.session.add(BLCDPEvaluationJob(
            window_id=get_session_window_id(),
            job_type='diagnostic',
            attempt_id=attempt.id,
            status='pending',
            prompt_version='lcdp-diagnostic-score-v1',
        ))
        db.session.flush()
        lcdp_cycle.refresh_cycle_for_attempt(attempt.id)
        db.session.commit()
        flash('AI scoring queued again.', 'success')
    return redirect(url_for('blcdp.teacher_dashboard'))


@blcdp_bp.route('/teacher/cycles/<int:cycle_id>/close', methods=['POST'])
@login_required
def close_learning_cycle(cycle_id):
    if not _blcdp_teacher_allowed():
        abort(403)
    window_id = get_session_window_id()
    cycle = BLCDPLearningCycle.query.filter(
        BLCDPLearningCycle.id == cycle_id,
        or_(BLCDPLearningCycle.window_id == window_id, BLCDPLearningCycle.window_id.is_(None)),
    ).first()
    if cycle is None or not _blcdp_teacher_can_access_student(cycle.student_user_id):
        flash('Learning round not found.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    note = (request.form.get('closure_note') or '').strip()
    if not note:
        flash('Add a short note explaining why this round is being closed.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    cycle.status = 'completed'
    cycle.completed_at = datetime.utcnow()
    cycle.closure_note = note[:3000]
    db.session.commit()
    write_audit(
        'blcdp_cycle_closed',
        'blcdp_learning_cycle',
        str(cycle.id),
        after={'closed_by_user_id': current_user.id, 'note': cycle.closure_note},
    )
    flash('Round closed. You can start the next round when ready.', 'success')
    return redirect(url_for('blcdp.teacher_dashboard'))


# ---------------------------------------------------------------------------
# Deleting tests, plans and tasks (only by the teacher who gave them)
# ---------------------------------------------------------------------------

def _safe_next(default_endpoint, **values):
    target = request.form.get('next') or ''
    if target.startswith('/') and not target.startswith('//') and '\\' not in target:
        return target
    return url_for(default_endpoint, **values)


@blcdp_bp.route('/teacher/diagnostic-assignments/<int:assignment_id>/delete', methods=['POST'])
@login_required
def delete_diagnostic_assignment(assignment_id):
    if not _blcdp_teacher_allowed():
        abort(403)
    window_id = get_session_window_id()
    assignment = BLCDPDiagnosticAssignment.query.filter(
        BLCDPDiagnosticAssignment.id == assignment_id,
        or_(BLCDPDiagnosticAssignment.window_id == window_id, BLCDPDiagnosticAssignment.window_id.is_(None)),
    ).first()
    if assignment is None:
        flash('Test not found.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    if not lcdp_deletion.can_delete_test(assignment, current_user.id):
        flash('Only the teacher who gave this test can delete it.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    details = {
        'student_user_id': assignment.student_user_id,
        'assessment_id': assignment.assessment_id,
        'attempt_id': assignment.attempt_id,
        **lcdp_deletion.test_impact(assignment),
    }
    lcdp_deletion.delete_test(assignment)
    db.session.commit()
    write_audit('blcdp_diagnostic_deleted', 'blcdp_diagnostic_assignment', str(assignment_id), before=details)
    flash('Test deleted, with its answers, plan and tasks.', 'success')
    return redirect(_safe_next('blcdp.teacher_dashboard'))


@blcdp_bp.route('/plans/<int:plan_id>/delete', methods=['POST'])
@login_required
def delete_development_plan(plan_id):
    if not _blcdp_teacher_allowed():
        abort(403)
    window_id = get_session_window_id()
    plan = BLCDPDevelopmentPlan.query.filter(
        BLCDPDevelopmentPlan.id == plan_id,
        or_(BLCDPDevelopmentPlan.window_id == window_id, BLCDPDevelopmentPlan.window_id.is_(None)),
    ).first()
    if plan is None:
        flash('Plan not found.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    if not lcdp_deletion.can_delete_plan(plan, current_user.id):
        flash('Only the teacher who gave this plan can delete it.', 'danger')
        return redirect(url_for('blcdp.development_plan', plan_id=plan.id))
    details = {
        'student_user_id': plan.student_user_id,
        'source_attempt_id': plan.source_attempt_id,
        'status': plan.status,
        **lcdp_deletion.plan_impact(plan),
    }
    lcdp_deletion.delete_plan(plan)
    db.session.commit()
    write_audit('blcdp_development_plan_deleted', 'blcdp_development_plan', str(plan_id), before=details)
    flash('Plan deleted. You can draft a new plan from the confirmed diagnosis.', 'success')
    return redirect(url_for('blcdp.teacher_dashboard'))


@blcdp_bp.route('/tasks/<int:assignment_id>/delete', methods=['POST'])
@login_required
def delete_task_assignment(assignment_id):
    if not _blcdp_teacher_allowed():
        abort(403)
    window_id = get_session_window_id()
    assignment = BLCDPTaskAssignment.query.filter(
        BLCDPTaskAssignment.id == assignment_id,
        or_(BLCDPTaskAssignment.window_id == window_id, BLCDPTaskAssignment.window_id.is_(None)),
    ).first()
    if assignment is None:
        flash('Task not found.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    if not lcdp_deletion.can_delete_task(assignment, current_user.id):
        flash('Only the teacher who gave this task can delete it.', 'danger')
        return redirect(url_for('blcdp.task_assignment', assignment_id=assignment.id))
    entry = BLCDPPlanEntry.query.get(assignment.plan_entry_id) if assignment.plan_entry_id else None
    plan_id = entry.plan_id if entry else None
    details = {
        'student_user_id': assignment.student_user_id,
        'task_id': assignment.task_id,
        'title': assignment.task.title,
        'plan_id': plan_id,
        **lcdp_deletion.task_impact(assignment),
    }
    lcdp_deletion.delete_task(task_assignment=assignment, window_id=window_id, user_id=current_user.id)
    db.session.commit()
    write_audit('blcdp_task_assignment_deleted', 'blcdp_task_assignment', str(assignment_id), before=details)
    flash('Task deleted.', 'success')
    if plan_id and BLCDPDevelopmentPlan.query.get(plan_id):
        return redirect(url_for('blcdp.development_plan', plan_id=plan_id))
    return redirect(url_for('blcdp.teacher_dashboard'))


@blcdp_bp.route('/plans/<int:plan_id>/entries/<int:entry_id>/delete', methods=['POST'])
@login_required
def delete_plan_entry(plan_id, entry_id):
    """Delete a planned task that has not been opened for the student yet."""
    if not _blcdp_teacher_allowed():
        abort(403)
    window_id = get_session_window_id()
    plan = BLCDPDevelopmentPlan.query.filter(
        BLCDPDevelopmentPlan.id == plan_id,
        or_(BLCDPDevelopmentPlan.window_id == window_id, BLCDPDevelopmentPlan.window_id.is_(None)),
    ).first()
    entry = BLCDPPlanEntry.query.filter_by(id=entry_id, plan_id=plan_id).first() if plan else None
    if entry is None:
        flash('Task not found.', 'danger')
        return redirect(url_for('blcdp.teacher_dashboard'))
    assignment = lcdp_cycle.entry_assignment(entry)
    allowed = (
        lcdp_deletion.can_delete_task(assignment, current_user.id) if assignment is not None
        else lcdp_deletion.can_delete_plan(plan, current_user.id)
    )
    if not allowed:
        flash('Only the teacher who gave this task can delete it.', 'danger')
        return redirect(url_for('blcdp.development_plan', plan_id=plan.id))
    details = {
        'student_user_id': plan.student_user_id,
        'plan_id': plan.id,
        'task_id': entry.task_id,
        'title': entry.task.title,
        'submissions': lcdp_deletion.task_impact(assignment)['submissions'] if assignment else 0,
    }
    lcdp_deletion.delete_task(entry=entry, window_id=window_id, user_id=current_user.id)
    db.session.commit()
    write_audit('blcdp_plan_entry_deleted', 'blcdp_plan_entry', str(entry_id), before=details)
    flash('Task deleted.', 'success')
    if BLCDPDevelopmentPlan.query.get(plan_id):
        return redirect(url_for('blcdp.development_plan', plan_id=plan_id))
    return redirect(url_for('blcdp.teacher_dashboard'))


# ---------------------------------------------------------------------------
# AI tutor inside a task, and the teacher's review sample
# ---------------------------------------------------------------------------

TUTOR_PROMPTS = {
    'hint': (
        'You are a patient legal-skills tutor. The student asked for a hint. Never write the answer '
        'or any part of it. Ask one or two guiding questions, or name the next step to think about, '
        'based on the task, the answer structure it needs, the rubric and their draft. Keep it under '
        '120 words. Reply in English.'
    ),
    'check': (
        'You are a legal-skills tutor checking a draft before it is submitted. Do not score it and do '
        'not rewrite it. For each rubric criterion (a part of the required answer structure) say in one '
        'line what is working and what to improve, citing the guideline rule it misses, then give the '
        'single most important next step. Keep it under 220 words. Reply in English.'
    ),
}
TUTOR_LIMITS = {'hint': lcdp_cycle.HINT_LIMIT, 'check': lcdp_cycle.DRAFT_CHECK_LIMIT}


def tutor_usage(assignment_id):
    usage = {'hint': 0, 'check': 0}
    for kind, in db.session.query(BLCDPTutorMessage.kind).filter_by(assignment_id=assignment_id, role='ai').all():
        usage[kind] = usage.get(kind, 0) + 1
    return usage


@blcdp_bp.route('/tasks/<int:assignment_id>/tutor/<string:kind>', methods=['POST'])
@login_required
def task_tutor(assignment_id, kind):
    if kind not in TUTOR_PROMPTS:
        abort(404)
    window_id = get_session_window_id()
    assignment = BLCDPTaskAssignment.query.filter(
        BLCDPTaskAssignment.id == assignment_id,
        BLCDPTaskAssignment.student_user_id == current_user.id,
        or_(BLCDPTaskAssignment.window_id == window_id, BLCDPTaskAssignment.window_id.is_(None)),
    ).first()
    if assignment is None:
        flash('Task not found.', 'danger')
        return redirect(url_for('blcdp.student_dashboard'))
    back = url_for('blcdp.task_assignment', assignment_id=assignment.id) + '#tutor'
    if assignment.status == 'completed':
        flash('This task is already complete.', 'info')
        return redirect(back)
    draft = (request.form.get('text_content') or '').strip()[:20000]
    if kind == 'check' and not draft:
        flash('Write a draft first, then ask AI to check it.', 'warning')
        return redirect(back)
    if tutor_usage(assignment.id).get(kind, 0) >= TUTOR_LIMITS[kind]:
        flash('You have used all the {} for this task.'.format('hints' if kind == 'hint' else 'draft checks'), 'warning')
        return redirect(back)

    task = assignment.task
    rubric = rubric_for_task(task, window_id)
    criteria = BLCDPRubricCriterion.query.filter_by(rubric_id=rubric.id).order_by(
        BLCDPRubricCriterion.sort_order.asc()).all() if rubric else []
    earlier = BLCDPTutorMessage.query.filter_by(assignment_id=assignment.id, role='ai').order_by(
        BLCDPTutorMessage.id.asc()).all()
    prompt = (
        f'Task: {task.title}\nInstructions: {task.instructions}\n'
        f'Learning objective: {task.learning_objective or ""}\n'
        + (f'{lcdp_guideline.brief(structure=task.answer_structure)}\n' if task.answer_structure else '')
        + 'Rubric:\n' + '\n'.join(f'- {c.title}: {c.description}' for c in criteria) + '\n'
        + ('Earlier tutor replies:\n' + '\n'.join(m.content[:500] for m in earlier[-3:]) + '\n' if earlier else '')
        + f'Student draft:\n{draft or "(nothing written yet)"}\n\n'
        'Return JSON only: {"reply":"..."}'
    )
    db.session.add(BLCDPTutorMessage(
        window_id=window_id, assignment_id=assignment.id, kind=kind, role='student',
        content=draft or '(asked for a hint before writing)',
    ))
    try:
        from utils.ai.client import generate_outline_json_with_meta

        result = generate_outline_json_with_meta(TUTOR_PROMPTS[kind], prompt, max_tokens=900, max_retries=1)
        data = _parse_ai_json_object(result.get('text') or '')
        reply = data.get('reply') if isinstance(data, dict) else None
        if not isinstance(reply, str) or not reply.strip():
            raise ValueError('empty tutor reply')
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception('LCDP tutor failed for assignment %s', assignment.id)
        flash('The AI tutor is not available right now. Please try again in a moment.', 'warning')
        return redirect(back)
    db.session.add(BLCDPTutorMessage(
        window_id=window_id, assignment_id=assignment.id, kind=kind, role='ai', content=reply.strip()[:4000],
    ))
    if assignment.status == 'assigned':
        assignment.status = 'in_progress'
        assignment.started_at = datetime.utcnow()
    db.session.commit()
    return redirect(back)


@blcdp_bp.route('/teacher/review-sample')
@login_required
def review_sample():
    if not _blcdp_teacher_allowed():
        abort(403)
    window_id = get_session_window_id()
    query = BLCDPEvaluation.query.filter(
        BLCDPEvaluation.flag_reason.isnot(None),
        BLCDPEvaluation.reviewed_at.is_(None),
        BLCDPEvaluation.status == 'ai_applied',
        or_(BLCDPEvaluation.window_id == window_id, BLCDPEvaluation.window_id.is_(None)),
    )
    scope = _blcdp_teacher_student_ids()
    rows = []
    for evaluation in query.order_by(BLCDPEvaluation.created_at.asc()).all():
        version, submission, assignment, entry = lcdp_progression._context(evaluation)
        if assignment is None or (scope is not None and assignment.student_user_id not in scope):
            continue
        outcome = lcdp_progression.stored_outcome(evaluation)
        rows.append({
            'evaluation': evaluation,
            'assignment': assignment,
            'mastery': outcome.get('mastery'),
            'note': outcome.get('note'),
            'hints': tutor_usage(assignment.id),
        })
    return render_template('blcdp/teacher_review_sample.html', rows=rows)
