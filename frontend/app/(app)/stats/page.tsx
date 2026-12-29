"use client";

import Link from "next/link";
import { use, useState } from "react";
import { ColumnChart } from "../../_components/Charts";
import { Icon } from "../../_components/Icon";
import { LoadState, PageHeader } from "../../_components/ui";
import { addDays, categories, countedTypes, firstParam, shortDate, toDate, today, toIso } from "../../_lib/format";
import type { SearchParams } from "../../_lib/format";
import { usePet } from "../../_lib/pet";
import type { Stats } from "../../_lib/types";
import { useApi } from "../../_lib/useApi";
import { ReportCard } from "./_components/ReportCard";

type Range = Stats["period"];

/** offset 0 = 이번 주/이번 달, -1 = 지난주/지난달에 들어 있는 하루 */
function dayIn(range: Range, offset: number) {
  if (range === "week") return addDays(today(), offset * 7);
  const now = toDate(today());
  return toIso(new Date(now.getFullYear(), now.getMonth() + offset, 1));
}

/** 리포트 알림에서 열 때, 그 날짜가 든 기간이 몇 번째 전인지 */
function offsetOf(range: Range, date: string | undefined) {
  if (!date || !/^\d{4}-\d{2}-\d{2}$/.test(date)) return 0;
  const [then, now] = [toDate(date), toDate(today())];
  if (range === "month") return Math.min(0, (then.getFullYear() - now.getFullYear()) * 12 + then.getMonth() - now.getMonth());
  const monday = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate() - ((d.getDay() + 6) % 7)).getTime();
  return Math.min(0, Math.round((monday(then) - monday(now)) / (7 * 24 * 60 * 60 * 1000)));
}

/** 통계: 산책·병원·미용 횟수와 최근 5주 산책 (FR-068, FR-069, API-075) */
export default function StatsPage({ searchParams }: { searchParams: SearchParams }) {
  const pet = usePet();
  const params = use(searchParams);
  const [range, setRange] = useState<Range>(firstParam(params.period) === "month" ? "month" : "week");
  const [offset, setOffset] = useState(() => offsetOf(range, firstParam(params.date)));
  const { data: stats, error, reload } = useApi<Stats>(`/pets/${pet.id}/stats?period=${range}&date=${dayIn(range, offset)}`);

  const label = !stats
    ? "…"
    : stats.period === "month"
      ? `${stats.start_date.slice(0, 4)}년 ${Number(stats.start_date.slice(5, 7))}월`
      : `${shortDate(stats.start_date)} ~ ${shortDate(stats.end_date)}`;
  const hasRecord = stats?.has_records ?? false;
  const counts = countedTypes.map((c) => ({ c, n: stats?.counts?.[c] ?? 0 }));
  const max = Math.max(1, ...counts.map((x) => x.n));

  return (
    <>
      <PageHeader title="통계" desc="챗봇에 남긴 산책·병원·미용 활동과 승인한 진료 문서의 병원 방문을 세요." />

      <div className="row between" style={{ marginBottom: "var(--space-4)" }}>
        <div className="seg" role="group" aria-label="기간">
          {(["week", "month"] as const).map((r) => (
            <button
              key={r}
              type="button"
              aria-pressed={range === r}
              onClick={() => {
                setRange(r);
                setOffset(0);
              }}
            >
              {r === "week" ? "주간" : "월간"}
            </button>
          ))}
        </div>
        <div className="row">
          <button className="icon-btn" type="button" aria-label="이전 기간" onClick={() => setOffset((o) => o - 1)}>
            <Icon name="left" />
          </button>
          <strong className="num" aria-live="polite">
            {label}
          </strong>
          <button className="icon-btn" type="button" aria-label="다음 기간" disabled={offset === 0} onClick={() => setOffset((o) => o + 1)}>
            <Icon name="right" />
          </button>
        </div>
      </div>

      <ReportCard key={`${range}:${offset}`} period={range} date={dayIn(range, offset)} offset={offset} />

      {!stats ? (
        <LoadState error={error} onRetry={reload} />
      ) : (
      <div className="stack-lg">
        <section className="grid-3" aria-label="활동별 횟수 요약">
          {counts.map(({ c, n }) => (
            <div key={c} className="card kpi">
              <span className="muted small row" style={{ gap: 6 }}>
                <Icon name={categories[c].icon} size={16} style={{ color: categories[c].color }} />
                {categories[c].label}
              </span>
              {hasRecord ? (
                <span className="kpi-value">
                  {n}
                  <small>회</small>
                </span>
              ) : (
                <span className="kpi-value muted">기록 없음</span>
              )}
            </div>
          ))}
        </section>

        {/* 미기록과 0회를 구분한다 (FR-069) */}
        <div className="notice">
          <Icon name="info" />
          {hasRecord ? (
            <span>
              활동 기록이 없는 날이 <b className="num">{stats.days_without_records}일</b> 있어요. 기록이 없는 날을 활동하지 않은 날로 보지 않아요.
            </span>
          ) : (
            <span>
              이 기간에는 남긴 활동 기록이 없어요. 0회가 아니라 기록 없음으로 표시해요. 빠진 활동은{" "}
              <Link href="/chat" className="link">
                챗봇
              </Link>
              에 알려주세요.
            </span>
          )}
        </div>

        <div className="grid-2">
          <section className="card">
            <div className="card-head">
              <h2>활동별 횟수</h2>
            </div>
            <div className="hbar" role="list">
              {counts.map(({ c, n }) => (
                <div key={c} className="hbar-row" role="listitem">
                  <span>{categories[c].label}</span>
                  <div className="hbar-track">
                    <div className="hbar-fill" style={{ width: `${(n / max) * 100}%`, background: categories[c].color }} />
                  </div>
                  <span className="num" style={{ textAlign: "right", fontWeight: 700 }}>
                    {hasRecord ? `${n}회` : <span className="muted tiny">기록 없음</span>}
                  </span>
                </div>
              ))}
            </div>
          </section>

          <section className="card">
            <div className="card-head">
              <h2>최근 5주 산책 횟수</h2>
            </div>
            <ColumnChart unit="회" color="var(--cat-walk)" data={stats.walk_trend.map((w) => ({ label: `${shortDate(w.week_start)}~`, value: w.count ?? 0 }))} />
          </section>
        </div>

        <p className="help">같은 병원 방문의 글과 진료 문서는 한 번만 세요. 승인 전 진료 문서, 사진·게시물·태그 수, 일정 완료 표시는 횟수에 들어가지 않아요.</p>
      </div>
      )}
    </>
  );
}
