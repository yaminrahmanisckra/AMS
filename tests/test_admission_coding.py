"""QR-coded admission answer scripts: covers, linking, marks by code, reveal."""
import json

import fitz
import pytest

from blueprints.admission_exam.models import (
    AdmissionCandidate, AdmissionCommitteeMember, AdmissionCycle,
    AdmissionScriptCode, AdmissionWrittenSheet,
)
from blueprints.admission_exam.script_codes import (
    ALPHABET, display_code, new_code, normalize_code,
)
from extensions import db
from tests.conftest import TEST_PASSWORD, login_client
from user_models import User


def _user(username, role='teacher'):
    user = User(username=username, email=f'{username}@test.example', full_name=username.title(), role=role)
    user.set_password(TEST_PASSWORD)
    db.session.add(user)
    db.session.flush()
    return user


@pytest.fixture
def seeded(app):
    """Cycle with 3 eligible candidates (rolls 101-103), a chairman, an invigilator, an examiner."""
    with app.app_context():
        cycle = AdmissionCycle(name='LLM Admission 2027', public_token='llmcode', status='open', is_enabled=True)
        db.session.add(cycle)
        db.session.flush()
        users = {name: _user(name) for name in ('chair', 'invig', 'exam', 'member')}
        for name, position, duty in (
            ('chair', 'chairman', None), ('invig', 'member', 'invigilator'),
            ('exam', 'member', 'examiner'), ('member', 'member', None),
        ):
            db.session.add(AdmissionCommitteeMember(
                cycle_id=cycle.id, user_id=users[name].id, position=position, coding_duty=duty,
            ))
        cands = {}
        for i, roll in enumerate(('101', '102', '103'), start=1):
            c = AdmissionCandidate(
                cycle_id=cycle.id, application_id=f'A-{i}', pin_hash='x', full_name=f'SECRET NAME {i}',
                phone='017', roll_no=roll, application_status='eligible', viva_marks=10,
            )
            db.session.add(c)
            cands[roll] = c
        db.session.add(AdmissionCandidate(
            cycle_id=cycle.id, application_id='A-9', pin_hash='x', full_name='REJECTED',
            phone='017', roll_no='199', application_status='rejected',
        ))
        db.session.commit()
        return {'cycle_id': cycle.id, 'cands': {r: c.id for r, c in cands.items()}}


def _login(client, username):
    login_client(client, username, role='teacher', window_id=None)


def _print_codes(client, cycle_id, count=4):
    _login(client, 'chair')
    resp = client.get(f'/admission-exam/cycle/{cycle_id}/coding/covers.pdf?count={count}')
    assert resp.status_code == 200
    return resp


def _codes(app, cycle_id):
    with app.app_context():
        return [r.code for r in AdmissionScriptCode.query.filter_by(cycle_id=cycle_id).order_by(AdmissionScriptCode.id)]


def _link(client, cycle_id, code, roll):
    return client.post(f'/admission-exam/cycle/{cycle_id}/coding/link/api', json={'code': code, 'roll': roll})


# --- Codes ----------------------------------------------------------------

def test_codes_are_unique_and_check_character_catches_typos():
    codes = {new_code() for _ in range(2000)}
    assert len(codes) == 2000
    code = next(iter(codes))
    assert normalize_code(code) == code
    assert normalize_code(display_code(code).lower()) == code
    for pos in range(len(code)):
        for ch in ALPHABET:
            if ch == code[pos]:
                continue
            typo = code[:pos] + ch + code[pos + 1:]
            assert normalize_code(typo) is None
    assert normalize_code('ABC') is None
    assert normalize_code(code[:-1] + 'O') is None


# --- Covers ---------------------------------------------------------------

def test_cover_pdf_has_one_page_per_code_with_code_on_both_parts(app, client, seeded):
    resp = _print_codes(client, seeded['cycle_id'], count=3)
    codes = _codes(app, seeded['cycle_id'])
    assert len(codes) == 3
    doc = fitz.open(stream=resp.data, filetype='pdf')
    assert doc.page_count == 3
    for page, code in zip(doc, codes):
        text = page.get_text()
        assert text.count(display_code(code)) >= 2  # under the QR on Part 1 and Part 2.
        assert 'Roll Number' in text and 'Total marks obtained' in text and 'Tear here' in text
        assert 'Cover No.' not in text and 'Code No.' not in text
    with app.app_context():
        assert AdmissionCycle.query.get(seeded['cycle_id']).coding_enabled


def test_new_covers_never_repeat_and_lost_pdf_can_be_downloaded_again(app, client, seeded):
    cycle_id = seeded['cycle_id']
    _print_codes(client, cycle_id, count=4)
    first = _codes(app, cycle_id)
    resp = _print_codes(client, cycle_id, count=2)          # "10 more" case
    codes = _codes(app, cycle_id)
    assert len(codes) == 6 and codes[:4] == first and set(codes[4:]).isdisjoint(first)
    doc = fitz.open(stream=resp.data, filetype='pdf')
    assert doc.page_count == 2 and display_code(codes[4]) in doc[0].get_text()

    again = client.get(f'/admission-exam/cycle/{cycle_id}/coding/covers.pdf?from=1&to=4')
    assert again.status_code == 200
    doc = fitz.open(stream=again.data, filetype='pdf')
    assert doc.page_count == 4
    for page, (number, code) in zip(doc, enumerate(first, start=1)):
        assert display_code(code) in page.get_text()
    assert _codes(app, cycle_id) == codes                    # nothing new created
    assert client.get(f'/admission-exam/cycle/{cycle_id}/coding/covers.pdf?from=3&to=9').status_code == 302


def test_same_code_linked_from_two_phones_keeps_the_first(app, client, seeded):
    cycle_id = seeded['cycle_id']
    _print_codes(client, cycle_id, count=1)
    code = _codes(app, cycle_id)[0]
    _login(client, 'invig')
    assert _link(client, cycle_id, code, '101').status_code == 200
    second = _link(client, cycle_id, code, '102')
    assert second.status_code == 409
    with app.app_context():
        assert AdmissionScriptCode.query.filter_by(code=code).first().candidate_id == seeded['cands']['101']


