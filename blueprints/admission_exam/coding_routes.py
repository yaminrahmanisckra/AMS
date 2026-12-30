"""QR-coded answer scripts for the admission written exam.

Flow:
1. The chairman prints one A4 cover per script (``covers.pdf``). Both parts of
   a cover carry the same random code and QR.
2. In the hall, an invigilator scans the QR on a phone and types the roll the
   candidate wrote. The link (code -> candidate) is stored secretly.
3. Examiners enter marks in a table of codes. They never see a roll.
4. The chairman reveals the rolls with one click: totals are copied to the
   candidates' written marks, and the table then shows roll and name.
"""
import io
import json
import math
import re
from datetime import datetime
from functools import wraps

from flask import (
    abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for,
)
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from extensions import db
from role_utils import has_stored_admin, is_admin
from utils.audit import write_audit

from . import admission_exam_bp
from user_models import User

from .models import (
    AdmissionCandidate, AdmissionCommitteeMember, AdmissionCycle, AdmissionQuestionExaminer,
    AdmissionScriptCode, AdmissionWrittenSheet,
)
from .routes import (
    _apply_candidate_marks, _can_access_cycle, _result_list_candidates, _rl_safe_text,
    _roll_numeric_part, _seat_label_shaped_text, _seat_label_text,
    _sort_by_roll, _user_is_committee_eligible, _user_is_manager, cycle_access_required,
)
from .script_codes import display_code, new_code, normalize_code
from .script_cover import DEFAULT_INSTRUCTIONS

SPARE_RATIO = 0.05
MAX_COVERS = 2000


# --- Access ---------------------------------------------------------------

def _membership(cycle):
    if not current_user.is_authenticated:
        return None
    return AdmissionCommitteeMember.query.filter_by(
        cycle_id=cycle.id, user_id=current_user.id,
    ).first()


def _is_admin_user():
    return current_user.is_authenticated and (is_admin(current_user) or has_stored_admin(current_user))


def _is_chairman(cycle):
    if _is_admin_user():
        return True
    member = _membership(cycle)
    return bool(member and member.position == 'chairman')


def _can_link_codes(cycle):
    if _is_chairman(cycle):
        return True
    member = _membership(cycle)
    return bool(member and member.has_coding_duty('invigilator'))


def _can_mark_codes(cycle):
    if _is_chairman(cycle):
        return True
    member = _membership(cycle)
    return bool(member and member.has_coding_duty('examiner'))


def _my_examiner_questions(cycle):
    """Question ids the current user has accepted to mark (invited examiners)."""
    if not current_user.is_authenticated:
        return set()
    return {
        row.question_id for row in AdmissionQuestionExaminer.query.filter_by(
            cycle_id=cycle.id, user_id=current_user.id, status='accepted',
        ).all()
    }


def _marks_view(json_reply=False):
    """Decorator for the marks pages: the committee (all questions) or an
    invited examiner (only the questions they accepted).

    The view gets ``(cycle, committee, mine)``; ``mine`` is empty for the committee.
    """
    def decorator(view):
        @wraps(view)
        def wrapped(cycle_id, *args, **kwargs):
            cycle = AdmissionCycle.query.get_or_404(cycle_id)
            committee = _can_access_cycle(cycle) and _can_mark_codes(cycle)
            mine = set() if committee else _my_examiner_questions(cycle)
            if not committee and not mine:
                if json_reply:
                    return jsonify({'ok': False, 'message': 'You are not an examiner of this exam.'}), 403
                abort(403)
            return view(cycle, committee, mine, *args, **kwargs)
        return wrapped
    return decorator


def _can_print_covers(cycle):
    """Chairman, any committee member of this cycle, or a manager may print covers."""
    return _is_chairman(cycle) or _membership(cycle) is not None or _user_is_manager()


def _can_see_coding(cycle):
    return _can_link_codes(cycle) or _can_mark_codes(cycle) or _can_print_covers(cycle)


def _require(check, *, json_reply=False):
    """Decorator for cycle views: 403 unless ``check(cycle)`` is true."""
    def decorator(view):
        @wraps(view)
        def wrapped(cycle, *args, **kwargs):
            if not check(cycle):
                if json_reply:
                    return jsonify({'ok': False, 'message': 'You do not have this coding duty.'}), 403
                abort(403)
            return view(cycle, *args, **kwargs)
        return wrapped
    return decorator


# --- Marks sheet ----------------------------------------------------------

def _default_questions():
    return [{'id': 'q1', 'label': 'Question 1', 'parts': [{'id': 'q1p1', 'label': 'Marks', 'allocated': None}]}]


def _load_sheet(cycle, lock=False):
    """(sheet, questions, rows). ``lock`` holds the row until commit so saves queue up."""
    query = AdmissionWrittenSheet.query.filter_by(cycle_id=cycle.id)
    sheet = (query.with_for_update() if lock else query).first()
    data = {}
    if sheet and sheet.marks_data:
        try:
            data = json.loads(sheet.marks_data) or {}
        except (TypeError, ValueError):
            data = {}
    questions = data.get('questions') or _default_questions()
    rows = {}
    for row in data.get('rows') or []:
        code = row.get('code')
        if code:
            rows[code] = {'marks': row.get('marks') or {}, 'total': row.get('total')}
    return sheet, questions, rows


def _to_float(value):
    if value is None or str(value).strip() == '':
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _clean_questions(raw):
    """Keep only well-formed questions and parts; allocated must be a number >= 0."""
    questions = []
    seen_q = set()
    for q in raw if isinstance(raw, list) else []:
        if not isinstance(q, dict):
            continue
        label = str(q.get('label') or '').strip()[:60]
        if not label or label in seen_q:
            continue
        seen_q.add(label)
        parts = []
        seen_p = set()
        for p in q.get('parts') or []:
            if not isinstance(p, dict):
                continue
            p_label = str(p.get('label') or '').strip()[:30]
            if not p_label or p_label in seen_p:
                continue
            seen_p.add(p_label)
            allocated = _to_float(p.get('allocated'))
            if allocated is not None and allocated < 0:
                allocated = None
            parts.append({'id': str(p.get('id') or '')[:40], 'label': p_label, 'allocated': allocated})
        if parts:
            questions.append({'id': str(q.get('id') or '')[:40], 'label': label, 'parts': parts})
    _fill_ids(questions)
    return questions


