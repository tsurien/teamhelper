"use client";

import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { calendarHref } from "./format";
import { usePetState } from "./pet";
import type { CheckIn } from "./types";

const EVERY_MS = 5 * 60_000;
const SEEN_KEY = "crumbie-check-in-seen";

type Permission = NotificationPermission | "unsupported";
type State = {
  checkIn: CheckIn | null;
  /** 답했으면 화면에서 바로 내린다 */
  answered: () => void;
  permission: Permission;
  /** 버튼을 눌렀을 때만 부른다. 브라우저가 누르지 않은 요청을 막는다 */
  askPermission: () => Promise<void>;
};

const Ctx = createContext<State | null>(null);

const wasShown = (key: string) => {
  try {
    return localStorage.getItem(SEEN_KEY) === key;
  } catch {
    return false;
  }
};

/** 윈도우 알림을 띄운다. 같은 알림은 이 브라우저에서 한 번만 띄운다 */
function popUp(checkIn: CheckIn) {
  if (wasShown(checkIn.key)) return;
  try {
    const popup = new Notification(checkIn.title, { body: checkIn.body, tag: checkIn.key });
    popup.onclick = () => {
      window.focus();
      popup.close();
      window.location.assign(checkIn.conversation_id ? `/chat?session=${checkIn.conversation_id}` : calendarHref({ id: checkIn.key.split(":")[0], date: checkIn.target_date }));
    };
    localStorage.setItem(SEEN_KEY, checkIn.key);
  } catch {
    // 알림을 띄우지 못해도 챗봇과 받은 알림에는 남아 있다
  }
}

/** 접속했을 때와 화면을 다시 볼 때, 끝난 일정이 있는지 서버에 묻는다 */
export function CheckInProvider({ children }: { children: React.ReactNode }) {
  const { pet, reloadUnread } = usePetState();
  const petId = pet?.id;
  const [checkIn, setCheckIn] = useState<CheckIn | null>(null);
  const [permission, setPermission] = useState<Permission>("unsupported");
  const busy = useRef(false);

  useEffect(() => {
    if ("Notification" in window) setPermission(Notification.permission);
  }, []);

  const check = useCallback(async () => {
    if (!petId || busy.current) return;
    busy.current = true;
    try {
      const { check_in } = await api<{ check_in: CheckIn | null }>(`/pets/${petId}/check-in`, { method: "POST" });
      setCheckIn(check_in);
      if (check_in?.kind === "ask") void reloadUnread();
    } catch {
      // 다음에 다시 묻는다
    } finally {
      busy.current = false;
    }
  }, [petId, reloadUnread]);

  useEffect(() => {
    void check();
    const onVisible = () => document.visibilityState === "visible" && void check();
    const timer = setInterval(() => void check(), EVERY_MS);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [check]);

  // 나중에 알림을 허용해도 아직 답하지 않은 질문이 있으면 바로 띄운다
  useEffect(() => {
    if (checkIn && permission === "granted") popUp(checkIn);
  }, [checkIn, permission]);

  const askPermission = useCallback(async () => setPermission(await Notification.requestPermission()), []);
  const answered = useCallback(() => setCheckIn(null), []);

  return <Ctx.Provider value={{ checkIn, answered, permission, askPermission }}>{children}</Ctx.Provider>;
}

export function useCheckIn() {
  const state = useContext(Ctx);
  if (!state) throw new Error("CheckInProvider 안에서만 쓸 수 있어요.");
  return state;
}
