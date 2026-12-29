"""알림용 이메일, 오전 6시 알림, 메일 발송, 받은 알림 테스트."""

import re
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, delete, select, update
from sqlalchemy.orm import Session

from app.ai.fakes import fake_ai_services
from app.auth import notification_email
from app.auth.models import EmailVerification, User
from app.core.cleanup import delete_old_rows
from app.core.clock import KST, today_kst
from app.core.jobs import JobContext
from app.core.mail import MailError
from app.core.models import Job
from app.core.storage import LocalStorage
from app.notifications import emails, reminders
from app.notifications.models import Notification, OutboundEmail
from app.pets.models import Pet
from app.schedules import service as schedules
from app.schedules.models import Schedule
from app.worker import run_pending
from tests.conftest import Member

SETTINGS = "/me/notification-settings"
VERIFY = "/api/v1/notification-email-verifications"
Mail = tuple[str, str, str]


@pytest.fixture(autouse=True)
def clean(db: Session) -> None:
    """다른 테스트가 남긴 작업과 메일을 처리하지 않게 한다."""
    db.execute(update(Job).where(Job.status.in_(["queued", "running"])).values(status="failed"))
    db.execute(delete(Job).where(Job.job_type == reminders.JOB_TYPE))
    db.execute(
        update(OutboundEmail).where(OutboundEmail.status == "pending").values(status="cancelled")
    )
    db.commit()


@pytest.fixture
def mails(monkeypatch: pytest.MonkeyPatch) -> list[Mail]:
    sent: list[Mail] = []
    for module in (emails, notification_email):
        monkeypatch.setattr(module, "send_mail", lambda *mail: sent.append(mail))
    return sent


@pytest.fixture
def work(engine: Engine, storage: LocalStorage) -> Callable[[], int]:
    return lambda: run_pending(engine, JobContext(ai=fake_ai_services(), storage=storage))


def _set_email(member: Member, address: str = "alarm@example.com") -> dict[str, Any]:
    response = member.send("PUT", f"{SETTINGS}/email", json={"email": address})
    assert response.status_code == 200, response.text
    return response.json()


def _token(mail: Mail) -> str:
    found = re.search(r"/notification-email#token=(\S+)", mail[2])
    assert found
    return found[1]


# --- 알림용 이메일 ---


def test_email_is_verified_by_link(
    member: Member, mails: list[Mail], work: Callable[[], int], browser: Callable
):
    assert member.get(SETTINGS).json() == {
        "email": None,
        "email_verified": False,
        "email_enabled": False,
    }
    _set_email(member)
    work()
    [mail] = mails
    assert mail[0] == "alarm@example.com"
    refused = member.send("PATCH", SETTINGS, json={"email_enabled": True})
    assert refused.json()["error"]["code"] == "invalid_status"

    guest = browser()  # 로그인하지 않은 기기
    assert guest.post(VERIFY, json={"token": _token(mail)}).status_code == 204
    again = guest.post(VERIFY, json={"token": _token(mail)})
    assert again.json()["error"]["code"] == "invalid_token"
    on = member.send("PATCH", SETTINGS, json={"email_enabled": True}).json()
    assert (on["email_verified"], on["email_enabled"]) == (True, True)

    assert _set_email(member) == on  # 확인한 주소를 다시 보내면 메일을 보내지 않는다.
    work()
    assert len(mails) == 1
    changed = _set_email(member, "new@example.com")
    assert (changed["email_verified"], changed["email_enabled"]) == (False, False)


def test_old_or_expired_link_is_refused(
    member: Member, mails: list[Mail], work: Callable[[], int], browser: Callable, db: Session
):
    _set_email(member, "a@example.com")
    work()
    _set_email(member, "b@example.com")
    work()
    old, new = (_token(mail) for mail in mails)
    assert browser().post(VERIFY, json={"token": old}).status_code == 400
    db.execute(update(EmailVerification).values(expires_at=datetime.now(UTC)))
    db.commit()
    assert browser().post(VERIFY, json={"token": new}).status_code == 400
    for wrong in ("no-at", "a@b", "a b@example.com", "a@example.com\nBcc: x@example.com"):
        response = member.send("PUT", f"{SETTINGS}/email", json={"email": wrong})
        assert response.status_code == 400


def test_mail_requests_are_limited(member: Member):
    for _ in range(notification_email.MAILS_PER_HOUR):
        _set_email(member)
    response = member.send("PUT", f"{SETTINGS}/email", json={"email": "alarm@example.com"})
    assert response.status_code == 429 and response.headers["Retry-After"]


# --- 오전 6시 알림 ---


