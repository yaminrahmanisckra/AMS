"""Applying a task outcome to the student's plan, by AI or by a teacher.

Outcome rules (LCDP v2):
- more practice: the next locked task in the area opens, or AI writes a
  follow-up practice (up to MAX_FOLLOWUPS_PER_COMPETENCY), else the teacher
  is asked to step in.
- mastered on a practice task: remaining locked tasks are skipped and AI
  writes a short mastery check in a different format.
- mastered on a mastery check: the area is mastered and closes.

``apply_task_outcome`` records what it opened so a teacher who corrects an
AI decision can undo it (``revert_task_outcome``) while the student has not
started on it yet.
"""
import json
from datetime import datetime, timedelta

from extensions import db

from . import cycle as lcdp_cycle
from . import guideline as lcdp_guideline
from .models import (
    BLCDPDevelopmentPlan,
    BLCDPEvaluation,
    BLCDPPlanEntry,
    BLCDPSubmission,
    BLCDPSubmissionVersion,
    BLCDPTask,
    BLCDPTaskAssignment,
)


def _context(evaluation):
    version = BLCDPSubmissionVersion.query.get(evaluation.submission_version_id)
    submission = BLCDPSubmission.query.get(version.submission_id) if version else None
    assignment = BLCDPTaskAssignment.query.get(submission.assignment_id) if submission else None
    entry = (
        BLCDPPlanEntry.query.get(assignment.plan_entry_id)
        if assignment is not None and assignment.plan_entry_id else None
    )
    return version, submission, assignment, entry


def generate_practice(assignment, version, feedback_text, window_id, assigned_by_user_id, kind='followup'):
    """AI writes one follow-up practice or one mastery check and assigns it. Returns the new entry or task."""
    from utils.ai.client import generate_outline_json_with_meta

    from .routes import _parse_ai_json_object, _validate_ai_tasks

    prefix = lcdp_cycle.CHECK_PREFIX if kind == 'check' else 'followup-'
    code = f'{prefix}{version.id}'
    existing = BLCDPTask.query.filter_by(code=code, student_user_id=assignment.student_user_id).first()
    if existing:
        return existing
    task = assignment.task
    competency = task.subcompetency
    if kind == 'check':
        brief = (
            'Create one short MASTERY CHECK for a learner who has just done well on this competency. '
            'Use a different format from the previous task (for example a short case scenario, a '
            'problem to analyse, or a counter-argument to answer) so it shows the skill transfers. '
            'It should take 15-30 minutes. Difficulty must not be lower than the previous task.'
        )
    else:
        brief = (
            'Create one short, specific follow-up practice for a learner who needs more practice '
            'on this competency. Target the weaknesses shown in the feedback.'
        )
    structure = task.answer_structure
    if structure in lcdp_guideline.STRUCTURES:
        brief += (
            ' The learner must again answer in the '
            f'{lcdp_guideline.STRUCTURES[structure]["name"]}, with a new fact pattern or proposition; '
            'say so in the instructions.\n' + lcdp_guideline.brief(structure=structure) + '\n'
        )
    prompt = (
        f'{brief} Use only the supplied work and feedback. Do not make claims about the learner '
        'beyond the evidence. Return JSON only: {"subcompetency_code":"...","title":"...",'
        '"learning_objective":"...","instructions":"...","difficulty":"foundation|developing|advanced",'
        '"estimated_minutes":30,"reason":"...","resources":[{"title":"...","search_query":"..."}]}. '
        'Suggest reading titles/search queries, never invent URLs.\n\n'
        f'Competency: {competency.code} — {competency.name}\n'
        f'Previous task: {task.title} ({task.difficulty})\nPrevious instructions: {task.instructions}\n'
        f'Student submission: {(version.text_content or "")[:12000]}\n'
        f'Feedback: {(feedback_text or "")[:5000]}'
    )
    result = generate_outline_json_with_meta(
        'You design formative legal competency practice like a caring, demanding teacher. JSON only.',
        prompt, max_tokens=1800, max_retries=1,
    )
    data = _parse_ai_json_object(result.get('text') or '')
    if isinstance(data, dict):
        data['subcompetency_code'] = competency.code
    validated = _validate_ai_tasks({'tasks': [data]}, [{'subcompetency_code': competency.code}])[competency.code]
    if kind == 'check' and lcdp_cycle.DIFFICULTY_RANK[validated['difficulty']] < lcdp_cycle.DIFFICULTY_RANK.get(task.difficulty, 0):
        validated['difficulty'] = task.difficulty
    new_task = BLCDPTask(
        window_id=window_id,
        framework_version_id=task.framework_version_id,
        subcompetency_id=task.subcompetency_id,
        student_user_id=assignment.student_user_id,
        code=code,
        title=('Mastery check: ' if kind == 'check' else '') + validated['title'],
        instructions=validated['instructions'],
        learning_objective=validated['learning_objective'],
        difficulty=validated['difficulty'],
        estimated_minutes=validated['estimated_minutes'],
        submission_type='text',
        completion_rule='Submit your response; AI gives feedback and your teacher may review it.',
        progression_rule=(
            'Passing this check closes the area.' if kind == 'check'
            else 'The next step depends on the feedback.'
        ),
        resources_json=json.dumps(validated['resources'], ensure_ascii=False),
        answer_structure=structure,
        bloom_level=task.bloom_level,
        version='ai-check-1' if kind == 'check' else 'ai-followup-1',
        status='approved',
        ai_provider=result.get('provider'),
        ai_model_name=result.get('model_name'),
    )
    db.session.add(new_task)
    db.session.flush()
    entry = BLCDPPlanEntry.query.get(assignment.plan_entry_id) if assignment.plan_entry_id else None
    plan = BLCDPDevelopmentPlan.query.get(entry.plan_id) if entry else None
    plan_entry_id = None
    new_entry = None
    due_at = datetime.utcnow() + timedelta(days=7)
    if plan:
        new_entry = BLCDPPlanEntry(
            plan_id=plan.id, task_id=new_task.id,
            sequence=max((item.sequence for item in plan.entries), default=0) + 1,
            status='assigned', due_at=due_at,
        )
        db.session.add(new_entry)
        db.session.flush()
        plan_entry_id = new_entry.id
    db.session.add(BLCDPTaskAssignment(
        window_id=window_id, plan_entry_id=plan_entry_id, task_id=new_task.id,
        student_user_id=assignment.student_user_id,
        assigned_by_user_id=assigned_by_user_id, status='assigned', due_at=due_at,
    ))
    db.session.flush()
    return new_entry or new_task


