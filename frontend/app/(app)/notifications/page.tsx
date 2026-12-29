"use client";

import Link from "next/link";
import { useState } from "react";
import { DesktopNotifySetting } from "../../_components/DesktopNotify";
import { Icon } from "../../_components/Icon";
import { ErrorText, LoadState, Modal, PageHeader } from "../../_components/ui";
import { api, remove } from "../../_lib/api";
import { calendarHref, dayOf, fmtDate, timeOf } from "../../_lib/format";
import { usePetState } from "../../_lib/pet";
import type { Notification, NotificationSettings } from "../../_lib/types";
import { useAction, useApi, useList } from "../../_lib/useApi";

/** 받은 알림은 30일 동안 보관하고 자동으로 지운다 (기획서 7.3) */
const NOTIFICATION_DAYS = 30;
const mailLabel: Record<Notification["email_status"], string> = {
  sent: "이메일 발송됨",
  failed: "이메일 발송 실패",
  pending: "이메일 보내는 중",
  none: "이메일 미발송",
  cancelled: "이메일 취소됨",
};

const hrefOf = (n: Notification) => {
  if (n.target?.type === "conversation") return `/chat?session=${n.target.id}`;
  if (n.target?.type === "occurrence" && n.target.date) return calendarHref({ id: n.target.id, date: n.target.date });
  if (n.notification_type === "stats_report") return `/stats?period=${n.report_period ?? "week"}&date=${n.target_date ?? ""}`;
  return n.notification_type === "anniversary" ? "/account/pets" : n.notification_type === "schedule" ? "/calendar" : "/";
};

