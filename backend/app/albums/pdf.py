"""앨범 PDF. 정사각형 쪽에 사진과 짧은 글을 놓는다."""

import io
import uuid
from collections.abc import Callable, Sequence
from datetime import date

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph

from app.albums.schemas import AlbumPage
from app.core.pdf import BOLD, REGULAR, printable, use_korean_fonts

_SIDE = 210 * mm
_MARGIN = 16 * mm
_GAP = 4 * mm
_MAX_TEXT = 60 * mm
_PAPER, _INK = colors.HexColor("#FFFBF6"), colors.HexColor("#3A2E2A")
_MUTED = colors.HexColor("#7A6C66")
_TITLE = ParagraphStyle(
    "album-title",
    fontName=BOLD,
    fontSize=26,
    leading=36,
    alignment=TA_CENTER,
    textColor=_INK,
    wordWrap="CJK",
)
_TEXT_SIZES = (12, 10, 8)  # 글이 길면 한 쪽에 들어갈 때까지 줄인다.

Box = tuple[float, float, float, float]


def _boxes(count: int, width: float, height: float) -> list[Box]:
    """왼쪽 위부터 채우는 (x, y, 너비, 높이). 3장이면 마지막 사진이 아래 줄 전체를 쓴다."""
    half_w, half_h = (width - _GAP) / 2, (height - _GAP) / 2
    if count == 1:
        return [(0, 0, width, height)]
    if count == 2:
        return [(0, 0, half_w, height), (half_w + _GAP, 0, half_w, height)]
    top = [(0, half_h + _GAP, half_w, half_h), (half_w + _GAP, half_h + _GAP, half_w, half_h)]
    if count == 3:
        return [*top, (0, 0, width, half_h)]
    return [*top, (0, 0, half_w, half_h), (half_w + _GAP, 0, half_w, half_h)]


def _draw_photo(canvas: Canvas, data: bytes, box: Box) -> None:
    """사진을 자르지 않고 칸 안에 맞춘다."""
    image = ImageReader(io.BytesIO(data))
    width, height = image.getSize()
    x, y, box_width, box_height = box
    scale = min(box_width / width, box_height / height)
    drawn_w, drawn_h = width * scale, height * scale
    canvas.drawImage(
        image,
        _MARGIN + x + (box_width - drawn_w) / 2,
        y + (box_height - drawn_h) / 2,
        drawn_w,
        drawn_h,
    )


def _fit_text(text: str, width: float) -> tuple[Paragraph, float]:
    for size in _TEXT_SIZES:
        style = ParagraphStyle(
            f"album-text-{size}",
            fontName=REGULAR,
            fontSize=size,
            leading=size * 1.6,
            alignment=TA_CENTER,
            textColor=_INK,
            wordWrap="CJK",
        )
        paragraph = Paragraph(printable(text), style)
        _, height = paragraph.wrap(width, _SIDE)
        if height <= _MAX_TEXT:
            break
    return paragraph, height


def _background(canvas: Canvas) -> None:
    canvas.setFillColor(_PAPER)
    canvas.rect(0, 0, _SIDE, _SIDE, stroke=0, fill=1)


def build(
    title: str,
    period: tuple[date, date],
    pages: Sequence[AlbumPage],
    read_photo: Callable[[uuid.UUID], bytes],
) -> bytes:
    use_korean_fonts()
    output, inner = io.BytesIO(), _SIDE - 2 * _MARGIN
    canvas = Canvas(output, pagesize=(_SIDE, _SIDE))
    canvas.setTitle(title)
    canvas.setAuthor("크럼비")

    _background(canvas)
    heading = Paragraph(printable(title), _TITLE)
    _, height = heading.wrap(inner, _SIDE)
    heading.drawOn(canvas, _MARGIN, _SIDE / 2)
    canvas.setFont(REGULAR, 11)
    canvas.setFillColor(_MUTED)
    canvas.drawCentredString(
        _SIDE / 2, _SIDE / 2 - 10 * mm, f"{period[0]:%Y.%m.%d} ~ {period[1]:%Y.%m.%d}"
    )
    canvas.showPage()

    for number, page in enumerate(pages, start=1):
        _background(canvas)
        bottom = _MARGIN + 6 * mm
        if page.text:
            paragraph, height = _fit_text(page.text, inner)
            paragraph.drawOn(canvas, _MARGIN, bottom)
            bottom += height + 6 * mm
        boxes = _boxes(len(page.photo_ids), inner, _SIDE - _MARGIN - bottom)
        for photo_id, (x, y, width, box_height) in zip(page.photo_ids, boxes, strict=True):
            _draw_photo(canvas, read_photo(photo_id), (x, bottom + y, width, box_height))
        canvas.setFont(REGULAR, 8)
        canvas.setFillColor(_MUTED)
        canvas.drawCentredString(_SIDE / 2, 9 * mm, str(number))
        canvas.showPage()
    canvas.save()
    return output.getvalue()
