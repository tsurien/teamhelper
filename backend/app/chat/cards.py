"""결과 카드 만들기 (API 설계서 6.8)."""

import uuid
from datetime import date, datetime
from decimal import Decimal

from app.activities.models import Activity
from app.ai.schemas import KnowledgeCategory, KnowledgeHit
from app.chat.pet_names import NameStatus
from app.chat.schemas import Card, CardAction, CardDetail, CardKind
from app.core.clock import KST
from app.core.schemas import Ref, SearchConditions
from app.health.models import HealthNote, WeightMeasurement
from app.health.service import SavedWeight
from app.knowledge import topics
from app.schedules.models import Schedule, ScheduleOccurrence

_ACTIVITY_NAMES = {"walk": "산책", "vet": "병원 방문", "grooming": "미용", "other": "활동"}
_TIME_NAMES = {"morning": "아침", "afternoon": "오후", "evening": "저녁"}
_NOTE_NAMES = {"symptom": "증상", "medication": "투약", "other": "기타"}


def _card(
    kind: CardKind,
    title: str,
    *,
    body: str | None = None,
    target: Ref | None = None,
    details: list[CardDetail] | None = None,
    actions: list[CardAction] | None = None,
) -> Card:
    return Card(
        kind=kind,
        title=title,
        body=body,
        target=target,
        target_deleted=False,
        details=details or [],
        post_ids=[],
        photo_upload_id=None,
        actions=actions or [],
    )


def _day(label: str, value: date, is_default: bool) -> CardDetail:
    badge = "posting_default" if is_default else None
    return CardDetail(label=label, value=value.isoformat(), badge=badge)


def _text(label: str, value: str) -> CardDetail:
    return CardDetail(label=label, value=value, badge=None)


def as_line(card: Card) -> str:
    """카드에 적힌 것을 한 줄로. 받아주는 말을 쓰는 AI에게 실제로 저장한 것만 알려 준다."""
    return ", ".join([card.title, *(f"{item.label} {item.value}" for item in card.details)])


def _activity_ref(activity: Activity) -> Ref:
    return Ref(type="activity", id=activity.id, date=activity.occurred_on)


def format_kg(weight: Decimal) -> str:
    return f"{weight.normalize():f}kg"


def saved_activity(activity: Activity, *, updated: bool = False) -> Card:
    name = _ACTIVITY_NAMES[activity.activity_type]
    details = [_day("활동일", activity.occurred_on, activity.date_source == "posting_default")]
    if activity.time_of_day:
        details.append(_text("시간대", _TIME_NAMES[activity.time_of_day]))
    if activity.occurred_time:
        details.append(_text("시각", activity.occurred_time.strftime("%H:%M")))
    if updated and activity.description:
        details.append(_text("내용", activity.description))
    if updated:
        title = f"{name} 기록에 내용을 더했어요"
    elif activity.activity_type == "other":
        title = "피드에 저장했어요"
    else:
        title = f"{name} 기록을 저장했어요"
    return _card("saved", title, target=_activity_ref(activity), details=details)


def photo_linked(activity: Activity) -> Card:
    name = _ACTIVITY_NAMES[activity.activity_type]
    return _card(
        "saved",
        f"아까 남긴 {name} 기록에 사진을 더했어요",
        target=_activity_ref(activity),
        details=[_day("활동일", activity.occurred_on, False)],
    )


def already_saved(activity: Activity) -> Card:
    name = {"walk": "산책", "vet": "병원", "grooming": "미용"}[activity.activity_type]
    verb = "산책했어" if activity.activity_type == "walk" else f"{name} 다녀왔어"
    return _card(
        "notice",
        f"네, 아까 들려주신 {name}이죠! 잘 남겨 뒀어요",
        body=f"한 번 더 다녀오셨다면 “또 {verb}”라고 알려 주세요.",
    )


def saved_post(post_id: uuid.UUID, day: date, date_source: str) -> Card:
    return _card(
        "saved",
        "사진을 피드에 저장했어요",
        target=Ref(type="feed_post", id=post_id, date=day),
        details=[_day("활동일", day, date_source == "posting_default")],
    )


def photo_review(upload_id: uuid.UUID) -> Card:
    card = _card("photo_review", "사진을 확인하고 있어요")
    card.photo_upload_id = upload_id
    return card


def saved_note(note: HealthNote, is_default_day: bool, *, updated: bool = False) -> Card:
    return _card(
        "saved",
        "건강 메모에 내용을 더했어요" if updated else "건강 메모를 저장했어요",
        target=Ref(type="health_note", id=note.id, date=note.noted_on),
        details=[
            _day("기록일", note.noted_on, is_default_day),
            _text("유형", _NOTE_NAMES[note.note_type]),
            _text("내용", note.content),
        ],
    )


