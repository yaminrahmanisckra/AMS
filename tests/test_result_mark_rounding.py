"""Result marks round to whole numbers, with exactly .5 always going up."""
import pytest


@pytest.mark.parametrize('value, expected', [
    (None, ''), (0, '0'), (12, '12'), (12.49, '12'), (12.5, '13'),
    (13.5, '14'), (14.5, '15'), (12.51, '13'),
])
def test_half_marks_round_up(app, value, expected):
    from blueprints.result_management.routes import _format_result_mark_for_display

    assert _format_result_mark_for_display(value) == expected
    with app.test_request_context():
        assert app.jinja_env.from_string('{{ v|result_mark }}').render(v=value) == expected


def test_theory_components_round_up_before_saving(app):
    from blueprints.result_management.models import RMark
    from blueprints.result_management.routes import _round_theory_component_marks

    mark = RMark(attendance=8.5, continuous_assessment=12.5, part_a=14.5, part_b=16.5)
    _round_theory_component_marks(mark)
    assert (mark.attendance, mark.continuous_assessment, mark.part_a, mark.part_b) == (9, 13, 15, 17)


def test_templates_compile(app):
    for name in ('rm_add_marks.html', 'rm_course_wise_result.html'):
        app.jinja_env.get_template(name)


@pytest.mark.parametrize('field', ['assessment_total', 'assessment_total_40'])
@pytest.mark.parametrize('stored, expected', [(21.5, 22), (22.5, 23), (21.25, 21), (21.75, 22), (23, 23)])
def test_unrounded_assessment_total_is_rounded_on_import(app, field, stored, expected):
    from blueprints.class_management.models import ClassStudent
    from blueprints.result_management.routes import _get_continuous_assessment_from_class_student

    assert _get_continuous_assessment_from_class_student(ClassStudent(**{field: stored})) == expected
