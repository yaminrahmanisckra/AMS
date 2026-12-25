"""LCDP PDF reports with charts (ReportLab only; no extra server packages)."""
from io import BytesIO

from reportlab.graphics.charts.barcharts import HorizontalBarChart, VerticalBarChart
from reportlab.graphics.charts.legends import Legend
from reportlab.graphics.charts.linecharts import HorizontalLineChart
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from blueprints.blcdp import bands as lcdp_bands

INSTITUTION = 'Academic Management System (AMS), Law Discipline, Khulna University'
PRIMARY = colors.HexColor('#3559a8')
ACCENT = colors.HexColor('#e07b39')
MUTED = colors.HexColor('#6c757d')
GRID = colors.HexColor('#dee2e6')
CONTENT_WIDTH = A4[0] - 36 * mm

_styles = getSampleStyleSheet()
H1 = ParagraphStyle('lcdp_h1', parent=_styles['Heading1'], fontSize=17, textColor=PRIMARY, spaceAfter=2)
H2 = ParagraphStyle('lcdp_h2', parent=_styles['Heading2'], fontSize=12.5, textColor=PRIMARY, spaceBefore=10, spaceAfter=4)
BODY = ParagraphStyle('lcdp_body', parent=_styles['BodyText'], fontSize=9.5, leading=13)
SMALL = ParagraphStyle('lcdp_small', parent=BODY, fontSize=8, leading=10.5, textColor=MUTED)
CELL = ParagraphStyle('lcdp_cell', parent=BODY, fontSize=8.5, leading=11)
BIG = ParagraphStyle('lcdp_big', parent=BODY, fontSize=34, leading=38, textColor=PRIMARY,
                     alignment=TA_CENTER, fontName='Helvetica-Bold')


def _when(value):
    return value.strftime('%d %b %Y, %I:%M %p') if value else 'Not recorded'


def _esc(text):
    return (str(text or '')).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def _page_decor(generated_at):
    def draw(canvas, doc):
        canvas.saveState()
        canvas.setFont('Helvetica', 7.5)
        canvas.setFillColor(MUTED)
        canvas.drawString(18 * mm, 10 * mm, f'{INSTITUTION} · Generated {_when(generated_at)} (Bangladesh time)')
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f'Page {doc.page}')
        canvas.restoreState()
    return draw


def _build(story, generated_at, title):
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=18 * mm, title=title, author='AMS LCDP')
    decor = _page_decor(generated_at)
    doc.build(story, onFirstPage=decor, onLaterPages=decor)
    return buffer.getvalue()


def _info_table(rows):
    table = Table([[Paragraph(f'<b>{_esc(k)}</b>', CELL), Paragraph(_esc(v), CELL)] for k, v in rows],
                  colWidths=[38 * mm, CONTENT_WIDTH - 38 * mm])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#f1f4fa')),
        ('GRID', (0, 0), (-1, -1), 0.4, GRID),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))
    return table