def _fill_ids(questions):
    """Every question and part gets a unique id (examiners are assigned by question id)."""
    used = set()
    for n, q in enumerate(questions, start=1):
        qid = q.get('id') or ''
        k = n
        while not qid or qid in used:
            qid = f'q{k}'
            k += 1
        q['id'] = qid
        used.add(qid)
        part_ids = set()
        for m, p in enumerate(q['parts'], start=1):
            pid = p.get('id') or ''
            k = m
            while not pid or pid in part_ids:
                pid = f'{qid}p{k}'
                k += 1
            p['id'] = pid
            part_ids.add(pid)
    return questions


def _remap_rows(rows, old_questions, new_questions):
    """Carry stored marks (kept by label) over renamed questions and parts, by id.

    A question with a new id starts empty, even if it reuses an old label.
    Questions saved before ids existed are matched by label.
    """
    old_by_id = {q['id']: q for q in old_questions if q.get('id')}
    old_without_id = {q['label']: q for q in old_questions if not q.get('id')}
    for row in rows.values():
        old = row.get('marks') if isinstance(row.get('marks'), dict) else {}
        new = {}
        for q in new_questions:
            oq = old_by_id.get(q.get('id')) or old_without_id.get(q['label'])
            src = old.get(oq['label']) if oq else None
            src = src if isinstance(src, dict) else {}
            old_parts = {p['id']: p for p in (oq['parts'] if oq else []) if p.get('id')}
            new[q['label']] = {}
            for p in q['parts']:
                op = old_parts.get(p.get('id'))
                if op is None and oq is not None and not oq.get('id'):
                    op = p   # legacy: same part label
                value = src.get(op['label']) if op else None
                new[q['label']][p['label']] = '' if value is None else str(value)
        row['marks'] = new
    return rows


def _clean_marks(raw, questions):
    """Marks for the current questions only, as strings (blank = not entered)."""
    marks = {}
    raw = raw if isinstance(raw, dict) else {}
    for q in questions:
        part_marks = raw.get(q['label']) if isinstance(raw.get(q['label']), dict) else {}
        marks[q['label']] = {
            p['label']: str(part_marks.get(p['label']) if part_marks.get(p['label']) is not None else '').strip()[:10]
            for p in q['parts']
        }
    return marks


def _row_total(marks):
    values = [
        _to_float(v)
        for part_marks in (marks or {}).values() if isinstance(part_marks, dict)
        for v in part_marks.values()
    ]
    values = [v for v in values if v is not None]
    if not values:
        return None
    return round(sum(values), 2)


def _mark_violations(questions, rows, only=None):
    """Marks above the allocation, negative, not a number, or with no allocation set.

    ``only``: a set of (code, question label, part label) to check; None = every mark.
    """
    allocated = {
        (q['label'], p['label']): p['allocated'] for q in questions for p in q['parts']
    }
    problems = []
    for code in sorted(rows):
        for q_label, part_marks in (rows[code].get('marks') or {}).items():
            for p_label, raw in (part_marks or {}).items():
                if raw is None or str(raw).strip() == '':
                    continue
                if only is not None and (code, q_label, p_label) not in only:
                    continue
                value = _to_float(raw)
                suffix = f' ({p_label})' if p_label != 'Marks' else ''
                where = f'{display_code(code)}: {q_label}{suffix}'
                if value is None or value < 0:
                    problems.append(f'{where} is not a valid mark')
                    continue
                cap = allocated.get((q_label, p_label))
                if cap is None:
                    problems.append(f'{where} has marks but allocated marks are not set')
                elif value > cap:
                    problems.append(f'{where} has {value:g} (allocated {cap:g})')
    return problems


def _save_sheet(cycle, sheet, questions, rows):
    payload = {
        'questions': questions,
        'rows': [{'code': code, **rows[code]} for code in sorted(rows)],
    }
    if sheet is None:
        sheet = AdmissionWrittenSheet(cycle_id=cycle.id)
        db.session.add(sheet)
    sheet.marks_data = json.dumps(payload, ensure_ascii=False)
    sheet.updated_by = current_user.id
    sheet.updated_at = datetime.utcnow()
    return sheet


# --- Helpers --------------------------------------------------------------

def _eligible_with_roll(cycle):
    return [c for c in _result_list_candidates(cycle, 'eligible') if (c.roll_no or '').strip()]


def _find_candidate_by_roll(cycle, typed):
    """Match the typed roll exactly, or by its number when the cycle uses a prefix."""
    typed = (typed or '').strip()
    if not typed:
        return None
    candidates = _eligible_with_roll(cycle)
    for c in candidates:
        if c.roll_no.strip().upper() == typed.upper():
            return c
    number = _roll_number(typed, cycle.roll_prefix or '')
    if number is None:
        return None
    matches = _roll_number_matches(cycle, candidates, number)
    return matches[0] if len(matches) == 1 else None


def _roll_number_matches(cycle, candidates, number):
    return [c for c in candidates if _roll_numeric_part(c.roll_no.strip(), cycle.roll_prefix or '') == number]


def _roll_number(typed, prefix):
    """Number part of a typed or scanned roll; the prefix (any case) is ignored."""
    text = re.sub(r'\s', '', typed or '')
    clean_prefix = re.sub(r'\s', '', prefix or '')
    if clean_prefix and text.upper().startswith(clean_prefix.upper()):
        text = text[len(clean_prefix):]
    digits = re.sub(r'\D', '', text)
    return int(digits) if digits else None


