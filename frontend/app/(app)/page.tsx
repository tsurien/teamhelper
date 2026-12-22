"use client";

import Link from "next/link";
import { Icon } from "../_components/Icon";
import { CatChip, LoadState, Mascot, Polaroid, Tape } from "../_components/ui";
import { calendarHref, daysUntil, fmtDate, hhmm, noteTypeLabel, postHref, shortDate, speciesEmoji, speciesLabel, today } from "../_lib/format";
import { usePet } from "../_lib/pet";
import type { Home, Page, Weight } from "../_lib/types";
import { useApi } from "../_lib/useApi";

/** 홈: 최근 피드 게시물·활동·건강 기록과 다가오는 일정을 요약하고 상세로 잇는다 (FR-017, API-019) */
export default function HomePage() {
  const pet = usePet();
  const home = useApi<Home>(`/pets/${pet.id}/home`);
  const weights = useApi<Page<Weight>>(`/pets/${pet.id}/weights`);
  const lastWeight = weights.data?.items.reduce<Weight | null>((last, w) => (!last || w.measured_on > last.measured_on ? w : last), null);

  return (
    <div className="stack-lg">
      <header>
        <p className="muted small">{fmtDate(today(), true)}</p>
        <h1>안녕하세요, 보호자님</h1>
      </header>

      {/* 프로필 + 챗봇 진입 */}
      <section className="card card-lg is-raised has-tape">
        <Tape pos="corner-tr" index={1} />
        <div className="row" style={{ gap: "var(--space-4)", flexWrap: "nowrap", alignItems: "flex-start" }}>
          {pet.profile_photo_url && (
            <div className="profile-polaroid">
              <Polaroid src={pet.profile_photo_url} alt={`${pet.name} 사진`} caption={pet.name} />
            </div>
          )}
          <div className="stack" style={{ gap: 4, justifyItems: "start" }}>
            <h2 className="section-hand" style={{ fontSize: "1.75rem" }}>
              {pet.name}
            </h2>
            <p className="muted small">
              <span aria-hidden="true">{speciesEmoji[pet.species]}</span> {speciesLabel[pet.species]} · {pet.display_age}
            </p>
          </div>
        </div>
        <Link
          href="/chat"
          className="composer-box"
          style={{ marginTop: "var(--space-5)", alignItems: "center", paddingLeft: "var(--space-4)" }}
        >
          <Mascot size={28} />
          <span className="muted" style={{ flex: 1 }}>
            오늘 {pet.name}의 하루를 사진이나 한 줄로 알려주세요
          </span>
          <span className="send-btn" aria-hidden="true">
            <Icon name="chat" />
          </span>
        </Link>
        <div className="chip-row" style={{ marginTop: "var(--space-3)" }}>
          {["📷 사진 올리기", "🐾 활동 기록", "⚖️ 건강 기록", "🗓️ 일정 등록"].map((label) => (
            <Link key={label} href="/chat" className="chip">
              {label}
            </Link>
          ))}
        </div>
      </section>

      {!home.data ? (
        <LoadState error={home.error} onRetry={home.reload} />
      ) : (
      <div className="grid-main">
        <div className="stack">
          <section className="card">
            <div className="card-head">
              <h2>최근 기록</h2>
              <Link href="/feed" className="link-more">
                통합 피드 <Icon name="right" size={16} />
              </Link>
            </div>
            <ul className="list">
              {home.data.recent_posts.map((p) => (
                <li key={p.id}>
                  <Link href={postHref(p.id)} className="list-row">
                    <span style={{ width: 72, flex: "none" }}>
                      {p.photos[0] ? (
                        <Polaroid src={p.photos[0].thumbnail_url} alt={`${fmtDate(p.activity_date)} 사진`} />
                      ) : (
                        <span className="date-box">
                          <Icon name="pencil" size={20} />
                        </span>
                      )}
                    </span>
                    <span className="grow stack" style={{ gap: 2 }}>
                      <span className="ellipsis">{p.content || "설명 없는 사진"}</span>
                      <span className="muted small num">
                        {shortDate(p.activity_date)}
                        {p.photos.length > 1 && ` · 사진 ${p.photos.length}장`}
                      </span>
                    </span>
                    <Icon name="right" size={16} className="muted" />
                  </Link>
                </li>
              ))}
              {home.data.recent_posts.length === 0 && <li className="muted small">아직 기록이 없어요. 챗봇에 오늘 있었던 일을 알려주세요.</li>}
            </ul>
          </section>

          <section className="card">
            <div className="card-head">
              <h2>최근 활동</h2>
              <Link href="/calendar" className="link-more">
                캘린더 <Icon name="right" size={16} />
              </Link>
            </div>
            <ul className="list">
              {home.data.recent_activities.map((a) => (
                <li key={a.id}>
                  <Link href={calendarHref({ id: a.id, date: a.occurred_on })} className="list-row">
                    <CatChip cat={a.activity_type} />
                    <span className="grow ellipsis">{a.title}</span>
                    <span className="muted small num">{shortDate(a.occurred_on)}</span>
                    <Icon name="right" size={16} className="muted" />
                  </Link>
                </li>
              ))}
              {home.data.recent_activities.length === 0 && <li className="muted small">아직 활동 기록이 없어요.</li>}
            </ul>
          </section>
        </div>

        <div className="stack">
          <section className="card">
            <div className="card-head">
              <h2>다가오는 일정</h2>
            </div>
            <ul className="list">
              {home.data.upcoming_occurrences.map((s) => (
                <li key={s.id}>
                  <Link href={calendarHref({ id: s.id, date: s.occurs_on })} className="list-row">
                    <span className="date-box is-planned">
                      <span className="tiny">{Number(s.occurs_on.slice(5, 7))}월</span>
                      <b className="num">{Number(s.occurs_on.slice(8))}</b>
                    </span>
                    <div className="grow">
                      <div className="ellipsis" style={{ fontWeight: 600 }}>
                        {s.title}
                      </div>
                      <div className="muted small num">
                        {s.start_time ? hhmm(s.start_time) : "시간 미정"} · {daysUntil(s.occurs_on) === 0 ? "오늘" : `D-${daysUntil(s.occurs_on)}`}
                      </div>
                    </div>
                    <CatChip cat={s.schedule_type} dashed />
                  </Link>
                </li>
              ))}
              {home.data.upcoming_occurrences.length === 0 && <li className="muted small">다가오는 일정이 없어요.</li>}
            </ul>
          </section>

          <section className="card">
            <div className="card-head">
              <h2>최근 건강 기록</h2>
              <Link href="/health" className="link-more">
                건강관리 <Icon name="right" size={16} />
              </Link>
            </div>
            <ul className="list">
              {lastWeight && (
                <li>
                  <Link href="/health" className="list-row">
                    <span className="badge">몸무게</span>
                    <span className="grow num">{lastWeight.weight_kg}kg</span>
                    <span className="muted small num">{shortDate(lastWeight.measured_on)}</span>
                  </Link>
                </li>
              )}
              {home.data.recent_health_notes.slice(0, 3).map((n) => (
                <li key={n.id}>
                  <Link href="/health" className="list-row">
                    <span className="badge">{noteTypeLabel[n.note_type]}</span>
                    <span className="grow ellipsis">{n.content}</span>
                    <span className="muted small num">{shortDate(n.noted_on)}</span>
                  </Link>
                </li>
              ))}
              {home.data.recent_medical_visits.slice(0, 2).map((v) => (
                <li key={v.id}>
                  <Link href="/health" className="list-row">
                    <span className="badge badge-info">진료</span>
                    <span className="grow ellipsis">{v.summary}</span>
                    <span className="muted small num">{shortDate(v.visited_on)}</span>
                  </Link>
                </li>
              ))}
              {!lastWeight && home.data.recent_health_notes.length + home.data.recent_medical_visits.length === 0 && (
                <li className="muted small">아직 건강 기록이 없어요.</li>
              )}
            </ul>
          </section>
        </div>
      </div>
      )}
    </div>
  );
}