@pytest.fixture
def verified(
    member: Member, mails: list[Mail], work: Callable[[], int], browser: Callable
) -> Member:
    _set_email(member)
    work()
    browser().post(VERIFY, json={"token": _token(mails[0])})
    member.send("PATCH", SETTINGS, json={"email_enabled": True})
    mails.clear()
    return member


TOMORROW = today_kst() + timedelta(days=1)
SIX = datetime.combine(TOMORROW, time(6), KST)


def _add(db: Session, member: Member, title: str, kind: str, **values: Any) -> Schedule:
    pet = db.get_one(Pet, uuid.UUID(member.pet_id))
    options: dict[str, Any] = {"start_time": None, "rrule": None, "ends_on": None} | values
    schedule = schedules.create_schedule(
        db,
        pet,
        created_by=pet.user_id,
        title=title,
        schedule_type=kind,
        starts_on=TOMORROW,
        source_message_id=None,
        now=datetime.now(UTC),
        **options,
    )
    db.commit()
    return schedule


def _inbox(member: Member) -> list[dict[str, Any]]:
    return member.get("/notifications").json()["items"]


def _morning(engine: Engine, work: Callable[[], int], now: datetime = SIX) -> None:
    reminders.enqueue_daily(engine, now)
    work()
    emails.send_due(engine, now + timedelta(seconds=1))


def test_one_mail_for_the_day_without_private_text(
    verified: Member, db: Session, engine: Engine, work: Callable[[], int], mails: list[Mail]
):
    _add(db, verified, "슬개골 수술 상담", "vet", start_time=time(14))
    _add(db, verified, "해피살롱 미용", "grooming", start_time=time(10))
    _add(db, verified, "재활 수영", "exercise")
    _add(db, verified, "아침 산책", "walk")
    reminders.enqueue_daily(engine, SIX - timedelta(minutes=1))
    assert work() == 0
    _morning(engine, work)
    _morning(engine, work, SIX + timedelta(hours=3))  # 같은 날 다시 불러도 늘지 않는다.

    inbox = _inbox(verified)
    assert {row["title"] for row in inbox} == {
        "오늘 14:00 슬개골 수술 상담",
        "오늘 10:00 해피살롱 미용",
        "오늘 재활 수영",
    }
    assert {row["email_status"] for row in inbox} == {"sent"}
    assert {row["target_date"] for row in inbox} == {TOMORROW.isoformat()}
    [(to, subject, body)] = mails
    assert to == "alarm@example.com"
    for private in ("슬개골", "수술", "해피살롱", "재활", "병원", "산책"):
        assert private not in subject + body
    assert "오늘 초코 미용하는 날이에요! 잊지 않으셨죠?" in body
    assert body.count("오늘 예정된 일정이 있어요!") == 2


def test_app_only_when_mail_is_off(
    member: Member, db: Session, engine: Engine, work: Callable[[], int], mails: list[Mail]
):
    _add(db, member, "심장사상충 약", "medication", rrule="FREQ=MONTHLY")
    _morning(engine, work)
    [row] = _inbox(member)
    assert row["email_status"] == "none" and mails == []
    assert row["body"].endswith("에 반복하는 일정이에요.")


def test_failed_mail_is_retried_once(
    verified: Member,
    db: Session,
    engine: Engine,
    work: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
):
    tried: list[str] = []

    def fail(to: str, subject: str, body: str) -> None:
        tried.append(to)
        raise MailError("SMTPServerDisconnected")

    monkeypatch.setattr(emails, "send_mail", fail)
    _add(db, verified, "미용", "grooming")
    _morning(engine, work)
    assert _inbox(verified)[0]["email_status"] == "pending"
    emails.send_due(engine, SIX + timedelta(minutes=14))
    assert len(tried) == 1
    emails.send_due(engine, SIX + timedelta(minutes=16))
    emails.send_due(engine, SIX + timedelta(hours=9))
    assert len(tried) == 2 and _inbox(verified)[0]["email_status"] == "failed"
    email = db.scalars(select(OutboundEmail).order_by(OutboundEmail.id.desc())).first()
    assert email and email.operator_notified_at is None  # 알릴 주소가 없으면 통보로 적지 않는다.


def test_deleted_schedule_is_left_out_of_mail(
    verified: Member, db: Session, engine: Engine, work: Callable[[], int], mails: list[Mail]
):
    first = _add(db, verified, "미용", "grooming")
    second = _add(db, verified, "유치원", "care")
    reminders.enqueue_daily(engine, SIX)
    work()
    path = f"/pets/{verified.pet_id}/schedules"
    verified.send("DELETE", f"{path}/{first.id}")
    emails.send_due(engine, SIX)
    assert "미용" not in mails[0][2] and "돌봄" in mails[0][2]
    assert len(_inbox(verified)) == 2  # 받은 알림은 남는다.

    db.execute(update(OutboundEmail).values(status="pending", sent_at=None, attempts=0))
    db.commit()
    verified.send("DELETE", f"{path}/{second.id}")
    assert {row["email_status"] for row in _inbox(verified)} == {"none", "cancelled"}


