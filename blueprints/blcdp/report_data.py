"""Data for the LCDP test report and improvement report (PDF and web)."""
import json

from sqlalchemy import or_

from blueprints.blcdp import bands as lcdp_bands
from blueprints.blcdp import cycle as lcdp_cycle
from blueprints.blcdp.models import (
    BLCDPAssessment,
    BLCDPAssessmentAttempt,
    BLCDPDevelopmentPlan,
    BLCDPEvaluation,
    BLCDPRubricCriterion,
    BLCDPStage,
    BLCDPSubmission,
    BLCDPSubmissionVersion,
    BLCDPTaskAssignment,
)
from user_models import User
from utils.timezone import bd_now, to_bd

REVIEWED_STATUSES = ('approved', 'amended', 'revision_required', 'ai_applied')


def _student_identity(student_user_id):
    user = User.query.get(student_user_id)
    if user is None:
        return 'Unknown student', ''
    student_id = user.username
    try:
        from blueprints.student_management.models import Student
        student = Student.query.filter_by(student_id=user.username).first()
        if student is not None:
            return (student.name or user.full_name or user.username), student.student_id
    except Exception:  # noqa: BLE001 - identity is cosmetic; never break a report
        pass
    return (user.full_name or user.username), student_id


def _stage(attempt):
    return BLCDPStage.query.get(attempt.stage_id) if attempt.stage_id else None


def _is_scored(attempt):
    return lcdp_bands.attempt_is_scored(attempt)


def _bands_for(attempt, scored=None):
    stage = _stage(attempt)
    if not (_is_scored(attempt) if scored is None else scored):
        return stage, {'overall': None, 'skills': []}
    return stage, lcdp_bands.attempt_bands(attempt, stage.code if stage else None)


