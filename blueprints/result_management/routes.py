from flask import Blueprint, render_template, redirect, url_for, flash, request, send_file, Response, current_app, jsonify, abort
from utils.public_errors import api_error, flash_exception, report_exception
from werkzeug.exceptions import HTTPException
from flask_login import login_required, current_user
from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy import and_, or_, true
from utils.academic_rules import assessment_cfg, calculate_grade as tenant_calculate_grade, result_split
from utils.tenant import current_tenant
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak, Frame, PageTemplate
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_RIGHT, TA_LEFT
from reportlab.lib.units import inch
from io import BytesIO
from .models import db, RSession, RStudent, RSubject, RMark, RCourseRegistration
from role_utils import parse_roles, is_admin
try:
    from utils.semester_utils import filter_by_active_semester, get_active_semesters, get_active_semesters_for_user
except ImportError:
    filter_by_active_semester = None
    get_active_semesters = None
    get_active_semesters_for_user = None
from blueprints.class_management.models import Teacher, Session as ClassSession, ExamPaperEvaluation
from blueprints.course_management.models import StudentCourseRegistration, Course, ActiveSemesterConfig, CurriculumYearTerm
from blueprints.student_management.models import Student as StudentProfile
from blueprints.course_management.models import DutyAssignment
from utils.ownership import resolve_caller_teacher
from utils.window_utils import (
    filter_query_by_window_id,
    filter_by_active_window,
    filter_offered_courses,
    get_effective_window_id,
    get_for_window,
    get_or_404_for_window,
    query_for_window,
    stamp_window_id,
    ensure_record_in_window,
    window_rows_clause,
)
import json
from openpyxl import load_workbook
import io
from datetime import datetime
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, A4
import zipfile
# docx imports moved to lazy imports (only when needed) to prevent startup hang
# from docx import Document
# from docx.shared import Inches, Pt
# from docx.enum.text import WD_ALIGN_PARAGRAPH

result_management_bp = Blueprint('result_management', __name__, template_folder='templates/result_management')

def _append_registration_window_filter(filters, session=None, window_id=None):
    """Append StudentCourseRegistration window isolation to a filter list."""
    if window_id is None and session is not None:
        window_id = getattr(session, 'window_id', None)
    if window_id is None:
        window_id = get_effective_window_id(admin_override=False)
    if window_id is not None and hasattr(StudentCourseRegistration, 'window_id'):
        filters.append(window_rows_clause(StudentCourseRegistration, window_id))
    return filters

def _class_session_query_for_result(session, **filters):
    """ClassSession query locked to a result session's operational window."""
    q = ClassSession.query.filter_by(**filters) if filters else ClassSession.query
    window_id = getattr(session, 'window_id', None) if session is not None else None
    if window_id is None:
        window_id = get_effective_window_id(admin_override=False)
    return filter_query_by_window_id(q, ClassSession, window_id)

def _is_head_user():
    if not current_user.is_authenticated:
        return False
    roles = parse_roles(current_user.role)
    return 'head' in roles or 'dean' in roles

def _current_teacher():
    if not current_user.is_authenticated:
        return None
    return resolve_caller_teacher(current_user)

def _is_tabulator_user():
    teacher = _current_teacher()
    if not teacher:
        return False
    return query_for_window(DutyAssignment).filter_by(
        assigned_teacher_id=teacher.id,
        duty_type='tabulator',
        status='active'
    ).count() > 0

def _get_tabulator_assignments():
    """Get all tabulator assignments for the current user"""
    teacher = _current_teacher()
    if not teacher:
        return []
    return query_for_window(DutyAssignment).filter_by(
        assigned_teacher_id=teacher.id,
        duty_type='tabulator',
        status='active'
    ).all()

def _normalize_year_term(value):
    """Normalize common Year/Term formats for reliable matching."""
    if not value:
        return ''
    v = str(value).strip().lower()
    compact = v.replace('-', ' ').replace('_', ' ')
    compact = ' '.join(compact.split())

    # Handle mixed labels like "LLM First", "LLM Second", "First Year", etc.
    if 'first' in compact or compact in {'1', '1st'}:
        return 'first'
    if 'second' in compact or compact in {'2', '2nd'}:
        return 'second'
    if 'third' in compact or compact in {'3', '3rd'}:
        return 'third'
    if 'fourth' in compact or compact in {'4', '4th'}:
        return 'fourth'
    if 'fifth' in compact or compact in {'5', '5th'}:
        return 'fifth'
    if compact == 'llm':
        return 'llm'

    mapping = {
        '1': 'first', '1st': 'first', 'first': 'first',
        '2': 'second', '2nd': 'second', 'second': 'second',
        '3': 'third', '3rd': 'third', 'third': 'third',
        '4': 'fourth', '4th': 'fourth', 'fourth': 'fourth',
        '5': 'fifth', '5th': 'fifth', 'fifth': 'fifth',
        'llm': 'llm',
    }
    return mapping.get(v, v)

def _normalize_session_name(value):
    """Normalize academic session label for robust matching."""
    if not value:
        return ''
    return ' '.join(str(value).strip().lower().split())

def _normalize_year_label(value):
    """Normalize year label without collapsing LLM-specific years."""
    if not value:
        return ''
    return ' '.join(str(value).strip().lower().replace('-', ' ').replace('_', ' ').split())

def _normalize_term_label(value):
    """Normalize term label to first/second etc."""
    if not value:
        return ''
    v = ' '.join(str(value).strip().lower().replace('-', ' ').replace('_', ' ').split())
    if 'first' in v or v in {'1', '1st'}:
        return 'first'
    if 'second' in v or v in {'2', '2nd'}:
        return 'second'
    return v

def _canonical_year_label(value):
    """Canonical year label for cross-module matching (LLM <-> Fifth, etc.)."""
    y = _normalize_year_label(value)
    if not y:
        return ''
    if y == 'llm' or y.startswith('llm '):
        return 'llm'
    if y in {'fifth', '5th', '5'}:
        return 'llm'
    return _normalize_year_term(value) or y

def _years_match(year_a, year_b):
    if not year_a or not year_b:
        return True
    return _canonical_year_label(year_a) == _canonical_year_label(year_b)

def _terms_match(term_a, term_b):
    if not term_a or not term_b:
        return True
    return _normalize_term_label(term_a) == _normalize_term_label(term_b)

def _sessions_match(session_a, session_b):
    if not session_a or not session_b:
        return True
    return _normalize_session_name(session_a) == _normalize_session_name(session_b)

_RESULT_REGISTRATION_STATUSES = ('finalized', 'pending', 'archived')


def _semester_order(year, term):
    """Sortable (year, term), equal for labels such as LLM and Fifth. None if unknown."""
    years = ('first', 'second', 'third', 'fourth', 'llm')
    terms = ('first', 'second')
    year, term = _canonical_year_label(year), _normalize_term_label(term)
    if year not in years or term not in terms:
        return None
    return years.index(year), terms.index(term)


def _home_semesters(window_id):
    """Map registration id to the (academic session, year, term) whose result holds it.

    That is the student's running semester. A retake may instead be registered under the
    semester of the course itself; it then belongs to the later semester where the student
    has regular courses in the same academic session.
    """
    reg = StudentCourseRegistration
    rows = db.session.query(
        reg.id, reg.student_id, reg.academic_session, reg.year, reg.term,
        reg.source_year, reg.source_term, reg.remark,
    ).filter(
        window_rows_clause(reg, window_id),
        reg.status.in_((*_RESULT_REGISTRATION_STATUSES, 'draft')),
    ).all()
    regular = {}
    for row in rows:
        order = _semester_order(row.year, row.term)
        if order and not _is_retake_remark(row.remark):
            key = (row.student_id, _normalize_session_name(row.academic_session))
            regular.setdefault(key, {}).setdefault(order, (row.year, row.term))
    active = None
    homes = {}
    for row in rows:
        homes[row.id] = (row.academic_session, row.year, row.term)
        if not _is_retake_remark(row.remark):
            continue
        order = _semester_order(row.year, row.term)
        source = _semester_order(row.source_year or row.year, row.source_term or row.term)
        if not order or source != order:
            continue    # the running semester was given explicitly
        semesters = regular.get((row.student_id, _normalize_session_name(row.academic_session)), {})
        later = [key for key in semesters if key > order]
        if order in semesters or not later:
            continue
        if active is None:
            active = {
                (_normalize_session_name(name), _semester_order(year, term))
                for name, year, term in _active_semester_keys(window_id)
            }
        session_key = _normalize_session_name(row.academic_session)
        best = max(later, key=lambda key: ((session_key, key) in active, key[1] == order[1], key))
        homes[row.id] = (row.academic_session, *semesters[best])
    return homes


def _home_registration_ids(session, homes=None):
    """Ids of the registrations that belong to this result session, retakes included."""
    if homes is None:
        homes = _home_semesters(session.window_id or get_effective_window_id(admin_override=False))
    return {
        reg_id for reg_id, (name, year, term) in homes.items()
        if _sessions_match(name, session.name)
        and (not session.year or _years_match(year, session.year))
        and (not session.term or _terms_match(term, session.term))
    }


def _registered_student_profile_ids_for_result_session(session):
    """Student.id values with a course registration in this result session's window."""
    if not session:
        return set()
    filters = [
        StudentCourseRegistration.academic_session.isnot(None),
        StudentCourseRegistration.status.in_(_RESULT_REGISTRATION_STATUSES),
    ]
    _append_registration_window_filter(filters, session=session)
    profile_ids = set()
    home_ids = _home_registration_ids(session)
    for reg in StudentCourseRegistration.query.filter(*filters).all():
        if reg.student_id and reg.id in home_ids:
            profile_ids.add(reg.student_id)
    return profile_ids


def _ensure_rstudents_from_course_registrations(session):
    """Create missing RStudent rows for course-registered students.

    Returns ``(public_ids, added_count)``.
    """
    profile_ids = _registered_student_profile_ids_for_result_session(session)
    if not profile_ids:
        return set(), 0
    profiles = StudentProfile.query.filter(StudentProfile.id.in_(list(profile_ids))).all()
    public_ids = {profile.student_id for profile in profiles if profile.student_id}
    existing = {
        row.student_id
        for row in RStudent.query.filter_by(session_id=session.id).all()
    }
    to_add = []
    for profile in profiles:
        if not profile.student_id or profile.student_id in existing:
            continue
        to_add.append(RStudent(
            student_id=profile.student_id,
            name=profile.name,
            session_id=session.id,
            year=profile.batch or None,
        ))
        existing.add(profile.student_id)
    if to_add:
        db.session.bulk_save_objects(to_add)
        db.session.commit()
    return public_ids, len(to_add)


def _repair_prefixless_students(session):
    """Give PG students saved under a bare number their real ID and name.

    Earlier syncs saved 'LLM 242812' as '242812', sometimes with the name of the UG
    student who has that number. Marks stay on the same row.
    """
    if _canonical_year_label(session.year) != 'llm':
        return 0
    rstudents = RStudent.query.filter_by(session_id=session.id).all()
    taken = {rs.student_id for rs in rstudents}
    bare = [
        rs for rs in rstudents
        if _normalize_student_public_id(rs.student_id).isdigit()
    ]
    if not bare:
        return 0
    registered = {
        profile.student_id for profile in StudentProfile.query.filter(
            StudentProfile.id.in_(list(_registered_student_profile_ids_for_result_session(session)))
        ).all()
    }
    repaired = 0
    for rs in bare:
        if rs.student_id in registered:
            continue
        profile = _find_prefixed_student_profile(rs.student_id)
        if not profile or profile.student_id in taken:
            continue
        rs.student_id = profile.student_id
        rs.name = profile.name
        taken.add(profile.student_id)
        repaired += 1
    if repaired:
        db.session.commit()
    return repaired


def _prepare_result_students(session):
    """Bring the student rows of a result session in line with Course Registration."""
    if not session.year or not session.term:
        return
    try:
        _repair_prefixless_students(session)
        _ensure_rstudents_from_course_registrations(session)
        _carry_over_retake_marks(session)
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error(f'Could not prepare students for result session: {exc}', exc_info=True)


def _registered_rstudents_for_session(session):
    """RStudent rows that have a matching Course Management registration."""
    public_ids, added = _ensure_rstudents_from_course_registrations(session)
    if not public_ids:
        return [], added
    students = RStudent.query.filter_by(session_id=session.id).order_by(RStudent.student_id).all()
    return [student for student in students if student.student_id in public_ids], added


def _normalize_student_public_id(value):
    if value is None:
        return ''
    return ' '.join(str(value).strip().upper().split())

def _class_session_matches_result(class_session, session_name=None, year=None, term=None):
    if not class_session:
        return False
    if session_name and not _sessions_match(class_session.academic_session, session_name):
        return False
    if year and not _years_match(class_session.year, year):
        return False
    if term and not _terms_match(class_session.term, term):
        return False
    return True

def _find_class_sessions_for_result(course_code, session_name=None, year=None, term=None, window_id=None):
    """Find Class Management sessions for a result subject context."""
    from blueprints.class_management.models import Session as ClassSession
    from utils.window_utils import filter_query_by_window_id, get_effective_window_id

    if not course_code:
        return []

    if window_id is None:
        window_id = get_effective_window_id(admin_override=False)

    candidates_q = ClassSession.query.filter(
        ClassSession.course_code == course_code
    )
    candidates_q = filter_query_by_window_id(candidates_q, ClassSession, window_id)
    candidates = candidates_q.order_by(ClassSession.created_at.desc()).all()

    if not session_name and not year and not term:
        return candidates

    strict_matches = [
        cs for cs in candidates
        if _class_session_matches_result(cs, session_name, year, term)
    ]
    if strict_matches:
        return strict_matches

    if session_name and term:
        relaxed_matches = [
            cs for cs in candidates
            if _sessions_match(cs.academic_session, session_name)
            and _terms_match(cs.term, term)
        ]
        if relaxed_matches:
            return relaxed_matches

    return candidates

def _find_class_student_for_result(student_public_id, course_code, session_name=None, year=None, term=None, window_id=None):
    """Find a ClassStudent row and its session using robust ID/year matching."""
    from blueprints.class_management.models import Session as ClassSession, ClassStudent
    from utils.window_utils import filter_query_by_window_id, get_effective_window_id

    target_id = _normalize_student_public_id(student_public_id)
    if not target_id or not course_code:
        return None, None

    if window_id is None:
        window_id = get_effective_window_id(admin_override=False)

    for class_session in _find_class_sessions_for_result(
        course_code, session_name, year, term, window_id=window_id
    ):
        for class_student in ClassStudent.query.filter_by(session_id=class_session.id).all():
            if _normalize_student_public_id(class_student.student_id) == target_id:
                return class_student, class_session

    fallback_q = ClassStudent.query.join(
        ClassSession, ClassStudent.session_id == ClassSession.id
    ).filter(
        ClassSession.course_code == course_code,
    )
    fallback_q = filter_query_by_window_id(fallback_q, ClassSession, window_id)
    fallback_rows = fallback_q.order_by(ClassSession.created_at.desc(), ClassStudent.id.desc()).all()

    for class_student in fallback_rows:
        if _normalize_student_public_id(class_student.student_id) == target_id:
            return class_student, ClassSession.query.get(class_student.session_id)

    return None, None

def _get_attendance_marks_for_student(class_session, student_public_id):
    """Return attendance marks from Class Management summary for one student."""
    if not class_session:
        return None
    try:
        from blueprints.class_management.routes import _build_attendance_summary

        summary = _build_attendance_summary(class_session)
        target_id = _normalize_student_public_id(student_public_id)
        for key, data in (summary.get('per_student') or {}).items():
            if _normalize_student_public_id(key) != target_id:
                continue
            if not isinstance(data, dict) or 'marks' not in data:
                return None
            marks = data.get('marks')
            return _round_result_mark(marks)
    except Exception as exc:
        current_app.logger.debug(
            f'Could not read attendance summary for {student_public_id}: {exc}'
        )
    return None

