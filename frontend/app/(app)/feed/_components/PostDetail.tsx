"use client";

import Link from "next/link";
import { useState } from "react";
import { Icon } from "../../../_components/Icon";
import { CatChip, ErrorText, Tag } from "../../../_components/ui";
import { api, remove, sendJson } from "../../../_lib/api";
import { calendarHref, dayOf, fmtDate, shortDate } from "../../../_lib/format";
import { usePet } from "../../../_lib/pet";
import type { Activity, FeedPost, Photo } from "../../../_lib/types";
import { useAction, useApi, useList } from "../../../_lib/useApi";
import styles from "../feed.module.css";
import { PhotoCarousel } from "./PhotoCarousel";

export type View = "detail" | "edit" | "date" | "link" | "photo" | "delete";

type Props = {
  post: FeedPost;
  view: View;
  setView: (next: View) => void;
  onClose: () => void;
  /** 고친 게시물. 삭제했으면 null */
  onChanged: (next: FeedPost | null) => void;
};

/** 게시물 상세: 왼쪽에 사진, 오른쪽에 글과 기록 정보. 조회, 글·태그·날짜 수정, 활동 연결, 사진·게시물 삭제 (FR-029, FR-031~FR-034, FR-039, FR-040) */
export function PostDetail({ post, view, setView, onClose, onChanged }: Props) {
  const pet = usePet();
  const base = `/pets/${pet.id}`;
  const url = `${base}/feed-posts/${post.id}`;
  const [index, setIndex] = useState(0);
  const [text, setText] = useState("");
  const [tags, setTags] = useState("");
  const [date, setDate] = useState("");
  const [comment, setComment] = useState("");
  const [takenAt, setTakenAt] = useState("");
  const [removeActivity, setRemoveActivity] = useState(false);
  const [message, setMessage] = useState("");
  const { run, busy, error, clear } = useAction();

  const { data: activity } = useApi<Activity>(post.activity ? `${base}/activities/${post.activity.id}` : null);
  const recent = useList<Activity>(view === "link" ? `${base}/activities?limit=20` : null);
  const siblings = activity ? activity.feed_posts.filter((p) => p.id !== post.id) : [];
  const at = Math.min(index, Math.max(0, post.photos.length - 1));
  const photo = post.photos.at(at);
  const onlyPhoto = post.photos.length === 1 && !post.content; // 지우면 빈 게시물이 되는 경우

  const go = (next: View) => {
    clear();
    setMessage("");
    setView(next);
  };

  const done = (next: FeedPost, notice: string) => {
    onChanged(next);
    setMessage(notice);
    setView("detail");
  };

  const openEdit = () => {
    setText(post.content ?? "");
    setTags(post.tags.join(", "));
    setDate(post.activity_date);
    setComment(photo?.comment ?? "");
    setTakenAt(photo?.taken_on ?? "");
    go("edit");
  };

  /** withActivity: 연결된 활동의 날짜도 함께 바꿀지. 묻지 않아도 되면 null */
  const save = (withActivity: boolean | null) =>
    run(async () => {
      if (photo && ((photo.comment ?? "") !== comment.trim() || (photo.taken_on ?? "") !== takenAt))
        await sendJson<Photo>("PATCH", `${base}/photos/${photo.id}`, { comment: comment.trim() || null, taken_on: takenAt || null });
      const next = await sendJson<FeedPost>("PATCH", url, {
        content: text.trim() || null,
        tags: tags
          .split(",")
          .map((t) => t.trim().replace(/^#/, ""))
          .filter(Boolean),
        ...(date !== post.activity_date && { activity_date: date }),
        ...(withActivity !== null && { update_linked_activity: withActivity }),
      });
      done(
        next,
        withActivity
          ? "게시물과 활동 날짜를 함께 바꿨어요. 캘린더와 통계에도 반영했어요."
          : withActivity === false
            ? "게시물 날짜만 바꿨어요. 활동 날짜는 그대로예요."
            : "수정했어요.",
      );
    });

  const removePost = () =>
    run(async () => {
      await remove(post.activity ? `${url}?delete_activity=${removeActivity}` : url);
      onChanged(null);
      onClose();
    });

  const canSave = text.trim() !== "" || post.photos.length > 0;

  return (
    <>
      {photo ? (
        <PhotoCarousel photos={post.photos} index={at} onIndex={setIndex} locked={view !== "detail"} />
      ) : (
        <div className={styles.stage}>
          <p className={styles.stageNote}>{post.content}</p>
        </div>
      )}
      <div className={styles.panel}>
        <div className={styles.panelHead}>
          <div className={styles.panelTitle}>
            <h2>{view === "edit" || view === "date" ? "게시물 수정" : pet.name}</h2>
            <p className="muted small num">{fmtDate(post.activity_date, true)}</p>
          </div>
          <button className="icon-btn" type="button" aria-label="닫기" onClick={onClose}>
            <Icon name="x" />
          </button>
        </div>

        <div className={styles.panelBody}>
          <ErrorText>{error}</ErrorText>
          {message && view === "detail" && (
            <div className="notice" role="status">
              <Icon name="check" />
              <span>{message}</span>
            </div>
          )}

          {view === "edit" && (
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault();
                if (!canSave) return;
                if (date !== post.activity_date && post.activity) setView("date");
                else void save(null);
              }}
            >
              <div className="field">
                <label htmlFor="post-text">기록 {photo ? "(선택)" : "(필수)"}</label>
                <textarea
                  id="post-text"
                  className="input"
                  rows={3}
                  style={{ padding: "var(--space-3) var(--space-4)", resize: "vertical" }}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  placeholder="어디서 무엇을 했나요?"
                />
                {!canSave && (
                  <span className="help is-error" role="alert">
                    사진이 없는 게시물에는 글이 있어야 해요.
                  </span>
                )}
              </div>
              <div className="field">
                <label htmlFor="post-tags">태그 (선택, 쉼표로 구분)</label>
                <input id="post-tags" className="input" value={tags} onChange={(e) => setTags(e.target.value)} placeholder="공원, 낮잠" />
                <span className="help">태그를 바꿔도 활동 횟수는 바뀌지 않아요.</span>
              </div>
              <div className="field">
                <label htmlFor="post-date">활동일</label>
                <input id="post-date" className="input" type="date" required value={date} onChange={(e) => setDate(e.target.value)} />
              </div>
              {photo && (
                <div className="field">
                  <label htmlFor="post-comment">{post.photos.length > 1 ? `${at + 1}번째 사진 설명 (선택)` : "사진 설명 (선택)"}</label>
                  <input id="post-comment" className="input" maxLength={500} value={comment} onChange={(e) => setComment(e.target.value)} />
                </div>
              )}
              {photo && (
                <div className="field">
                  <label htmlFor="post-taken">
                    {post.photos.length > 1 ? `${at + 1}번째 사진 촬영일 (선택)` : "촬영일 (선택)"}
                  </label>
                  <input id="post-taken" className="input" type="date" value={takenAt} onChange={(e) => setTakenAt(e.target.value)} />
                  <span className="help">참고용이에요. 바꿔도 활동일은 그대로예요.</span>
                </div>
              )}
              <div className="row">
                <button className="btn btn-primary" type="submit" disabled={!canSave || busy}>
                  저장하기
                </button>
                <button className="btn btn-ghost" type="button" onClick={() => go("detail")}>
                  취소
                </button>
              </div>
            </form>
          )}

          {view === "date" && activity && (
            <div className="notice is-warm">
              <Icon name="info" />
              <div className="stack" style={{ gap: "var(--space-2)" }}>
                <span>
                  게시물 날짜를 <b>{fmtDate(date)}</b>로 바꿔요. 연결된 <b>{activity.title}</b> 활동의 날짜도 함께 바꿀까요? 함께 바꾸면 캘린더와 통계에도 반영돼요.
                  {siblings.length > 0 && ` 이 활동에 연결된 다른 게시물 ${siblings.length}개의 날짜는 그대로예요.`}
                </span>
                <div className="row">
                  <button className="btn btn-primary btn-sm" type="button" disabled={busy} onClick={() => void save(true)}>
                    활동 날짜도 변경
                  </button>
                  <button className="btn btn-outline btn-sm" type="button" disabled={busy} onClick={() => void save(false)}>
                    게시물만 변경
                  </button>
                  <button className="btn btn-ghost btn-sm" type="button" onClick={() => setView("edit")}>
                    이전
                  </button>
                </div>
              </div>
            </div>
          )}

          {view === "link" && (
            <div className="stack" style={{ gap: "var(--space-2)" }}>
              <strong>연결할 활동을 골라주세요</strong>
              <ul className="list" style={{ maxHeight: 260, overflowY: "auto" }}>
                {recent.items?.map((a) => (
                  <li key={a.id} className="list-row">
                    <CatChip cat={a.activity_type} />
                    <span className="grow ellipsis small">
                      {shortDate(a.occurred_on)} {a.title}
                    </span>
                    <button
                      className="btn btn-outline btn-sm"
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void run(async () => done(await sendJson<FeedPost>("PUT", `${url}/activity`, { activity_id: a.id }), `${a.title}에 연결했어요. 활동 횟수는 늘어나지 않아요.`))
                      }
                    >
                      연결
                    </button>
                  </li>
                ))}
                {recent.items?.length === 0 && <li className="muted small">연결할 활동이 없어요.</li>}
                {recent.hasMore && (
                  <li>
                    <button className="btn btn-ghost btn-sm" type="button" disabled={recent.loadingMore} onClick={() => void recent.more()}>
                      이전 활동 더 보기
                    </button>
                  </li>
                )}
              </ul>
              <button className="btn btn-ghost btn-sm" type="button" style={{ justifySelf: "start" }} onClick={() => go("detail")}>
                취소
              </button>
            </div>
          )}

          {(view === "detail" || view === "photo" || view === "delete") && (
            <>
              {/* 글만 있는 게시물은 왼쪽 종이에 이미 글이 보인다 */}
              {photo && (post.content ? <p className={styles.text}>{post.content}</p> : <p className="muted small">설명 없이 올린 사진이에요. 장소나 한 일을 적어두면 나중에 찾기 쉬워요.</p>)}
              {photo?.comment && <p className="small">사진 설명: {photo.comment}</p>}
              {post.tags.length > 0 && (
                <div className="row">
                  {post.tags.map((t) => (
                    <Tag key={t}>{t}</Tag>
                  ))}
                </div>
              )}
              <div className="card stack" style={{ background: "var(--color-surface-muted)", gap: "var(--space-2)" }}>
                <div className="row between small">
                  <span className="muted">활동일</span>
                  <span className="row" style={{ gap: 6 }}>
                    {fmtDate(post.activity_date, true)}
                    <span className="badge">{post.activity_date_source === "posting_default" ? "게시일 기본값" : "직접 지정"}</span>
                  </span>
                </div>
                {photo && (
                  <div className="row between small">
                    <span className="muted">{post.photos.length > 1 ? "이 사진의 촬영일" : "촬영일"} (참고값)</span>
                    {photo.taken_on ? (
                      <span className="row" style={{ gap: 6 }}>
                        {fmtDate(photo.taken_on, true)}
                        <span className="badge">{photo.taken_source === "user" ? "직접 입력" : "사진 정보"}</span>
                      </span>
                    ) : (
                      <span className="muted">확인 안 됨</span>
                    )}
                  </div>
                )}
                <div className="row between small">
                  <span className="muted">게시일</span>
                  <span>{fmtDate(dayOf(post.posted_at), true)}</span>
                </div>
                <div className="row between small">
                  <span className="muted">연결된 활동</span>
                  {activity ? (
                    <span className="row" style={{ gap: 4 }}>
                      <Link href={calendarHref({ id: activity.id, date: activity.occurred_on })} aria-label={`${activity.title} 캘린더에서 보기`}>
                        <CatChip cat={activity.activity_type} label={activity.title} />
                      </Link>
                      <button className="btn btn-ghost btn-sm" type="button" disabled={busy} onClick={() => void run(async () => {
                        await remove(`${url}/activity`);
                        done({ ...post, activity: null }, "활동과의 연결만 풀었어요. 활동 기록은 그대로 남아요.");
                      })}>
                        연결 해제
                      </button>
                    </span>
                  ) : post.activity ? (
                    <span className="muted">불러오는 중</span>
                  ) : (
                    <button className="btn btn-ghost btn-sm" type="button" onClick={() => go("link")}>
                      <Icon name="link" size={14} /> 기존 활동에 연결
                    </button>
                  )}
                </div>
                {siblings.length > 0 && <p className="help">같은 활동에 연결된 게시물이 {siblings.length}개 더 있어요. 활동은 1회로 세요.</p>}
              </div>
            </>
          )}

          {view === "photo" && (
            <div className="notice">
              <Icon name="info" />
              <div className="stack" style={{ gap: "var(--space-2)" }}>
                <span>
                  {at + 1}번째 사진을 삭제할까요? 게시물의 글{post.photos.length > 1 && "과 다른 사진"}은 남아요.{activity && ` 연결된 ${activity.title} 활동과 횟수도 그대로예요.`}
                </span>
                <div className="row">
                  <button
                    className="btn btn-danger is-filled btn-sm"
                    type="button"
                    disabled={busy}
                    onClick={() =>
                      void run(async () => {
                        if (!photo) return;
                        await remove(`${base}/photos/${photo.id}`);
                        done(await api<FeedPost>(url), "사진 1장을 삭제했어요.");
                        setIndex(Math.max(0, at - 1));
                      })
                    }
                  >
                    사진 삭제하기
                  </button>
                  <button className="btn btn-ghost btn-sm" type="button" onClick={() => go("detail")}>
                    취소
                  </button>
                </div>
              </div>
            </div>
          )}

          {view === "delete" && (
            <div className="notice">
              <Icon name="info" />
              <div className="stack" style={{ gap: "var(--space-2)" }}>
                <span>
                  이 게시물{photo && `과 사진 ${post.photos.length}장`}을 삭제할까요? 다른 게시물과 건강 기록은 그대로 남아요. 이미 내려받은 앨범 파일은 지울 수 없어요.
                </span>
                {activity && (
                  <fieldset className="stack" style={{ gap: "var(--space-1)", border: 0, padding: 0, margin: 0 }}>
                    <legend className="small" style={{ fontWeight: 700 }}>
                      연결된 {activity.title} 활동은 어떻게 할까요?
                    </legend>
                    <label className="row small" style={{ flexWrap: "nowrap" }}>
                      <input type="radio" name="activity" checked={!removeActivity} onChange={() => setRemoveActivity(false)} />
                      <span>활동은 남겨요 (캘린더·통계 그대로)</span>
                    </label>
                    <label className="row small" style={{ flexWrap: "nowrap" }}>
                      <input type="radio" name="activity" checked={removeActivity} onChange={() => setRemoveActivity(true)} />
                      <span>
                        활동도 삭제해요 (캘린더·통계에서 1회 빠짐)
                        {siblings.length > 0 && ` · 다른 게시물 ${siblings.length}개는 연결만 풀려요`}
                      </span>
                    </label>
                  </fieldset>
                )}
                <div className="row">
                  <button className="btn btn-danger is-filled btn-sm" type="button" disabled={busy} onClick={() => void removePost()}>
                    삭제하기
                  </button>
                  <button className="btn btn-ghost btn-sm" type="button" onClick={() => go("detail")}>
                    취소
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>

        {view === "detail" && (
          <div className={styles.panelFoot}>
            <button className="btn btn-secondary btn-sm" type="button" onClick={openEdit}>
              <Icon name="pencil" size={16} /> 수정하기
            </button>
            {photo && !onlyPhoto && (
              <button className="btn btn-outline btn-sm" type="button" onClick={() => go("photo")}>
                이 사진 삭제
              </button>
            )}
            <button
              className="btn btn-danger btn-sm"
              type="button"
              onClick={() => {
                setRemoveActivity(false);
                go("delete");
              }}
            >
              <Icon name="trash" size={16} /> 게시물 삭제
            </button>
          </div>
        )}
      </div>
    </>
  );
}
