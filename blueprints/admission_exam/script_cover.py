"""A4 answer-script covers: one page per code, in two parts.

Part 1 (torn off after the exam) has the roll (bubble grid, or a box when the
bubbles are off), the code and its QR. Part 2 stays on the script with the
same code and QR, the candidate instructions, the invigilator's signature and
the examiner's box, so examiners see only the code. Black and white only.

The bubble grid is read by the phone camera in the browser
(static/js/omr_roll.js): the QR corners locate the page, four solid squares
around the grid fix the perspective, then each bubble's darkness is measured.
Every position is in ROLL_GRID_LAYOUT, in mm from the page's top-left corner,
and the link page receives the same numbers.
"""
import io

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import HexColor, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas as rl_canvas

from .script_codes import display_code
from .seat_labels import BOLD, FONT, draw_flowable, fit_size, truncate

GREY = HexColor('#444444')
LIGHT = HexColor('#eeeeee')
PAGE_W, PAGE_H = A4
MARGIN = 14 * mm
TEAR_Y = PAGE_H - 108 * mm  # Part 1 is the top ~1/3 of the page.
QR_SIZE = 34 * mm

# --- Part 1 layout, in mm from the page's top-left corner -------------------
PAGE_W_MM, PAGE_H_MM = 210.0, 297.0
QR_TOP_MM = 38.0
QR_LEFT_MM = PAGE_W_MM - 14.0 - 34.0 - 2.0    # same place as before (x = 160)
GRID_SLOTS = 6               # the fiducial frame always holds 6 columns
GRID_COL0_X = 99.5           # centre of the first column (grid in the middle)
GRID_COL_PITCH = 7.0
GRID_ROW0_Y = 49.0           # centre of bubble 0
GRID_ROW_PITCH = 5.2
BUBBLE_R = 2.1
WRITE_BOX = 6.0
WRITE_BOX_Y = 40.0           # top of the small per-digit write boxes
FIDUCIAL = 5.0
_FID_LEFT = GRID_COL0_X - 9.0
_FID_RIGHT = GRID_COL0_X + GRID_COL_PITCH * (GRID_SLOTS - 1) + 9.0
_FID_TOP = 43.0
_FID_BOTTOM = GRID_ROW0_Y + GRID_ROW_PITCH * 9 + 4.6


def _qr_symbol_inset_mm():
    """Width of the QR's quiet zone inside QR_SIZE (codes are all the same QR version)."""
    widget = QrCodeWidget('A' * 7, barLevel='M')
    widget.qr.make()
    modules = widget.qr.getModuleCount()
    return 34.0 * widget.barBorder / (modules + 2 * widget.barBorder)


_INSET = _qr_symbol_inset_mm()
ROLL_GRID_LAYOUT = {
    'version': 3,
    # Corners of the printed QR symbol (without quiet zone): TL, TR, BR, BL.
    'qr': [
        [QR_LEFT_MM + _INSET, QR_TOP_MM + _INSET],
        [QR_LEFT_MM + 34.0 - _INSET, QR_TOP_MM + _INSET],
        [QR_LEFT_MM + 34.0 - _INSET, QR_TOP_MM + 34.0 - _INSET],
        [QR_LEFT_MM + _INSET, QR_TOP_MM + 34.0 - _INSET],
    ],
    # Centres of the solid squares: TL, TR, BR, BL.
    'fiducials': [
        [_FID_LEFT, _FID_TOP], [_FID_RIGHT, _FID_TOP],
        [_FID_RIGHT, _FID_BOTTOM], [_FID_LEFT, _FID_BOTTOM],
    ],
    'fiducial_size': FIDUCIAL,
    'columns': [GRID_COL0_X + GRID_COL_PITCH * i for i in range(GRID_SLOTS)],
    'rows': [GRID_ROW0_Y + GRID_ROW_PITCH * r for r in range(10)],
    'bubble_r': BUBBLE_R,
    'sample_r': 1.4,
}


def _pt(x_mm, y_mm):
    """Layout mm (top-left origin) to reportlab points (bottom-left origin)."""
    return x_mm * mm, PAGE_H - y_mm * mm


def roll_grid_digits(numeric_rolls):
    """Columns to print: digits of the longest roll number, 2 to 6."""
    longest = max((len(str(r)) for r in numeric_rolls if r), default=0)
    return max(2, min(GRID_SLOTS, longest or 3))


DEFAULT_INSTRUCTIONS = (
    'Do not write your name or roll number anywhere on this part or inside the script.',
    'Do not tear, fold or mark the QR code.',
    'Any identifying mark on the script may cancel your examination.',
)
MAX_INSTRUCTIONS = 8