def _code_counts(cycle, rows=None):
    codes = AdmissionScriptCode.query.filter_by(cycle_id=cycle.id).all()
    if rows is None:
        _sheet, _questions, rows = _load_sheet(cycle)
    linked = {c.code for c in codes if c.candidate_id}
    marked = {code for code, row in rows.items() if row.get('total') is not None}
    eligible = _eligible_with_roll(cycle)
    linked_candidate_ids = {c.candidate_id for c in codes if c.candidate_id}
    return {
        'printed': len(codes),
        'linked': len(linked),
        'marked': len(marked),
        'eligible': len(eligible),
        'marked_not_linked': sorted(marked - linked),
        'linked_not_marked': sorted(linked - marked),
        'absent': [c for c in eligible if c.id not in linked_candidate_ids],
    }


def _numbered_codes(cycle):
    """[(cover number, code)] for every code of the cycle, in printing order."""
    rows = AdmissionScriptCode.query.filter_by(cycle_id=cycle.id).order_by(AdmissionScriptCode.id).all()
    return [(i, row.code) for i, row in enumerate(rows, start=1)]


def _new_codes(cycle, count):
    """Create ``count`` brand-new codes; returns them numbered after the existing ones."""
    start = AdmissionScriptCode.query.filter_by(cycle_id=cycle.id).count()
    codes = []
    while len(codes) < count:
        code = new_code()
        if code in codes or AdmissionScriptCode.query.filter_by(code=code).first():
            continue
        db.session.add(AdmissionScriptCode(cycle_id=cycle.id, code=code))
        db.session.flush()  # keep the id order equal to the cover number
        codes.append(code)
    cycle.coding_enabled = True
    # The marks sheet exists before marking starts, so examiners can lock it on save.
    if not AdmissionWrittenSheet.query.filter_by(cycle_id=cycle.id).first():
        db.session.add(AdmissionWrittenSheet(cycle_id=cycle.id))
    db.session.commit()
    return [(start + i, code) for i, code in enumerate(codes, start=1)]


def _visible_codes(cycle, rows):
    """Codes shown in the marks table: linked ones and any that already have marks."""
    linked = {
        row.code for row in AdmissionScriptCode.query.filter(
            AdmissionScriptCode.cycle_id == cycle.id,
            AdmissionScriptCode.candidate_id.isnot(None),
        ).all()
    }
    return sorted(linked | set(rows))


# --- Pages ----------------------------------------------------------------

@admission_exam_bp.route('/cycle/<int:cycle_id>/coding')
@login_required
@cycle_access_required
@_require(_can_see_coding)
def coding_dashboard(cycle):
    counts = _code_counts(cycle)
    is_chair = _is_chairman(cycle)
    mapping = []
    if is_chair and cycle.rolls_revealed_at:
        _sheet, _questions, rows = _load_sheet(cycle)
        linked = AdmissionScriptCode.query.filter(
            AdmissionScriptCode.cycle_id == cycle.id,
            AdmissionScriptCode.candidate_id.isnot(None),
        ).all()
        mapping = [
            {'code': display_code(r.code), 'raw': r.code, 'candidate': r.candidate,
             'total': (rows.get(r.code) or {}).get('total')}
            for r in linked
        ]
        order = {c.id: i for i, c in enumerate(_sort_by_roll(cycle, [m['candidate'] for m in mapping]))}
        mapping.sort(key=lambda m: order.get(m['candidate'].id, 0))
    # First print: eligible + 5% spare. Later prints add only extra covers.
    if counts['printed']:
        default_count = 10
    else:
        default_count = max(1, math.ceil(counts['eligible'] * (1 + SPARE_RATIO))) if counts['eligible'] else 10
    members = cycle.committee_members.all()
    return render_template(
        'admission_exam/coding_dashboard.html',
        cycle=cycle, counts=counts, is_chair=is_chair, can_print=_can_print_covers(cycle),
        can_link=_can_link_codes(cycle), can_mark=_can_mark_codes(cycle),
        can_set_duty=is_chair or _user_is_manager(),
        default_count=default_count, mapping=mapping, members=members,
        default_instructions='\n'.join(DEFAULT_INSTRUCTIONS),
        display_code=display_code,
    )


_COVER_LOGO_CACHE = {}


def _cover_logo_png():
    """Khulna University logo as grey-scale PNG bytes (covers are black and white)."""
    import os
    from PIL import Image
    from .routes import _ku_logo_for_reportlab_stamp

    try:
        path = _ku_logo_for_reportlab_stamp('ku_univ_logo_cover_v1.png')
        if not path or not os.path.isfile(path):
            return None
        key = (path, os.path.getmtime(path))
        if key not in _COVER_LOGO_CACHE:
            image = Image.open(path).convert('RGBA')
            bbox = image.getchannel('A').getbbox()   # drop transparent margins first
            if bbox:
                image = image.crop(bbox)
            image.thumbnail((400, 400))
            page = Image.new('RGBA', image.size, 'white')
            page.alpha_composite(image)
            grey = page.convert('L')
            # The SVG is rendered onto a larger canvas: crop to the crest itself,
            # or it prints tiny inside its box.
            box = grey.point(lambda v: 255 if v < 245 else 0).getbbox()
            if box:
                grey = grey.crop(box)
            out = io.BytesIO()
            grey.save(out, 'PNG')
            _COVER_LOGO_CACHE.clear()
            _COVER_LOGO_CACHE[key] = out.getvalue()
        return _COVER_LOGO_CACHE[key]
    except Exception:
        current_app.logger.exception('Cover logo could not be prepared')
        return None