def test_turning_mail_off_before_sending_cancels_it(
    verified: Member, db: Session, engine: Engine, work: Callable[[], int], mails: list[Mail]
):
    _add(db, verified, "미용", "grooming")
    reminders.enqueue_daily(engine, SIX)
    work()
    verified.send("PATCH", SETTINGS, json={"email_enabled": False})
    emails.send_due(engine, SIX)
    assert mails == [] and _inbox(verified)[0]["email_status"] == "cancelled"


def test_anniversary_and_inactive(
    verified: Member, db: Session, engine: Engine, work: Callable[[], int], mails: list[Mail]
):
    pet = db.get_one(Pet, uuid.UUID(verified.pet_id))
    pet.adopted_on = TOMORROW.replace(year=TOMORROW.year - 2)
    db.get_one(User, pet.user_id).last_seen_at = SIX - timedelta(days=14)
    db.commit()
    _morning(engine, work)
    kinds = {row["notification_type"]: row for row in _inbox(verified)}
    assert set(kinds) == {"anniversary", "inactive"}
    assert "2년" in kinds["anniversary"]["body"]
    assert kinds["anniversary"]["target"] is None
    assert len([mail for mail in mails if mail[0] == "alarm@example.com"]) == 2


def test_leap_day_birthday(member: Member, db: Session):
    pet = db.get_one(Pet, uuid.UUID(member.pet_id))
    pet.birth_date = date(2024, 2, 29)
    db.flush()
    for day, count in ((date(2027, 2, 27), 0), (date(2027, 2, 28), 1), (date(2028, 2, 28), 0)):
        reminders._anniversaries(db, day, set())
        found = db.scalars(
            select(Notification).where(
                Notification.pet_id == pet.id, Notification.dedupe_key.contains(f":{day.year}")
            )
        ).all()
        assert len(found) == count
    db.rollback()


# --- 받은 알림 ---


def test_inbox_without_pet(new_member: Callable[..., Member]):
    member = new_member(with_pet=False)
    assert _inbox(member) == []
    assert member.get("/notifications/unread-count").json() == {"count": 0}


def test_read_and_delete(
    member: Member,
    new_member: Callable[..., Member],
    db: Session,
    engine: Engine,
    work: Callable[[], int],
):
    for number in range(3):
        _add(db, member, f"일정 {number}", "other")
    _morning(engine, work)
    page = member.get("/notifications", limit=2).json()
    rest = member.get("/notifications", limit=2, cursor=page["next_cursor"]).json()
    rows = page["items"] + rest["items"]
    assert len({row["id"] for row in rows}) == 3 and rest["next_cursor"] is None
    one = f"/notifications/{rows[0]['id']}"
    other = new_member()
    assert other.send("PUT", f"{one}/read").status_code == 404
    assert other.send("DELETE", one).status_code == 404

    assert member.send("PUT", f"{one}/read").status_code == 204
    first_read = db.scalar(
        select(Notification.read_at).where(Notification.id == uuid.UUID(rows[0]["id"]))
    )
    assert member.send("PUT", f"{one}/read").status_code == 204
    db.rollback()
    assert first_read == db.scalar(
        select(Notification.read_at).where(Notification.id == uuid.UUID(rows[0]["id"]))
    )
    assert member.get("/notifications/unread-count").json() == {"count": 2}
    member.send("PUT", "/notifications/read")
    assert member.get("/notifications/unread-count").json() == {"count": 0}
    member.send("DELETE", one)
    assert len(_inbox(member)) == 2
    member.send("DELETE", "/notifications")
    assert _inbox(member) == []
    assert len(member.get(f"/pets/{member.pet_id}/schedules").json()["items"]) == 3


def test_old_notifications_are_removed(
    member: Member, db: Session, engine: Engine, work: Callable[[], int]
):
    _add(db, member, "일정", "other")
    _morning(engine, work)
    mine = Notification.user_id == uuid.UUID(member.get("/me").json()["id"])
    db.execute(
        update(Notification).where(mine).values(created_at=datetime.now(UTC) - timedelta(days=31))
    )
    db.commit()
    assert _inbox(member) == []
    delete_old_rows(engine)
    assert db.scalar(select(Notification.id).where(mine)) is None
