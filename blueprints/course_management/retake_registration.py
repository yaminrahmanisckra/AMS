"""Student-first registration of retake courses.

The page asks for the student, the course and two plain questions. The semesters and the
relevant course are suggested from existing data. Saving goes through the same code as the
course-wise page, so classes, committees and results treat both alike.
"""
from flask import flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from blueprints.class_management.models import ClassStudent, Session
from blueprints.student_management.models import Student
from role_utils import parse_roles
from utils.semester_utils import get_active_semesters
from utils.tenant import current_tenant
from utils.window_utils import filter_offered_courses, query_for_window

from . import course_management_bp
from .models import Course, CurriculumYearTerm, StudentCourseRegistration
from .routes import (
    _active_window_id,
    _collapsed_course_code_column,
    _course_code_lookup_key,
    _course_matches_registration_year_term,
    _is_retake_remark,
    _registration_terms_match,
    _registration_years_match,
    _registrations_in_window_query,
    _reject_officer_registration_edit,
    _window_rows_filter,
    coordinator_save_student_registration,
)


def _blocked():
    """Same access as the course-wise registration page."""
    blocked = _reject_officer_registration_edit()
    if blocked:
        return blocked
    if set(parse_roles(current_user.role)) & {'head', 'dean', 'teacher'}:
        return None
    if '/api/' in request.path or request.method == 'POST':
        return jsonify({'success': False, 'message': 'Unauthorized'}), 403
    flash('This page is available only for coordinators.', 'danger')
    return redirect(url_for('index'))


def _same_semester(a, b):
    """Compare two (session, year, term) values; 'LLM' and 'Fifth' are the same year."""
    return (
        str(a[0] or '').strip().lower() == str(b[0] or '').strip().lower()
        and _registration_years_match(a[1], b[1])
        and _registration_terms_match(a[2], b[2])
    )


def _curriculum_name(course):
    return (course.curriculum.name or '').strip() if course.curriculum else ''


def _active_semesters():
    return [
        (sem.academic_session, sem.year, sem.term)
        for sem in get_active_semesters(window_id=_active_window_id())
    ]


def _running_courses():
    """Courses offered in the active semesters of the current window."""
    window_id = _active_window_id()
    active = _active_semesters()
    curricula = {}
    for row in CurriculumYearTerm.query.filter(_window_rows_filter(CurriculumYearTerm, window_id)).all():
        semester = (row.academic_session, row.year, row.term)
        if not all(semester) or (active and not any(_same_semester(semester, sem) for sem in active)):
            continue
        curricula.setdefault(semester, set()).add(row.curriculum_id)

    courses = []
    for (session_name, year, term), curriculum_ids in sorted(curricula.items()):
        query = Course.query.filter(Course.curriculum_id.in_(curriculum_ids)).order_by(Course.course_code, Course.id)
        rows = filter_offered_courses(query, window_id=window_id).all() or query.all()
        seen = set()
        for course in rows:
            key = _course_code_lookup_key(course.course_code)
            if key in seen or not _course_matches_registration_year_term(course, year, term):
                continue
            seen.add(key)
            courses.append({
                'id': course.id, 'code': course.course_code, 'name': course.course_name,
                'session': session_name, 'year': year, 'term': term, 'curriculum': _curriculum_name(course),
            })
    return courses


def _student_semester(student):
    """The semester of the student's regular courses in this window, or None if unclear."""
    semesters = []
    for reg in _registrations_in_window_query(student_id=student.id).filter(
        StudentCourseRegistration.status.notin_(['archived', 'draft'])
    ).order_by(StudentCourseRegistration.id.desc()).all():
        semester = (reg.academic_session, reg.year, reg.term)
        if _is_retake_remark(reg.remark) or any(_same_semester(semester, known) for known in semesters):
            continue
        semesters.append(semester)
    if len(semesters) > 1:
        active = _active_semesters()
        semesters = [sem for sem in semesters if any(_same_semester(sem, known) for known in active)]
    return semesters[0] if len(semesters) == 1 else None