/** 받은 알림: 상단 우측 첫 번째 아이콘에서 들어온다 (FR-070~FR-072, FR-077, API-090~094) */
export default function NotificationsPage() {
  const list = useList<Notification>("/notifications?limit=20");
  const { data: settings } = useApi<NotificationSettings>("/me/notification-settings");
  const { reloadUnread } = usePetState();
  const [clearing, setClearing] = useState(false);
  const { run, busy, error } = useAction();
  const notifications = list.items ?? [];
  const unread = notifications.some((n) => !n.is_read);

  const change = (work: () => Promise<void>, apply: (items: Notification[]) => Notification[]) =>
    run(async () => {
      await work();
      list.setItems(apply);
      await reloadUnread();
    });

  const read = (n: Notification) => {
    if (!n.is_read)
      void change(
        () => api<void>(`/notifications/${n.id}/read`, { method: "PUT" }),
        (xs) => xs.map((x) => (x.id === n.id ? { ...x, is_read: true } : x)),
      );
  };

  return (
    <>
      <PageHeader title="받은 알림" desc="일정 알림을 확인해요. 일정 알림은 그날 오전 6시에 보내요." />

      <div className="stack-lg" style={{ maxWidth: 720 }}>
        <section className="card card-lg">
          <div className="card-head">
            <h2>알림 목록</h2>
            <div className="row">
              {unread && (
                <button className="btn btn-ghost btn-sm" type="button" disabled={busy}
                  onClick={() =>
                    void change(
                      () => api<void>("/notifications/read", { method: "PUT" }),
                      (xs) => xs.map((n) => ({ ...n, is_read: true })),
                    )
                  }>
                  모두 읽음
                </button>
              )}
              {notifications.length > 0 && (
                <button className="btn btn-ghost btn-sm" type="button" onClick={() => setClearing(true)}>
                  모두 삭제
                </button>
              )}
            </div>
          </div>
          <ErrorText>{error}</ErrorText>
          {!list.items && <LoadState error={list.error} onRetry={list.reload} />}
          {list.items?.length === 0 && <p className="muted small">받은 알림이 없어요. 챗봇으로 일정을 등록하면 알려드려요.</p>}
          <ul className="list">
            {notifications.map((n) => (
              <li key={n.id} className="row" style={{ flexWrap: "nowrap", gap: 0 }}>
                <Link
                  href={hrefOf(n)}
                  className="list-row"
                  style={{ alignItems: "flex-start", flex: 1, minWidth: 0 }}
                  onClick={() => read(n)}
                >
                  <span
                    className="date-box"
                    style={{ background: n.is_read ? "var(--color-surface-muted)" : "var(--color-primary-soft)", color: "var(--color-primary)" }}
                  >
                    <Icon name="bell" size={20} />
                  </span>
                  <div className="grow stack" style={{ gap: 4 }}>
                    <strong className="row">
                      {n.title}
                    </strong>
                    <span className="small">{n.body}</span>
                    <span className="row">
                      <span className={`badge${n.is_read ? "" : " badge-info"}`}>{n.is_read ? "확인함" : "새 알림"}</span>
                      <span className="badge">{mailLabel[n.email_status]}</span>
                      <span className="muted tiny num">
                        {fmtDate(dayOf(n.created_at))} {timeOf(n.created_at)}
                      </span>
                    </span>
                  </div>
                  <Icon name="right" size={16} className="muted" />
                </Link>
                <button className="icon-btn" type="button" aria-label={`${n.title} 알림 삭제`} disabled={busy} onClick={() => void change(() => remove(`/notifications/${n.id}`), (xs) => xs.filter((x) => x.id !== n.id))}>
                  <Icon name="trash" size={16} />
                </button>
              </li>
            ))}
          </ul>
          {list.hasMore && (
            <button className="btn btn-outline btn-sm" type="button" disabled={list.loadingMore} onClick={() => void list.more()}>
              이전 알림 더 보기
            </button>
          )}
          <p className="help" style={{ marginTop: "var(--space-3)" }}>
            알림은 {NOTIFICATION_DAYS}일 동안 보관해요. 알림을 지워도 일정과 기록은 그대로 남아요.
          </p>
          {settings?.email_enabled && notifications.some((n) => n.email_status === "failed") && (
            <div className="notice" style={{ marginTop: "var(--space-3)" }}>
              <Icon name="alert" />
              <span>
                이메일을 보내지 못한 알림이 있어요. 15분 뒤 한 번 더 보냈지만 실패했어요. 주소가 맞는지{" "}
                <Link href="/account#notify-email" className="link">
                  내 계정
                </Link>
                에서 확인해 주세요.
              </span>
            </div>
          )}
        </section>

        <section className="card card-lg stack">
          <h2>알림 받는 방법</h2>
          <div className="row between" style={{ flexWrap: "nowrap" }}>
            <div>
              <strong>알림 시각</strong>
              <div className="muted small">일정이 있는 날 오전 6시(한국 시간)에 알려드려요. 반복 일정은 회차마다 한 번씩 알려드려요. 산책 일정과 오전 6시가 지나 등록한 그날 일정은 알리지 않아요.</div>
            </div>
            <span className="badge" style={{ flex: "none" }}>
              오전 6시 고정
            </span>
          </div>
          <p className="help">
            생일·입양일(당일 오전 6시)과 7일 동안 접속하지 않았을 때의 알림도 같은 수신함으로 받아요. 이미 보낸 알림은 일정을 바꾸거나 지워도 다시 보내지 않아요.
          </p>
          <DesktopNotifySetting />
          <div className="row between" style={{ flexWrap: "nowrap" }}>
            <div>
              <strong>이메일 알림</strong>
              <div className="muted small">
                {!settings?.email
                  ? "등록한 이메일이 없어 앱 안에서만 알려드려요."
                  : !settings.email_verified
                    ? `${settings.email} 주소를 확인하기 전이라 앱 안에서만 알려드려요.`
                    : settings.email_enabled
                      ? `${settings.email}로도 보내요.`
                      : "이메일 발송을 멈췄어요. 앱 안의 알림은 계속 받아요."}
              </div>
            </div>
            <Link href="/account#notify-email" className="btn btn-outline btn-sm" style={{ flex: "none" }}>
              {settings?.email ? "이메일 관리" : "이메일 등록"}
            </Link>
          </div>
          <p className="help">하루 일정은 이메일 한 통으로 묶어요. 미용·위생·운동·돌봄·교육·외출은 종류와 날짜·시간만 적고, 병원·투약·접종·기타는 “오늘 예정된 일정이 있어요!”라고만 적어요. 직접 쓴 일정 이름과 건강 내용은 넣지 않아요.</p>
        </section>
      </div>

      {clearing && (
        <Modal label="알림 모두 삭제" alert onClose={() => setClearing(false)}>
          <h2>받은 알림을 모두 삭제할까요?</h2>
          <p className="muted">알림만 지워져요. 일정과 피드 기록은 그대로 남아요.</p>
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button className="btn btn-ghost" type="button" onClick={() => setClearing(false)}>
              취소
            </button>
            <button
              className="btn btn-danger is-filled"
              type="button"
              disabled={busy}
              onClick={() => void change(() => remove("/notifications"), () => []).then((ok) => ok && setClearing(false))}
            >
              모두 삭제하기
            </button>
          </div>
        </Modal>
      )}
    </>
  );
}
