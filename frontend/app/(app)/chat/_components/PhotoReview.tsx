"use client";

import { useEffect, useRef, useState } from "react";
import { ErrorText, PhotoThumb } from "../../../_components/ui";
import { api, remove, sendJson } from "../../../_lib/api";
import { activityTypes, categories, today } from "../../../_lib/format";
import { usePet } from "../../../_lib/pet";
import type { FeedPost, Page, PhotoGroup, PhotoGroupInput, PhotoUpload } from "../../../_lib/types";
import { useAction } from "../../../_lib/useApi";
import { AiMessage, CardStatus } from "./parts";
import styles from "./photo-group.module.css";

const POLL_MS = 1200;

/** 사진 검수 진행 상황 → 상황이 섞였으면 그룹 확인·수정 → 저장 (FR-024, FR-035, FR-036, FR-043, API-033~036) */
export function PhotoReview({ uploadId, onDone }: { uploadId: string; onDone: () => void }) {
  const pet = usePet();
  const url = `/pets/${pet.id}/photo-uploads/${uploadId}`;
  const [upload, setUpload] = useState<PhotoUpload | null>(null);
  const [gone, setGone] = useState(false);
  const [tooLate, setTooLate] = useState(false); // 취소하기 전에 저장이 끝났다
  const wasReviewing = useRef(false);
  const done = useRef(onDone);
  done.current = onDone;
  const reviewing = !upload || upload.status === "reviewing";

  useEffect(() => {
    if (!reviewing || gone) return;
    let timer: ReturnType<typeof setTimeout>;
    let current = true;
    const poll = async () => {
      try {
        const next = await api<PhotoUpload>(url);
        if (!current) return;
        setUpload(next);
        if (next.status === "reviewing") wasReviewing.current = true;
        // 상황이 하나로 분명하면 확인 없이 저장하고 새 답변이 온다
        else if (next.status === "completed" && wasReviewing.current) done.current();
      } catch {
        if (current && !wasReviewing.current) setGone(true); // 확인하지 않아 지워진 사진
      }
      if (current) timer = setTimeout(() => void poll(), POLL_MS);
    };
    void poll();
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [reviewing, gone, url]);

  if (gone) return <AiMessage>이 사진은 확인하지 않아 지워졌어요.</AiMessage>;
  if (!upload) return <AiMessage>사진을 확인하고 있어요…</AiMessage>;
  if (upload.status === "reviewing")
    return (
      <AiMessage>
        <span role="status">
          크럼비가 사진을 확인하고 있어요… {upload.reviewed_count} / {upload.photos.length}장
        </span>
      </AiMessage>
    );
  if (upload.status === "cancelled") return <AiMessage>저장하지 않았어요. 올린 사진도 남기지 않았어요.</AiMessage>;
  if (upload.status === "completed" && tooLate)
    return <AiMessage>이미 저장이 끝나 취소하지 못했어요. 필요 없는 기록은 피드에서 삭제할 수 있어요.</AiMessage>;
  if (upload.status === "completed") return <AiMessage>사진 {upload.photos.length}장을 확인했어요.</AiMessage>;
  return (
    <>
      <AiMessage>
        {upload.groups.length > 1
          ? `서로 다른 상황 같아서 ${upload.groups.length}개로 나눠봤어요. 맞는지 확인해 주세요.`
          : "사진이 어떤 상황인지 확실하지 않아요. 맞는지 확인해 주세요."}
      </AiMessage>
      <GroupBoard
        upload={upload}
        onSave={async (groups, key) => {
          await sendJson<Page<FeedPost>>("POST", `${url}/confirmation`, { groups }, key);
          setUpload({ ...upload, status: "completed" });
          onDone();
        }}
        onCancel={async () => {
          try {
            await remove(url);
            setUpload({ ...upload, status: "cancelled" });
          } catch (error) {
            // 그사이 저장이 끝났으면 취소됐다고 하지 않는다
            const latest = await api<PhotoUpload>(url).catch(() => null);
            if (latest?.status !== "completed") throw error;
            setTooLate(true);
            setUpload(latest);
          }
        }}
      />
    </>
  );
}

type Group = Omit<PhotoGroup, "label"> & { id: string };

function GroupBoard({
  upload,
  onSave,
  onCancel,
}: {
  upload: PhotoUpload;
  onSave: (groups: PhotoGroupInput[], key: string) => Promise<void>;
  onCancel: () => Promise<void>;
}) {
  const [groups, setGroups] = useState<Group[]>(() => upload.groups.map((g) => ({ ...g, id: g.photo_ids[0] })));
  const [picked, setPicked] = useState<string[]>([]);
  const { run, busy, error } = useAction();
  const order = upload.photos.map((p) => p.id);
  const photoOf = (id: string) => upload.photos.find((p) => p.id === id);
  const uncertain = (id: string, group: Group) => group.uncertain || photoOf(id)?.review_status !== "passed";

  /** 고른 사진을 target으로 옮긴다. target이 새 그룹이면 추가하고, 사진이 남지 않은 그룹은 없앤다 */
  const move = (target: Group) => {
    setGroups((xs) => {
      const all = xs.some((g) => g.id === target.id) ? xs : [...xs, target];
      return all
        .map((g) => ({ ...g, photo_ids: order.filter((id) => (picked.includes(id) ? g.id === target.id : g.photo_ids.includes(id))) }))
        .filter((g) => g.photo_ids.length > 0);
    });
    setPicked([]);
  };

  const merge = () => {
    setGroups((xs) => {
      const main = xs.find((g) => g.activity_type) ?? xs[0];
      return [{ ...main, content: xs.map((g) => g.content).filter(Boolean).join(" ") || null, photo_ids: order }];
    });
    setPicked([]);
  };

  const patch = (id: string, next: Partial<Group>) => setGroups((xs) => xs.map((g) => (g.id === id ? { ...g, ...next } : g)));

  const save = () =>
    run(() =>
      onSave(
        groups.map(({ photo_ids, content, activity_type, activity_key, activity_date }) => ({
          photo_ids,
          content: content?.trim() || null,
          activity_type,
          activity_key: activity_type ? activity_key : null,
          activity_date,
        })),
        crypto.randomUUID(),
      ),
    );

  return (
    <div className={`proposal ${styles.board}`}>
      <div className="row between">
        <strong>상황 {groups.length}개</strong>
        <CardStatus state="draft" />
      </div>
      <p className="help">사진을 눌러 고른 뒤 다른 상황으로 옮기거나 따로 나눌 수 있어요.</p>
      {groups.map((g, i) => (
        <section key={g.id} className={styles.group} aria-label={`상황 ${i + 1}`}>
          <div className="row between">
            <strong className="num">
              상황 {i + 1} · {g.photo_ids.length}장
            </strong>
            {picked.some((id) => !g.photo_ids.includes(id)) && (
              <button className="btn btn-outline btn-sm" type="button" onClick={() => move(g)}>
                고른 사진을 여기로
              </button>
            )}
          </div>
          <div className={styles.photos}>
            {g.photo_ids.map((id) => {
              const number = order.indexOf(id) + 1;
              const check = uncertain(id, g);
              return (
                <button
                  key={id}
                  type="button"
                  className={styles.photo}
                  aria-pressed={picked.includes(id)}
                  aria-label={`${number}번 사진${check ? ", 확인 필요" : ""}`}
                  onClick={() => setPicked((xs) => (xs.includes(id) ? xs.filter((x) => x !== id) : [...xs, id]))}
                >
                  <PhotoThumb src={photoOf(id)?.thumbnail_url ?? ""} alt="" />
                  <span className="tiny num">
                    {number}번{check && " 확인 필요"}
                  </span>
                </button>
              );
            })}
          </div>
          <div className="field">
            <label htmlFor={`group-text-${g.id}`}>설명 (선택)</label>
            <input id={`group-text-${g.id}`} className="input" maxLength={2000} value={g.content ?? ""} onChange={(e) => patch(g.id, { content: e.target.value })} />
          </div>
          <div className="chip-row" role="group" aria-label={`상황 ${i + 1} 활동`}>
            {[...activityTypes, null].map((t) => (
              <button
                key={t ?? "none"}
                type="button"
                className={`chip${g.activity_type === t ? " is-on" : ""}`}
                aria-pressed={g.activity_type === t}
                onClick={() => patch(g.id, { activity_type: t, activity_key: null })}
              >
                {t ? categories[t].label : "활동 없음"}
              </button>
            ))}
          </div>
          <div className="field">
            <label htmlFor={`group-date-${g.id}`}>활동일</label>
            <input
              id={`group-date-${g.id}`}
              className="input"
              type="date"
              max={today()}
              value={g.activity_date}
              onChange={(e) => e.target.value && patch(g.id, { activity_date: e.target.value, activity_key: null })}
            />
          </div>
        </section>
      ))}
      <div className="row">
        <button
          className="btn btn-secondary btn-sm"
          type="button"
          disabled={picked.length === 0 || picked.length === order.length}
          onClick={() => move({ id: `new-${crypto.randomUUID()}`, photo_ids: [], content: null, activity_type: null, activity_key: null, activity_date: today(), uncertain: false })}
        >
          고른 사진 {picked.length}장 따로 나누기
        </button>
        <button className="btn btn-secondary btn-sm" type="button" disabled={groups.length < 2} onClick={merge}>
          모두 하나로 합치기
        </button>
      </div>
      <ErrorText>{error}</ErrorText>
      <div className="row">
        <button className="btn btn-primary btn-sm" type="button" disabled={busy} onClick={() => void save()}>
          이대로 저장하기
        </button>
        <button className="btn btn-ghost btn-sm" type="button" disabled={busy} onClick={() => void run(onCancel)}>
          저장 안 함
        </button>
      </div>
      <p className="help">확인하기 전에는 게시물도 활동도 저장하지 않아요. 사진이 여러 장이어도 활동은 상황마다 1회로 세요. 7일 안에 확인하지 않으면 사진을 지워요.</p>
    </div>
  );
}