def test_committee_members_print_covers(app, client, seeded):
    cycle_id = seeded['cycle_id']
    for name in ('exam', 'member'):
        _login(client, name)
        assert client.get(f'/admission-exam/cycle/{cycle_id}/coding/covers.pdf?count=1').status_code == 200
        assert 'Print answer script covers' in client.get(f'/admission-exam/cycle/{cycle_id}/coding').get_data(as_text=True)
    # Only the chairman fixes links and reveals rolls.
    assert client.post(f'/admission-exam/cycle/{cycle_id}/coding/reveal').status_code == 403


# --- Linking --------------------------------------------------------------

def test_link_rules_and_reply_never_shows_roll_or_name(app, client, seeded):
    cycle_id = seeded['cycle_id']
    _print_codes(client, cycle_id, count=3)
    a, b, c = _codes(app, cycle_id)
    _login(client, 'invig')

    ok = _link(client, cycle_id, display_code(a).lower(), '101')
    body = ok.get_json()
    assert ok.status_code == 200 and body['ok']
    assert '101' not in json.dumps(body) and 'SECRET' not in json.dumps(body)

    dup_code = _link(client, cycle_id, a, '102')
    assert dup_code.status_code == 409 and '101' not in dup_code.get_data(as_text=True)
    assert _link(client, cycle_id, b, '101').status_code == 409          # roll already linked
    assert _link(client, cycle_id, b, '199').status_code == 404          # rejected, not eligible
    assert _link(client, cycle_id, b, '555').status_code == 404          # unknown roll
    assert _link(client, cycle_id, 'ZZZZ-ZZZ', '102').status_code == 400  # bad check character
    assert _link(client, cycle_id, new_code(), '102').status_code == 404  # code of no cycle

    with app.app_context():
        row = AdmissionScriptCode.query.filter_by(code=a).first()
        assert row.candidate_id == seeded['cands']['101']

    page = client.get(f'/admission-exam/cycle/{cycle_id}/coding/link').get_data(as_text=True)
    assert 'SECRET NAME' not in page


def test_examiner_cannot_link(app, client, seeded):
    cycle_id = seeded['cycle_id']
    _print_codes(client, cycle_id, count=1)
    _login(client, 'exam')
    assert _link(client, cycle_id, _codes(app, cycle_id)[0], '101').status_code == 403


# --- Marks and reveal -----------------------------------------------------

QUESTIONS = [
    {'id': 'q1', 'label': 'Question 1', 'parts': [{'id': 'p1', 'label': 'a', 'allocated': 20},
                                                   {'id': 'p2', 'label': 'b', 'allocated': 10}]},
    {'id': 'q2', 'label': 'Question 2', 'parts': [{'id': 'p3', 'label': 'Marks', 'allocated': 30}]},
]


def _marks(a, b, q2):
    return {'Question 1': {'a': a, 'b': b}, 'Question 2': {'Marks': q2}}


def _ready(app, client, seeded):
    """Codes for rolls 101 and 102 linked; one spare code unlinked."""
    cycle_id = seeded['cycle_id']
    _print_codes(client, cycle_id, count=3)
    a, b, spare = _codes(app, cycle_id)
    _login(client, 'invig')
    _link(client, cycle_id, a, '101')
    _link(client, cycle_id, b, '102')
    return cycle_id, a, b, spare


def test_examiner_marks_by_code_without_seeing_rolls(app, client, seeded):
    cycle_id, a, b, _spare = _ready(app, client, seeded)
    _login(client, 'exam')
    page = client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks').get_data(as_text=True)
    assert display_code(a) in page and display_code(b) in page
    assert 'SECRET NAME' not in page and '"roll": "101"' not in page and '"roll": "102"' not in page

    resp = client.post(f'/admission-exam/cycle/{cycle_id}/coding/marks/auto-save', json={
        'questions': QUESTIONS,
        'rows': [{'code': a, 'marks': _marks('15', '7.5', '20')}, {'code': b, 'marks': _marks('10', '', '25')}],
    })
    body = resp.get_json()
    assert resp.status_code == 200 and body['ok']
    assert body['totals'] == {a: 42.5, b: 35.0}
    assert '101' not in json.dumps(body)

    over = client.post(f'/admission-exam/cycle/{cycle_id}/coding/marks/auto-save', json={
        'questions': QUESTIONS, 'rows': [{'code': a, 'marks': _marks('25', '', '')}],
    })
    assert over.status_code == 400 and 'allocated 20' in over.get_json()['message']

    with app.app_context():
        for roll in ('101', '102'):
            assert AdmissionCandidate.query.get(seeded['cands'][roll]).written_marks is None


def test_autosave_merges_rows_so_examiners_do_not_overwrite_each_other(app, client, seeded):
    cycle_id, a, b, _spare = _ready(app, client, seeded)
    _login(client, 'exam')
    url = f'/admission-exam/cycle/{cycle_id}/coding/marks/auto-save'
    client.post(url, json={'questions': QUESTIONS, 'rows': [{'code': a, 'marks': _marks('10', '', '')}]})
    client.post(url, json={'questions': QUESTIONS, 'rows': [{'code': b, 'marks': _marks('5', '', '')}]})
    with app.app_context():
        data = json.loads(AdmissionWrittenSheet.query.filter_by(cycle_id=cycle_id).first().marks_data)
        totals = {r['code']: r['total'] for r in data['rows']}
        assert totals[a] == 10 and totals[b] == 5


