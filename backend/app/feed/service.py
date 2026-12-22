"""피드 게시물 저장."""

from collections.abc import Iterable

from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.feed.models import FeedPost, FeedPostTag

MAX_TAGS = 10
_TAG_LENGTH = 20


def add_ai_tags(session: Session, post: FeedPost, tags: Iterable[str]) -> None:
    """글에 나온 태그를 붙인다. 보호자가 피드에서 고치거나 지울 수 있다."""
    names = dict.fromkeys(tag.strip().lstrip("#") for tag in tags)
    kept = [name for name in names if 0 < len(name) <= _TAG_LENGTH][:MAX_TAGS]
    session.add_all(FeedPostTag(post_id=post.id, tag=name, origin="ai") for name in kept)


def link_activity(
    session: Session, post: FeedPost, activity: Activity, tags: Iterable[str]
) -> None:
    """사진 게시물을 먼저 저장한 뒤에 확인한 활동을 같은 게시물에 연결한다."""
    post.activity_id = activity.id
    post.activity_date = activity.occurred_on
    post.activity_date_source = activity.date_source
    session.flush()
    add_ai_tags(session, post, tags)


def add_text_post(
    session: Session, activity: Activity, content: str, tags: Iterable[str] = ()
) -> FeedPost:
    """사진 없이 글로 남긴 활동의 게시물. 활동과 같은 트랜잭션에서 저장한다."""
    post = FeedPost(
        user_id=activity.user_id,
        pet_id=activity.pet_id,
        activity_id=activity.id,
        content=content,
        activity_date=activity.occurred_on,
        activity_date_source=activity.date_source,
        created_by=activity.created_by,
        posted_at=activity.posted_at,
        source_message_id=activity.source_message_id,
        item_index=activity.item_index,
    )
    session.add(post)
    session.flush()
    add_ai_tags(session, post, tags)
    return post
