"""보호자의 글 하나를 기록으로 바꾼다.

명확한 내용은 저장하고, 단위가 없는 몸무게처럼 모호한 값만 되묻는다. 질문은 한 번에 하나만 한다.
여기서는 commit하지 않는다. 메시지와 기록은 run_once가 한 트랜잭션으로 저장한다.
"""

import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.activities import service as activities
from app.activities.models import Activity
from app.ai.interfaces import AiServices
from app.ai.schemas import ExtractedActivity, ExtractedSchedule, RecordContext, RecordExtraction
from app.auth.models import NotificationSettings, User
from app.chat import cards
from app.chat.follow_up import ask_follow_up
from app.chat.guidance import guide
from app.chat.models import Conversation, Message, PhotoSearchState
from app.chat.schemas import Card, CardAction, Source
from app.core.clock import KST
from app.core.schemas import CursorQuery, SearchConditions
from app.feed import service as feed
from app.feed import uploads
from app.feed.models import UploadBatch
from app.feed.search import search_posts
from app.health import service as health
from app.health.models import HealthNote
from app.pets.models import Pet
from app.schedules import service as schedules
from app.schedules.recurrence import format_rule, parse_rule

# 앨범은 대화에서 만들지 않고 앨범 만들기 화면을 열어 준다 (FR-058).
_ALBUM_REQUEST = re.compile(r"앨범.{0,12}(만들어\s*(줘|주|볼|달)|만들래|만들고\s*싶|만들자)")
_UNIT_ANSWER = re.compile(
    r"\s*(?P<unit>kg|킬로그램|킬로|키로|g|그램)\s*(?:이야|이에요|예요|야|요|입니다)?\s*[.!]?\s*",
    re.IGNORECASE,
)
_GRAM = {"g", "그램"}
_SEARCH_LIMIT = 20