@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/covers.pdf', methods=['GET', 'POST'])
@login_required
@cycle_access_required
@_require(_can_print_covers)
def coding_covers_pdf(cycle):
    from utils.tenant import current_tenant
    from .script_cover import clean_instructions, render_script_covers_pdf

    back = redirect(url_for('admission_exam.coding_dashboard', cycle_id=cycle.id))
    action = request.values.get('action') or ('again' if request.values.get('from') else 'new')
    if action == 'again':
        # Download again: covers already made, by cover number (same codes as before).
        numbered = _numbered_codes(cycle)
        first = request.values.get('from', type=int) or 0
        last = request.values.get('to', type=int) or 0
        if not numbered or first < 1 or last < first or last > len(numbered):
            flash(f'Choose cover numbers between 1 and {len(numbered)}.', 'warning')
            return back
        if last - first + 1 > MAX_COVERS:
            flash(f'Download at most {MAX_COVERS} covers at a time.', 'warning')
            return back
        codes = numbered[first - 1:last]
        action, label = 'admission_coding_covers_reprint', f'{first}-{last}'
    else:
        count = request.values.get('count', type=int) or 0
        if count < 1 or count > MAX_COVERS:
            flash(f'Enter a number of covers from 1 to {MAX_COVERS}.', 'warning')
            return back
        codes = _new_codes(cycle, count)
        action, label = 'admission_coding_covers', f'{codes[0][0]}-{codes[-1][0]}'
    tenant = current_tenant()
    title = (request.values.get('title') or '').strip()[:150] or cycle.name
    instructions = [_seat_label_text(item) for item in clean_instructions(request.values.get('instructions'))]
    pdf_bytes = render_script_covers_pdf(
        _seat_label_text(title), codes, _seat_label_shaped_text,
        roll_digits=_cover_roll_digits(cycle) if cycle.coding_omr_enabled else None,
        roll_prefix=cycle.roll_prefix or '',
        university=_seat_label_text(getattr(tenant, 'university_name', '') or 'Khulna University'),
        discipline=_seat_label_text(getattr(tenant, 'name', '') or ''),
        instructions=instructions or None,
        logo=_cover_logo_png(),
    )
    write_audit(action, 'admission_cycle', cycle.id, extra={'covers': label})
    return send_file(
        io.BytesIO(pdf_bytes), mimetype='application/pdf', as_attachment=True,
        download_name=f'answer_script_covers_{cycle.id}_no{label}.pdf',
    )


@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/duty/<int:member_id>', methods=['POST'])
@login_required
@cycle_access_required
def coding_set_duty(cycle, member_id):
    if not (_is_chairman(cycle) or _user_is_manager()):
        abort(403)
    member = AdmissionCommitteeMember.query.get_or_404(member_id)
    if member.cycle_id != cycle.id:
        abort(404)
    member.coding_duty = AdmissionCommitteeMember.pack_coding_duties(request.form.getlist('coding_duty'))
    db.session.commit()
    name = member.user.full_name if member.user else 'Member'
    duties = ' + '.join(d.title() for d in member.coding_duties) or 'none'
    flash(f'Coding duty for {name}: {duties}.', 'success')
    if request.form.get('back') == 'cycle':
        return redirect(url_for('admission_exam.cycle_detail', cycle_id=cycle.id) + '#settings-committee')
    return redirect(url_for('admission_exam.coding_dashboard', cycle_id=cycle.id))


# --- Linking in the hall --------------------------------------------------

@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/link')
@login_required
@cycle_access_required
@_require(_can_link_codes)
def coding_link(cycle):
    from .script_cover import ROLL_GRID_LAYOUT
    return render_template(
        'admission_exam/coding_link.html', cycle=cycle,
        roll_grid_layout=ROLL_GRID_LAYOUT if cycle.coding_omr_enabled else None,
    )


@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/omr', methods=['POST'])
@login_required
@cycle_access_required
@_require(_can_print_covers)
def coding_set_omr(cycle):
    """Turn the roll bubbles on covers (and their reading on the link page) on or off."""
    cycle.coding_omr_enabled = request.form.get('enabled') == '1'
    db.session.commit()
    write_audit('admission_coding_omr', 'admission_cycle', cycle.id,
                extra={'enabled': bool(cycle.coding_omr_enabled)})
    if cycle.coding_omr_enabled:
        flash('Roll bubbles ON: covers printed from now on have the bubble grid, and the link page reads it.', 'success')
    else:
        flash('Roll bubbles OFF: covers have only the Roll No. box, and the roll is typed on the link page.', 'info')
    return redirect(url_for('admission_exam.coding_dashboard', cycle_id=cycle.id))


def _cover_roll_digits(cycle):
    """Bubble columns on the covers: as many digits as the cycle's longest roll number."""
    from .script_cover import roll_grid_digits
    prefix = cycle.roll_prefix or ''
    tails = []
    for c in cycle.candidates.filter(AdmissionCandidate.roll_no.isnot(None)).all():
        roll = (c.roll_no or '').strip()
        tail = roll[len(prefix):] if prefix and roll.upper().startswith(prefix.upper()) else roll
        match = re.search(r'(\d+)$', tail)
        if match:
            tails.append(match.group(1))
    if not tails:
        tails.append(re.sub(r'\D', '', cycle.format_roll_number(cycle.roll_start or 1)[len(prefix):]))
    return roll_grid_digits(tails)


