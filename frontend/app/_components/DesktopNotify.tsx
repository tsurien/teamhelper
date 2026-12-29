"use client";

import { useEffect, useState } from "react";
import { useCheckIn } from "../_lib/checkIn";
import { Icon } from "./Icon";

const LATER_KEY = "crumbie-notify-later";

/** 처음 한 번만 권한을 묻는다. 거절해도 알림 화면에서 다시 켤 수 있다 */
export function DesktopNotifyBanner() {
  const { permission, askPermission } = useCheckIn();
  const [hidden, setHidden] = useState(true);

  useEffect(() => {
    try {
      setHidden(localStorage.getItem(LATER_KEY) === "1");
    } catch {
      setHidden(true);
    }
  }, []);

  if (hidden || permission !== "default") return null;
  const later = () => {
    setHidden(true);
    try {
      localStorage.setItem(LATER_KEY, "1");
    } catch {
      // 저장하지 못하면 다음에 한 번 더 묻는다
    }
  };
  return (
    <div className="notice" style={{ marginBottom: "var(--space-4)", alignItems: "center" }}>
      <Icon name="bell" />
      <span style={{ flex: 1 }}>일정이 있는 날, 크럼비가 PC 알림으로 먼저 물어봐 드릴까요?</span>
      <button className="btn btn-primary btn-sm" type="button" onClick={() => void askPermission()}>
        알림 받기
      </button>
      <button className="btn btn-ghost btn-sm" type="button" onClick={later}>
        괜찮아요
      </button>
    </div>
  );
}

const help = {
  granted: "크럼비를 열어 두면 일정이 끝났을 때 알려드려요. 일정 이름은 알림에 넣지 않아요.",
  default: "일정이 끝난 뒤 크럼비를 열면 PC 알림으로 물어봐요.",
  denied: "브라우저에서 알림을 막아 두었어요. 주소창 왼쪽 아이콘을 눌러 알림을 허용해 주세요.",
  unsupported: "이 브라우저에서는 PC 알림을 쓸 수 없어요.",
};

export function DesktopNotifySetting() {
  const { permission, askPermission } = useCheckIn();
  return (
    <div className="row between" style={{ flexWrap: "nowrap" }}>
      <div>
        <strong>PC 알림</strong>
        <div className="muted small">{help[permission]}</div>
      </div>
      {permission === "default" ? (
        <button className="btn btn-outline btn-sm" type="button" style={{ flex: "none" }} onClick={() => void askPermission()}>
          알림 받기
        </button>
      ) : (
        <span className="badge" style={{ flex: "none" }}>
          {permission === "granted" ? "켜짐" : "꺼짐"}
        </span>
      )}
    </div>
  );
}
