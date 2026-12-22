import type { ActivityType, Provider, ScheduleType, TimeOfDay, VisitType } from "./types";

/* ---------- 이름표 ---------- */

export const providers: Provider[] = ["kakao", "google"];
export const providerLabel: Record<Provider, string> = { kakao: "카카오", google: "구글" };
export const speciesLabel = { dog: "강아지", cat: "고양이" } as const;
export const speciesEmoji = { dog: "🐶", cat: "🐱" } as const;
export const timeOfDayLabel: Record<TimeOfDay, string> = { morning: "아침", afternoon: "오후", evening: "저녁" };
export const noteTypeLabel = { symptom: "증상", medication: "투약", other: "기타" } as const;
export const visitTypeLabel: Record<VisitType, string> = { consultation: "진료", test: "검사", prescription: "처방", vaccination: "접종" };
export const itemCategoryLabel = { test: "검사", prescription: "처방", vaccination: "접종", finding: "소견" } as const;
export const activitySourceLabel = { text: "글 입력", voice: "음성 입력", document: "진료 문서 승인" } as const;

/** 활동 4종과 일정 11종의 이름·색·아이콘 (기획서 7.2). 테마 토큰이 부족해 일부 색은 기존 토큰을 재사용한다 */
export const categories: Record<ScheduleType, { label: string; color: string; icon: string }> = {
  vet: { label: "병원", color: "var(--cat-vet)", icon: "stethoscope" },
  medication: { label: "투약", color: "var(--cat-health)", icon: "heart" },
  vaccination: { label: "접종", color: "var(--cat-schedule)", icon: "shield" },
  grooming: { label: "미용", color: "var(--cat-grooming)", icon: "scissors" },
  hygiene: { label: "위생", color: "var(--cat-play)", icon: "sparkle" },
  walk: { label: "산책", color: "var(--cat-walk)", icon: "paw" },
  exercise: { label: "운동", color: "var(--cat-meal)", icon: "ball" },
  care: { label: "돌봄", color: "var(--cat-daycare)", icon: "house" },
  training: { label: "교육", color: "var(--color-warning)", icon: "book" },
  outing: { label: "외출", color: "var(--color-memorial)", icon: "star" },
  other: { label: "기타", color: "var(--color-text-muted)", icon: "calendar" },
};

/** 활동으로 고를 수 있는 종류. 통계는 산책·병원·미용만 센다 (FR-069) */
export const activityTypes: ActivityType[] = ["walk", "vet", "grooming", "other"];
export const countedTypes = ["walk", "vet", "grooming"] as const;

/** 한 번에 올릴 수 있는 사진 수 (FR-035) */
export const MAX_PHOTOS = 10;

/* ---------- 날짜: 모두 한국 시간 기준 ---------- */

const kstDate = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit" });
const kstTime = new Intl.DateTimeFormat("ko-KR", { timeZone: "Asia/Seoul", hour: "numeric", minute: "2-digit" });

export const today = () => kstDate.format(new Date());
/** 서버가 준 시각(UTC)을 한국 날짜로 바꾼다 */
export const dayOf = (at: string) => kstDate.format(new Date(at));
export const timeOf = (at: string) => kstTime.format(new Date(at));
/** "15:00:00" → "15:00" */
export const hhmm = (time: string) => time.slice(0, 5);

export function toDate(day: string) {
  const [y, m, d] = day.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function toIso(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function addDays(day: string, by: number) {
  const d = toDate(day);
  d.setDate(d.getDate() + by);
  return toIso(d);
}

export function fmtDate(day: string, withYear = false) {
  const date = toDate(day);
  const wd = "일월화수목금토"[date.getDay()];
  return `${withYear ? `${date.getFullYear()}년 ` : ""}${date.getMonth() + 1}월 ${date.getDate()}일 (${wd})`;
}

/** 12.9 형태의 짧은 날짜 */
export const shortDate = (day: string) => `${Number(day.slice(5, 7))}.${Number(day.slice(8, 10))}`;

export const daysUntil = (day: string) => Math.round((toDate(day).getTime() - toDate(today()).getTime()) / 86_400_000);

/** 기준일부터 오늘까지 지난 개월 수. 기준일의 날짜가 없는 달은 말일에 한 달이 지난 것으로 본다 (기획서 3.2) */
export function monthsSince(from: string) {
  const [y, m, d] = from.split("-").map(Number);
  const [ty, tm, td] = today().split("-").map(Number);
  const lastDay = new Date(ty, tm, 0).getDate();
  return (ty - y) * 12 + (tm - m) - (td < Math.min(d, lastDay) ? 1 : 0);
}

/* ---------- 화면 주소 ---------- */

export const postHref = (id: string) => `/feed?post=${id}`;
export const calendarHref = (item: { id: string; date: string }) => `/calendar?date=${item.date}&item=${item.id}`;

export type SearchParams = Promise<{ [key: string]: string | string[] | undefined }>;
/** 같은 이름의 쿼리가 여러 개면 첫 값만 쓴다 */
export const firstParam = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);
