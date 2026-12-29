"use client";

import Link from "next/link";
import { useEffect, useRef } from "react";
import { Icon } from "../../../_components/Icon";
import { Polaroid } from "../../../_components/ui";
import { postHref, shortDate } from "../../../_lib/format";
import { usePet } from "../../../_lib/pet";
import type { Report } from "../../../_lib/types";
import { useApi } from "../../../_lib/useApi";

/** 한마디를 쓰는 동안 다시 읽는 간격과 횟수. 끝나지 않으면 정해진 문장을 그대로 보여준다. */
const RETRY_MS = 2500;
const RETRIES = 6;

const lengthOf = (minutes: number) => {
  const hours = Math.floor(minutes / 60);
  return [hours && `${hours}시간`, minutes % 60 && `${minutes % 60}분`].filter(Boolean).join(" ");
};

/** 주간·월간 리포트: 숫자는 기록에서 세고, 한마디는 끝난 기간에만 크럼비가 쓴다 (API-102, FR-072) */
export function ReportCard({ period, date, offset }: { period: Report["period"]; date: string; offset: number }) {
  const pet = usePet();
  const path = `/pets/${pet.id}/stats/report?period=${period}&date=${date}`;
  const { data: report, reload } = useApi<Report | null>(path);
  const tries = useRef({ path, count: 0 });

  useEffect(() => {
    if (tries.current.path !== path) tries.current = { path, count: 0 };
    if (!report?.is_writing || tries.current.count >= RETRIES) return;
    const timer = setTimeout(() => {
      tries.current.count++;
      void reload();
    }, RETRY_MS);
    return () => clearTimeout(timer);
  }, [path, report, reload]);

  if (!report) return null;

  const month = Number(report.start_date.slice(5, 7));
  const what = period === "month" ? `${month}월` : offset === 0 ? "이번 주" : offset === -1 ? "지난주" : `${shortDate(report.start_date)}부터 한 주`;
  // 산책·병원·미용 횟수는 바로 아래에 있어 되풀이하지 않는다.
  const facts = [
    report.walk_minutes && {
      label: report.timed_walks < report.counts.walk ? `함께 걸은 시간 (${report.timed_walks}번 기준)` : "함께 걸은 시간",
      value: lengthOf(report.walk_minutes),
    },
    report.place && { label: report.place_visits > 1 ? "자주 간 곳" : "다녀온 곳", value: report.place },
    report.weight && {
      label: "몸무게",
      value: report.weight.previous_kg === null ? `${report.weight.weight_kg}kg` : `${report.weight.previous_kg} → ${report.weight.weight_kg}kg`,
    },
  ].filter((fact) => !!fact);

  return (
    <section className="card card-lg report" aria-label={`${pet.name}의 ${what} 리포트`}>
      <div className="card-head">
        <h2>
          <Icon name="sparkle" size={20} /> {pet.name}의 {what}
        </h2>
        {!report.is_finished && <span className="badge">아직 진행 중</span>}
      </div>
      <p className="report-line" aria-live="polite">
        {report.line}
      </p>
      {report.photos.length > 0 && (
        <div className="report-photos tilt">
          {report.photos.map((photo) => (
            <Link key={photo.post_id} href={postHref(photo.post_id)} aria-label="이 사진의 기록 보기">
              <Polaroid src={photo.thumbnail_url} alt="" ratio="1 / 1" />
            </Link>
          ))}
        </div>
      )}
      {facts.length > 0 && <dl className="report-facts">
        {facts.map((fact) => (
          <div key={fact.label}>
            <dt>{fact.label}</dt>
            <dd>{fact.value}</dd>
          </div>
        ))}
      </dl>}
    </section>
  );
}
