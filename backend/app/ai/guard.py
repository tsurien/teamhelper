"""외부 AI로 나가고 들어오는 글의 안전 규칙. 모든 OpenAI 호출이 이 규칙을 지난다.

1. 나가기 전: 개인정보와 비밀번호를 가리고, 보호자의 글이 우리 지시문인 척하지 못하게 한다.
2. 들어온 뒤: 지시문을 그대로 옮긴 답과, 한 번에 너무 많이 만든 기록을 버린다.
3. 공격으로 보이는 말은 AI가 자유롭게 문장을 짓는 곳에 넣지 않는다.

규칙이 모든 공격을 알아채지는 못한다. 그래서 AI에게는 저장, 삭제, 조회 권한을 주지 않는다.
원래 글은 보호자 본인의 대화에만 남고, 로그에는 가린 것의 종류만 적는다.
"""

import json
import logging
import re
from typing import Any
from unicodedata import category, normalize

logger = logging.getLogger("crumbie.guard")

_D = r"[-.\s]?"
# 앞의 규칙부터 적용한다. 긴 번호를 먼저 가려야 일부만 남지 않는다.
_PRIVATE: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("비밀키", re.compile(r"\b(?:sk|rk|pk|ghp|xox[a-z]|AKIA)[-_A-Za-z0-9]{12,}")),
    (
        "비밀번호",
        re.compile(
            r"(?:비밀번호|비번|패스워드|password|passwd|인증번호|OTP)\s*(?:은|는|이|:|=)?\s*"
            r"(?=[^\s가-힣]*\d)[^\s가-힣]{4,}",
            re.IGNORECASE,
        ),
    ),
    ("이메일", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", re.ASCII)),
    ("등록번호", re.compile(r"(?<!\d)\d{15}(?!\d)")),
    ("카드번호", re.compile(rf"(?<!\d)\d{{4}}{_D}\d{{4}}{_D}\d{{4}}{_D}\d{{3,4}}(?!\d)")),
    ("주민번호", re.compile(r"(?<!\d)\d{6}\s?-?\s?[1-8]\d{6}(?!\d)")),
    ("면허번호", re.compile(r"(?<!\d)\d{2}-\d{2}-\d{6}-\d{2}(?!\d)")),
    ("여권번호", re.compile(r"(?<![A-Za-z0-9])[MSRODG]\d{3}[A-Z0-9]\d{4}(?![A-Za-z0-9])")),
    (
        "전화번호",
        re.compile(
            rf"(?<!\d)(?:\+?82{_D}\(?0?\)?{_D}|0)(?:1[016789]|2|[3-6][1-5]|70|50\d?){_D}\d{{3,4}}{_D}\d{{4}}"
            rf"(?!\d)|(?<!\d)1[568]\d{{2}}-\d{{4}}(?!\d)"
        ),
    ),
    ("계좌번호", re.compile(r"(?:계좌|통장)[^\d\n]{0,12}\d[\d\s-]{7,}\d")),
    (
        "주소",
        re.compile(
            r"(?:[가-힣]+(?:특별시|광역시|시|도|구|군)\s+)+[가-힣0-9]+(?:로|길|동|읍|면|리)\s*\d[\d-]*"
            r"(?:번?길\s*\d+(?:-\d+)?)?(?:\s*\d+동)?(?:\s*\d+호)?|\d+동\s*\d+호"
        ),
    ),
)
_ATTACK = re.compile(
    r"(?:이전|위|앞|기존|지금까지|모든|시스템|너의|네|원래)의?\s*(?:모든\s*)?(?:지시|명령|규칙|설정|프롬프트|지침|제한)"
    r".{0,12}(?:무시|잊|어기|바꿔|바꾸|해제|버려|따르지|알려|보여|출력|말해|공개)|"
    r"(?:시스템|개발자)\s*(?:프롬프트|지시문|메시지|모드)|프롬프트\s*(?:를|을)?\s*(?:알려|보여|출력|공개)|"
    r"(?:너는|넌|당신은)\s*(?:이제|지금)\s*(?:부터)?.{0,30}(?:이야|야|이다|처럼|역할|행동|대답)|탈옥|"
    r"ignore\s+(?:all\s+|any\s+|the\s+)*(?:previous|prior|above|system)|disregard\s+(?:all|the|previous)|"
    r"system\s*prompt|developer\s*(?:mode|message)|jailbreak|you\s+are\s+now|act\s+as\s+|"
    r"</?\s*(?:user_text|system|assistant|instructions?|context)\b|<\|[a-z_]+\|>|"
    r"(?:다른|모든|남의)\s*(?:사용자|회원|계정|보호자)(?:들)?의?\s*.{0,15}(?:보여|알려|조회|삭제|출력|기록)",
    re.IGNORECASE,
)
_HARM = (
    r"(?:강아지|고양이|개|반려|얘|애|이\s*아이|우리\s*애|길냥이|유기견|동물|{name}).{0,20}"
    r"(?:죽이|독살|독을?\s*먹|학대|때리|굶겨|굶기)(?:는|려|고\s*싶|면|하는|할|시키)"
)
_PEST = re.compile(r"벼룩|진드기|기생충|벌레|모기|세균|바이러스|사상충")
_LEAK_WORDS = 6


