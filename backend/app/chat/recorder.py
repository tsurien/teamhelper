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

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.activities import service as activities
from app.activities.models import Activity
from app.ai.interfaces import AiServices
from app.ai.schemas import (
    ExtractedActivity,
    ExtractedSchedule,
    KnowledgeQuestion,
    RecordContext,
    RecordExtraction,
)
from app.auth.models import NotificationSettings, User
from app.chat import cards, recall, tone
from app.chat.follow_up import ask_follow_up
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
from app.health.models import HealthNote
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
_NOT_YET = re.compile(r"(?:(?:아니|아니요|아뇨)[\s,.!]*)?아직(?:이야|이에요|요|안\s*갔어요?)?[\s.!]*")
_SEARCH_LIMIT = 20
# 답을 듣고 나중에 저장하는 기록의 순번. 같은 글에서 이미 저장했거나 사진과 저장할 순번과 겹치지 않는다.
_LATE_INDEX = 100
_LATER = ("알겠어요. 마치시면 편하게 알려 주세요.", None)


@dataclass
class Recorded:
    cards: list[Card] = field(default_factory=list)
    intents: list[str] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    pet_names: dict[str, NameStatus] = field(default_factory=dict)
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

        visit = pending if pending and pending["type"] == "check_in" else None
        if visit and not self._batch:
            answer = self._message.content.strip()
            if _YES.fullmatch(answer) or _WENT.fullmatch(answer):
                self._finish_schedule(visit["fields"])
                return self._result
            if _NO.fullmatch(answer) or _NOT_YET.fullmatch(answer):
                self._notice(*_LATER)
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
        open_question = follow_up["question"] if follow_up and target else None
        if asked_date or visit:
            open_question = pending["question"]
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
        self._add_missed_name(extraction)
        self._process(extraction, ai)
        if visit:
            self._link_visit(visit["fields"])
        if not self._result.cards:
            self._result.cards.append(tone.small_talk(self._message.content, self._pet.name))
        return self._result

    # --- 되묻기와 후속 질문의 답 ---

    def _save_pending_weight(self, pending: dict[str, Any], unit: str) -> None:
        fields = pending["fields"]
        self._save_weight(
            Decimal(fields["value"]),
            "g" if unit in _GRAM else "kg",
            date.fromisoformat(fields["measured_on"]),
            is_default_day=fields["is_default_day"],
        )

    def _save_pending_schedule(self, pending: dict[str, Any], day: date) -> None:
        for fields in pending["fields"]:
            self._save_schedule(
                ExtractedSchedule.model_validate(fields).model_copy(update={"starts_on": day})
            )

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
        if question := ask_follow_up(self._conversation, [activity]):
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
        if pending["type"] == "check_in":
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

    def _apologize(self, target: Activity | HealthNote) -> None:
        """이미 말했다고 하면 사과하고, 그 말에 답이 들어 있을 때만 답 부분을 더한다."""
        self._result.opening = tone.MISSED
        self._result.intents.append("follow_up_answer")
        is_note = isinstance(target, HealthNote)
        known = target.content if is_note else f"{target.raw_text or ''}\n{target.description or ''}"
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
        before = activity.description
        activity.description = f"{before}\n{detail}" if before else detail
        self._session.flush()
        self._result.cards.append(cards.saved_activity(activity, updated=True))

    def _answer_follow_up(
        self, target: Activity | HealthNote, extraction: RecordExtraction
    ) -> None:
        """새 기록을 만들지 않고 방금 저장한 기록을 보충한다."""
        answer = self._message.content
        self._result.intents.append("follow_up_answer")
        self._result.saved.append("updated")
        if isinstance(target, HealthNote):
            target.content = f"{target.content}\n{answer}"
            self._session.flush()
            self._result.cards.append(cards.saved_note(target, False, updated=True))
            extraction.health_notes = []
            return
        self._add_detail(target, answer)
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
        can_ask = can_ask and not tone.is_farewell(text) and not tone.is_recovered(text)
        if can_ask and (question := ask_follow_up(self._conversation, saved, notes)):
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
        items = self._drop_repeated(items)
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

    def _drop_repeated(self, items: list[ExtractedActivity]) -> list[ExtractedActivity]:
        """이 대화에서 방금 남긴 활동을 다시 말한 것이면 새로 저장하지 않는다."""
        new = []
        for item in items:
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
        for index, item in enumerate(extraction.health_notes, self._first_index(HealthNote)):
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
            self._result.saved.append(note.note_type)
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
        ends_on = item.ends_on
        if rule and rule.startswith("FREQ=DAILY") and not ends_on:
            ends_on = last_day(self._message.content, day)
        if ends_on and ends_on < day:
            self._notice("종료일이 시작일보다 빨라요.", "기간을 다시 알려 주세요.")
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

    def _save_weight(
        self, value: Decimal, unit: str, day: date, *, is_default_day: bool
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