def _round_result_mark(value):
    """Round a mark to the nearest whole number; exactly .5 always rounds up (12.5 -> 13)."""
    if value is None:
        return None
    try:
        return float(Decimal(str(float(value))).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    except (TypeError, ValueError, ArithmeticError):
        return None

@result_management_bp.app_template_filter('result_mark')
def _format_result_mark_for_display(value):
    """Format a mark value as a whole number for UI/PDF display."""
    rounded = _round_result_mark(value)
    if rounded is None:
        return ''
    return str(int(rounded))

def _round_theory_component_marks(mark):
    """Round Theory mark components (Attendance, CA, Part A, Part B) to whole numbers."""
    if not mark:
        return
    for field in ('attendance', 'continuous_assessment', 'part_a', 'part_b'):
        val = getattr(mark, field, None)
        if val is not None:
            setattr(mark, field, _round_result_mark(val))

def _get_continuous_assessment_from_class_student(class_student):
    """Extract continuous assessment from a ClassStudent row, scaled to PG CA if needed."""
    if not class_student:
        return None
    cfg = assessment_cfg()
    pg_out = float(cfg['pg_out_of'])
    ug_out = float(cfg['ug_out_of'])
    if class_student.assessment_total_40 is not None:
        return _round_result_mark(class_student.assessment_total_40)
    if class_student.assessment_total is not None:
        assessment_total = float(class_student.assessment_total)
        if assessment_total <= pg_out:
            return _round_result_mark(assessment_total)
        return _round_result_mark(min(pg_out, (assessment_total / ug_out) * pg_out))
    return None

def _get_combined_sessional_marks(class_session, student_public_id):
    """Sessional Report/Viva for one student, combined across split partner sessions.

    Matches what the Class Management Assessment page shows. Returns None when
    the student is not in any related session.
    """
    if not class_session:
        return None
    from flask import g
    cache = getattr(g, '_rm_sessional_cache', None)
    if cache is None:
        cache = {}
        g._rm_sessional_cache = cache
    value_map = cache.get(class_session.id)
    if value_map is None:
        value_map = {}
        try:
            from blueprints.class_management.routes import _build_combined_sessional_values
            raw_map, _absent = _build_combined_sessional_values(class_session)
            value_map = {
                _normalize_student_public_id(key): values
                for key, values in (raw_map or {}).items()
            }
        except Exception as exc:
            current_app.logger.debug(
                f'Could not combine sessional marks for session {class_session.id}: {exc}'
            )
        cache[class_session.id] = value_map
    return value_map.get(_normalize_student_public_id(student_public_id))

def _populate_class_management_marks(mark, student, selected_subject, result_session, refresh=False):
    """
    Populate attendance and continuous assessment from Class Management.
    Returns True when mark fields were updated.
    """
    if not mark or not student or not selected_subject:
        return False

    theory_types = ('Theory', 'Theory (UG)', 'Theory (PG)')
    updated = False
    result_window_id = getattr(result_session, 'window_id', None)
    class_student, class_session = _find_class_student_for_result(
        student.student_id,
        selected_subject.code,
        session_name=result_session.name,
        year=result_session.year,
        term=result_session.term,
        window_id=result_window_id,
    )

    if not class_session and class_student:
        class_session = class_student.session

    if not class_session:
        matching_sessions = _find_class_sessions_for_result(
            selected_subject.code,
            session_name=result_session.name,
            year=result_session.year,
            term=result_session.term,
            window_id=result_window_id,
        )
        class_session = matching_sessions[0] if matching_sessions else None

    if not mark.attendance_manual and (refresh or mark.attendance is None):
        attendance_marks = _get_attendance_marks_for_student(class_session, student.student_id)
        if attendance_marks is not None:
            mark.attendance = attendance_marks
            updated = True

    if selected_subject.subject_type in theory_types and (refresh or mark.continuous_assessment is None):
        ca_marks = _get_continuous_assessment_from_class_student(class_student)
        if ca_marks is not None:
            mark.continuous_assessment = ca_marks
            updated = True

    # Sessional courses keep Report and Viva marks in the Class Management assessment.
    if selected_subject.subject_type == 'Sessional':
        sessional_updated = False
        combined = _get_combined_sessional_marks(class_session, student.student_id)
        if combined is None and class_student:
            combined = {
                'sessional_report': class_student.sessional_report,
                'sessional_viva': class_student.sessional_viva,
            }
        for field in ('sessional_report', 'sessional_viva'):
            if combined is None:
                break
            source = combined.get(field)
            if source is None:
                # A refresh clears a mark the Assessment no longer has.
                if refresh and getattr(mark, field, None) is not None:
                    setattr(mark, field, None)
                    sessional_updated = True
                continue
            if not (refresh or getattr(mark, field, None) is None):
                continue
            value = float(source)
            if getattr(mark, field, None) != value:
                setattr(mark, field, value)
                sessional_updated = True
        if sessional_updated:
            mark.total_marks = _calculate_total_marks_for_subject(mark, selected_subject)
            mark.grade_point, mark.grade_letter = calculate_grade(
                mark.total_marks, is_retake=bool(getattr(mark, 'is_retake', False))
            )
            updated = True

    if updated and selected_subject.subject_type in theory_types:
        _round_theory_component_marks(mark)

    return updated

def _year_registration_variants(year):
    if not year:
        return []
    variants = {str(year).strip()}
    canonical = _canonical_year_label(year)
    if canonical == 'llm':
        variants.update({'LLM', 'llm', 'Fifth', 'fifth', '5', '5th', 'Fifth Year', '5th Year'})
    elif canonical == 'first':
        variants.update({'First', 'first', '1', '1st', 'First Year'})
    elif canonical == 'second':
        variants.update({'Second', 'second', '2', '2nd', 'Second Year'})
    elif canonical == 'third':
        variants.update({'Third', 'third', '3', '3rd', 'Third Year'})
    elif canonical == 'fourth':
        variants.update({'Fourth', 'fourth', '4', '4th', 'Fourth Year'})
    return list(variants)

def _term_registration_variants(term):
    if not term:
        return []
    variants = {str(term).strip()}
    canonical = _normalize_term_label(term)
    if canonical == 'first':
        variants.update({'First', 'first', '1', '1st', 'First Term', 'First Semester'})
    elif canonical == 'second':
        variants.update({'Second', 'second', '2', '2nd', 'Second Term', 'Second Semester'})
    return list(variants)

def _require_result_session_access(session):
    """Abort 403 unless the caller may manage this result session."""
    if not _can_access_session(session):
        abort(403)
    return session

def _get_rsession_or_404(session_id):
    """Load a result session in the active window that the caller may access."""
    session = get_or_404_for_window(RSession, session_id)
    return _require_result_session_access(session)

def _find_exam_entry_for_result_subject(result_session, subject):
    """
    Find Exam Paper Evaluation for a result subject within the same window.

    Prefer course_code + academic_session/year/term matching the result session,
    then course_code alone, then course_name (still window-scoped).
    """
    if not subject:
        return None

    base = query_for_window(ExamPaperEvaluation).filter_by(archived=False)
    session_name = (getattr(result_session, 'name', None) or '').strip() or None
    session_year = (getattr(result_session, 'year', None) or '').strip() or None
    session_term = (getattr(result_session, 'term', None) or '').strip() or None
    course_code = (getattr(subject, 'code', None) or '').strip()
    course_name = (getattr(subject, 'name', None) or '').strip()

    if course_code:
        scoped = base.filter_by(course_code=course_code)
        if session_name:
            scoped = scoped.filter(ExamPaperEvaluation.academic_session == session_name)
        if session_year:
            scoped = scoped.filter(ExamPaperEvaluation.year == session_year)
        if session_term:
            scoped = scoped.filter(ExamPaperEvaluation.term == session_term)
        entry = scoped.order_by(ExamPaperEvaluation.id.desc()).first()
        if entry:
            return entry
        entry = base.filter_by(course_code=course_code).order_by(ExamPaperEvaluation.id.desc()).first()
        if entry:
            return entry

    if course_name:
        return base.filter(
            ExamPaperEvaluation.course_name.ilike(f'%{course_name}%')
        ).order_by(ExamPaperEvaluation.id.desc()).first()
    return None

def _exam_entry_part_field(exam_entry):
    """Return 'part_a' or 'part_b' for a single-part exam entry, otherwise None."""
    section = str(getattr(exam_entry, 'section', None) or '').lower().strip()
    if 'part a' in section or section == 'a' or section.startswith('a '):
        return 'part_a'
    if 'part b' in section or section == 'b' or section.startswith('b '):
        return 'part_b'
    return None

def _exam_student_key(value):
    """Student ID for matching exam sheets, where the PG prefix is often left out.

    'LLM 240501', 'LLM-240501' and '240501' all give '240501'.
    """
    key = ''.join(_normalize_student_public_id(value).split())
    labels = {'LLM', *(str(label).strip().upper() for label in current_tenant().pg_year_labels)}
    for label in labels:
        rest = key[len(label):].lstrip('-_/.') if label and key.startswith(label) else ''
        if rest[:1].isdigit():
            return rest
    return key

def _find_prefixed_student_profile(student_id):
    """Find the one profile that has this number with a PG prefix, e.g. 'LLM 240501'."""
    key = _exam_student_key(student_id)
    if not key:
        return None
    matches = [
        profile for profile in StudentProfile.query.filter(StudentProfile.student_id.like(f'%{key}')).all()
        if _exam_student_key(profile.student_id) == key
        and _normalize_student_public_id(profile.student_id) != key
    ]
    return matches[0] if len(matches) == 1 else None

def _find_student_profile_for_exam_id(student_id, exam_entry):
    """Find the student profile for an ID typed on an exam sheet.

    UG sheets need the exact ID. PG sheets may omit the prefix, so there a prefixed
    ID wins over a UG student who has the same number.
    """
    exact = StudentProfile.query.filter_by(student_id=student_id).first()
    is_pg = (
        (exam_entry.program_level or '').strip().lower() == 'pg'
        or _canonical_year_label(exam_entry.year) == 'llm'
    )
    if not is_pg:
        return exact
    return _find_prefixed_student_profile(student_id) or exact

def _prefixless_duplicate_ids(session):
    """RStudent.id values that only repeat a prefixed PG student under a bare number.

    Earlier syncs saved exam sheet IDs typed without the prefix as separate students
    ('262801' beside 'LLM 262801'). Students registered in this session are never included.
    """
    rstudents = RStudent.query.filter_by(session_id=session.id).all()
    prefixed_keys = {
        _exam_student_key(rs.student_id) for rs in rstudents
        if _exam_student_key(rs.student_id) != ''.join(_normalize_student_public_id(rs.student_id).split())
    }
    suspects = [rs for rs in rstudents if _normalize_student_public_id(rs.student_id) in prefixed_keys]
    if not suspects:
        return []
    registered = {
        profile.student_id for profile in StudentProfile.query.filter(
            StudentProfile.id.in_(list(_registered_student_profile_ids_for_result_session(session)))
        ).all()
    }
    return [rs.id for rs in suspects if rs.student_id not in registered]

def _visiting_rstudent_ids(session):
    """RStudent.id values of students whose running semester is another one.

    They were added because they retake a course of this semester. Their result belongs
    to the semester they are running in, so they are left out here. Students without any
    registration in this academic session are never included.
    """
    if not session.year or not session.term:
        return []
    rstudents = RStudent.query.filter_by(session_id=session.id).all()
    if not rstudents:
        return []
    profile_ids = {
        profile.student_id: profile.id for profile in StudentProfile.query.filter(
            StudentProfile.student_id.in_([rs.student_id for rs in rstudents])
        ).all()
    }
    if _canonical_year_label(session.year) == 'llm':
        for rs in rstudents:
            if _normalize_student_public_id(rs.student_id).isdigit():
                profile = _find_prefixed_student_profile(rs.student_id)
                if profile:
                    profile_ids[rs.student_id] = profile.id
    if not profile_ids:
        return []
    filters = [
        StudentCourseRegistration.student_id.in_(list(profile_ids.values())),
        StudentCourseRegistration.status.in_(_RESULT_REGISTRATION_STATUSES),
    ]
    _append_registration_window_filter(filters, session=session)
    here, elsewhere = set(), set()
    home_ids = _home_registration_ids(session)
    for reg in StudentCourseRegistration.query.filter(*filters).all():
        if not _sessions_match(reg.academic_session, session.name):
            continue
        if reg.id in home_ids:
            here.add(reg.student_id)
        else:
            elsewhere.add(reg.student_id)
    return [rs.id for rs in rstudents if profile_ids.get(rs.student_id) in elsewhere - here]

def _hidden_rstudent_ids(session):
    """RStudent.id values that must not appear in the results of this session."""
    return list({*_prefixless_duplicate_ids(session), *_visiting_rstudent_ids(session)})

def _course_code_key(code):
    return ''.join(str(code or '').upper().split())

def _is_away_registration(reg):
    """True when the registered course comes from another semester than the running one."""
    return _is_retake_remark(reg.remark) or not (
        _years_match(reg.source_year or reg.year, reg.year)
        and _terms_match(reg.source_term or reg.term, reg.term)
    )

_RESULT_MARK_FIELDS = (
    'attendance', 'continuous_assessment', 'part_a', 'part_b', 'sessional_report', 'sessional_viva',
    'supervisor_assessment', 'proposal_presentation', 'project_report', 'defense',
    'thesis_evaluation', 'presentation', 'viva',
)

def _carry_over_retake_marks(session):
    """Copy retake marks once saved under the course's own semester into this result.

    Only an empty mark is filled, and the old row is kept.
    """
    filters = [StudentCourseRegistration.status.in_(_RESULT_REGISTRATION_STATUSES)]
    _append_registration_window_filter(filters, session=session)
    regs = [
        reg for reg in StudentCourseRegistration.query.filter(
            *filters, _home_registration_clause(session)
        ).all()
        if _is_away_registration(reg)
    ]
    if not regs:
        return 0
    subjects = {_course_code_key(sub.code): sub for sub in RSubject.query.filter_by(session_id=session.id).all()}
    rstudents = {rs.student_id: rs for rs in RStudent.query.filter_by(session_id=session.id).all()}
    window_id = session.window_id or get_effective_window_id(admin_override=False)
    others = [
        rs for rs in RSession.query.filter(window_rows_clause(RSession, window_id), RSession.id != session.id).all()
        if _sessions_match(rs.name, session.name)
        and (_canonical_year_label(rs.year) == 'llm') == (_canonical_year_label(session.year) == 'llm')
    ]
    visiting = {rs_id for other in others for rs_id in _visiting_rstudent_ids(other)}
    if not visiting:
        return 0
    old_marks = {}
    for mark, public_id, code in db.session.query(RMark, RStudent.student_id, RSubject.code).join(
        RStudent, RStudent.id == RMark.student_id
    ).join(RSubject, RSubject.id == RMark.subject_id).filter(RStudent.id.in_(visiting)).order_by(RMark.id).all():
        if any(getattr(mark, field) is not None for field in _RESULT_MARK_FIELDS):
            old_marks[(_exam_student_key(public_id), _course_code_key(code))] = mark

    copied = 0
    for reg in regs:
        rstudent = rstudents.get(reg.student.student_id) if reg.student else None
        subject = subjects.get(_course_code_key(reg.course_code))
        if not rstudent or not subject:
            continue
        old = old_marks.get((_exam_student_key(rstudent.student_id), _course_code_key(subject.code)))
        if not old:
            continue
        mark = RMark.query.filter_by(student_id=rstudent.id, subject_id=subject.id).first()
        if mark and any(getattr(mark, field) is not None for field in _RESULT_MARK_FIELDS):
            continue
        if not mark:
            mark = RMark(student_id=rstudent.id, subject_id=subject.id)
            db.session.add(mark)
        for field in (*_RESULT_MARK_FIELDS, 'total_marks', 'grade_point', 'grade_letter',
                      'is_retake', 'attendance_manual'):
            setattr(mark, field, getattr(old, field))
        copied += 1
    if copied:
        db.session.commit()
    return copied

def _registration_for_exam_row(profile, exam_entry):
    """The registration under which a student sat this exam, or None.

    A retake student may sit with the class of the relevant (new) course code.
    """
    if not profile:
        return None
    code = _course_code_key(exam_entry.course_code)
    filters = [
        StudentCourseRegistration.student_id == profile.id,
        StudentCourseRegistration.status.in_(_RESULT_REGISTRATION_STATUSES),
    ]
    _append_registration_window_filter(filters, window_id=exam_entry.window_id)
    regs = [
        reg for reg in StudentCourseRegistration.query.filter(*filters).all()
        if _sessions_match(reg.academic_session, exam_entry.academic_session)
        and (
            _course_code_key(reg.course_code) == code
            or (_is_retake_remark(reg.remark) and _course_code_key(reg.relevant_course_code) == code)
        )
    ]
    return max(regs, default=None, key=lambda reg: (
        _course_code_key(reg.course_code) == code,
        _years_match(reg.year, exam_entry.year) and _terms_match(reg.term, exam_entry.term),
        reg.id,
    ))

def _exam_row_target(profile, exam_entry):
    """(session name, year, term, course code) of the result that gets this student's marks."""
    reg = _registration_for_exam_row(profile, exam_entry)
    if reg:
        window_id = exam_entry.window_id or get_effective_window_id(admin_override=False)
        home = _home_semesters(window_id).get(reg.id, (reg.academic_session, reg.year, reg.term))
        return (*home, reg.course_code.strip())
    return exam_entry.academic_session, exam_entry.year, exam_entry.term, exam_entry.course_code

def _find_rsession_for_exam_entry(exam_entry):
    """Find the result session of an exam entry; year labels such as LLM and Fifth are equal."""
    window_id = exam_entry.window_id or get_effective_window_id(admin_override=False)
    return _find_rsession(window_id, exam_entry.academic_session, exam_entry.year, exam_entry.term)

def _scrutiny_row_total(row):
    """Return the rounded total shown on the scrutiny sheet, or None if no mark was entered."""
    entered = []
    for question_marks in (row.get('marks') or {}).values():
        values = question_marks.values() if isinstance(question_marks, dict) else [question_marks]
        entered.extend(v for v in values if v is not None and str(v).strip())
    if not entered:
        return None
    total = _round_result_mark(row.get('total'))
    if total is not None:
        return total
    # Older rows may have no saved total.
    try:
        return _round_result_mark(sum(float(v) for v in entered))
    except (TypeError, ValueError):
        return None

def _scrutinized_part_totals(result_session, subject):
    """Map each part to {student ID: rounded total} from exam entries whose scrutiny is complete."""
    totals = {'part_a': {}, 'part_b': {}}
    # Retake students sit in a sheet of another semester, or of the relevant course code.
    filters = [
        StudentCourseRegistration.course_code == subject.code,
        StudentCourseRegistration.status.in_(_RESULT_REGISTRATION_STATUSES),
    ]
    _append_registration_window_filter(filters, session=result_session)
    home_ids = _home_registration_ids(result_session)
    away_codes = {
        _exam_student_key(reg.student.student_id): {
            subject.code,
            (reg.relevant_course_code or '').strip() if _is_retake_remark(reg.remark) else subject.code,
        }
        for reg in StudentCourseRegistration.query.filter(*filters).all()
        if reg.student and _is_away_registration(reg)
        and reg.id in home_ids
    }
    codes = {subject.code}.union(*away_codes.values()) - {''}
    is_pg = _canonical_year_label(result_session.year) == 'llm'
    entries = query_for_window(ExamPaperEvaluation).filter(
        ExamPaperEvaluation.course_code.in_(codes),
        ExamPaperEvaluation.is_external_subject.is_(False),
        ExamPaperEvaluation.scrutinizer_invites.any(status='accepted', is_complete=True),
    ).order_by(ExamPaperEvaluation.archived.asc(), ExamPaperEvaluation.id.desc()).all()

    def is_own_sheet(entry):
        return (
            entry.course_code == subject.code
            and _years_match(entry.year, result_session.year)
            and _terms_match(entry.term, result_session.term)
        )

    # The course's own sheet of this semester comes first, then its other sheets.
    entries.sort(key=lambda entry: (not is_own_sheet(entry), entry.course_code != subject.code))
    for entry in entries:
        if not _sessions_match(entry.academic_session, result_session.name):
            continue
        own_sheet = is_own_sheet(entry)
        if not own_sheet and (_canonical_year_label(entry.year) == 'llm') != is_pg:
            continue
        field = _exam_entry_part_field(entry)
        if not field or not entry.marks_data:
            continue
        try:
            rows = json.loads(entry.marks_data).get('rows', [])
        except (json.JSONDecodeError, AttributeError):
            current_app.logger.error(f'Could not read marks data for exam entry {entry.id}')
            continue
        for row in rows:
            student_key = _exam_student_key(row.get('student_id'))
            if not own_sheet and entry.course_code not in away_codes.get(student_key, ()):
                continue
            total = _scrutiny_row_total(row)
            if student_key and total is not None:
                totals[field].setdefault(student_key, total)
    return totals

def _apply_scrutinized_part_totals(mark, student, part_totals):
    """Copy the scrutiny totals to Part A and Part B exactly as shown there."""
    student_key = _exam_student_key(student.student_id)
    for field, by_student in part_totals.items():
        if student_key in by_student:
            setattr(mark, field, by_student[student_key])

def _get_rstudent_or_404(student_id, session_id=None):
    """Load a result student only if the caller may access its parent session."""
    student = RStudent.query.get_or_404(student_id)
    _get_rsession_or_404(student.session_id)
    if session_id is not None and int(student.session_id) != int(session_id):
        abort(404)
    return student

def _get_rsubject_or_404(subject_id, session_id=None):
    """Load a result subject only if the caller may access its parent session."""
    subject = RSubject.query.get_or_404(subject_id)
    _get_rsession_or_404(subject.session_id)
    if session_id is not None and int(subject.session_id) != int(session_id):
        abort(404)
    return subject

def _home_registration_clause(session):
    """Limit a query to the registrations that belong to this result session."""
    return StudentCourseRegistration.id.in_(_home_registration_ids(session))

def _build_original_course_registration_filters(student_profile_ids, subject_code, session_name=None, year=None, term=None, statuses=None, window_id=None, result_session=None):
    """Build strict filters anchored to original course_code context only."""
    filters = [
        StudentCourseRegistration.student_id.in_(student_profile_ids),
        # Intentionally do NOT match relevant_course_code in result/marks scope.
        StudentCourseRegistration.course_code == subject_code
    ]
    if statuses:
        filters.append(StudentCourseRegistration.status.in_(statuses))
    else:
        filters.append(StudentCourseRegistration.status == 'finalized')
    if session_name:
        filters.append(StudentCourseRegistration.academic_session == session_name)
    filters.append(_home_registration_clause(result_session))
    _append_registration_window_filter(filters, session=result_session, window_id=window_id)
    return filters

_RETACKE_REMARKS = {'retake', 're-retake', 're retake', 'reretake'}

def _is_retake_remark(remark):
    return (remark or '').strip().lower() in _RETACKE_REMARKS

def _build_rstudent_profile_id_map(rstudents):
    """Return (profile_id -> rstudent_id, rstudent_id -> profile_id) maps."""
    if not rstudents:
        return {}, {}
    student_number_to_rstudent_id = {
        rs.student_id: rs.id for rs in rstudents if rs.student_id
    }
    if not student_number_to_rstudent_id:
        return {}, {}
    profiles = StudentProfile.query.filter(
        StudentProfile.student_id.in_(student_number_to_rstudent_id.keys())
    ).all()
    profile_id_to_rstudent_id = {
        profile.id: student_number_to_rstudent_id.get(profile.student_id)
        for profile in profiles
        if profile.student_id in student_number_to_rstudent_id
    }
    rstudent_id_to_profile_id = {
        rstudent_id: profile_id
        for profile_id, rstudent_id in profile_id_to_rstudent_id.items()
        if rstudent_id
    }
    return profile_id_to_rstudent_id, rstudent_id_to_profile_id

def _load_course_management_retake_lookup(session, subject_codes, rstudents):
    """Map (subject_code, rstudent_id) -> is_retake from Course Management remarks."""
    subject_codes = [code for code in (subject_codes or []) if code]
    if not subject_codes or not rstudents:
        return {}

    profile_id_to_rstudent_id, _ = _build_rstudent_profile_id_map(rstudents)
    if not profile_id_to_rstudent_id:
        return {}

    filters = [
        StudentCourseRegistration.student_id.in_(profile_id_to_rstudent_id.keys()),
        StudentCourseRegistration.course_code.in_(subject_codes),
        StudentCourseRegistration.status == 'finalized',
    ]
    if session.name:
        filters.append(StudentCourseRegistration.academic_session == session.name)
    filters.append(_home_registration_clause(session))

    window_id = getattr(session, 'window_id', None)
    if window_id is None:
        window_id = get_effective_window_id(admin_override=False)
    if window_id is not None and hasattr(StudentCourseRegistration, 'window_id'):
        filters.append(window_rows_clause(StudentCourseRegistration, window_id))

    lookup = {}
    for reg in StudentCourseRegistration.query.filter(*filters).all():
        rstudent_id = profile_id_to_rstudent_id.get(reg.student_id)
        if rstudent_id is None:
            continue
        lookup[(reg.course_code, rstudent_id)] = _is_retake_remark(reg.remark)
    return lookup

def _load_course_management_retake_map(session, subject_code, rstudents):
    """Map rstudent_id -> is_retake for one subject."""
    lookup = _load_course_management_retake_lookup(session, [subject_code], rstudents)
    return {
        rstudent_id: lookup[(subject_code, rstudent_id)]
        for rstudent_id in {rs.id for rs in rstudents}
        if (subject_code, rstudent_id) in lookup
    }

def _load_course_management_remark_lookup(session, subject_codes, rstudents):
    """Map (subject_code, rstudent_id) -> registration remark from Course Management."""
    subject_codes = [code for code in (subject_codes or []) if code]
    if not subject_codes or not rstudents:
        return {}

    profile_id_to_rstudent_id, _ = _build_rstudent_profile_id_map(rstudents)
    if not profile_id_to_rstudent_id:
        return {}

    filters = [
        StudentCourseRegistration.student_id.in_(profile_id_to_rstudent_id.keys()),
        StudentCourseRegistration.course_code.in_(subject_codes),
        StudentCourseRegistration.status == 'finalized',
    ]
    if session.name:
        filters.append(StudentCourseRegistration.academic_session == session.name)
    filters.append(_home_registration_clause(session))

    window_id = getattr(session, 'window_id', None)
    if window_id is None:
        window_id = get_effective_window_id(admin_override=False)
    if window_id is not None and hasattr(StudentCourseRegistration, 'window_id'):
        filters.append(window_rows_clause(StudentCourseRegistration, window_id))

    lookup = {}
    for reg in StudentCourseRegistration.query.filter(*filters).all():
        rstudent_id = profile_id_to_rstudent_id.get(reg.student_id)
        if rstudent_id is None:
            continue
        lookup[(reg.course_code, rstudent_id)] = (reg.remark or 'Regular').strip()
    return lookup

def _pdf_remark_from_registration(remark=None, is_retake=False):
    """Format remark text for PDF output without affecting grade logic."""
    normalized = (remark or '').strip()
    if not normalized or normalized.lower() == 'regular':
        return 'Retake' if is_retake else ''
    return normalized

def _student_pdf_remark(subject_code, rstudent_id, remark_lookup, is_retake=False):
    remark = remark_lookup.get((subject_code, rstudent_id)) if remark_lookup else None
    return _pdf_remark_from_registration(remark, is_retake=is_retake)

def _remark_map_for_course_pdf(session, subject):
    rstudents = RStudent.query.filter_by(session_id=subject.session_id).all()
    lookup = _load_course_management_remark_lookup(session, [subject.code], rstudents)
    return {
        rs.student_id: lookup.get((subject.code, rs.id))
        for rs in rstudents
        if rs.student_id
    }

def _resolve_is_retake(session, subject, rstudent_id, course_mgmt_retake_map=None):
    """Resolve retake status using Course Management first, then Result registration."""
    if course_mgmt_retake_map is not None and rstudent_id in course_mgmt_retake_map:
        return bool(course_mgmt_retake_map[rstudent_id])
    rc_reg = RCourseRegistration.query.filter_by(
        student_id=rstudent_id, subject_id=subject.id
    ).first()
    if rc_reg is not None:
        return bool(rc_reg.is_retake)
    return False

def _subject_component_fields(subject):
    if subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
        return ['attendance', 'continuous_assessment', 'part_a', 'part_b']
    if subject.subject_type == 'Sessional':
        return ['attendance', 'sessional_report', 'sessional_viva']
    if subject.subject_type in ('Thesis (UG)', 'Thesis I (UG)', 'Thesis II (UG)'):
        return ['attendance', 'thesis_evaluation', 'presentation']
    if subject.subject_type == 'Dissertation':
        if subject.dissertation_type == 'Type1':
            return ['supervisor_assessment', 'proposal_presentation']
        if subject.dissertation_type == 'Type2':
            return ['supervisor_assessment', 'project_report', 'defense']
        return ['supervisor_assessment', 'proposal_presentation', 'project_report', 'defense']
    if subject.subject_type == 'Viva':
        return ['viva']
    return []

def _has_any_component_marks(mark, subject):
    return any(getattr(mark, field, None) is not None for field in _subject_component_fields(subject))

def _calculate_total_marks_for_subject(mark, subject):
    if subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
        return sum(filter(None, [mark.attendance, mark.continuous_assessment, mark.part_a, mark.part_b]))
    if subject.subject_type == 'Sessional':
        return sum(filter(None, [mark.attendance, mark.sessional_report, mark.sessional_viva]))
    if subject.subject_type in ('Thesis (UG)', 'Thesis I (UG)', 'Thesis II (UG)'):
        return sum(filter(None, [mark.attendance, mark.thesis_evaluation, mark.presentation]))
    if subject.subject_type == 'Dissertation':
        if subject.dissertation_type == 'Type1':
            return sum(filter(None, [mark.supervisor_assessment, mark.proposal_presentation]))
        if subject.dissertation_type == 'Type2':
            return sum(filter(None, [mark.supervisor_assessment, mark.project_report, mark.defense]))
        return sum(filter(None, [
            mark.supervisor_assessment, mark.proposal_presentation,
            mark.project_report, mark.defense
        ]))
    if subject.subject_type == 'Viva':
        return mark.viva or 0
    return mark.total_marks

def _resolve_mark_total_marks(mark, subject):
    if _has_any_component_marks(mark, subject):
        return _calculate_total_marks_for_subject(mark, subject)
    return mark.total_marks

def _apply_retake_grade_to_mark(mark, subject, is_retake):
    """Sync retake flag and recalculate grade from stored/component marks."""
    changed = False
    if mark.is_retake != is_retake:
        mark.is_retake = is_retake
        changed = True

    total_marks = _resolve_mark_total_marks(mark, subject)
    if total_marks is not None and mark.total_marks != total_marks:
        mark.total_marks = total_marks
        changed = True

    if total_marks is not None:
        grade_point, grade_letter = calculate_grade(total_marks, is_retake=is_retake)
        if mark.grade_point != grade_point or mark.grade_letter != grade_letter:
            mark.grade_point = grade_point
            mark.grade_letter = grade_letter
            changed = True
    return changed

def _sync_subject_marks_retake_grades(session, subject):
    """Ensure all marks for a subject use Course Management retake rules."""
    rstudents = RStudent.query.filter_by(session_id=session.id).all()
    retake_map = _load_course_management_retake_map(session, subject.code, rstudents)
    marks = RMark.query.filter_by(subject_id=subject.id).all()
    changed = False
    for mark in marks:
        is_retake = _resolve_is_retake(session, subject, mark.student_id, retake_map)
        if _apply_retake_grade_to_mark(mark, subject, is_retake):
            changed = True
    if changed:
        db.session.commit()

def _sync_student_marks_retake_grades(session, rstudent):
    """Ensure all marks for one student use Course Management retake rules."""
    subjects = RSubject.query.filter_by(session_id=session.id).all()
    if not subjects:
        return
    retake_lookup = _load_course_management_retake_lookup(
        session, [subject.code for subject in subjects], [rstudent]
    )
    subject_by_id = {subject.id: subject for subject in subjects}
    marks = RMark.query.filter_by(student_id=rstudent.id).all()
    changed = False
    for mark in marks:
        subject = subject_by_id.get(mark.subject_id)
        if not subject:
            continue
        if (subject.code, rstudent.id) in retake_lookup:
            is_retake = bool(retake_lookup[(subject.code, rstudent.id)])
        else:
            is_retake = _resolve_is_retake(session, subject, rstudent.id)
        if _apply_retake_grade_to_mark(mark, subject, is_retake):
            changed = True
    if changed:
        db.session.commit()

def _session_subject_codes(session_id):
    return [
        code for (code,) in db.session.query(RSubject.code).filter(
            RSubject.session_id == session_id,
            RSubject.code.isnot(None),
            RSubject.code != ''
        ).all()
        if code
    ]

def _course_management_session_registration_filters(session, profile_ids, subject_codes):
    """Filters for Course Management registrations relevant to a result session."""
    from sqlalchemy import or_, and_, func

    subject_codes = [code for code in (subject_codes or []) if code]
    profile_ids = list(profile_ids or [])
    if not subject_codes or not profile_ids:
        return None

    remark_lower = func.lower(func.trim(StudentCourseRegistration.remark))
    retake_remarks = ['retake', 're-retake', 're retake', 'reretake']
    course_match = or_(
        StudentCourseRegistration.course_code.in_(subject_codes),
        and_(
            StudentCourseRegistration.relevant_course_code.in_(subject_codes),
            remark_lower.in_(retake_remarks)
        )
    )

    filters = [
        StudentCourseRegistration.student_id.in_(profile_ids),
        StudentCourseRegistration.status.in_(['finalized', 'pending', 'archived']),
        course_match,
    ]
    if session.name:
        filters.append(StudentCourseRegistration.academic_session == session.name)
    filters.append(_home_registration_clause(session))

    window_id = getattr(session, 'window_id', None)
    if window_id is None:
        window_id = get_effective_window_id(admin_override=False)
    if window_id is not None and hasattr(StudentCourseRegistration, 'window_id'):
        filters.append(window_rows_clause(StudentCourseRegistration, window_id))
    return filters

def _rstudent_ids_from_course_management(session, rstudents, subject_codes):
    profile_id_to_rstudent_id, _ = _build_rstudent_profile_id_map(rstudents)
    filters = _course_management_session_registration_filters(
        session, profile_id_to_rstudent_id.keys(), subject_codes
    )
    if not filters:
        return set()

    registered_ids = set()
    for reg in StudentCourseRegistration.query.filter(*filters).all():
        rstudent_id = profile_id_to_rstudent_id.get(reg.student_id)
        if rstudent_id:
            registered_ids.add(rstudent_id)
    return registered_ids

def _subject_codes_for_student_in_session(session, student, subject_codes):
    """Subject codes this student is registered for in the running result session."""
    codes = set()

    result_regs = db.session.query(RSubject.code).join(
        RCourseRegistration,
        RCourseRegistration.subject_id == RSubject.id
    ).filter(
        RCourseRegistration.student_id == student.id,
        RSubject.session_id == session.id
    ).all()
    codes.update(code for (code,) in result_regs if code)

    _, rstudent_id_to_profile_id = _build_rstudent_profile_id_map([student])
    profile_id = rstudent_id_to_profile_id.get(student.id)
    if profile_id and subject_codes:
        filters = _course_management_session_registration_filters(
            session, [profile_id], subject_codes
        )
        if filters:
            for reg in StudentCourseRegistration.query.filter(*filters).all():
                registered_code = (reg.course_code or '').strip()
                relevant_code = (reg.relevant_course_code or '').strip()
                remark_text = (reg.remark or '').strip().lower()
                if registered_code in subject_codes:
                    codes.add(registered_code)
                if (
                    relevant_code in subject_codes
                    and remark_text in {'retake', 're-retake', 're retake', 'reretake'}
                ):
                    codes.add(relevant_code)

    if not codes:
        mark_codes = db.session.query(RSubject.code).join(
            RMark, RMark.subject_id == RSubject.id
        ).filter(
            RMark.student_id == student.id,
            RSubject.session_id == session.id
        ).all()
        codes.update(code for (code,) in mark_codes if code)

    return sorted(codes)

def _get_registered_students_for_session(session_id):
    """Students registered for at least one subject in this result session."""
    session = RSession.query.get(session_id)
    if not session:
        return []

    subject_codes = _session_subject_codes(session_id)
    rstudents = RStudent.query.filter_by(session_id=session_id).order_by(RStudent.student_id).all()
    if not rstudents:
        return []

    registered_ids = set()

    if subject_codes:
        registered_ids.update(
            _rstudent_ids_from_course_management(session, rstudents, subject_codes)
        )

    result_reg_ids = db.session.query(RCourseRegistration.student_id).join(
        RSubject, RSubject.id == RCourseRegistration.subject_id
    ).filter(
        RSubject.session_id == session_id
    ).distinct().all()
    registered_ids.update(row[0] for row in result_reg_ids)

    mark_student_ids = db.session.query(RMark.student_id).join(
        RSubject, RSubject.id == RMark.subject_id
    ).filter(
        RSubject.session_id == session_id
    ).distinct().all()
    registered_ids.update(row[0] for row in mark_student_ids)
    registered_ids.difference_update(_hidden_rstudent_ids(session))

    if not registered_ids:
        return []

    id_order = {student.id: index for index, student in enumerate(rstudents)}
    registered_students = [student for student in rstudents if student.id in registered_ids]
    registered_students.sort(key=lambda student: id_order.get(student.id, 10**9))
    return registered_students

def _student_has_course_registrations(session_id, student_id):
    session = RSession.query.get(session_id)
    student = RStudent.query.get(student_id)
    if not session or not student or student.session_id != session_id:
        return False
    subject_codes = _session_subject_codes(session_id)
    return bool(_subject_codes_for_student_in_session(session, student, subject_codes))

def _query_student_result_rows(session_id, student_id):
    """Fetch registered courses (with optional marks) for one student."""
    session = RSession.query.get(session_id)
    student = RStudent.query.get(student_id)
    if not session or not student:
        return []

    subject_codes = _subject_codes_for_student_in_session(
        session, student, _session_subject_codes(session_id)
    )
    if not subject_codes:
        return []

    return db.session.query(
        RSubject.code.label('subject_code'),
        RSubject.name.label('subject_name'),
        RSubject.credit.label('registered_credits'),
        RMark.grade_letter,
        RMark.grade_point,
        RMark.is_retake,
        RSubject.subject_type
    ).select_from(RSubject)\
     .outerjoin(RMark, (RMark.student_id == student_id) & (RMark.subject_id == RSubject.id))\
     .filter(RSubject.session_id == session_id)\
     .filter(RSubject.code.in_(subject_codes))\
     .order_by(RSubject.code).all()

def _process_student_result_rows(session, student, results):
    """Build student-wise tabulation rows and term assessment totals."""
    remark_lookup = _load_course_management_remark_lookup(
        session,
        list({res.subject_code for res in results}),
        [student]
    )
    processed_results = []
    total_registered_credits = 0.0
    total_earned_credits = 0.0
    total_earned_credit_points = 0.0

    for res in results:
        registered_credits = float(res.registered_credits or 0)
        grade_point = float(res.grade_point or 0)
        earned_credits = registered_credits if grade_point >= 2.0 else 0.0
        earned_credit_points = grade_point * registered_credits
        processed_results.append({
            'subject_code': res.subject_code,
            'subject_name': res.subject_name,
            'registered_credits': registered_credits,
            'grade_letter': res.grade_letter,
            'grade_point': res.grade_point,
            'earned_credits': earned_credits,
            'earned_credit_points': earned_credit_points,
            'remarks': _student_pdf_remark(
                res.subject_code, student.id, remark_lookup, res.is_retake
            )
        })
        total_registered_credits += registered_credits
        total_earned_credits += earned_credits
        total_earned_credit_points += earned_credit_points

    tgpa = total_earned_credit_points / total_earned_credits if total_earned_credits > 0 else 0
    term_assessment = {
        'total_registered_credits': total_registered_credits,
        'total_earned_credits': total_earned_credits,
        'total_earned_credit_points': total_earned_credit_points,
        'tgpa': tgpa
    }
    return processed_results, term_assessment

def _student_result_zip_entry_name(student):
    """Unique, filesystem-safe ZIP entry name per student."""
    roll = _sanitize_zip_entry_name(student.student_id or 'unknown')
    return f'Student_{student.id}_{roll}_Tabulation.pdf'

def _can_access_session(session):
    """Check if current user can access a specific result session"""
    if is_admin(current_user):
        return True
    if _is_head_user():
        return True
    
    # For tabulators, check if session matches their assignment
    if _is_tabulator_user():
        assignments = _get_tabulator_assignments()
        for assignment in assignments:
            # Strict matching: all specified fields in assignment must match session exactly
            # If assignment has academic_session, year, or term, they must match
            
            # Check academic_session match (RSession.name corresponds to academic_session)
            if assignment.academic_session:
                if not session.name or session.name.strip() != assignment.academic_session.strip():
                    continue  # No match, check next assignment
            
            # Check year match
            if assignment.year:
                if not session.year or str(session.year).strip() != str(assignment.year).strip():
                    continue  # No match, check next assignment
            
            # Check term match
            if assignment.term:
                if not session.term or str(session.term).strip() != str(assignment.term).strip():
                    continue  # No match, check next assignment
            
            # All specified fields match - allow access
            return True
        return False
    
    return False

def _has_result_access():
    if not current_user.is_authenticated:
        return False
    if is_admin(current_user):
        return True
    if _is_head_user():
        return True
    return _is_tabulator_user()

def _can_manage_sessions():
    if not current_user.is_authenticated:
        return False
    return is_admin(current_user) or _is_head_user()

@result_management_bp.before_request
def restrict_result_module():
    """Allow only Head/Dean/admin or assigned tabulators to access Result Management."""
    if not current_user.is_authenticated:
        return
    if _has_result_access():
        return
    flash('Result Management is restricted to the Head or assigned Tabulators.', 'danger')
    return redirect(url_for('index'))

def _determine_subject_type(course):
    """Return the subject type label used in Result Management based on course data."""
    course_type = (course.course_type or '').strip()
    category = (getattr(course, 'category', '') or '').strip().lower()

    # Handle new Thesis types
    if course_type == 'Thesis (UG)':
        return 'Thesis (UG)'
    if course_type == 'Thesis I (UG)':
        return 'Thesis I (UG)'
    if course_type == 'Thesis II (UG)':
        return 'Thesis II (UG)'
    
    # Handle Dissertation types
    if course_type == 'Dissertation Proposal (PG)':
        return 'Dissertation'  # Will set dissertation_type='Type1' when creating subject
    if course_type == 'Dissertation Defence (PG)':
        return 'Dissertation'  # Will set dissertation_type='Type2' when creating subject
    
    # Handle existing types (case-insensitive for backward compatibility)
    course_type_lower = course_type.lower()
    if course_type_lower == 'theory':
        if category == 'ug':
            return 'Theory (UG)'
        if category == 'pg':
            return 'Theory (PG)'
        return 'Theory'
    if course_type_lower == 'sessional':
        return 'Sessional'
    if course_type_lower == 'viva':
        return 'Viva'
    if course_type_lower == 'dissertation':
        return 'Dissertation'
    
    return course.course_type or 'Theory'

def calculate_grade(total_marks, is_retake=False):
    return tenant_calculate_grade(total_marks, is_retake=is_retake)

def convert_to_roman(num):
    val = [1000, 900, 500, 400, 100, 90, 50, 40, 10, 9, 5, 4, 1]
    syb = ["M", "CM", "D", "CD", "C", "XC", "L", "XL", "X", "IX", "V", "IV", "I"]
    roman_num = ''
    i = 0
    while num > 0:
        for _ in range(num // val[i]):
            roman_num += syb[i]
            num -= val[i]
        i += 1
    return roman_num

# --- Page Numbering Function ---
def _footer(canvas, doc):
    canvas.saveState()
    canvas.setFont('Helvetica', 9)
    page_number_text = f"Page {doc.page} of {doc.doc.page_count}"
    canvas.drawRightString(letter[0] - 40, 30, page_number_text)
    canvas.restoreState()

def _auto_load_subjects(session, notify=True):
    """Add the offered and registered courses of a result session that are missing."""
    session_id = session.id
    # Auto-load subjects from curriculum based on session/year/term
    # First verify session, year, and term before loading
    try:
        from blueprints.course_management.models import CurriculumYearTerm, Course
        
        # Verify that session has required fields
        if not session.name or not session.term:
            current_app.logger.warning(f'Cannot auto-load subjects: session missing name or term. Session ID: {session_id}')
        else:
            # Find CurriculumYearTerm matching the session's academic_session, year, and term
            # ALL three must match: academic_session, year, and term
            query_cyt = query_for_window(CurriculumYearTerm).filter(
                CurriculumYearTerm.academic_session == session.name,
                CurriculumYearTerm.term == session.term
            )
            # Year is required - filter by it
            if session.year:
                query_cyt = query_cyt.filter(CurriculumYearTerm.year == session.year)
            else:
                # If year is not provided, we cannot match accurately
                current_app.logger.warning(f'Cannot auto-load subjects: session missing year. Session ID: {session_id}')
                query_cyt = None
            
            matching_cyt = query_cyt.first() if query_cyt else None
            
            if matching_cyt and matching_cyt.curriculum_id:
                # Verify that the matching CurriculumYearTerm actually matches all three fields
                cyt_matches = (
                    matching_cyt.academic_session == session.name and
                    matching_cyt.term == session.term and
                    (not session.year or matching_cyt.year == session.year)
                )
                
                if not cyt_matches:
                    current_app.logger.warning(f'CurriculumYearTerm does not match session criteria. Session: {session.name}/{session.year}/{session.term}, CYT: {matching_cyt.academic_session}/{matching_cyt.year}/{matching_cyt.term}')
                else:
                    # Get existing subject codes to avoid duplicates
                    existing_codes = {s.code for s in RSubject.query.filter_by(session_id=session_id).all()}
                    
                    # Load offered courses from the curriculum
                    # Then filter strictly by year/term
                    window_id = get_effective_window_id(admin_override=False) or 1
                    course_query = Course.query.filter_by(curriculum_id=matching_cyt.curriculum_id)
                    all_courses = filter_offered_courses(course_query, window_id=window_id).all()
                    
                    # Strictly filter courses by year/term - must match exactly
                    courses = []
                    session_year_normalized = str(session.year).strip().lower() if session.year else None
                    session_term_normalized = str(session.term).strip().lower() if session.term else None
                    
                    for course in all_courses:
                        # Check stored year/term first
                        course_year = course.year
                        course_term = course.term
                        
                        # If not stored, use derived from course code
                        if not course_year:
                            course_year = course.derived_year
                        if not course_term:
                            course_term = course.derived_term
                        
                        # If course has no year/term at all (neither stored nor derived), skip it
                        if not course_year or not course_term:
                            continue
                        
                        # Normalize for comparison
                        course_year_normalized = str(course_year).strip().lower() if course_year else None
                        course_term_normalized = str(course_term).strip().lower() if course_term else None
                        
                        # Both year and term must match EXACTLY - if session has year/term, course must match
                        year_match = False
                        term_match = False
                        
                        if session_year_normalized:
                            year_match = (course_year_normalized and 
                                         session_year_normalized == course_year_normalized)
                        else:
                            # If session has no year, we can't match accurately
                            year_match = False
                        
                        if session_term_normalized:
                            term_match = (course_term_normalized and 
                                         session_term_normalized == course_term_normalized)
                        else:
                            # If session has no term, we can't match accurately
                            term_match = False
                        
                        if year_match and term_match:
                            courses.append(course)
                    
                    if courses:
                        subjects_to_add = []
                        for course in courses:
                            if course.course_code in existing_codes:
                                continue
                            
                            subject_type = _determine_subject_type(course)
                            
                            # Determine dissertation_type if applicable
                            dissertation_type = None
                            if course.course_type == 'Dissertation Proposal (PG)':
                                dissertation_type = 'Type1'
                            elif course.course_type == 'Dissertation Defence (PG)':
                                dissertation_type = 'Type2'
                            
                            subject = RSubject(
                                code=course.course_code,
                                name=course.course_name,
                                credit=course.credit,
                                subject_type=subject_type,
                                dissertation_type=dissertation_type,
                                session_id=session_id
                            )
                            subjects_to_add.append(subject)
                            existing_codes.add(course.course_code)
                        
                        if subjects_to_add:
                            db.session.bulk_save_objects(subjects_to_add)
                            db.session.commit()
                            if notify:
                                flash(f'Auto-loaded {len(subjects_to_add)} subject(s) from curriculum for {session.name} - Year {session.year} - Term {session.term}.', 'success')

            # Second pass: ensure running-context registered subjects are present in Result Subjects.
            # This keeps retake/regular results inside the same running session/year/term.
            if session.name and session.year and session.term:
                existing_codes = {
                    (s.code or '').strip()
                    for s in RSubject.query.filter_by(session_id=session_id).all()
                    if (s.code or '').strip()
                }

                registered_rows = StudentCourseRegistration.query.filter(
                    StudentCourseRegistration.academic_session == session.name,
                    _home_registration_clause(session),
                    StudentCourseRegistration.status.in_(['draft', 'pending', 'finalized']),
                    window_rows_clause(
                        StudentCourseRegistration,
                        getattr(session, 'window_id', None) or get_effective_window_id(admin_override=False),
                    ),
                ).all()

                registered_by_code = {}
                for reg in registered_rows:
                    code = (reg.course_code or '').strip()
                    if not code:
                        continue
                    prev = registered_by_code.get(code)
                    if prev is None or (reg.updated_at or reg.created_at or datetime.min) > (prev.updated_at or prev.created_at or datetime.min):
                        registered_by_code[code] = reg

                missing_codes = [code for code in registered_by_code.keys() if code not in existing_codes]
                if missing_codes:
                    canonical_courses = Course.query.filter(
                        Course.course_code.in_(missing_codes)
                    ).order_by(Course.id.desc()).all()
                    course_by_code = {}
                    for c in canonical_courses:
                        code = (c.course_code or '').strip()
                        if code and code not in course_by_code:
                            course_by_code[code] = c

                    reg_synced_subjects = []
                    for code in missing_codes:
                        reg = registered_by_code.get(code)
                        if not reg:
                            continue

                        canonical_course = course_by_code.get(code)
                        dissertation_type = None
                        if canonical_course:
                            subject_name = canonical_course.course_name
                            subject_credit = canonical_course.credit
                            subject_type = _determine_subject_type(canonical_course)
                            if canonical_course.course_type == 'Dissertation Proposal (PG)':
                                dissertation_type = 'Type1'
                            elif canonical_course.course_type == 'Dissertation Defence (PG)':
                                dissertation_type = 'Type2'
                        else:
                            raw_course_type = (reg.course_type or '').strip().lower()
                            subject_name = reg.course_name or code
                            subject_credit = float(reg.credit or 0)
                            if 'dissertation proposal' in raw_course_type:
                                subject_type = 'Dissertation'
                                dissertation_type = 'Type1'
                            elif 'dissertation defence' in raw_course_type:
                                subject_type = 'Dissertation'
                                dissertation_type = 'Type2'
                            elif 'dissertation' in raw_course_type:
                                subject_type = 'Dissertation'
                            elif 'sessional' in raw_course_type:
                                subject_type = 'Sessional'
                            elif 'viva' in raw_course_type:
                                subject_type = 'Viva'
                            else:
                                subject_type = 'Theory'

                        reg_synced_subjects.append(
                            RSubject(
                                code=code,
                                name=subject_name,
                                credit=subject_credit,
                                subject_type=subject_type,
                                dissertation_type=dissertation_type,
                                session_id=session_id
                            )
                        )

                    if reg_synced_subjects:
                        db.session.bulk_save_objects(reg_synced_subjects)
                        db.session.commit()
                        if notify:
                            flash(
                                f'Auto-synced {len(reg_synced_subjects)} subject(s) from running course registrations for '
                                f'{session.name} - Year {session.year} - Term {session.term}.',
                                'info'
                            )
    except Exception as e:
        current_app.logger.error(f'Error auto-loading subjects: {str(e)}', exc_info=True)
        db.session.rollback()

def _find_rsession(window_id, name, year, term):
    """Find a result session of one window, archived ones included.

    Labels such as LLM and Fifth are the same year. Running sessions come first.
    """
    sessions = RSession.query.filter(
        window_rows_clause(RSession, window_id)
    ).order_by(RSession.is_archived.asc(), RSession.id.asc()).all()
    for rs in sessions:
        if (rs.name, rs.year, rs.term) == (name, year, term):
            return rs
    for rs in sessions:
        if (
            rs.year and year
            and _sessions_match(rs.name, name)
            and _years_match(rs.year, year)
            and _terms_match(rs.term, term)
        ):
            return rs
    return None

def _create_rsession_once(window_id, name, year, term):
    """Create a result session unless the window already has it. Returns (session, created)."""
    from blueprints.course_management.models import OperationalWindow

    existing = _find_rsession(window_id, name, year, term)
    if existing:
        return existing, False
    # Two people may open the page together: take turns on the window row, then look again.
    db.session.commit()
    OperationalWindow.query.filter_by(id=window_id).with_for_update().first()
    existing = _find_rsession(window_id, name, year, term)
    if existing:
        db.session.commit()
        return existing, False
    session = RSession(name=name, year=year, term=term, window_id=window_id)
    db.session.add(session)
    db.session.commit()
    current_app.logger.info(f'Auto-created RSession: {name} - Year {year} - Term {term}')
    return session, True

def _active_semester_keys(window_id=None):
    """(session, year, term) of every active semester in the window."""
    if window_id is None:
        window_id = get_effective_window_id(admin_override=False)
    if window_id is None or not get_active_semesters:
        return []
    return list(dict.fromkeys(
        (sem.academic_session, sem.year, sem.term)
        for sem in get_active_semesters(window_id=window_id)
        if sem.academic_session and sem.year and sem.term
    ))

def _window_rsessions():
    """All result sessions of the current window, newest first."""
    window_id = get_effective_window_id(admin_override=False)
    return RSession.query.filter(
        window_rows_clause(RSession, window_id)
    ).order_by(RSession.created_at.desc()).all()

def _active_semesters_with_students(window_id):
    """Active semesters that students are running in.

    A semester that is active only because some of its courses are retaken by students
    of another semester gets no result of its own.
    """
    homes = {
        (_normalize_session_name(name), _semester_order(year, term) or (year, term))
        for name, year, term in _home_semesters(window_id).values()
    }
    return [
        (name, year, term) for name, year, term in _active_semester_keys(window_id)
        if (_normalize_session_name(name), _semester_order(year, term) or (year, term)) in homes
    ]

def _has_own_marks(session):
    """True when marks exist for students who are not only visiting for a retake."""
    hidden = _hidden_rstudent_ids(session)
    return db.session.query(RMark.id).join(RStudent, RStudent.id == RMark.student_id).filter(
        RStudent.session_id == session.id, RStudent.id.notin_(hidden)
    ).first() is not None

def _current_result_session_ids(sessions):
    """Ids of the result sessions to list: active, with students or marks of their own."""
    window_id = get_effective_window_id(admin_override=False)
    active = _active_semester_keys(window_id)
    with_students = _active_semesters_with_students(window_id)

    def is_one_of(session, semesters):
        return bool(session.year and session.term) and any(
            _sessions_match(session.name, name)
            and _years_match(session.year, year)
            and _terms_match(session.term, term)
            for name, year, term in semesters
        )

    return {
        rs.id for rs in sessions
        if not rs.is_archived
        and is_one_of(rs, active)
        and (is_one_of(rs, with_students) or _has_own_marks(rs))
    }

def _ensure_active_result_sessions():
    """Give every active semester that has students a result session with its courses.

    Marks of Sessional, Viva and Dissertation courses are typed in directly, so the
    session must not wait for a scrutiny to be completed. Archived sessions stay archived.
    """
    window_id = get_effective_window_id(admin_override=False)
    try:
        for name, year, term in _active_semesters_with_students(window_id):
            session, _created = _create_rsession_once(window_id, name, year, term)
            if not session.is_archived:
                _auto_load_subjects(session, notify=False)
    except Exception as exc:
        db.session.rollback()
        current_app.logger.error(f'Could not prepare result sessions: {exc}', exc_info=True)

@result_management_bp.route('/')
@login_required
def index():
    _ensure_active_result_sessions()

    # Everyone, admins included, sees only the active semesters of the current window.
    window_sessions = _window_rsessions()
    current_ids = _current_result_session_ids(window_sessions)
    all_sessions = [rs for rs in window_sessions if rs.id in current_ids]
    
    # Filter sessions based on user access
    if is_admin(current_user) or _is_head_user():
        sessions = all_sessions
    elif _is_tabulator_user():
        # Tabulators can only see sessions matching their assignment
        sessions = [s for s in all_sessions if _can_access_session(s)]
    else:
        sessions = []
    
    return render_template(
        'rm_index.html',
        sessions=sessions,
        can_manage_sessions=_can_manage_sessions()
    )

@result_management_bp.route('/archived')
@login_required
def archived_sessions():
    # Sessions of semesters that are no longer active are kept here with the archived ones.
    window_sessions = _window_rsessions()
    current_ids = _current_result_session_ids(window_sessions)
    all_sessions = [rs for rs in window_sessions if rs.id not in current_ids]
    
    # Filter sessions based on user access
    if is_admin(current_user) or _is_head_user():
        sessions = all_sessions
    elif _is_tabulator_user():
        # Tabulators can only see sessions matching their assignment
        sessions = [s for s in all_sessions if _can_access_session(s)]
    else:
        sessions = []
    
    return render_template(
        'rm_archive.html',
        sessions=sessions,
        can_manage_sessions=_can_manage_sessions()
    )

@result_management_bp.route('/archive_session/<int:session_id>', methods=['POST'])
@login_required
def archive_session(session_id):
    if not _can_manage_sessions():
        flash('Only the Head can archive sessions.', 'danger')
        return redirect(url_for('result_management.index'))
    session = _get_rsession_or_404(session_id)
    session.is_archived = True
    db.session.commit()
    flash(f'Session "{session.name}" has been archived.', 'success')
    return redirect(url_for('result_management.index'))

@result_management_bp.route('/unarchive_session/<int:session_id>', methods=['POST'])
@login_required
def unarchive_session(session_id):
    if not _can_manage_sessions():
        flash('Only the Head can unarchive sessions.', 'danger')
        return redirect(url_for('result_management.archived_sessions'))
    session = _get_rsession_or_404(session_id)
    session.is_archived = False
    db.session.commit()
    flash(f'Session "{session.name}" has been unarchived.', 'success')
    return redirect(url_for('result_management.archived_sessions'))

@result_management_bp.route('/add_session', methods=['GET', 'POST'])
@login_required
def add_session():
    if not _can_manage_sessions():
        flash('Only the Head can create result sessions.', 'danger')
        return redirect(url_for('result_management.index'))

    # Use Active Semester configuration for Result Management session creation.
    # Strictly scoped to the current operational window (never mix W1/W2 options).
    session_year_term_options = []
    session_options = []
    year_options = []
    term_options = []
    assignment_rows = []
    if get_active_semesters_for_user:
        active_semesters = get_active_semesters_for_user(admin_override=False)
        assignment_rows = [
            (sem.academic_session, sem.year, sem.term)
            for sem in active_semesters
            if sem.academic_session and sem.year and sem.term
        ]
    else:
        window_id = get_effective_window_id(admin_override=False)
        semester_q = ActiveSemesterConfig.query.filter(
            ActiveSemesterConfig.is_active.is_(True),
            ActiveSemesterConfig.academic_session.isnot(None),
            ActiveSemesterConfig.year.isnot(None),
            ActiveSemesterConfig.term.isnot(None),
        )
        if window_id is not None and hasattr(ActiveSemesterConfig, 'window_id'):
            semester_q = semester_q.filter(window_rows_clause(ActiveSemesterConfig, window_id))
        assignment_rows = [
            (r[0], r[1], r[2])
            for r in semester_q.with_entities(
                ActiveSemesterConfig.academic_session,
                ActiveSemesterConfig.year,
                ActiveSemesterConfig.term,
            ).distinct().order_by(
                ActiveSemesterConfig.academic_session.asc(),
                ActiveSemesterConfig.year.asc(),
                ActiveSemesterConfig.term.asc(),
            ).all()
        ]

    if assignment_rows:
        session_options = sorted({r[0] for r in assignment_rows if r[0]})
        year_options = sorted({r[1] for r in assignment_rows if r[1]})
        term_options = sorted({r[2] for r in assignment_rows if r[2]})
        seen = set()
        for row in assignment_rows:
            if not row[0] or not row[2]:
                continue
            key = (row[0], row[1] or '', row[2])
            if key in seen:
                continue
            seen.add(key)
            session_year_term_options.append({
                'academic_session': row[0],
                'year': row[1] or '',
                'term': row[2]
            })

    context = {
        'session_options': session_options,
        'year_options': year_options,
        'term_options': term_options,
        'session_year_term_options': session_year_term_options,
        'selected_session': None,
        'selected_year': None,
        'selected_term': None,
    }

    if request.method == 'POST':
        name = request.form.get('name')
        term = request.form.get('term')
        year = request.form.get('year')

        context['selected_session'] = name
        context['selected_year'] = year
        context['selected_term'] = term

        valid_triplets = {
            (row['academic_session'], row['year'], row['term'])
            for row in session_year_term_options
        }

        if name and term and (name, year or '', term) in valid_triplets:
            new_session, created = _create_rsession_once(
                get_effective_window_id(admin_override=False) or 1, name, year, term
            )
            if created:
                flash('Session added successfully from active semester configuration.', 'success')
            elif new_session.is_archived:
                flash('This session already exists in the archive. Unarchive it instead.', 'warning')
            else:
                flash('This session already exists.', 'warning')
            return redirect(url_for('result_management.index'))
        else:
            flash('Please select Session/Year/Term from active semester configuration.', 'danger')

    return render_template('rm_add_session.html', **context)

@result_management_bp.route('/add_student/<int:session_id>', methods=['GET', 'POST'])
@login_required
def add_student(session_id):
    session = _get_rsession_or_404(session_id)
    if not _can_access_session(session):
        flash('You do not have access to this session.', 'danger')
        return redirect(url_for('result_management.index'))
    if request.method == 'POST':
        if 'excel_file' in request.files and request.files['excel_file'].filename != '':
            file = request.files['excel_file']
            if file and file.filename.endswith('.xlsx'):
                try:
                    wb = load_workbook(file)
                    ws = wb.active
                    added_count = 0
                    skipped_count = 0

                    # --- Optimization Start ---
                    # 1. Read all student IDs from the Excel file
                    all_student_ids_from_excel = []
                    rows_to_process = []
                    for row in ws.iter_rows(min_row=2, values_only=True):
                        student_data = (list(row) + [None]*5)[:5]
                        student_id = student_data[0]
                        if student_id:
                            all_student_ids_from_excel.append(str(student_id))
                            rows_to_process.append(student_data)

                    # 2. Find which of these students already exist in the DB in a single query
                    existing_students = db.session.query(RStudent.student_id).filter(
                        RStudent.session_id == session_id,
                        RStudent.student_id.in_(all_student_ids_from_excel)
                    ).all()
                    existing_student_ids = {str(s_id[0]) for s_id in existing_students}

                    # 3. Iterate and add only the new students
                    students_to_add = []
                    for student_id, name, year, discipline, school in rows_to_process:
                        if str(student_id) not in existing_student_ids:
                            students_to_add.append(RStudent(
                                student_id=str(student_id), name=name, year=year,
                                discipline=discipline, school=school, session_id=session_id
                            ))
                            added_count += 1
                        else:
                            skipped_count += 1
                    
                    if students_to_add:
                        db.session.bulk_save_objects(students_to_add)
                    # --- Optimization End ---
                    
                    db.session.commit()
                    flash(f'Successfully added {added_count} new students. Skipped {skipped_count} existing students.', 'success')
                except Exception as e:
                    flash_exception(e, 'Error processing Excel file', 'danger')
                return redirect(url_for('result_management.add_student', session_id=session_id))
            else:
                flash('Invalid file type. Please upload a .xlsx file.', 'danger')
        elif request.is_json:
            data = request.get_json()
            student_ids = data.get('student_ids', [])
            
            if not student_ids:
                return jsonify({'success': False, 'message': 'No students selected!'}), 400
            
            try:
                allowed_ids = _registered_student_profile_ids_for_result_session(session)
                added_count = 0
                skipped_count = 0
                existing_student_ids = {s.student_id for s in RStudent.query.filter_by(session_id=session_id).all()}
                
                for student_db_id in student_ids:
                    try:
                        student_db_id = int(student_db_id)
                    except (TypeError, ValueError):
                        skipped_count += 1
                        continue
                    if student_db_id not in allowed_ids:
                        skipped_count += 1
                        continue
                    student = StudentProfile.query.get(student_db_id)
                    if not student:
                        skipped_count += 1
                        continue
                    if student.student_id in existing_student_ids:
                        skipped_count += 1
                        continue
                    db.session.add(RStudent(
                        student_id=student.student_id,
                        name=student.name,
                        session_id=session_id,
                        year=student.batch or None,
                    ))
                    existing_student_ids.add(student.student_id)
                    added_count += 1
                
                db.session.commit()
                message = f'Successfully added {added_count} registered student(s).'
                if skipped_count > 0:
                    message += f' Skipped {skipped_count} student(s).'
                return jsonify({'success': True, 'message': message})
            except Exception as e:
                db.session.rollback()
                current_app.logger.error(f"Error adding students to result session {session_id}: {e}", exc_info=True)
                return api_error(e, 'Error adding students')
        else:
            student_id = request.form.get('student_id')
            name = request.form.get('name')
            if student_id and name:
                exists = RStudent.query.filter_by(student_id=student_id, session_id=session_id).first()
                if exists:
                    flash('Student with this ID already exists in this session.', 'danger')
                else:
                    student = RStudent(
                        student_id=student_id, name=name, session_id=session_id
                    )
                    db.session.add(student)
                    db.session.commit()
                    flash('Student added successfully!', 'success')
            else:
                flash('Student ID and Name are required for single add.', 'warning')
        return redirect(url_for('result_management.add_student', session_id=session_id))
    
    session = _get_rsession_or_404(session_id)
    
    try:
        students, added = _registered_rstudents_for_session(session)
        if added:
            flash(f'Loaded {added} registered student(s) from Course Registration.', 'success')
    except Exception as e:
        current_app.logger.error(f'Error auto-loading registered students: {str(e)}', exc_info=True)
        students = []

    batches = sorted({
        student.year for student in students if student.year
    }, reverse=True)

    return render_template('rm_add_student.html', session=session, students=students, batches=batches)

@result_management_bp.route('/edit_student/<int:student_id>', methods=['GET', 'POST'])
@login_required
def edit_student(student_id):
    student = _get_rstudent_or_404(student_id)
    if request.method == 'POST':
        student.student_id = request.form['student_id']
        student.name = request.form['name']
        student.year = request.form.get('year')
        student.discipline = request.form.get('discipline')
        student.school = request.form.get('school')
        db.session.commit()
        flash('Student updated successfully!', 'success')
        return redirect(url_for('result_management.add_student', session_id=student.session_id))
    return render_template('rm_edit_student.html', student=student)

@result_management_bp.route('/delete_student/<int:student_id>', methods=['POST'])
@login_required
def delete_student(student_id):
    """Delete a student from result session"""
    try:
        student = _get_rstudent_or_404(student_id)
        session_id = student.session_id
        student_name = student.name
        
        # Cascade delete will handle marks and registrations
        # due to cascade="all, delete-orphan" in the model relationships
        db.session.delete(student)
        db.session.commit()
        flash(f'Student "{student_name}" deleted successfully!', 'success')
    except HTTPException:
        raise
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error deleting result student {student_id}: {e}', exc_info=True)
        flash_exception(e, 'Error deleting student', 'danger')
        # Try to get session_id for redirect even if deletion failed
        try:
            student = RStudent.query.get(student_id)
            session_id = student.session_id if student else None
        except:
            session_id = None
    
    if session_id:
        return redirect(url_for('result_management.add_student', session_id=session_id))
    return redirect(url_for('result_management.index'))

@result_management_bp.route('/api/students', methods=['GET'])
@login_required
def get_students_for_result():
    """List course-registered students for a result session (AJAX picker)."""
    try:
        from sqlalchemy import or_

        batch_filter = request.args.get('batch', '').strip()
        search = request.args.get('search', '').strip()
        session_id = request.args.get('session_id', type=int)
        if not session_id:
            return jsonify({'success': True, 'students': [], 'message': 'Session is required.'})

        session = get_for_window(RSession, session_id)
        if not session:
            return jsonify({'success': False, 'message': 'Session not found.'}), 404
        if not _can_access_session(session):
            return jsonify({'success': False, 'message': 'You do not have access to this session.'}), 403

        profile_ids = _registered_student_profile_ids_for_result_session(session)
        if not profile_ids:
            return jsonify({
                'success': True,
                'students': [],
                'message': 'No registered students found for this session.',
            })

        query = StudentProfile.query.filter(StudentProfile.id.in_(list(profile_ids)))
        if batch_filter:
            query = query.filter(StudentProfile.batch == batch_filter)
        if search:
            query = query.filter(
                or_(
                    StudentProfile.name.ilike(f'%{search}%'),
                    StudentProfile.student_id.ilike(f'%{search}%'),
                )
            )
        students = query.order_by(StudentProfile.student_id.asc()).limit(500).all()
        return jsonify({
            'success': True,
            'students': [{
                'id': s.id,
                'student_id': s.student_id,
                'name': s.name,
                'batch': s.batch,
                'email': s.email,
                'phone': s.phone,
            } for s in students],
        })
    except Exception as e:
        current_app.logger.error(f'Error in get_students_for_result: {str(e)}', exc_info=True)
        return api_error(e, 'Error loading students')

@result_management_bp.route('/add_subject/<int:session_id>', methods=['GET', 'POST'])
@login_required
def add_subject(session_id):
    session = _get_rsession_or_404(session_id)
    if not _can_access_session(session):
        flash('You do not have access to this session.', 'danger')
        return redirect(url_for('result_management.index'))
    
    if request.method == 'POST':
        # Handle batch selection and auto-load courses
        if request.is_json:
            data = request.get_json()
            batch = data.get('batch', '').strip()
            curriculum_id = data.get('curriculum_id')
            
            # Convert curriculum_id to int if it's a string
            if curriculum_id:
                try:
                    curriculum_id = int(curriculum_id)
                except (ValueError, TypeError):
                    curriculum_id = None
            
            if batch and curriculum_id:
                # Update session with batch and curriculum
                session.batch = batch
                session.curriculum_id = curriculum_id
                db.session.commit()
                
                # Auto-load offered courses from curriculum
                try:
                    from blueprints.course_management.models import Course
                    
                    if not Course:
                        return jsonify({'success': False, 'message': 'Course Management module not available'}), 503
                    
                    window_id = get_effective_window_id(admin_override=False) or 1
                    course_query = Course.query.filter_by(curriculum_id=curriculum_id)
                    courses = filter_offered_courses(course_query, window_id=window_id).all()
                    
                    if not courses:
                        return jsonify({
                            'success': True,
                            'message': 'No offered courses found in this curriculum.',
                            'added_count': 0,
                            'skipped_count': 0
                        })
                    
                    added_count = 0
                    skipped_count = 0
                    
                    # Get existing subject codes to avoid duplicates
                    existing_codes = {s.code for s in RSubject.query.filter_by(session_id=session_id).all()}
                    
                    for course in courses:
                        if course.course_code in existing_codes:
                            skipped_count += 1
                            continue
                        
                        subject_type = _determine_subject_type(course)
                        
                        # Determine dissertation_type if applicable
                        dissertation_type = None
                        if course.course_type == 'Dissertation Proposal (PG)':
                            dissertation_type = 'Type1'
                        elif course.course_type == 'Dissertation Defence (PG)':
                            dissertation_type = 'Type2'
                        
                        subject = RSubject(
                            code=course.course_code,
                            name=course.course_name,
                            credit=course.credit,
                            subject_type=subject_type,
                            dissertation_type=dissertation_type,
                            session_id=session_id
                        )
                        db.session.add(subject)
                        existing_codes.add(course.course_code)
                        added_count += 1
                    
                    db.session.commit()
                    return jsonify({
                        'success': True,
                        'message': f'Successfully loaded {added_count} offered course(s). {skipped_count} already existed.',
                        'added_count': added_count,
                        'skipped_count': skipped_count
                    })
                except ImportError as e:
                    db.session.rollback()
                    current_app.logger.error(f"Import error: {e}", exc_info=True)
                    return jsonify({'success': False, 'message': 'Course Management module not available. Please ensure it is properly configured.'}), 503
                except Exception as e:
                    db.session.rollback()
                    current_app.logger.error(f"Error auto-loading courses: {e}", exc_info=True)
                    return api_error(e, 'Error loading courses')
            
            return jsonify({'success': False, 'message': 'Batch and curriculum are required'}), 400
        
        # Handle manual subject addition
        code = request.form['code']
        name = request.form['name']
        credit = float(request.form['credit'])
        subject_type = request.form['subject_type']
        dissertation_type = request.form.get('dissertation_type') if subject_type == 'Dissertation' else None
        
        subject = RSubject(
            code=code, name=name, credit=credit, subject_type=subject_type,
            dissertation_type=dissertation_type, session_id=session_id
        )
        db.session.add(subject)
        db.session.commit()
        flash('Subject added successfully!', 'success')
        return redirect(url_for('result_management.add_subject', session_id=session_id))
    
    # GET request - show form
    _auto_load_subjects(session)
    
    subjects = RSubject.query.filter_by(session_id=session_id).all()
    
    # Get batches for dropdown (for manual addition if needed)
    batches = []
    try:
        from blueprints.student_management.models import Student
        if Student:
            all_batches = db.session.query(Student.batch).distinct().filter(Student.batch.isnot(None)).order_by(Student.batch.desc()).all()
            batches = [batch[0] for batch in all_batches]
    except:
        batches = []
    
    return render_template('rm_add_subject.html', session=session, subjects=subjects, batches=batches)

@result_management_bp.route('/api/curricula', methods=['GET'])
@login_required
def get_curricula_for_batch():
    """Get curricula applicable to a specific batch (AJAX)"""
    try:
        from blueprints.course_management.models import Curriculum
        if not Curriculum:
            return jsonify({'success': False, 'message': 'Curriculum Management module not available'}), 503
        
        batch = request.args.get('batch', '').strip()
        if not batch:
            return jsonify({'success': False, 'message': 'Batch is required'}), 400
        
        all_curricula = Curriculum.query.all()
        applicable_curricula = []
        
        normalized_batch = str(batch).strip()
        
        window_id = get_effective_window_id(admin_override=False) or 1
        for curriculum in all_curricula:
            batches_list = curriculum.get_batches_list(window_id)
            for b in batches_list:
                if str(b).strip() == normalized_batch:
                    applicable_curricula.append({
                        'id': curriculum.id,
                        'name': curriculum.name,
                        'date': curriculum.date
                    })
                    break
        
        return jsonify({
            'success': True,
            'curricula': applicable_curricula
        })
    except Exception as e:
        current_app.logger.error(f"Error fetching curricula for batch: {e}", exc_info=True)
        return api_error(e, 'Error loading curricula')

@result_management_bp.route('/refresh_marks/<int:session_id>', methods=['POST'])
@login_required
def refresh_marks(session_id):
    session = _get_rsession_or_404(session_id)
    if not _can_access_session(session):
        return jsonify({'success': False, 'message': 'You do not have access to this session.'}), 403
    _prepare_result_students(session)
    """Refresh marks from Class Management and Exam Paper Evaluation"""
    try:
        subject_id = request.args.get('subject_id', type=int)
        if not subject_id:
            return jsonify({'success': False, 'message': 'Subject ID is required'}), 400
        
        selected_subject = _get_rsubject_or_404(subject_id, session_id=session_id)
        
        # Get students from Course Management (same logic as add_marks)
        # This ensures we refresh marks for all registered students, not just those in RCourseRegistration
        from blueprints.course_management.models import StudentCourseRegistration
        from blueprints.student_management.models import Student as StudentProfile
        
        # Get all RStudents in this session
        all_rstudents = RStudent.query.filter_by(session_id=session_id).all()
        student_id_to_rstudent_id = {rs.student_id: rs.id for rs in all_rstudents}
        
        # Get Student profiles for these student_ids
        student_profiles = StudentProfile.query.filter(
            StudentProfile.student_id.in_(student_id_to_rstudent_id.keys())
        ).all()
        student_profile_id_to_rstudent_id = {
            profile.id: student_id_to_rstudent_id.get(profile.student_id)
            for profile in student_profiles
            if profile.student_id in student_id_to_rstudent_id
        }
        
        # Find registered students from Course Management
        if not student_profile_id_to_rstudent_id:
            students = []
        else:
            course_filters = _build_original_course_registration_filters(
                student_profile_id_to_rstudent_id.keys(),
                selected_subject.code,
                session_name=session.name,
                year=session.year,
                term=session.term,
                statuses=['finalized', 'pending', 'archived'],
                result_session=session,
            )
            
            registered_regs = StudentCourseRegistration.query.filter(*course_filters).all()
            
            # Map registration student_id (Student profile ID) back to RStudent.id
            registered_rstudent_ids = set()
            for reg in registered_regs:
                rstudent_id = student_profile_id_to_rstudent_id.get(reg.student_id)
                if rstudent_id:
                    registered_rstudent_ids.add(rstudent_id)
            
            if registered_rstudent_ids:
                students = RStudent.query.filter(RStudent.id.in_(registered_rstudent_ids)).order_by(RStudent.student_id).all()
            else:
                students = []
        
        updated_count = 0
        error_count = 0
        part_totals = _scrutinized_part_totals(session, selected_subject)
        
        for student in students:
            try:
                # Get or create mark
                mark = RMark.query.filter_by(student_id=student.id, subject_id=subject_id).first()
                if not mark:
                    mark = RMark(student_id=student.id, subject_id=subject_id)
                    db.session.add(mark)
                
                # Import from Class Management
                try:
                    if selected_subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
                        _populate_class_management_marks(
                            mark, student, selected_subject, session, refresh=True
                        )
                    elif selected_subject.subject_type == 'Sessional':
                        _populate_class_management_marks(
                            mark, student, selected_subject, session, refresh=True
                        )
                    else:
                        _populate_class_management_marks(
                            mark, student, selected_subject, session, refresh=True
                        )

                    # Import Section A and B from Exam Paper Evaluation (only for Theory courses)
                    # This should be done for all students, regardless of class_student existence
                    if selected_subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
                                try:
                                    import json
                                    
                                    exam_entry = _find_exam_entry_for_result_subject(session, selected_subject)
                                    
                                    if exam_entry and exam_entry.marks_data and not _exam_entry_part_field(exam_entry):
                                        try:
                                            exam_marks = json.loads(exam_entry.marks_data)
                                            questions = exam_marks.get('questions', [])
                                            rows = exam_marks.get('rows', [])
                                            
                                            student_row = None
                                            for row in rows:
                                                row_student_id = str(row.get('student_id', '')).strip()
                                                row_code = str(row.get('code', '')).strip()
                                                student_id_str = str(student.student_id).strip()
                                                
                                                if row_student_id == student_id_str or row_code == student_id_str:
                                                    student_row = row
                                                    break
                                            
                                            if student_row:
                                                marks_dict = student_row.get('marks', {})
                                                section_a_found = False
                                                section_b_found = False
                                                
                                                # Check question labels for Section A/B
                                                for question in questions:
                                                    question_label = question.get('label', '').lower()
                                                    
                                                    if ('section a' in question_label or 'part a' in question_label) and not section_a_found:
                                                        question_marks = marks_dict.get(question.get('label', ''), {})
                                                        if isinstance(question_marks, dict):
                                                            section_a_total = sum(float(v) for k, v in question_marks.items() if v and str(v).strip())
                                                            if section_a_total > 0:
                                                                mark.part_a = section_a_total
                                                                section_a_found = True
                                                        elif isinstance(question_marks, (int, float)):
                                                            mark.part_a = float(question_marks)
                                                            section_a_found = True
                                                    
                                                    elif ('section b' in question_label or 'part b' in question_label) and not section_b_found:
                                                        question_marks = marks_dict.get(question.get('label', ''), {})
                                                        if isinstance(question_marks, dict):
                                                            section_b_total = sum(float(v) for k, v in question_marks.items() if v and str(v).strip())
                                                            if section_b_total > 0:
                                                                mark.part_b = section_b_total
                                                                section_b_found = True
                                                        elif isinstance(question_marks, (int, float)):
                                                            mark.part_b = float(question_marks)
                                                            section_b_found = True
                                                
                                                # Alternative patterns
                                                if not section_a_found or not section_b_found:
                                                    for question_label, question_data in marks_dict.items():
                                                        q_label_lower = question_label.lower()
                                                        
                                                        if not section_a_found and ('section a' in q_label_lower or 'part a' in q_label_lower or 'a)' in q_label_lower):
                                                            if isinstance(question_data, dict):
                                                                section_a_total = sum(float(v) for k, v in question_data.items() if v and str(v).strip())
                                                                if section_a_total > 0:
                                                                    mark.part_a = section_a_total
                                                                    section_a_found = True
                                                            elif isinstance(question_data, (int, float, str)):
                                                                try:
                                                                    val = float(question_data)
                                                                    if val > 0:
                                                                        mark.part_a = val
                                                                        section_a_found = True
                                                                except (ValueError, TypeError):
                                                                    pass
                                                        
                                                        if not section_b_found and ('section b' in q_label_lower or 'part b' in q_label_lower or 'b)' in q_label_lower):
                                                            if isinstance(question_data, dict):
                                                                section_b_total = sum(float(v) for k, v in question_data.items() if v and str(v).strip())
                                                                if section_b_total > 0:
                                                                    mark.part_b = section_b_total
                                                                    section_b_found = True
                                                            elif isinstance(question_data, (int, float, str)):
                                                                try:
                                                                    val = float(question_data)
                                                                    if val > 0:
                                                                        mark.part_b = val
                                                                        section_b_found = True
                                                                except (ValueError, TypeError):
                                                                    pass
                                                
                                                # If 2 questions and no sections found, split total
                                                if not section_a_found and not section_b_found and len(questions) == 2:
                                                    total_marks_str = student_row.get('total', '')
                                                    if total_marks_str:
                                                        try:
                                                            total = float(total_marks_str)
                                                            mark.part_a = total / 2
                                                            mark.part_b = total / 2
                                                        except (ValueError, TypeError):
                                                            pass
                                        except json.JSONDecodeError as e:
                                            current_app.logger.error(f"Error parsing exam marks JSON: {e}", exc_info=True)
                                        except Exception as e:
                                            current_app.logger.error(f"Error processing exam marks: {e}", exc_info=True)
                                except Exception as e:
                                    current_app.logger.error(f"Error fetching exam marks: {e}", exc_info=True)
                except Exception as e:
                    current_app.logger.error(f"Error importing from Class Management for student {student.student_id}: {e}", exc_info=True)
                    error_count += 1
                    continue
                
                # Calculate total_marks, grade_point, and grade_letter
                try:
                    if selected_subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
                        _apply_scrutinized_part_totals(mark, student, part_totals)
                        _round_theory_component_marks(mark)

                    # Get is_retake status from Course Management registration remarks.
                    retake_map = _load_course_management_retake_map(session, selected_subject.code, [student])
                    is_retake = _resolve_is_retake(session, selected_subject, student.id, retake_map)
                    mark.is_retake = is_retake
                    
                    total_marks = 0
                    if selected_subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
                        total_marks = sum(filter(None, [mark.attendance, mark.continuous_assessment, mark.part_a, mark.part_b]))
                    elif selected_subject.subject_type == 'Sessional':
                        total_marks = sum(filter(None, [mark.attendance, mark.sessional_report, mark.sessional_viva]))
                    elif selected_subject.subject_type in ('Thesis (UG)', 'Thesis I (UG)', 'Thesis II (UG)'):
                        total_marks = sum(filter(None, [mark.attendance, mark.thesis_evaluation, mark.presentation]))
                    elif selected_subject.subject_type == 'Dissertation':
                        if selected_subject.dissertation_type == 'Type1':
                            total_marks = sum(filter(None, [mark.supervisor_assessment, mark.proposal_presentation]))
                        elif selected_subject.dissertation_type == 'Type2':
                            total_marks = sum(filter(None, [mark.supervisor_assessment, mark.project_report, mark.defense]))
                        else:
                            # Fallback for existing Dissertation subjects without type
                            total_marks = sum(filter(None, [mark.supervisor_assessment, mark.proposal_presentation, mark.project_report, mark.defense]))
                    elif selected_subject.subject_type == 'Viva':
                        total_marks = mark.viva or 0
                    
                    mark.total_marks = total_marks
                    mark.grade_point, mark.grade_letter = calculate_grade(total_marks, is_retake=is_retake)
                except Exception as e:
                    current_app.logger.error(f"Error calculating grades for student {student.student_id}: {e}", exc_info=True)
                    # Continue even if calculation fails
                
                updated_count += 1
                
            except Exception as e:
                current_app.logger.error(f"Error refreshing marks for student {student.student_id}: {e}", exc_info=True)
                error_count += 1
                continue
        
        db.session.commit()
        
        message = f'Successfully refreshed marks for {updated_count} student(s).'
        if error_count > 0:
            message += f' {error_count} student(s) had errors.'
        
        return jsonify({
            'success': True,
            'message': message,
            'updated_count': updated_count,
            'error_count': error_count
        })
        
    except HTTPException:
        raise
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error refreshing marks: {e}", exc_info=True)
        return api_error(e, 'Could not refresh marks.')

@result_management_bp.route('/delete_subject/<int:subject_id>', methods=['POST'])
@login_required
def delete_subject(subject_id):
    """Delete a subject from result session"""
    try:
        subject = _get_rsubject_or_404(subject_id)
        session_id = subject.session_id
        subject_name = subject.name
        
        # Cascade delete will handle marks and registrations
        # due to cascade="all, delete-orphan" in the model relationships
        db.session.delete(subject)
        db.session.commit()
        flash(f'Subject "{subject_name}" deleted successfully!', 'success')
    except HTTPException:
        raise
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error deleting subject {subject_id}: {e}', exc_info=True)
        flash_exception(e, 'Error deleting subject', 'danger')
        # Try to get session_id for redirect even if deletion failed
        try:
            subject = RSubject.query.get(subject_id)
            session_id = subject.session_id if subject else None
        except:
            session_id = None
    
    if session_id:
        return redirect(url_for('result_management.add_subject', session_id=session_id))
    return redirect(url_for('result_management.index'))

def clear_exam_marks_from_result_management(exam_entry_id):
    """
    Clear Part A or Part B marks from Result Management when an exam entry is marked as incomplete.
    This function is called when a scrutinizer marks an exam entry as incomplete.
    
    Args:
        exam_entry_id: The ID of the ExamPaperEvaluation entry
        
    Returns:
        dict: {'success': bool, 'message': str, 'marks_cleared': int, 'errors': list}
    """
    
    result = {
        'success': False,
        'message': '',
        'marks_cleared': 0,
        'errors': []
    }
    
    try:
        # Get the exam entry
        exam_entry = get_for_window(ExamPaperEvaluation, exam_entry_id)
        
        
        if not exam_entry:
            result['message'] = f'Exam entry {exam_entry_id} not found'
            result['errors'].append(result['message'])
            return result

        if getattr(exam_entry, 'is_external_subject', False):
            result['message'] = 'External subject entries are not synced to Result Management'
            result['success'] = True
            return result
        
        # Validate required fields
        if not exam_entry.academic_session or not exam_entry.term:
            result['message'] = 'Exam entry missing required fields (academic_session, term)'
            result['errors'].append(result['message'])
            return result
        
        if not exam_entry.course_code:
            result['message'] = 'Exam entry missing course_code'
            result['errors'].append(result['message'])
            return result
        
        # Determine which part to clear based on section field
        clear_part_a = False
        clear_part_b = False
        
        if exam_entry.section:
            section_lower = str(exam_entry.section).lower().strip()
            if 'part a' in section_lower or section_lower == 'a' or section_lower.startswith('a '):
                clear_part_a = True
            elif 'part b' in section_lower or section_lower == 'b' or section_lower.startswith('b '):
                clear_part_b = True
        
        # If section is not specified, we cannot determine which part to clear
        # In this case, we'll skip clearing (safer approach - don't clear if unsure)
        if not clear_part_a and not clear_part_b:
            result['message'] = 'Cannot clear marks: exam entry section field is not specified'
            result['errors'].append(result['message'])
            return result
        
        
        # Marks in the result of the exam's own semester
        r_marks = {}
        r_session = _find_rsession_for_exam_entry(exam_entry)
        r_subject = RSubject.query.filter_by(
            code=exam_entry.course_code, session_id=r_session.id
        ).first() if r_session else None
        if r_subject:
            r_marks.update((mark.id, mark) for mark in RMark.query.filter_by(subject_id=r_subject.id).all())

        # Marks of retake students, kept in the semester they are running in
        try:
            rows = json.loads(exam_entry.marks_data or '{}').get('rows', [])
        except (json.JSONDecodeError, AttributeError):
            rows = []
        entry_window_id = exam_entry.window_id or get_effective_window_id(admin_override=False)
        for row in rows:
            typed_id = str(row.get('student_id', '')).strip()
            profile = _find_student_profile_for_exam_id(typed_id, exam_entry) if typed_id else None
            if not profile:
                continue
            name, year, term, code = _exam_row_target(profile, exam_entry)
            home = _find_rsession(entry_window_id, name, year, term)
            if not home:
                continue
            for mark in RMark.query.join(RStudent, RStudent.id == RMark.student_id).join(
                RSubject, RSubject.id == RMark.subject_id
            ).filter(
                RStudent.session_id == home.id, RStudent.student_id == profile.student_id,
                RSubject.session_id == home.id, RSubject.code == code,
            ).all():
                r_marks[mark.id] = mark

        if not r_subject and not r_marks:
            # The result may not exist yet, which is fine.
            result['message'] = (
                f'No Result Management subject found for {exam_entry.course_code} '
                f'({exam_entry.academic_session} {exam_entry.year} {exam_entry.term})'
            )
            result['errors'].append(result['message'])
            return result
        
        # Clear marks based on section
        for r_mark in r_marks.values():
            updated = False
            if clear_part_a and r_mark.part_a is not None:
                r_mark.part_a = None
                updated = True
            if clear_part_b and r_mark.part_b is not None:
                r_mark.part_b = None
                updated = True
            
            if updated:
                result['marks_cleared'] += 1
        
        # Commit changes
        db.session.commit()
        
        result['success'] = True
        result['message'] = f'Successfully cleared marks: {result["marks_cleared"]} marks cleared'
        
        
    except Exception as e:
        db.session.rollback()
        _, public_text = report_exception(e, 'Could not clear marks in Result Management.')
        result['message'] = public_text
        result['errors'].append(public_text)
        
    
    return result

def sync_exam_marks_to_result_management(exam_entry_id):
    """
    Automatically sync Part A and Part B marks from Exam Paper Evaluation to Result Management.
    This function is called when a scrutinizer marks an exam entry as complete.
    
    Args:
        exam_entry_id: The ID of the ExamPaperEvaluation entry
        
    Returns:
        dict: {'success': bool, 'message': str, 'session_created': bool, 'subject_created': bool, 
               'students_created': int, 'marks_updated': int, 'errors': list}
    """
    
    result = {
        'success': False,
        'message': '',
        'session_created': False,
        'subject_created': False,
        'students_created': 0,
        'marks_updated': 0,
        'errors': []
    }
    
    try:
        # Get the exam entry
        exam_entry = get_for_window(ExamPaperEvaluation, exam_entry_id)
        
        if not exam_entry:
            result['message'] = f'Exam entry {exam_entry_id} not found'
            result['errors'].append(result['message'])
            return result

        if getattr(exam_entry, 'is_external_subject', False):
            result['message'] = 'External subject entries are not synced to Result Management'
            result['success'] = True
            return result
        
        # Validate required fields
        if not exam_entry.academic_session or not exam_entry.term:
            result['message'] = 'Exam entry missing required fields (academic_session, term)'
            result['errors'].append(result['message'])
            return result
        
        if not exam_entry.marks_data:
            result['message'] = 'Exam entry has no marks data'
            result['errors'].append(result['message'])
            return result
        
        # Step 3: Parse marks_data JSON
        try:
            exam_marks = json.loads(exam_entry.marks_data)
            questions = exam_marks.get('questions', [])
            rows = exam_marks.get('rows', [])
            
        except json.JSONDecodeError as e:
            result['message'] = 'Could not read the saved marks data.'
            result['errors'].append(result['message'])
            return result
        
        if not rows:
            result['message'] = 'No student rows found in marks_data'
            result['errors'].append(result['message'])
            return result
        
        # Each student's marks go to the semester they are running in. For a retake student
        # that is not the semester of the course, so results are opened only when needed.
        places = {}
        profiles = {}
        entry_window_id = exam_entry.window_id or get_effective_window_id(admin_override=False)
        for row in rows:
            typed_id = str(row.get('student_id', '')).strip()
            if not typed_id or typed_id in profiles:
                continue
            profile = _find_student_profile_for_exam_id(typed_id, exam_entry)
            target = _exam_row_target(profile, exam_entry)
            profiles[typed_id] = (profile, target)
            if target in places:
                continue
            name, year, term, code = target
            r_session = _find_rsession(entry_window_id, name, year, term)
            if not r_session:
                r_session = RSession(
                    name=name, year=year, term=term,
                    batch=exam_entry.batch if (year, term) == (exam_entry.year, exam_entry.term) else None,
                    curriculum_id=None,  # Can be set later by Head of Discipline
                    is_archived=False
                )
                stamp_window_id(r_session, window_id=exam_entry.window_id)
                db.session.add(r_session)
                db.session.flush()
                result['session_created'] = True
                current_app.logger.info(f'Auto-created RSession: {name} - Year {year} - Term {term}')
            r_subject = RSubject.query.filter_by(code=code, session_id=r_session.id).first()
            if not r_subject:
                course = Course.query.filter_by(course_code=code).first()
                dissertation_type = None
                if course and course.course_type == 'Dissertation Proposal (PG)':
                    dissertation_type = 'Type1'
                elif course and course.course_type == 'Dissertation Defence (PG)':
                    dissertation_type = 'Type2'
                r_subject = RSubject(
                    code=code,
                    name=course.course_name if course and code != exam_entry.course_code else exam_entry.course_name,
                    credit=course.credit if course else 3.0,
                    subject_type=_determine_subject_type(course) if course else 'Theory',
                    dissertation_type=dissertation_type,
                    session_id=r_session.id
                )
                db.session.add(r_subject)
                db.session.flush()
                result['subject_created'] = True
                current_app.logger.info(f'Auto-created RSubject: {r_subject.code} - {r_subject.name}')
            places[target] = (r_session, r_subject)
            if (year, term, code) != (exam_entry.year, exam_entry.term, exam_entry.course_code):
                # Bring marks saved under the course's own semester before adding the new ones.
                _prepare_result_students(r_session)

        # Step 4: Process each student row
        for row_idx, row in enumerate(rows):
            try:
                student_id_str = str(row.get('student_id', '')).strip()
                if not student_id_str:
                    # Skip rows without student_id
                    continue

                # The sheet may omit the PG prefix; use the registered student's full ID.
                student_profile, target = profiles[student_id_str]
                r_session, r_subject = places[target]
                if student_profile:
                    student_id_str = student_profile.student_id
                
                
                # Find or create RStudent
                r_student = RStudent.query.filter_by(
                    student_id=student_id_str,
                    session_id=r_session.id
                ).first()
                
                if not r_student:
                    # Try to get student name from Student model
                    student_name = 'Unknown Student'
                    if student_profile:
                        student_name = student_profile.name
                    
                    r_student = RStudent(
                        student_id=student_id_str,
                        name=student_name,
                        session_id=r_session.id,
                        year=r_session.year,
                        discipline=exam_entry.discipline,
                        school=exam_entry.school
                    )
                    db.session.add(r_student)
                    db.session.flush()  # Get the ID
                    result['students_created'] += 1
                
                # Find or create RMark
                r_mark = RMark.query.filter_by(
                    student_id=r_student.id,
                    subject_id=r_subject.id
                ).first()
                
                if not r_mark:
                    r_mark = RMark(
                        student_id=r_student.id,
                        subject_id=r_subject.id
                    )
                    db.session.add(r_mark)
                
                # Extract Part A and Part B marks (reuse logic from refresh_marks)
                marks_dict = row.get('marks', {})
                section_a_found = False
                section_b_found = False
                
                # A single-part entry supplies its scrutiny total; the other part stays untouched.
                part_field = _exam_entry_part_field(exam_entry)
                section_field_assigned = part_field is not None
                if part_field:
                    scrutiny_total = _scrutiny_row_total(row)
                    if scrutiny_total is not None:
                        setattr(r_mark, part_field, scrutiny_total)

                # Check question labels for Section A/B (ONLY if section field didn't assign anything)
                # CRITICAL: Skip this entire section if section field already assigned Part A or Part B
                if not section_field_assigned:
                    for question in questions:
                        question_label = question.get('label', '').lower()
                        
                        if ('section a' in question_label or 'part a' in question_label) and not section_a_found:
                            question_marks = marks_dict.get(question.get('label', ''), {})
                            if isinstance(question_marks, dict):
                                section_a_total = sum(float(v) for k, v in question_marks.items() if v and str(v).strip())
                                if section_a_total > 0:
                                    r_mark.part_a = section_a_total
                                    section_a_found = True
                            elif isinstance(question_marks, (int, float)):
                                r_mark.part_a = float(question_marks)
                                section_a_found = True
                        
                        elif ('section b' in question_label or 'part b' in question_label) and not section_b_found:
                            question_marks = marks_dict.get(question.get('label', ''), {})
                            if isinstance(question_marks, dict):
                                section_b_total = sum(float(v) for k, v in question_marks.items() if v and str(v).strip())
                                if section_b_total > 0:
                                    r_mark.part_b = section_b_total
                                    section_b_found = True
                            elif isinstance(question_marks, (int, float)):
                                r_mark.part_b = float(question_marks)
                                section_b_found = True

                # Alternative patterns (only if section field didn't assign anything)
                # Skip if section field already assigned Part A or Part B
                if not section_field_assigned and (not section_a_found or not section_b_found):
                    for question_label, question_data in marks_dict.items():
                        q_label_lower = question_label.lower()
                        
                        if not section_a_found and ('section a' in q_label_lower or 'part a' in q_label_lower or 'a)' in q_label_lower):
                            if isinstance(question_data, dict):
                                section_a_total = sum(float(v) for k, v in question_data.items() if v and str(v).strip())
                                if section_a_total > 0:
                                    r_mark.part_a = section_a_total
                                    section_a_found = True
                            elif isinstance(question_data, (int, float, str)):
                                try:
                                    val = float(question_data)
                                    if val > 0:
                                        r_mark.part_a = val
                                        section_a_found = True
                                except (ValueError, TypeError):
                                    pass
                        
                        if not section_b_found and ('section b' in q_label_lower or 'part b' in q_label_lower or 'b)' in q_label_lower):
                            if isinstance(question_data, dict):
                                section_b_total = sum(float(v) for k, v in question_data.items() if v and str(v).strip())
                                if section_b_total > 0:
                                    r_mark.part_b = section_b_total
                                    section_b_found = True
                            elif isinstance(question_data, (int, float, str)):
                                try:
                                    val = float(question_data)
                                    if val > 0:
                                        r_mark.part_b = val
                                        section_b_found = True
                                except (ValueError, TypeError):
                                    pass
                
                # If no sections found, try alternative strategies
                # IMPORTANT: Only execute if section field didn't assign anything
                # If section field assigned Part A or Part B, don't use fallback strategies
                
                
                if not section_field_assigned and not section_a_found and not section_b_found:
                    # Strategy 1: If 2 questions, split total equally
                    if len(questions) == 2:
                        total_marks_str = row.get('total', '')
                        if total_marks_str:
                            try:
                                total = float(total_marks_str)
                                r_mark.part_a = total / 2
                                r_mark.part_b = total / 2
                                section_a_found = True
                                section_b_found = True
                            except (ValueError, TypeError):
                                pass
                    # Strategy 2: If 4 questions, assume Questions 1-2 = Part A, Questions 3-4 = Part B
                    elif len(questions) == 4:
                        try:
                            part_a_total = 0.0
                            part_b_total = 0.0
                            
                            # Sum Questions 1 and 2 for Part A
                            for i in [0, 1]:
                                if i < len(questions):
                                    q_label = questions[i].get('label', '')
                                    q_marks = marks_dict.get(q_label, {})
                                    if isinstance(q_marks, dict):
                                        # Sum all parts of this question
                                        for part_key, part_value in q_marks.items():
                                            try:
                                                val = float(part_value) if part_value and str(part_value).strip() else 0.0
                                                part_a_total += val
                                            except (ValueError, TypeError):
                                                pass
                                    elif isinstance(q_marks, (int, float, str)):
                                        try:
                                            val = float(q_marks) if q_marks and str(q_marks).strip() else 0.0
                                            part_a_total += val
                                        except (ValueError, TypeError):
                                            pass
                            
                            # Sum Questions 3 and 4 for Part B
                            for i in [2, 3]:
                                if i < len(questions):
                                    q_label = questions[i].get('label', '')
                                    q_marks = marks_dict.get(q_label, {})
                                    if isinstance(q_marks, dict):
                                        # Sum all parts of this question
                                        for part_key, part_value in q_marks.items():
                                            try:
                                                val = float(part_value) if part_value and str(part_value).strip() else 0.0
                                                part_b_total += val
                                            except (ValueError, TypeError):
                                                pass
                                    elif isinstance(q_marks, (int, float, str)):
                                        try:
                                            val = float(q_marks) if q_marks and str(q_marks).strip() else 0.0
                                            part_b_total += val
                                        except (ValueError, TypeError):
                                            pass
                            
                            if part_a_total > 0:
                                r_mark.part_a = part_a_total
                                section_a_found = True
                            if part_b_total > 0:
                                r_mark.part_b = part_b_total
                                section_b_found = True
                        except Exception as e:
                            current_app.logger.error(f'Error in 4-question split strategy: {str(e)}', exc_info=True)
                
                # Note: ExamPaperEvaluation.section field is informational
                # We sync both Part A and Part B marks regardless of section field
                # The section field might indicate which part this entry represents,
                # but we still sync all available marks
                
                
                result['marks_updated'] += 1
                _round_theory_component_marks(r_mark)
                
            except Exception as e:
                current_app.logger.error(
                    'Error processing student row %s: %s',
                    row.get('student_id', 'unknown'),
                    e,
                    exc_info=True,
                )
                result['errors'].append(
                    f'Could not sync marks for student {row.get("student_id", "unknown")}.'
                )
                continue
        
        # Commit all changes
        db.session.commit()
        
        
        result['success'] = True
        result['message'] = f'Successfully synced marks: {result["marks_updated"]} marks updated'
        if result['session_created']:
            result['message'] += f', session created'
        if result['subject_created']:
            result['message'] += f', subject created'
        if result['students_created'] > 0:
            result['message'] += f', {result["students_created"]} students created'
        
        current_app.logger.info(f'Sync completed for exam_entry {exam_entry_id}: {result["message"]}')
        
    except Exception as e:
        db.session.rollback()
        _, public_text = report_exception(e, 'Could not sync exam marks to Result Management.')
        result['message'] = public_text
        result['errors'].append(public_text)
    
    return result

@result_management_bp.route('/add_marks/<int:session_id>', methods=['GET', 'POST'])
@login_required
def add_marks(session_id):
    session = _get_rsession_or_404(session_id)
    if not _can_access_session(session):
        flash('You do not have access to this session.', 'danger')
        return redirect(url_for('result_management.index'))
    _prepare_result_students(session)
    
    # Get all subjects for this session, ordered by code for consistent display
    subjects = RSubject.query.filter_by(session_id=session_id).order_by(RSubject.code).all()
    current_app.logger.info(f'Result Management: Found {len(subjects)} subjects for session {session_id} ({session.name})')
    
    selected_subject_id = request.args.get('subject_id', type=int)
    selected_subject = (
        _get_rsubject_or_404(selected_subject_id, session_id=session_id)
        if selected_subject_id else None
    )
    
    if selected_subject:
        current_app.logger.info(f'Result Management: Selected subject {selected_subject.code} ({selected_subject.name}) for session {session_id}')

    # Only show students who are registered for the selected subject in Course Management
    if selected_subject:
        try:
            from blueprints.course_management.models import StudentCourseRegistration
            from blueprints.student_management.models import Student as StudentProfile
            
            # Get all RStudents in this session
            all_rstudents = RStudent.query.filter_by(session_id=session_id).all()
            student_id_to_rstudent_id = {rs.student_id: rs.id for rs in all_rstudents}
            
            # Get Student profiles for these student_ids
            student_profiles = StudentProfile.query.filter(
                StudentProfile.student_id.in_(student_id_to_rstudent_id.keys())
            ).all()
            student_profile_id_to_rstudent_id = {
                profile.id: student_id_to_rstudent_id.get(profile.student_id)
                for profile in student_profiles
                if profile.student_id in student_id_to_rstudent_id
            }
            
            # Find registered students from Course Management
            # Only show students who have finalized registration for this specific course
            if not student_profile_id_to_rstudent_id:
                # No student profiles found - cannot match registrations
                current_app.logger.warning(f'No student profiles found for session {session_id}. Cannot load registered students.')
                students = []
            else:
                # Strict original-course scope for marks entry.
                course_filters = _build_original_course_registration_filters(
                    student_profile_id_to_rstudent_id.keys(),
                    selected_subject.code,
                    session_name=session.name,
                    year=session.year,
                    term=session.term,
                    statuses=['finalized', 'pending', 'archived'],
                    result_session=session,
                )

                registered_regs = StudentCourseRegistration.query.filter(*course_filters).all()
                current_app.logger.debug(
                    'Strict registration match for add_marks '
                    f'(session={session.name}, year={session.year}, term={session.term}, code={selected_subject.code}): '
                    f'{len(registered_regs)} registrations found'
                )
                
                # Map registration student_id (Student profile ID) back to RStudent.id
                registered_rstudent_ids = set()
                for reg in registered_regs:
                    rstudent_id = student_profile_id_to_rstudent_id.get(reg.student_id)
                    if rstudent_id:
                        registered_rstudent_ids.add(rstudent_id)
                    else:
                        current_app.logger.warning(f'Registration found but RStudent mapping failed: reg.student_id={reg.student_id}, course_code={reg.course_code}')
                
                if registered_rstudent_ids:
                    students = RStudent.query.filter(RStudent.id.in_(registered_rstudent_ids)).order_by(RStudent.student_id).all()
                    current_app.logger.info(f'Loaded {len(students)} registered students for subject {selected_subject.code}')
                else:
                    # No registered students found for this subject
                    current_app.logger.warning(f'No registered students found for subject {selected_subject.code} (code={selected_subject.code}, session={session.name}/{session.year}/{session.term})')
                    students = []
        except Exception as e:
            current_app.logger.error(f'Error loading registered students: {str(e)}', exc_info=True)
            # Fallback to empty list if error
            students = []
    else:
        # No subject selected - show empty list (subject must be selected)
        students = []
        current_app.logger.debug(f'Result Management: No subject selected, students list is empty')
    
    current_app.logger.info(f'Result Management: Loaded {len(students)} students for subject {selected_subject.code if selected_subject else "N/A"}')
    
    marks_data = {}
    registrations_data = {} # To store retake status from Course Management
    if selected_subject:
        # Get retake status from Course Management's StudentCourseRegistration
        try:
            from blueprints.course_management.models import StudentCourseRegistration
            from blueprints.student_management.models import Student as StudentProfile
            
            # Get all RStudents in this session
            all_rstudents = RStudent.query.filter_by(session_id=session_id).all()
            student_id_to_rstudent_id = {rs.student_id: rs.id for rs in all_rstudents}
            
            # Get Student profiles
            student_profiles = StudentProfile.query.filter(
                StudentProfile.student_id.in_(student_id_to_rstudent_id.keys())
            ).all()
            student_profile_id_to_rstudent_id = {
                profile.id: student_id_to_rstudent_id.get(profile.student_id)
                for profile in student_profiles
                if profile.student_id in student_id_to_rstudent_id
            }
            
            # Strict original-course scope for retake flags in marks UI.
            course_filters = _build_original_course_registration_filters(
                student_profile_id_to_rstudent_id.keys(),
                selected_subject.code,
                session_name=session.name,
                year=session.year,
                term=session.term,
                statuses=['finalized'],
                result_session=session,
            )
            
            registered_regs = StudentCourseRegistration.query.filter(*course_filters).all()
            
            # Build registrations_data mapping RStudent.id to registration info
            for reg in registered_regs:
                rstudent_id = student_profile_id_to_rstudent_id.get(reg.student_id)
                if rstudent_id:
                    remark_text = (reg.remark or '').strip().lower()
                    is_retake = remark_text in {'retake', 're-retake', 're retake', 'reretake'}
                    registrations_data[rstudent_id] = {
                        'is_retake': is_retake,
                        'remark': reg.remark
                    }
        except Exception as e:
            current_app.logger.error(f'Error loading registration data: {str(e)}', exc_info=True)
        
        current_app.logger.debug(f'Result Management: Processing {len(students)} students for auto-populate')
        part_totals = _scrutinized_part_totals(session, selected_subject)
        
        for student in students:
            mark = RMark.query.filter_by(student_id=student.id, subject_id=selected_subject.id).first()
            
            # If mark doesn't exist, try to auto-populate from Class Management
            if not mark:
                current_app.logger.debug(f'Result Management: No existing mark found for student {student.student_id}, attempting auto-populate')
                try:
                    from blueprints.class_management.models import Session, ClassStudent, ClassAttendance
                    
                    # Find matching session in Class Management by course code
                    # Try multiple strategies to find the session
                    class_session = None
                    
                    # Strategy 1: Exact match (course_code + year + term + academic_session)
                    if session.year and session.term and session.name:
                        class_session = _class_session_query_for_result(
                            session,
                            course_code=selected_subject.code,
                            year=session.year,
                            term=session.term,
                            academic_session=session.name,
                        ).first()
                        if class_session:
                            current_app.logger.debug(f'Found class_session (exact match) for {selected_subject.code}')
                    
                    # Strategy 2: Partial match (course_code + year + term)
                    if not class_session and session.year and session.term:
                        class_session = _class_session_query_for_result(
                            session,
                            course_code=selected_subject.code,
                            year=session.year,
                            term=session.term,
                        ).first()
                        if class_session:
                            current_app.logger.debug(f'Found class_session (year+term match) for {selected_subject.code}')
                    
                    # Strategy 3: Fallback (course_code only, most recent)
                    if not class_session:
                        class_session = _class_session_query_for_result(
                            session,
                            course_code=selected_subject.code,
                        ).order_by(ClassSession.created_at.desc()).first()
                        if class_session:
                            current_app.logger.debug(f'Found class_session (course_code only) for {selected_subject.code}')
                    
                    if class_session:
                        # Find student in Class Management
                        class_student = ClassStudent.query.filter_by(
                            session_id=class_session.id,
                            student_id=student.student_id
                        ).first()
                        
                        if class_student:
                            # Create new RMark and auto-populate from Class Management
                            mark = RMark(student_id=student.id, subject_id=selected_subject.id)
                            _populate_class_management_marks(
                                mark, student, selected_subject, session, refresh=False
                            )
                            
                            # Get Section A and B marks from Exam Paper Evaluation
                            try:
                                import json
                                
                                # Find Exam Paper Evaluation entry for this course (window + session scoped)
                                exam_entry = _find_exam_entry_for_result_subject(session, selected_subject)
                                
                                if exam_entry and exam_entry.marks_data and not _exam_entry_part_field(exam_entry):
                                    try:
                                        exam_marks = json.loads(exam_entry.marks_data)
                                        questions = exam_marks.get('questions', [])
                                        rows = exam_marks.get('rows', [])
                                        
                                        # Find student's marks in exam data
                                        student_row = None
                                        for row in rows:
                                            row_student_id = str(row.get('student_id', '')).strip()
                                            row_code = str(row.get('code', '')).strip()
                                            student_id_str = str(student.student_id).strip()
                                            
                                            if row_student_id == student_id_str or row_code == student_id_str:
                                                student_row = row
                                                break
                                        
                                        if student_row:
                                            marks_dict = student_row.get('marks', {})
                                            
                                            # Look for Section A and B in question labels
                                            section_a_found = False
                                            section_b_found = False
                                            
                                            # First, check question labels for Section A/B
                                            for question in questions:
                                                question_label = question.get('label', '').lower()
                                                
                                                if ('section a' in question_label or 'part a' in question_label) and not section_a_found:
                                                    # Get marks for this question
                                                    question_marks = marks_dict.get(question.get('label', ''), {})
                                                    if isinstance(question_marks, dict):
                                                        # Sum all parts
                                                        section_a_total = 0
                                                        for part_label, part_mark in question_marks.items():
                                                            try:
                                                                if part_mark and str(part_mark).strip():
                                                                    section_a_total += float(part_mark)
                                                            except (ValueError, TypeError):
                                                                pass
                                                        if section_a_total > 0:
                                                            mark.part_a = section_a_total
                                                            section_a_found = True
                                                    elif isinstance(question_marks, (int, float)):
                                                        mark.part_a = float(question_marks)
                                                        section_a_found = True
                                                
                                                elif ('section b' in question_label or 'part b' in question_label) and not section_b_found:
                                                    # Get marks for this question
                                                    question_marks = marks_dict.get(question.get('label', ''), {})
                                                    if isinstance(question_marks, dict):
                                                        # Sum all parts
                                                        section_b_total = 0
                                                        for part_label, part_mark in question_marks.items():
                                                            try:
                                                                if part_mark and str(part_mark).strip():
                                                                    section_b_total += float(part_mark)
                                                            except (ValueError, TypeError):
                                                                pass
                                                        if section_b_total > 0:
                                                            mark.part_b = section_b_total
                                                            section_b_found = True
                                                    elif isinstance(question_marks, (int, float)):
                                                        mark.part_b = float(question_marks)
                                                        section_b_found = True
                                            
                                            # If still not found, try alternative patterns
                                            if not section_a_found or not section_b_found:
                                                for question_label, question_data in marks_dict.items():
                                                    q_label_lower = question_label.lower()
                                                    
                                                    if not section_a_found and ('section a' in q_label_lower or 'part a' in q_label_lower or 'a)' in q_label_lower):
                                                        if isinstance(question_data, dict):
                                                            section_a_total = sum(float(v) for k, v in question_data.items() if v and str(v).strip())
                                                            if section_a_total > 0:
                                                                mark.part_a = section_a_total
                                                                section_a_found = True
                                                        elif isinstance(question_data, (int, float, str)):
                                                            try:
                                                                val = float(question_data)
                                                                if val > 0:
                                                                    mark.part_a = val
                                                                    section_a_found = True
                                                            except (ValueError, TypeError):
                                                                pass
                                                    
                                                    if not section_b_found and ('section b' in q_label_lower or 'part b' in q_label_lower or 'b)' in q_label_lower):
                                                        if isinstance(question_data, dict):
                                                            section_b_total = sum(float(v) for k, v in question_data.items() if v and str(v).strip())
                                                            if section_b_total > 0:
                                                                mark.part_b = section_b_total
                                                                section_b_found = True
                                                        elif isinstance(question_data, (int, float, str)):
                                                            try:
                                                                val = float(question_data)
                                                                if val > 0:
                                                                    mark.part_b = val
                                                                    section_b_found = True
                                                            except (ValueError, TypeError):
                                                                pass
                                            
                                            # If we have total but not individual sections, and there are exactly 2 questions, split them
                                            if not section_a_found and not section_b_found and len(questions) == 2:
                                                total_marks_str = student_row.get('total', '')
                                                if total_marks_str:
                                                    try:
                                                        total = float(total_marks_str)
                                                        # Split 50-50 between two questions
                                                        mark.part_a = total / 2
                                                        mark.part_b = total / 2
                                                    except (ValueError, TypeError):
                                                        pass
                                            
                                    except json.JSONDecodeError as e:
                                        current_app.logger.error(f"Error parsing exam marks JSON: {e}", exc_info=True)
                                    except Exception as e:
                                        current_app.logger.error(f"Error processing exam marks: {e}", exc_info=True)
                            except Exception as e:
                                current_app.logger.error(f"Error fetching exam marks: {e}", exc_info=True)
                            
                            # Save the auto-populated mark
                            if selected_subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
                                _apply_scrutinized_part_totals(mark, student, part_totals)
                                _round_theory_component_marks(mark)
                            db.session.add(mark)
                            db.session.commit()
                        else:
                            # class_student not found - still try robust class-management import
                            mark = RMark(student_id=student.id, subject_id=selected_subject.id)
                            _populate_class_management_marks(
                                mark, student, selected_subject, session, refresh=False
                            )
                            
                            # Import exam marks (Part A/B) even if class_student not found
                            try:
                                import json
                                
                                exam_entry = _find_exam_entry_for_result_subject(session, selected_subject)
                                
                                if exam_entry and exam_entry.marks_data and not _exam_entry_part_field(exam_entry):
                                    try:
                                        exam_marks = json.loads(exam_entry.marks_data)
                                        rows = exam_marks.get('rows', [])
                                        
                                        student_row = None
                                        for row in rows:
                                            row_student_id = str(row.get('student_id', '')).strip()
                                            row_code = str(row.get('code', '')).strip()
                                            student_id_str = str(student.student_id).strip()
                                            
                                            if row_student_id == student_id_str or row_code == student_id_str:
                                                student_row = row
                                                break
                                        
                                        if student_row:
                                            # Import Part A and B from exam marks (same logic as above)
                                            marks_dict = student_row.get('marks', {})
                                            questions = exam_marks.get('questions', [])
                                            section_a_found = False
                                            section_b_found = False
                                            
                                            for question in questions:
                                                question_label = question.get('label', '').lower()
                                                question_marks = marks_dict.get(question.get('label', ''), {})
                                                
                                                if ('section a' in question_label or 'part a' in question_label) and not section_a_found:
                                                    if isinstance(question_marks, dict):
                                                        section_a_total = sum(float(v) for k, v in question_marks.items() if v and str(v).strip())
                                                        if section_a_total > 0:
                                                            mark.part_a = section_a_total
                                                            section_a_found = True
                                                    elif isinstance(question_marks, (int, float)):
                                                        mark.part_a = float(question_marks)
                                                        section_a_found = True
                                                
                                                elif ('section b' in question_label or 'part b' in question_label) and not section_b_found:
                                                    if isinstance(question_marks, dict):
                                                        section_b_total = sum(float(v) for k, v in question_marks.items() if v and str(v).strip())
                                                        if section_b_total > 0:
                                                            mark.part_b = section_b_total
                                                            section_b_found = True
                                                    elif isinstance(question_marks, (int, float)):
                                                        mark.part_b = float(question_marks)
                                                        section_b_found = True
                                    except Exception as e:
                                        current_app.logger.debug(f"Error importing exam marks for student {student.student_id}: {e}")
                            except Exception as e:
                                current_app.logger.debug(f"Error fetching exam marks for student {student.student_id}: {e}")
                            
                            # Save the mark even if no data was imported
                            if selected_subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
                                _apply_scrutinized_part_totals(mark, student, part_totals)
                                _round_theory_component_marks(mark)
                            db.session.add(mark)
                            db.session.commit()
                            current_app.logger.debug(f'Created mark for student {student.student_id} (class_student not found)')
                    else:
                        # class_session not found - create empty mark and try robust import
                        mark = RMark(student_id=student.id, subject_id=selected_subject.id)
                        _populate_class_management_marks(
                            mark, student, selected_subject, session, refresh=False
                        )
                        
                        if selected_subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
                            _apply_scrutinized_part_totals(mark, student, part_totals)
                            _round_theory_component_marks(mark)
                        db.session.add(mark)
                        db.session.commit()
                        current_app.logger.debug(f'Created mark for student {student.student_id} (class_session not found)')
                            
                except Exception as e:
                    current_app.logger.error(f"Error auto-populating marks from Class Management: {e}", exc_info=True)
                    # Continue without auto-population if there's an error
                    # Create empty mark so student still shows in the list
                    try:
                        mark = RMark(student_id=student.id, subject_id=selected_subject.id)
                        db.session.add(mark)
                        db.session.commit()
                    except Exception as create_error:
                        current_app.logger.error(f"Error creating empty mark: {create_error}", exc_info=True)
                        mark = None
            else:
                if mark and _populate_class_management_marks(
                    mark, student, selected_subject, session, refresh=False
                ):
                    db.session.commit()
            
            # Add mark to marks_data (even if None) to ensure all registered students are shown
            # Template will handle None marks by showing empty input fields
            if mark and selected_subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
                _round_theory_component_marks(mark)
            marks_data[student.id] = mark
            # registrations_data is already populated above from StudentCourseRegistration

    if request.method == 'POST':
        subject_id = request.form.get('subject_id', type=int)
        if not subject_id:
            flash('Please select a subject.', 'danger')
            return redirect(url_for('result_management.add_marks', session_id=session_id))

        subject = _get_rsubject_or_404(subject_id, session_id=session_id)

        retake_map = _load_course_management_retake_map(session, subject.code, students)

        before_marks = {}
        try:
            from utils.audit import snapshot_result_marks_by_student, write_row_changes
            before_marks = snapshot_result_marks_by_student(students, subject.id, RMark)
        except Exception:
            before_marks = {}

        for student in students:
            existing_mark = RMark.query.filter_by(student_id=student.id, subject_id=subject.id).first()
            if existing_mark is None:
                existing_mark = RMark(student_id=student.id, subject_id=subject.id)
                db.session.add(existing_mark)
            
            # Match Marks UI: retake comes from Course Management registration remarks.
            is_retake = _resolve_is_retake(session, subject, student.id, retake_map)
            existing_mark.is_retake = is_retake

            total_marks = 0
            if subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
                attendance = request.form.get(f'attendance_{student.id}')
                continuous_assessment = request.form.get(f'continuous_assessment_{student.id}')
                part_a = request.form.get(f'part_a_{student.id}')
                part_b = request.form.get(f'part_b_{student.id}')
                
                if attendance:
                    existing_mark.attendance = float(attendance)
                    existing_mark.attendance_manual = True
                else:
                    existing_mark.attendance = None
                existing_mark.continuous_assessment = float(continuous_assessment) if continuous_assessment else None
                existing_mark.part_a = float(part_a) if part_a else None
                existing_mark.part_b = float(part_b) if part_b else None
                _round_theory_component_marks(existing_mark)
                
                total_marks = sum(filter(None, [existing_mark.attendance, existing_mark.continuous_assessment, existing_mark.part_a, existing_mark.part_b]))
            
            elif subject.subject_type == 'Sessional':
                attendance = request.form.get(f'attendance_{student.id}')
                sessional_report = request.form.get(f'sessional_report_{student.id}')
                sessional_viva = request.form.get(f'sessional_viva_{student.id}')

                if attendance:
                    existing_mark.attendance = float(attendance)
                    existing_mark.attendance_manual = True
                else:
                    existing_mark.attendance = None
                existing_mark.sessional_report = float(sessional_report) if sessional_report else None
                existing_mark.sessional_viva = float(sessional_viva) if sessional_viva else None

                total_marks = sum(filter(None, [existing_mark.attendance, existing_mark.sessional_report, existing_mark.sessional_viva]))
            
            elif subject.subject_type in ('Thesis (UG)', 'Thesis I (UG)', 'Thesis II (UG)'):
                # Contact (10), Thesis Evaluation (60), Presentation (30)
                attendance = request.form.get(f'attendance_{student.id}')  # Contact uses attendance field
                thesis_evaluation = request.form.get(f'thesis_evaluation_{student.id}')
                presentation = request.form.get(f'presentation_{student.id}')
                
                if attendance:
                    existing_mark.attendance = float(attendance)
                    existing_mark.attendance_manual = True
                else:
                    existing_mark.attendance = None
                existing_mark.thesis_evaluation = float(thesis_evaluation) if thesis_evaluation else None
                existing_mark.presentation = float(presentation) if presentation else None
                
                total_marks = sum(filter(None, [existing_mark.attendance, existing_mark.thesis_evaluation, existing_mark.presentation]))

            elif subject.subject_type == 'Dissertation':
                if subject.dissertation_type == 'Type1':
                    # Dissertation Proposal (PG): Supervisor Assessment (30), Proposal Presentation (70)
                    supervisor_assessment = request.form.get(f'supervisor_assessment_{student.id}')
                    proposal_presentation = request.form.get(f'proposal_presentation_{student.id}')
                    
                    existing_mark.supervisor_assessment = float(supervisor_assessment) if supervisor_assessment else None
                    existing_mark.proposal_presentation = float(proposal_presentation) if proposal_presentation else None
                    existing_mark.project_report = None
                    existing_mark.defense = None
                    
                    total_marks = sum(filter(None, [existing_mark.supervisor_assessment, existing_mark.proposal_presentation]))
                elif subject.dissertation_type == 'Type2':
                    # Dissertation Defence (PG): Supervisor Assessment (20), Project Report (50), Defense (30)
                    supervisor_assessment = request.form.get(f'supervisor_assessment_{student.id}')
                    project_report = request.form.get(f'project_report_{student.id}')
                    defense = request.form.get(f'defense_{student.id}')
                    
                    existing_mark.supervisor_assessment = float(supervisor_assessment) if supervisor_assessment else None
                    existing_mark.project_report = float(project_report) if project_report else None
                    existing_mark.defense = float(defense) if defense else None
                    existing_mark.proposal_presentation = None
                    
                    total_marks = sum(filter(None, [existing_mark.supervisor_assessment, existing_mark.project_report, existing_mark.defense]))
                else:
                    # Fallback for existing Dissertation subjects without type
                    supervisor_assessment = request.form.get(f'supervisor_assessment_{student.id}')
                    proposal_presentation = request.form.get(f'proposal_presentation_{student.id}')
                    project_report = request.form.get(f'project_report_{student.id}')
                    defense = request.form.get(f'defense_{student.id}')
                    
                    existing_mark.supervisor_assessment = float(supervisor_assessment) if supervisor_assessment else None
                    existing_mark.proposal_presentation = float(proposal_presentation) if proposal_presentation else None
                    existing_mark.project_report = float(project_report) if project_report else None
                    existing_mark.defense = float(defense) if defense else None

                    total_marks = sum(filter(None, [existing_mark.supervisor_assessment, existing_mark.proposal_presentation, existing_mark.project_report, existing_mark.defense]))
            
            elif subject.subject_type == 'Viva':
                viva = request.form.get(f'viva_{student.id}')
                existing_mark.viva = float(viva) if viva else None
                total_marks = existing_mark.viva or 0
            
            existing_mark.total_marks = total_marks
            existing_mark.grade_point, existing_mark.grade_letter = calculate_grade(total_marks, is_retake=is_retake)

        db.session.commit()
        try:
            from utils.audit import snapshot_result_marks_by_student, write_row_changes
            after_marks = snapshot_result_marks_by_student(students, subject.id, RMark)
            write_row_changes(
                'result.marks.save',
                'result_session',
                session_id,
                before_marks,
                after_marks,
                extra={'subject_id': subject.id, 'subject_code': subject.code},
            )
        except Exception:
            pass
        # Emit WebSocket event for live update
        try:
            from utils.websocket_events import emit_marks_update
            emit_marks_update(session_id, {
                'subject_id': subject.id,
                'updated_at': datetime.utcnow().isoformat()
            })
        except Exception as e:
            current_app.logger.warning(f'Failed to emit marks update event: {e}')
        flash(f'Marks for {subject.name} saved successfully!', 'success')
        return redirect(url_for('result_management.add_marks', session_id=session_id, subject_id=subject.id))

    return render_template('rm_add_marks.html', 
                           session=session, 
                           subjects=subjects,
                           students=students,
                           selected_subject=selected_subject,
                           marks_data=marks_data,
                           registrations_data=registrations_data)

@result_management_bp.route('/auto_save_marks/<int:session_id>', methods=['POST'])
@login_required
def auto_save_marks(session_id):
    """Auto-save marks via AJAX"""
    session = _get_rsession_or_404(session_id)
    if not _can_access_session(session):
        return jsonify({'success': False, 'message': 'You do not have access to this session.'}), 403
    
    try:
        data = request.get_json()
        subject_id = data.get('subject_id')
        if not subject_id:
            return jsonify({'success': False, 'message': 'Subject ID is required'}), 400
        
        subject = _get_rsubject_or_404(subject_id, session_id=session_id)
        
        # Get students for this subject (same logic as add_marks)
        from blueprints.course_management.models import StudentCourseRegistration
        from blueprints.student_management.models import Student as StudentProfile
        
        all_rstudents = RStudent.query.filter_by(session_id=session_id).all()
        student_id_to_rstudent_id = {rs.student_id: rs.id for rs in all_rstudents}
        
        student_profiles = StudentProfile.query.filter(
            StudentProfile.student_id.in_(student_id_to_rstudent_id.keys())
        ).all()
        student_profile_id_to_rstudent_id = {
            profile.id: student_id_to_rstudent_id.get(profile.student_id)
            for profile in student_profiles
            if profile.student_id in student_id_to_rstudent_id
        }
        
        if not student_profile_id_to_rstudent_id:
            return jsonify({'success': False, 'message': 'No students found'}), 400
        
        course_filters = [
            StudentCourseRegistration.student_id.in_(student_profile_id_to_rstudent_id.keys()),
            StudentCourseRegistration.course_code == subject.code,
            StudentCourseRegistration.status.in_(['finalized', 'pending', 'archived'])
        ]
        _append_registration_window_filter(course_filters, session=session)
        if session.name:
            course_filters.append(StudentCourseRegistration.academic_session == session.name)
        if session.year:
            course_filters.append(StudentCourseRegistration.year == session.year)
        if session.term:
            course_filters.append(StudentCourseRegistration.term == session.term)
        
        registered_regs = StudentCourseRegistration.query.filter(*course_filters).all()
        registered_rstudent_ids = set()
        for reg in registered_regs:
            rstudent_id = student_profile_id_to_rstudent_id.get(reg.student_id)
            if rstudent_id:
                registered_rstudent_ids.add(rstudent_id)
        
        students = RStudent.query.filter(RStudent.id.in_(registered_rstudent_ids)).all()
        student_id_map = {s.id: s for s in students}
        retake_map = _load_course_management_retake_map(session, subject.code, students)
        
        # Process marks from request
        marks_data = data.get('marks', {})
        updated_count = 0
        touched_students = []
        for sid_str in marks_data:
            try:
                sid = int(sid_str)
            except (TypeError, ValueError):
                continue
            student = student_id_map.get(sid)
            if student:
                touched_students.append(student)
        before_marks = {}
        try:
            from utils.audit import snapshot_result_marks_by_student, write_row_changes
            before_marks = snapshot_result_marks_by_student(touched_students, subject.id, RMark)
        except Exception:
            before_marks = {}
        
        for student_id_str, student_marks in marks_data.items():
            try:
                student_id = int(student_id_str)
                if student_id not in student_id_map:
                    continue
                
                student = student_id_map[student_id]
                existing_mark = RMark.query.filter_by(student_id=student.id, subject_id=subject.id).first()
                if existing_mark is None:
                    existing_mark = RMark(student_id=student.id, subject_id=subject.id)
                    db.session.add(existing_mark)
                
                is_retake = _resolve_is_retake(session, subject, student.id, retake_map)
                existing_mark.is_retake = is_retake
                
                total_marks = 0
                if subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
                    if student_marks.get('attendance'):
                        existing_mark.attendance = float(student_marks.get('attendance'))
                        existing_mark.attendance_manual = True
                    else:
                        existing_mark.attendance = None
                    existing_mark.continuous_assessment = float(student_marks.get('continuous_assessment')) if student_marks.get('continuous_assessment') else None
                    existing_mark.part_a = float(student_marks.get('part_a')) if student_marks.get('part_a') else None
                    existing_mark.part_b = float(student_marks.get('part_b')) if student_marks.get('part_b') else None
                    _round_theory_component_marks(existing_mark)
                    total_marks = sum(filter(None, [existing_mark.attendance, existing_mark.continuous_assessment, existing_mark.part_a, existing_mark.part_b]))
                
                elif subject.subject_type == 'Sessional':
                    if student_marks.get('attendance'):
                        existing_mark.attendance = float(student_marks.get('attendance'))
                        existing_mark.attendance_manual = True
                    else:
                        existing_mark.attendance = None
                    existing_mark.sessional_report = float(student_marks.get('sessional_report')) if student_marks.get('sessional_report') else None
                    existing_mark.sessional_viva = float(student_marks.get('sessional_viva')) if student_marks.get('sessional_viva') else None
                    total_marks = sum(filter(None, [existing_mark.attendance, existing_mark.sessional_report, existing_mark.sessional_viva]))
                
                elif subject.subject_type in ('Thesis (UG)', 'Thesis I (UG)', 'Thesis II (UG)'):
                    if student_marks.get('attendance'):
                        existing_mark.attendance = float(student_marks.get('attendance'))
                        existing_mark.attendance_manual = True
                    else:
                        existing_mark.attendance = None
                    existing_mark.thesis_evaluation = float(student_marks.get('thesis_evaluation')) if student_marks.get('thesis_evaluation') else None
                    existing_mark.presentation = float(student_marks.get('presentation')) if student_marks.get('presentation') else None
                    total_marks = sum(filter(None, [existing_mark.attendance, existing_mark.thesis_evaluation, existing_mark.presentation]))
                
                elif subject.subject_type == 'Dissertation':
                    if subject.dissertation_type == 'Type1':
                        existing_mark.supervisor_assessment = float(student_marks.get('supervisor_assessment')) if student_marks.get('supervisor_assessment') else None
                        existing_mark.proposal_presentation = float(student_marks.get('proposal_presentation')) if student_marks.get('proposal_presentation') else None
                        existing_mark.project_report = None
                        existing_mark.defense = None
                        total_marks = sum(filter(None, [existing_mark.supervisor_assessment, existing_mark.proposal_presentation]))
                    elif subject.dissertation_type == 'Type2':
                        existing_mark.supervisor_assessment = float(student_marks.get('supervisor_assessment')) if student_marks.get('supervisor_assessment') else None
                        existing_mark.project_report = float(student_marks.get('project_report')) if student_marks.get('project_report') else None
                        existing_mark.defense = float(student_marks.get('defense')) if student_marks.get('defense') else None
                        existing_mark.proposal_presentation = None
                        total_marks = sum(filter(None, [existing_mark.supervisor_assessment, existing_mark.project_report, existing_mark.defense]))
                    else:
                        # Fallback for existing Dissertation subjects without type
                        existing_mark.supervisor_assessment = float(student_marks.get('supervisor_assessment')) if student_marks.get('supervisor_assessment') else None
                        existing_mark.proposal_presentation = float(student_marks.get('proposal_presentation')) if student_marks.get('proposal_presentation') else None
                        existing_mark.project_report = float(student_marks.get('project_report')) if student_marks.get('project_report') else None
                        existing_mark.defense = float(student_marks.get('defense')) if student_marks.get('defense') else None
                        total_marks = sum(filter(None, [existing_mark.supervisor_assessment, existing_mark.proposal_presentation, existing_mark.project_report, existing_mark.defense]))
                
                elif subject.subject_type == 'Viva':
                    existing_mark.viva = float(student_marks.get('viva')) if student_marks.get('viva') else None
                    total_marks = existing_mark.viva or 0
                
                existing_mark.total_marks = total_marks
                existing_mark.grade_point, existing_mark.grade_letter = calculate_grade(total_marks, is_retake=is_retake)
                updated_count += 1
                
            except (ValueError, TypeError) as e:
                current_app.logger.error(f"Error processing marks for student {student_id_str}: {e}", exc_info=True)
                continue
        
        db.session.commit()
        if updated_count:
            try:
                from utils.audit import snapshot_result_marks_by_student, write_row_changes
                after_marks = snapshot_result_marks_by_student(touched_students, subject.id, RMark)
                write_row_changes(
                    'result.marks.autosave',
                    'result_session',
                    session_id,
                    before_marks,
                    after_marks,
                    extra={
                        'subject_id': subject.id,
                        'subject_code': subject.code,
                        'updated_count': updated_count,
                    },
                )
            except Exception:
                pass
        # Emit WebSocket event for live update
        try:
            from utils.websocket_events import emit_marks_update
            from datetime import datetime
            emit_marks_update(session_id, {
                'subject_id': subject_id,
                'updated_count': updated_count
            })
        except Exception as e:
            current_app.logger.warning(f'Failed to emit marks update event: {e}')
        return jsonify({
            'success': True,
            'message': f'Auto-saved marks for {updated_count} student(s)',
            'updated_count': updated_count
        })
        
    except HTTPException:
        raise
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"Error auto-saving marks: {e}", exc_info=True)
        return api_error(e, 'Could not auto-save marks.')

@result_management_bp.route('/view_results/<int:session_id>')
@login_required
def view_results(session_id):
    session = _get_rsession_or_404(session_id)
    if not _can_access_session(session):
        flash('You do not have access to this session.', 'danger')
        return redirect(url_for('result_management.index'))
    return render_template('rm_view_results.html', session=session)

@result_management_bp.route('/course_wise_result/<int:session_id>')
@login_required
def course_wise_result(session_id):
    session = _get_rsession_or_404(session_id)
    if not _can_access_session(session):
        flash('You do not have access to this session.', 'danger')
        return redirect(url_for('result_management.index'))
    _prepare_result_students(session)
    
    subjects = RSubject.query.filter_by(session_id=session_id).order_by(RSubject.code).all()
    selected_subject_id = request.args.get('subject_id', type=int)
    results = []
    selected_subject = None
    if selected_subject_id:
        selected_subject = _get_rsubject_or_404(selected_subject_id, session_id=session_id)
        
        # Check if marks exist for this subject
        marks_count = RMark.query.filter_by(subject_id=selected_subject_id).count()
        registrations_count = RCourseRegistration.query.filter_by(subject_id=selected_subject_id).count()
        
        # Define columns to select
        base_columns = [
            RStudent.student_id, RStudent.name, RMark.total_marks,
            RMark.grade_letter, RMark.grade_point, RMark.is_retake
        ]
        extra_columns = []
        if selected_subject:
            if selected_subject.subject_type in ['Theory', 'Theory (UG)', 'Theory (PG)']:
                extra_columns = [RMark.attendance, RMark.continuous_assessment, RMark.part_a, RMark.part_b]
            elif selected_subject.subject_type == 'Sessional':
                extra_columns = [RMark.attendance, RMark.sessional_report, RMark.sessional_viva]
            elif selected_subject.subject_type in ['Thesis (UG)', 'Thesis I (UG)', 'Thesis II (UG)']:
                extra_columns = [RMark.attendance, RMark.thesis_evaluation, RMark.presentation]
            elif selected_subject.subject_type == 'Dissertation':
                if selected_subject.dissertation_type == 'Type1':
                    extra_columns = [RMark.supervisor_assessment, RMark.proposal_presentation]
                else:  # Type2
                    extra_columns = [RMark.supervisor_assessment, RMark.project_report, RMark.defense]
            elif selected_subject.subject_type == 'Viva':
                extra_columns = [RMark.viva]
        all_columns = base_columns + extra_columns
        
        try:
            _sync_subject_marks_retake_grades(session, selected_subject)
            duplicate_ids = _hidden_rstudent_ids(session)

            # If registrations exist, use them. Otherwise, query marks directly (for backward compatibility)
            if registrations_count > 0:
                # Use outerjoin to include students who are registered even if they don't have marks yet
                results = db.session.query(*all_columns)\
                    .select_from(RStudent)\
                    .join(RCourseRegistration, (RCourseRegistration.student_id == RStudent.id) & (RCourseRegistration.subject_id == selected_subject_id))\
                    .outerjoin(RMark, (RMark.student_id == RStudent.id) & (RMark.subject_id == selected_subject_id))\
                    .filter(RStudent.session_id == session_id, RStudent.id.notin_(duplicate_ids))\
                    .order_by(RStudent.student_id).all()
            else:
                # No registrations found - query marks directly (marks exist but registrations don't)
                results = db.session.query(*all_columns)\
                    .select_from(RStudent)\
                    .join(RMark, (RMark.student_id == RStudent.id) & (RMark.subject_id == selected_subject_id))\
                    .filter(RStudent.session_id == session_id, RStudent.id.notin_(duplicate_ids))\
                    .order_by(RStudent.student_id).all()
        except Exception as e:
            current_app.logger.error(f'Error fetching course-wise results: {e}', exc_info=True)
            flash('Error loading results. Please try again.', 'danger')
            results = []
    return render_template('rm_course_wise_result.html',
                           session=session,
                           subjects=subjects,
                           selected_subject_id=selected_subject_id,
                           selected_subject=selected_subject,
                           results=results)

@result_management_bp.route('/student_wise_result/<int:session_id>')
@login_required
def student_wise_result(session_id):
    session = _get_rsession_or_404(session_id)
    if not _can_access_session(session):
        flash('You do not have access to this session.', 'danger')
        return redirect(url_for('result_management.index'))
    _prepare_result_students(session)
    students = _get_registered_students_for_session(session_id)

    selected_student_id = request.args.get('student_id', type=int)
    selected_student = None
    results = []
    term_assessment = {}

    if selected_student_id:
        selected_student = _get_rstudent_or_404(selected_student_id, session_id=session_id)
        if not _student_has_course_registrations(session_id, selected_student_id):
            flash('This student is not registered for any course in this session.', 'warning')
            return redirect(url_for('result_management.student_wise_result', session_id=session_id))
        
        try:
            _sync_student_marks_retake_grades(session, selected_student)
            results = _query_student_result_rows(session_id, selected_student_id)
        except Exception as e:
            current_app.logger.error(f'Error fetching student-wise results: {e}', exc_info=True)
            flash('Error loading results. Please try again.', 'danger')
            results = []

        if results:
            results, term_assessment = _process_student_result_rows(session, selected_student, results)
        
    return render_template('rm_student_wise_result.html',
                           session=session,
                           students=students,
                           selected_student_id=selected_student_id,
                           selected_student=selected_student,
                           results=results,
                           term_assessment=term_assessment)

@result_management_bp.route('/course_registration/<int:session_id>', methods=['GET', 'POST'])
@login_required
def course_registration(session_id):
    session = _get_rsession_or_404(session_id)
    if not _can_access_session(session):
        flash('You do not have access to this session.', 'danger')
        return redirect(url_for('result_management.index'))
    subjects = RSubject.query.filter_by(session_id=session_id).order_by(RSubject.code).all()
    students = RStudent.query.filter_by(session_id=session_id).order_by(RStudent.student_id).all()

    selected_subject_id = request.args.get('subject_id', type=int)
    selected_subject = (
        _get_rsubject_or_404(selected_subject_id, session_id=session_id)
        if selected_subject_id else None
    )

    registrations = {}
    auto_registered_student_ids = set()
    auto_retake_student_ids = set()
    if selected_subject:
        # Load existing registrations for the selected subject
        existing_regs = db.session.query(RCourseRegistration).filter_by(subject_id=selected_subject.id).all()
        for reg in existing_regs:
            registrations[reg.student_id] = reg

        # Auto-select students who registered the course in the Course Registration module
        student_number_to_result_id = {
            student.student_id: student.id
            for student in students
            if student.student_id
        }

        if student_number_to_result_id:
            student_profiles = StudentProfile.query.filter(
                StudentProfile.student_id.in_(student_number_to_result_id.keys())
            ).all()
            student_profile_id_to_result_id = {
                profile.id: student_number_to_result_id.get(profile.student_id)
                for profile in student_profiles
            }

            if student_profile_id_to_result_id:
                allowed_statuses = ['draft', 'pending', 'finalized']
                course_filters = _build_original_course_registration_filters(
                    student_profile_id_to_result_id.keys(),
                    selected_subject.code,
                    session_name=session.name,
                    year=session.year,
                    term=session.term,
                    statuses=allowed_statuses,
                    result_session=session,
                )
                auto_regs = StudentCourseRegistration.query.filter(
                    *course_filters
                ).all()

                for auto_reg in auto_regs:
                    result_student_id = student_profile_id_to_result_id.get(auto_reg.student_id)
                    if result_student_id:
                        auto_registered_student_ids.add(result_student_id)
                        remark_text = (auto_reg.remark or '').strip().lower()
                        if remark_text in {'retake', 're-retake', 're retake', 'reretake'}:
                            auto_retake_student_ids.add(result_student_id)

    if request.method == 'POST':
        subject_id = int(request.form.get('subject_id'))
        if not subject_id:
            flash('A subject must be selected.', 'danger')
            return redirect(url_for('result_management.course_registration', session_id=session_id))
        _get_rsubject_or_404(subject_id, session_id=session_id)
        
        # Get all student IDs that were submitted (i.e., whose checkboxes could have been checked)
        students_on_page = RStudent.query.filter_by(session_id=session_id).all()
        student_ids_on_page = {s.id for s in students_on_page}

        # First, delete all existing registrations for this subject for the students shown on the page
        db.session.query(RCourseRegistration).filter(
            RCourseRegistration.subject_id == subject_id,
            RCourseRegistration.student_id.in_(student_ids_on_page)
        ).delete(synchronize_session=False)

        # Now, add back the ones that were checked in the form
        for student_id in student_ids_on_page:
            if f'reg_{student_id}' in request.form:
                is_retake = f'retake_{student_id}' in request.form
                new_reg = RCourseRegistration(
                    student_id=student_id,
                    subject_id=subject_id,
                    is_retake=is_retake
                )
                db.session.add(new_reg)

                # Sync the is_retake flag with the corresponding RMark record
                mark = RMark.query.filter_by(student_id=student_id, subject_id=subject_id).first()
                if mark:
                    mark.is_retake = is_retake
                    # Recalculate grade if total_marks exists
                    if mark.total_marks is not None:
                        mark.grade_point, mark.grade_letter = calculate_grade(mark.total_marks, is_retake=is_retake)
            else:
                 # If a student is unregistered, ensure their mark record also has is_retake as False
                mark = RMark.query.filter_by(student_id=student_id, subject_id=subject_id).first()
                if mark and mark.is_retake:
                    mark.is_retake = False
                    if mark.total_marks is not None:
                        mark.grade_point, mark.grade_letter = calculate_grade(mark.total_marks, is_retake=False)

        db.session.commit()
        flash('Course registration updated successfully!', 'success')
        return redirect(url_for('result_management.course_registration', session_id=session_id, subject_id=subject_id))

    return render_template('rm_course_registration.html', 
                           session=session, 
                           students=students, 
                           subjects=subjects,
                           selected_subject=selected_subject,
                           registrations=registrations,
                           auto_registered_student_ids=auto_registered_student_ids,
                           auto_retake_student_ids=auto_retake_student_ids)

@result_management_bp.route('/delete_session/<int:session_id>', methods=['POST'])
@login_required
def delete_session(session_id):
    """Delete a result session and all related data"""
    if not _can_manage_sessions():
        flash('Only the Head can delete sessions.', 'danger')
        return redirect(url_for('result_management.index'))
    
    try:
        session = _get_rsession_or_404(session_id)
        session_name = session.name
        
        # Cascade delete will handle students, subjects, marks, and registrations
        # due to cascade="all, delete-orphan" in the model relationships
        db.session.delete(session)
        db.session.commit()
        
        flash(f'Session "{session_name}" and all related data deleted successfully.', 'success')
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f'Error deleting result session {session_id}: {e}', exc_info=True)
        flash_exception(e, 'Error deleting session', 'danger')
    
    return redirect(url_for('result_management.index'))