def test_reveal_copies_totals_and_locks(app, client, seeded):
    cycle_id, a, b, _spare = _ready(app, client, seeded)
    _login(client, 'exam')
    url = f'/admission-exam/cycle/{cycle_id}/coding/marks/auto-save'
    client.post(url, json={'questions': QUESTIONS, 'rows': [
        {'code': a, 'marks': _marks('15', '5', '20')}, {'code': b, 'marks': _marks('10', '', '25')},
    ]})
    assert client.post(f'/admission-exam/cycle/{cycle_id}/coding/reveal').status_code == 403

    _login(client, 'chair')
    resp = client.post(f'/admission-exam/cycle/{cycle_id}/coding/reveal')
    assert resp.status_code == 302
    with app.app_context():
        c101 = AdmissionCandidate.query.get(seeded['cands']['101'])
        c102 = AdmissionCandidate.query.get(seeded['cands']['102'])
        c103 = AdmissionCandidate.query.get(seeded['cands']['103'])
        assert (c101.written_marks, c101.total_marks) == (40.0, 50.0)
        assert (c102.written_marks, c102.total_marks) == (35.0, 45.0)
        assert c103.written_marks is None
        assert AdmissionCycle.query.get(cycle_id).rolls_revealed_at is not None

    page = client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks').get_data(as_text=True)
    assert 'SECRET NAME 1' in page and '"roll": "101"' in page

    _login(client, 'exam')
    locked = client.post(url, json={'questions': QUESTIONS, 'rows': [{'code': a, 'marks': _marks('1', '', '')}]})
    assert locked.status_code == 423
    page = client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks').get_data(as_text=True)
    assert 'SECRET NAME' not in page  # examiners never see rolls, even after reveal

    _login(client, 'chair')
    xlsx = client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks.xlsx')
    assert xlsx.status_code == 200
    pdf = client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks.pdf')
    assert pdf.status_code == 200 and 'SECRET NAME 1' in fitz.open(stream=pdf.data, filetype='pdf')[0].get_text()


def test_hide_unlocks_and_hides_rolls(app, client, seeded):
    cycle_id, a, _b, _spare = _ready(app, client, seeded)
    _login(client, 'chair')
    client.post(f'/admission-exam/cycle/{cycle_id}/coding/reveal')
    client.post(f'/admission-exam/cycle/{cycle_id}/coding/hide')
    with app.app_context():
        assert AdmissionCycle.query.get(cycle_id).rolls_revealed_at is None
    page = client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks').get_data(as_text=True)
    assert 'SECRET NAME' not in page
    _login(client, 'exam')
    resp = client.post(f'/admission-exam/cycle/{cycle_id}/coding/marks/auto-save', json={
        'questions': QUESTIONS, 'rows': [{'code': a, 'marks': _marks('3', '', '')}],
    })
    assert resp.status_code == 200


def test_candidates_page_cannot_change_written_marks_while_hidden(app, client, seeded):
    cycle_id, _a, _b, _spare = _ready(app, client, seeded)
    cid = seeded['cands']['101']
    _login(client, 'chair')
    client.post(f'/admission-exam/cycle/{cycle_id}/candidates/marks', data={
        'mark_candidate_ids': [str(cid)], f'written_{cid}': '99', f'viva_{cid}': '12', f'total_{cid}': '',
    })
    with app.app_context():
        c = AdmissionCandidate.query.get(cid)
        assert c.written_marks is None and c.viva_marks == 12


def test_chairman_can_unlink_a_wrong_link(app, client, seeded):
    cycle_id, a, _b, _spare = _ready(app, client, seeded)
    _login(client, 'chair')
    client.post(f'/admission-exam/cycle/{cycle_id}/coding/unlink', data={'code': display_code(a)})
    with app.app_context():
        assert AdmissionScriptCode.query.filter_by(code=a).first().candidate_id is None
    _login(client, 'invig')
    assert client.post(f'/admission-exam/cycle/{cycle_id}/coding/unlink', data={'code': a}).status_code == 403


def test_member_without_duty_only_prints_covers(app, client, seeded):
    _login(client, 'member')
    cycle_id = seeded['cycle_id']
    assert client.get(f'/admission-exam/cycle/{cycle_id}/coding').status_code == 200
    assert client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks').status_code == 403
    assert client.get(f'/admission-exam/cycle/{cycle_id}/coding/link').status_code == 403


def test_dashboard_and_cycle_link_render(app, client, seeded):
    cycle_id, _a, _b, _spare = _ready(app, client, seeded)
    _login(client, 'chair')
    page = client.get(f'/admission-exam/cycle/{cycle_id}/coding').get_data(as_text=True)
    assert 'Print answer script covers' in page and 'Coding duties' in page
    assert 'SECRET NAME' not in page  # nothing decoded before reveal
    client.post(f'/admission-exam/cycle/{cycle_id}/coding/reveal')
    page = client.get(f'/admission-exam/cycle/{cycle_id}/coding').get_data(as_text=True)
    assert 'Decoded scripts (2)' in page and 'SECRET NAME 1' in page

    _login(client, 'invig')
    page = client.get(f'/admission-exam/cycle/{cycle_id}/coding').get_data(as_text=True)
    assert 'Link Code to Roll' in page and 'Print answer script covers' in page  # every member may print covers
    assert 'SECRET NAME' not in page

    _login(client, 'chair')
    detail = client.get(f'/admission-exam/cycle/{cycle_id}').get_data(as_text=True)
    assert f'/admission-exam/cycle/{cycle_id}/coding' in detail


def test_set_coding_duty(app, client, seeded):
    cycle_id = seeded['cycle_id']
    with app.app_context():
        member = AdmissionCommitteeMember.query.join(User).filter(User.username == 'member').first()
        member_id = member.id
    _login(client, 'chair')
    client.post(f'/admission-exam/cycle/{cycle_id}/coding/duty/{member_id}', data={'coding_duty': 'examiner'})
    with app.app_context():
        assert AdmissionCommitteeMember.query.get(member_id).coding_duty == 'examiner'
    _login(client, 'exam')
    assert client.post(f'/admission-exam/cycle/{cycle_id}/coding/duty/{member_id}',
                       data={'coding_duty': ''}).status_code == 403


def test_chairman_sets_duty_from_cycle_committee_card(app, client, seeded):
    cycle_id = seeded['cycle_id']
    with app.app_context():
        member_id = AdmissionCommitteeMember.query.join(User).filter(User.username == 'member').first().id
    _login(client, 'chair')
    page = client.get(f'/admission-exam/cycle/{cycle_id}').get_data(as_text=True)
    assert f'/coding/duty/{member_id}' in page and 'Coded Scripts' in page
    resp = client.post(f'/admission-exam/cycle/{cycle_id}/coding/duty/{member_id}',
                       data={'coding_duty': 'invigilator', 'back': 'cycle'})
    assert resp.status_code == 302 and resp.headers['Location'].endswith(f'/cycle/{cycle_id}#settings-committee')
    with app.app_context():
        assert AdmissionCommitteeMember.query.get(member_id).coding_duty == 'invigilator'

    _login(client, 'exam')
    page = client.get(f'/admission-exam/cycle/{cycle_id}').get_data(as_text=True)
    assert f'/coding/duty/{member_id}' not in page


