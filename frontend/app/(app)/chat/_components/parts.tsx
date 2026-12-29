"use client";

import Link from "next/link";
import { useState } from "react";
import { Icon } from "../../../_components/Icon";
import { ErrorText, Mascot } from "../../../_components/ui";
import { remove } from "../../../_lib/api";
import { calendarHref, fmtDate, postHref } from "../../../_lib/format";
import { usePet } from "../../../_lib/pet";
import type { Card, Ref } from "../../../_lib/types";
import { useAction } from "../../../_lib/useApi";

export function AiMessage({ children }: { children: React.ReactNode }) {
  return (
    <div className="msg msg-ai">
      <Mascot size={36} />
      <div className="bubble">{children}</div>
    </div>
  );
}

export function CardStatus({ state }: { state: "saved" | "draft" | "deleted" }) {
  if (state === "saved")
    return (
      <span className="badge badge-saved">
        <Icon name="check" size={12} /> 저장됨
      </span>
    );
  if (state === "draft")
    return (
      <span className="badge badge-proposal">
        <Icon name="pencil" size={12} /> 초안
      </span>
    );
  return <span className="badge">삭제됨</span>;
}

/** 저장한 기록을 보고 고치는 화면과, 카드에서 바로 지울 때 부르는 주소 */
function linksOf(target: Ref): { href: string; label: string; path: string | null; deleted: string } | null {
  switch (target.type) {
    case "activity":
      return {
        href: target.date ? calendarHref({ id: target.id, date: target.date }) : "/calendar",
        label: "캘린더에서 보기·수정",
        path: `activities/${target.id}`,
        deleted: "활동을 삭제했어요. 연결된 피드 게시물은 그대로 남아요.",
      };
    case "feed_post":
      return {
        href: postHref(target.id),
        label: "피드에서 보기·수정",
        path: `feed-posts/${target.id}?delete_activity=false`,
        deleted: "게시물을 삭제했어요. 연결된 활동은 그대로 남아요.",
      };
    case "weight":
      return { href: "/health", label: "건강관리에서 보기·수정", path: `weights/${target.id}`, deleted: "몸무게를 삭제했어요." };
    case "health_note":
      return { href: "/health", label: "건강관리에서 보기·수정", path: `health-notes/${target.id}`, deleted: "건강 메모를 삭제했어요." };
    case "medical_visit":
      return { href: "/health", label: "건강관리에서 보기·수정", path: null, deleted: "" }; // 활동도 지울지 물어야 해서 그 화면에서 지운다
    case "schedule":
      return {
        href: target.date ? calendarHref({ id: target.id, date: target.date }) : "/calendar",
        label: "캘린더에서 보기·수정",
        path: `schedules/${target.id}`,
        deleted: "일정과 예약된 알림을 삭제했어요.",
      };
    default:
      return null;
  }
}

const isDay = (value: string) => /^\d{4}-\d{2}-\d{2}$/.test(value);
const badgeText: Record<string, string> = { posting_default: "게시일 기본값" };

export function Details({ card }: { card: Card }) {
  if (card.details.length === 0) return null;
  return (
    <dl>
      {card.details.map((d) => (
        <div key={d.label} style={{ display: "contents" }}>
          <dt>{d.label}</dt>
          <dd style={{ gridColumn: "2 / -1" }}>
            {isDay(d.value) ? fmtDate(d.value, true) : d.value}
            {d.badge && <span className="badge">{badgeText[d.badge] ?? d.badge}</span>}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/**
 * 자동 저장 결과 카드 (FR-020, FR-045). 일반 기록은 승인 버튼 없이 저장하고,
 * 저장한 뒤 상세·수정·삭제로 갈 수 있게 한다.
 */
export function SavedCard({ card }: { card: Card }) {
  const pet = usePet();
  const [deleted, setDeleted] = useState(card.target_deleted);
  const [asking, setAsking] = useState(false);
  const { run, busy, error } = useAction();
  const links = card.target && linksOf(card.target);

  return (
    <div className={`proposal${deleted ? "" : " is-saved"}`} style={deleted ? { borderStyle: "solid", borderColor: "var(--color-border)" } : undefined}>
      <div className="row between">
        <strong>{card.title}</strong>
        <CardStatus state={deleted ? "deleted" : "saved"} />
      </div>
      {deleted ? (
        <p className="help">{asking ? links?.deleted : "삭제한 기록이에요."}</p>
      ) : (
        <>
          <Details card={card} />
          {card.body && <p className="help">{card.body}</p>}
          <ErrorText>{error}</ErrorText>
          {links && (
            <div className="row">
              <Link href={links.href} className="btn btn-outline btn-sm">
                {links.label}
              </Link>
              {links.path &&
                (asking ? (
                  <>
                    <button
                      className="btn btn-danger is-filled btn-sm"
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void run(async () => {
                          await remove(`/pets/${pet.id}/${links.path}`);
                          setDeleted(true);
                        })
                      }
                    >
                      삭제하기
                    </button>
                    <button className="btn btn-ghost btn-sm" type="button" onClick={() => setAsking(false)}>
                      취소
                    </button>
                  </>
                ) : (
                  <button className="btn btn-ghost btn-sm" type="button" onClick={() => setAsking(true)}>
                    삭제
                  </button>
                ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