def _feedback_text(evaluation, teacher_feedback=''):
    parts = [evaluation.feedback_json or '']
    if teacher_feedback:
        parts.append(f'Teacher: {teacher_feedback}')
    return '\n'.join(parts)


def apply_task_outcome(evaluation, mastery, window_id, actor_user_id, teacher_feedback=''):
    """Close the task and move the plan forward. Returns a dict describing what happened."""
    version, submission, assignment, entry = _context(evaluation)
    outcome = {'opened_entry_ids': [], 'created_entry_ids': [], 'skipped_entry_ids': [], 'note': None}
    if submission is None or assignment is None:
        return outcome
    submission.status = 'approved'
    assignment.status = 'completed'
    assignment.completed_at = datetime.utcnow()
    if entry is None:
        return outcome
    plan = entry.plan
    task = assignment.task
    subcompetency_id = task.subcompetency_id
    assigned_by = assignment.assigned_by_user_id or actor_user_id
    entry.status = 'completed'
    if mastery == 'mastered' and lcdp_cycle.is_check_task(task):
        entry.mastery_status = 'mastered'
    elif mastery == 'mastered':
        entry.mastery_status = 'passed_practice'
        for row in lcdp_cycle.entries_by_competency(plan).get(subcompetency_id, []):
            if row.status == 'locked':
                row.status = 'skipped'
                outcome['skipped_entry_ids'].append(row.id)
        db.session.flush()
        try:
            created = generate_practice(assignment, version, _feedback_text(evaluation, teacher_feedback),
                                        window_id, assigned_by, kind='check')
            if isinstance(created, BLCDPPlanEntry):
                outcome['created_entry_ids'].append(created.id)
        except Exception as exc:  # noqa: BLE001 - AI failure must not lose the review
            outcome['note'] = f'AI could not write the mastery check: {str(exc)[:200]}'
    else:
        entry.mastery_status = 'more_practice'
        opened = lcdp_cycle.unlock_next_entry(plan, subcompetency_id, window_id, assigned_by)
        db.session.flush()
        if opened is not None:
            outcome['opened_entry_ids'].append(opened.plan_entry_id)
        elif lcdp_cycle.followup_count(plan, subcompetency_id) < lcdp_cycle.MAX_FOLLOWUPS_PER_COMPETENCY:
            try:
                created = generate_practice(assignment, version, _feedback_text(evaluation, teacher_feedback),
                                            window_id, assigned_by, kind='followup')
                if isinstance(created, BLCDPPlanEntry):
                    outcome['created_entry_ids'].append(created.id)
            except Exception as exc:  # noqa: BLE001
                outcome['note'] = f'AI could not write the next practice: {str(exc)[:200]}'
        else:
            outcome['note'] = 'This area has used all its follow-up practices; the teacher should step in.'
    db.session.flush()
    lcdp_cycle.refresh_cycle_for_plan(plan)
    return outcome


