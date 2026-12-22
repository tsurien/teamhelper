"""upload_batches.proposal에 두는 값 (DB 설계서 6.2). 저장하거나 취소하면 지운다.

설계서의 groups에 활동일 출처와 activity_key를 더했고, 사진을 기다리는 동안 글에서 확인한
활동을 activities에 잠시 둔다.
"""

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.ai.schemas import ExtractedActivity
from app.core.schemas import ActivityType
from app.feed.models import UploadBatch


class SpokenActivity(ExtractedActivity):
    # 어느 사진 그룹의 활동인지 정해졌는지. 끝까지 못 정하면 글 게시물로 저장한다.
    in_group: bool = False


class ProposalGroup(BaseModel):
    group_no: int
    label: str
    photo_ids: list[uuid.UUID]
    content: str | None
    activity_type: ActivityType | None
    activity_key: str | None
    activity_date: date
    activity_date_source: Literal["user", "posting_default"]
    uncertain: bool


class Proposal(BaseModel):
    groups: list[ProposalGroup] = Field(default_factory=list)
    activities: list[SpokenActivity] = Field(default_factory=list)


def read_proposal(batch: UploadBatch) -> Proposal:
    return Proposal.model_validate(batch.proposal or {})


def write_proposal(batch: UploadBatch, proposal: Proposal) -> None:
    batch.proposal = proposal.model_dump(mode="json")


def place_spoken(proposal: Proposal) -> None:
    """글에서 말한 활동을 활동이 비어 있는 사진 그룹에 연결한다.

    사진을 나눈 AI가 활동을 못 찾아도, 한 번에 보낸 사진과 글이 게시물 두 개로 갈라지지 않는다.
    """
    only_one = len(proposal.groups) == 1
    waiting = [item for item in proposal.activities if not item.in_group]
    for item in sorted(waiting, key=lambda item: item.activity_type == "other"):
        # 그룹이 여럿이면 글이 있는 그룹에만 제안한다. 보호자가 확인하면서 바꿀 수 있다.
        group = next(
            (
                group
                for group in proposal.groups
                if group.activity_type is None and (only_one or group.content)
            ),
            None,
        )
        if group:
            item.in_group = True
            group.activity_type = item.activity_type
            group.activity_key = f"g{group.group_no}"
            if item.occurred_on:
                group.activity_date, group.activity_date_source = item.occurred_on, "user"
        elif only_one and item.activity_type == "other":
            item.in_group = True  # 전체 글이 이미 사진 게시물에 있다.