def test_coded_scripts_link_shown_to_every_member(app, client, seeded):
    _login(client, 'member')
    page = client.get(f"/admission-exam/cycle/{seeded['cycle_id']}").get_data(as_text=True)
    assert 'Coded Scripts' in page


def test_member_can_have_both_duties(app, client, seeded):
    cycle_id = seeded['cycle_id']
    with app.app_context():
        member_id = AdmissionCommitteeMember.query.join(User).filter(User.username == 'member').first().id
    _print_codes(client, cycle_id, count=1)
    code = _codes(app, cycle_id)[0]
    client.post(f'/admission-exam/cycle/{cycle_id}/coding/duty/{member_id}',
                data={'coding_duty': ['examiner', 'invigilator', 'bogus'], 'back': 'cycle'})
    with app.app_context():
        member = AdmissionCommitteeMember.query.get(member_id)
        assert member.coding_duty == 'invigilator,examiner'
        assert member.coding_duties == ['invigilator', 'examiner']

    _login(client, 'member')
    assert _link(client, cycle_id, code, '101').get_json()['ok']
    assert client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks').status_code == 200

    _login(client, 'chair')
    page = client.get(f'/admission-exam/cycle/{cycle_id}').get_data(as_text=True)
    assert page.count('name="coding_duty" value="invigilator"') >= 2  # member rows + add form
    client.post(f'/admission-exam/cycle/{cycle_id}/coding/duty/{member_id}', data={'back': 'cycle'})
    with app.app_context():
        assert AdmissionCommitteeMember.query.get(member_id).coding_duty is None


def test_roll_number_matches_ignoring_prefix_and_padding(app, client, seeded):
    cycle_id = seeded['cycle_id']
    with app.app_context():
        cycle = AdmissionCycle.query.get(cycle_id)
        cycle.roll_prefix = 'LLM-'
        for roll, cid in seeded['cands'].items():
            AdmissionCandidate.query.get(cid).roll_no = f'LLM-0{roll}'
        db.session.commit()
    _print_codes(client, cycle_id, count=3)
    a, b, c = _codes(app, cycle_id)
    _login(client, 'invig')
    page = client.get(f'/admission-exam/cycle/{cycle_id}/coding/link').get_data(as_text=True)
    assert 'id="cl-prefix">LLM-<' in page
    assert _link(client, cycle_id, a, 'LLM-101').get_json()['ok']     # prefix + number, no padding
    assert _link(client, cycle_id, b, '102').get_json()['ok']         # number only
    assert _link(client, cycle_id, c, 'llm-0103').get_json()['ok']    # exact, other case
    with app.app_context():
        linked = {r.code: r.candidate_id for r in AdmissionScriptCode.query.filter_by(cycle_id=cycle_id)}
        assert linked == {a: seeded['cands']['101'], b: seeded['cands']['102'], c: seeded['cands']['103']}



def test_candidates_viva_filter_and_marks_autosave(app, client, seeded):
    from blueprints.admission_exam.models import AdmissionWaitingList, AdmissionWaitingListMember

    cycle_id = seeded['cycle_id']
    c101, c103 = seeded['cands']['101'], seeded['cands']['103']
    with app.app_context():
        viva = AdmissionWaitingList(cycle_id=cycle_id, name='Viva', list_kind='viva')
        db.session.add(viva)
        db.session.flush()
        for pos, cid in enumerate((c103, c101), start=1):
            db.session.add(AdmissionWaitingListMember(waiting_list_id=viva.id, candidate_id=cid, position=pos))
        db.session.commit()
    _login(client, 'chair')
    page = client.get(f'/admission-exam/cycle/{cycle_id}/candidates?merit=viva').get_data(as_text=True)
    assert 'SECRET NAME 1' in page and 'SECRET NAME 3' in page and 'SECRET NAME 2' not in page
    assert page.index('SECRET NAME 1') < page.index('SECRET NAME 3')  # roll order

    url = f'/admission-exam/cycle/{cycle_id}/candidates/marks/auto-save'
    resp = client.post(url, json={'rows': [{'id': c101, 'written': '40', 'viva': '15', 'total': ''}]})
    assert resp.status_code == 200 and resp.get_json()['saved'][str(c101)]['total'] == 55.0
    # Only the fields sent change.
    client.post(url, json={'rows': [{'id': c101, 'viva': '18', 'total': ''}]})
    with app.app_context():
        c = AdmissionCandidate.query.get(c101)
        assert (c.written_marks, c.viva_marks, c.total_marks) == (40.0, 18.0, 58.0)
    assert client.post(url, json={'rows': [{'id': c101, 'viva': 'abc'}]}).status_code == 400


def test_candidates_autosave_keeps_written_locked_until_reveal(app, client, seeded):
    cycle_id, _a, _b, _spare = _ready(app, client, seeded)
    cid = seeded['cands']['101']
    _login(client, 'chair')
    client.post(f'/admission-exam/cycle/{cycle_id}/candidates/marks/auto-save',
                json={'rows': [{'id': cid, 'written': '99', 'viva': '12', 'total': ''}]})
    with app.app_context():
        c = AdmissionCandidate.query.get(cid)
        assert c.written_marks is None and c.viva_marks == 12


def test_status_follows_merit_lists(app, client, seeded):
    from blueprints.admission_exam.models import AdmissionWaitingList, AdmissionWaitingListMember

    cycle_id = seeded['cycle_id']
    cid = seeded['cands']['101']
    with app.app_context():
        lists = {}
        for kind in ('viva', 'waiting', 'final'):
            wl = AdmissionWaitingList(cycle_id=cycle_id, name=kind.title(), list_kind=kind)
            db.session.add(wl)
            db.session.flush()
            lists[kind] = wl.id
        db.session.commit()
    _login(client, 'chair')

    def members(list_id, action, **data):
        return client.post(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}/members',
                           data={'action': action, **data})

    def status():
        with app.app_context():
            return AdmissionCandidate.query.get(cid).application_status

    members(lists['viva'], 'add', candidate_ids=[str(cid)])
    assert status() == 'viva'
    members(lists['final'], 'add', candidate_ids=[str(cid)])
    assert status() == 'selected'
    with app.app_context():
        final_member = AdmissionWaitingListMember.query.filter_by(
            waiting_list_id=lists['final'], candidate_id=cid).first().id
    members(lists['final'], 'remove', member_id=str(final_member))
    assert status() == 'viva'
    members(lists['waiting'], 'add', candidate_ids=[str(cid)])
    assert status() == 'waiting'
    client.post(f'/admission-exam/cycle/{cycle_id}/waiting-list/{lists["waiting"]}/delete')
    assert status() == 'viva'
    client.post(f'/admission-exam/cycle/{cycle_id}/waiting-list/{lists["viva"]}/delete')
    assert status() == 'eligible'