def test_report_data(attempt):
    name, student_id = _student_identity(attempt.student_user_id)
    scored = _is_scored(attempt)
    stage, band_result = _bands_for(attempt, scored)
    assessment = BLCDPAssessment.query.get(attempt.assessment_id)
    duration = None
    if attempt.started_at and attempt.submitted_at:
        duration = max(0, int((attempt.submitted_at - attempt.started_at).total_seconds() // 60))
    domains = []
    for skill in band_result['skills']:
        if not domains or domains[-1]['name'] != skill['domain']:
            domains.append({'name': skill['domain'], 'skills': []})
        domains[-1]['skills'].append(skill)
    plan = BLCDPDevelopmentPlan.query.filter_by(source_attempt_id=attempt.id).first()
    plan_summary = lcdp_cycle.parse_rationale(plan)[0] if plan else ''
    return {
        'student_name': name,
        'student_id': student_id,
        'level_name': stage.name if stage else 'General',
        'assessment_title': assessment.title if assessment else 'LCDP diagnostic',
        'started_at_bd': to_bd(attempt.started_at),
        'submitted_at_bd': to_bd(attempt.submitted_at),
        'duration_minutes': duration,
        'scored': scored,
        'bands': band_result,
        'domains': domains,
        'plan_summary': plan_summary or None,
        'generated_at_bd': bd_now(),
    }


def _evaluation_percent(evaluation, rubric_max):
    try:
        override = json.loads(evaluation.teacher_override_json or '{}')
    except (TypeError, ValueError):
        override = {}
    scores = override.get('criterion_scores') if isinstance(override, dict) else None
    if isinstance(scores, dict) and scores:
        earned = sum(float(value or 0) for value in scores.values())
    else:
        try:
            rows = json.loads(evaluation.score_json or '[]')
        except (TypeError, ValueError):
            rows = []
        earned = sum(float(row.get('score') or 0) for row in rows if isinstance(row, dict))
    if not rubric_max:
        return None
    return max(0.0, min(100.0, round(100.0 * earned / rubric_max, 1)))


def _evaluation_mastery(evaluation):
    try:
        override = json.loads(evaluation.teacher_override_json or '{}')
    except (TypeError, ValueError):
        return None
    if not isinstance(override, dict):
        return None
    return override.get('mastery') or (override.get('ai_outcome') or {}).get('mastery')


def _student_evaluations(student_user_id, window_id):
    query = (
        BLCDPEvaluation.query
        .join(BLCDPSubmissionVersion, BLCDPSubmissionVersion.id == BLCDPEvaluation.submission_version_id)
        .join(BLCDPSubmission, BLCDPSubmission.id == BLCDPSubmissionVersion.submission_id)
        .filter(
            BLCDPSubmission.student_user_id == student_user_id,
            BLCDPEvaluation.status.in_(REVIEWED_STATUSES),
        )
    )
    if window_id is not None:
        query = query.filter(or_(BLCDPEvaluation.window_id == window_id, BLCDPEvaluation.window_id.is_(None)))
    return query.order_by(BLCDPEvaluation.created_at.asc()).all()


def improvement_report_data(student_user_id, window_id):
    name, student_id = _student_identity(student_user_id)
    attempts_query = BLCDPAssessmentAttempt.query.filter(
        BLCDPAssessmentAttempt.student_user_id == student_user_id,
        BLCDPAssessmentAttempt.submitted_at.isnot(None),
    )
    if window_id is not None:
        attempts_query = attempts_query.filter(or_(
            BLCDPAssessmentAttempt.window_id == window_id, BLCDPAssessmentAttempt.window_id.is_(None)))
    rounds, round_bands, timeline = [], [], []
    for attempt in attempts_query.order_by(BLCDPAssessmentAttempt.submitted_at.asc()).all():
        if not _is_scored(attempt):
            continue
        stage, band_result = _bands_for(attempt, True)
        level = stage.name if stage else 'General'
        rounds.append({
            'round': len(rounds) + 1,
            'level_name': level,
            'submitted_at_bd': to_bd(attempt.submitted_at),
            'overall': band_result['overall'],
        })
        round_bands.append((level, band_result))
        timeline.append({
            'date_bd': to_bd(attempt.submitted_at),
            'event': f'Diagnostic test ({level})',
            'result': f"Overall band {band_result['overall']:.1f}" if band_result['overall'] is not None else 'Scored',
        })

    skill_compare = []
    if round_bands:
        latest_level = round_bands[-1][0]
        same_level = [result for level, result in round_bands if level == latest_level]
        if len(same_level) >= 2:
            first = {row['code']: row for row in same_level[0]['skills']}
            for row in same_level[-1]['skills']:
                if row['code'] in first:
                    skill_compare.append({'name': row['name'], 'first': first[row['code']]['band'],
                                          'latest': row['band']})

    task_points, latest_mastery = [], {}
    rubric_max_cache = {}
    for evaluation in _student_evaluations(student_user_id, window_id):
        if evaluation.rubric_id not in rubric_max_cache:
            rubric_max_cache[evaluation.rubric_id] = sum(
                criterion.max_score or 0
                for criterion in BLCDPRubricCriterion.query.filter_by(rubric_id=evaluation.rubric_id).all()
            )
        percent = _evaluation_percent(evaluation, rubric_max_cache[evaluation.rubric_id])
        version = BLCDPSubmissionVersion.query.get(evaluation.submission_version_id)
        submission = BLCDPSubmission.query.get(version.submission_id) if version else None
        assignment = BLCDPTaskAssignment.query.get(submission.assignment_id) if submission else None
        task = assignment.task if assignment else None
        title = task.title if task else 'Task'
        when = to_bd(version.submitted_at if version else evaluation.created_at)
        mastery = _evaluation_mastery(evaluation)
        if percent is not None:
            task_points.append({'date_bd': when, 'title': title, 'percent': percent})
        if task is not None and task.subcompetency is not None and mastery:
            latest_mastery[task.subcompetency.name] = mastery
        timeline.append({
            'date_bd': when,
            'event': f'Task: {title}',
            'result': ' · '.join(part for part in (
                f'{percent:.0f}%' if percent is not None else '',
                (mastery or '').replace('_', ' ').capitalize(),
            ) if part),
        })
    timeline.sort(key=lambda row: row['date_bd'] or bd_now())
    return {
        'student_name': name,
        'student_id': student_id,
        'rounds': rounds,
        'skill_compare': skill_compare,
        'task_points': task_points,
        'mastered': sorted(skill for skill, value in latest_mastery.items() if value == 'mastered'),
        'timeline': timeline,
        'generated_at_bd': bd_now(),
    }
