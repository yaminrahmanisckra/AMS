from types import SimpleNamespace

import pytest

from blueprints.blcdp.routes import _parse_evaluation_json


def _rubric():
    return [
        SimpleNamespace(code='argument', max_score=7),
        SimpleNamespace(code='evidence', max_score=2),
    ]


def test_ai_evaluation_scores_use_each_rubric_maximum():
    result = _parse_evaluation_json(
        '{"criteria":[{"code":"argument","score":7},{"code":"evidence","score":2}],'
        '"feedback":{},"confidence":"high"}',
        _rubric(),
    )

    assert [item['score'] for item in result['criteria']] == [7, 2]


def test_ai_evaluation_rejects_score_above_criterion_maximum():
    with pytest.raises(ValueError, match='outside 0–2'):
        _parse_evaluation_json(
            '{"criteria":[{"code":"argument","score":7},{"code":"evidence","score":3}],'
            '"feedback":{},"confidence":"medium"}',
            _rubric(),
        )


def test_ai_evaluation_rejects_missing_or_duplicate_criteria():
    with pytest.raises(ValueError, match='duplicate'):
        _parse_evaluation_json(
            '{"criteria":[{"code":"argument","score":2},{"code":"argument","score":3}],'
            '"feedback":{},"confidence":"low"}',
            _rubric(),
        )


def test_ai_evaluation_rejects_non_finite_score():
    with pytest.raises(ValueError, match='numeric'):
        _parse_evaluation_json(
            '{"criteria":[{"code":"argument","score":NaN},{"code":"evidence","score":1}],'
            '"feedback":{},"confidence":"low"}',
            _rubric(),
        )
