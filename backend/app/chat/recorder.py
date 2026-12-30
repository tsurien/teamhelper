"""보호자의 글 하나를 기록으로 바꾼다.

명확한 내용은 저장하고, 단위가 없는 몸무게처럼 모호한 값만 되묻는다. 질문은 한 번에 하나만 한다.
여기서는 commit하지 않는다. 메시지와 기록은 run_once가 한 트랜잭션으로 저장한다.
"""

import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.activities import service as activities
from app.activities.models import Activity
from app.ai.interfaces import AiServices
from app.ai.schemas import (
    ExtractedActivity,
    ExtractedHealthNote,
    ExtractedSchedule,
    ExtractedWeight,
    KnowledgeQuestion,
    RecordContext,
    RecordExtraction,
    Topic,
)
from app.auth.models import NotificationSettings, User
from app.chat import cards, dialogue, recall, removal, tone
from app.chat.dialogue import Asked, Live
from app.chat.follow_up import ask_follow_up, open_question
from app.chat.guidance import from_button, guide
from app.chat.models import Conversation, Message, PhotoSearchState
from app.chat.period import last_day
from app.chat.pet_names import (
    NameStatus,
    find_missed_name,
    is_same_name,
    load_names,
    name_key,
    told_name,
)
from app.chat.schemas import Card, CardAction, Source
from app.core.clock import KST
from app.core.schemas import CursorQuery, SearchConditions
from app.feed import service as feed
from app.feed import uploads
from app.feed.models import FeedPost, UploadBatch
from app.feed.search import search_posts
from app.health import service as health
from app.health.models import HealthNote, WeightMeasurement
from app.pets.models import Pet
from app.schedules import service as schedules
from app.schedules.models import Schedule, ScheduleOccurrence
from app.schedules.recurrence import format_rule, parse_rule

# 앨범은 대화에서 만들지 않고 앨범 만들기 화면을 열어 준다 (FR-058).
_ALBUM_REQUEST = re.compile(r"앨범.{0,12}(만들어\s*(줘|주|볼|달)|만들래|만들고\s*싶|만들자)")
_UNIT_ANSWER = re.compile(
    r"\s*(?P<unit>kg|킬로그램|킬로|키로|g|그램)\s*(?:이야|이에요|예요|야|요|입니다)?\s*[.!]?\s*",
    re.IGNORECASE,
)
_GRAM = {"g", "그램"}
_YES = re.compile(
    r"(?:(?:응|네|넵|예|그래|맞아요?|맞습니다|남겨\s*줘|저장해\s*줘|ㅇㅇ|ㅇ)[\s,.!]*)+"
)
_NO = re.compile(r"(?:(?:아니|아니야|아니요|아뇨|취소|취소해\s*줘|저장하지\s*마|ㄴㄴ)[\s,.!]*)+")
# "병원 다녀오셨나요?"에 그렇다고만 답한 말. 다른 내용이 섞이면 AI가 읽는다.
_WENT = re.compile(
    r"(?:(?:응|네|넵|예|어|ㅇㅇ)[\s,.!]*)?(?:잘\s*)?(?:병원|미용)?(?:에|은|도)?\s*"
    r"(?:잘\s*)?(?:다녀\s*왔|갔다\s*왔|갔|했|마쳤|챙겼)(?:어|어요|습니다|음|지)?[\s.!]*"
)
_NOT_YET = re.compile(
    r"(?:(?:아니|아니요|아뇨)[\s,.!]*)?아직(?:이야|이에요|요|안\s*갔어요?)?[\s.!]*"
)
_REMOVE_IT = re.compile(
    r"(?:(?:응|네|넵|예|어|ㅇㅇ)[\s,.!]*)?(?:지워|삭제해?|취소해?)(?:\s*(?:줘|주세요|요))?[\s.!]*"
)
_SEARCH_LIMIT = 20
_PARKED = {"schedule", "weight", "remove"}  # 다른 이야기를 해도 잠시 답을 기다리는 질문
_PARK_TURNS = 3
# 답을 듣고 나중에 저장하는 기록의 순번. 같은 글에서 이미 저장했거나 사진과 저장할 순번과 겹치지 않는다.
_LATE_INDEX = 100
# 여러 개 가운데 하나를 고르는 말. 버튼 이름에 같은 말이 있는 것 하나를 고른다.
_PICKS = re.compile(r"아침|오후|저녁|오늘|어제|산책|병원|미용|몸무게|접종")
_DENIES = re.compile(r"안\s*했|착각|취소|잘못\s*말|없던\s*일|지워|삭제")
_TAKES_BACK = re.compile(r"착각|취소(?:됐|했|해)|잘못\s*말|없던\s*일|지워\s*줘")
_WEIGHT = re.compile(r"(\d{1,3}(?:\.\d{1,2})?)\s*(?:kg|키로|킬로)", re.IGNORECASE)
_POINTED_WEIGHT = re.compile(r"^(?:거기서?|그때|그날|가서|재\s*보니|쟀)|몸무게|체중")
_NOT_BOOKED = re.compile(
    r"려다가?[^.!?\n]{0,20}(?:안\s*했|못\s*했|안\s*잡|못\s*잡|말았|관뒀|그만)(?![^.!?\n]*(?:대신|다시|새로))"
)
_KEPT = ("알겠어요. 그대로 둘게요", None)
_DROPPED = ("알겠어요. 남기지 않을게요", None)
_CANNOT = ("그 내용으로는 고치지 못했어요", "기록에서 직접 수정할 수 있어요.")
_FINE = ("괜찮아요! 생각나면 편하게 알려 주세요", None)
_PHOTO_ONLY = ("그렇군요! 사진은 피드에 잘 담아 뒀어요", None)
_LATER = ("알겠어요. 마치시면 편하게 알려 주세요.", None)


@dataclass
class Recorded:
    cards: list[Card] = field(default_factory=list)
    intents: list[str] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    pet_names: dict[str, NameStatus] = field(default_factory=dict)
    is_talk: bool = False  # 기록할 것이 없는 이야기
    opening: str | None = None  # 저장한 기록과 상관없이 먼저 할 말
    saved: list[str] = field(default_factory=list)  # 저장한 기록의 종류. 받아주는 말을 고른다.


