"""Written marks sheet (marks by code) as a portrait A4 PDF.

Letterhead (logo, discipline, university, exam title, "Written Marks"), a
two-row header when a question has parts, zebra rows, page numbers and
signature lines. Black and grey only, so it prints well on any printer.
"""
import io
import re

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

from utils.timezone import bd_now_naive

from .seat_labels import BOLD, FONT

INK = colors.HexColor('#1f1f1f')
GREY = colors.HexColor('#5a5a5a')
RULE = colors.HexColor('#9a9a9a')
HEAD_BG = colors.HexColor('#2f2f2f')
SUB_BG = colors.HexColor('#e4e4e4')
ZEBRA = colors.HexColor('#f4f4f4')
MONO_BOLD = 'Courier-Bold'


def _style(name, size, font=FONT, align=TA_CENTER, color=INK, leading=None):
    return ParagraphStyle(name, fontName=font, fontSize=size, leading=leading or size * 1.22,
                          alignment=align, textColor=color)


def _esc(text):
    return (str(text or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))


def _letterhead(lines, logo, width):
    """Logo beside the centred lines; the whole group centred on the page."""
    styles = [
        _style('lh0', 12),                      # Law Discipline
        _style('lh1', 17, BOLD),                # Khulna University
        _style('lh2', 13.5, BOLD),              # exam title
        _style('lh3', 11.5, FONT, color=GREY),  # Written Marks
    ]
    paras = [Paragraph(_esc(text), styles[min(i, 3)]) for i, text in enumerate(lines) if text]
    text_w = 100 * mm
    block = Table([[p] for p in paras], colWidths=[text_w])
    block.setStyle(TableStyle([
        ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0.6), ('BOTTOMPADDING', (0, 0), (-1, -1), 0.6),
    ]))
    if not logo:
        return block
    size = 22 * mm
    image = Image(io.BytesIO(logo), width=size, height=size, kind='proportional')
    # Logo, text, and an empty cell as wide as the logo so the text stays centred.
    head = Table([[image, block, '']], colWidths=[size + 4 * mm, text_w, size + 4 * mm])
    head.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    ]))
    return head


