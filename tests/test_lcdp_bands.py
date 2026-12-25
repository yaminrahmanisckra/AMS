"""LCDP band scores: IELTS-style 0-9 bands in half steps."""
from blueprints.blcdp import bands


def test_round_half_ties_up():
    assert bands.round_half(6.25) == 6.5
    assert bands.round_half(6.74) == 6.5
    assert bands.round_half(6.75) == 7.0
    assert bands.round_half(9.4) == 9.0
    assert bands.round_half(-1) == 0


def test_skill_band_full_marks():
    assert bands.skill_band(5, 5, 1.0, 1.0) == 9.0


def test_skill_band_caps_when_cannot_apply():
    assert bands.skill_band(4.5, 5, 1.0, 0.25) == 6.0


def test_skill_band_caps_when_basics_wrong():
    assert bands.skill_band(4, 5, 0.0, 1.0) == 5.0


def test_skill_band_v01_no_roles():
    assert bands.skill_band(3, 4, None, None) == 7.0


def test_skill_band_zero_maximum_is_none():
    assert bands.skill_band(0, 0, None, None) is None


def test_overall_weights_core_double():
    assert bands.overall_band([(8.0, True), (5.0, False)]) == 7.0
    assert bands.overall_band([]) is None


def test_descriptor_for_half_band():
    assert bands.describe(6.5)[0] == 'Competent'
    assert all(len(bands.BAND_DESCRIPTORS[b]) == 2 for b in range(10))


def test_attempt_bands_from_scored_law_attempt(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import BLCDPAssessmentAttempt
    from tests.test_lcdp_reports import run_foundation_round

    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=False)
    with app.app_context():
        attempt = BLCDPAssessmentAttempt.query.get(ids['attempt_id'])
        result = bands.attempt_bands(attempt, 'foundation')
    skills = {row['code']: row for row in result['skills']}
    assert set(skills) == set(bands.guideline.LEVEL_PROFILE['foundation']['skills'])
    assert all(row['band'] is not None for row in skills.values())
    # Quick check wrong in problem solving: capped at 5.0.
    assert skills['problem_solving.issue_spotting']['band'] <= 5.0
    assert skills['problem_solving.issue_spotting']['is_core'] is True
    assert result['overall'] is not None


def test_report_page_shows_overall_band(app, client, teacher_user, windows, monkeypatch):
    from blueprints.blcdp.models import BLCDPAssessmentAttempt
    from tests.test_lcdp_reports import run_foundation_round

    ids = run_foundation_round(app, client, teacher_user, windows, monkeypatch, submit_task=False)
    with app.app_context():
        overall = bands.attempt_bands(BLCDPAssessmentAttempt.query.get(ids['attempt_id']), 'foundation')['overall']
    page = ids['student'].get(f"/blcdp/attempts/{ids['attempt_id']}/report").data.decode()
    assert 'Overall band' in page
    assert f'{overall:.1f}' in page
    assert 'Foundation' in page
