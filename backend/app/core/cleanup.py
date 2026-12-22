"""보관 기간이 지난 행을 지운다 (DB 설계서 10.3)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, delete
from sqlalchemy.orm import Session

from app.albums.service import delete_abandoned
from app.auth.models import AuthSession, EmailVerification
from app.auth.withdrawal import resume_failed
from app.core.models import AiUsageLog, IdempotencyKey, Job
from app.feed.models import UploadBatch
from app.health.models import TempDocument
from app.notifications.models import Notification, OutboundEmail


def delete_old_rows(engine: Engine, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    week, month, quarter = (now - timedelta(days=days) for days in (7, 30, 90))
    with Session(engine) as session:
        for statement in (
            delete(Notification).where(Notification.created_at < month),
            delete(OutboundEmail).where(
                OutboundEmail.created_at < month, OutboundEmail.status != "pending"
            ),
            delete(AuthSession).where(AuthSession.expires_at < month),
            delete(EmailVerification).where(EmailVerification.expires_at < month),
            delete(IdempotencyKey).where(IdempotencyKey.expires_at < now),
            delete(TempDocument).where(TempDocument.disposed_at < week),
            delete(UploadBatch).where(
                UploadBatch.status.in_(["completed", "cancelled"]),
                UploadBatch.updated_at < quarter,
            ),
            delete(Job).where(
                Job.status.in_(["succeeded", "failed"]),
                Job.updated_at < quarter,
                Job.job_type != "account_delete",
            ),
            delete(AiUsageLog).where(AiUsageLog.created_at < quarter),
        ):
            session.execute(statement)
        delete_abandoned(session, now)
        resume_failed(session)
        session.commit()
