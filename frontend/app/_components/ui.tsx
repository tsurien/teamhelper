"use client";

import { useState } from "react";
import { api } from "../_lib/api";
import { categories } from "../_lib/format";
import type { ScheduleType } from "../_lib/types";
import { Icon } from "./Icon";

/**
 * 사진 한 장. 주소를 직접 여는 img는 로그인을 연장하지 못하므로,
 * 못 읽으면 한 번 로그인을 확인(필요하면 연장)하고 다시 읽는다.
 */
export function PhotoThumb({ src, alt, ratio = "1 / 1", contain }: { src: string; alt: string; ratio?: string; contain?: boolean }) {
  const [tries, setTries] = useState(0);
  return (
    <div className="photo-thumb" style={{ aspectRatio: ratio }}>
      {tries < 2 ? (
        <img
          key={tries}
          src={src}
          alt={alt}
          loading="lazy"
          style={contain ? { objectFit: "contain" } : undefined}
          onError={() => (tries === 0 ? void api("/me").then(() => setTries(1), () => setTries(2)) : setTries(2))}
        />
      ) : (
        <span className="muted tiny" role="img" aria-label={`${alt} (불러오지 못함)`}>
          사진을 불러오지 못했어요
        </span>
      )}
    </div>
  );
}

export function CatChip({ cat, label, dashed }: { cat: ScheduleType; label?: string; dashed?: boolean }) {
  const c = categories[cat];
  return (
    <span className={`cat-chip${dashed ? " is-planned" : ""}`} style={{ ["--c" as string]: c.color }}>
      <Icon name={c.icon} size={14} />
      {label ?? c.label}
    </span>
  );
}

export function Tag({ children }: { children: React.ReactNode }) {
  return <span className="tag">#{children}</span>;
}

export function PageHeader({ title, desc, actions }: { title: string; desc?: string; actions?: React.ReactNode }) {
  return (
    <header className="page-header">
      <div>
        <h1>{title}</h1>
        {desc && <p className="muted">{desc}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </header>
  );
}

export function EmptyState({ title, desc, action }: { title: string; desc: string; action?: React.ReactNode }) {
  return (
    <div className="empty">
      <div className="polaroid-empty has-tape">
        <Tape />
        <Mascot size={56} />
      </div>
      <strong>{title}</strong>
      <p className="muted">{desc}</p>
      {action}
    </div>
  );
}

/** 크럼비 마스코트: 노란 쿠키 조각 스티커, 네이비 외곽선 */
export function Mascot({ size = 36 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-hidden="true" className="mascot">
      <path
        d="M24 4.5c3.5 0 5 2.5 8 3s6.5.5 7.5 3.5-.5 5 .5 8 4 5 2.5 8.5-4.5 3-5.5 6.5-1.5 6-5 7-5-1.5-8-1.5-5 2.5-8.5 1.5-3-4.5-6-6-6-2-6.5-5.5 2.5-5 2.5-8.5-2.5-5.5-.5-8.5 5-1.5 7.5-4S20.5 4.5 24 4.5z"
        fill="#ffe07a"
        stroke="#22305a"
        strokeWidth="2"
        strokeLinejoin="round"
      />
      <circle cx="14" cy="16" r="1.6" fill="#22305a" opacity=".35" />
      <circle cx="34" cy="34" r="1.6" fill="#22305a" opacity=".35" />
      <circle cx="33" cy="13" r="1.2" fill="#22305a" opacity=".35" />
      <circle cx="18.5" cy="23" r="2.2" fill="#22305a" />
      <circle cx="29.5" cy="23" r="2.2" fill="#22305a" />
      <path d="M21 28.5c1.8 1.8 4.2 1.8 6 0" stroke="#22305a" strokeWidth="2" fill="none" strokeLinecap="round" />
      <ellipse cx="14.5" cy="28" rx="2.5" ry="1.5" fill="#ff9ebb" />
      <ellipse cx="33.5" cy="28" rx="2.5" ry="1.5" fill="#ff9ebb" />
    </svg>
  );
}

const tapeColors = ["", " is-sky", " is-yellow"];

export function Tape({ pos = "top", index = 0 }: { pos?: "top" | "corner-tl" | "corner-tr"; index?: number }) {
  return <span className={`tape ${pos}${tapeColors[index % 3]}`} aria-hidden="true" />;
}

/** 폴라로이드: 흰 프레임 + 손글씨 캡션 (+선택: 테이프) */
export function Polaroid({
  src,
  alt,
  caption,
  tape,
  tapeIndex = 0,
  ratio,
}: {
  src: string;
  alt: string;
  caption?: string | null;
  tape?: boolean;
  tapeIndex?: number;
  ratio?: string;
}) {
  return (
    <figure className={`polaroid${caption ? "" : " no-cap"}`} style={{ margin: 0 }}>
      {tape && <Tape index={tapeIndex} />}
      <PhotoThumb src={src} alt={alt} ratio={ratio} />
      {caption && <figcaption className="polaroid-cap">{caption}</figcaption>}
    </figure>
  );
}

/** 불러오는 중이거나 실패했을 때의 자리. 실패하면 다시 시도할 수 있다 */
export function LoadState({ error, onRetry }: { error: string; onRetry: () => void }) {
  if (error)
    return (
      <div className="notice is-warm" role="alert">
        <Icon name="info" />
        <span className="row">
          {error}
          <button className="btn btn-outline btn-sm" type="button" onClick={onRetry}>
            다시 시도하기
          </button>
        </span>
      </div>
    );
  return (
    <p className="muted small" role="status">
      불러오는 중이에요
    </p>
  );
}

/** 저장·삭제 실패 안내 */
export function ErrorText({ children }: { children: string }) {
  if (!children) return null;
  return (
    <p className="help is-error" role="alert">
      {children}
    </p>
  );
}

function focusOnMount(el: HTMLDivElement | null) {
  if (el && !el.contains(document.activeElement)) el.focus();
}

/** 배경을 누르거나 Esc로 닫는 공통 모달 */
export function Modal({
  label,
  wide,
  alert,
  onClose,
  children,
}: {
  label: string;
  wide?: boolean;
  alert?: boolean;
  onClose: () => void;
  children: React.ReactNode;
}) {
  return (
    <div className="modal-scrim" onClick={onClose} onKeyDown={(e) => e.key === "Escape" && onClose()}>
      <div
        className={`modal${wide ? " modal-wide" : ""}`}
        role={alert ? "alertdialog" : "dialog"}
        aria-modal="true"
        aria-label={label}
        tabIndex={-1}
        ref={focusOnMount}
        onClick={(e) => e.stopPropagation()}
      >
        {children}
      </div>
    </div>
  );
}
