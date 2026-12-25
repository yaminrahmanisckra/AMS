"""IELTS-style 0-9 band scores for LCDP diagnostics.

Bands are computed from stored evidence at read time; nothing is saved.
A band always belongs to a level: foundation band 7 is not advanced band 7.
"""
import json
import math

from blueprints.blcdp import guideline
from blueprints.blcdp.models import (
    BLCDPAssessmentItem,
    BLCDPAssessmentResponse,
    BLCDPCompetencyEvidence,
    BLCDPSubCompetency,
)

APPLY_CAP = 6.0   # knows the law but cannot yet apply it to facts
BASICS_CAP = 5.0  # the quick check on basics was wrong
CORE_WEIGHT = 2
SUPPORTING_WEIGHT = 1

BAND_DESCRIPTORS = {
    9: ('Expert', 'Applies the law to new facts with full, well-authorised reasoning; '
                  'every part of the required answer structure is complete and precise.'),
    8: ('Very good', 'Applies and analyses the law accurately; minor gaps in authority or presentation only.'),
    7: ('Good', 'Applies the law correctly to most facts; the answer structure is followed with small omissions.'),
    6: ('Competent', 'Explains the law correctly but applies it to facts only in part; '
                     'IRAC application or analysis is thin.'),
    5: ('Modest', 'Knows the main rules but application is weak or missing; structure is partly followed.'),
    4: ('Limited', 'Recalls some rules with errors; little application and a loose structure.'),
    3: ('Very limited', 'Basic ideas are unclear; the answer mostly retells facts or opinion.'),
    2: ('Emerging', 'Shows isolated correct points only; no working structure yet.'),
    1: ('Minimal', 'Very little relevant legal content.'),
    0: ('Not yet shown', 'No evidence of this skill in the test.'),
}


def round_half(value):
    """Nearest 0.5, ties up (6.25 -> 6.5, 6.75 -> 7.0), clamped to 0-9."""
    value = max(0.0, min(9.0, float(value)))
    return min(9.0, math.floor(value * 2 + 0.5) / 2)


def skill_band(earned, maximum, quick_ratio, applied_ratio):
    if not maximum or maximum <= 0:
        return None
    band = round_half(9 * float(earned) / float(maximum))
    if applied_ratio is not None and applied_ratio < 0.5:
        band = min(band, APPLY_CAP)
    if quick_ratio is not None and quick_ratio < 1:
        band = min(band, BASICS_CAP)
    return band


def overall_band(skills):
    total = weight_sum = 0.0
    for band, is_core in skills:
        if band is None:
            continue
        weight = CORE_WEIGHT if is_core else SUPPORTING_WEIGHT
        total += band * weight
        weight_sum += weight
    if not weight_sum:
        return None
    return round_half(total / weight_sum)


def describe(band):
    if band is None:
        return BAND_DESCRIPTORS[0]
    return BAND_DESCRIPTORS[int(math.floor(band))]


def _item_role(item):
    try:
        rubric = json.loads(item.rubric_json or '{}') if item else {}
    except (TypeError, ValueError):
        rubric = {}
    return rubric.get('role') if isinstance(rubric, dict) else None


def role_ratios(evidences):
    """{subcompetency_id: {'quick': ratio, 'applied': ratio}} for law diagnostics.

    Several items with the same role in one skill are summed, not overwritten.
    """
    scored = [e for e in evidences if e.score is not None and e.max_score]
    response_ids = {e.response_id for e in scored}
    responses = {
        r.id: r for r in BLCDPAssessmentResponse.query.filter(BLCDPAssessmentResponse.id.in_(response_ids)).all()
    } if response_ids else {}
    item_ids = {r.item_id for r in responses.values()}
    items = {
        i.id: i for i in BLCDPAssessmentItem.query.filter(BLCDPAssessmentItem.id.in_(item_ids)).all()
    } if item_ids else {}
    sums = {}
    for evidence in scored:
        response = responses.get(evidence.response_id)
        role = _item_role(items.get(response.item_id) if response else None)
        if role in ('quick', 'applied'):
            row = sums.setdefault(evidence.subcompetency_id, {}).setdefault(role, [0.0, 0.0])
            row[0] += float(evidence.score)
            row[1] += float(evidence.max_score)
    return {
        sub_id: {role: earned / maximum for role, (earned, maximum) in roles.items() if maximum}
        for sub_id, roles in sums.items()
    }


def attempt_is_scored(attempt, evidences=None):
    """Scored = a profile exists and no answer is still waiting for a score."""
    from blueprints.blcdp.models import BLCDPCompetencyProfile
    if BLCDPCompetencyProfile.query.filter_by(attempt_id=attempt.id).first() is None:
        return False
    if evidences is None:
        evidences = BLCDPCompetencyEvidence.query.filter_by(attempt_id=attempt.id).all()
    return bool(evidences) and all(e.score is not None for e in evidences)


def _emphasis(stage_code, code):
    profile = guideline.LEVEL_PROFILE.get(stage_code or '') or {}
    entry = (profile.get('skills') or {}).get(code)
    return entry[0] if entry else None


def attempt_bands(attempt, stage_code):
    """Bands for one scored attempt: {'overall': float|None, 'skills': [...]}."""
    evidences = BLCDPCompetencyEvidence.query.filter_by(attempt_id=attempt.id).all()
    totals = {}
    for evidence in evidences:
        if evidence.score is None:
            continue
        row = totals.setdefault(evidence.subcompetency_id, [0.0, 0.0])
        row[0] += float(evidence.score)
        row[1] += float(evidence.max_score or 0)
    roles = role_ratios(evidences)
    subs = {
        sub.id: sub for sub in BLCDPSubCompetency.query.filter(BLCDPSubCompetency.id.in_(list(totals))).all()
    } if totals else {}
    skills = []
    for sub_id, (earned, maximum) in totals.items():
        sub = subs.get(sub_id)
        if sub is None:
            continue
        ratios = roles.get(sub_id, {})
        band = skill_band(earned, maximum, ratios.get('quick'), ratios.get('applied'))
        if band is None:
            continue
        label, descriptor = describe(band)
        skills.append({
            'code': sub.code,
            'name': sub.name,
            'domain': sub.domain.name if sub.domain else '',
            'domain_order': (sub.domain.sort_order if sub.domain else 0, sub.sort_order or 0),
            'band': band,
            'label': label,
            'descriptor': descriptor,
            'bloom_reached': _bloom_reached(ratios),
            'is_core': _emphasis(stage_code, sub.code) == 'core',
        })
    skills.sort(key=lambda row: row['domain_order'])
    return {'overall': overall_band([(row['band'], row['is_core']) for row in skills]), 'skills': skills}


BLOOM_REACHED_TEXT = {
    'basics_not_secure': 'Basics not secure',
    'knows_but_cannot_apply': 'Knows, cannot yet apply',
    'applies_partly': 'Applies in part',
    'applies': 'Applies',
}


def bloom_reached(ratios, mastery_threshold):
    if 'quick' not in ratios or 'applied' not in ratios:
        return None
    quick, applied = ratios['quick'], ratios['applied']
    if applied >= mastery_threshold:
        return 'applies'
    if quick < 1:
        return 'basics_not_secure'
    if applied < 0.5:
        return 'knows_but_cannot_apply'
    return 'applies_partly'


def _bloom_reached(ratios):
    from blueprints.blcdp import cycle as lcdp_cycle
    return bloom_reached(ratios, lcdp_cycle.MASTERY_THRESHOLD)