@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/link/api', methods=['POST'])
@login_required
@cycle_access_required
@_require(_can_link_codes, json_reply=True)
def coding_link_api(cycle):
    """Link a code to a roll. Replies never contain a roll or a name."""
    data = request.get_json(silent=True) or {}
    if cycle.rolls_revealed_at:
        return jsonify({'ok': False, 'message': 'Rolls are already revealed. Ask the chairman.'}), 409
    code = normalize_code(data.get('code'))
    if not code:
        return jsonify({'ok': False, 'message': 'Not a valid code. Check it and type it again.'}), 400
    row = AdmissionScriptCode.query.filter_by(cycle_id=cycle.id, code=code).first()
    if not row:
        return jsonify({'ok': False, 'message': 'This code is not from this exam.'}), 404
    if row.candidate_id:
        return jsonify({'ok': False, 'field': 'code', 'reason': 'code_taken',
                        'message': 'This code is already linked. Ask the chairman to fix a mistake.'}), 409
    typed_roll = re.sub(r'\s', '', str(data.get('roll') or ''))[:30]
    candidate = _find_candidate_by_roll(cycle, typed_roll)
    if not candidate:
        number = _roll_number(typed_roll, cycle.roll_prefix or '')
        if number is not None and len(_roll_number_matches(cycle, _eligible_with_roll(cycle), number)) > 1:
            return jsonify({'ok': False, 'field': 'roll', 'reason': 'roll_ambiguous',
                            'message': f'More than one roll has the number {number}. Ask the chairman.'}), 409
        return jsonify({'ok': False, 'field': 'roll', 'reason': 'roll_unknown',
                        'message': f'Roll {typed_roll} is not on the eligible list. Check the roll on Part 1.'}), 404
    # One roll, one script. The reply names the roll typed here, never the other code.
    roll_taken = {
        'ok': False, 'field': 'roll', 'reason': 'roll_taken',
        'message': f'Roll {candidate.roll_no} is already linked to another script. '
                   'Not saved. Keep this script aside and tell the chairman.',
    }

    def duplicate_roll():
        write_audit('admission_coding_duplicate_roll', 'admission_cycle', cycle.id,
                    extra={'code': code, 'candidate_id': candidate.id})
        return jsonify(roll_taken), 409

    if AdmissionScriptCode.query.filter_by(cycle_id=cycle.id, candidate_id=candidate.id).first():
        return duplicate_roll()
    # Conditional update: if another phone linked this code a moment ago, nothing changes.
    changed = AdmissionScriptCode.query.filter(
        AdmissionScriptCode.id == row.id,
        AdmissionScriptCode.candidate_id.is_(None),
    ).update(
        {'candidate_id': candidate.id, 'linked_by': current_user.id, 'linked_at': datetime.utcnow()},
        synchronize_session=False,
    )
    if not changed:
        db.session.rollback()
        return jsonify({'ok': False, 'message': 'This code was just linked from another phone. Ask the chairman.'}), 409
    try:
        db.session.commit()
    except IntegrityError:
        # The same roll was linked to another code at the same moment (unique per cycle).
        db.session.rollback()
        return duplicate_roll()
    return jsonify({'ok': True, 'message': f'Saved \u2713  {display_code(code)}'})


@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/unlink', methods=['POST'])
@login_required
@cycle_access_required
@_require(_is_chairman)
def coding_unlink(cycle):
    code = normalize_code(request.form.get('code'))
    row = AdmissionScriptCode.query.filter_by(cycle_id=cycle.id, code=code).first() if code else None
    if not row or not row.candidate_id:
        flash('That code is not linked.', 'warning')
        return redirect(url_for('admission_exam.coding_dashboard', cycle_id=cycle.id))
    if cycle.rolls_revealed_at:
        flash('Hide the rolls before changing a link.', 'warning')
        return redirect(url_for('admission_exam.coding_dashboard', cycle_id=cycle.id))
    write_audit('admission_coding_unlink', 'admission_script_code', row.id,
                before={'code': row.code, 'candidate_id': row.candidate_id})
    row.candidate_id = None
    row.linked_by = None
    row.linked_at = None
    db.session.commit()
    flash(f'Code {display_code(code)} unlinked. Link it again from the phone page.', 'success')
    return redirect(url_for('admission_exam.coding_dashboard', cycle_id=cycle.id))


# --- Marks by code --------------------------------------------------------

@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/marks')
@login_required
@_marks_view()
def coding_marks(cycle, committee, mine):
    _sheet, questions, rows = _load_sheet(cycle)
    _fill_ids(questions)
    if not committee:
        # An invited examiner sees only the questions given to them: no other marks, no totals.
        questions = [q for q in questions if q['id'] in mine]
    is_chair = committee and _is_chairman(cycle)
    revealed = bool(cycle.rolls_revealed_at)
    people = {}
    if revealed and is_chair:
        for r in AdmissionScriptCode.query.filter(
            AdmissionScriptCode.cycle_id == cycle.id,
            AdmissionScriptCode.candidate_id.isnot(None),
        ).all():
            people[r.code] = {'roll': r.candidate.roll_no or '', 'name': r.candidate.full_name or ''}
    labels = {q['label'] for q in questions}
    table_rows = [
        {
            'code': code,
            'display': display_code(code),
            'marks': {k: v for k, v in ((rows.get(code) or {}).get('marks') or {}).items() if k in labels},
            **people.get(code, {}),
        }
        for code in _visible_codes(cycle, rows)
    ]
    return render_template(
        'admission_exam/coding_marks.html',
        cycle=cycle, questions=questions, table_rows=table_rows,
        is_chair=is_chair, committee=committee, revealed=revealed, show_people=revealed and is_chair,
        counts=_code_counts(cycle, rows) if is_chair else None,
        examiners=_examiner_map(cycle) if committee else {},
        examiner_choices=_examiner_choices() if committee and not revealed else [],
        display_code=display_code,
    )