def _ensure_paragraph_style(styles, name, **kwargs):
    """Register a custom paragraph style once (bulk PDF generation reuses stylesheet)."""
    if name in styles:
        return
    styles.add(ParagraphStyle(name=name, **kwargs))

def _build_pdf_document(pdf_instance, elements):
    """Build a ReportLab PDF into the instance buffer and return bytes."""
    pdf_instance.doc.build(elements)
    pdf_instance.buffer.seek(0)
    return pdf_instance.buffer.getvalue()

def _sanitize_zip_entry_name(name):
    """Make archive entry names safe across operating systems."""
    import re
    cleaned = re.sub(r'[\\/:*?"<>|]+', '_', str(name or '').strip())
    return cleaned or 'document.pdf'

def _course_result_extra_columns(subject):
    """Return mark columns for course-wise result/PDF queries."""
    if subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
        return [RMark.attendance, RMark.continuous_assessment, RMark.part_a, RMark.part_b]
    if subject.subject_type == 'Sessional':
        return [RMark.attendance, RMark.sessional_report, RMark.sessional_viva]
    if subject.subject_type in ('Thesis (UG)', 'Thesis I (UG)', 'Thesis II (UG)'):
        return [RMark.attendance, RMark.thesis_evaluation, RMark.presentation]
    if subject.subject_type == 'Dissertation':
        if subject.dissertation_type == 'Type1':
            return [RMark.supervisor_assessment, RMark.proposal_presentation]
        return [RMark.supervisor_assessment, RMark.project_report, RMark.defense]
    if subject.subject_type == 'Viva':
        return [RMark.viva]
    return []