def saved_weight(saved: SavedWeight, is_default_day: bool) -> Card:
    row, before = saved.row, saved.replaced_kg
    return _card(
        "saved",
        "몸무게를 저장했어요" if before is None else "몸무게를 바꿨어요",
        body=None if before is None else f"같은 날 저장한 {format_kg(before)}을 바꿨어요.",
        target=Ref(type="weight", id=row.id, date=row.measured_on),
        details=[
            _text("몸무게", format_kg(row.weight_kg)),
            _day("측정일", row.measured_on, is_default_day),
        ],
    )


def updated_weight(row: WeightMeasurement) -> Card:
    return _card(
        "saved",
        "몸무게를 고쳤어요",
        target=Ref(type="weight", id=row.id, date=row.measured_on),
        details=[
            _text("몸무게", format_kg(row.weight_kg)),
            _text("측정일", row.measured_on.isoformat()),
        ],
    )


def ask_remove(names: str, has_activity: bool, actions: list[CardAction]) -> Card:
    return _card(
        "question",
        f"{names} 기록을 지울까요?",
        body="함께 올린 사진은 피드에 그대로 남아요." if has_activity else None,
        actions=actions,
    )


def ask_which(actions: list[CardAction]) -> Card:
    return _card("question", "어느 기록을 말씀하시는 거예요?", actions=actions)


def saved_schedule(
    schedule: Schedule, recurrence_text: str | None, remind_at: datetime | None, by_mail: bool
) -> Card:
    """다시 묻지 않도록 저장한 날짜, 시각, 반복, 알림을 함께 보여준다."""
    details = [_text("날짜", schedule.starts_on.isoformat())]
    if schedule.start_time:
        details.append(_text("시각", schedule.start_time.strftime("%H:%M")))
    if recurrence_text:
        details.append(_text("반복", recurrence_text))
    if schedule.ends_on:
        details.append(_text("종료일", schedule.ends_on.isoformat()))
    if schedule.schedule_type == "walk":
        reminder = "보내지 않음 (산책 일정)"
    elif remind_at is None:
        reminder = "보내지 않음 (오전 6시가 지났어요)"
    else:
        day = remind_at.astimezone(KST).date()
        when = "당일" if day == schedule.starts_on else f"{day.isoformat()}부터"
        reminder = f"{when} 오전 6시 ({'앱과 이메일' if by_mail else '앱'})"
    details.append(_text("알림", reminder))
    return _card(
        "saved",
        f"{schedule.title} 일정을 저장했어요",
        target=Ref(type="schedule", id=schedule.id, date=schedule.starts_on),
        details=details,
    )


def updated_schedule(schedule: Schedule, row: ScheduleOccurrence) -> Card:
    details = [_text("날짜", row.occurs_on.isoformat())]
    if row.start_time:
        details.append(_text("시각", row.start_time.strftime("%H:%M")))
    return _card(
        "saved",
        f"{schedule.title} 일정에 더해 뒀어요",
        target=Ref(type="schedule", id=schedule.id, date=row.occurs_on),
        details=details,
    )


def ask_photo(question: str, actions: list[CardAction]) -> Card:
    return _card("question", question, actions=actions)


def ask_weight_unit(value: Decimal, actions: list[CardAction]) -> Card:
    return _card("question", f"{value.normalize():f}의 단위가 kg인가요, g인가요?", actions=actions)


def ask_schedule_date(question: str, actions: list[CardAction]) -> Card:
    return _card("question", question, actions=actions)


def josa(word: str, final: str, no_final: str) -> str:
    """마지막 글자에 받침이 있으면 final, 없으면 no_final을 붙인다."""
    last = word[-1:]
    has_final = "가" <= last <= "힣" and (ord(last) - ord("가")) % 28 != 0
    return word + (final if has_final else no_final)


def not_saved_for(pet_name: str, other: str, status: NameStatus) -> Card:
    """등록하지 않은 동물의 이야기라 저장하지 않았다고 알려 준다. 묻지는 않는다."""
    if status == "asked":
        hint = f"{josa(other, '은', '는')} {josa(pet_name, '이야', '야')}"
        body = f"{pet_name} 이야기라면 “{hint}”라고 알려 주세요."
    else:
        body = f"{pet_name}도 함께했으면 {pet_name} 이름을 넣어서 다시 알려 주세요."
    return notice(f"{other} 이야기는 저장하지 않았어요", body)


