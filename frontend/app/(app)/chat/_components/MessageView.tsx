"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Icon } from "../../../_components/Icon";
import { Polaroid } from "../../../_components/ui";
import { api } from "../../../_lib/api";
import { fmtDate, postHref, timeOf } from "../../../_lib/format";
import { usePet } from "../../../_lib/pet";
import type { Card, FeedPost, Message, Source } from "../../../_lib/types";
import { AiMessage, Details, SavedCard } from "./parts";
import { PhotoReview } from "./PhotoReview";

type Props = {
  message: Message;
  /** 마지막 답변의 버튼만 누를 수 있다 */
  isLast: boolean;
  busy: boolean;
  onAction: (actionId: string) => void;
  /** 이어 묻기 버튼. 버튼에 담긴 말을 그대로 보낸다 */
  onAsk: (text: string) => void;
  /** 사진 저장이 끝나 새 답변이 생겼을 때 */
  onRefresh: () => void;
};

export function UserMessage({ time, voice, photos, children }: { time?: string; voice?: boolean; photos: { id: string; src: string }[]; children?: React.ReactNode }) {
  return (
    <div className="msg msg-user">
      {time && <span className="msg-time">{time}</span>}
      <div className="stack" style={{ gap: 6, justifyItems: "end" }}>
        {voice && (
          <span className="badge">
            <Icon name="mic" size={12} /> 음성 전사문 확인 후 보냄
          </span>
        )}
        {photos.length > 0 && (
          <div className="msg-photos">
            {photos.map((p, i) => (
              <div key={p.id} style={{ transform: `rotate(${i % 2 ? 2 : -3}deg)` }}>
                <Polaroid src={p.src} alt={`보낸 사진 ${i + 1}`} />
              </div>
            ))}
          </div>
        )}
        {children && <div className="bubble">{children}</div>}
      </div>
    </div>
  );
}

export function MessageView({ message, isLast, busy, onAction, onAsk, onRefresh }: Props) {
  const pet = usePet();
  if (message.role === "user")
    return (
      <UserMessage
        time={timeOf(message.created_at)}
        voice={message.input_source === "voice"}
        photos={message.photo_ids.map((id) => ({ id, src: `/api/v1/pets/${pet.id}/photos/${id}/image?size=thumbnail` }))}
      >
        {message.content}
      </UserMessage>
    );

  if (message.cards.length === 0) return <AiMessage>{message.content}</AiMessage>;
  return (
    <>
      {message.opening && <AiMessage>{message.opening}</AiMessage>}
      {message.cards.map((card, i) => (
        <CardView key={i} card={card} sources={message.sources} canPress={isLast && !busy} onAction={onAction} onAsk={onAsk} onRefresh={onRefresh} />
      ))}
    </>
  );
}

function CardView({
  card,
  sources,
  canPress,
  onAction,
  onAsk,
  onRefresh,
}: {
  card: Card;
  sources: Source[];
  canPress: boolean;
  onAction: (actionId: string) => void;
  onAsk: (text: string) => void;
  onRefresh: () => void;
}) {
  if (card.kind === "saved") return <SavedCard card={card} />;
  if (card.kind === "photo_review" && card.photo_upload_id) return <PhotoReview uploadId={card.photo_upload_id} onDone={onRefresh} />;
  if (card.kind === "search_results") return <SearchResults card={card} />;
  if (card.kind === "warning")
    return (
      <div className="notice is-danger" role="alert">
        <Icon name="alert" />
        <div className="stack" style={{ gap: "var(--space-2)" }}>
          <strong>{card.title}</strong>
          {card.details[0] && (
            <span>
              {card.details[0].label}: {card.details[0].value}
            </span>
          )}
          {card.body && <span>{card.body}</span>}
          <Sources sources={sources} />
        </div>
      </div>
    );

  return (
    <AiMessage>
      {card.title}
      {card.body && `\n${card.body}`}
      {card.kind === "answer" && <Sources sources={sources} />}
      {card.kind === "answer" && sources.length > 0 && <span className="help">일반 정보예요. 정확한 진단은 수의사와 상담하세요.</span>}
      {card.actions.length > 0 && (
        <span className="row" style={{ marginTop: "var(--space-2)" }}>
          {card.actions.map((action) =>
            action.id === "open_album" ? (
              <Link key={action.id} href="/feed/album" className="btn btn-primary btn-sm">
                {action.label}
              </Link>
            ) : (
              <button key={action.id} className="btn btn-outline btn-sm" type="button" disabled={!canPress} onClick={() => (action.id.startsWith("ask:") ? onAsk(action.id.slice(4)) : onAction(action.id))}>
                {action.label}
              </button>
            ),
          )}
        </span>
      )}
    </AiMessage>
  );
}

/** 답변의 근거. 여러 자료가 있으면 모두 보여준다 (NFR-021) */
function Sources({ sources }: { sources: Source[] }) {
  if (sources.length === 0) return null;
  return (
    <span className="sources">
      {sources.map((s) => (
        <a key={s.title + s.source_url} className="source-chip" href={s.source_url} target="_blank" rel="noreferrer">
          <Icon name="file" size={12} /> {s.source_org} · {s.title} · 기준일 {s.source_updated_on.replaceAll("-", ".")}
        </a>
      ))}
    </span>
  );
}

/** 대화 속 사진 검색 결과 (FR-041) */
function SearchResults({ card }: { card: Card }) {
  const pet = usePet();
  const [posts, setPosts] = useState<FeedPost[] | null>(null);
  const ids = card.post_ids.join(",");

  useEffect(() => {
    let current = true;
    // 그사이 삭제한 게시물은 빼고 보여준다
    void Promise.all((ids ? ids.split(",") : []).map((id) => api<FeedPost>(`/pets/${pet.id}/feed-posts/${id}`).catch(() => null))).then(
      (found) => current && setPosts(found.filter((p) => p !== null)),
    );
    return () => {
      current = false;
    };
  }, [ids, pet.id]);

  return (
    <div className="proposal is-saved" style={{ borderColor: "var(--color-border)" }}>
      <strong>{card.title}</strong>
      <Details card={card} />
      {card.post_ids.length > 0 && !posts && <p className="muted small">기록을 불러오는 중이에요</p>}
      {posts && posts.length > 0 && (
        <div className="result-photos">
          {posts.map((p) => (
            <Link key={p.id} href={postHref(p.id)} aria-label={`${fmtDate(p.activity_date, true)} ${p.content ?? "설명 없는"} 게시물 보기`}>
              {p.photos[0] ? (
                <Polaroid src={p.photos[0].thumbnail_url} alt="" caption={p.activity_date.replaceAll("-", ".")} />
              ) : (
                <span className="small">
                  {p.activity_date.replaceAll("-", ".")}
                  <br />
                  {p.content}
                </span>
              )}
            </Link>
          ))}
        </div>
      )}
      {card.body && <p className="help">{card.body}</p>}
    </div>
  );
}