def _existing_registration(student_id, course_code, semester):
    """A registration that a new retake entry for this semester would repeat."""
    for reg in _registrations_in_window_query(student_id=student_id).filter(
        _collapsed_course_code_column(StudentCourseRegistration.course_code) == _course_code_lookup_key(course_code),
        StudentCourseRegistration.status != 'archived',
    ).all():
        if _same_semester((reg.academic_session, reg.year, reg.term), semester):
            return reg
        # A retake saved under another semester of the same session is the same retake.
        if _is_retake_remark(reg.remark) and str(reg.academic_session or '').strip() == str(semester[0] or '').strip():
            return reg
    return None


def _already_registered_message(reg):
    return (
        f'{reg.course_code} এই শিক্ষার্থীর জন্য আগে থেকেই রেজিস্টার করা আছে '
        f'({reg.academic_session}, {reg.year} / {reg.term}, {reg.remark})।'
    )


@course_management_bp.route('/coordinator/retake-registration')
@login_required
def retake_registration():
    blocked = _blocked()
    if blocked:
        return blocked
    window_id = _active_window_id()
    sessions = {
        value for (value,) in CurriculumYearTerm.query.filter(
            _window_rows_filter(CurriculumYearTerm, window_id)
        ).with_entities(CurriculumYearTerm.academic_session).distinct() if value
    } | {sem[0] for sem in _active_semesters() if sem[0]}
    return render_template(
        'course_management/retake_registration.html',
        academic_sessions=sorted(sessions, reverse=True),
        year_options=list(current_tenant().year_select_options),
    )


@course_management_bp.route('/coordinator/retake-registration/api/students')
@login_required
def retake_search_students():
    blocked = _blocked()
    if blocked:
        return blocked
    text = request.args.get('q', '').strip()
    if len(text) < 2:
        return jsonify({'success': True, 'students': []})
    students = Student.query.filter(or_(
        Student.student_id.ilike(f'%{text}%'), Student.name.ilike(f'%{text}%')
    )).order_by(Student.student_id).limit(20).all()
    return jsonify({'success': True, 'students': [
        {'id': s.id, 'roll': s.student_id, 'name': s.name, 'batch': s.batch or ''} for s in students
    ]})


@course_management_bp.route('/coordinator/retake-registration/api/student/<int:student_id>')
@login_required
def retake_student_context(student_id):
    blocked = _blocked()
    if blocked:
        return blocked
    student = Student.query.get_or_404(student_id)
    semester = _student_semester(student)
    registrations = _registrations_in_window_query(student_id=student.id).filter(
        StudentCourseRegistration.status != 'archived'
    ).order_by(StudentCourseRegistration.course_code).all()
    return jsonify({
        'success': True,
        'semester': dict(zip(('session', 'year', 'term'), semester)) if semester else None,
        'retakes': [
            {'code': reg.course_code, 'name': reg.course_name, 'remark': reg.remark,
             'semester': f'{reg.academic_session}, {reg.year} / {reg.term}'}
            for reg in registrations if _is_retake_remark(reg.remark)
        ],
    })


@course_management_bp.route('/coordinator/retake-registration/api/courses')
@login_required
def retake_search_courses():
    blocked = _blocked()
    if blocked:
        return blocked
    text = request.args.get('q', '').strip()
    if len(text) < 2:
        return jsonify({'success': True, 'courses': []})
    courses = {}
    for course in Course.query.filter(or_(
        _collapsed_course_code_column(Course.course_code).like(f'%{_course_code_lookup_key(text)}%'),
        Course.course_name.ilike(f'%{text}%'),
    )).order_by(Course.course_code, Course.id.desc()).limit(200).all():
        # A course repeated in several curricula is listed once for each of them.
        key = (_course_code_lookup_key(course.course_code), (course.course_name or '').strip().lower(),
               course.curriculum_id)
        courses.setdefault(key, course)
    return jsonify({'success': True, 'courses': [
        {'id': c.id, 'code': c.course_code, 'name': c.course_name, 'credit': c.credit,
         'type': c.course_type, 'year': c.display_year, 'term': c.display_term,
         'curriculum': _curriculum_name(c)}
        for c in list(courses.values())[:50]
    ]})


