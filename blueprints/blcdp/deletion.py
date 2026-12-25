"""Deleting LCDP tests, plans and tasks.

Only the teacher who gave the item may delete it. Deletion is permanent and
removes the student's work that hangs off the item; routes record each one in
the audit log.
"""
from extensions import db

from . import cycle as lcdp_cycle
from .models import (
    BLCDPAssessment,
    BLCDPAssessmentAttempt,
    BLCDPAssessmentItem,
    BLCDPAssessmentResponse,
    BLCDPCompetencyEvidence,
    BLCDPCompetencyProfile,
    BLCDPDevelopmentPlan,
    BLCDPDiagnosticAssignment,
    BLCDPEvaluation,
    BLCDPEvaluationJob,
    BLCDPFairnessEvent,
    BLCDPLearningCycle,
    BLCDPPlanEntry,
    BLCDPSubmission,
    BLCDPSubmissionVersion,
    BLCDPTask,
    BLCDPTaskAssignment,
    BLCDPTaskPrerequisite,
    BLCDPTutorMessage,
)


# ---------------------------------------------------------------------------
# Who may delete
# ---------------------------------------------------------------------------

def can_delete_test(diagnostic_assignment, user_id):
    return diagnostic_assignment.assigned_by_user_id == user_id


def can_delete_plan(plan, user_id):
    """The teacher who drafted the plan, or who gave the test it came from."""
    if plan.created_by_user_id == user_id:
        return True
    if plan.source_attempt_id:
        assignment = BLCDPDiagnosticAssignment.query.filter_by(attempt_id=plan.source_attempt_id).first()
        return assignment is not None and assignment.assigned_by_user_id == user_id
    return False


def can_delete_task(task_assignment, user_id):
    return task_assignment.assigned_by_user_id == user_id


# ---------------------------------------------------------------------------
# What would be lost (shown in the confirmation)
# ---------------------------------------------------------------------------

def _submission_count(assignment_ids):
    if not assignment_ids:
        return 0
    return BLCDPSubmission.query.filter(BLCDPSubmission.assignment_id.in_(assignment_ids)).count()


def plan_assignment_ids(plan):
    entry_ids = [entry.id for entry in plan.entries]
    if not entry_ids:
        return []
    return [row.id for row in BLCDPTaskAssignment.query.filter(
        BLCDPTaskAssignment.plan_entry_id.in_(entry_ids),
    ).all()]


def plan_impact(plan):
    return {
        'tasks': len(plan.entries),
        'submissions': _submission_count(plan_assignment_ids(plan)),
    }


def test_impact(diagnostic_assignment):
    plans = _plans_for_attempt(diagnostic_assignment.attempt_id)
    return {
        'answered': diagnostic_assignment.attempt_id is not None,
        'plans': len(plans),
        'tasks': sum(len(plan.entries) for plan in plans),
        'submissions': sum(_submission_count(plan_assignment_ids(plan)) for plan in plans),
    }


def task_impact(task_assignment):
    return {'submissions': _submission_count([task_assignment.id])}


# ---------------------------------------------------------------------------
# Deleting
# ---------------------------------------------------------------------------

def _delete_task_assignments(assignment_ids):
    if not assignment_ids:
        return
    submission_ids = [row.id for row in BLCDPSubmission.query.filter(
        BLCDPSubmission.assignment_id.in_(assignment_ids),
    ).all()]
    version_ids = [row.id for row in BLCDPSubmissionVersion.query.filter(
        BLCDPSubmissionVersion.submission_id.in_(submission_ids or [-1]),
    ).all()]
    evaluation_ids = [row.id for row in BLCDPEvaluation.query.filter(
        BLCDPEvaluation.submission_version_id.in_(version_ids or [-1]),
    ).all()]
    BLCDPFairnessEvent.query.filter(
        BLCDPFairnessEvent.evaluation_id.in_(evaluation_ids or [-1]),
    ).delete(synchronize_session=False)
    BLCDPEvaluation.query.filter(
        BLCDPEvaluation.id.in_(evaluation_ids or [-1]),
    ).delete(synchronize_session=False)
    BLCDPEvaluationJob.query.filter(
        BLCDPEvaluationJob.submission_version_id.in_(version_ids or [-1]),
    ).delete(synchronize_session=False)
    BLCDPSubmissionVersion.query.filter(
        BLCDPSubmissionVersion.id.in_(version_ids or [-1]),
    ).delete(synchronize_session=False)
    BLCDPSubmission.query.filter(
        BLCDPSubmission.id.in_(submission_ids or [-1]),
    ).delete(synchronize_session=False)
    BLCDPTutorMessage.query.filter(
        BLCDPTutorMessage.assignment_id.in_(assignment_ids),
    ).delete(synchronize_session=False)
    BLCDPTaskAssignment.query.filter(
        BLCDPTaskAssignment.id.in_(assignment_ids),
    ).delete(synchronize_session=False)


def _delete_task_if_private_and_unused(task_id, student_user_id):
    """Delete a student-specific task once nothing refers to it. Shared library tasks stay."""
    task = BLCDPTask.query.get(task_id)
    if task is None or task.student_user_id != student_user_id:
        return
    still_used = (
        BLCDPPlanEntry.query.filter_by(task_id=task_id).count()
        or BLCDPTaskAssignment.query.filter_by(task_id=task_id).count()
    )
    if still_used:
        return
    BLCDPTaskPrerequisite.query.filter_by(task_id=task_id).delete(synchronize_session=False)
    db.session.delete(task)


