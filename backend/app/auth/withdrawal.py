"""회원 탈퇴 (API-015, DB 설계서 9.3).

응답하기 전에 로그인, 메일, 앨범을 멈추고, 파일과 기록은 작업자가 이어서 지운다.
"""

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.albums.models import Album
from app.auth.models import AuthSession, User
from app.core.jobs import JobContext, JobHandler, enqueue
from app.core.models import Job
from app.core.storage import FileStorage
from app.notifications.models import OutboundEmail

JOB_TYPE = "account_delete"
_FOLDERS = ("photos", "albums", "temp")


def start(session: Session, storage: FileStorage, user: User) -> None:
    now = datetime.now(UTC)
    # DB를 백업으로 되돌려도 탈퇴를 다시 적용할 수 있게 파일 저장소에 회원 번호와 시각만 남긴다.
    record = {"user_id": str(user.id), "withdrawn_at": now.isoformat()}
    storage.save(f"withdrawals/{user.id}.json", json.dumps(record).encode())
    session.execute(update(User).where(User.id == user.id).values(status="deleting"))
    session.execute(
        update(AuthSession)
        .where(AuthSession.user_id == user.id, AuthSession.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    session.execute(
        update(OutboundEmail)
        .where(OutboundEmail.user_id == user.id, OutboundEmail.status == "pending")
        .values(status="cancelled")
    )
    session.execute(delete(Album).where(Album.user_id == user.id))
    enqueue(session, JOB_TYPE, {"user_id": str(user.id)}, user.id)
    session.commit()


def _delete_account(session: Session, payload: dict[str, Any], context: JobContext) -> None:
    """파일을 먼저 지운다. 중간에 실패해도 이미 지운 것은 건너뛰고 처음부터 다시 한다."""
    user_id = uuid.UUID(payload["user_id"])
    for folder in _FOLDERS:
        context.storage.delete_folder(f"{folder}/{user_id}")
    session.execute(delete(User).where(User.id == user_id, User.status == "deleting"))


ACCOUNT_DELETE = JobHandler(run=_delete_account)


def resume_failed(session: Session) -> None:
    """정해진 횟수를 모두 실패한 탈퇴도 끝날 때까지 다시 넣는다. commit하지 않는다."""
    working = select(Job.subject_user_id).where(
        Job.job_type == JOB_TYPE, Job.status.in_(["queued", "running"])
    )
    left = session.scalars(
        select(User.id).where(User.status == "deleting", User.id.not_in(working))
    ).all()
    for user_id in left:
        enqueue(session, JOB_TYPE, {"user_id": str(user_id)}, user_id)
