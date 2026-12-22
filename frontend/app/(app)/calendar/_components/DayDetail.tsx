"use client";

import Link from "next/link";
import { useState } from "react";
import { Icon } from "../../../_components/Icon";
import { CatChip, ErrorText, Modal } from "../../../_components/ui";
import { remove, sendJson } from "../../../_lib/api";
import { activitySourceLabel, categories, fmtDate, hhmm, postHref, timeOfDayLabel, today } from "../../../_lib/format";
import type { Activity, Occurrence, Pet, Schedule } from "../../../_lib/types";
import { useAction } from "../../../_lib/useApi";
import { EditForm, type Target } from "./EditForm";

const statusText = { planned: "예정", done: "완료", skipped: "건너뜀" } as const;

type Props = {
  pet: Pet;
  date: string;
  focusId?: string;
  loading: boolean;
  activities: Activity[];
  occurrences: Occurrence[];
  /** 고친 뒤 달력을 다시 읽는다 */
  onChanged: () => Promise<void>;
};

/** 선택한 날짜의 활동·일정 상세. 일정 완료는 활동을 새로 만들지 않는다 (FR-067, API-030, 031, 071~074) */
export function DayDetail({ pet, date, focusId, loading, activities, occurrences, onChanged }: Props) {
  const base = `/pets/${pet.id}`;
  const [editing, setEditing] = useState<Target | null>(null);
  const [deleting, setDeleting] = useState<Target | null>(null);
  const [wholeSeries, setWholeSeries] = useState(false);
  const change = useAction();
  const deletion = useAction();

  const patch = (id: string, next: object) =>
    void change.run(async () => {
      await sendJson<Occurrence>("PATCH", `${base}/occurrences/${id}`, next);
      await onChanged();
    });

  const tools = (target: Target) => (
    <div className="row" style={{ flexWrap: "nowrap", gap: 0 }}>
      <button className="icon-btn" type="button" aria-label={`${target.item.title} 수정`} onClick={() => setEditing(target)}>
        <Icon name="pencil" size={16} />
      </button>
      <button
        className="icon-btn"
        type="button"
        aria-label={`${target.item.title} 삭제`}
        onClick={() => {
          deletion.clear();
          setWholeSeries(false);
          setDeleting(target);
        }}
      >
        <Icon name="trash" size={16} />
      </button>
    </div>
  );

  const deletePath = (target: Target) => {
    if (target.kind === "activity") return `${base}/activities/${target.item.id}`;
    return wholeSeries ? `${base}/schedules/${target.item.schedule_id}` : `${base}/occurrences/${target.item.id}`;
  };

  return (
    <section className="card">
      <div className="card-head">
        <h2>{fmtDate(date)}</h2>
        {date === today() && <span className="badge">오늘</span>}
      </div>
      <ErrorText>{change.error}</ErrorText>

      {activities.length + occurrences.length === 0 && <p className="muted small">{loading ? "불러오는 중이에요" : "이 날은 기록이나 일정이 없어요."}</p>}

      <ul className="list">
        {activities.map((a) => (
          <li key={a.id} className={`list-row${a.id === focusId ? " is-selected" : ""}`} style={{ alignItems: "flex-start" }}>
            <CatChip cat={a.activity_type} />
            <div className="grow stack" style={{ gap: 4 }}>
              <strong>{a.title}</strong>
              {a.description && <span className="small">{a.description}</span>}
              <span className="muted small">
                지난 활동 · {a.occurred_time ? hhmm(a.occurred_time) : a.time_of_day ? timeOfDayLabel[a.time_of_day] : "시간대 미입력"} · {activitySourceLabel[a.input_source]}
              </span>
              {a.feed_posts.map((p, i) => (
                <Link key={p.id} href={postHref(p.id)} className="link small">
                  피드 게시물 보기{a.feed_posts.length > 1 && ` ${i + 1}`}
                </Link>
              ))}
            </div>
            {tools({ kind: "activity", item: a })}
          </li>
        ))}
        {occurrences.map((s) => {
          const linked = s.activity;
          // 접종 일정은 병원 활동에 연결한다
          const kind = s.schedule_type === "vaccination" ? "vet" : s.schedule_type;
          const candidates = activities.filter((a) => a.activity_type === kind);
          return (
            <li key={s.id} className={`list-row${[s.id, s.schedule_id].includes(focusId ?? "") ? " is-selected" : ""}`} style={{ alignItems: "flex-start" }}>
              <CatChip cat={s.schedule_type} dashed />
              <div className="grow stack" style={{ gap: 6 }}>
                <strong>{s.title}</strong>
                <span className="muted small num">
                  일정 · {s.start_time ? hhmm(s.start_time) : "시간 미정"} · {statusText[s.status]}
                  {s.recurrence_text && ` · ${s.recurrence_text}`}
                  {s.schedule_type === "walk" && " · 알림 없음"}
                </span>
                {s.status === "done" &&
                  (linked ? (
                    <span className="small row">
                      <Icon name="link" size={14} /> {activities.find((a) => a.id === linked.id)?.title ?? categories[kind].label} 활동과 연결됨
                      <button className="btn btn-ghost btn-sm" type="button" disabled={change.busy} onClick={() => patch(s.id, { activity_id: null })}>
                        연결 해제
                      </button>
                    </span>
                  ) : candidates.length > 0 ? (
                    candidates.map((a) => (
                      <button key={a.id} className="btn btn-outline btn-sm" type="button" style={{ justifySelf: "start" }} disabled={change.busy} onClick={() => patch(s.id, { activity_id: a.id })}>
                        <Icon name="link" size={14} /> {a.title} 활동에 연결
                      </button>
                    ))
                  ) : (
                    <span className="help">완료로 표시해도 활동은 생기지 않아요. 다녀온 활동은 챗봇에 글로 남겨주세요.</span>
                  ))}
                <div className="row">
                  {s.status === "planned" ? (
                    <>
                      <button className="btn btn-secondary btn-sm" type="button" disabled={change.busy} onClick={() => patch(s.id, { status: "done" })}>
                        <Icon name="check" size={16} /> 완료로 표시
                      </button>
                      <button className="btn btn-ghost btn-sm" type="button" disabled={change.busy} onClick={() => patch(s.id, { status: "skipped" })}>
                        건너뛰기
                      </button>
                    </>
                  ) : (
                    <button className="btn btn-ghost btn-sm" type="button" disabled={change.busy} onClick={() => patch(s.id, { status: "planned" })}>
                      예정으로 되돌리기
                    </button>
                  )}
                </div>
              </div>
              {tools({ kind: "occurrence", item: s })}
            </li>
          );
        })}
      </ul>

      <p className="help" style={{ marginTop: "var(--space-3)" }}>
        일정 완료는 통계 횟수에 들어가지 않아요. 반복 일정은 회차마다 따로 표시하고, 지정한 날이 없는 달에는 말일로 잡아요. 산책 일정은 알림을 보내지 않아요.
      </p>

      {editing && (
        <Modal label="수정" onClose={() => setEditing(null)}>
          <h2>{editing.kind === "activity" ? "활동 수정" : "일정 수정"}</h2>
          <EditForm
            target={editing}
            onClose={() => setEditing(null)}
            onSave={async (request) => {
              await sendJson<Activity | Occurrence | Schedule>("PATCH", `${base}/${request.path}`, request.body);
              await onChanged();
            }}
          />
        </Modal>
      )}

      {deleting && (
        <Modal label="삭제 확인" alert onClose={() => setDeleting(null)}>
          <h2>{deleting.kind === "activity" ? "활동을 삭제할까요?" : "일정을 삭제할까요?"}</h2>
          <p className="muted">
            {deleting.kind === "activity"
              ? `${deleting.item.title} 기록이 캘린더와 통계에서 사라져요. 연결된 피드 게시물과 사진은 그대로 남아요.`
              : `${deleting.item.title} 일정과 예약된 알림이 사라져요.`}
          </p>
          {deleting.kind === "occurrence" && deleting.item.is_recurring && (
            <fieldset className="stack" style={{ gap: "var(--space-1)", border: 0, padding: 0, margin: 0 }}>
              <legend className="sr-only">삭제할 범위</legend>
              <label className="row small">
                <input type="radio" name="scope" checked={!wholeSeries} onChange={() => setWholeSeries(false)} /> 이번 회차만 삭제해요
              </label>
              <label className="row small">
                <input type="radio" name="scope" checked={wholeSeries} onChange={() => setWholeSeries(true)} /> 지난 회차까지 반복 일정 전체를 삭제해요
              </label>
            </fieldset>
          )}
          <ErrorText>{deletion.error}</ErrorText>
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button className="btn btn-ghost" type="button" onClick={() => setDeleting(null)}>
              취소
            </button>
            <button
              className="btn btn-danger is-filled"
              type="button"
              disabled={deletion.busy}
              onClick={() =>
                void deletion.run(async () => {
                  await remove(deletePath(deleting));
                  await onChanged();
                  setDeleting(null);
                })
              }
            >
              삭제하기
            </button>
          </div>
        </Modal>
      )}
    </section>
  );
}