def test_duplicate_roll_is_refused_with_clear_reason(app, client, seeded):
    cycle_id = seeded['cycle_id']
    _print_codes(client, cycle_id, count=2)
    first, second = _codes(app, cycle_id)[:2]
    _login(client, 'invig')
    assert _link(client, cycle_id, first, '101').status_code == 200
    resp = _link(client, cycle_id, second, '101')
    data = resp.get_json()
    assert resp.status_code == 409 and data['reason'] == 'roll_taken' and data['field'] == 'roll'
    assert first not in json.dumps(data) and display_code(first) not in json.dumps(data)
    with app.app_context():
        assert AdmissionScriptCode.query.filter_by(code=second).first().candidate_id is None


def test_cycle_counts_json_follows_lists(app, client, seeded):
    from blueprints.admission_exam.models import AdmissionWaitingList, AdmissionWaitingListMember

    cycle_id = seeded['cycle_id']
    with app.app_context():
        wl = AdmissionWaitingList(cycle_id=cycle_id, name='Viva', list_kind='viva')
        db.session.add(wl)
        db.session.flush()
        # Put on the list directly, as old data was: the counts catch up by themselves.
        db.session.add(AdmissionWaitingListMember(waiting_list_id=wl.id, candidate_id=seeded['cands']['101'], position=1))
        db.session.commit()
    _login(client, 'chair')
    data = client.get(f'/admission-exam/cycle/{cycle_id}/counts.json').get_json()
    assert data['total'] == 4 and data['viva'] == 1 and data['rolls_assigned'] == 4


def test_candidates_exports_follow_the_filter(app, client, seeded):
    from openpyxl import load_workbook
    import io as _io

    cycle_id = seeded['cycle_id']
    _login(client, 'chair')
    pdf = client.get(f'/admission-exam/cycle/{cycle_id}/candidates.pdf?status=eligible')
    assert pdf.status_code == 200
    text = fitz.open(stream=pdf.data, filetype='pdf')[0].get_text()
    assert 'A-1' in text and 'REJECTED' not in text and 'Status: Eligible' in text
    xlsx = client.get(f'/admission-exam/cycle/{cycle_id}/export.xlsx?status=rejected')
    rows = list(load_workbook(_io.BytesIO(xlsx.data)).active.values)
    assert len(rows) == 2 and rows[1][2] == 'REJECTED'


def test_cover_has_roll_bubbles_and_link_page_gets_the_layout(app, client, seeded):
    from blueprints.admission_exam.script_cover import ROLL_GRID_LAYOUT

    cycle_id = seeded['cycle_id']
    # Off by default: only the Roll No. box, and the link page has no bubble reader.
    text = fitz.open(stream=_print_codes(client, cycle_id, count=1).data, filetype='pdf')[0].get_text()
    assert 'Write your roll number exactly' in text and 'Correct' not in text
    _login(client, 'invig')
    html = client.get(f'/admission-exam/cycle/{cycle_id}/coding/link').get_data(as_text=True)
    assert 'omr_roll.js' not in html

    _login(client, 'chair')
    client.post(f'/admission-exam/cycle/{cycle_id}/coding/omr', data={'enabled': '1'})
    resp = _print_codes(client, cycle_id, count=1)
    page = fitz.open(stream=resp.data, filetype='pdf')[0]
    text = page.get_text()
    assert 'Correct' in text and 'Write your roll number exactly' not in text
    # Rolls 101-103 -> 3 bubble columns of 0-9.
    assert text.count('9') >= 3
    _login(client, 'invig')
    html = client.get(f'/admission-exam/cycle/{cycle_id}/coding/link').get_data(as_text=True)
    assert 'omr_roll.js' in html and '"fiducials"' in html
    assert len(ROLL_GRID_LAYOUT['columns']) == 6 and len(ROLL_GRID_LAYOUT['rows']) == 10


def test_cover_title_and_instructions_come_from_the_form(app, client, seeded):
    cycle_id = seeded['cycle_id']
    _login(client, 'chair')
    resp = client.post(f'/admission-exam/cycle/{cycle_id}/coding/covers.pdf', data={
        'action': 'new', 'count': '1', 'title': 'LL.M. Admission Test 2026-27',
        'instructions': '1. Bring your admit card.\n\nMobile phones are not allowed.',
    })
    assert resp.status_code == 200
    text = fitz.open(stream=resp.data, filetype='pdf')[0].get_text()
    assert 'LL.M. Admission Test 2026-27' in text and 'Written Examination' in text
    assert 'Bring your admit card.' in text and 'Mobile phones are not allowed.' in text
    assert "Invigilator's signature" in text and "Candidate's signature" not in text


# --- An examiner per question ------------------------------------------------

def _teacher_user(app, username, short):
    from blueprints.class_management.models import Teacher
    with app.app_context():
        teacher = Teacher(name=username.title() + ' Teacher', short_name=short)
        db.session.add(teacher)
        db.session.flush()
        user = _user(username)
        user.teacher_id = teacher.id
        db.session.commit()
        return user.id


def _sheet(app, cycle_id):
    with app.app_context():
        data = json.loads(AdmissionWrittenSheet.query.filter_by(cycle_id=cycle_id).first().marks_data)
        return {r['code']: r for r in data['rows']}, data['questions']


def _invite(app, client, cycle_id, question_id, user_id):
    _login(client, 'chair')
    return client.post(f'/admission-exam/cycle/{cycle_id}/coding/examiner',
                       json={'question_id': question_id, 'user_id': user_id})