def draw_qr(c, value, x, y, size=QR_SIZE):
    widget = QrCodeWidget(value, barLevel='M')
    x1, y1, x2, y2 = widget.getBounds()
    w, h = x2 - x1, y2 - y1
    drawing = Drawing(size, size, transform=[size / w, 0, 0, size / h, 0, 0])
    drawing.add(widget)
    renderPDF.draw(drawing, c, x, y)


def _text(c, text, x, y, size, shape_text, width, bold=False, align='left'):
    """One line; Bangla goes through ``shape_text``. (x, y) is the baseline start (or centre)."""
    font = BOLD if bold else FONT
    shaped = shape_text(text, size)
    if shaped is not None:
        w, _h = shaped.wrap(10000, 10000)
        w = min(w, width)
        cx = x + w / 2 if align == 'left' else x
        draw_flowable(c, shaped, cx, y + size * 0.3, width)
        return
    size = fit_size(text, font, size, max(6, size - 4), width)
    text = truncate(text, font, size, width)
    c.setFont(font, size)
    c.setFillColor(black)
    if align == 'center':
        c.drawCentredString(x, y, text)
    else:
        c.drawString(x, y, text)


def _header(c, top_mm, lines, shape_text, logo, compact=False):
    """Letterhead: small logo with the lines beside it, centred on the page.

    ``lines`` = [(text, size, bold)]. Returns the mm y just under the header.
    """
    pitch = 4.6 if compact else 5.4
    logo_mm = 13.0 if compact else 17.0
    text_w = 0
    for text, size, bold in lines:
        shaped = shape_text(text, size)
        w = shaped.wrap(10000, 10000)[0] if shaped is not None else c.stringWidth(text, BOLD if bold else FONT, size)
        text_w = max(text_w, min(w, 120 * mm))
    gap = 4 * mm if logo else 0
    group_w = (logo_mm * mm if logo else 0) + gap + text_w
    left = (PAGE_W - group_w) / 2
    block_h = pitch * (len(lines) - 1) + 3.5
    text_top = top_mm + max(0.0, (logo_mm - block_h) / 2) + 3.2
    if logo:
        x, y = _pt(0, top_mm + logo_mm)
        c.drawImage(logo, left, y, logo_mm * mm, logo_mm * mm, mask='auto', preserveAspectRatio=True, anchor='c')
    tx = left + (logo_mm * mm + gap if logo else 0)
    for i, (text, size, bold) in enumerate(lines):
        _text(c, text, tx, _pt(0, text_top + pitch * i)[1], size, shape_text, 120 * mm, bold)
    return top_mm + max(logo_mm, block_h + 3.2)


def _code_block(c, code, x, y, with_text=True):
    """QR with the readable code under it; (x, y) is the QR's lower-left corner."""
    draw_qr(c, code, x, y)
    if not with_text:
        return
    c.setFillColor(black)
    c.setFont(BOLD, 16)
    c.drawCentredString(x + QR_SIZE / 2, y - 6.5 * mm, display_code(code))


def _field_line(c, label, x, y, width, size=10.5):
    c.setFillColor(black)
    c.setFont(FONT, size)
    c.drawString(x, y, label)
    start = x + c.stringWidth(label, FONT, size) + 2 * mm
    c.setStrokeColor(black)
    c.setLineWidth(0.6)
    c.line(start, y - 1, x + width, y - 1)


def _rule(c, y_mm, x0_mm=14.0, x1_mm=196.0, width=0.6):
    c.setStrokeColor(black)
    c.setLineWidth(width)
    c.line(x0_mm * mm, _pt(0, y_mm)[1], x1_mm * mm, _pt(0, y_mm)[1])


BUBBLE_GREY = HexColor('#9a9a9a')
BUBBLE_TEXT = HexColor('#c4c4c4')
PREFIX_FILL = HexColor('#eeeeee')


def _prefix_slots(c, prefix):
    """Grid slots the printed roll prefix takes on the left (0, 1 or 2)."""
    if not prefix:
        return 0
    one_slot = (WRITE_BOX - 0.8) * mm
    return 1 if c.stringWidth(prefix, BOLD, 7) <= one_slot else 2


