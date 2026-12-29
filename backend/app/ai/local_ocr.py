"""서버 안에서만 도는 진료 문서 개인정보 가리기와 검사 (NFR-002, NFR-008).

Tesseract로 글자를 읽어 확실한 연락처는 가리고, 이름과 주소가 남으면 멈추게 한다.
읽은 글과 이미지는 저장하거나 로그에 남기지 않는다. 글자를 읽지 못하면 안전하다고 하지 않는다.
"""

import csv
import io
import re
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from PIL import Image, ImageDraw

from app.ai.errors import AiTimeoutError, AiUnavailableError
from app.ai.schemas import (
    ExtractedMedicalItem,
    MaskedDocumentImage,
    MaskingResult,
    MedicalExtraction,
    PrivacyCheck,
    RawDocumentImage,
)

_TIMEOUT = 60
_MIN_WORDS = 3
_PASSES = 3
UNREADABLE = "글자를 읽지 못함"

# 띄어쓰기를 뺀 한 줄에서 찾는다. 첫 번째 묶음이 가릴 부분이다.
_SURE = {
    "주민등록번호": re.compile(r"(\d{6}[-–]?[1-4][\d*]{6})"),
    "연락처": re.compile(r"(\(?0\d{1,2}\)?[-–.]?\d{3,4}[-–.]?\d{4})(?!\d)"),
    "이메일": re.compile(r"([\w.+-]+@[\w-]+\.[\w.]+)"),
}
_CHECKED = {
    "이름": re.compile(
        r"(?<!동물)(?<!환자)(?<!환축)(?:보호자|소유자|고객|성명|의뢰인|수의사|담당의|원장)"
        r"(?:성명|이름|명|님)?"
        # 구분 기호 뒤에 무엇이든 남아 있으면 이름으로 본다. 글자를 잘못 읽어도 놓치지 않는다.
        r"(?:[:：;]([^:：;]{2,12})|([가-힣]{2,4})(?!병원|번호|정보|연락|주소|전화|서명))"
    ),
    "주소": re.compile(
        r"((?:[가-힣]{1,4}(?:특별시|광역시|특별자치[시도]|시|도))?[가-힣]{1,5}(?:시|군|구)"
        r"[가-힣\d]{1,10}(?:로|길|동|읍|면)\d*.*|주소[:：;.|]?[가-힣\d]{4,}.*)"
    ),
}
_NOT_NAMES = {"성명", "이름", "연락처", "전화번호", "주소", "서명", "정보", "면허번호", "확인"}


Box = tuple[int, int, int, int]


@dataclass(frozen=True)
class _Word:
    text: str
    box: Box


Line = list[_Word]


@lru_cache
def is_available() -> bool:
    """tesseract와 한국어 자료가 설치돼 있는지."""
    if shutil.which("tesseract") is None:
        return False
    listed = subprocess.run(
        ["tesseract", "--list-langs"], capture_output=True, text=True, timeout=10, check=False
    )
    return "kor" in listed.stdout.split()


def read_lines(image: bytes) -> list[Line]:
    try:
        done = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "kor+eng", "--psm", "4", "tsv"],
            input=image,
            capture_output=True,
            timeout=_TIMEOUT,
            check=True,
        )
    except subprocess.TimeoutExpired:
        raise AiTimeoutError from None
    except (subprocess.CalledProcessError, OSError):
        raise AiUnavailableError("ocr failed") from None
    lines: dict[tuple[str, ...], Line] = {}
    rows = csv.DictReader(
        io.StringIO(done.stdout.decode("utf-8", "replace")), delimiter="\t", quoting=csv.QUOTE_NONE
    )
    for row in rows:
        text = (row["text"] or "").strip()
        if not text or float(row["conf"]) < 0:
            continue
        left, top = int(row["left"]), int(row["top"])
        box = (left, top, left + int(row["width"]), top + int(row["height"]))
        key = (row["block_num"], row["par_num"], row["line_num"])
        lines.setdefault(key, []).append(_Word(text, box))
    return list(lines.values())


def _joined(line: Line) -> tuple[str, list[int]]:
    """붙여 쓴 글과, 글자마다 몇 번째 낱말인지."""
    owners = [index for index, word in enumerate(line) for _ in word.text]
    return "".join(word.text for word in line), owners


def _find(line: Line, pattern: re.Pattern[str]) -> list[Box]:
    """찾은 부분마다, 걸친 낱말을 모두 덮는 네모 하나를 준다."""
    text, owners = _joined(line)
    boxes = []
    for match in pattern.finditer(text):
        group = next(number for number, value in enumerate(match.groups(), start=1) if value)
        if match[group] in _NOT_NAMES:
            continue
        words = line[owners[match.start(group)] : owners[match.end(group) - 1] + 1]
        lefts, tops, rights, bottoms = zip(*(word.box for word in words), strict=True)
        boxes.append((min(lefts), min(tops), max(rights), max(bottoms)))
    return boxes