def _invite_id(app, user_id):
    from blueprints.admission_exam.models import AdmissionQuestionExaminer
    with app.app_context():
        return AdmissionQuestionExaminer.query.filter_by(user_id=user_id).order_by(
            AdmissionQuestionExaminer.id.desc()).first().id


def test_invited_examiner_marks_only_their_question_after_accepting(app, client, seeded, windows):
    cycle_id, a, b, _spare = _ready(app, client, seeded)
    q2_user = _teacher_user(app, 'qtwo', 'QT')
    url = f'/admission-exam/cycle/{cycle_id}/coding/marks/auto-save'
    _login(client, 'chair')
    client.post(url, json={'questions': QUESTIONS, 'cells': [{'code': a, 'q': 'q1', 'p': 'p1', 'v': '12'}]})

    resp = _invite(app, client, cycle_id, 'q2', q2_user)
    assert resp.status_code == 200 and resp.get_json()['examiner']['status'] == 'invited'

    login_client(client, 'qtwo', role='teacher', window_id=windows['w1_id'])
    # Not accepted yet: no access to the marks.
    assert client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks').status_code == 403
    inv_page = client.get('/class-management/invitations').get_data(as_text=True)
    assert 'Admission Exam Marking Invitations' in inv_page and 'Question 2' in inv_page
    invite_id = _invite_id(app, q2_user)
    accepted = client.post(f'/admission-exam/examiner-invite/{invite_id}/accept')
    assert accepted.status_code == 302 and '/coding/marks' in accepted.headers['Location']

    page = client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks').get_data(as_text=True)
    assert 'Question 2' in page and '"Question 1"' not in page and '"12"' not in page
    assert 'Add Question' not in page and 'SECRET NAME' not in page

    # Their own question saves; another question is refused; the layout cannot change.
    ok = client.post(url, json={'cells': [{'code': a, 'q': 'q2', 'p': 'p3', 'v': '25'}]}).get_json()
    assert ok['ok'] and 'totals' not in ok
    refused = client.post(url, json={
        'questions': [{'id': 'q2', 'label': 'Hacked', 'parts': [{'id': 'p3', 'label': 'Marks', 'allocated': 99}]}],
        'cells': [{'code': a, 'q': 'q1', 'p': 'p1', 'v': '1'}],
    }).get_json()
    assert refused['refused'] == 1
    rows, questions = _sheet(app, cycle_id)
    assert [q['label'] for q in questions] == ['Question 1', 'Question 2']
    assert rows[a]['marks'] == {'Question 1': {'a': '12', 'b': ''}, 'Question 2': {'Marks': '25'}}
    assert rows[a]['total'] == 37


def test_committee_and_examiner_saves_do_not_overwrite_each_other(app, client, seeded):
    cycle_id, a, b, _spare = _ready(app, client, seeded)
    q2_user = _teacher_user(app, 'qtwo', 'QT')
    url = f'/admission-exam/cycle/{cycle_id}/coding/marks/auto-save'
    _login(client, 'chair')
    client.post(url, json={'questions': QUESTIONS, 'cells': []})
    _invite(app, client, cycle_id, 'q2', q2_user)
    _login(client, 'qtwo')
    client.post(f'/admission-exam/examiner-invite/{_invite_id(app, q2_user)}/accept')
    client.post(url, json={'cells': [{'code': a, 'q': 'q2', 'p': 'p3', 'v': '20'}]})
    # The committee page was opened before; it sends only the cell it changed.
    _login(client, 'chair')
    client.post(url, json={'cells': [{'code': a, 'q': 'q1', 'p': 'p2', 'v': '4'}]})
    rows, _q = _sheet(app, cycle_id)
    assert rows[a]['marks'] == {'Question 1': {'a': '', 'b': '4'}, 'Question 2': {'Marks': '20'}}


def test_renaming_a_question_keeps_its_marks_and_removing_it_cancels_the_invite(app, client, seeded):
    from blueprints.admission_exam.models import AdmissionQuestionExaminer
    cycle_id, a, b, _spare = _ready(app, client, seeded)
    q2_user = _teacher_user(app, 'qtwo', 'QT')
    url = f'/admission-exam/cycle/{cycle_id}/coding/marks/auto-save'
    _login(client, 'chair')
    client.post(url, json={'questions': QUESTIONS, 'cells': [{'code': a, 'q': 'q2', 'p': 'p3', 'v': '18'}]})
    _invite(app, client, cycle_id, 'q2', q2_user)
    renamed = [QUESTIONS[0], dict(QUESTIONS[1], label='Q2 (Contract)')]
    client.post(url, json={'questions': renamed, 'cells': []})
    rows, _q = _sheet(app, cycle_id)
    assert rows[a]['marks']['Q2 (Contract)'] == {'Marks': '18'}
    with app.app_context():
        assert AdmissionQuestionExaminer.query.filter_by(user_id=q2_user).first().status == 'invited'

    client.post(url, json={'questions': [QUESTIONS[0]], 'cells': []})
    with app.app_context():
        assert AdmissionQuestionExaminer.query.filter_by(user_id=q2_user).first().status == 'cancelled'


def test_declined_invite_shows_to_committee_and_examiners_must_be_teachers(app, client, seeded):
    cycle_id, a, b, _spare = _ready(app, client, seeded)
    q2_user = _teacher_user(app, 'qtwo', 'QT')
    _login(client, 'chair')
    client.post(f'/admission-exam/cycle/{cycle_id}/coding/marks/auto-save', json={'questions': QUESTIONS, 'cells': []})
    with app.app_context():
        no_teacher = User.query.filter_by(username='member').first().id
    assert _invite(app, client, cycle_id, 'q2', no_teacher).status_code == 400
    assert _invite(app, client, cycle_id, 'nope', q2_user).status_code == 404
    _invite(app, client, cycle_id, 'q2', q2_user)
    _login(client, 'member')
    assert client.post(f'/admission-exam/examiner-invite/{_invite_id(app, q2_user)}/accept').status_code == 403
    _login(client, 'qtwo')
    client.post(f'/admission-exam/examiner-invite/{_invite_id(app, q2_user)}/decline')
    assert client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks').status_code == 403
    _login(client, 'chair')
    page = client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks').get_data(as_text=True)
    assert '"status": "declined"' in page and 'Qtwo' in page


