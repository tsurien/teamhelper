"use client";

import Link from "next/link";
import { use, useState } from "react";
import { Icon } from "../../_components/Icon";
import { ErrorText, PageHeader } from "../../_components/ui";
import { categories, firstParam, fmtDate, today, toDate, toIso, type SearchParams } from "../../_lib/format";
import { usePet } from "../../_lib/pet";
import type { Calendar } from "../../_lib/types";
import { useApi } from "../../_lib/useApi";
import { DayDetail } from "./_components/DayDetail";

export default function CalendarPage({ searchParams }: { searchParams: SearchParams }) {
  const pet = usePet();
  const params = use(searchParams);
  const date = firstParam(params.date);
  const initialDate = date && /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : today();

  const [selected, setSelected] = useState(initialDate);
  const [ym, setYm] = useState(() => ({ y: Number(initialDate.slice(0, 4)), m: Number(initialDate.slice(5, 7)) - 1 }));
  const month = useApi<Calendar>(`/pets/${pet.id}/calendar?month=${ym.y}-${String(ym.m + 1).padStart(2, "0")}`);
  const days = new Map(month.data?.days.map((d) => [d.date, d]));
  const day = days.get(selected);

  const first = new Date(ym.y, ym.m, 1);
  const offset = first.getDay();
  const total = Math.ceil((offset + new Date(ym.y, ym.m + 1, 0).getDate()) / 7) * 7;
  const cells = Array.from({ length: total }, (_, i) => {
    const d = new Date(ym.y, ym.m, 1 - offset + i);
    return { date: toIso(d), day: d.getDate(), out: d.getMonth() !== ym.m };
  });
  const monthLabel = `${ym.y}년 ${ym.m + 1}월`;

  const moveMonth = (by: number) => {
    const d = new Date(ym.y, ym.m + by, 1);
    setYm({ y: d.getFullYear(), m: d.getMonth() });
    setSelected(toIso(d));
  };

  const select = (date: string) => {
    setSelected(date);
    setYm({ y: Number(date.slice(0, 4)), m: Number(date.slice(5, 7)) - 1 });
  };

  return (
    <>
      <PageHeader
        title="캘린더"
        desc="지난 활동과 앞으로의 일정을 한눈에 봐요."
        actions={
          <Link href="/chat" className="btn btn-primary">
            <Icon name="plus" /> 챗봇으로 일정 등록
          </Link>
        }
      />

      <div className="row between" style={{ marginBottom: "var(--space-3)" }}>
        <div className="row">
          <button className="icon-btn" type="button" aria-label="이전 달" onClick={() => moveMonth(-1)}>
            <Icon name="left" />
          </button>
          <h2 className="num" aria-live="polite">
            {monthLabel}
          </h2>
          <button className="icon-btn" type="button" aria-label="다음 달" onClick={() => moveMonth(1)}>
            <Icon name="right" />
          </button>
        </div>
        <div className="legend" style={{ marginBottom: 0, gap: "var(--space-3)", justifyContent: "flex-end" }}>
          <span>
            <i style={{ background: "var(--color-text-muted)", borderRadius: "50%" }} /> 지난 활동
          </span>
          <span>
            <i style={{ boxShadow: "inset 0 0 0 2px var(--color-text-muted)", borderRadius: "50%" }} /> 일정
          </span>
          {Object.values(categories).map((c) => (
            <span key={c.label}>
              <i style={{ background: c.color }} />
              {c.label}
            </span>
          ))}
        </div>
      </div>

      <ErrorText>{month.error}</ErrorText>
      <div className="grid-main">
        <div className="card" style={{ padding: 0, overflow: "hidden" }}>
          <div className="cal" aria-label={monthLabel}>
            {"일월화수목금토".split("").map((w) => (
              <div key={w} className="cal-wd">
                {w}
              </div>
            ))}
            {cells.map((c) => {
              const done = days.get(c.date)?.activities ?? [];
              const planned = days.get(c.date)?.occurrences ?? [];
              const evs = [
                ...done.map((a) => ({ id: a.id, title: a.title, category: a.activity_type, planned: false })),
                ...planned.map((s) => ({ id: s.id, title: s.title, category: s.schedule_type, planned: true })),
              ];
              return (
                <button
                  key={c.date}
                  type="button"
                  className={`cal-cell${c.out ? " is-out" : ""}${c.date === today() ? " is-today" : ""}${c.date === selected ? " is-selected" : ""}`}
                  onClick={() => select(c.date)}
                  aria-pressed={c.date === selected}
                  aria-label={`${fmtDate(c.date)} 활동 ${done.length}건, 일정 ${planned.length}건`}
                >
                  <span className="cal-num num">{c.day}</span>
                  {evs.slice(0, 3).map((e) => (
                    <span key={e.id} className={`cal-ev${e.planned ? " is-planned" : ""}`} style={{ ["--c" as string]: categories[e.category].color }}>
                      <i />
                      <span>{e.title}</span>
                    </span>
                  ))}
                  {evs.length > 3 && <span className="tiny muted">+{evs.length - 3}</span>}
                  <span className="cal-dots">
                    {evs.map((e) => (
                      <i key={e.id} className={e.planned ? "is-planned" : ""} style={{ ["--c" as string]: categories[e.category].color }} />
                    ))}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        <DayDetail
          key={selected}
          pet={pet}
          date={selected}
          focusId={selected === toIso(toDate(initialDate)) ? firstParam(params.item) : undefined}
          loading={month.loading}
          activities={day?.activities ?? []}
          occurrences={day?.occurrences ?? []}
          onChanged={month.reload}
        />
      </div>
    </>
  );
}
