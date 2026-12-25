"""LCDP learning cycle: state, adaptive plan sizing and mastery rules.

A cycle is one round for one student: diagnostic test, AI + teacher scoring,
AI-drafted and teacher-approved plan, then tasks until every planned
competency is mastered. Routes call ``refresh_cycle`` after each transition;
the stored status is always recomputed from the linked records.
"""
import json
from datetime import datetime, timedelta

from sqlalchemy import or_

from extensions import db

from .models import (
    BLCDPAssessment,
    BLCDPAssessmentAttempt,
    BLCDPAssessmentItem,
    BLCDPAssessmentResponse,
    BLCDPCompetencyProfile,
    BLCDPDevelopmentPlan,
    BLCDPDiagnosticAssignment,
    BLCDPEvaluation,
    BLCDPEvaluationJob,
    BLCDPLearningCycle,
    BLCDPSubmission,
    BLCDPSubmissionVersion,
    BLCDPTaskAssignment,
)

# ---------------------------------------------------------------------------
# Steps shown to students and teachers
# ---------------------------------------------------------------------------

STEPS = ('Test', 'Scored', 'Plan', 'Tasks', 'Done')

STATUS_STEP = {
    'test_preparing': 0,
    'test_ready': 0,
    'test_in_progress': 0,
    'scoring': 1,
    'score_review': 1,
    'plan_drafting': 2,
    'plan_review': 2,
    'tasks_in_progress': 3,
    'completed': 4,
}

STATUS_LABELS = {
    'test_preparing': 'Test being prepared',
    'test_ready': 'Test ready',
    'test_in_progress': 'Taking test',
    'scoring': 'AI scoring',
    'score_review': 'Score review',
    'plan_drafting': 'Plan to draft',
    'plan_review': 'Plan review',
    'tasks_in_progress': 'Tasks',
    'completed': 'Round complete',
}

# ---------------------------------------------------------------------------
# Adaptive plan sizing
# ---------------------------------------------------------------------------

MASTERY_THRESHOLD = 0.67
MAX_PLAN_TASKS = 12
MAX_FOLLOWUPS_PER_COMPETENCY = 3
# AI decisions apply on their own; these send a share of them to the teacher.
SAMPLE_RATE = 0.10
BORDERLINE_MARGIN = 0.08
HINT_LIMIT = 5
DRAFT_CHECK_LIMIT = 3
CHECK_PREFIX = 'check-'
DIFFICULTY_RANK = {'foundation': 0, 'developing': 1, 'advanced': 2}

# (severity, lowest ratio included, minimum tasks, maximum tasks, starting difficulty)
SEVERITY_BANDS = (
    ('severe', 0.0, 3, 4, 'foundation'),
    ('developing', 0.34, 2, 2, 'developing'),
    ('near', 0.55, 1, 1, 'developing'),
)
SEVERITY_ORDER = {'severe': 0, 'developing': 1, 'near': 2, 'not_measured': 3}


def severity_for_ratio(ratio):
    """Return (severity, min_tasks, max_tasks, start_difficulty), or None when demonstrated."""
    if ratio is None:
        return ('not_measured', 1, 1, 'foundation')
    if ratio >= MASTERY_THRESHOLD:
        return None
    chosen = SEVERITY_BANDS[0]
    for band in SEVERITY_BANDS:
        if ratio >= band[1]:
            chosen = band
    return (chosen[0], chosen[2], chosen[3], chosen[4])