def _grid_table(header, rows, widths):
    data = [[Paragraph(f'<b>{_esc(h)}</b>', CELL) for h in header]]
    data += [[Paragraph(_esc(cell), CELL) for cell in row] for row in rows]
    table = Table(data, colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#e7ecf7')),
        ('GRID', (0, 0), (-1, -1), 0.4, GRID),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#fafbfd')]),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))
    return table


def _helvetica(chart):
    for axis in (chart.categoryAxis, chart.valueAxis):
        axis.labels.fontName = 'Helvetica'
    for name in ('barLabels', 'lineLabels'):
        labels = getattr(chart, name, None)
        if labels is not None:
            labels.fontName = 'Helvetica'


def _band_key():
    rows = [[f'{band}', name, text] for band, (name, text) in sorted(lcdp_bands.BAND_DESCRIPTORS.items(), reverse=True)]
    return _grid_table(['Band', 'Label', 'What it means'], rows, [14 * mm, 26 * mm, CONTENT_WIDTH - 40 * mm])


def _skill_band_chart(skills):
    height = 40 + 16 * len(skills)
    drawing = Drawing(CONTENT_WIDTH, height)
    chart = HorizontalBarChart()
    chart.x, chart.y = 175, 30
    chart.width, chart.height = CONTENT_WIDTH - 200, height - 38
    chart.data = [[row['band'] for row in reversed(skills)]]
    chart.categoryAxis.categoryNames = [row['name'][:44] for row in reversed(skills)]
    chart.categoryAxis.labels.fontSize = 7.5
    chart.categoryAxis.labels.dx = -4
    chart.categoryAxis.labels.boxAnchor = 'e'
    chart.valueAxis.valueMin, chart.valueAxis.valueMax, chart.valueAxis.valueStep = 0, 9, 1
    chart.valueAxis.labels.fontSize = 7.5
    chart.valueAxis.visibleGrid = True
    chart.valueAxis.gridStrokeColor = GRID
    chart.bars[0].fillColor = PRIMARY
    chart.bars[0].strokeColor = None
    chart.barLabelFormat = '%.1f'
    chart.barLabels.fontSize = 7
    chart.barLabels.dx = 9
    for index, row in enumerate(reversed(skills)):
        if row['is_core']:
            chart.bars[(0, index)].fillColor = ACCENT
    _helvetica(chart)
    drawing.add(chart)
    drawing.add(String(175, 2, 'Orange = core skill for this level (counts double). Scale 0-9.',
                       fontName='Helvetica', fontSize=7, fillColor=MUTED))
    return drawing


def _line_chart(values, labels, value_max, step, label_format, caption):
    drawing = Drawing(CONTENT_WIDTH, 170)
    chart = HorizontalLineChart()
    chart.x, chart.y = 40, 38
    chart.width, chart.height = CONTENT_WIDTH - 60, 115
    chart.data = [values]
    chart.categoryAxis.categoryNames = labels
    chart.categoryAxis.labels.fontSize = 7
    chart.categoryAxis.labels.angle = 20 if len(labels) > 4 else 0
    chart.categoryAxis.labels.boxAnchor = 'ne' if len(labels) > 4 else 'n'
    chart.valueAxis.valueMin, chart.valueAxis.valueMax, chart.valueAxis.valueStep = 0, value_max, step
    chart.valueAxis.labels.fontSize = 7.5
    chart.valueAxis.visibleGrid = True
    chart.valueAxis.gridStrokeColor = GRID
    chart.lines[0].strokeColor = PRIMARY
    chart.lines[0].strokeWidth = 2
    chart.lines.symbol = None
    from reportlab.graphics.widgets.markers import makeMarker
    chart.lines[0].symbol = makeMarker('FilledCircle', size=5, fillColor=PRIMARY)
    chart.lineLabelFormat = label_format
    chart.lineLabels.fontSize = 7
    chart.lineLabels.dy = 6
    _helvetica(chart)
    drawing.add(chart)
    drawing.add(String(40, 2, caption, fontName='Helvetica', fontSize=7, fillColor=MUTED))
    return drawing


def _compare_chart(rows):
    drawing = Drawing(CONTENT_WIDTH, 210)
    chart = VerticalBarChart()
    chart.x, chart.y = 35, 70
    chart.width, chart.height = CONTENT_WIDTH - 50, 120
    chart.data = [[row['first'] for row in rows], [row['latest'] for row in rows]]
    chart.categoryAxis.categoryNames = [row['name'][:22] for row in rows]
    chart.categoryAxis.labels.fontSize = 6.5
    chart.categoryAxis.labels.angle = 35
    chart.categoryAxis.labels.boxAnchor = 'ne'
    chart.valueAxis.valueMin, chart.valueAxis.valueMax, chart.valueAxis.valueStep = 0, 9, 1
    chart.valueAxis.labels.fontSize = 7.5
    chart.valueAxis.visibleGrid = True
    chart.valueAxis.gridStrokeColor = GRID
    chart.bars[0].fillColor = colors.HexColor('#b8c4e0')
    chart.bars[1].fillColor = PRIMARY
    chart.bars.strokeColor = None
    _helvetica(chart)
    drawing.add(chart)
    legend = Legend()
    legend.x, legend.y = CONTENT_WIDTH - 150, 205
    legend.fontSize = 7.5
    legend.alignment = 'right'
    legend.columnMaximum = 1
    legend.colorNamePairs = [(colors.HexColor('#b8c4e0'), 'First test'), (PRIMARY, 'Latest test')]
    drawing.add(legend)
    return drawing


def test_report_header_rows(data):
    duration = data['duration_minutes']
    return [
        ('Student', data['student_name']),
        ('Student ID', data['student_id']),
        ('Level', data['level_name']),
        ('Test', data['assessment_title']),
        ('Started', _when(data['started_at_bd'])),
        ('Submitted', _when(data['submitted_at_bd'])),
        ('Time taken', f'{duration} minutes' if duration is not None else 'Not recorded'),
    ]


def render_test_report(data):
    story = [
        Paragraph('LCDP Diagnostic Test Report', H1),
        Paragraph(_esc(INSTITUTION), SMALL),
        Spacer(1, 6),
        _info_table(test_report_header_rows(data)),
    ]
    result = data['bands']
    if not data['scored'] or result['overall'] is None:
        story += [Spacer(1, 10), Paragraph('<b>Not scored yet.</b> The band report appears once the test is scored.', BODY)]
        return _build(story, data['generated_at_bd'], 'LCDP test report')

    label, descriptor = lcdp_bands.describe(result['overall'])
    overall = Table([[
        [Paragraph('Overall band', ParagraphStyle('c', parent=SMALL, alignment=TA_CENTER)),
         Paragraph(f"{result['overall']:.1f}", BIG),
         Paragraph('out of 9', ParagraphStyle('c2', parent=SMALL, alignment=TA_CENTER))],
        [Paragraph(f'<b>{_esc(label)}</b> · {_esc(data["level_name"])} level', BODY),
         Paragraph(_esc(descriptor), BODY),
         Paragraph('Bands compare students at the same level only. Core skills count double.', SMALL)],
    ]], colWidths=[42 * mm, CONTENT_WIDTH - 42 * mm])
    overall.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 1, PRIMARY),
        ('BACKGROUND', (0, 0), (0, 0), colors.HexColor('#f1f4fa')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 6), ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    story += [Spacer(1, 10), overall,
              Paragraph('Band by skill', H2), _skill_band_chart(result['skills'])]

    story.append(Paragraph('Skills by domain', H2))
    for domain in data['domains']:
        rows = [[
            row['name'] + (' (core)' if row['is_core'] else ''),
            f"{row['band']:.1f}",
            row['label'],
            lcdp_bands.BLOOM_REACHED_TEXT.get(row['bloom_reached'], '-'),
        ] for row in domain['skills']]
        story.append(KeepTogether([
            Paragraph(f'<b>{_esc(domain["name"])}</b>', BODY),
            _grid_table(['Skill', 'Band', 'Label', 'Bloom reached'], rows,
                        [CONTENT_WIDTH - 98 * mm, 16 * mm, 32 * mm, 50 * mm]),
            Spacer(1, 5),
        ]))
    if data['plan_summary']:
        story += [Paragraph('Next steps (development plan)', H2), Paragraph(_esc(data['plan_summary']), BODY)]
    story += [Paragraph('Band scale', H2), _band_key()]
    return _build(story, data['generated_at_bd'], 'LCDP test report')


