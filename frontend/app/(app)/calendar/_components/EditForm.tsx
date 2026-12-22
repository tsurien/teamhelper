"use client";

import { useState } from "react";
import { ErrorText } from "../../../_components/ui";
import { activityTypes, categories, hhmm, timeOfDayLabel, today } from "../../../_lib/format";
import type { Activity, Occurrence, ScheduleType } from "../../../_lib/types";
import { useAction } from "../../../_lib/useApi";

export type Target = { kind: "activity"; item: Activity } | { kind: "occurrence"; item: Occurrence };
type Request = { path: string; body: object };

const scheduleTypes = Object.keys(categories) as ScheduleType[];

/** 활동 수정(API-030), 회차 수정(API-071), 반복 일정 전체 수정(API-073) */
export function EditForm({ target, onSave, onClose }: { target: Target; onSave: (request: Request) => Promise<void>; onClose: () => void }) {
  const { item } = target;
  const recurring = target.kind === "occurrence" && target.item.is_recurring;
  // 지난 회차부터 전체를 고칠 수는 없다
  const canEditSeries = target.kind === "occurrence" && target.item.occurs_on >= today();
  const [series, setSeries] = useState(false);
  const { run, busy, error } = useAction();

  const toRequest = (form: FormData): Request => {
    const text = (name: string) => String(form.get(name) ?? "").trim();
    const title = text("title");
    if (target.kind === "activity")
      return {
        path: `activities/${item.id}`,
        body: {
          title,
          activity_type: text("type"),
          description: text("description") || null,
          occurred_on: text("date"),
          time_of_day: text("slot") || null,
          occurred_time: text("time") || null,
        },
      };
    const start_time = text("time") || null;
    if (series)
      return {
        path: `schedules/${target.item.schedule_id}`,
        body: { title, schedule_type: text("type"), start_time, apply_from: target.item.occurs_on, ...(text("ends") && { ends_on: text("ends") }) },
      };
    return { path: `occurrences/${item.id}`, body: { title, start_time, occurs_on: text("date") } };
  };

  return (
    <form
      className="stack"
      onSubmit={(e) => {
        e.preventDefault();
        const request = toRequest(new FormData(e.currentTarget));
        void run(async () => {
          await onSave(request);
          onClose();
        });
      }}
    >
      {recurring && canEditSeries && (
        <fieldset className="stack" style={{ gap: "var(--space-1)", border: 0, padding: 0, margin: 0 }}>
          <legend className="small" style={{ fontWeight: 700 }}>
            어디까지 바꿀까요?
          </legend>
          <label className="row small">
            <input type="radio" name="scope" checked={!series} onChange={() => setSeries(false)} /> 이번 회차만
          </label>
          <label className="row small">
            <input type="radio" name="scope" checked={series} onChange={() => setSeries(true)} /> 이번부터 예정된 회차 모두
          </label>
        </fieldset>
      )}
      <div className="field">
        <label htmlFor="ev-title">제목</label>
        <input id="ev-title" name="title" className="input" required maxLength={60} defaultValue={item.title} />
      </div>
      {(target.kind === "activity" || series) && (
        <div className="field">
          <label htmlFor="ev-type">종류</label>
          <select id="ev-type" name="type" className="input" defaultValue={target.kind === "activity" ? target.item.activity_type : target.item.schedule_type}>
            {(target.kind === "activity" ? activityTypes : scheduleTypes).map((t) => (
              <option key={t} value={t}>
                {categories[t].label}
              </option>
            ))}
          </select>
        </div>
      )}
      {!series && (
        <div className="field">
          <label htmlFor="ev-date">날짜</label>
          <input
            id="ev-date"
            name="date"
            type="date"
            className="input"
            required
            max={target.kind === "activity" ? today() : undefined}
            defaultValue={target.kind === "activity" ? target.item.occurred_on : target.item.occurs_on}
          />
        </div>
      )}
      {target.kind === "activity" && (
        <div className="field">
          <label htmlFor="ev-slot">시간대</label>
          <select id="ev-slot" name="slot" className="input" defaultValue={target.item.time_of_day ?? ""}>
            <option value="">미입력</option>
            {Object.entries(timeOfDayLabel).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </div>
      )}
      <div className="field">
        <label htmlFor="ev-time">시간 (선택)</label>
        <input id="ev-time" name="time" type="time" className="input" defaultValue={timeValue(target)} />
      </div>
      {target.kind === "activity" && (
        <div className="field">
          <label htmlFor="ev-description">내용 (선택)</label>
          <textarea id="ev-description" name="description" className="input" rows={2} maxLength={2000} style={{ padding: "var(--space-3) var(--space-4)" }} defaultValue={target.item.description ?? ""} />
        </div>
      )}
      {series && (
        <div className="field">
          <label htmlFor="ev-ends">반복 종료일 (바꿀 때만)</label>
          <input id="ev-ends" name="ends" type="date" className="input" min={today()} />
        </div>
      )}
      <ErrorText>{error}</ErrorText>
      <div className="row" style={{ justifyContent: "flex-end" }}>
        <button className="btn btn-ghost" type="button" onClick={onClose}>
          취소
        </button>
        <button className="btn btn-primary" type="submit" disabled={busy}>
          저장하기
        </button>
      </div>
    </form>
  );
}

function timeValue(target: Target) {
  const time = target.kind === "activity" ? target.item.occurred_time : target.item.start_time;
  return time ? hhmm(time) : "";
}