def allocate_plan_budget(priorities, cap=MAX_PLAN_TASKS, core_codes=()):
    """Turn profile priorities into per-competency task ranges within ``cap`` tasks.

    Weaker competencies come first and keep their tasks; when the total is over
    the cap, the least severe competencies give up extra tasks first, then are
    dropped entirely. Among equally weak competencies, the level's core skills
    (``core_codes``) come first, so they are the last to be dropped.
    """
    allocation = []
    for item in priorities:
        if not isinstance(item, dict) or not isinstance(item.get('subcompetency_code'), str):
            continue
        ratio = item.get('completion_ratio')
        band = severity_for_ratio(ratio)
        if band is None:
            continue
        severity, minimum, maximum, start = band
        allocation.append({
            'subcompetency_code': item['subcompetency_code'],
            'subcompetency_name': item.get('subcompetency_name') or item['subcompetency_code'],
            'completion_ratio': ratio,
            'severity': severity,
            'min_tasks': minimum,
            'max_tasks': maximum,
            'start_difficulty': start,
        })
    allocation.sort(key=lambda row: (
        SEVERITY_ORDER[row['severity']],
        row['subcompetency_code'] not in core_codes,
        row['completion_ratio'] if row['completion_ratio'] is not None else 1.0,
    ))
    while sum(row['max_tasks'] for row in allocation) > cap:
        reducible = [row for row in allocation if row['max_tasks'] > row['min_tasks']]
        if reducible:
            reducible[-1]['max_tasks'] -= 1
        else:
            allocation.pop()
    return allocation


def _text(value, field, limit):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'AI returned an empty {field}.')
    return value.strip()[:limit]


def _guideline_fields(task):
    """Optional Answer Guideline fields of an AI task; unknown values are dropped."""
    from . import guideline

    bloom = task.get('bloom_level')
    structure = task.get('answer_structure')
    verb = task.get('action_verb')
    return {
        'bloom_level': bloom if bloom in guideline.BLOOM_ORDER else None,
        'answer_structure': structure if structure in guideline.STRUCTURES else None,
        'action_verb': verb.strip()[:40] if isinstance(verb, str) and verb.strip() else None,
    }


def validate_ai_plan(payload, allocation, resource_validator):
    """Validate an adaptive AI plan. Returns (overview, {code: [task, ...]})."""
    if not isinstance(payload, dict):
        raise ValueError('AI returned an invalid plan.')
    overview = _text(payload.get('overview'), 'plan overview', 3000)
    tasks = payload.get('tasks')
    if not isinstance(tasks, list) or not tasks:
        raise ValueError('AI returned no tasks.')
    if len(tasks) > MAX_PLAN_TASKS:
        raise ValueError(f'AI returned more than {MAX_PLAN_TASKS} tasks.')
    ranges = {row['subcompetency_code']: row for row in allocation}
    grouped = {code: [] for code in ranges}
    for task in tasks:
        if not isinstance(task, dict):
            raise ValueError('AI returned an invalid task.')
        code = task.get('subcompetency_code')
        if code not in grouped:
            raise ValueError('AI task targets a competency outside the plan.')
        difficulty = task.get('difficulty')
        if difficulty not in DIFFICULTY_RANK:
            raise ValueError('AI task has an unsupported difficulty.')
        minutes = task.get('estimated_minutes')
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 5 <= minutes <= 240:
            raise ValueError('AI task workload must be between 5 and 240 minutes.')
        grouped[code].append({
            'title': _text(task.get('title'), 'task title', 200),
            'instructions': _text(task.get('instructions'), 'task instructions', 10000),
            'learning_objective': _text(task.get('learning_objective'), 'task learning objective', 2000),
            'difficulty': difficulty,
            'estimated_minutes': minutes,
            'reason': _text(task.get('reason'), 'task rationale', 1000),
            'resources': resource_validator(task.get('resources', [])),
            **_guideline_fields(task),
        })
    for code, row in ranges.items():
        count = len(grouped[code])
        if not row['min_tasks'] <= count <= row['max_tasks']:
            raise ValueError(
                f'{code} needs {row["min_tasks"]}–{row["max_tasks"]} tasks; AI returned {count}.'
            )
        ranks = [DIFFICULTY_RANK[item['difficulty']] for item in grouped[code]]
        if ranks != sorted(ranks):
            raise ValueError(f'Tasks for {code} must move from easier to harder.')
    return overview, grouped


def mastery_from_scores(scores, maxima):
    """'mastered' when the rubric ratio reaches the threshold and no criterion is zero."""
    total_max = sum(maxima.get(code, 0) for code in scores)
    if not scores or not total_max:
        return 'more_practice'
    ratio = sum(float(value) for value in scores.values()) / total_max
    if ratio >= MASTERY_THRESHOLD and all(float(value) > 0 for value in scores.values()):
        return 'mastered'
    return 'more_practice'