@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/marks/auto-save', methods=['POST'])
@login_required
@_marks_view(json_reply=True)
def coding_marks_autosave(cycle, committee, mine):
    """Save the question layout (committee only) and the changed marks, cell by cell.

    ``cells`` = [{code, q: question id, p: part id, v: mark}]. Only the cells sent
    are written, so examiners of different questions never overwrite each other.
    """
    if cycle.rolls_revealed_at:
        return jsonify({'ok': False, 'message': 'Rolls are revealed; marks are locked.'}), 423
    data = request.get_json(silent=True) or {}
    # Row lock: two examiners saving at once are merged one after the other, never lost.
    sheet, old_questions, rows = _load_sheet(cycle, lock=True)
    questions = None
    if committee and data.get('questions') is not None:
        questions = _clean_questions(data.get('questions')) or None
    layout_changed = questions is not None
    if questions is None:   # examiners never change the layout
        questions = _fill_ids(json.loads(json.dumps(old_questions)))
    rows = _remap_rows(rows, old_questions, questions)

    by_id = {q['id']: q for q in questions}
    valid_codes = {r.code for r in AdmissionScriptCode.query.filter_by(cycle_id=cycle.id).all()}
    unknown, refused, touched = [], 0, set()
    cells = list(data.get('cells') or [])
    if committee:
        # Whole rows keyed by label (pages opened before the cell-by-cell save).
        by_label = {q['label']: q for q in questions}
        for row in data.get('rows') or []:
            row = row if isinstance(row, dict) else {}
            marks = row.get('marks') if isinstance(row.get('marks'), dict) else {}
            if not marks:
                cells.append({'code': row.get('code'), 'q': '', 'p': '', 'v': '', 'row_only': True})
            for q_label, part_marks in marks.items():
                q = by_label.get(q_label)
                if not q or not isinstance(part_marks, dict):
                    continue
                for part in q['parts']:
                    if part['label'] in part_marks:
                        cells.append({'code': row.get('code'), 'q': q['id'], 'p': part['id'], 'v': part_marks[part['label']]})
    for cell in cells:
        cell = cell if isinstance(cell, dict) else {}
        code = normalize_code(cell.get('code'))
        if not code or code not in valid_codes:
            unknown.append(str(cell.get('code') or '')[:20])
            continue
        if cell.get('row_only'):
            rows.setdefault(code, {'marks': {}})
            continue
        q = by_id.get(str(cell.get('q') or ''))
        part = next((p for p in (q['parts'] if q else []) if p['id'] == str(cell.get('p') or '')), None)
        if q is None or part is None or (not committee and q['id'] not in mine):
            refused += 1
            continue
        value = cell.get('v')
        value = '' if value is None else str(value).strip()[:10]
        row = rows.setdefault(code, {'marks': {}})
        row.setdefault('marks', {}).setdefault(q['label'], {})[part['label']] = value
        touched.add((code, q['label'], part['label']))
    for code in {c for c, _q, _p in touched}:
        rows.setdefault(code, {'marks': {}})
    # Re-shape every row to the current questions and recompute totals here.
    for code, row in rows.items():
        row['marks'] = _clean_marks(row.get('marks'), questions)
        row['total'] = _row_total(row['marks'])
    problems = _mark_violations(questions, rows, None if committee else touched)
    if problems:
        return jsonify({'ok': False, 'message': 'Allocated marks problems:\n' + '\n'.join(problems[:20])}), 400
    _save_sheet(cycle, sheet, questions, rows)
    if layout_changed:
        # A removed question takes its examiner invitation with it.
        AdmissionQuestionExaminer.query.filter(
            AdmissionQuestionExaminer.cycle_id == cycle.id,
            AdmissionQuestionExaminer.status.in_(AdmissionQuestionExaminer.ACTIVE),
            AdmissionQuestionExaminer.question_id.notin_(list(by_id)),
        ).update({'status': 'cancelled'}, synchronize_session=False)
    try:
        db.session.commit()
    except IntegrityError:
        # First save of a new sheet raced another first save; the next edit retries.
        db.session.rollback()
        return jsonify({'ok': False, 'message': 'Another examiner saved at the same moment. Your changes will be sent again.'}), 409
    reply = {'ok': True, 'message': 'Saved'}
    if committee:
        reply['totals'] = {code: rows[code]['total'] for code in rows}
    if unknown:
        reply['unknown'] = unknown
    if refused:
        reply['refused'] = refused
        reply['message'] = f'Saved; {refused} mark(s) were not yours to enter and were skipped.'
    return jsonify(reply)


@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/check-code')
@login_required
@_marks_view(json_reply=True)
def coding_check_code(cycle, committee, mine):
    """Is this a code of this exam? Used to add a row for a scanned script."""
    code = normalize_code(request.args.get('code'))
    if not code or not AdmissionScriptCode.query.filter_by(cycle_id=cycle.id, code=code).first():
        return jsonify({'ok': False, 'message': 'Not a code of this exam.'}), 404
    return jsonify({'ok': True, 'code': code, 'display': display_code(code)})


# --- Examiners per question -----------------------------------------------

def _examiner_choices():
    """Teachers who can be invited to mark a question (accounts linked to a teacher)."""
    users = User.query.filter(User.teacher_id.isnot(None)).order_by(User.full_name).all()
    return [{'id': u.id, 'name': u.full_name} for u in users if _user_is_committee_eligible(u)]


def _examiner_map(cycle):
    """{question id: {invite, user, name, status}}: the latest invitation per question."""
    out = {}
    for row in AdmissionQuestionExaminer.query.filter(
        AdmissionQuestionExaminer.cycle_id == cycle.id,
        AdmissionQuestionExaminer.status != 'cancelled',
    ).order_by(AdmissionQuestionExaminer.id).all():
        out[row.question_id] = {
            'invite': row.id, 'user': row.user_id,
            'name': row.user.full_name if row.user else '', 'status': row.status,
        }
    return out


@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/examiner', methods=['POST'])
@login_required
@_marks_view(json_reply=True)
def coding_set_examiner(cycle, committee, mine):
    """Invite a teacher to mark one question, or take the question back (user 0)."""
    if not committee:
        return jsonify({'ok': False, 'message': 'Only the committee assigns examiners.'}), 403
    if cycle.rolls_revealed_at:
        return jsonify({'ok': False, 'message': 'Rolls are revealed; marking is closed.'}), 423
    data = request.get_json(silent=True) or {}
    question_id = str(data.get('question_id') or '')[:40]
    _sheet, questions, _rows = _load_sheet(cycle)
    _fill_ids(questions)
    question = next((q for q in questions if q['id'] == question_id), None)
    if question is None:
        return jsonify({'ok': False, 'message': 'Save the question first, then choose its examiner.'}), 404
    try:
        user_id = int(data.get('user_id') or 0)
    except (TypeError, ValueError):
        user_id = 0
    user = None
    if user_id:
        user = User.query.get(user_id)
        if not user or not user.teacher_id or not _user_is_committee_eligible(user):
            return jsonify({'ok': False, 'message': 'Choose a teacher from the list.'}), 400
    active = AdmissionQuestionExaminer.query.filter(
        AdmissionQuestionExaminer.cycle_id == cycle.id,
        AdmissionQuestionExaminer.question_id == question_id,
        AdmissionQuestionExaminer.status != 'cancelled',
    ).all()
    if user and any(r.user_id == user.id and r.status in AdmissionQuestionExaminer.ACTIVE for r in active):
        return jsonify({'ok': True, 'examiner': _examiner_map(cycle).get(question_id)})
    for row in active:
        row.status = 'cancelled'
    if user:
        db.session.add(AdmissionQuestionExaminer(
            cycle_id=cycle.id, question_id=question_id, user_id=user.id,
            invited_by=current_user.id, status='invited',
        ))
    db.session.commit()
    write_audit(
        'admission_coding_examiner_set' if user else 'admission_coding_examiner_removed',
        'admission_cycle', cycle.id,
        extra={'question': question['label'], 'user_id': user.id if user else None},
    )
    return jsonify({'ok': True, 'examiner': _examiner_map(cycle).get(question_id)})


