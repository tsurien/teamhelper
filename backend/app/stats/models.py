"""주간·월간 리포트에 덧붙인 한마디. 숫자는 저장하지 않고 볼 때마다 기록에서 센다."""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base
from app.core.ids import uuid7


class StatsReport(Base):
    __tablename__ = "stats_reports"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="pk_stats_reports"),
        UniqueConstraint("pet_id", "period", "start_date", name="uq_stats_reports_period"),
        CheckConstraint("period IN ('week', 'month')", name="ck_stats_reports_period"),
        ForeignKeyConstraint(
            ["pet_id"], ["pets.id"], name="fk_stats_reports_pet_id", ondelete="CASCADE"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, default=uuid7)
    pet_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    period: Mapped[str] = mapped_column(String(10))
    start_date: Mapped[date] = mapped_column(Date)
    # 어떤 기록으로 쓴 한마디인지. 기록을 고치면 값이 달라져 다시 쓴다.
    facts_key: Mapped[str | None] = mapped_column(String(64))
    # NULL이면 쓰는 중, 빈 글이면 AI를 쓰지 못해 정해진 문장을 보여 준다.
    line: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