def parse_rationale(plan):
    """Plans store either a list of task reasons (older) or {'overview', 'items'}."""
    try:
        data = json.loads(plan.rationale_json or '[]')
    except (TypeError, ValueError, json.JSONDecodeError):
        data = []
    if isinstance(data, dict):
        items = data.get('items') if isinstance(data.get('items'), list) else []
        return (data.get('overview') or ''), items
    return '', data if isinstance(data, list) else []


# ---------------------------------------------------------------------------
# Plan progression
# ---------------------------------------------------------------------------

def entry_assignment(entry):
    return BLCDPTaskAssignment.query.filter_by(plan_entry_id=entry.id).first()


def assign_entry(entry, plan, window_id, assigned_by_user_id, days=7):
    """Create (or reuse) the student's assignment for a plan entry."""
    entry.status = 'assigned'
    if entry.due_at is None:
        entry.due_at = datetime.utcnow() + timedelta(days=days)
    if entry.task.student_user_id == plan.student_user_id:
        entry.task.status = 'approved'
    assignment = entry_assignment(entry)
    if assignment is None:
        assignment = BLCDPTaskAssignment(
            window_id=window_id,
            plan_entry_id=entry.id,
            task_id=entry.task_id,
            student_user_id=plan.student_user_id,
            assigned_by_user_id=assigned_by_user_id,
            status='assigned',
            due_at=entry.due_at,
        )
        db.session.add(assignment)
    return assignment


def entries_by_competency(plan):
    grouped = {}
    for entry in sorted(plan.entries, key=lambda row: (row.sequence, row.id)):
        grouped.setdefault(entry.task.subcompetency_id, []).append(entry)
    return grouped


def open_first_entries(plan, window_id, assigned_by_user_id):
    """At approval: assign the first task of every competency, lock the rest."""
    for entries in entries_by_competency(plan).values():
        for index, entry in enumerate(entries):
            if index == 0:
                assign_entry(entry, plan, window_id, assigned_by_user_id)
            else:
                entry.status = 'locked'
                entry.due_at = None
                if entry.task.student_user_id == plan.student_user_id:
                    entry.task.status = 'approved'


def unlock_next_entry(plan, subcompetency_id, window_id, assigned_by_user_id):
    for entry in entries_by_competency(plan).get(subcompetency_id, []):
        if entry.status == 'locked':
            return assign_entry(entry, plan, window_id, assigned_by_user_id)
    return None


def skip_locked_entries(plan, subcompetency_id):
    for entry in entries_by_competency(plan).get(subcompetency_id, []):
        if entry.status == 'locked':
            entry.status = 'skipped'


def is_check_task(task):
    return (task.code or '').startswith(CHECK_PREFIX)


def flag_reason_for(confidence, ratio, rng=None):
    """Why a teacher should look at an AI task decision, or None."""
    import random

    if confidence == 'low':
        return 'low_confidence'
    if ratio is not None and abs(ratio - MASTERY_THRESHOLD) <= BORDERLINE_MARGIN:
        return 'borderline'
    if (rng or random.random)() < SAMPLE_RATE:
        return 'sample'
    return None


def score_ratio(scores, maxima):
    total = sum(maxima.get(code, 0) for code in scores)
    if not total:
        return None
    return sum(float(value) for value in scores.values()) / total


def followup_count(plan, subcompetency_id):
    return sum(
        1 for entry in entries_by_competency(plan).get(subcompetency_id, [])
        if (entry.task.code or '').startswith('followup-')
    )