@admission_exam_bp.route('/examiner-invite/<int:invite_id>/<action>', methods=['POST'])
@login_required
def coding_examiner_respond(invite_id, action):
    """The invited teacher accepts or declines marking a question."""
    invite = AdmissionQuestionExaminer.query.get_or_404(invite_id)
    if invite.user_id != current_user.id:
        abort(403)
    back = redirect(url_for('class_management.my_invitations'))
    if action not in ('accept', 'decline'):
        abort(404)
    if invite.status == 'cancelled':
        flash('This invitation was withdrawn by the committee.', 'warning')
        return back
    invite.status = 'accepted' if action == 'accept' else 'declined'
    invite.responded_at = datetime.utcnow()
    db.session.commit()
    write_audit(f'admission_coding_examiner_{invite.status}', 'admission_cycle', invite.cycle_id,
                extra={'question_id': invite.question_id})
    if invite.status == 'accepted':
        flash('Invitation accepted. Enter the marks of your question against each code.', 'success')
        return redirect(url_for('admission_exam.coding_marks', cycle_id=invite.cycle_id))
    flash('Invitation declined.', 'info')
    return back


def examiner_invites_for_user(user):
    """Marking invitations of ``user`` for the Invitations page (not cancelled ones)."""
    rows = AdmissionQuestionExaminer.query.filter(
        AdmissionQuestionExaminer.user_id == user.id,
        AdmissionQuestionExaminer.status != 'cancelled',
    ).order_by(AdmissionQuestionExaminer.created_at.desc()).all()
    labels = {}
    out = []
    for row in rows:
        if row.cycle_id not in labels:
            _sheet, questions, _rows = _load_sheet(row.cycle)
            labels[row.cycle_id] = {q.get('id'): q['label'] for q in _fill_ids(questions)}
        out.append({
            'id': row.id,
            'cycle': row.cycle.name if row.cycle else '',
            'question': labels[row.cycle_id].get(row.question_id, 'Question removed'),
            'status': row.status,
            'inviter': row.inviter.full_name if row.inviter else '',
            'created_at': row.created_at,
            'locked': bool(row.cycle and row.cycle.rolls_revealed_at),
            'open_url': url_for('admission_exam.coding_marks', cycle_id=row.cycle_id),
        })
    return out


def pending_examiner_invites_count(user):
    return AdmissionQuestionExaminer.query.filter_by(user_id=user.id, status='invited').count()


# --- Reveal ---------------------------------------------------------------

@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/reveal', methods=['POST'])
@login_required
@cycle_access_required
@_require(_is_chairman)
def coding_reveal(cycle):
    if cycle.rolls_revealed_at:
        flash('Rolls are already revealed.', 'info')
        return redirect(url_for('admission_exam.coding_marks', cycle_id=cycle.id))
    _sheet, _questions, rows = _load_sheet(cycle)
    linked = AdmissionScriptCode.query.filter(
        AdmissionScriptCode.cycle_id == cycle.id,
        AdmissionScriptCode.candidate_id.isnot(None),
    ).all()
    copied = 0
    for link in linked:
        candidate = link.candidate
        total = (rows.get(link.code) or {}).get('total')
        _apply_candidate_marks(candidate, total, candidate.viva_marks, None)
        copied += 1 if total is not None else 0
    cycle.rolls_revealed_at = datetime.utcnow()
    cycle.rolls_revealed_by = current_user.id
    db.session.commit()
    write_audit('admission_coding_reveal', 'admission_cycle', cycle.id,
                extra={'linked': len(linked), 'marks_copied': copied})
    flash(f'Rolls revealed. Written marks copied for {copied} candidate(s).', 'success')
    return redirect(url_for('admission_exam.coding_marks', cycle_id=cycle.id))


@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/hide', methods=['POST'])
@login_required
@cycle_access_required
@_require(_is_chairman)
def coding_hide(cycle):
    cycle.rolls_revealed_at = None
    cycle.rolls_revealed_by = None
    db.session.commit()
    write_audit('admission_coding_hide', 'admission_cycle', cycle.id)
    flash('Rolls hidden again. Marks can be edited; reveal again to copy them.', 'success')
    return redirect(url_for('admission_exam.coding_marks', cycle_id=cycle.id))


def _export_scope(cycle, committee, mine):
    """(questions, rows, with_roll, with_name, with_total) for this user's marks exports.

    After the reveal the committee gets the roll, and the chairman also the name.
    An invited examiner gets only their own questions, no roll and no total.
    """
    _sheet, questions, rows = _load_sheet(cycle)
    _fill_ids(questions)
    if not committee:
        questions = [q for q in questions if q['id'] in mine]
    revealed = bool(cycle.rolls_revealed_at)
    with_roll = revealed and committee
    with_name = with_roll and _is_chairman(cycle)
    return questions, rows, with_roll, with_name, committee