@dataclass
class Recorded:
    cards: list[Card] = field(default_factory=list)
    intents: list[str] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)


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

    def record(self, ai: AiServices) -> Recorded:
        pending, follow_up = self._conversation.pending_payload, self._conversation.follow_up
        # 답을 받았든 다른 이야기를 했든 이전 질문은 여기서 끝난다. 같은 질문을 되풀이하지 않는다.
        self._conversation.state = "idle"
        self._conversation.pending_payload = None
        self._conversation.follow_up = None

        if (
            pending
            and pending["type"] == "weight"
            and not self._batch
            and (answer := _UNIT_ANSWER.fullmatch(self._message.content))
        ):
            self._save_pending_weight(pending, answer["unit"].lower())
            return self._result

        if not self._batch and _ALBUM_REQUEST.search(self._message.content):
            self._result.cards.append(cards.album_link())
            return self._result

        if self._batch:
            self._result.cards.append(cards.photo_review(self._batch.id))
            if not self._message.content:  # 사진만 보냈다.
                uploads.hold_activities(self._session, self._batch, [])
                return self._result

        target = self._follow_up_target(follow_up)
        asked_date = pending if pending and pending["type"] == "schedule" else None
        open_question = follow_up["question"] if follow_up and target else None
        if asked_date:
            open_question = asked_date["question"]
        last_search = self._session.get(PhotoSearchState, self._conversation.id)
        extraction = ai.record_extractor.extract(
            self._message.content,
            RecordContext(
                today=self._today,
                pet_name=self._pet.name,
                species=self._pet.species,
                open_question=open_question,
                last_search=SearchConditions.model_validate(last_search.conditions)
                if last_search
                else None,
            ),
        )
        if asked_date and extraction.answer_date:
            self._save_pending_schedule(asked_date, extraction.answer_date)
            extraction.schedules, extraction.activities = [], []
        elif target and extraction.answers_open_question:
            self._answer_follow_up(target, extraction)
        self._save(extraction, ai)
        if not self._result.cards:
            self._notice("산책, 병원, 미용, 건강 메모, 몸무게, 일정을 글로 남길 수 있어요.")
        return self._result

    # --- 되묻기와 후속 질문의 답 ---

    def _save_pending_weight(self, pending: dict[str, Any], unit: str) -> None:
        fields = pending["fields"]
        self._save_weight(
            Decimal(fields["value"]),
            "g" if unit in _GRAM else "kg",
            date.fromisoformat(fields["measured_on"]),
            is_default_day=fields["is_default_day"],
            raw_text=f"{fields['raw_text']} → {self._message.content}",
        )

    def _save_pending_schedule(self, pending: dict[str, Any], day: date) -> None:
        for fields in pending["fields"]:
            self._save_schedule(
                ExtractedSchedule.model_validate(fields).model_copy(update={"starts_on": day})
            )

    def answer_with_button(self, choice: str) -> Recorded:
        """되묻는 카드의 버튼으로 답한다. 버튼이 유효한지는 부른 쪽에서 확인한다."""
        pending = self._conversation.pending_payload
        self._conversation.state = "idle"
        self._conversation.pending_payload = None
        if choice == "cancel":
            self._notice("저장하지 않았어요.")
        elif pending["type"] == "weight":
            self._save_pending_weight(pending, choice)
        else:
            self._save_pending_schedule(pending, self._today + timedelta(days=int(choice)))
        return self._result

    def _follow_up_target(self, follow_up: dict[str, Any] | None) -> Activity | HealthNote | None:
        if not follow_up:
            return None
        model = HealthNote if follow_up["target"]["type"] == "health_note" else Activity
        return self._session.scalar(
            select(model).where(
                model.id == uuid.UUID(follow_up["target"]["id"]), model.pet_id == self._pet.id
            )
        )

    def _answer_follow_up(
        self, target: Activity | HealthNote, extraction: RecordExtraction
    ) -> None:
        """새 기록을 만들지 않고 방금 저장한 기록을 보충한다."""
        answer = self._message.content
        self._result.intents.append("follow_up_answer")
        if isinstance(target, HealthNote):
            target.content = f"{target.content}\n{answer}"
            self._session.flush()
            self._result.cards.append(cards.saved_note(target, False, updated=True))
            extraction.health_notes = []
            return
        target.description = f"{target.description}\n{answer}" if target.description else answer
        self._session.flush()
        self._result.cards.append(cards.saved_activity(target, updated=True))
        # "30분 산책했어"처럼 같은 활동을 다시 말해도 한 번 더 세지 않는다.
        extraction.activities = [
            item for item in extraction.activities if item.activity_type != target.activity_type
        ]

    # --- 저장 ---

    def _save(self, extraction: RecordExtraction, ai: AiServices) -> None:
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
                    raw_text=self._message.content,
                )
        if extraction.question:
            self._result.intents.append("question")
            guidance = guide(
                self._session,
                ai.embedder,
                pet=self._pet,
                message=self._message,
                question=extraction.question,
                today=self._today,
            )
            self._result.cards += guidance.cards
            self._result.sources += guidance.sources
        if extraction.asks_medical_advice:
            self._result.cards.append(cards.ask_a_vet())
        if extraction.search:
            self._search(extraction.search)
        self._save_schedules(extraction.schedules)
        question = ask_follow_up(self._conversation, saved, notes)
        if question:
            self._result.cards.append(question)

    def _save_activities(self, items: list[ExtractedActivity]) -> list[Activity]:
        saved: list[Activity] = []
        if self._batch:
            # 사진과 함께 보낸 활동은 사진 그룹이 정해진 뒤 게시물과 함께 저장한다.
            uploads.hold_activities(self._session, self._batch, items)
            if items:
                self._result.intents.append("activity")
            return []
        for index, item in enumerate(items):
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
            feed.add_text_post(self._session, activity, content, item.tags)
            saved.append(activity)
            self._result.cards.append(cards.saved_activity(activity))
        if saved:
            self._result.intents.append("activity")
        return saved

    def _save_notes(self, extraction: RecordExtraction) -> list[HealthNote]:
        saved: list[HealthNote] = []
        for index, item in enumerate(extraction.health_notes):
            if self._is_future(item.noted_on):
                self._notice("앞으로의 날짜로는 건강 메모를 저장할 수 없어요.")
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
        return saved

    def _save_schedules(self, items: list[ExtractedSchedule]) -> None:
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
        if item.ends_on and item.ends_on < day:
            self._notice("종료일이 시작일보다 빨라요.", "기간을 다시 알려 주세요.")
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
            ends_on=item.ends_on if rule else None,
            source_message_id=self._message.id,
            now=self._now,
        )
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

    def _save_weight(
        self, value: Decimal, unit: str, day: date, *, is_default_day: bool, raw_text: str
    ) -> None:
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
            raw_text=raw_text,
            source_message_id=self._message.id,
        )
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

    def _actions(self, *choices: tuple[str, str]) -> list[CardAction]:
        """버튼 ID에 질문을 구분하는 값을 붙여, 지나간 카드의 버튼은 쓰지 못하게 한다."""
        token = self._message.id.hex[-12:]
        return [
            CardAction(id=f"{name}.{token}", label=label)
            for name, label in (*choices, ("cancel", "취소"))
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
            "raw_text": self._message.content[:150],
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