def competency_progress(plan):
    """Per-competency progress rows for a plan, weakest-first by plan order."""
    rows = []
    for subcompetency_id, entries in entries_by_competency(plan).items():
        competency = entries[0].task.subcompetency
        done = 0
        open_count = 0
        locked = 0
        met = False
        passed_practice = False
        for entry in entries:
            if entry.status == 'skipped':
                continue
            assignment = entry_assignment(entry)
            completed = entry.status == 'completed' or (assignment is not None and assignment.status == 'completed')
            if completed:
                done += 1
                # 'mastered' closes the area (a passed mastery check, or a pre-v2 task);
                # 'passed_practice' still needs its mastery check.
                met = entry.mastery_status in ('mastered', None)
                passed_practice = entry.mastery_status == 'passed_practice'
            elif entry.status == 'locked':
                locked += 1
            elif entry.status in ('assigned', 'in_progress') or assignment is not None:
                open_count += 1
        total = sum(1 for entry in entries if entry.status != 'skipped')
        rows.append({
            'subcompetency_id': subcompetency_id,
            'code': competency.code if competency else '',
            'name': competency.name if competency else 'Competency',
            'total': total,
            'done': done,
            'met': met,
            'passed_practice': passed_practice and not met,
            'open': open_count,
            'locked': locked,
            'needs_teacher': not met and open_count == 0 and locked == 0,
        })
    return rows


# ---------------------------------------------------------------------------
# Cycle records
# ---------------------------------------------------------------------------

def _latest_cycle(student_user_id, window_id, exclude_id=None):
    query = BLCDPLearningCycle.query.filter(
        BLCDPLearningCycle.student_user_id == student_user_id,
        or_(BLCDPLearningCycle.window_id == window_id, BLCDPLearningCycle.window_id.is_(None)),
    )
    if exclude_id is not None:
        query = query.filter(BLCDPLearningCycle.id != exclude_id)
    return query.order_by(BLCDPLearningCycle.round_number.desc(), BLCDPLearningCycle.id.desc()).first()


def ensure_cycle_for_assignment(assignment):
    """Return the cycle for a diagnostic assignment, creating the next round if needed."""
    cycle = BLCDPLearningCycle.query.filter_by(diagnostic_assignment_id=assignment.id).first()
    if cycle is not None:
        return cycle
    previous = _latest_cycle(assignment.student_user_id, assignment.window_id)
    assessment = BLCDPAssessment.query.get(assignment.assessment_id)
    cycle = BLCDPLearningCycle(
        window_id=assignment.window_id,
        student_user_id=assignment.student_user_id,
        stage_id=assessment.stage_id if assessment else None,
        round_number=(previous.round_number + 1) if previous else 1,
        diagnostic_assignment_id=assignment.id,
        previous_cycle_id=previous.id if previous else None,
        started_at=assignment.assigned_at or datetime.utcnow(),
    )
    db.session.add(cycle)
    db.session.flush()
    return cycle


def ensure_cycles(window_id, student_user_ids=None):
    """Create cycles for diagnostic assignments made before cycles existed."""
    query = BLCDPDiagnosticAssignment.query.outerjoin(
        BLCDPLearningCycle,
        BLCDPLearningCycle.diagnostic_assignment_id == BLCDPDiagnosticAssignment.id,
    ).filter(
        BLCDPLearningCycle.id.is_(None),
        or_(BLCDPDiagnosticAssignment.window_id == window_id, BLCDPDiagnosticAssignment.window_id.is_(None)),
    )
    if student_user_ids is not None:
        if not student_user_ids:
            return
        query = query.filter(BLCDPDiagnosticAssignment.student_user_id.in_(student_user_ids))
    missing = query.order_by(BLCDPDiagnosticAssignment.assigned_at.asc(), BLCDPDiagnosticAssignment.id.asc()).all()
    for assignment in missing:
        ensure_cycle_for_assignment(assignment)
    if missing:
        db.session.commit()


def written_responses(attempt_id):
    return (
        BLCDPAssessmentResponse.query.join(
            BLCDPAssessmentItem, BLCDPAssessmentItem.id == BLCDPAssessmentResponse.item_id,
        ).filter(
            BLCDPAssessmentResponse.attempt_id == attempt_id,
            BLCDPAssessmentItem.item_type != 'multiple_choice',
        ).all()
    )