def _query_course_result_rows(session_id, subject):
    """Fetch course-wise result rows for PDF generation."""
    base_columns = [
        RStudent.student_id, RStudent.name, RMark.total_marks,
        RMark.grade_letter, RMark.grade_point, RMark.is_retake
    ]
    all_columns = base_columns + _course_result_extra_columns(subject)
    registrations_count = RCourseRegistration.query.filter_by(subject_id=subject.id).count()
    duplicate_ids = _hidden_rstudent_ids(RSession.query.get(session_id))
    if registrations_count > 0:
        return db.session.query(*all_columns)\
            .join(RMark, RStudent.id == RMark.student_id)\
            .join(
                RCourseRegistration,
                (RCourseRegistration.student_id == RStudent.id)
                & (RCourseRegistration.subject_id == subject.id)
            )\
            .filter(RMark.subject_id == subject.id, RStudent.id.notin_(duplicate_ids))\
            .order_by(RStudent.student_id).all()
    return db.session.query(*all_columns)\
        .select_from(RStudent)\
        .join(RMark, (RMark.student_id == RStudent.id) & (RMark.subject_id == subject.id))\
        .filter(RStudent.session_id == session_id, RStudent.id.notin_(duplicate_ids))\
        .order_by(RStudent.student_id).all()

def _resolve_course_result_display(res, marks_data):
    """Return (total, grade_point, grade_letter) for a course-wise result row.

    Falls back to computing the total and grade from the individual component
    marks when the stored values were never finalized (marks entered but the
    total/grade was not calculated and saved). This keeps single and bulk PDFs
    consistent so Total Marks / Grade Point / Grade Letter never render blank
    when the component marks are present.
    """
    total_marks = res.total_marks
    grade_point = res.grade_point
    grade_letter = res.grade_letter

    if total_marks is None and marks_data:
        components = [_round_result_mark(m) for m in marks_data]
        if components and all(c is not None for c in components):
            total_marks = sum(components)

    if total_marks is not None and (grade_point is None or not grade_letter):
        computed_point, computed_letter = calculate_grade(
            total_marks, is_retake=bool(res.is_retake)
        )
        if grade_point is None:
            grade_point = computed_point
        if not grade_letter:
            grade_letter = computed_letter

    return total_marks, grade_point, grade_letter

