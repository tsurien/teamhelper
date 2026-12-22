"""건강기록 PDF (API-057, FR-056).

저장된 기록만 담는다. 진단서 원본과 추정한 진단은 넣지 않고, 만든 파일은 저장하지 않는다.
"""

import io
from collections.abc import Sequence
from datetime import date

from reportlab.graphics.shapes import Circle, Drawing, Line, PolyLine, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    Flowable,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import today_kst
from app.core.errors import ApiError, ErrorDetail
from app.core.pdf import BOLD, REGULAR, printable, use_korean_fonts
from app.health.models import HealthNote, MedicalVisit, WeightMeasurement
from app.pets.age import display_age
from app.pets.models import Pet

_SPECIES = {"dog": "강아지", "cat": "고양이"}
_VISIT_TYPES = {
    "consultation": "진료",
    "test": "검사",
    "prescription": "처방",
    "vaccination": "접종",
}
_ITEM_TYPES = {
    "test": "검사",
    "prescription": "처방",
    "vaccination": "접종",
    "finding": "소견",
}
_NOTE_TYPES = {"symptom": "증상", "medication": "투약", "other": "기타"}
_SOURCES = {"chat": "챗봇 입력", "document": "진료 문서"}
_ENTRY = {"extracted": "문서에서 읽음", "manual": "직접 입력"}
_MISSING = "미기록"

_INK, _MUTED = colors.HexColor("#3A2E2A"), colors.HexColor("#7A6C66")
_LINE, _ACCENT = colors.HexColor("#E3D8D0"), colors.HexColor("#C0603A")
_WIDTH = A4[0] - 40 * mm

_BODY = ParagraphStyle(
    "body", fontName=REGULAR, fontSize=9.5, leading=14, textColor=_INK, wordWrap="CJK"
)
_SMALL = ParagraphStyle("small", parent=_BODY, fontSize=8, leading=12, textColor=_MUTED)
_TITLE = ParagraphStyle("title", parent=_BODY, fontName=BOLD, fontSize=18, leading=24)
_HEADING = ParagraphStyle(
    "heading", parent=_BODY, fontName=BOLD, fontSize=12, leading=18, spaceBefore=12, spaceAfter=4
)
_STRONG = ParagraphStyle("strong", parent=_BODY, fontName=BOLD)


def _text(value: str | None, style: ParagraphStyle = _BODY) -> Paragraph:
    return Paragraph(printable(value or _MISSING), style)


def _table(header: Sequence[str], rows: Sequence[Sequence[str]], widths: Sequence[float]) -> Table:
    table = Table(
        [[_text(cell, _STRONG) for cell in header]]
        + [[_text(cell) for cell in row] for row in rows],
        colWidths=[_WIDTH * width for width in widths],
        repeatRows=1,
    )
    table.setStyle(
        TableStyle(
            [
                ("LINEBELOW", (0, 0), (-1, 0), 1, _MUTED),
                ("LINEBELOW", (0, 1), (-1, -1), 0.5, _LINE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    return table


def _pet_info(pet: Pet) -> Table:
    rows = [
        ("이름", pet.name),
        ("종류", _SPECIES[pet.species]),
        ("나이", display_age(pet, today_kst())),
        ("생년월일", pet.birth_date.isoformat() if pet.birth_date else None),
        ("입양일", pet.adopted_on.isoformat() if pet.adopted_on else None),
    ]
    table = Table(
        [[_text(label, _STRONG), _text(value)] for label, value in rows],
        colWidths=[_WIDTH * 0.2, _WIDTH * 0.8],
    )
    table.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 2)]))
    return table


def _weight_graph(rows: Sequence[WeightMeasurement]) -> Drawing:
    """기록한 값만 점으로 찍는다. 빈 날짜를 채우거나 정상 여부를 표시하지 않는다."""
    height, left, bottom, top = 130.0, 34.0, 20.0, 14.0
    values = [float(row.weight_kg) for row in rows]
    low, high = min(values), max(values)
    margin = (high - low) * 0.15 or max(high * 0.05, 0.1)
    low, high = low - margin, high + margin
    first = rows[0].measured_on
    days = max((rows[-1].measured_on - first).days, 1)

    drawing = Drawing(_WIDTH, height)
    for step in range(3):
        value = low + (high - low) * step / 2
        y = bottom + (height - bottom - top) * step / 2
        drawing.add(Line(left, y, _WIDTH, y, strokeColor=_LINE, strokeWidth=0.5))
        drawing.add(
            String(
                left - 4,
                y - 3,
                f"{value:.1f}",
                fontName=REGULAR,
                fontSize=7,
                fillColor=_MUTED,
                textAnchor="end",
            )
        )
    points = [
        (
            left + 8 + (_WIDTH - left - 24) * (row.measured_on - first).days / days,
            bottom + (height - bottom - top) * (value - low) / (high - low),
        )
        for row, value in zip(rows, values, strict=True)
    ]
    drawing.add(PolyLine(points, strokeColor=_ACCENT, strokeWidth=1.5))
    for x, y in points:
        drawing.add(Circle(x, y, 2.5, fillColor=_ACCENT, strokeColor=None))
    for row, (x, _), anchor in (
        (rows[0], points[0], "start"),
        (rows[-1], points[-1], "end"),
    ):
        drawing.add(
            String(
                x,
                5,
                row.measured_on.isoformat(),
                fontName=REGULAR,
                fontSize=7,
                fillColor=_MUTED,
                textAnchor=anchor,
            )
        )
    return drawing