def _draw_prefix(c, prefix, slots):
    """The roll prefix, pre-printed left of the digit columns, in the write-box row.

    Its slots get no bubbles, so the camera reads them as blank columns.
    """
    layout = ROLL_GRID_LAYOUT
    left = layout['columns'][0] - WRITE_BOX / 2
    width = WRITE_BOX + GRID_COL_PITCH * (slots - 1)
    x, y = _pt(left, WRITE_BOX_Y + WRITE_BOX)
    c.setFillColor(PREFIX_FILL)
    c.setStrokeColor(black)
    c.setLineWidth(0.6)
    c.rect(x, y, width * mm, WRITE_BOX * mm, stroke=1, fill=1)
    size = fit_size(prefix, BOLD, 10, 5, (width - 0.8) * mm)
    c.setFillColor(black)
    c.setFont(BOLD, size)
    c.drawCentredString(x + width * mm / 2, y + WRITE_BOX * mm / 2 - size * 0.35,
                        truncate(prefix, BOLD, size, (width - 0.8) * mm))


def _roll_grid(c, digits, prefix):
    """Bubble grid for the roll number, with four solid squares for the camera."""
    layout = ROLL_GRID_LAYOUT
    first = _prefix_slots(c, prefix)
    digits = max(1, min(digits, GRID_SLOTS - first))
    if first:
        _draw_prefix(c, prefix, first)

    c.setFillColor(black)
    half = FIDUCIAL / 2
    for fx, fy in layout['fiducials']:
        x, y = _pt(fx - half, fy + half)
        c.rect(x, y, FIDUCIAL * mm, FIDUCIAL * mm, stroke=0, fill=1)

    for i in range(first, first + digits):
        cx = layout['columns'][i]
        bx, by = _pt(cx - WRITE_BOX / 2, WRITE_BOX_Y + WRITE_BOX)
        c.setStrokeColor(black)
        c.setLineWidth(0.6)
        c.rect(bx, by, WRITE_BOX * mm, WRITE_BOX * mm, stroke=1, fill=0)
        for r, ry in enumerate(layout['rows']):
            x, y = _pt(cx, ry)
            c.setStrokeColor(BUBBLE_GREY)
            c.setLineWidth(0.5)
            c.circle(x, y, BUBBLE_R * mm, stroke=1, fill=0)
            c.setFillColor(BUBBLE_TEXT)
            c.setFont(FONT, 6.5)
            c.drawCentredString(x, y - 2.2, str(r))
    c.setFillColor(black)


def _bubble_guide(c, x_mm, y_mm, width_mm, prefix):
    """How to fill the bubbles, with correct and wrong examples (left of the grid)."""
    x = x_mm * mm
    c.setFillColor(black)
    c.setFont(BOLD, 12)
    c.drawString(x, _pt(0, y_mm)[1], 'Roll Number')
    lines = [
        'Write each digit of your roll number in a box, then fill the matching bubble below it.',
        'Use a black or blue pen. Fill the bubble completely.',
    ]
    c.setFont(FONT, 9.5)
    y = y_mm + 6.5
    for line in lines:
        for part in simpleSplit(line, FONT, 9.5, width_mm * mm):
            c.drawString(x, _pt(0, y)[1], part)
            y += 4.6
        y += 1.2
    # Examples: one correct, three wrong.
    y += 3.5
    c.setFont(BOLD, 9.5)
    c.drawString(x, _pt(0, y + 1.2)[1], 'Correct')
    cx = x + 17 * mm
    cy = _pt(0, y)[1]
    r = BUBBLE_R * mm
    c.setStrokeColor(black)
    c.setLineWidth(0.6)
    c.circle(cx, cy, r, stroke=1, fill=1)
    c.drawString(x + 27 * mm, _pt(0, y + 1.2)[1], 'Wrong')
    for i, kind in enumerate(('tick', 'cross', 'half')):
        wx = x + 42 * mm + i * 8 * mm
        c.setStrokeColor(black)
        c.setLineWidth(0.5)
        c.circle(wx, cy, r, stroke=1, fill=0)
        c.setLineWidth(0.9)
        if kind == 'tick':
            c.line(wx - 1.3 * mm, cy, wx - 0.3 * mm, cy - 1.1 * mm)
            c.line(wx - 0.3 * mm, cy - 1.1 * mm, wx + 1.5 * mm, cy + 1.3 * mm)
        elif kind == 'cross':
            c.line(wx - 1.2 * mm, cy - 1.2 * mm, wx + 1.2 * mm, cy + 1.2 * mm)
            c.line(wx - 1.2 * mm, cy + 1.2 * mm, wx + 1.2 * mm, cy - 1.2 * mm)
        else:
            p = c.beginPath()
            p.moveTo(wx, cy - r)
            p.arcTo(wx - r, cy - r, wx + r, cy + r, startAng=270, extent=180)
            p.close()
            c.setFillColor(black)
            c.drawPath(p, stroke=0, fill=1)
    c.setFillColor(black)
    return y + BUBBLE_R + 1.0     # mm just under the examples


