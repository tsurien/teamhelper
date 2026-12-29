"use client";

import { ErrorText } from "../../_components/ui";
import { api, sendJson } from "../../_lib/api";
import type { Me } from "../../_lib/types";
import { useAction } from "../../_lib/useApi";

/** 카카오·구글 없이 들어가는 개발용 로그인. DEV_LOGIN_ENABLED를 켠 내 PC에서만 보인다. 이름이 같으면 같은 회원이다. */
export function DevLogin() {
  const { run, busy, error } = useAction();
  return (
    <form
      className="stack"
      style={{ gap: "var(--space-2)" }}
      onSubmit={(e) => {
        e.preventDefault();
        const name = String(new FormData(e.currentTarget).get("name"));
        void run(async () => {
          await sendJson<void>("POST", "/auth/dev-login", { provider: "kakao", name });
          const me = await api<Me>("/me");
          window.location.replace(me.pet_id ? "/" : "/account/pets");
        });
      }}
    >
      <label className="small" htmlFor="dev-name">
        개발용 로그인 (영어 소문자·숫자 이름)
      </label>
      <div className="row" style={{ flexWrap: "nowrap" }}>
        <input id="dev-name" name="name" className="input" required pattern="[a-z0-9\-]{1,30}" defaultValue="tester" />
        <button className="btn btn-outline" type="submit" disabled={busy} style={{ flex: "none" }}>
          들어가기
        </button>
      </div>
      <ErrorText>{error}</ErrorText>
    </form>
  );
}