@course_management_bp.route('/coordinator/retake-registration/api/suggest')
@login_required
def retake_suggest():
    """Suggest what can be known for one student and course; leave the rest to the user."""
    blocked = _blocked()
    if blocked:
        return blocked
    student = Student.query.get_or_404(request.args.get('student_id', type=int))
    course = Course.query.get_or_404(request.args.get('course_id', type=int))
    semester = tuple(request.args.get(key, '').strip() for key in ('session', 'year', 'term'))
    if not all(semester):
        return jsonify({'success': False, 'message': 'Session, Year and Term are required'}), 400

    existing = _existing_registration(student.id, course.course_code, semester)
    if existing:
        return jsonify({'success': False, 'message': _already_registered_message(existing)}), 409

    running = _running_courses()

    def find_running(code):
        """Index of the only running course with this code, or None."""
        key = _course_code_lookup_key(code)
        found = [i for i, item in enumerate(running) if _course_code_lookup_key(item['code']) == key]
        if len(found) > 1:
            found = [i for i in found if running[i]['session'] == semester[0]]
        return found[0] if len(found) == 1 else None

    code_filter = (
        _collapsed_course_code_column(StudentCourseRegistration.course_code)
        == _course_code_lookup_key(course.course_code)
    )
    own_class = relevant = find_running(course.course_code)
    reason = 'same_code' if relevant is not None else None
    if relevant is None:
        earlier = StudentCourseRegistration.query.filter(
            code_filter,
            StudentCourseRegistration.relevant_course_code.isnot(None),
            StudentCourseRegistration.relevant_course_code != '',
        ).order_by(StudentCourseRegistration.id.desc()).first()
        if earlier:
            relevant = find_running(earlier.relevant_course_code)
            reason = 'earlier' if relevant is not None else None

    source = running[own_class] if own_class is not None else {'year': course.display_year, 'term': course.display_term}

    # Carry On copies marks only from an unarchived class of the same code.
    old_classes = query_for_window(Session).filter(
        Session.course_code == course.course_code, Session.archived.is_(False)
    ).all()
    has_old_marks = own_class is not None and any(
        any(getattr(row, f'assessment{i}') is not None for i in range(1, 5))
        for row in ClassStudent.query.filter(
            ClassStudent.session_id.in_([s.id for s in old_classes]),
            ClassStudent.student_id == student.student_id,
        ).all()
    )
    retaken_before = any(
        _is_retake_remark(reg.remark)
        for reg in StudentCourseRegistration.query.filter(
            code_filter, StudentCourseRegistration.student_id == student.id).all()
    )
    return jsonify({
        'success': True,
        'remark': 'Re-retake' if retaken_before else 'Retake',
        'source': {'year': source['year'] or '', 'term': source['term'] or ''},
        'running_courses': running,
        'relevant_index': relevant,
        'relevant_reason': reason,
        'has_old_marks': has_old_marks,
    })


@course_management_bp.route('/coordinator/retake-registration/save', methods=['POST'])
@login_required
def retake_save():
    """Check one retake entry, then save it exactly as the course-wise page does."""
    blocked = _blocked()
    if blocked:
        return blocked
    data = request.get_json(silent=True) or {}
    students = data.get('students') or []
    if len(students) != 1 or not isinstance(students[0], dict) or not _is_retake_remark(students[0].get('remark')):
        return jsonify({'success': False, 'message': 'One student with a Retake or Re-retake remark is required.'}), 400
    if data.get('remove_student_ids'):
        return jsonify({'success': False, 'message': 'Deregistration is not available here.'}), 400
    semester = tuple(str(data.get(key) or '').strip() for key in ('session', 'year', 'term'))
    if not all(semester) or not all(str(data.get(key) or '').strip() for key in ('source_year', 'source_term')):
        return jsonify({'success': False, 'message': 'বর্তমান সেমিস্টার ও কোর্সের নিজস্ব ইয়ার-টার্ম দিন।'}), 400
    course = Course.query.get(data.get('course_id') or 0)
    student = Student.query.get(students[0].get('student_id') or 0)
    if not course or not student:
        return jsonify({'success': False, 'message': 'Student or course not found.'}), 404
    if str(data.get('course_code') or '').strip() != course.course_code.strip():
        return jsonify({'success': False, 'message': 'Course code does not match the selected course.'}), 400
    existing = _existing_registration(student.id, course.course_code, semester)
    if existing:
        return jsonify({'success': False, 'message': _already_registered_message(existing)}), 409
    return coordinator_save_student_registration()
