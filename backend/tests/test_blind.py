"""처음 보는 대화로 점수를 재는 도구의 채점 규칙."""

import json
from collections import Counter
from datetime import date, time

import pytest
from sqlalchemy import Engine

from app.activities.models import Activity
from app.ai import blind_test
from app.ai.dialogue_hard import Saved, run
from app.ai.fakes import fake_ai_services
from app.schedules.models import Schedule

WEDNESDAY = date(2026, 12, 30)


@pytest.mark.parametrize(
    ("token", "day"),
    [
        ("0", date(2026, 12, 30)),
        ("+1", date(2026, 12, 31)),
        ("-1", date(2026, 12, 29)),
        ("next_TUE", date(2027, 1, 5)),
        ("last_SAT", date(2026, 12, 26)),
        ("this_FRI", date(2027, 1, 1)),
    ],
)
def test_days(token: str, day: date):
    assert blind_test.day_of(token, WEDNESDAY) == day


def test_wrong_counts_and_plans_are_told():
    saved = Saved(today=WEDNESDAY, activities=[Activity(activity_type="walk")])
    saved.schedules = [
        Schedule(schedule_type="vet", starts_on=date(2026, 12, 31), start_time=time(15))
    ]
    key = {"walks": 1, "vets": 0, "weights_kg": [], "symptom_notes": None}
    plan = {"type": "vet", "day": "+1", "time": "15:00"}
    assert blind_test.misses(key | {"plans": [plan]}, saved) == []
    assert blind_test.misses(key | {"plans": [plan | {"day": None, "time": None}]}, saved) == []
    assert blind_test.misses(key | {"plans": None}, saved) == []
    wrong = blind_test.misses(key | {"walks": 2, "plans": []}, saved)
    assert [item.partition(":")[0] for item in wrong] == ["walks", "plans"]


@pytest.mark.parametrize("number", [1, 2])
def test_every_talk_can_be_graded(number: int):
    _, talks = blind_test.read(number)
    assert Counter(talk["id"] % 2 for talk in talks) == {0: 50, 1: 50}
    for talk in talks:
        blind_test.misses(talk["expected"], Saved(today=WEDNESDAY))


def test_removal_question_is_answered_before_grading(engine: Engine):
    talk = ["내일 3시 병원 예약", "아 그거 취소됐어"]
    ai = fake_ai_services()
    assert run(engine, ai, talk, lambda saved: bool(saved.schedules))[0]
    assert run(engine, ai, talk, lambda saved: not saved.schedules, confirms=True)[0]


def test_latest_round_is_the_default():
    assert blind_test.read()[0] == 2
    with pytest.raises(SystemExit):
        blind_test.read(99)


def test_received_talks_can_be_graded():
    talks = json.loads((blind_test.TALKS / "people.json").read_text(encoding="utf-8"))
    assert len({talk["id"] for talk in talks}) == len(talks)
    for talk in talks:
        blind_test.misses(talk["expected"], Saved(today=WEDNESDAY))