def latest_diagnostic_job(attempt_id):
    return BLCDPEvaluationJob.query.filter_by(
        job_type='diagnostic', attempt_id=attempt_id,
    ).order_by(BLCDPEvaluationJob.id.desc()).first()


def plan_for_attempt(attempt_id):
    return BLCDPDevelopmentPlan.query.filter_by(
        source_attempt_id=attempt_id,
    ).order_by(BLCDPDevelopmentPlan.id.desc()).first()


def _pending_task_reviews(plan):
    """Provisional AI evaluations and queued jobs for this plan's submissions."""
    assignment_ids = [
        assignment.id for assignment in (
            BLCDPTaskAssignment.query.filter(
                BLCDPTaskAssignment.plan_entry_id.in_([entry.id for entry in plan.entries] or [-1]),
            ).all()
        )
    ]
    if not assignment_ids:
        return [], []
    versions = BLCDPSubmissionVersion.query.join(
        BLCDPSubmission, BLCDPSubmission.id == BLCDPSubmissionVersion.submission_id,
    ).filter(BLCDPSubmission.assignment_id.in_(assignment_ids)).all()
    version_ids = [version.id for version in versions] or [-1]
    evaluations = BLCDPEvaluation.query.filter(
        BLCDPEvaluation.submission_version_id.in_(version_ids),
        or_(
            BLCDPEvaluation.status == 'provisional',
            (BLCDPEvaluation.flag_reason.isnot(None)) & (BLCDPEvaluation.reviewed_at.is_(None)),
        ),
    ).order_by(BLCDPEvaluation.id.asc()).all()
    jobs = BLCDPEvaluationJob.query.filter(
        BLCDPEvaluationJob.submission_version_id.in_(version_ids),
        BLCDPEvaluationJob.status.in_(('pending', 'running', 'failed', 'awaiting_confirm')),
    ).all()
    return evaluations, jobs


def _profile_priorities(profile):
    try:
        priorities = json.loads(profile.development_priorities_json or '[]')
    except (TypeError, ValueError, json.JSONDecodeError):
        return []
    return priorities if isinstance(priorities, list) else []


def refresh_cycle(cycle):
    """Recompute and store the cycle status. Returns the cycle."""
    if cycle.status == 'completed':
        return cycle
    assignment = cycle.diagnostic_assignment
    status = 'test_preparing'
    if assignment is None:
        cycle.status = status
        return cycle
    if assignment.status == 'assigned':
        status = 'test_ready'
    elif assignment.status == 'in_progress':
        status = 'test_in_progress'
    elif assignment.status == 'completed' and assignment.attempt_id:
        cycle.attempt_id = assignment.attempt_id
        attempt = BLCDPAssessmentAttempt.query.get(assignment.attempt_id)
        profile = BLCDPCompetencyProfile.query.filter_by(attempt_id=assignment.attempt_id).first()
        unscored = [
            response for response in written_responses(assignment.attempt_id)
            if response.score_status != 'scored'
        ]
        if attempt is None or attempt.status != 'submitted':
            status = 'test_in_progress'
        elif unscored or profile is None or profile.status != 'confirmed':
            job = latest_diagnostic_job(assignment.attempt_id)
            ai_busy = job is not None and job.status in ('pending', 'running')
            status = 'scoring' if ai_busy else 'score_review'
        else:
            plan = plan_for_attempt(assignment.attempt_id)
            if plan is not None:
                cycle.plan_id = plan.id
            if plan is None and not allocate_plan_budget(_profile_priorities(profile)):
                # Every measured competency is already at the expected level.
                status = 'completed'
                cycle.completed_at = cycle.completed_at or datetime.utcnow()
            elif plan is None or not plan.entries:
                status = 'plan_drafting'
            elif plan.status != 'approved':
                status = 'plan_review'
            else:
                progress = competency_progress(plan)
                if progress and all(row['met'] for row in progress):
                    status = 'completed'
                    cycle.completed_at = cycle.completed_at or datetime.utcnow()
                else:
                    status = 'tasks_in_progress'
    cycle.status = status
    return cycle