def _untouched(entry):
    assignment = lcdp_cycle.entry_assignment(entry)
    if assignment is None:
        return True
    return assignment.status == 'assigned' and BLCDPSubmission.query.filter_by(assignment_id=assignment.id).count() == 0


def revert_task_outcome(evaluation, outcome):
    """Undo what an AI outcome opened, where the student has not started it. Returns entries kept."""
    from . import deletion as lcdp_deletion

    kept = []
    for entry_id in outcome.get('created_entry_ids', []):
        entry = BLCDPPlanEntry.query.get(entry_id)
        if entry is None:
            continue
        if _untouched(entry):
            lcdp_deletion.delete_task(entry=entry, window_id=None, user_id=None)
        else:
            kept.append(entry_id)
    for entry_id in outcome.get('opened_entry_ids', []):
        entry = BLCDPPlanEntry.query.get(entry_id)
        if entry is None:
            continue
        if _untouched(entry):
            assignment = lcdp_cycle.entry_assignment(entry)
            if assignment is not None:
                db.session.delete(assignment)
            entry.status = 'locked'
            entry.due_at = None
        else:
            kept.append(entry_id)
    for entry_id in outcome.get('skipped_entry_ids', []):
        entry = BLCDPPlanEntry.query.get(entry_id)
        if entry is not None and entry.status == 'skipped':
            entry.status = 'locked'
    db.session.flush()
    return kept


def stored_outcome(evaluation):
    try:
        data = json.loads(evaluation.teacher_override_json or '{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        data = {}
    return data.get('ai_outcome') or {}


def auto_apply_evaluation(evaluation, window_id):
    """Apply the AI's own decision for a task evaluation, flagging some for the teacher."""
    from .models import BLCDPRubricCriterion

    try:
        criteria = json.loads(evaluation.score_json or '[]')
    except (TypeError, ValueError, json.JSONDecodeError):
        criteria = []
    maxima = {
        row.code: row.max_score
        for row in BLCDPRubricCriterion.query.filter_by(rubric_id=evaluation.rubric_id).all()
    }
    scores = {
        item['code']: item['score'] for item in criteria
        if isinstance(item, dict) and isinstance(item.get('score'), (int, float))
    }
    mastery = lcdp_cycle.mastery_from_scores(scores, maxima)
    ratio = lcdp_cycle.score_ratio(scores, maxima)
    evaluation.flag_reason = lcdp_cycle.flag_reason_for(evaluation.confidence, ratio)
    evaluation.auto_applied = True
    evaluation.status = 'ai_applied'
    outcome = apply_task_outcome(evaluation, mastery, window_id, actor_user_id=None)
    if outcome.get('note') and not evaluation.flag_reason:
        evaluation.flag_reason = 'needs_teacher'
    evaluation.teacher_override_json = json.dumps({'ai_outcome': {**outcome, 'mastery': mastery}}, ensure_ascii=False)
    return outcome


def pending_teacher_evaluations(query):
    """Filter an evaluation query to those waiting on a teacher."""
    from sqlalchemy import or_

    return query.filter(or_(
        BLCDPEvaluation.status == 'provisional',
        (BLCDPEvaluation.flag_reason.isnot(None)) & (BLCDPEvaluation.reviewed_at.is_(None)),
    ))