def test_marks_exports_before_reveal_show_codes_only(app, client, seeded):
    from openpyxl import load_workbook
    import io as _io

    cycle_id, a, b, _spare = _ready(app, client, seeded)
    q2_user = _teacher_user(app, 'qtwo', 'QT')
    url = f'/admission-exam/cycle/{cycle_id}/coding/marks/auto-save'
    _login(client, 'chair')
    client.post(url, json={'questions': QUESTIONS, 'cells': [
        {'code': a, 'q': 'q1', 'p': 'p1', 'v': '12'}, {'code': a, 'q': 'q2', 'p': 'p3', 'v': '20'},
    ]})
    xlsx = client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks.xlsx')
    assert xlsx.status_code == 200
    ws = load_workbook(_io.BytesIO(xlsx.data)).active
    rows = [[c.value for c in r] for r in ws.iter_rows()]
    assert rows[0] == ['SL', 'Code', 'Question 1 (a)', 'Question 1 (b)', 'Question 2', 'Total']
    assert [display_code(a), 12, None, 20, 32] == rows[1][1:] or rows[2][1:] == [display_code(a), 12, None, 20, 32]
    assert 'SECRET NAME' not in json.dumps(rows) and '101' not in json.dumps(rows)
    assert client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks.pdf').status_code == 200

    # An invited examiner downloads only their question, without totals.
    _invite(app, client, cycle_id, 'q2', q2_user)
    _login(client, 'qtwo')
    assert client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks.xlsx').status_code == 403
    client.post(f'/admission-exam/examiner-invite/{_invite_id(app, q2_user)}/accept')
    ws = load_workbook(_io.BytesIO(client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks.xlsx').data)).active
    rows = [[c.value for c in r] for r in ws.iter_rows()]
    assert rows[0] == ['SL', 'Code', 'Question 2']
    assert client.get(f'/admission-exam/cycle/{cycle_id}/coding/marks.pdf').status_code == 200


def test_export_lines_follow_the_page_sort():
    from blueprints.admission_exam.coding_routes import _sort_export_lines
    lines = [[1, 'AAA', 'R1', 5.0, 5.0], [2, 'CCC', 'R2', 9.0, 9.0], [3, 'BBB', 'R3', None, None]]
    by_total = _sort_export_lines([l[:] for l in lines], 'total', True, True)
    assert [l[1] for l in by_total] == ['CCC', 'AAA', 'BBB']   # high first, blank last
    assert [l[0] for l in by_total] == [1, 2, 3]               # SL renumbered
    by_code = _sort_export_lines([l[:] for l in lines], 'code', True, True)
    assert [l[1] for l in by_code] == ['AAA', 'BBB', 'CCC']
    assert _sort_export_lines(lines, 'roll', True, True) == lines
    assert _sort_export_lines(lines, 'total', False, False) == lines   # examiner: no total, keep order


def test_merit_list_can_be_shown_published_and_exported_in_roll_order(app, client, seeded):
    from openpyxl import load_workbook
    import io as _io
    from blueprints.admission_exam.models import AdmissionCycle, AdmissionWaitingList, AdmissionWaitingListMember

    cycle_id = seeded['cycle_id']
    cands = seeded['cands']
    with app.app_context():
        wl = AdmissionWaitingList(cycle_id=cycle_id, name='Viva', list_kind='viva', is_published=True)
        db.session.add(wl)
        db.session.flush()
        # Merit order: roll 103 first, then 101, then 102.
        for pos, roll in enumerate(('103', '101', '102'), start=1):
            db.session.add(AdmissionWaitingListMember(waiting_list_id=wl.id, candidate_id=cands[roll], position=pos))
        db.session.commit()
        list_id, token = wl.id, AdmissionCycle.query.get(cycle_id).public_token

    def xlsx_rows():
        data = client.get(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}.xlsx').data
        ws = load_workbook(_io.BytesIO(data)).active
        return [(r[0], r[1]) for r in ws.iter_rows(min_row=5, values_only=True)]

    _login(client, 'chair')
    assert xlsx_rows() == [(1, '103'), (2, '101'), (3, '102')]

    client.post(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}/order', data={'order': 'roll'})
    assert xlsx_rows() == [(1, '101'), (2, '102'), (3, '103')]   # roll order: SL, no merit rank
    page = client.get(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}').get_data(as_text=True)
    assert 'roll order' in page and 'move_up' not in page and '>Merit</th>' not in page
    assert page.index('SECRET NAME 1') < page.index('SECRET NAME 3')
    public = client.get(f'/admission-exam/apply/{token}/waiting-list/{list_id}').get_data(as_text=True)
    assert public.index('SECRET NAME 1') < public.index('SECRET NAME 3')
    assert 'Merit</th>' not in public

    client.post(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}/order', data={'order': 'merit'})
    assert xlsx_rows() == [(1, '103'), (2, '101'), (3, '102')]


def test_viva_list_pdf_can_add_marks_columns(app, client, seeded, monkeypatch):
    from blueprints.admission_exam import routes as adm_routes
    from blueprints.admission_exam.models import AdmissionCandidate, AdmissionWaitingList, AdmissionWaitingListMember

    cycle_id = seeded['cycle_id']
    with app.app_context():
        wl = AdmissionWaitingList(cycle_id=cycle_id, name='Nominated for Viva', list_kind='viva')
        db.session.add(wl)
        db.session.flush()
        db.session.add(AdmissionWaitingListMember(waiting_list_id=wl.id, candidate_id=seeded['cands']['101'], position=1))
        AdmissionCandidate.query.get(seeded['cands']['101']).written_marks = 37.5
        db.session.commit()
        list_id = wl.id
    monkeypatch.setattr(adm_routes, '_write_pdf', lambda html: html.encode())   # the HTML, not a PDF
    _login(client, 'chair')
    plain = client.get(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}.pdf').get_data(as_text=True)
    assert 'Viva Marks' not in plain and '37.5' not in plain
    marked = client.get(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}.pdf?marks=1').get_data(as_text=True)
    assert 'Written Marks' in marked and 'Viva Marks' in marked and '37.5' in marked
    page = client.get(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}').get_data(as_text=True)
    assert 'PDF with marks columns' in page


def test_list_pdf_has_a_signature_box_for_every_committee_member(app, client, seeded, monkeypatch):
    from blueprints.admission_exam import routes as adm_routes
    from blueprints.admission_exam.models import AdmissionWaitingList, AdmissionWaitingListMember

    cycle_id = seeded['cycle_id']
    with app.app_context():
        wl = AdmissionWaitingList(cycle_id=cycle_id, name='Viva', list_kind='viva')
        db.session.add(wl)
        db.session.flush()
        for pos, roll in enumerate(('101', '102', '103'), start=1):
            db.session.add(AdmissionWaitingListMember(waiting_list_id=wl.id, candidate_id=seeded['cands'][roll], position=pos))
        db.session.commit()
        list_id = wl.id
    monkeypatch.setattr(adm_routes, '_write_pdf', lambda html: html.encode())
    _login(client, 'chair')
    html = client.get(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}.pdf').get_data(as_text=True)
    assert html.count('class="sign-box"') == 4          # chair + 3 members
    assert html.index('>Chairman<') < html.index('>Member<')
    assert 'keep-together' in html


def test_applicant_sees_list_status_only_after_the_list_is_published(app, client, seeded):
    from blueprints.admission_exam.models import AdmissionCandidate, AdmissionWaitingList

    cycle_id = seeded['cycle_id']
    cid = seeded['cands']['101']
    with app.app_context():
        wl = AdmissionWaitingList(cycle_id=cycle_id, name='Nominated for Viva', list_kind='viva')
        db.session.add(wl)
        db.session.commit()
        list_id = wl.id
    _login(client, 'chair')
    client.post(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}/members',
                data={'action': 'add', 'candidate_ids': [str(cid)]})
    with app.app_context():
        assert AdmissionCandidate.query.get(cid).application_status == 'viva'   # committee side

    def dashboard():
        with client.session_transaction() as sess:
            sess['admission_candidate_id'] = cid
        resp = client.get('/admission-exam/apply/llmcode/dashboard')
        assert resp.status_code == 200
        return resp.get_data(as_text=True)

    html = dashboard()
    assert 'badge bg-info text-dark">Eligible' in html and 'badge bg-warning text-dark">Nominated for Viva' not in html

    with app.app_context():
        AdmissionWaitingList.query.get(list_id).is_published = True
        db.session.commit()
    assert 'badge bg-warning text-dark">Nominated for Viva' in dashboard()


def test_applicant_never_sees_any_marks(app, client, seeded):
    from blueprints.admission_exam.models import AdmissionCandidate, AdmissionWaitingList, AdmissionWaitingListMember

    cycle_id = seeded['cycle_id']
    cid = seeded['cands']['101']
    with app.app_context():
        c = AdmissionCandidate.query.get(cid)
        c.written_marks, c.viva_marks, c.total_marks = 37.25, 11.75, 49.0
        wl = AdmissionWaitingList(cycle_id=cycle_id, name='Viva', list_kind='viva', is_published=True)
        db.session.add(wl)
        db.session.flush()
        db.session.add(AdmissionWaitingListMember(waiting_list_id=wl.id, candidate_id=cid, position=1))
        db.session.commit()
        list_id = wl.id
    with client.session_transaction() as sess:
        sess['admission_candidate_id'] = cid
    pages = [
        client.get('/admission-exam/apply/llmcode/dashboard'),
        client.get('/admission-exam/apply/llmcode'),
        client.get(f'/admission-exam/apply/llmcode/waiting-list/{list_id}'),
    ]
    for resp in pages:
        assert resp.status_code == 200
        html = resp.get_data(as_text=True)
        for mark in ('37.25', '11.75', '49.0'):
            assert mark not in html
    for resp in pages:
        html = resp.get_data(as_text=True)
        assert 'Merit rank' not in html and '>Merit<' not in html and 'merit order' not in html


def test_committee_pdf_shows_merit_only_in_merit_order(app, client, seeded, monkeypatch):
    from blueprints.admission_exam import routes as adm_routes
    from blueprints.admission_exam.models import AdmissionWaitingList, AdmissionWaitingListMember

    cycle_id = seeded['cycle_id']
    with app.app_context():
        wl = AdmissionWaitingList(cycle_id=cycle_id, name='Final', list_kind='final', is_published=True)
        db.session.add(wl)
        db.session.flush()
        for pos, roll in enumerate(('103', '101'), start=1):
            db.session.add(AdmissionWaitingListMember(waiting_list_id=wl.id, candidate_id=seeded['cands'][roll], position=pos))
        db.session.commit()
        list_id = wl.id
    monkeypatch.setattr(adm_routes, '_write_pdf', lambda html: html.encode())
    _login(client, 'chair')
    url = f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}.pdf'
    assert '<th class="sl">Merit</th>' in client.get(url).get_data(as_text=True)
    assert '<th class="sl">SL</th>' in client.get(f'/admission-exam/apply/llmcode/waiting-list/{list_id}.pdf').get_data(as_text=True)
    client.post(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}/order', data={'order': 'roll'})
    assert '<th class="sl">SL</th>' in client.get(url).get_data(as_text=True)


def test_rank_by_marks_sets_merit_highest_first(app, client, seeded):
    from blueprints.admission_exam.models import AdmissionCandidate, AdmissionWaitingList, AdmissionWaitingListMember

    cycle_id = seeded['cycle_id']
    cands = seeded['cands']
    with app.app_context():
        for roll, total in (('101', 40.0), ('102', None), ('103', 55.0)):
            AdmissionCandidate.query.get(cands[roll]).total_marks = total
        wl = AdmissionWaitingList(cycle_id=cycle_id, name='Waiting', list_kind='waiting')
        db.session.add(wl)
        db.session.flush()
        for pos, roll in enumerate(('101', '102', '103'), start=1):
            db.session.add(AdmissionWaitingListMember(waiting_list_id=wl.id, candidate_id=cands[roll], position=pos))
        db.session.commit()
        list_id = wl.id
    _login(client, 'chair')
    client.post(f'/admission-exam/cycle/{cycle_id}/waiting-list/{list_id}/members', data={'action': 'rank_by_marks'})
    with app.app_context():
        wl = AdmissionWaitingList.query.get(list_id)
        assert [c.roll_no for c in wl.ordered_candidates()] == ['103', '101', '102']   # no marks last