def _build_course_result_pdf_bytes(subject, session, results, remark_by_roll=None):
    buffer = BytesIO()
    pdf = CourseTabulationPDF(buffer, subject, session, remark_by_roll=remark_by_roll)
    elements = pdf.generate_elements(results)
    return _build_pdf_document(pdf, elements)

def _build_student_result_pdf_bytes(student, session, processed_results, term_assessment):
    buffer = BytesIO()
    pdf = StudentTabulationPDF(buffer, student, session)
    elements = pdf.generate_elements(processed_results, term_assessment)
    return _build_pdf_document(pdf, elements)

class PDFGenerator:
    def __init__(self, buffer, pagesize):
        from reportlab.platypus import SimpleDocTemplate
        from reportlab.lib.units import inch
        self.buffer = buffer
        self.doc = SimpleDocTemplate(
            buffer,
            pagesize=pagesize,
            topMargin=0.5*inch,
            bottomMargin=0.5*inch,
            leftMargin=0.5*inch,
            rightMargin=0.5*inch
        )
        self.story = []

    def _footer(self, canvas, doc):
        canvas.saveState()
        canvas.setFont('Helvetica', 9)
        page_number_text = f"Page {doc.page} of {doc.doc.page_count}"
        canvas.drawRightString(letter[0] - 40, 30, page_number_text)
        canvas.restoreState()

    def build(self, elements):
        # A two-pass approach to get total page numbers for the footer
        
        # First pass
        doc_temp = SimpleDocTemplate(BytesIO(), pagesize=letter)
        frame = Frame(doc_temp.leftMargin, doc_temp.bottomMargin, doc_temp.width, doc_temp.height, id='normal')
        template = PageTemplate(id='main_temp', frames=[frame])
        doc_temp.addPageTemplates([template])
        doc_temp.build(elements)
        self.total_pages = doc_temp.page

        # Second pass (actual build)
        frame = Frame(self.doc.leftMargin, self.doc.bottomMargin, self.doc.width, self.doc.height, id='normal')
        template = PageTemplate(id='main', frames=[frame], onPage=self._footer)
        self.doc.addPageTemplates([template])
        self.doc.build(elements)

