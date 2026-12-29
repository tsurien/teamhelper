"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { EmptyState } from "../_components/ui";
import { ApiError, sendJson } from "../_lib/api";

/** 확인 메일의 링크로 열리는 화면. 로그인하지 않아도 된다 (FR-007, API-012) */
export default function NotificationEmailPage() {
  const [token, setToken] = useState<string | null>(null);
  const [state, setState] = useState<"ready" | "sending" | "done" | "invalid" | "failed">("ready");

  useEffect(() => {
    setToken(new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "");
  }, []);

  // 메일 앱이 링크를 미리 열어도 확인되지 않도록 사람이 누를 때만 보낸다
  const confirm = async () => {
    setState("sending");
    try {
      await sendJson<void>("POST", "/notification-email-verifications", { token });
      window.history.replaceState(null, "", "/notification-email");
      setState("done");
    } catch (error) {
      setState(error instanceof ApiError && error.status === 400 ? "invalid" : "failed");
    }
  };

  const toAccount = (
    <Link className="btn btn-primary" href="/account#notify-email">
      내 계정으로 가기
    </Link>
  );

  return (
    <main style={{ display: "grid", placeItems: "center", minHeight: "100dvh", padding: "var(--space-4)" }}>
      {token === null ? null : state === "done" ? (
        <EmptyState title="이메일을 확인했어요" desc="내 계정에서 이메일 알림을 켜면 일정 알림을 메일로도 받아요." action={toAccount} />
      ) : state === "invalid" || token === "" ? (
        <EmptyState title="확인 링크가 만료됐거나 이미 사용됐어요" desc="내 계정에서 확인 메일을 다시 보내 주세요." action={toAccount} />
      ) : (
        <EmptyState
          title="알림 받을 이메일이 맞나요?"
          desc={state === "failed" ? "확인하지 못했어요. 잠시 뒤 다시 시도해 주세요." : "아래 버튼을 누르면 이 주소로 알림을 받을 수 있어요."}
          action={
            <button className="btn btn-primary" type="button" disabled={state === "sending"} onClick={() => void confirm()}>
              이 이메일로 알림 받기
            </button>
          }
        />
      )}
    </main>
  );
}