def name_learned(pet_name: str, other: str, is_mine: bool) -> Card:
    if is_mine:
        return notice(f"이제 {josa(other, '이라고', '라고')} 해도 {pet_name}의 기록으로 남길게요")
    return notice(
        f"알겠어요. 앞으로 {other} 이야기는 묻지 않고 저장하지 않을게요",
        f"지금은 등록한 {pet_name}의 기록만 남길 수 있어요.",
    )


def ask_other_pet(pet_name: str, other: str, actions: list[CardAction]) -> Card:
    return _card(
        "question",
        f"말씀하신 {josa(other, '이', '가')} {pet_name}인가요?",
        body=f"등록된 아이는 {josa(pet_name, '이에요', '예요')}. "
        f"맞으면 {pet_name}의 기록으로 저장할게요.",
        actions=actions,
    )


def check_in(question: str, body: str, actions: list[CardAction]) -> Card:
    return _card("question", question, body=body, actions=actions)


def schedule_done(title: str) -> Card:
    return notice("잘하셨어요! 일정을 완료로 표시했어요", f"‘{title}’ 일정이에요.")


def follow_up(target: Ref, question: str) -> Card:
    return _card("follow_up", question, target=target)


def search_results(conditions: SearchConditions, post_ids: list[uuid.UUID], more: bool) -> Card:
    if post_ids:
        title = f"기록을 {len(post_ids)}개{' 넘게' if more else ''} 찾았어요"
    else:
        title = "조건에 맞는 기록을 찾지 못했어요"
    details = []
    if conditions.date_from or conditions.date_to:
        first, last = conditions.date_from, conditions.date_to
        value = f"{first or ''} ~ {last or ''}" if first != last else f"{first}"
        details.append(_text("기간", value.strip()))
    if conditions.activity_types:
        names = ", ".join(_ACTIVITY_NAMES[kind] for kind in conditions.activity_types)
        details.append(_text("활동", names))
    if conditions.tags:
        details.append(_text("태그", ", ".join(conditions.tags)))
    if conditions.keywords:
        details.append(_text("낱말", ", ".join(conditions.keywords)))
    card = _card("search_results", title, details=details)
    card.post_ids = post_ids
    return card


def ask_a_vet() -> Card:
    return _card(
        "notice",
        "진단이나 약의 양은 제가 정해 드릴 수 없어요",
        body="처방받은 동물병원에 문의해 주세요.",
    )


def masked(kinds: list[str]) -> Card:
    return notice(
        f"{', '.join(kinds)}로 보이는 내용은 AI에게 보내지 않았어요",
        "채팅에는 개인정보를 적지 않는 게 안전해요.",
    )


def notice(title: str, body: str | None = None) -> Card:
    return _card("notice", title, body=body)


def album_link() -> Card:
    """화면은 open_album 버튼으로 앨범 만들기를 연다. 이 버튼은 서버로 보내지 않는다."""
    return _card(
        "notice",
        "앨범은 앨범 만들기 화면에서 기간과 사진을 골라 만들어요",
        actions=[CardAction(id="open_album", label="앨범 만들러 가기")],
    )


# --- 음식·질병 안내 (FR-073~075). 진단·처방·용량은 말하지 않는다. ---


def _evidence(hit: KnowledgeHit) -> list[CardDetail]:
    return [_text("출처", hit.source_org), _text("기준일", hit.source_updated_on.isoformat())]


def answer(subject: str, excerpt: str, top: KnowledgeHit) -> Card:
    return _card("answer", f"{subject} 관련 자료를 찾았어요", body=excerpt, details=_evidence(top))


def topic_answer(category: KnowledgeCategory, subject: str, hit: KnowledgeHit) -> Card:
    """물어본 칸만 보여 주고 나머지 칸은 버튼으로 잇는다. ask: 버튼은 화면이 그 말을 보낸다."""
    sections = topics.SECTIONS[category]
    return _card(
        "answer",
        sections[hit.section].title.format(s=subject),
        body=hit.content,
        details=_evidence(hit),
        actions=[
            CardAction(id=f"ask:{section.ask.format(s=subject)}", label=section.label)
            for index, section in enumerate(sections[: hit.section_count])
            if index != hit.section
        ],
    )


def no_evidence(subject: str) -> Card:
    return _card(
        "answer",
        f"{subject}에 대한 확인된 자료가 없어요",
        body="검수한 자료에서 찾지 못했어요. 걱정되면 동물병원에 물어봐 주세요.",
    )


def food_warning(subject: str, top: KnowledgeHit | None) -> Card:
    body = "먹은 양과 시간을 함께 알려 주세요. 증상이 없어도 연락해 주세요."
    details = [_text("먹은 것", subject)]
    if top:
        details += _evidence(top)
    return _card("warning", "바로 동물병원에 연락해 주세요", body=body, details=details)