def _signature_block(signers, usable, per_row=4):
    """Signers are strings or {name, designation, role}; returns one flowable."""
    people = [s if isinstance(s, dict) else {'role': s} for s in signers] or [{'role': 'Signature'}]
    cols = min(per_row, len(people))
    col_w = usable / cols
    line_w = min(62 * mm, col_w - 10 * mm)
    name_st = _style('sgn', 10, BOLD)
    small_st = _style('sgd', 8.5, FONT, color=GREY)
    role_st = _style('sgr', 9.5, FONT)

    def box(person):
        rows = [['']]
        if person.get('name'):
            rows.append([Paragraph(_esc(person['name']), name_st)])
        if person.get('designation'):
            rows.append([Paragraph(_esc(person['designation']), small_st)])
        if person.get('role'):
            rows.append([Paragraph(_esc(person['role']), role_st)])
        cell = Table(rows, colWidths=[line_w], rowHeights=[15 * mm] + [None] * (len(rows) - 1))
        cell.setStyle(TableStyle([
            ('LINEBELOW', (0, 0), (0, 0), 0.7, INK),
            ('TOPPADDING', (0, 1), (-1, -1), 1.2), ('BOTTOMPADDING', (0, 1), (-1, -1), 0.4),
            ('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))
        return cell

    rows = []
    for i in range(0, len(people), cols):
        chunk = [box(p) for p in people[i:i + cols]]
        row = Table([chunk], colWidths=[col_w] * len(chunk), hAlign='CENTER')   # a short last row stays centred
        row.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'), ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4 * mm),
        ]))
        rows.append(row)
    return KeepTogether([Spacer(1, 6 * mm)] + rows)


def _num(value):
    if value is None or value == '':
        return ''
    if isinstance(value, float):
        return f'{value:g}'
    return str(value)


def render_marks_pdf(*, letterhead, subtitle, notes, lead, questions, lines, with_total,
                     signers, logo=None, footer=''):
    """Return PDF bytes.

    ``lead``: leading column titles (e.g. SL, Code, Roll, Name); ``questions``:
    [{label, parts: [{label, allocated}]}]; ``lines``: rows with the lead cells,
    one cell per part, then the total when ``with_total``.
    """
    buf = io.BytesIO()
    page = A4
    margin = 12 * mm
    doc = SimpleDocTemplate(buf, pagesize=page, leftMargin=margin, rightMargin=margin,
                            topMargin=10 * mm, bottomMargin=14 * mm,
                            title=' - '.join(t for t in letterhead if t), author='AMS')
    usable = page[0] - 2 * margin

    story = [_letterhead(letterhead, logo, usable), Spacer(1, 3 * mm)]
    rule = Table([['']], colWidths=[usable], rowHeights=[1])
    rule.setStyle(TableStyle([('LINEBELOW', (0, 0), (-1, -1), 0.9, INK)]))
    story.append(rule)
    info = _style('info', 9.5, FONT, TA_LEFT, GREY)
    if subtitle:
        story += [Spacer(1, 2 * mm), Paragraph(f'<b>{_esc(subtitle)}</b>', _style('sub', 10.5, FONT, TA_LEFT))]
    for note in notes:
        story.append(Paragraph(_esc(note), info))
    story.append(Spacer(1, 3 * mm))

    # --- Table header: one row, or two when a question has parts.
    split = any(len(q['parts']) > 1 for q in questions)

    # Column widths: fixed lead columns, the rest shared by the marks.
    lead_names = [t.lower() for t in lead]
    fixed = {'sl': 10 * mm, 'code': 24 * mm, 'roll': 22 * mm, 'name': 48 * mm}
    widths = [fixed.get(n, 24 * mm) for n in lead_names]
    rest = sum(len(q['parts']) for q in questions) + (1 if with_total else 0)
    mark_w = max(14 * mm, min(30 * mm, (usable - sum(widths)) / max(rest, 1)))
    widths += [mark_w] * rest
    scale = min(1.0, usable / sum(widths))
    widths = [w * scale for w in widths]
    spare = usable - sum(widths)
    if spare > 1:
        # Few columns (e.g. total only): widen Name, else Code, so the table fills the page.
        grow = lead_names.index('name') if 'name' in lead_names else (
            lead_names.index('code') if 'code' in lead_names else len(widths) - 1)
        if 'name' not in lead_names and rest:
            # Share the room between Code and the mark columns.
            share = spare / (rest + 1)
            widths = [w + share if i == grow or i >= len(lead) else w for i, w in enumerate(widths)]
        else:
            widths[grow] += spare
    # Narrow mark columns: "Question 2" becomes "Q2" so the word is not cut in half.
    narrow = mark_w * scale < 22 * mm
    cell_head = _style('th', 9, BOLD, TA_CENTER, colors.white)
    cell_sub = _style('ths', 8.5, BOLD, TA_CENTER, INK)

    def qhead(q):
        alloc = q['parts'][0].get('allocated') if len(q['parts']) == 1 else sum(
            (p.get('allocated') or 0) for p in q['parts'])
        suffix = f' ({alloc:g})' if isinstance(alloc, (int, float)) and alloc else ''
        label = q['label']
        if narrow and len(q['parts']) == 1:
            label = re.sub(r'^\s*question\s*', 'Q', label, flags=re.I)
        return Paragraph(_esc(label) + suffix, cell_head)

    row0 = [Paragraph(_esc(t), cell_head) for t in lead]
    row1 = [''] * len(lead)
    spans = []
    col = len(lead)
    for q in questions:
        row0.append(qhead(q))
        row0 += [''] * (len(q['parts']) - 1)
        if len(q['parts']) > 1:
            spans.append(('SPAN', (col, 0), (col + len(q['parts']) - 1, 0)))
            for p in q['parts']:
                cap = p.get('allocated')
                row1.append(Paragraph(_esc(p['label']) + (f' ({cap:g})' if cap else ''), cell_sub))
        else:
            spans.append(('SPAN', (col, 0), (col, 1)) if split else None)
            row1.append('')
        col += len(q['parts'])
    if with_total:
        row0.append(Paragraph('Total', cell_head))
        row1.append('')
    total_cols = len(row0)
    head_rows = 2 if split else 1
    if split:
        for c in range(len(lead)):
            spans.append(('SPAN', (c, 0), (c, 1)))
        if with_total:
            spans.append(('SPAN', (total_cols - 1, 0), (total_cols - 1, 1)))
    spans = [s for s in spans if s]

    name_style = _style('nm', 9, FONT, TA_LEFT)
    body = []
    for line in lines:
        out = []
        for i, value in enumerate(line):
            if i < len(lead) and lead_names[i] == 'name':
                out.append(Paragraph(_esc(value), name_style))
            else:
                out.append(_num(value))
        body.append(out)
    if not body:
        body.append(['', 'No scripts yet'] + [''] * (total_cols - 2))

    data = [row0] + ([row1] if split else []) + body

    table = Table(data, colWidths=widths, repeatRows=head_rows)
    style = [
        ('BACKGROUND', (0, 0), (-1, 0), HEAD_BG),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('FONTNAME', (0, head_rows), (-1, -1), FONT),
        ('FONTSIZE', (0, head_rows), (-1, -1), 9.5),
        ('TEXTCOLOR', (0, head_rows), (-1, -1), INK),
        ('ALIGN', (0, head_rows), (-1, -1), 'CENTER'),
        ('FONTNAME', (1, head_rows), (1, -1), MONO_BOLD),
        ('FONTSIZE', (1, head_rows), (1, -1), 9),
        ('GRID', (0, 0), (-1, -1), 0.35, RULE),
        ('BOX', (0, 0), (-1, -1), 0.9, INK),
        ('LINEBELOW', (0, head_rows - 1), (-1, head_rows - 1), 0.9, INK),
        ('TOPPADDING', (0, 0), (-1, -1), 3.2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3.2),
    ]
    if split:
        # Part labels on a light row; cells that span both header rows stay dark.
        style.append(('BACKGROUND', (0, 1), (-1, 1), SUB_BG))
        for c, value in enumerate(row1):
            if value == '':
                style.append(('BACKGROUND', (c, 1), (c, 1), HEAD_BG))
    if with_total:
        style += [('FONTNAME', (-1, head_rows), (-1, -1), BOLD),
                  ('LINEBEFORE', (-1, 0), (-1, -1), 0.9, INK)]
    if 'name' in lead_names:
        idx = lead_names.index('name')
        style.append(('ALIGN', (idx, head_rows), (idx, -1), 'LEFT'))
    for r in range(head_rows, len(data)):
        if (r - head_rows) % 2 == 1:
            style.append(('BACKGROUND', (0, r), (-1, r), ZEBRA))
    table.setStyle(TableStyle(style + spans))
    story.append(table)

    # Signatures: one box per signer, up to four in a row, kept together at the end.
    story.append(_signature_block(signers, usable, per_row=3))

    stamp = bd_now_naive().strftime('%d %b %Y, %I:%M %p')

    def on_page(canvas, _doc):
        canvas.saveState()
        canvas.setFont(FONT, 8)
        canvas.setFillColor(GREY)
        canvas.drawString(margin, 7 * mm, f'{footer}  ·  Printed {stamp}' if footer else f'Printed {stamp}')
        canvas.drawRightString(page[0] - margin, 7 * mm, f'Page {canvas.getPageNumber()}')
        canvas.restoreState()

    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return buf.getvalue()