LEFT_COL_MM = 14.0                                    # instructions and name, left of the grid
LEFT_COL_WIDTH_MM = _FID_LEFT - FIDUCIAL / 2 - 10.0 - LEFT_COL_MM   # 10 mm clear of the squares


def _name_box(c, left_mm, top_mm, width_mm, height_mm):
    """Candidate's name in a closed box, kept clear of the bubble grid."""
    x, y = _pt(left_mm, top_mm + height_mm)
    c.setStrokeColor(black)
    c.setLineWidth(0.8)
    c.rect(x, y, width_mm * mm, height_mm * mm, stroke=1, fill=0)
    c.setFillColor(black)
    c.setFont(BOLD, 9)
    c.setFont(BOLD, 10)
    c.drawString(x + 2.5 * mm, _pt(0, top_mm + 5.0)[1], 'Candidate\'s name')
    c.setStrokeColor(GREY)
    c.setLineWidth(0.4)
    for line_mm in (top_mm + 12.5, top_mm + 20.0):
        c.line(x + 2 * mm, _pt(0, line_mm)[1], x + (width_mm - 2) * mm, _pt(0, line_mm)[1])
    c.setStrokeColor(black)


def _header_lines(university, discipline, title, part_label, compact=False):
    big, mid = (11, 9.5) if compact else (13.5, 10.5)
    lines = [(university, big, True), (discipline, mid, False), (title, big - 1, True)]
    lines.append((part_label, mid, False))
    return [line for line in lines if line[0]]


def _part_one(c, code, header, shape_text, logo, roll_digits=None, roll_prefix=''):
    university, discipline, title = header
    below = _header(c, 9.0, _header_lines(university, discipline, title, 'Written Examination'), shape_text, logo)
    _rule(c, min(below + 3.0, 34.5))

    qr_x, qr_top = _pt(QR_LEFT_MM, QR_TOP_MM)
    _code_block(c, code, qr_x, qr_top - QR_SIZE)

    if roll_digits:
        # The bubble grid is the roll; the boxes above the bubbles take the digits.
        # Left: how to fill it, then the name. Middle: the grid. Right: the QR.
        _roll_grid(c, roll_digits, roll_prefix)
        guide_end = _bubble_guide(c, LEFT_COL_MM, 45.0, LEFT_COL_WIDTH_MM, roll_prefix)
        name_top = guide_end + 4.0
        _name_box(c, LEFT_COL_MM, name_top, LEFT_COL_WIDTH_MM, min(24.0, 104.0 - name_top))
        return

    # Bubbles off: a box for the roll written by hand.
    left = 16 * mm
    c.setFillColor(black)
    c.setFont(BOLD, 12)
    c.drawString(left, _pt(0, 52.0)[1], 'Roll Number')
    box_x, box_top = _pt(16.0, 56.0)
    box_w, box_h = 132 * mm, 18 * mm
    c.setStrokeColor(black)
    c.setLineWidth(1.2)
    c.rect(box_x, box_top - box_h, box_w, box_h)
    if roll_prefix:
        c.setFont(BOLD, 16)
        c.drawString(box_x + 4 * mm, box_top - box_h / 2 - 5.5, roll_prefix)
    c.setFillColor(GREY)
    c.setFont(FONT, 9)
    c.drawString(left, _pt(0, 79.0)[1], 'Write your roll number exactly as on your admit card.')
    c.setFillColor(black)
    _field_line(c, 'Candidate\'s name:', left, _pt(0, 94.0)[1], 132 * mm)


def _tear_line(c):
    c.saveState()
    c.setStrokeColor(black)
    c.setLineWidth(0.7)
    c.setDash(5, 3)
    c.line(MARGIN - 6 * mm, TEAR_Y, PAGE_W - MARGIN + 6 * mm, TEAR_Y)
    c.restoreState()
    label = 'Tear here'
    w = c.stringWidth(label, FONT, 8) + 5 * mm
    c.setFillColor(HexColor('#ffffff'))
    c.rect(PAGE_W / 2 - w / 2, TEAR_Y - 2.5 * mm, w, 5 * mm, stroke=0, fill=1)
    c.setFillColor(black)
    c.setFont(FONT, 8)
    c.drawCentredString(PAGE_W / 2, TEAR_Y - 1 * mm, label)


