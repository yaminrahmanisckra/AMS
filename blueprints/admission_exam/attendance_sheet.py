"""Attendance sheet PDF: serial, roll, photo, name and a signature box."""
import io

from reportlab.lib.colors import HexColor, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas as rl_canvas

from .seat_labels import (
    BOLD, FONT, draw_flowable, draw_photo, fit_size, truncate, wrap_name,
)

ROWS_PER_PAGE = 12
MARGIN = 12 * mm
TABLE_W = A4[0] - 2 * MARGIN
TABLE_TOP = A4[1] - 43 * mm
HEAD_H = 8 * mm
ROW_H = 17.5 * mm
PHOTO_W = 12.5 * mm
PHOTO_H = 15 * mm
# (heading, width); the widths add up to TABLE_W.
COLUMNS = (
    ('SL', 11 * mm),
    ('Roll No.', 32 * mm),
    ('Photo', 18 * mm),
    ('Name', 68 * mm),
    ('Signature', 57 * mm),
)


def _draw_line_of_text(c, text, x_center, baseline, size, width, font, shape_text):
    shaped = shape_text(text, size)
    if shaped is not None:
        draw_flowable(c, shaped, x_center, baseline + size * 0.3, width)
        return
    size = fit_size(text, font, size, 7, width)
    c.setFont(font, size)
    c.drawCentredString(x_center, baseline, truncate(text, font, size, width))


def _draw_header(c, org, title, heading, details, shape_text):
    center = A4[0] / 2
    c.setFillColor(black)
    _draw_line_of_text(c, org, center, A4[1] - 14 * mm, 11, TABLE_W, FONT, shape_text)
    _draw_line_of_text(c, title, center, A4[1] - 21 * mm, 14, TABLE_W, BOLD, shape_text)
    _draw_line_of_text(c, heading, center, A4[1] - 28 * mm, 12, TABLE_W, BOLD, shape_text)
    _draw_line_of_text(c, details, center, A4[1] - 36 * mm, 10, TABLE_W, FONT, shape_text)


def _draw_table_grid(c, row_count):
    c.setFillColor(HexColor('#e8e8e8'))
    c.rect(MARGIN, TABLE_TOP - HEAD_H, TABLE_W, HEAD_H, stroke=0, fill=1)
    c.setFillColor(black)
    c.setStrokeColor(black)
    c.setLineWidth(0.6)
    bottom = TABLE_TOP - HEAD_H - row_count * ROW_H
    c.line(MARGIN, TABLE_TOP, MARGIN + TABLE_W, TABLE_TOP)
    for i in range(row_count + 1):
        y = TABLE_TOP - HEAD_H - i * ROW_H
        c.line(MARGIN, y, MARGIN + TABLE_W, y)
    x = MARGIN
    c.line(x, TABLE_TOP, x, bottom)
    c.setFont(BOLD, 10)
    for heading, width in COLUMNS:
        c.drawCentredString(x + width / 2, TABLE_TOP - HEAD_H + 2.8 * mm, heading)
        x += width
        c.line(x, TABLE_TOP, x, bottom)


def _draw_row(c, top, serial, row, shape_text):
    middle = top - ROW_H / 2
    sl_w, roll_w, photo_w, name_w, _signature_w = (width for _, width in COLUMNS)
    c.setFillColor(black)
    c.setFont(FONT, 10)
    c.drawCentredString(MARGIN + sl_w / 2, middle - 3.5, str(serial))

    x = MARGIN + sl_w
    size = fit_size(row['roll'], BOLD, 13, 7, roll_w - 3 * mm)
    c.setFont(BOLD, size)
    c.drawCentredString(x + roll_w / 2, middle - size * 0.33, row['roll'])

    x += roll_w
    draw_photo(
        c, row.get('photo'), x + (photo_w - PHOTO_W) / 2, middle - PHOTO_H / 2,
        PHOTO_W, PHOTO_H, placeholder_size=6,
    )

    x += photo_w
    text_w = name_w - 4 * mm
    c.setFillColor(black)
    shaped = shape_text(row['name'], 11)
    if shaped is not None:
        draw_flowable(c, shaped, x + name_w / 2, middle, text_w)
        return
    lines, size = wrap_name(row['name'], text_w, max_size=11)
    leading = size * 1.15
    baseline = middle + leading * (len(lines) - 1) / 2 - size * 0.33
    c.setFont(BOLD, size)
    for line in lines:
        c.drawString(x + 2 * mm, baseline, line)
        baseline -= leading


def _draw_footer(c, signer, page, pages):
    c.setFillColor(black)
    c.setFont(FONT, 10)
    y = 17 * mm
    c.drawString(MARGIN, y, 'Present: ____________')
    c.drawString(MARGIN + 45 * mm, y, 'Absent: ____________')
    right = MARGIN + TABLE_W
    c.line(right - 62 * mm, y + 3 * mm, right, y + 3 * mm)
    c.drawCentredString(right - 31 * mm, y - 1.5 * mm, signer)
    c.setFont(FONT, 8)
    c.drawCentredString(A4[0] / 2, 7 * mm, f'Page {page} of {pages}')


def render_attendance_pdf(org, title, heading, details, signer, rows,
                          shape_text=lambda text, size: None):
    """Return PDF bytes. ``rows`` hold roll, name and photo (JPEG bytes or None)."""
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f'{heading} - {title}')
    pages = -(-len(rows) // ROWS_PER_PAGE)
    for page in range(pages):
        if page:
            c.showPage()
        start = page * ROWS_PER_PAGE
        chunk = rows[start:start + ROWS_PER_PAGE]
        _draw_header(c, org, title, heading, details, shape_text)
        _draw_table_grid(c, len(chunk))
        for i, row in enumerate(chunk):
            _draw_row(c, TABLE_TOP - HEAD_H - i * ROW_H, start + i + 1, row, shape_text)
        _draw_footer(c, signer, page + 1, pages)
    c.save()
    return buf.getvalue()