def _theory_mark_split(subject, session):
    """Return the UG or PG Theory mark distribution from the academic rules.

    Subjects saved as plain 'Theory' have no category, so the session year decides.
    """
    is_ug = subject.subject_type == 'Theory (UG)' or (
        subject.subject_type == 'Theory'
        and _canonical_year_label(session.year) in ('first', 'second', 'third', 'fourth')
    )
    return result_split('theory_ug' if is_ug else 'theory_pg')

def _pdf_text(value):
    """Escape a value for use inside a ReportLab Paragraph."""
    from xml.sax.saxutils import escape
    return escape(str(value)) if value not in (None, '') else ''

def _sheet_style(name, size, bold=False, alignment=TA_CENTER):
    from reportlab.lib.styles import ParagraphStyle
    return ParagraphStyle(
        f'sheet-{name}', fontName='Helvetica-Bold' if bold else 'Helvetica',
        fontSize=size, leading=size * 1.22, alignment=alignment,
    )

def _descending_sizes(largest, smallest):
    """Font sizes from largest to smallest in steps of 0.25 pt."""
    return [quarter / 4 for quarter in range(int(largest * 4), int(smallest * 4) - 1, -1)]

def _frame_width(doc):
    return doc.width - 12     # the page frame has 6 pt padding on each side