def cycle_summary(cycle):
    """What the hub pages show for one cycle: step, who acts next, and links."""
    refresh_cycle(cycle)
    summary = {
        'cycle': cycle,
        'status': cycle.status,
        'label': STATUS_LABELS.get(cycle.status, cycle.status),
        'step_index': STATUS_STEP.get(cycle.status, 0),
        'waiting_on': 'student',
        'progress': [],
        'pending_evaluations': [],
        'job_failed': False,
        'tasks_done': 0,
        'tasks_total': 0,
    }
    assignment = cycle.diagnostic_assignment
    status = cycle.status
    if status == 'test_preparing':
        summary['waiting_on'] = 'teacher' if assignment and assignment.status in (
            'pending_generation', 'generation_failed', 'review',
        ) else 'ai'
    elif status == 'scoring':
        summary['waiting_on'] = 'ai'
    elif status == 'score_review':
        job = latest_diagnostic_job(cycle.attempt_id) if cycle.attempt_id else None
        summary['job_failed'] = bool(job and job.status == 'failed')
        summary['waiting_on'] = 'teacher'
    elif status in ('plan_drafting', 'plan_review', 'completed'):
        summary['waiting_on'] = 'teacher'
    if cycle.plan is not None and cycle.plan.status == 'approved':
        progress = competency_progress(cycle.plan)
        summary['progress'] = progress
        summary['tasks_done'] = sum(row['done'] for row in progress)
        summary['tasks_total'] = sum(row['total'] for row in progress)
        if status == 'tasks_in_progress':
            evaluations, jobs = _pending_task_reviews(cycle.plan)
            summary['pending_evaluations'] = evaluations
            if evaluations or any(row['needs_teacher'] for row in progress):
                summary['waiting_on'] = 'teacher'
            elif any(job.status in ('pending', 'running') for job in jobs):
                summary['waiting_on'] = 'ai'
            elif any(job.status in ('failed', 'awaiting_confirm') for job in jobs):
                summary['waiting_on'] = 'teacher'
    return summary


def latest_cycles(window_id, student_user_ids=None):
    """Latest cycle per student, newest round first."""
    query = BLCDPLearningCycle.query.filter(
        or_(BLCDPLearningCycle.window_id == window_id, BLCDPLearningCycle.window_id.is_(None)),
    )
    if student_user_ids is not None:
        query = query.filter(BLCDPLearningCycle.student_user_id.in_(student_user_ids or [-1]))
    latest = {}
    for cycle in query.order_by(BLCDPLearningCycle.round_number.desc(), BLCDPLearningCycle.id.desc()).all():
        latest.setdefault(cycle.student_user_id, cycle)
    return list(latest.values())


def student_cycles(student_user_id, window_id):
    return BLCDPLearningCycle.query.filter(
        BLCDPLearningCycle.student_user_id == student_user_id,
        or_(BLCDPLearningCycle.window_id == window_id, BLCDPLearningCycle.window_id.is_(None)),
    ).order_by(BLCDPLearningCycle.round_number.desc(), BLCDPLearningCycle.id.desc()).all()


def cycle_for_attempt(attempt_id):
    return BLCDPLearningCycle.query.filter_by(attempt_id=attempt_id).first() or (
        BLCDPLearningCycle.query.join(
            BLCDPDiagnosticAssignment,
            BLCDPDiagnosticAssignment.id == BLCDPLearningCycle.diagnostic_assignment_id,
        ).filter(BLCDPDiagnosticAssignment.attempt_id == attempt_id).first()
    )


def cycle_for_plan(plan):
    if plan is None or plan.source_attempt_id is None:
        return None
    return cycle_for_attempt(plan.source_attempt_id)


def refresh_cycle_for_attempt(attempt_id):
    cycle = cycle_for_attempt(attempt_id) if attempt_id else None
    if cycle is not None:
        refresh_cycle(cycle)
    return cycle


def refresh_cycle_for_plan(plan):
    cycle = cycle_for_plan(plan)
    if cycle is not None:
        refresh_cycle(cycle)
    return cycle