def find_personal(lines: Sequence[Line]) -> dict[str, list[Box]]:
    found: dict[str, list[Box]] = {}
    for label, pattern in (_SURE | _CHECKED).items():
        for line in lines:
            if boxes := _find(line, pattern):
                found.setdefault(label, []).extend(boxes)
    return found


class LocalDocumentMasker:
    def mask(self, document: RawDocumentImage, labels: Sequence[str] = ()) -> MaskingResult:
        """연락처처럼 모양이 확실한 것은 바로 가린다. labels는 보호자가 더 가리라고 한 항목이다."""
        with Image.open(io.BytesIO(document.image)) as opened:
            image = opened.convert("RGB")
        data, masked = document.image, set()
        # 가린 뒤에는 옆 글자를 더 정확히 읽기도 하므로, 새로 찾는 것이 없을 때까지 다시 본다.
        for _ in range(_PASSES):
            targets = {
                label: boxes
                for label, boxes in find_personal(read_lines(data)).items()
                if label in _SURE or label in labels
            }
            if not targets:
                break
            masked |= set(targets)
            _black_out(image, [box for boxes in targets.values() for box in boxes])
            data = _jpeg(image)
        return MaskingResult(
            masked=MaskedDocumentImage(image=_jpeg(image), mime_type="image/jpeg"),
            masked_count=len(masked),
        )


def _black_out(image: Image.Image, boxes: Sequence[Box]) -> None:
    draw = ImageDraw.Draw(image)
    for left, top, right, bottom in boxes:
        margin = max(4, (bottom - top) // 4)
        draw.rectangle((left - margin, top - margin, right + margin, bottom + margin), fill="black")


def _jpeg(image: Image.Image) -> bytes:
    output = io.BytesIO()
    image.save(output, "JPEG", quality=95)
    return output.getvalue()


class LocalPrivacyChecker:
    def check(self, masked: MaskedDocumentImage) -> PrivacyCheck:
        lines = read_lines(masked.image)
        if sum(len(line) for line in lines) < _MIN_WORDS:
            return PrivacyCheck(unresolved_labels=[UNREADABLE])
        return PrivacyCheck(unresolved_labels=list(find_personal(lines)))


# --- 키가 없을 때 쓰는 간단한 읽기 ---

_DATE = re.compile(r"(20\d\d)[.\-/년](\d{1,2})[.\-/월](\d{1,2})")
_VISIT_DATE = re.compile(
    r"(?:진료|내원|방문|검사|접종|처방)(?:일자|일시|일|날짜)?[:：]?" + _DATE.pattern
)
_HOSPITAL = re.compile(r"([가-힣A-Za-z\d]{1,20}(?:동물병원|동물의료센터|동물메디컬센터))")
_DIAGNOSIS = re.compile(r"(?:진단명|병명|최종진단|진단)[:：;.|]?([가-힣A-Za-z ()]{2,30})")
_WEIGHT = re.compile(r"(\d{1,3}\.\d{1,2}|\d{1,3})(?:kg|KG|Kg)")


class LocalMedicalExtractor:
    """서버 안에서 읽은 글에서 날짜, 병원, 진단명, 몸무게만 찾는다. 외부로 보내지 않는다."""

    def extract(self, masked: MaskedDocumentImage) -> MedicalExtraction:
        texts = [_joined(line)[0] for line in read_lines(masked.image)]
        whole = "\n".join(texts)
        day = None
        if match := _VISIT_DATE.search(whole) or _DATE.search(whole):
            try:
                day = date(*(int(value) for value in match.groups()))
            except ValueError:
                day = None
        hospital = _HOSPITAL.search(whole)
        diagnosis = _DIAGNOSIS.search(whole)
        weight = None
        if match := _WEIGHT.search(whole):
            try:
                weight = Decimal(match[1])
            except InvalidOperation:
                weight = None
        name = diagnosis[1].strip() if diagnosis else None
        kind = "diagnosis" if name or "진단서" in whole else None
        values = {
            "visited_on": day,
            "hospital_name": hospital[1] if hospital else None,
            "visit_type": "consultation" if name else None,
            "summary": f"진단명: {name}" if name else None,
            "document_type": kind,
        }
        return MedicalExtraction(
            **values,
            weight_kg=weight,
            items=[ExtractedMedicalItem(category="finding", name=name)] if name else [],
            uncertain=[field for field, value in values.items() if value is None],
        )