def delete_plan(plan):
    student_user_id = plan.student_user_id
    task_ids = [entry.task_id for entry in plan.entries]
    _delete_task_assignments(plan_assignment_ids(plan))
    BLCDPLearningCycle.query.filter_by(plan_id=plan.id).update(
        {'plan_id': None}, synchronize_session=False,
    )
    source_attempt_id = plan.source_attempt_id
    db.session.delete(plan)  # entries go with the plan
    db.session.flush()
    for task_id in set(task_ids):
        _delete_task_if_private_and_unused(task_id, student_user_id)
    db.session.flush()
    if source_attempt_id:
        cycle = lcdp_cycle.cycle_for_attempt(source_attempt_id)
        if cycle is not None:
            # A closed round reopens so the teacher can draft a new plan.
            cycle.status = 'plan_drafting'
            cycle.completed_at = None
            cycle.closure_note = None
            lcdp_cycle.refresh_cycle(cycle)


def _plans_for_attempt(attempt_id):
    if attempt_id is None:
        return []
    return BLCDPDevelopmentPlan.query.filter_by(source_attempt_id=attempt_id).all()


def delete_test(diagnostic_assignment):
    """Delete a student's diagnostic, its answers, plans from it and its round."""
    attempt_id = diagnostic_assignment.attempt_id
    for plan in _plans_for_attempt(attempt_id):
        delete_plan(plan)
    db.session.flush()

    cycle = BLCDPLearningCycle.query.filter_by(diagnostic_assignment_id=diagnostic_assignment.id).first()
    if cycle is not None:
        BLCDPLearningCycle.query.filter_by(previous_cycle_id=cycle.id).update(
            {'previous_cycle_id': cycle.previous_cycle_id}, synchronize_session=False,
        )
        db.session.delete(cycle)

    if attempt_id is not None:
        BLCDPEvaluationJob.query.filter_by(attempt_id=attempt_id).delete(synchronize_session=False)
        BLCDPCompetencyEvidence.query.filter_by(attempt_id=attempt_id).delete(synchronize_session=False)
        BLCDPCompetencyProfile.query.filter_by(attempt_id=attempt_id).delete(synchronize_session=False)
        BLCDPAssessmentResponse.query.filter_by(attempt_id=attempt_id).delete(synchronize_session=False)
        diagnostic_assignment.attempt_id = None
        db.session.flush()
        BLCDPAssessmentAttempt.query.filter_by(id=attempt_id).delete(synchronize_session=False)

    assessment = BLCDPAssessment.query.get(diagnostic_assignment.assessment_id)
    db.session.delete(diagnostic_assignment)
    db.session.flush()
    # An AI test written for this one student goes too; shared tests stay.
    if assessment is not None and assessment.generated_for_user_id is not None:
        in_use = (
            BLCDPDiagnosticAssignment.query.filter_by(assessment_id=assessment.id).count()
            or BLCDPAssessmentAttempt.query.filter_by(assessment_id=assessment.id).count()
        )
        if not in_use:
            BLCDPAssessmentItem.query.filter_by(assessment_id=assessment.id).delete(synchronize_session=False)
            db.session.delete(assessment)


def _has_open_task(area):
    for entry in area:
        if entry.status != 'assigned':
            continue
        assignment = lcdp_cycle.entry_assignment(entry)
        if assignment is not None and assignment.status != 'completed':
            return True
    return False


def delete_task(task_assignment=None, entry=None, window_id=None, user_id=None):
    """Delete one task given to a student, by its assignment or (for a not-yet-open task) its plan entry.

    In an approved plan, the next task in the same area opens if none is open.
    """
    if task_assignment is not None and entry is None and task_assignment.plan_entry_id:
        entry = BLCDPPlanEntry.query.get(task_assignment.plan_entry_id)
    if entry is not None and task_assignment is None:
        task_assignment = lcdp_cycle.entry_assignment(entry)
    source = task_assignment or entry
    task_id = source.task_id
    task = BLCDPTask.query.get(task_id)
    subcompetency_id = task.subcompetency_id if task else None
    student_user_id = (
        task_assignment.student_user_id if task_assignment is not None else entry.plan.student_user_id
    )
    if task_assignment is not None:
        _delete_task_assignments([task_assignment.id])
        db.session.flush()
    plan = None
    if entry is not None:
        plan = entry.plan
        plan.entries.remove(entry)
        db.session.delete(entry)
        db.session.flush()
    _delete_task_if_private_and_unused(task_id, student_user_id)
    db.session.flush()
    if plan is None:
        return
    if not plan.entries:
        delete_plan(plan)
        return
    if plan.status == 'approved':
        area = lcdp_cycle.entries_by_competency(plan).get(subcompetency_id, [])
        if not _has_open_task(area):
            lcdp_cycle.unlock_next_entry(plan, subcompetency_id, window_id, user_id)
        db.session.flush()
    lcdp_cycle.refresh_cycle_for_plan(plan)