def _visit_block(visit: MedicalVisit) -> list[Flowable]:
    title = (
        f"{visit.visited_on.isoformat()}  {visit.hospital_name or '병원 이름 ' + _MISSING}"
        f"  ({_VISIT_TYPES[visit.visit_type]})"
    )
    blocks: list[Flowable] = [
        KeepTogether([_text(title, _STRONG), _text(visit.summary)]),
    ]
    for item in visit.items:
        value = " ".join(part for part in (item.get("value"), item.get("unit")) if part)
        parts = [item["name"], value, item.get("note")]
        line = f"· {_ITEM_TYPES[item['category']]}: " + " / ".join(part for part in parts if part)
        blocks.append(_text(line))
    blocks += [_text(f"입력 방법: {_ENTRY[visit.entry_method]}", _SMALL), Spacer(1, 6)]
    return blocks


def _footer(canvas: Canvas, document: SimpleDocTemplate) -> None:
    canvas.saveState()
    canvas.setFont(REGULAR, 7.5)
    canvas.setFillColor(_MUTED)
    canvas.drawString(
        20 * mm, 10 * mm, "크럼비에 저장된 기록만 담았어요. 진단이나 판정이 아니에요."
    )
    canvas.drawRightString(A4[0] - 20 * mm, 10 * mm, str(document.page))
    canvas.restoreState()


def build(session: Session, pet: Pet, date_from: date, date_to: date) -> bytes:
    if date_to < date_from:
        detail = ErrorDetail(field="date_to", reason="시작일과 같거나 이후여야 해요.")
        raise ApiError("validation_error", details=[detail])
    visits = session.scalars(
        select(MedicalVisit)
        .where(MedicalVisit.pet_id == pet.id, MedicalVisit.visited_on.between(date_from, date_to))
        .order_by(MedicalVisit.visited_on, MedicalVisit.id)
    ).all()
    weights = session.scalars(
        select(WeightMeasurement)
        .where(
            WeightMeasurement.pet_id == pet.id,
            WeightMeasurement.measured_on.between(date_from, date_to),
        )
        .order_by(WeightMeasurement.measured_on)
    ).all()
    notes = session.scalars(
        select(HealthNote)
        .where(HealthNote.pet_id == pet.id, HealthNote.noted_on.between(date_from, date_to))
        .order_by(HealthNote.noted_on, HealthNote.id)
    ).all()
    if not (visits or weights or notes):
        raise ApiError("no_health_records")

    use_korean_fonts()
    period = f"{date_from.isoformat()} ~ {date_to.isoformat()}"
    story: list[Flowable] = [
        _text(f"{pet.name}의 건강기록", _TITLE),
        _text(f"기간 {period} · 만든 날 {today_kst().isoformat()}", _SMALL),
        _text("반려동물 정보", _HEADING),
        _pet_info(pet),
        _text(f"진료 이력 {len(visits)}건", _HEADING),
    ]
    story += [block for visit in visits for block in _visit_block(visit)] or [
        _text("이 기간에 저장한 진료 이력이 없어요.", _SMALL)
    ]
    story.append(_text(f"몸무게 {len(weights)}건", _HEADING))
    if len(weights) >= 2:
        story.append(_weight_graph(weights))
    story.append(
        _table(
            ("측정일", "몸무게", "입력 출처"),
            [
                (
                    row.measured_on.isoformat(),
                    f"{row.weight_kg.normalize():f}kg",
                    _SOURCES[row.source],
                )
                for row in weights
            ],
            (0.35, 0.3, 0.35),
        )
        if weights
        else _text("이 기간에 저장한 몸무게가 없어요.", _SMALL)
    )
    story.append(_text(f"건강 메모 {len(notes)}건", _HEADING))
    story.append(
        _table(
            ("기록일", "유형", "내용"),
            [(row.noted_on.isoformat(), _NOTE_TYPES[row.note_type], row.content) for row in notes],
            (0.2, 0.12, 0.68),
        )
        if notes
        else _text("이 기간에 저장한 건강 메모가 없어요.", _SMALL)
    )

    output = io.BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title="크럼비 건강기록",
        author="크럼비",
    )
    document.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return output.getvalue()