def _part_two(c, code, header, shape_text, logo, instructions):
    university, discipline, title = header
    top = 114.0
    below = _header(c, top, _header_lines(university, discipline, title,
                                          'Written Examination  -  Answer Script', compact=True),
                    shape_text, logo, compact=True)
    _rule(c, below + 3.0)

    # Code and QR.
    qr_top_mm = below + 8.0
    qr_x, qr_y = _pt(QR_LEFT_MM, qr_top_mm + 34.0)
    _code_block(c, code, qr_x, qr_y, with_text=False)   # the big code beside it is enough
    left = 16 * mm
    c.setFillColor(black)
    c.setFont(BOLD, 40)
    c.drawString(left, _pt(0, qr_top_mm + 20.5)[1], display_code(code))

    # Instructions written by the committee.
    y = qr_top_mm + 46.0
    c.setFont(BOLD, 11)
    c.drawString(left, _pt(0, y)[1], 'Instructions to the candidate')
    width = 182 * mm - 4 * mm
    rows = []
    for i, item in enumerate(instructions, start=1):
        if shape_text(item, 10) is not None:
            rows.append((i, [item]))
        else:
            rows.append((i, simpleSplit(item, FONT, 10, width - 6 * mm) or ['']))
    total = sum(len(parts) for _i, parts in rows)
    limit = 241.0                       # keep clear of the signature row
    pitch = min(5.2, max(3.8, (limit - (y + 6.5)) / max(total, 1)))
    y += 6.5
    for i, parts in rows:
        c.setFont(FONT, 10)
        c.drawString(left, _pt(0, y)[1], f'{i}.')
        for part in parts:
            if y > limit:
                break
            _text(c, part, left + 6 * mm, _pt(0, y)[1], 10, shape_text, width - 6 * mm)
            y += pitch

    # Invigilator's signature and date (moved from Part 1).
    sig_y = 249.0
    _field_line(c, 'Invigilator\'s signature:', left, _pt(0, sig_y)[1], 105 * mm)
    _field_line(c, 'Date:', left + 115 * mm, _pt(0, sig_y)[1], 63 * mm)

    # Examiner box.
    box_x, box_top = _pt(14.0, 255.0)
    box_w, box_h = 182 * mm, 28 * mm
    c.setStrokeColor(black)
    c.setLineWidth(0.9)
    c.rect(box_x, box_top - box_h, box_w, box_h, stroke=1, fill=0)
    c.setFillColor(black)
    c.setFont(BOLD, 10.5)
    c.drawString(box_x + 4 * mm, box_top - 6 * mm, 'For the examiner only')
    marks_w, marks_h = 46 * mm, 11 * mm
    marks_x, marks_y = box_x + 4 * mm, box_top - box_h + 3.5 * mm
    c.setFont(FONT, 8.5)
    c.drawString(marks_x, marks_y + marks_h + 1.5 * mm, 'Total marks obtained')
    c.setLineWidth(1.1)
    c.rect(marks_x, marks_y, marks_w, marks_h, stroke=1, fill=0)
    sig_x = marks_x + marks_w + 10 * mm
    sig_w = box_x + box_w - 4 * mm - sig_x
    _field_line(c, 'Examiner\'s name:', sig_x, box_top - 12 * mm, sig_w)
    _field_line(c, 'Examiner\'s signature:', sig_x, box_top - 21 * mm, sig_w)


def clean_instructions(text):
    """Committee-typed instructions: one per line, numbering removed, at most 8."""
    import re
    items = []
    for line in (text or '').splitlines():
        line = re.sub(r'^\s*(?:\d+|[a-zA-Z]|[\u09e6-\u09ef]+)[.)]\s*', '', line).strip()
        if line:
            items.append(line[:200])
    return items[:MAX_INSTRUCTIONS]


def render_script_covers_pdf(title, codes, shape_text=lambda text, size: None,
                             roll_digits=None, roll_prefix='', *, university='',
                             discipline='', instructions=None, logo=None):
    """Return PDF bytes: one A4 cover per code.

    ``codes`` holds codes or (cover number, code) pairs. ``shape_text(text,
    size)`` returns a flowable for text that needs complex shaping (Bangla), or
    None. ``roll_digits`` prints the roll bubble grid with that many columns.
    ``logo`` is PNG bytes (drawn in grey scale) or None.
    """
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f'Answer script covers - {title}')
    logo_reader = ImageReader(io.BytesIO(logo)) if logo else None
    header = (university, discipline, title)
    items = list(instructions) if instructions else list(DEFAULT_INSTRUCTIONS)
    for index, item in enumerate(codes):
        _number, code = item if isinstance(item, (tuple, list)) else (None, item)
        if index:
            c.showPage()
        _part_one(c, code, header, shape_text, logo_reader, roll_digits, roll_prefix)
        _tear_line(c)
        _part_two(c, code, header, shape_text, logo_reader, items)
    c.save()
    return buf.getvalue()