def render_improvement_report(data):
    story = [
        Paragraph('LCDP Improvement Report', H1),
        Paragraph(_esc(INSTITUTION), SMALL),
        Spacer(1, 6),
        _info_table([
            ('Student', data['student_name']),
            ('Student ID', data['student_id']),
            ('Tests scored', str(len(data['rounds']))),
            ('Tasks evaluated', str(len(data['task_points']))),
        ]),
        Paragraph('Overall band by test', H2),
    ]
    rounds = data['rounds']
    if rounds:
        story.append(_line_chart(
            [row['overall'] or 0 for row in rounds],
            [f"R{row['round']} {row['level_name'].split(' ')[0]}" for row in rounds],
            9, 1, '%.1f', 'Each point is one diagnostic test. Compare points at the same level.',
        ))
        story.append(_grid_table(
            ['Test', 'Level', 'Date and time', 'Overall band'],
            [[f"Round {row['round']}", row['level_name'], _when(row['submitted_at_bd']),
              f"{row['overall']:.1f}" if row['overall'] is not None else '-'] for row in rounds],
            [20 * mm, 50 * mm, 55 * mm, CONTENT_WIDTH - 125 * mm],
        ))
    else:
        story.append(Paragraph('No scored test yet.', BODY))

    story.append(Paragraph('First and latest test, by skill', H2))
    if data['skill_compare']:
        story.append(_compare_chart(data['skill_compare']))
    else:
        story.append(Paragraph('Shown after a second test at the same level.', BODY))

    story.append(Paragraph('Task scores over time', H2))
    points = data['task_points']
    if points:
        story.append(_line_chart(
            [row['percent'] for row in points],
            [row['date_bd'].strftime('%d %b') if row['date_bd'] else '' for row in points],
            100, 20, '%.0f%%', 'Each point is one evaluated task (score as % of the rubric).',
        ))
    else:
        story.append(Paragraph('No evaluated task yet.', BODY))

    story.append(Paragraph('Skills mastered', H2))
    story.append(Paragraph(', '.join(_esc(name) for name in data['mastered']) if data['mastered'] else 'None yet.', BODY))

    story.append(Paragraph('Timeline', H2))
    if data['timeline']:
        story.append(_grid_table(
            ['Date and time', 'Event', 'Result'],
            [[_when(row['date_bd']), row['event'], row['result']] for row in data['timeline']],
            [42 * mm, CONTENT_WIDTH - 92 * mm, 50 * mm],
        ))
    else:
        story.append(Paragraph('Nothing recorded yet.', BODY))
    return _build(story, data['generated_at_bd'], 'LCDP improvement report')
