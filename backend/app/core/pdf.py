"""PDF에 쓰는 한글 글꼴(나눔고딕, SIL OFL)."""

from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

REGULAR, BOLD = "NanumGothic", "NanumGothic-Bold"
_FONTS = Path(__file__).parents[1] / "assets" / "fonts"


@lru_cache
def use_korean_fonts() -> None:
    pdfmetrics.registerFont(TTFont(REGULAR, _FONTS / "NanumGothic-Regular.ttf"))
    pdfmetrics.registerFont(TTFont(BOLD, _FONTS / "NanumGothic-Bold.ttf"))
    pdfmetrics.registerFontFamily(REGULAR, normal=REGULAR, bold=BOLD)


def printable(text: str) -> str:
    """글꼴에 없는 글자(이모지 등)를 빼고, 태그로 읽힐 기호를 바꾼다."""
    use_korean_fonts()
    glyphs = pdfmetrics.getFont(REGULAR).face.charToGlyph
    kept = "".join(char for char in text if char == "\n" or ord(char) in glyphs)
    return escape(kept).replace("\n", "<br/>")