class Recorder:
    def __init__(
        self,
        session: Session,
        *,
        user: User,
        pet: Pet,
        conversation: Conversation,
        message: Message,
        now: datetime,
        batch: UploadBatch | None = None,
    ) -> None:
        self._session = session
        self._user = user
        self._pet = pet
        self._conversation = conversation
        self._message = message
        self._now = now
        self._batch = batch
        self._today = now.astimezone(KST).date()
        self._result = Recorded()
        self._names = load_names(session, conversation)
        self._is_late = False
        self._skipped: dict[str, NameStatus] = {}
        self._token = message.id.hex[-12:]
        self._topics: list[Live] = []
        self._scheduled: list[Schedule] = []
        self._pending_done = False
        self._changed: list[Live] = []  # 이번 말로 채우거나 고친 기록

    def record(self, ai: AiServices) -> Recorded:
        pending = self._conversation.pending_payload
        recorded = self._record(ai, pending)
        self._park(pending)
        return recorded

    def _park(self, pending: dict[str, Any] | None) -> None:
        """ "언제인가요?"에 답하지 않고 다른 이야기를 했으면, 잠시 더 기다린다. 다시 묻지는 않는다."""
        if not pending or pending["type"] not in _PARKED or self._pending_done:
            return
        parked = pending.get("parked", 0) + 1
        asked_at = self._session.get(Message, uuid.UUID(pending["source_message_id"]))
        is_live = asked_at is not None and self._now - asked_at.created_at < dialogue.LIVE
        if self._conversation.state == "idle" and parked <= _PARK_TURNS and is_live:
            self._conversation.state = "awaiting_clarification"
            self._conversation.pending_payload = {**pending, "parked": parked}

    def _record(self, ai: AiServices, pending: dict[str, Any] | None) -> Recorded:
        follow_up = open_question(self._conversation, self._now)
        # 질문은 한 번만 한다. 물은 칸은 기억하고, 답을 기다리는 질문만 비운다.
        self._conversation.state = "idle"
        self._conversation.pending_payload = None
        asked = Asked.read(self._conversation)
        asked.question = None
        asked.write(self._conversation)
        self._pending_done = False

        if (
            pending
            and pending["type"] == "weight"
            and not self._batch
            and (answer := _UNIT_ANSWER.fullmatch(self._message.content))
        ):
            self._pending_done = True
            self._save_pending_weight(pending, answer["unit"].lower())
            return self._result

        visit = pending if pending and pending["type"] == "check_in" else None
        if visit and not self._batch:
            answer = self._message.content.strip()
            if _YES.fullmatch(answer) or _WENT.fullmatch(answer):
                self._finish_schedule(visit["fields"])
                return self._result
            if _NO.fullmatch(answer) or _NOT_YET.fullmatch(answer):
                self._notice(*_LATER)
                return self._result

        photo = pending if pending and pending["type"] == "photo" and not self._batch else None
        if photo:
            answer = self._message.content.strip()
            if _YES.fullmatch(answer) or _WENT.fullmatch(answer):
                self._confirm_photo(photo["fields"])
                return self._result
            if _NO.fullmatch(answer):
                self._notice(*_PHOTO_ONLY)
                return self._result

        removing = pending if pending and pending["type"] == "remove" else None
        if removing and not self._batch:
            answer = self._message.content.strip()
            # 다른 이야기를 한 뒤의 "응"은 무엇에 대한 답인지 알 수 없어, 지우라고 말할 때만 지운다.
            is_yes = _YES.fullmatch(answer) and not removing.get("parked")
            if is_yes or _REMOVE_IT.fullmatch(answer):
                self._remove(removing["fields"])
                return self._result
            if _NO.fullmatch(answer):
                self._pending_done = True
                self._notice(*_KEPT)
                return self._result

        which = pending if pending and pending["type"] == "which" else None
        if (
            which
            and not self._batch
            and (number := self._picked(which["fields"], self._message.content)) is not None
        ):
            self._apply_choice(which["fields"], number)
            return self._result

        asked_name = pending if pending and pending["type"] == "other_pet" else None
        if not self._batch:
            answer = self._message.content.strip()
            told = told_name(answer, self._pet.name)
            if told and name_key(told[0]) not in self._names:  # "얘는 트러플이야"는 이름이 아니다.
                told = None
            if asked_name and _YES.fullmatch(answer):
                told = asked_name["fields"]["name"], "mine"
            elif asked_name and _NO.fullmatch(answer):
                told = asked_name["fields"]["name"], "other"
            if told:
                self._answer_who(*told, asked_name, ai)
                return self._result

        if not self._batch and (
            card := tone.before_ai(self._message.content.strip(), self._pet.name)
        ):
            self._result.cards.append(card)
            return self._result

        if not self._batch and _ALBUM_REQUEST.search(self._message.content):
            self._result.cards.append(cards.album_link())
            return self._result

        if not self._batch and (
            question := from_button(self._session, self._pet, self._message.content)
        ):
            self._save(RecordExtraction(question=question), ai, can_ask=False)
            return self._result

        if self._batch:
            self._result.cards.append(cards.photo_review(self._batch.id))
            self._result.saved.append("photo")
            if not self._message.content:  # 사진만 보냈다.
                uploads.hold_activities(self._session, self._batch, [])
                return self._result

        target = self._follow_up_target(follow_up)
        if target and not self._batch and recall.is_complaint(self._message.content):
            self._apologize(target)
            return self._result
        asked_date = pending if pending and pending["type"] == "schedule" else None
        question_text = follow_up["question"] if follow_up and target else None
        if (asked_date and not asked_date.get("parked")) or visit or photo or which:
            question_text = pending["question"]
        if removing and not removing.get("parked"):
            question_text = removing["question"]
        self._topics = dialogue.find_topics(
            self._session, self._conversation, self._pet, self._message, self._now
        )
        last_search = self._session.get(PhotoSearchState, self._conversation.id)
        extraction = ai.record_extractor.extract(
            self._message.content,
            RecordContext(
                today=self._today,
                pet_name=self._pet.name,
                species=self._pet.species,
                open_question=question_text,
                turns=dialogue.recent_turns(self._session, self._conversation, self._message),
                topics=self._as_topics(asked_date),
                last_search=SearchConditions.model_validate(last_search.conditions)
                if last_search
                else None,
            ),
        )
        if removing and extraction.confirms and not removing.get("parked"):
            self._remove(removing["fields"])
        if asked_date and len(self._topics) + 1 in extraction.removes:
            self._pending_done = True
            self._notice(*_DROPPED)
        if self._ask_which(extraction):
            return self._result
        taken_back = self._topics_of(extraction.removes) or self._missed_removal(extraction)
        if (
            asked_date
            and not self._pending_done
            and (day := self._answered_date(asked_date, extraction))
        ):
            self._pending_done = True
            self._save_pending_schedule(
                asked_date, day, self._answered_time(asked_date, extraction)
            )
            kinds = {fields["schedule_type"] for fields in asked_date["fields"]}
            extraction.schedules = [
                item for item in extraction.schedules if item.schedule_type not in kinds
            ]
        if photo:
            self._answer_photo(photo["fields"], extraction)
        declined = self._update_topics(extraction)
        if (
            target
            and extraction.answers_open_question
            and not (self._changed or declined or taken_back)
            and not _DENIES.search(self._message.content)
        ):
            self._answer_follow_up(target, follow_up["field"], extraction)
        self._catch_weight(extraction)
        self._add_missed_name(extraction)
        self._process(extraction, ai)
        if visit:
            self._link_visit(visit["fields"])
        if taken_back:
            self._ask_remove(taken_back)
        self._ask_about_changed()
        if not self._result.cards:
            if declined:
                self._notice(*_FINE)
            else:
                self._result.is_talk = True
                self._result.cards.append(tone.small_talk(self._message.content, self._pet.name))
        return self._result

    # --- 취소와 고르기 ---

    def _topics_of(self, numbers: list[int]) -> list[Live]:
        """없는 번호와, 콕 집어 말하지 않은 지난 기록은 뺀다."""
        text = self._message.content
        found = [
            self._topics[number - 1]
            for number in dict.fromkeys(numbers)
            if 1 <= number <= len(self._topics)
        ]
        return [live for live in found if dialogue.is_pointed_at(live, text)]

    def _missed_removal(self, extraction: RecordExtraction) -> list[Live]:
        """취소했다는 말을 AI가 놓쳐도 지운 척하지 않는다. 방금 이야기한 기록을 지울지 묻는다."""
        text = self._message.content
        has_more = extraction.activities or extraction.schedules or extraction.updates
        if has_more or extraction.removes or not _TAKES_BACK.search(text):
            return []
        live = [live for live in self._topics if not live.is_earlier]
        if "취소" in text:  # 취소하는 것은 일정이다. "친구 약속 취소됐어"로 산책을 지우지 않는다.
            live = [item for item in live if item.schedule]
        return live[:1]

    def _ask_remove(self, lives: list[Live]) -> None:
        """지우기 전에 한 번 확인한다. 다른 질문이 이미 있으면 그 질문 대신 묻는다."""
        self._result.intents.append("follow_up_answer")
        if self._conversation.state != "idle":
            return
        self._result.cards = [
            card for card in self._result.cards if card.kind not in ("question", "follow_up")
        ]
        names = ", ".join(self._name_of(live) for live in lives)
        has_photo = any(isinstance(live.record, Activity) for live in lives)
        card = cards.ask_remove(
            names, has_photo, self._actions(("yes", "네, 지워 주세요"), cancel="아니요, 둘게요")
        )
        self._wait_for_answer("remove", {"keys": [live.key for live in lives]}, "answer", card)

    def _remove(self, fields: dict[str, Any]) -> None:
        self._pending_done = True
        removed = [removal.remove(self._session, self._pet, key) for key in fields["keys"]]
        self._result.intents.append("follow_up_answer")
        self._notice("지웠어요" if any(removed) else "이미 지워진 기록이에요")

    def _name_of(self, live: Live) -> str:
        """ "오늘 아침 산책(40분)"처럼 다른 것과 구분되는 이름"""
        slots = live.filled()
        day = dialogue.parse_date(slots.get("date", ""))
        near = {-1: "어제", 0: "오늘", 1: "내일"}.get((day - self._today).days) if day else None
        when = near or (f"{day.month}월 {day.day}일" if day else "")
        more = [slots.get("duration"), slots.get("place"), slots.get("time")]
        if "weight" in slots:
            more = [f"{slots['weight']}kg"]
        known = " ".join(item for item in more if item and item != "말함")
        return f"{when} {live.title}{f'({known})' if known else ''}".strip()

    def _ask_which(self, extraction: RecordExtraction) -> bool:
        """어느 기록을 말하는지 모르면 하나를 짐작하지 않고 고르게 한다."""
        lives = self._topics_of(extraction.choices)
        changes = [item for item in extraction.updates if item.topic in extraction.choices]
        is_removal = bool(set(extraction.removes) & set(extraction.choices))
        if len(lives) < 2 or not (is_removal or (changes and changes[0].value)):
            return False
        lives = lives[:3]
        change = None if is_removal else changes[0]
        if change and not dialogue.is_grounded(change.slot, change.value, self._message.content):
            return False
        labels = [self._name_of(live) for live in lives]
        if len(set(labels)) == 1:  # 이름이 같으면 골라도 구분되지 않는다. 앞의 것부터 채운다.
            return False
        card = cards.ask_which(
            self._actions(*((str(n), label) for n, label in enumerate(labels, start=1)))
        )
        fields = {
            "keys": [live.key for live in lives],
            "labels": labels,
            "slot": change.slot if change else None,
            "value": change.value if change else None,
        }
        self._wait_for_answer("which", fields, "answer", card)
        return True

    @staticmethod
    def _picked(fields: dict[str, Any], text: str) -> int | None:
        words = set(_PICKS.findall(text))
        fits = [
            n
            for n, label in enumerate(fields["labels"])
            if words and all(w in label for w in words)
        ]
        return fits[0] if len(fits) == 1 and len(text) <= 20 else None

    def _apply_choice(self, fields: dict[str, Any], number: int) -> None:
        key = fields["keys"][number]
        self._topics = dialogue.find_topics(
            self._session, self._conversation, self._pet, self._message, self._now
        )
        live = next((live for live in self._topics if live.key == key), None)
        if live is None:
            self._notice("이미 지워진 기록이에요")
        elif fields["slot"] is None:
            self._ask_remove([live])
        elif dialogue.fill(self._session, live, fields["slot"], fields["value"], self._now):
            self._changed.append(live)
            self._result.saved.append("updated")
            self._result.cards.append(self._updated_card(live))
            self._ask_about_changed()
        else:
            self._notice(*_CANNOT)

    # --- 대화 상태 ---

    def _as_topics(self, asked_date: dict[str, Any] | None) -> list[Topic]:
        topics = [live.as_topic(number) for number, live in enumerate(self._topics, start=1)]
        if asked_date:  # 아직 저장하지 못한, 날짜를 기다리는 일정
            topics.append(
                Topic(
                    number=len(topics) + 1,
                    kind="undated_schedule",
                    title=asked_date["fields"][0]["title"],
                    missing=["date"],
                )
            )
        return topics

    def _answered_date(self, asked: dict[str, Any], extraction: RecordExtraction) -> date | None:
        number = len(self._topics) + 1
        for update in extraction.updates:
            if update.topic == number and update.slot == "date" and update.value:
                return dialogue.parse_date(update.value)
        return extraction.answer_date

    def _answered_time(self, asked: dict[str, Any], extraction: RecordExtraction) -> str | None:
        """ "내일 오후 5시야"처럼 날짜와 함께 답한 시각"""
        number = len(self._topics) + 1
        for update in extraction.updates:
            if update.topic == number and update.slot == "time" and update.value:
                return update.value
        kind = asked["fields"][0]["schedule_type"]
        is_daytime = kind in ("vet", "grooming", "vaccination")
        at = recall.clock_in(self._message.content, is_daytime=is_daytime)
        return at.strftime("%H:%M") if at else None

    def _update_topics(self, extraction: RecordExtraction) -> bool:
        """앞에서 말한 기록의 칸을 채우거나 고친다. 모른다고만 했으면 True."""
        text, declined, touched = self._message.content, False, []
        for update in extraction.updates:
            if not 1 <= update.topic <= len(self._topics):
                continue
            live = self._topics[update.topic - 1]
            if update.value is None:
                declined = True
                continue
            if update.slot == "weight" and live.kind != "weight":
                self._weigh_at(live, update.value, extraction)
                continue
            if (
                not dialogue.is_pointed_at(live, text)
                or not dialogue.is_grounded(update.slot, update.value, text)
                or live.filled().get(update.slot) == update.value
            ):
                continue
            if dialogue.fill(self._session, live, update.slot, update.value, self._now):
                touched.append(live)
        for live in touched:
            if live not in self._changed:
                self._changed.append(live)
        if not self._changed:
            return declined
        # 같은 이야기가 새 기록으로 한 번 더 저장되지 않게 한다.
        if not recall.says_again(text):
            kinds = {live.kind for live in self._changed}
            planned = {live.schedule.schedule_type for live in self._changed if live.schedule}
            extraction.activities = [
                item
                for item in extraction.activities
                if item.activity_type not in kinds | {"other"}
            ]
            extraction.schedules = [
                item for item in extraction.schedules if item.schedule_type not in planned
            ]
            if "weight" in kinds:
                extraction.weight = None
            if "medication" in kinds:
                extraction.health_notes = [
                    note for note in extraction.health_notes if note.note_type != "medication"
                ]
            if "symptom" in kinds and extraction.answers_open_question:
                extraction.health_notes = []
        asked = Asked.read(self._conversation)
        for live in self._changed:
            asked.touched[live.key] = self._now.isoformat()
            self._result.saved.append("updated")
            self._result.cards.append(self._updated_card(live))
        asked.write(self._conversation)
        self._result.intents.append("follow_up_answer")
        return declined

    def _weigh_at(self, live: Live, value: str, extraction: RecordExtraction) -> None:
        """ "거기서 4.5kg 나왔대"처럼 다른 기록에 붙여 말한 몸무게는 그날의 몸무게로 저장한다."""
        text = self._message.content
        number = value.lower().removesuffix("kg").strip()
        if extraction.weight or live.schedule or not dialogue.is_grounded("weight", number, text):
            return
        if not re.fullmatch(r"\d{1,6}(?:\.\d{1,2})?", number):
            return
        unit = re.search(rf"{re.escape(number)}\s*(kg|키로|킬로|g|그램)", text, re.IGNORECASE)
        extraction.weight = ExtractedWeight(
            value=Decimal(number),
            unit=None if not unit else "g" if unit[1].lower() in _GRAM else "kg",
            measured_on=dialogue.parse_date(live.filled()["date"]),
        )

    def _catch_weight(self, extraction: RecordExtraction) -> None:
        """앞의 기록을 가리키며 말한 몸무게를 AI가 놓치면, 말로만 받고 버리지 않게 규칙으로 찾는다."""
        text = self._message.content
        if (
            extraction.weight
            or extraction.others_pets
            or extraction.question
            or extraction.search
            or not _POINTED_WEIGHT.search(text)
            or any(live.kind == "weight" for live in self._changed)
        ):
            return
        found = _WEIGHT.findall(text)
        visit = next(
            (
                live
                for live in self._topics
                if live.kind in ("vet", "grooming") and not live.is_earlier
            ),
            None,
        )
        if visit and len(found) == 1:
            self._weigh_at(visit, found[0], extraction)

    def _updated_card(self, live: Live) -> Card:
        if live.schedule:
            return cards.updated_schedule(live.schedule, live.record)
        if isinstance(live.record, WeightMeasurement):
            return cards.updated_weight(live.record)
        if isinstance(live.record, HealthNote):
            return cards.saved_note(live.record, False, updated=True)
        return cards.saved_activity(live.record, updated=True)

    def _ask_about_changed(self) -> None:
        """방금 채운 기록에 빈칸이 더 있으면 이어서 하나만 묻는다."""
        if any(card.kind in ("question", "follow_up") for card in self._result.cards):
            return
        if tone.sounds_hurt(self._message.content):
            return
        question = ask_follow_up(
            self._conversation,
            [live.record for live in self._changed if isinstance(live.record, Activity)],
            [live.record for live in self._changed if isinstance(live.record, HealthNote)],
            [live.schedule for live in self._changed if live.schedule],
            now=self._now,
        )
        if question:
            self._result.cards.append(question)

    # --- 사진을 보고 물은 것 ---

    def _answer_photo(self, fields: dict[str, Any], extraction: RecordExtraction) -> None:
        kind = fields["kind"]
        told = [item for item in extraction.activities if item.activity_type == kind]
        if extraction.confirms or (told and extraction.confirms is None):
            self._confirm_photo(fields, told[0] if told else None)
            extraction.activities = [
                item for item in extraction.activities if item.activity_type not in (kind, "other")
            ]
        elif extraction.confirms is False:
            self._notice(*_PHOTO_ONLY)
            extraction.activities = [
                item for item in extraction.activities if item.activity_type != "other"
            ]

    def _confirm_photo(self, fields: dict[str, Any], item: ExtractedActivity | None = None) -> None:
        """그렇다고 답했을 때만 활동을 만들어 그 사진에 잇는다."""
        posts = self._session.scalars(
            select(FeedPost).where(
                FeedPost.id.in_([uuid.UUID(post_id) for post_id in fields["post_ids"]]),
                FeedPost.pet_id == self._pet.id,
                FeedPost.activity_id.is_(None),
            )
        ).all()
        if not posts:
            self._notice("사진이 이미 정리되어 있어요.")
            return
        earlier = fields.get("activity_id")
        activity = self._session.get(Activity, uuid.UUID(earlier)) if earlier else None
        is_new = activity is None or activity.pet_id != self._pet.id
        if is_new:
            kind = fields["kind"]
            base = item or ExtractedActivity(
                activity_type=kind, title={"walk": "산책", "vet": "병원 방문"}.get(kind, "미용")
            )
            day = base.occurred_on or date.fromisoformat(fields["day"])
            activity = activities.add_from_message(
                self._session,
                user=self._user,
                pet=self._pet,
                message=self._message,
                item=base.model_copy(update={"occurred_on": day}),
                item_index=0,
                posted_at=self._now,
            )
        for post in posts:
            feed.link_activity(self._session, post, activity, [])
        self._result.intents.append("activity")
        self._result.saved.append(activity.activity_type)
        self._result.cards.append(
            cards.saved_activity(activity) if is_new else cards.photo_linked(activity)
        )
        if question := ask_follow_up(self._conversation, [activity], now=self._now):
            self._result.cards.append(question)

    # --- 되묻기와 후속 질문의 답 ---

    def _save_pending_weight(self, pending: dict[str, Any], unit: str) -> None:
        fields = pending["fields"]
        self._save_weight(
            Decimal(fields["value"]),
            "g" if unit in _GRAM else "kg",
            date.fromisoformat(fields["measured_on"]),
            is_default_day=fields["is_default_day"],
        )

    def _save_pending_schedule(
        self, pending: dict[str, Any], day: date, at: str | None = None
    ) -> None:
        for fields in pending["fields"]:
            told = {"starts_on": day.isoformat()} | ({"start_time": at} if at else {})
            self._save_schedule(ExtractedSchedule.model_validate(fields | told))

    # --- 먼저 물은 일정의 답 ---

    def _asked_occurrence(
        self, fields: dict[str, Any]
    ) -> tuple[ScheduleOccurrence, Schedule] | None:
        """묻고 나서 지웠거나 캘린더에서 이미 처리한 일정이면 None."""
        found = self._session.execute(
            select(ScheduleOccurrence, Schedule)
            .join(Schedule, Schedule.id == ScheduleOccurrence.schedule_id)
            .where(
                ScheduleOccurrence.id == uuid.UUID(fields["occurrence_id"]),
                ScheduleOccurrence.status == "planned",
                Schedule.pet_id == self._pet.id,
            )
            .with_for_update(of=ScheduleOccurrence)
        ).first()
        return (found[0], found[1]) if found else None

    def _finish_schedule(self, fields: dict[str, Any]) -> None:
        """다녀왔다고 답했으므로 일정을 완료하고, 병원과 미용은 활동으로도 남긴다."""
        found = self._asked_occurrence(fields)
        if found is None:
            self._notice("이미 처리한 일정이에요.")
            return
        row, schedule = found
        row.status = "done"
        title = row.title_override or schedule.title
        if schedule.schedule_type not in ("vet", "grooming"):
            self._result.intents.append("schedule")
            self._result.cards.append(cards.schedule_done(title))
            return
        name = "병원" if schedule.schedule_type == "vet" else "미용"
        activity = activities.add_from_message(
            self._session,
            user=self._user,
            pet=self._pet,
            message=self._message,
            item=ExtractedActivity(
                activity_type=schedule.schedule_type, title=title, occurred_on=row.occurs_on
            ),
            item_index=0,
            posted_at=self._now,
        )
        feed.add_text_post(self._session, activity, f"{name} 다녀왔어요", [])
        row.activity_id = activity.id
        self._result.intents.append("activity")
        self._result.saved.append(activity.activity_type)
        self._result.cards.append(cards.saved_activity(activity))
        if question := ask_follow_up(self._conversation, [activity], now=self._now):
            self._result.cards.append(question)

    def _link_visit(self, fields: dict[str, Any]) -> None:
        """다른 내용과 함께 답했으면, 방금 저장한 활동을 그 일정에 연결한다."""
        found = self._asked_occurrence(fields)
        if found is None:
            return
        row, schedule = found
        activity = self._session.scalar(
            select(Activity).where(
                Activity.source_message_id == self._message.id,
                Activity.activity_type == schedule.schedule_type,
            )
        )
        if activity is None:
            return
        if activity.date_source == "posting_default":  # 날짜를 말하지 않았으면 그 일정의 날이다.
            activity.occurred_on = row.occurs_on
            activity.date_source = "user"
        if activity.occurred_on == row.occurs_on:
            row.status, row.activity_id = "done", activity.id

    # --- 다른 이름 ---

    def _learn(self, name: str, status: NameStatus) -> None:
        self._names[name_key(name)] = status
        self._result.pet_names[name_key(name)] = status

    def _add_missed_name(self, extraction: RecordExtraction) -> None:
        """AI가 다른 이름을 알려 주지 않았으면 글에서 한 번 더 찾는다."""
        records = [
            *extraction.activities,
            *extraction.health_notes,
            *extraction.schedules,
            *([extraction.weight] if extraction.weight else []),
        ]
        if extraction.others_pets or any(record.other_name for record in records):
            return
        name = find_missed_name(self._message.content, self._pet.name, self._names)
        for record in records if name else []:
            record.other_name = name

    def _split_by_pet(self, extraction: RecordExtraction) -> dict[str, RecordExtraction]:
        """등록된 아이의 기록만 extraction에 남기고, 누구인지 모르는 기록은 이름별로 나눠 준다."""
        pet_name = self._pet.name
        for name in extraction.others_pets:
            # 이미 답한 이름은 바꾸지 않는다. 친구 강아지와 이름이 같을 수도 있다.
            if not is_same_name(name, pet_name) and name_key(name) not in self._names:
                self._learn(name, "other")
        held: dict[str, RecordExtraction] = {}

        def is_own(name: str | None) -> bool:
            if not name or is_same_name(name, pet_name):
                return True
            status = self._names.get(name_key(name))
            if status is None:
                held.setdefault(name, RecordExtraction())
            elif status != "mine":
                self._skipped.setdefault(name, status)
            return status == "mine"

        for kind in ("activities", "health_notes", "schedules"):
            items = getattr(extraction, kind)
            own = [item for item in items if is_own(item.other_name)]
            for item in items:
                if item.other_name in held:
                    getattr(held[item.other_name], kind).append(item)
            setattr(extraction, kind, own)
        weight = extraction.weight
        if weight and not is_own(weight.other_name):
            if weight.other_name in held:
                held[weight.other_name].weight = weight
            extraction.weight = None
        return held

    def _process(self, extraction: RecordExtraction, ai: AiServices) -> None:
        """등록된 아이의 기록은 저장하고, 누구인지 모르는 이름은 한 번만 묻는다."""
        held = self._split_by_pet(extraction)
        self._save(extraction, ai, can_ask=not held)
        if held and self._conversation.state == "idle":
            self._ask_who(held)
        elif not self._result.cards:
            for name, status in self._skipped.items():
                self._result.cards.append(cards.not_saved_for(self._pet.name, name, status))
            if not self._skipped and extraction.others_pets:
                name = extraction.others_pets[0]
                self._result.cards.append(cards.not_saved_for(self._pet.name, name, "other"))

    def _ask_who(self, held: dict[str, RecordExtraction]) -> None:
        name = min(held, key=self._message.content.find)  # 글에 먼저 나온 이름부터 묻는다.
        self._learn(name, "asked")
        actions = self._actions(
            ("yes", f"네, {self._pet.name} 맞아요"), cancel="아니요, 다른 아이예요"
        )
        fields = {
            "name": name,
            "records": [records.model_dump(mode="json") for records in held.values()],
        }
        card = cards.ask_other_pet(self._pet.name, name, actions)
        self._wait_for_answer("other_pet", fields, "pet", card)

    def _answer_who(
        self, name: str, status: NameStatus, pending: dict[str, Any] | None, ai: AiServices
    ) -> None:
        """답을 기억하고, 묻느라 저장하지 않은 기록이 있으면 이어서 처리한다."""
        self._learn(name, status)
        self._result.cards.append(cards.name_learned(self._pet.name, name, status == "mine"))
        if not pending:
            return
        # 처음 보낸 글의 기록이므로 날짜도 그 글을 보낸 때를 기준으로 한다.
        self._message = self._session.get_one(Message, uuid.UUID(pending["source_message_id"]))
        self._is_late = True
        self._now = self._message.created_at
        self._today = self._now.astimezone(KST).date()
        waiting = RecordExtraction()
        for fields in pending["fields"]["records"]:
            records = RecordExtraction.model_validate(fields)
            waiting.activities += records.activities
            waiting.health_notes += records.health_notes
            waiting.schedules += records.schedules
            waiting.weight = waiting.weight or records.weight
        self._process(waiting, ai)

    def answer_with_button(self, choice: str, ai: AiServices) -> Recorded:
        """되묻는 카드의 버튼으로 답한다. 버튼이 유효한지는 부른 쪽에서 확인한다."""
        pending = self._conversation.pending_payload
        self._conversation.state = "idle"
        self._conversation.pending_payload = None
        self._pending_done = True
        if pending["type"] == "photo":
            if choice == "yes":
                self._confirm_photo(pending["fields"])
            else:
                self._notice(*_PHOTO_ONLY)
        elif pending["type"] == "remove":
            if choice == "yes":
                self._remove(pending["fields"])
            else:
                self._notice(*_KEPT)
        elif pending["type"] == "which":
            if choice == "cancel":
                self._notice(*_KEPT)
            else:
                self._apply_choice(pending["fields"], int(choice) - 1)
        elif pending["type"] == "check_in":
            if choice == "yes":
                self._finish_schedule(pending["fields"])
            else:
                self._notice(*_LATER)
        elif pending["type"] == "other_pet":
            status: NameStatus = "mine" if choice == "yes" else "other"
            self._answer_who(pending["fields"]["name"], status, pending, ai)
        elif choice == "cancel":
            self._notice("저장하지 않았어요.")
        elif pending["type"] == "weight":
            self._save_pending_weight(pending, choice)
        else:
            self._save_pending_schedule(pending, self._today + timedelta(days=int(choice)))
            if question := ask_follow_up(
                self._conversation, [], (), self._scheduled, now=self._now
            ):
                self._result.cards.append(question)
        return self._result

    def _follow_up_target(
        self, follow_up: dict[str, Any] | None
    ) -> Activity | HealthNote | Schedule | None:
        if not follow_up:
            return None
        kinds = {"health_note": HealthNote, "schedule": Schedule}
        model = kinds.get(follow_up["target"]["type"], Activity)
        return self._session.scalar(
            select(model).where(
                model.id == uuid.UUID(follow_up["target"]["id"]), model.pet_id == self._pet.id
            )
        )

    def _apologize(self, target: Activity | HealthNote | Schedule) -> None:
        """이미 말했다고 하면 사과하고, 그 말에 답이 들어 있을 때만 답 부분을 더한다."""
        self._result.opening = tone.MISSED
        self._result.intents.append("follow_up_answer")
        if isinstance(target, Schedule):
            self._notice("일정은 캘린더에 잘 챙겨 뒀어요.")
            return
        is_note = isinstance(target, HealthNote)
        known = (
            target.content if is_note else f"{target.raw_text or ''}\n{target.description or ''}"
        )
        answer = recall.answer_in(self._message.content)
        if answer is None or recall.already_knows(known, answer):
            self._notice("남겨 주신 기록은 잘 가지고 있어요.")
        elif is_note:
            target.content = f"{target.content}\n{answer}"
            self._session.flush()
            self._result.cards.append(cards.saved_note(target, False, updated=True))
        else:
            self._add_detail(target, answer)

    def _add_detail(self, activity: Activity, detail: str) -> None:
        length, place = recall.duration_in(detail), next(iter(recall.places(detail)), None)
        if activity.activity_type == "walk" and (length or place):
            for label, value in (("시간", length), ("장소", place)):
                if value:
                    activity.description = dialogue.set_line(activity.description, label, value)
        else:
            before = activity.description
            activity.description = f"{before}\n{detail}" if before else detail
        self._session.flush()
        self._result.cards.append(cards.saved_activity(activity, updated=True))

    def _answer_follow_up(
        self, target: Activity | HealthNote | Schedule, slot: str, extraction: RecordExtraction
    ) -> None:
        """새 기록을 만들지 않고 방금 저장한 기록을 보충한다."""
        if isinstance(target, Schedule):  # 시각으로 읽히지 않으면 적지 않는다.
            return
        answer = self._message.content
        self._result.intents.append("follow_up_answer")
        self._result.saved.append("updated")
        if isinstance(target, HealthNote):
            target.content = f"{target.content}\n{answer}"
            self._session.flush()
            self._result.cards.append(cards.saved_note(target, False, updated=True))
            extraction.health_notes = []
            return
        if slot == "place" and len(answer) <= 20 and not recall.duration_in(answer):
            answer = answer.strip(" .!~")
            target.description = dialogue.set_line(target.description, "장소", answer)
            self._session.flush()
            self._result.cards.append(cards.saved_activity(target, updated=True))
        else:
            self._add_detail(target, answer)
        self._changed.append(Live(target))  # 빈칸이 더 있으면 이어서 묻는다.
        # "30분 산책했어"처럼 같은 활동을 다시 말해도 한 번 더 세지 않는다.
        extraction.activities = [
            item for item in extraction.activities if item.activity_type != target.activity_type
        ]

    # --- 저장 ---

    def _save(self, extraction: RecordExtraction, ai: AiServices, *, can_ask: bool) -> None:
        # 앞으로 할 활동은 활동으로 세지 않고 일정으로 저장한다.
        future = [item for item in extraction.activities if self._is_future(item.occurred_on)]
        done = [item for item in extraction.activities if item not in future]
        planned = {(item.schedule_type, item.starts_on) for item in extraction.schedules}
        extraction.schedules += [
            ExtractedSchedule(
                title=item.title,
                schedule_type=item.activity_type,
                starts_on=item.occurred_on,
                start_time=item.occurred_time,
            )
            for item in future
            if (item.activity_type, item.occurred_on) not in planned
        ]
        saved = self._save_activities(done)
        notes = self._save_notes(extraction)
        if extraction.weight:
            weight = extraction.weight
            self._result.intents.append("weight")
            day = weight.measured_on or self._today
            if day > self._today:
                self._notice("앞으로의 날짜로는 몸무게를 저장할 수 없어요.")
            elif weight.unit is None:
                self._ask_unit(weight.value, day, weight.measured_on is None)
            else:
                self._save_weight(
                    weight.value,
                    weight.unit,
                    day,
                    is_default_day=weight.measured_on is None,
                )
        if extraction.question:
            self._result.intents.append("question")
            questions = [extraction.question]
            # 위험한 음식을 여러 가지 먹었으면 하나씩 모두 경고한다.
            for food in dict.fromkeys(extraction.more_eaten):
                if food != extraction.question.subject:
                    questions.append(KnowledgeQuestion(category="food", subject=food, ate=True))
            for question in questions:
                guidance = guide(
                    self._session,
                    ai.embedder,
                    pet=self._pet,
                    question=question,
                    text=self._message.content,
                )
                self._result.cards += guidance.cards
                self._result.sources += [
                    source for source in guidance.sources if source not in self._result.sources
                ]
        if extraction.asks_medical_advice:
            self._result.cards.append(cards.ask_a_vet())
        if extraction.search:
            self._search(extraction.search)
        self._save_schedules(extraction.schedules)
        # 질문은 한 번에 하나만 한다. 떠나보냈거나 다 나았다는 이야기에는 묻지 않는다.
        text = self._message.content
        # 위험한 것을 먹었을 때는 병원 안내만 남긴다.
        is_urgent = extraction.question is not None and extraction.question.ate
        can_ask = (
            can_ask and not is_urgent and not tone.is_farewell(text) and not tone.is_recovered(text)
        )
        if can_ask and (
            question := ask_follow_up(
                self._conversation, saved, notes, self._scheduled, now=self._now
            )
        ):
            self._result.cards.append(question)

    def _first_index(self, model: type[Activity] | type[HealthNote]) -> int:
        if not self._is_late:
            return 0
        last = self._session.scalar(
            select(func.max(model.item_index)).where(model.source_message_id == self._message.id)
        )
        return max((last or 0) + 1, _LATE_INDEX)

    def _save_activities(self, items: list[ExtractedActivity]) -> list[Activity]:
        saved: list[Activity] = []
        if self._batch:
            # 사진과 함께 보낸 활동은 사진 그룹이 정해진 뒤 게시물과 함께 저장한다.
            uploads.hold_activities(self._session, self._batch, items)
            if items:
                self._result.intents.append("activity")
            return []
        items = self._drop_repeated(self._repeat_as_said(items))
        photo_posts: list[FeedPost] = []
        if self._is_late and items:
            # 사진과 함께 보낸 글이면 새 게시물을 만들지 않고 그 사진에 연결한다.
            if uploads.add_late_activities(self._session, self._message.id, items):
                self._result.intents.append("activity")
                return []
            photo_posts = uploads.photo_posts_without_activity(self._session, self._message.id)
        for index, item in enumerate(items, self._first_index(Activity)):
            activity = activities.add_from_message(
                self._session,
                user=self._user,
                pet=self._pet,
                message=self._message,
                item=item,
                item_index=index,
                posted_at=self._now,
            )
            # 활동이 여러 개면 같은 글을 되풀이하지 않고 각 활동의 내용을 쓴다.
            content = self._message.content if len(items) == 1 else item.description or item.title
            if photo_posts:
                feed.link_activity(self._session, photo_posts.pop(0), activity, item.tags)
            else:
                feed.add_text_post(self._session, activity, content, item.tags)
            saved.append(activity)
            self._result.saved.append(activity.activity_type)
            self._result.cards.append(cards.saved_activity(activity))
        if saved:
            self._result.intents.append("activity")
        return saved

    def _repeat_as_said(self, items: list[ExtractedActivity]) -> list[ExtractedActivity]:
        """ "산책 2번 했어"는 두 번으로 센다. 이미 하나씩 말해 둔 것을 합친 말("총 두 번")은 늘리지 않는다."""
        if len(items) != 1:
            return items
        [item] = items
        told = any(live.kind == item.activity_type and not live.is_earlier for live in self._topics)
        count = 1 if told else recall.times_said(item.activity_type, self._message.content)
        return [item.model_copy() for _ in range(count)]

    def _untold_twin(self, item: ExtractedActivity) -> Activity | None:
        """ "진료를 두 차례 받았어"로 남긴 기록 가운데, 언제인지 아직 말하지 않은 것."""
        if not item.time_of_day:
            return None
        rows = [
            live.record
            for live in self._topics
            if live.kind == item.activity_type
            and not live.is_earlier
            and live.record.occurred_on == (item.occurred_on or self._today)
        ]
        said_in = Counter(row.source_message_id for row in rows)
        if any(row.time_of_day == item.time_of_day for row in rows):
            return None
        rows = [
            row for row in rows if said_in[row.source_message_id] > 1 and row.time_of_day is None
        ]
        return min(rows, key=lambda row: (bool(row.description), row.item_index), default=None)

    def _drop_repeated(self, items: list[ExtractedActivity]) -> list[ExtractedActivity]:
        """이 대화에서 방금 남긴 활동을 다시 말한 것이면 새로 저장하지 않는다."""
        new = []
        for item in items:
            if twin := self._untold_twin(item):
                twin.time_of_day = item.time_of_day
                self._session.flush()
                self._result.intents.append("activity")
                self._result.saved.append("updated")
                self._result.cards.append(cards.saved_activity(twin, updated=True))
                continue
            text = (
                self._message.content
                if len(items) == 1
                else f"{item.title} {item.description or ''}"
            )
            same = recall.find_same(
                self._session,
                self._conversation,
                self._message.id,
                item,
                item.occurred_on or self._today,
                text,
                self._now,
            )
            if same is None:
                new.append(item)
                continue
            if "activity" not in self._result.intents:
                self._result.intents.append("activity")
            if same.adds:
                self._result.saved.append("updated")
                self._add_detail(same.activity, same.adds)
            else:
                self._result.cards.append(cards.already_saved(same.activity))
        return new

    def _save_notes(self, extraction: RecordExtraction) -> list[HealthNote]:
        saved: list[HealthNote] = []
        extraction.health_notes = [
            note
            for note in extraction.health_notes
            if note.note_type != "medication"
            or not (
                recall.is_dose_not_given(note.content)
                or (
                    len(extraction.health_notes) == 1
                    and recall.is_dose_not_given(self._message.content)
                )
            )
        ]
        for index, item in enumerate(extraction.health_notes, self._first_index(HealthNote)):
            if self._is_future(item.noted_on):
                self._notice("앞으로의 날짜로는 건강 메모를 저장할 수 없어요.")
                continue
            if same := self._same_dose(item):
                same.content = f"{same.content}\n{item.content}"
                self._session.flush()
                self._result.intents.append("health_note")
                self._result.saved.append("medication")
                self._result.cards.append(cards.saved_note(same, False, updated=True))
                continue
            note = health.add_note_from_message(
                self._session,
                user=self._user,
                pet=self._pet,
                message=self._message,
                item=item,
                item_index=index,
                noted_on=item.noted_on or self._today,
            )
            self._result.cards.append(cards.saved_note(note, item.noted_on is None))
            if "health_note" not in self._result.intents:
                self._result.intents.append("health_note")
            saved.append(note)
            self._result.saved.append(note.note_type)
        return saved

    def _same_dose(self, item: ExtractedHealthNote) -> HealthNote | None:
        """방금 남긴 투약을 더 설명한 말이면 그 기록을 준다. 한 번 먹인 약이 두 번으로 남지 않게 한다."""
        if item.note_type != "medication":
            return None
        for live in self._topics:
            if live.kind == "medication" and not live.is_earlier:
                is_day = live.record.noted_on == (item.noted_on or self._today)
                is_same = recall.is_same_dose(live.record.content, self._message.content)
                return live.record if is_day and is_same else None
        return None

    def _save_schedules(self, items: list[ExtractedSchedule]) -> None:
        # "보내려다 예약은 안 했어"를 "안 하셨군요"라고 답해 놓고 저장하지 않게 한다.
        if len(items) == 1 and _NOT_BOOKED.search(self._message.content):
            return
        """날짜가 없는 일정만 되묻는다. 하루 두 번이면 시각마다 일정 1개이다."""
        undated = [item for item in items if item.starts_on is None and not item.rrule]
        for item in items:
            if item not in undated:
                self._save_schedule(item)
        if undated and self._conversation.state == "idle":
            self._ask_date(undated)

    def _save_schedule(self, item: ExtractedSchedule) -> None:
        if "schedule" not in self._result.intents:
            self._result.intents.append("schedule")
        day = item.starts_on or self._today
        try:
            rule = format_rule(parse_rule(item.rrule)) if item.rrule else None
        except ValueError:
            self._notice(
                "이 반복은 아직 저장할 수 없어요.",
                "매일, 매주, 매월, 매년과 그 간격만 정할 수 있어요.",
            )
            return
        if day < self._today:
            if rule is None:
                self._notice("지난 날짜는 일정으로 저장할 수 없어요.", "날짜를 다시 알려 주세요.")
                return
            day = self._today
        ends_on = item.ends_on
        if rule and rule.startswith("FREQ=DAILY") and not ends_on:
            ends_on = last_day(self._message.content, day)
        if ends_on and ends_on < day:
            self._notice("종료일이 시작일보다 빨라요.", "기간을 다시 알려 주세요.")
            return
        if item.start_time and rule is None:
            if untimed := recall.find_untimed(
                self._session, self._pet.id, item.title, item.schedule_type, day
            ):
                row, earlier = untimed
                row.start_time = earlier.start_time = item.start_time
                self._session.flush()
                self._result.saved.append("schedule")
                self._result.cards.append(cards.updated_schedule(earlier, row))
                return
        if recall.has_schedule(
            self._session, self._pet.id, item.title, item.schedule_type, day, item.start_time, rule
        ):
            self._notice(f"{item.title} 일정은 이미 챙겨 뒀어요. 캘린더에 있어요.")
            return
        schedule = schedules.create_schedule(
            self._session,
            self._pet,
            created_by=self._user.id,
            title=item.title,
            schedule_type=item.schedule_type,
            starts_on=day,
            start_time=item.start_time,
            rrule=rule,
            ends_on=ends_on if rule else None,
            source_message_id=self._message.id,
            now=self._now,
        )
        self._scheduled.append(schedule)
        self._result.saved.append("schedule")
        settings = self._session.get(NotificationSettings, self._user.id)
        self._result.cards.append(
            cards.saved_schedule(
                schedule,
                schedules.recurrence_text(schedule),
                schedules.first_reminder(self._session, schedule),
                by_mail=settings is not None
                and settings.email_enabled
                and settings.email_verified_at is not None,
            )
        )

    def _save_weight(self, value: Decimal, unit: str, day: date, *, is_default_day: bool) -> None:
        if "weight" not in self._result.intents:
            self._result.intents.append("weight")
        weight_kg = health.to_kg(value, unit)
        if weight_kg is None:
            self._notice("몸무게 값을 확인해 주세요.", "0kg보다 크고 150kg 이하여야 해요.")
            return
        saved = health.save_weight_from_chat(
            self._session,
            user=self._user,
            pet=self._pet,
            weight_kg=weight_kg,
            measured_on=day,
        )
        self._result.saved.append("weight")
        self._result.cards.append(cards.saved_weight(saved, is_default_day))

    # --- 질문과 안내 ---

    def _search(self, conditions: SearchConditions) -> None:
        """저장된 기록에서 찾고, 이어서 찾을 수 있게 조건을 대화에 남긴다."""
        self._result.intents.append("search")
        if conditions.is_empty:
            self._notice("무엇을 찾을까요?", "날짜, 장소, 활동을 함께 말해 주세요.")
            return
        page = CursorQuery(limit=_SEARCH_LIMIT, cursor=None)
        posts, more = search_posts(self._session, self._pet.id, conditions, page)
        post_ids = [post.id for post in posts]
        self._session.merge(
            PhotoSearchState(
                conversation_id=self._conversation.id,
                conditions=conditions.model_dump(mode="json"),
                result_post_ids=post_ids,
            )
        )
        self._result.cards.append(cards.search_results(conditions, post_ids, more is not None))

    def _actions(self, *choices: tuple[str, str], cancel: str = "취소") -> list[CardAction]:
        """버튼 ID에 질문을 구분하는 값을 붙여, 지나간 카드의 버튼은 쓰지 못하게 한다."""
        return [
            CardAction(id=f"{name}.{self._token}", label=label)
            for name, label in (*choices, ("cancel", cancel))
        ]

    def _wait_for_answer(self, kind: str, fields: Any, missing: str, card: Card) -> None:
        self._conversation.state = "awaiting_clarification"
        self._conversation.pending_payload = {
            "type": kind,
            "fields": fields,
            "missing": [missing],
            "question": card.title,
            "actions": {action.id: action.label for action in card.actions},
            "source_message_id": str(self._message.id),
        }
        self._result.cards.append(card)

    def _ask_unit(self, value: Decimal, day: date, is_default_day: bool) -> None:
        fields = {
            "value": str(value),
            "measured_on": day.isoformat(),
            "is_default_day": is_default_day,
        }
        card = cards.ask_weight_unit(value, self._actions(("kg", "kg"), ("g", "g")))
        self._wait_for_answer("weight", fields, "unit", card)

    def _ask_date(self, items: list[ExtractedSchedule]) -> None:
        self._result.intents.append("schedule")
        card = cards.ask_schedule_date(
            f"{items[0].title} 일정은 언제인가요?", self._actions(("0", "오늘"), ("1", "내일"))
        )
        fields = [item.model_dump(mode="json") for item in items]
        self._wait_for_answer("schedule", fields, "starts_on", card)

    def _is_future(self, day: date | None) -> bool:
        return day is not None and day > self._today

    def _notice(self, title: str, body: str | None = None) -> None:
        card = cards.notice(title, body)
        if card not in self._result.cards:
            self._result.cards.append(card)
