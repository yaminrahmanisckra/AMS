"""Cut-and-paste seat labels: ten per A4 sheet, one per candidate."""
import io

from reportlab.lib.colors import HexColor, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas as rl_canvas

COLS = 2
ROWS = 5
PER_PAGE = COLS * ROWS
MARGIN_X = 8 * mm
MARGIN_Y = 8 * mm
LABEL_W = (A4[0] - 2 * MARGIN_X) / COLS
LABEL_H = (A4[1] - 2 * MARGIN_Y) / ROWS
PAD = 4 * mm
PHOTO_W = 32 * mm
PHOTO_H = 38.4 * mm

FONT = 'Times-Roman'
BOLD = 'Times-Bold'
GREY = HexColor('#555555')


def fit_size(text, font, max_size, min_size, width):
    size = max_size
    while size > min_size and stringWidth(text, font, size) > width:
        size -= 0.5
    return size


def truncate(text, font, size, width):
    if stringWidth(text, font, size) <= width:
        return text
    while text and stringWidth(text + '...', font, size) > width:
        text = text[:-1]
    return text.rstrip() + '...'


def wrap_name(name, width, max_lines=3, max_size=14.0):
    """Largest size at which the whole name fits, without splitting a word."""
    size = max_size
    while size > 7:
        lines = simpleSplit(name, BOLD, size, width)
        if len(lines) <= max_lines and all(
            stringWidth(line, BOLD, size) <= width for line in lines
        ):
            return lines, size
        size -= 0.5
    lines = simpleSplit(name, BOLD, size, width)[:max_lines]
    return [truncate(line, BOLD, size, width) for line in lines], size


def draw_flowable(c, flowable, center_x, center_y, width):
    """Draw a shaped-text flowable centred, shrunk evenly if it is too wide."""
    w, h = flowable.wrap(10000, 10000)
    scale = min(1.0, width / w) if w else 1.0
    c.saveState()
    c.translate(center_x - w * scale / 2, center_y - h * scale / 2)
    c.scale(scale, scale)
    flowable.drawOn(c, 0, 0)
    c.restoreState()


def draw_photo(c, photo_jpeg, x, y, width=PHOTO_W, height=PHOTO_H, placeholder_size=9):
    if photo_jpeg:
        try:
            c.drawImage(
                ImageReader(io.BytesIO(photo_jpeg)), x, y, width, height,
                preserveAspectRatio=True, anchor='c',
            )
        except Exception:
            photo_jpeg = None
    if not photo_jpeg:
        c.setFillColor(GREY)
        c.setFont(FONT, placeholder_size)
        c.drawCentredString(x + width / 2, y + height / 2 - 3, 'No photo')
    c.setStrokeColor(black)
    c.setLineWidth(0.6)
    c.rect(x, y, width, height)


def _draw_label(c, x, y, title, label, shape_text):
    header_y = y + LABEL_H - PAD - 7
    center = x + LABEL_W / 2
    shaped = shape_text(title, 9)
    if shaped is not None:
        draw_flowable(c, shaped, center, header_y + 3, LABEL_W - 2 * PAD)
    else:
        size = fit_size(title, BOLD, 10, 7, LABEL_W - 2 * PAD)
        c.setFillColor(black)
        c.setFont(BOLD, size)
        c.drawCentredString(center, header_y, truncate(title, BOLD, size, LABEL_W - 2 * PAD))

    photo_x = x + PAD
    photo_y = y + PAD
    draw_photo(c, label.get('photo'), photo_x, photo_y)

    text_x = photo_x + PHOTO_W + 4 * mm
    text_w = x + LABEL_W - PAD - text_x
    text_center = text_x + text_w / 2
    top = photo_y + PHOTO_H

    c.setFillColor(GREY)
    c.setFont(FONT, 10)
    c.drawCentredString(text_center, top - 9, 'Roll No.')
    roll = label['roll']
    size = fit_size(roll, BOLD, 40, 8, text_w)
    c.setFillColor(black)
    c.setFont(BOLD, size)
    c.drawCentredString(text_center, top - 32 - size * 0.33, roll)

    # The name block is centred in the area below the roll.
    name_center = photo_y + 8.5 * mm
    shaped = shape_text(label['name'], 14)
    if shaped is not None:
        draw_flowable(c, shaped, text_center, name_center, text_w)
        return
    lines, size = wrap_name(label['name'], text_w)
    leading = size * 1.15
    baseline = name_center + leading * (len(lines) - 1) / 2 - size * 0.33
    c.setFont(BOLD, size)
    for line in lines:
        c.drawCentredString(text_center, baseline, line)
        baseline -= leading


def _draw_cut_lines(c, count):
    """Dashed guides around the used labels; neighbours share a single cut."""
    rows = -(-count // COLS)
    top = A4[1] - MARGIN_Y
    bottom = top - rows * LABEL_H
    c.saveState()
    c.setStrokeColor(GREY)
    c.setLineWidth(0.5)
    c.setDash(4, 3)
    for col in range(COLS + 1):
        c.line(MARGIN_X + col * LABEL_W, top, MARGIN_X + col * LABEL_W, bottom)
    for row in range(rows + 1):
        c.line(MARGIN_X, top - row * LABEL_H, A4[0] - MARGIN_X, top - row * LABEL_H)
    c.restoreState()


def render_seat_labels_pdf(title, labels, shape_text=lambda text, size: None):
    """Return PDF bytes. Each label is a dict with roll, name and photo (JPEG bytes).

    ``shape_text(text, size)`` returns a flowable for text that needs complex
    shaping (Bangla), or None to draw it with the standard font.
    """
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f'Seat labels - {title}')
    for index, label in enumerate(labels):
        slot = index % PER_PAGE
        if slot == 0:
            if index:
                c.showPage()
            _draw_cut_lines(c, min(PER_PAGE, len(labels) - index))
        row, col = divmod(slot, COLS)
        x = MARGIN_X + col * LABEL_W
        y = A4[1] - MARGIN_Y - (row + 1) * LABEL_H
        _draw_label(c, x, y, title, label, shape_text)
    c.save()
    return buf.getvalue()