# Room to sign above each signature line; spare page height adds up to the extra.
_SIGNATURE_GAP = 0.8 * inch
_SIGNATURE_GAP_EXTRA = 0.4 * inch

def _fits_on_one_page(elements, doc):
    """True when the elements fit in one page frame, with a small safety margin.

    When they fit, unused page height widens the space for signatures.
    """
    from reportlab.platypus import KeepTogether

    width = _frame_width(doc)
    # KeepTogether can only be measured while drawing, so measure its parts.
    parts = [
        part for element in elements
        for part in (element._content if isinstance(element, KeepTogether) else [element])
    ]
    height = sum(
        part.wrap(width, 100000)[1] + part.getSpaceBefore() + part.getSpaceAfter()
        for part in parts
    )
    spare = doc.height - 12 - 4 - height
    if spare < 0:
        return False
    for part in parts:
        if isinstance(part, Spacer) and part.height == _SIGNATURE_GAP:
            part.height += min(spare, _SIGNATURE_GAP_EXTRA)
            break
    return True

def _signature_table(width, style):
    """Signature lines shared by both tabulation sheets."""
    titles = (
        'Signature of the First Tabulator',
        'Signature of the Chairman of the<br/>Examination Committee',
        'Signature of the Second Tabulator',
    )
    cells = []
    for title in titles:
        cells += [Paragraph(f'{title}<br/>Date:', style), '']
    table = Table([cells[:-1]], colWidths=[width * part for part in (0.3, 0.05, 0.3, 0.05, 0.3)])
    table.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        *(('LINEABOVE', (column, 0), (column, 0), 0.8, colors.black) for column in (0, 2, 4)),
    ]))
    return table