def _export_rows(cycle, committee, mine, sort=None):
    """(lead, header, rows, with_roll, questions, with_total).

    Default order: roll after the reveal, else code. ``sort`` follows the page's
    Sort box: 'code', 'roll' (only with rolls) or 'total' (high first, only with totals).
    """
    questions, rows, with_roll, with_name, with_total = _export_scope(cycle, committee, mine)
    lead = ['SL', 'Code'] + (['Roll'] if with_roll else []) + (['Name'] if with_name else [])
    header = lead + [q['label'] + (f" ({p['label']})" if p['label'] != 'Marks' else '')
                     for q in questions for p in q['parts']]
    if with_total:
        header.append('Total')

    def marks_of(code):
        row = rows.get(code) or {}
        marks = row.get('marks') or {}
        cells = [_to_float((marks.get(q['label']) or {}).get(p['label'])) for q in questions for p in q['parts']]
        return cells + ([row.get('total')] if with_total else [])

    out = []
    if with_roll:
        links = {
            r.code: r.candidate for r in AdmissionScriptCode.query.filter(
                AdmissionScriptCode.cycle_id == cycle.id,
                AdmissionScriptCode.candidate_id.isnot(None),
            ).all()
        }
        code_of = {cand.id: code for code, cand in links.items()}
        for i, cand in enumerate(_sort_by_roll(cycle, list(links.values())), start=1):
            code = code_of[cand.id]
            line = [i, display_code(code), cand.roll_no or '']
            if with_name:
                line.append(cand.full_name or '')
            out.append(line + marks_of(code))
    else:
        for i, code in enumerate(_visible_codes(cycle, rows), start=1):
            out.append([i, display_code(code)] + marks_of(code))
    out = _sort_export_lines(out, sort, with_roll, with_total)
    return lead, header, out, with_roll, questions, with_total


def _sort_export_lines(lines, sort, with_roll, with_total):
    """Reorder export lines as the page's Sort box does, then renumber SL."""
    if sort == 'total' and with_total:
        def key(line):
            total = _to_float(line[-1])
            return (total is None, -(total or 0), str(line[1]))
        lines = sorted(lines, key=key)
    elif sort == 'code' and with_roll:
        lines = sorted(lines, key=lambda line: str(line[1]))
    else:
        return lines   # 'roll' or nothing: already in the default order
    return [[i] + line[1:] for i, line in enumerate(lines, start=1)]


def _signer_of(user, role):
    """{name, designation, role} for a signature box; designation from the teacher profile."""
    designation = ''
    if user is not None and getattr(user, 'teacher_id', None):
        from blueprints.class_management.models import Teacher
        teacher = Teacher.query.get(user.teacher_id)
        designation = (teacher.designation or '') if teacher else ''
    return {
        'name': _rl_safe_text(getattr(user, 'full_name', '') or '', fallback=''),
        'designation': _rl_safe_text(designation, fallback=''),
        'role': role,
    }


def _committee_signers(cycle):
    """Every committee member of the cycle: chairman first, then members, then officers."""
    order = {'chairman': 0, 'member': 1, 'officer': 2}
    members = sorted(cycle.committee_members.all(), key=lambda m: (order.get(m.position, 3), m.id))
    signers = [_signer_of(m.user, (m.position or 'member').title()) for m in members if m.user]
    return signers or [{'role': 'Chairman'}, {'role': 'Member'}, {'role': 'Member'}]


@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/marks.xlsx')
@login_required
@_marks_view()
def coding_marks_xlsx(cycle, committee, mine):
    """Marks per part (and total for the committee). Roll and name only for the chairman after reveal."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    lead, header, lines, with_people, _questions, _total = _export_rows(
        cycle, committee, mine, sort=request.args.get('sort'))
    wb = Workbook()
    ws = wb.active
    ws.title = 'Written marks'
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for line in lines:
        ws.append(line)
    ws.column_dimensions['B'].width = 12
    if 'Name' in lead:
        ws.column_dimensions['D'].width = 28
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    write_audit('admission_coding_marks_export', 'admission_cycle', cycle.id,
                extra={'format': 'xlsx', 'with_rolls': with_people})
    name = 'written_decoding' if with_people else 'written_marks_by_code'
    return send_file(
        buf, as_attachment=True,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        download_name=f'{name}_{cycle.id}.xlsx',
    )


@admission_exam_bp.route('/cycle/<int:cycle_id>/coding/marks.pdf')
@login_required
@_marks_view()
def coding_marks_pdf(cycle, committee, mine):
    """Written marks sheet: by code before the reveal, in roll order (with rolls) after it."""
    from utils.tenant import current_tenant
    from .marks_pdf import render_marks_pdf

    lead, _header, lines, with_roll, questions, with_total = _export_rows(
        cycle, committee, mine, sort=request.args.get('sort'))
    tenant = current_tenant()
    title = (request.args.get('title') or '').strip()[:150] or cycle.name
    letterhead = [
        _rl_safe_text(getattr(tenant, 'name', '') or '', fallback=''),
        _rl_safe_text(getattr(tenant, 'university_name', '') or 'Khulna University', fallback=''),
        _rl_safe_text(title, fallback=''),
        'Written Marks',
    ]
    if committee:
        signers = _committee_signers(cycle)
    else:
        signers = [_signer_of(current_user, 'Examiner')]
    notes = [f'Scripts: {len(lines)}']
    if with_total:
        # The committee's sheet shows only the total; an examiner's still shows their own question.
        lines = [line[:len(lead)] + [line[-1]] for line in lines]
        questions = []
    rl_lines = [[_rl_safe_text(v, fallback='') if isinstance(v, str) else v for v in line] for line in lines]
    pdf_bytes = render_marks_pdf(
        letterhead=letterhead, subtitle=None, notes=notes, lead=lead,
        questions=[{'label': _rl_safe_text(q['label'], fallback=''),
                    'parts': [{'label': _rl_safe_text(p['label'], fallback=''), 'allocated': p.get('allocated')}
                              for p in q['parts']]} for q in questions],
        lines=rl_lines, with_total=with_total, signers=signers,
        logo=_cover_logo_png(), footer=_rl_safe_text(title, fallback=''),
    )
    write_audit('admission_coding_marks_export', 'admission_cycle', cycle.id,
                extra={'format': 'pdf', 'with_rolls': with_roll})
    name = 'written_decoding' if with_roll else 'written_marks_by_code'
    return send_file(
        io.BytesIO(pdf_bytes), mimetype='application/pdf', as_attachment=True,
        download_name=f'{name}_{cycle.id}.pdf',
    )