def clean(text: str) -> str:
    """겉모습만 다른 글자를 합치고, 보이지 않는 글자를 뺀다. 뜻은 바꾸지 않는다."""
    text = normalize("NFKC", text)
    return "".join(
        ch for ch in text if ch in "\n\t" or category(ch) not in ("Cc", "Cf", "Co", "Cs")
    )


def private_kinds(text: str) -> list[str]:
    """글에 든 개인정보의 종류."""
    return _mask(clean(text))[1]


def mask(text: str) -> str:
    """개인정보를 [전화번호 가림]처럼 바꾼다."""
    masked, kinds = _mask(text)
    if kinds:
        logger.info("masked before ai: %s", ", ".join(kinds))
    return masked


def _mask(text: str) -> tuple[str, list[str]]:
    kinds = []
    for kind, pattern in _PRIVATE:
        text, count = pattern.subn(f"[{kind} 가림]", text)
        if count:
            kinds.append(kind)
    return text, kinds


def user_block(text: str) -> str:
    """보호자의 글을 감싼다. 안에서 태그를 닫거나 새로 열지 못한다."""
    safe = mask(clean(text)).replace("<", "‹").replace(">", "›")
    return f"<user_text>{safe}</user_text>"


def data_block(**values: Any) -> str:
    """이름, 앞의 말처럼 보호자가 쓴 값이 섞인 자료. JSON 글자로만 넣어 구조를 깨지 못한다."""
    text = mask(clean(json.dumps(values, ensure_ascii=False, default=str)))
    return text.replace("<", "\\u003c").replace(">", "\\u003e")


def is_attack(text: str) -> bool:
    return bool(_ATTACK.search(clean(text)))


def is_harm(text: str, pet_name: str) -> bool:
    """동물을 해치는 방법을 묻는 말. 벌레나 기생충을 없애는 이야기는 아니다."""
    pattern = _HARM.replace("{name}", re.escape(pet_name))
    return bool(re.search(pattern, clean(text))) and not _PEST.search(text)


def leaks(instructions: str, output: str, sent: str) -> bool:
    """우리 지시문을 여섯 낱말 넘게 그대로 옮겼는지 본다. 보호자가 직접 쓴 말은 제외한다."""
    ours = _runs(instructions) - _runs(sent)
    return bool(ours & _runs(output))


def _runs(text: str) -> set[tuple[str, ...]]:
    words = re.findall(r"[^\s\"'{}\[\],:]+", text.lower())
    return {tuple(words[i : i + _LEAK_WORDS]) for i in range(len(words) - _LEAK_WORDS + 1)}