def _course_mark_columns(subject, session):
    """Column labels and full marks for a course sheet, taken from the academic rules.

    The order matches _course_result_extra_columns.
    """
    if subject.subject_type in ('Theory', 'Theory (UG)', 'Theory (PG)'):
        split = _theory_mark_split(subject, session)
        fields = [('Attendance', 'attendance'), ('C.A.', 'ca'), ('Sec. A', 'part_a'), ('Sec. B', 'part_b')]
    elif subject.subject_type == 'Sessional':
        split = result_split('sessional')
        fields = [('Attendance', 'attendance'), ('Report', 'report'), ('Viva', 'viva')]
    elif subject.subject_type == 'Dissertation' and subject.dissertation_type == 'Type1':
        split = result_split('dissertation_proposal')
        fields = [('Supervisor', 'supervisor'), ('Presentation', 'presentation')]
    elif subject.subject_type == 'Dissertation':
        split = result_split('dissertation_defence')
        fields = [('Supervisor', 'supervisor'), ('Report', 'report'), ('Defense', 'defense')]
    elif subject.subject_type in ('Thesis (UG)', 'Thesis I (UG)', 'Thesis II (UG)'):
        split = result_split('thesis_ug')
        fields = [('Contact', 'contact'), ('Evaluation', 'evaluation'), ('Presentation', 'presentation')]
    elif subject.subject_type == 'Viva':
        split = result_split('viva')
        fields = [('Viva', 'viva')]
    else:
        return []
    return [(label, split[key]) for label, key in fields]

class CourseTabulationPDF(PDFGenerator):
    def __init__(self, buffer, subject, session, remark_by_roll=None):
        from reportlab.lib.pagesizes import A4
        super().__init__(buffer, pagesize=A4)
        self.subject = subject
        self.session = session
        self.remark_by_roll = remark_by_roll or {}
        self.doc.title = f"Course_Result_{subject.code}"

    def generate_elements(self, results):
        """Use the largest font that keeps the whole sheet on one page."""
        for size in _descending_sizes(12, 7):
            for row_factor in (2.1, 1.8, 1.55, 1.4, 1.3):
                elements = self._elements_for_size(results, size, row_factor)
                if _fits_on_one_page(elements, self.doc):
                    return elements
        # Too many students for one readable page: continue with a repeated header.
        return self._elements_for_size(results, 10, 1.7)

    def _elements_for_size(self, results, size, row_factor):
        from reportlab.platypus import KeepTogether

        width = _frame_width(self.doc)
        info = _sheet_style('info', max(size, 9.5), alignment=TA_LEFT)
        header = _sheet_style('header', min(size * 0.92, 10), bold=True)
        signature = _sheet_style('signature', max(min(size, 10.5), 9))

        info_table = Table([[
            Paragraph(
                f"<b>Year:</b> {_pdf_text(self.session.year or 'N/A')}<br/><b>Discipline:</b> Law<br/>"
                f"<b>Course No.:</b> {_pdf_text(self.subject.code)}<br/>"
                f"<b>Course Title:</b> {_pdf_text(self.subject.name)}", info),
            Paragraph(
                f"<b>Term:</b> {_pdf_text(self.session.term)}<br/><b>School:</b> Law<br/>"
                f"<b>CH:</b> {self.subject.credit:.1f}<br/><b>Session:</b> {_pdf_text(self.session.name)}", info),
        ]], colWidths=[width * 0.68, width * 0.32])
        info_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))

        specific_headers = [f'{label}\n({mark})' for label, mark in _course_mark_columns(self.subject, self.session)]
        headers = ['Student\nNo.'] + specific_headers + [
            'Total\n(100)', 'Grade\nPoint', 'Grade\nLetter', 'Remarks']
        data = [[Paragraph(h.replace('\n', '<br/>'), header) for h in headers]]
        for res in results:
            marks_data = list(res)[6:]
            total_marks, grade_point, grade_letter = _resolve_course_result_display(res, marks_data)
            data.append([
                str(res.student_id),
                *(_format_result_mark_for_display(mark) for mark in marks_data),
                _format_result_mark_for_display(total_marks),
                f"{grade_point:.2f}" if grade_point is not None else '',
                grade_letter or '',
                _pdf_remark_from_registration(self.remark_by_roll.get(res.student_id), res.is_retake),
            ])

        mark_weights = [1.15] + [0.95] * (len(specific_headers) - 1) if len(specific_headers) == 4 \
            else [1.25] * len(specific_headers)
        weights = [1.35] + mark_weights + [0.8, 0.75, 0.75, 1.2]
        table = Table(
            data,
            colWidths=[width * w / sum(weights) for w in weights],
            rowHeights=[None] + [size * row_factor] * (len(data) - 1),
            repeatRows=1,
        )
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.lightgrey),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), size),
            ('LEADING', (0, 1), (-1, -1), size * 1.15),
            ('LEFTPADDING', (0, 0), (-1, -1), 2),
            ('RIGHTPADDING', (0, 0), (-1, -1), 2),
            ('TOPPADDING', (0, 1), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 1), (-1, -1), size * 0.15),
            ('TOPPADDING', (0, 0), (-1, 0), 2),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 4),
            ('GRID', (0, 0), (-1, -1), 0.8, colors.black),
        ]))
        return [
            Paragraph("Khulna University", _sheet_style('title', 18, bold=True)),
            Paragraph("Course-wise Tabulation Sheet", _sheet_style('subtitle', 14, bold=True)),
            Spacer(1, 6),
            info_table,
            Spacer(1, 7),
            table,
            KeepTogether([Spacer(1, _SIGNATURE_GAP), _signature_table(width, signature)]),
        ]

class StudentTabulationPDF(PDFGenerator):
    def __init__(self, buffer, student, session):
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.platypus import SimpleDocTemplate
        pagesize = landscape(A4)
        super().__init__(buffer, pagesize=pagesize)
        self.student = student
        self.session = session
        self.page_count = 1
        self.doc.title = f"Tabulation_{student.student_id}"
        # Restore default margins
        # (no aggressive margin reduction)

    def generate_elements(self, results, term_assessment):
        """Use the largest font that keeps the whole sheet on one page."""
        for size in _descending_sizes(13, 7):
            for padding in (6, 4, 2):
                elements = self._elements_for_size(results, term_assessment, size, padding)
                if _fits_on_one_page(elements, self.doc):
                    return elements
        return self._elements_for_size(results, term_assessment, 9, 3)

    def _elements_for_size(self, results, term_assessment, size, padding):
        from reportlab.platypus import KeepTogether

        width = _frame_width(self.doc)
        left = _sheet_style('left', size, alignment=TA_LEFT)
        center = _sheet_style('center', size)
        header = _sheet_style('header', size * 0.92, bold=True)

        elements = [
            Paragraph("Khulna University", _sheet_style('title', 20, bold=True)),
            Paragraph("Student-wise Tabulation Sheet", _sheet_style('subtitle', 15, bold=True)),
            Spacer(1, 8),
        ]
        info_table = Table([[
            Paragraph(
                f"<b>Year:</b> {_pdf_text(self.session.year or self.student.year or 'N/A')}<br/>"
                f"<b>Student No.:</b> {_pdf_text(self.student.student_id)}<br/>"
                f"<b>Discipline:</b> {_pdf_text(self.student.discipline or 'Law')}<br/>"
                f"<b>School:</b> Law", left),
            Paragraph(
                f"<b>Term:</b> {_pdf_text(self.session.term)}<br/>"
                f"<b>Name of Student:</b> {_pdf_text(self.student.name)}<br/>"
                f"<b>Session:</b> {_pdf_text(self.session.name)}", left),
        ]], colWidths=[width * 0.5, width * 0.5])
        info_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        elements += [info_table, Spacer(1, 8)]

        # If no results, show message and return
        if not results:
            elements.append(Paragraph("No results found for this student.", left))
            return elements

        def number(value):
            # Always show 0 for GP, Earned CH, Earned Credit Points if missing
            return Paragraph(str(value) if value is not None else '0', center)

        headers = ['Course No.', 'Course Title', 'Registered Credit Hours', 'Letter Grade', 'Grade Point (GP)',
                   'Earned Credit Hours (CH)', 'Earned Credit Points (GP*CH)', 'Remarks']
        data = [[Paragraph(h, header) for h in headers]]
        for res in results:
            data.append([
                Paragraph(_pdf_text(res.get('subject_code')), left),
                Paragraph(_pdf_text(res.get('subject_name')), left),
                Paragraph(_pdf_text(res.get('registered_credits')), center),
                Paragraph(_pdf_text(res.get('grade_letter')), center),
                number(res.get('grade_point', 0)),
                number(res.get('earned_credits', 0)),
                number(res.get('earned_credit_points', 0)),
                Paragraph(_pdf_text(res.get('remarks')), center),
            ])
        data.append([
            '', '',
            Paragraph(f"<b>Total = {sum(res['registered_credits'] or 0 for res in results)}</b>", center), '', '',
            Paragraph(f"<b>{sum(res['earned_credits'] or 0 for res in results)}</b>", center),
            Paragraph(f"<b>{sum(res['earned_credit_points'] or 0 for res in results)}</b>", center),
            '',
        ])
        weights = [1.55, 2.9, 1.1, 0.75, 0.85, 1.1, 1.3, 0.95]
        table = Table(data, colWidths=[width * w / sum(weights) for w in weights], repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.lightgrey),
            ('GRID', (0, 0), (-1, -1), 0.8, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 0), (-1, -1), padding * 0.6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), padding),
        ]))
        elements += [table, Spacer(1, 8)]

        elements.append(KeepTogether([
            Paragraph(
                '<b>Term Assessment</b><br/>'
                f"Total Earned Credit Hours in this Term (TCH) = {term_assessment['total_earned_credits']}<br/>"
                f"Total Registered Credit Hours in this Term (RCH) = {term_assessment['total_registered_credits']}<br/>"
                f"Total Earned Credit Points in this Term (TCP) = {term_assessment['total_earned_credit_points']}<br/>"
                f"TGPA = TCP/TCH = {term_assessment['tgpa']:.2f}", left),
            Spacer(1, _SIGNATURE_GAP),
            _signature_table(width, _sheet_style('signature', max(min(size, 11), 9))),
        ]))
        return elements

@result_management_bp.route('/download/course_result/<int:session_id>/<int:subject_id>')
@login_required
def download_course_result(session_id, subject_id):
    try:
        current_app.logger.info(f"Starting course result PDF generation for session {session_id}, subject {subject_id}")
        
        # Check if required modules are available
        try:
            import reportlab
            current_app.logger.info("Required modules available for PDF")
        except ImportError as e:
            current_app.logger.error(f"Missing required module for PDF: {e}")
            flash_exception(e, 'Missing required module for PDF', 'error')
            return redirect(url_for('result_management.course_wise_result', session_id=session_id))
        
        session = _get_rsession_or_404(session_id)
        _prepare_result_students(session)
        subject = _get_rsubject_or_404(subject_id, session_id=session_id)
        _sync_subject_marks_retake_grades(session, subject)
        results = _query_course_result_rows(session_id, subject)
        remark_by_roll = _remark_map_for_course_pdf(session, subject)
        pdf_data = _build_course_result_pdf_bytes(subject, session, results, remark_by_roll=remark_by_roll)
        
        current_app.logger.info(f"Course result PDF generated successfully for session {session_id}, subject {subject_id}")
        
        # Enhanced headers for cPanel compatibility
        filename = f"Course_{subject.code}_Result.pdf"
        
        response = Response(
            pdf_data,
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"; filename*=UTF-8\'\'{filename}',
                'Content-Length': str(len(pdf_data)),
                'Cache-Control': 'no-cache, no-store, must-revalidate',
                'Pragma': 'no-cache',
                'Expires': '0',
                'X-Content-Type-Options': 'nosniff',
                'X-Frame-Options': 'DENY'
            }
        )
        
        return response
        
    except HTTPException:
        raise
    except Exception as e:
        # Simple error logging without error_handler dependency
        current_app.logger.error(f"Error generating course result PDF for session {session_id}, subject {subject_id}: {e}")
        current_app.logger.error(f"Error details: {str(e)}")
        flash_exception(e, 'Error generating PDF', 'error')
        return redirect(url_for('result_management.course_wise_result', session_id=session_id))

@result_management_bp.route('/download/student_result/<int:session_id>/<int:student_id>')
@login_required
def download_student_result(session_id, student_id):
    try:
        current_app.logger.info(f"Starting student result PDF generation for session {session_id}, student {student_id}")
        
        # Check if required modules are available
        try:
            import reportlab
            current_app.logger.info("Required modules available for PDF")
        except ImportError as e:
            current_app.logger.error(f"Missing required module for PDF: {e}")
            flash_exception(e, 'Missing required module for PDF', 'error')
            return redirect(url_for('result_management.student_wise_result', session_id=session_id))
        
        session = _get_rsession_or_404(session_id)
        student = _get_rstudent_or_404(student_id, session_id=session_id)
        if not _student_has_course_registrations(session_id, student_id):
            flash('This student is not registered for any course in this session.', 'warning')
            return redirect(url_for('result_management.student_wise_result', session_id=session_id))

        _sync_student_marks_retake_grades(session, student)
        results = _query_student_result_rows(session_id, student_id)
        if not results:
            flash('No results found for this student.', 'warning')
            return redirect(url_for('result_management.student_wise_result', session_id=session_id))

        processed_results, term_assessment = _process_student_result_rows(session, student, results)
        pdf_data = _build_student_result_pdf_bytes(student, session, processed_results, term_assessment)
        
        current_app.logger.info(f"Student result PDF generated successfully for session {session_id}, student {student_id}")
        
        # Enhanced headers for cPanel compatibility
        filename = f"Student_{student.student_id}_Tabulation.pdf"
        
        response = Response(
            pdf_data,
            mimetype='application/pdf',
            headers={
                'Content-Disposition': f'attachment; filename="{filename}"; filename*=UTF-8\'\'{filename}',
                'Content-Length': str(len(pdf_data)),
                'Cache-Control': 'no-cache, no-store, must-revalidate',
                'Pragma': 'no-cache',
                'Expires': '0',
                'X-Content-Type-Options': 'nosniff',
                'X-Frame-Options': 'DENY'
            }
        )
        
        return response
        
    except HTTPException:
        raise
    except Exception as e:
        # Simple error logging without error_handler dependency
        current_app.logger.error(f"Error generating student result PDF for session {session_id}, student {student_id}: {e}")
        current_app.logger.error(f"Error details: {str(e)}")
        flash_exception(e, 'Error generating PDF', 'error')
        return redirect(url_for('result_management.student_wise_result', session_id=session_id))

@result_management_bp.route('/download/student_result_docx/<int:session_id>/<int:student_id>')
@login_required
def download_student_result_docx(session_id, student_id):
    session = _get_rsession_or_404(session_id)
    student = _get_rstudent_or_404(student_id, session_id=session_id)
    if not _student_has_course_registrations(session_id, student_id):
        flash('This student is not registered for any course in this session.', 'warning')
        return redirect(url_for('result_management.student_wise_result', session_id=session_id))

    _sync_student_marks_retake_grades(session, student)
    results = _query_student_result_rows(session_id, student_id)
    if not results:
        flash('No results found for this student.', 'warning')
        return redirect(url_for('result_management.student_wise_result', session_id=session_id))

    processed_results, term_assessment = _process_student_result_rows(session, student, results)

    # Lazy import docx to prevent startup hang
    from docx import Document
    from docx.shared import Inches, Pt
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    # Create DOCX
    doc = Document()
    # Title
    doc.add_heading('Khulna University', 0).alignment = 1
    doc.add_heading('Student-wise Tabulation Sheet', level=1).alignment = 1

    # Two-column info table
    info_table = doc.add_table(rows=2, cols=4)
    info_table.autofit = False
    info_table.columns[0].width = Inches(1.2)
    info_table.columns[1].width = Inches(2.2)
    info_table.columns[2].width = Inches(1.2)
    info_table.columns[3].width = Inches(2.2)
    # Left column
    info_table.cell(0,0).text = 'Year:'
    info_table.cell(0,1).text = str(session.year or student.year or 'N/A')
    info_table.cell(1,0).text = 'Student No.:'
    info_table.cell(1,1).text = str(student.student_id)
    # Right column
    info_table.cell(0,2).text = 'Term:'
    info_table.cell(0,3).text = str(session.term)
    info_table.cell(1,2).text = 'Name of Student:'
    info_table.cell(1,3).text = str(student.name)
    # Next row for discipline/session/school
    row = info_table.add_row().cells
    row[0].text = 'Discipline:'
    row[1].text = str(student.discipline or 'Law')
    row[2].text = 'Session:'
    row[3].text = str(session.name)
    row2 = info_table.add_row().cells
    row2[0].text = 'School:'
    row2[1].text = 'Law'
    row2[2].text = ''
    row2[3].text = ''
    for row in info_table.rows:
        for cell in row.cells:
            for p in cell.paragraphs:
                p.runs[0].font.size = Pt(11)
    doc.add_paragraph('')

    # Results Table
    table = doc.add_table(rows=1, cols=8)
    table.style = 'Table Grid'
    hdr_cells = table.rows[0].cells
    headers = ['Course No.', 'Course Title', 'Registered Credit Hours', 'Letter Grade', 'Grade Point (GP)', 'Earned Credit Hours (CH)', 'Earned Credit Points (GP*CH)', 'Remarks']
    for i, h in enumerate(headers):
        hdr_cells[i].text = h
        for p in hdr_cells[i].paragraphs:
            p.runs[0].font.bold = True
            p.alignment = 1
    for result in processed_results:
        row_cells = table.add_row().cells
        row_cells[0].text = str(result['subject_code'])
        row_cells[1].text = str(result['subject_name'])
        row_cells[2].text = f"{result['registered_credits']}"
        row_cells[3].text = result['grade_letter'] or ''
        row_cells[4].text = f"{result['grade_point']}" if result['grade_point'] is not None else ''
        row_cells[5].text = f"{result['earned_credits']}"
        row_cells[6].text = f"{result['earned_credit_points']}"
        row_cells[7].text = result['remarks']
    # Total row
    total_row = table.add_row().cells
    total_row[0].text = ''
    total_row[1].text = ''
    total_row[2].text = f"Total = {total_registered_credits}"
    total_row[3].text = ''
    total_row[4].text = ''
    total_row[5].text = f"{total_earned_credits}"
    total_row[6].text = f"{total_earned_credit_points}"
    total_row[7].text = ''
    for cell in total_row:
        for p in cell.paragraphs:
            p.runs[0].font.bold = True
    doc.add_paragraph('')

    # Term Assessment
    p = doc.add_paragraph()
    p.add_run('Term Assessment').bold = True
    doc.add_paragraph(f"Total Earned Credit Hours in this Term (TCH) = {total_earned_credits}")
    doc.add_paragraph(f"Total Registered Credit Hours in this Term (RCH) = {total_registered_credits}")
    doc.add_paragraph(f"Total Earned Credit Points in this Term (TCP) = {total_earned_credit_points}")
    doc.add_paragraph(f"TGPA = TCP/TCH = {tgpa:.2f}")
    doc.add_paragraph('')

    # Signature lines (3 columns)
    sig_table = doc.add_table(rows=2, cols=3)
    sig_table.autofit = False
    sig_table.columns[0].width = Inches(2.5)
    sig_table.columns[1].width = Inches(2.5)
    sig_table.columns[2].width = Inches(2.5)
    sig_table.cell(0,0).text = ''
    sig_table.cell(0,1).text = ''
    sig_table.cell(0,2).text = ''
    sig_table.cell(1,0).text = 'Signature of the First Tabulator\nDate:'
    sig_table.cell(1,1).text = 'Signature of the Second Tabulator\nDate:'
    sig_table.cell(1,2).text = 'Signature of the Chairman, Examination Committee\nDate:'
    for i in range(3):
        for p in sig_table.cell(1,i).paragraphs:
            p.alignment = 1
    doc.add_paragraph('')

    # Save to BytesIO
    buffer = BytesIO()
    doc.save(buffer)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True, download_name=f'Student_{student.student_id}_Tabulation.docx', mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document')

def _combined_pdf_bytes(sheets, title):
    """Join (pdf, elements) sheets into one PDF; every sheet starts on a new page."""
    from reportlab.platypus import PageBreak

    story = []
    for _pdf, elements in sheets:
        if story:
            story.append(PageBreak())
        story.extend(elements)
    pdf = sheets[0][0]
    pdf.doc.title = title
    return _build_pdf_document(pdf, story)

def _bulk_result_response(session, sheets, skipped, label):
    """Return all sheets as one PDF, or as a ZIP of separate PDFs with ?format=zip.

    ``sheets`` holds (zip entry name, pdf, elements) in print order.
    """
    if not sheets:
        flash(f'No {label.lower()} result PDFs could be generated for this session.', 'warning')
        return redirect(url_for('result_management.view_results', session_id=session.id))

    base_name = _sanitize_zip_entry_name(
        f'All_{label}_Results_{session.name}_{session.year or ""}_{session.term or ""}'
    ).replace(' ', '_')
    try:
        if request.args.get('format') == 'zip':
            zip_buffer = BytesIO()
            with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
                for entry_name, pdf, elements in sheets:
                    zf.writestr(entry_name, _build_pdf_document(pdf, elements))
            data, mimetype, filename = zip_buffer.getvalue(), 'application/zip', f'{base_name}.zip'
        else:
            data = _combined_pdf_bytes([(pdf, elements) for _name, pdf, elements in sheets], base_name)
            mimetype, filename = 'application/pdf', f'{base_name}.pdf'
    except Exception as exc:
        current_app.logger.error(f'Failed to build bulk {label} results: {exc}', exc_info=True)
        flash_exception(exc, 'Error generating the bulk download', 'error')
        return redirect(url_for('result_management.view_results', session_id=session.id))

    if skipped:
        current_app.logger.warning('Bulk %s results left out: %s', label, ', '.join(skipped))
        flash(f'Left out of the last bulk download (no results or an error): {", ".join(skipped)}', 'warning')

    response = send_file(BytesIO(data), mimetype=mimetype, as_attachment=True, download_name=filename)
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response

@result_management_bp.route('/download/all_student_results/<int:session_id>')
@login_required
def download_all_student_results(session_id):
    session = _get_rsession_or_404(session_id)
    _prepare_result_students(session)
    students = _get_registered_students_for_session(session_id)

    if not students:
        flash('No registered students in this session to generate results for.', 'warning')
        return redirect(url_for('result_management.view_results', session_id=session_id))

    sheets = []
    skipped = []
    used_entry_names = set()
    for student in students:
        try:
            _sync_student_marks_retake_grades(session, student)
            results = _query_student_result_rows(session_id, student.id)
            if not results:
                skipped.append(student.student_id or str(student.id))
                continue
            processed_results, term_assessment = _process_student_result_rows(session, student, results)
            pdf = StudentTabulationPDF(BytesIO(), student, session)
            elements = pdf.generate_elements(processed_results, term_assessment)
        except Exception as exc:
            current_app.logger.error(
                f'Failed to generate bulk student PDF for {student.student_id}: {exc}',
                exc_info=True
            )
            skipped.append(student.student_id or str(student.id))
            continue
        entry_name = _student_result_zip_entry_name(student)
        if entry_name in used_entry_names:
            entry_name = _sanitize_zip_entry_name(f'Student_{student.id}_Tabulation.pdf')
        used_entry_names.add(entry_name)
        sheets.append((entry_name, pdf, elements))

    return _bulk_result_response(session, sheets, skipped, 'Student')

@result_management_bp.route('/download/all_course_results/<int:session_id>')
@login_required
def download_all_course_results(session_id):
    session = _get_rsession_or_404(session_id)
    _prepare_result_students(session)
    subjects = RSubject.query.filter_by(session_id=session_id).order_by(RSubject.code).all()

    if not subjects:
        flash('No subjects in this session to generate results for.', 'warning')
        return redirect(url_for('result_management.view_results', session_id=session_id))

    sheets = []
    skipped = []
    for subject in subjects:
        try:
            _sync_subject_marks_retake_grades(session, subject)
            results = _query_course_result_rows(session_id, subject)
            if not results:
                skipped.append(subject.code)
                continue
            remark_by_roll = _remark_map_for_course_pdf(session, subject)
            pdf = CourseTabulationPDF(BytesIO(), subject, session, remark_by_roll=remark_by_roll)
            elements = pdf.generate_elements(results)
        except Exception as exc:
            current_app.logger.error(
                f'Failed to generate bulk course PDF for {subject.code}: {exc}',
                exc_info=True
            )
            skipped.append(subject.code)
            continue
        sheets.append((_sanitize_zip_entry_name(f'Course_{subject.code}_Result.pdf'), pdf, elements))

    return _bulk_result_response(session, sheets, skipped, 'Course')
