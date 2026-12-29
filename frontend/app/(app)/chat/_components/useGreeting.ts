"use client";

import { useEffect, useState } from "react";
import { today } from "../../../_lib/format";
import type { Greeting } from "../../../_lib/types";
import { useApi } from "../../../_lib/useApi";

const KEEP = 30;
type Shown = Record<string, string>; // 인사의 key와 처음 보여 준 날

function read(name: string): Shown {
  try {
    return JSON.parse(localStorage.getItem(name) ?? "{}") as Shown;
  } catch {
    return {}; // 저장된 값을 읽지 못해도 인사는 한다
  }
}

/** 지난 기록을 보고 건네는 첫인사. 같은 인사는 하루만 하고, 답하지 않아도 다음 날 다시 묻지 않는다 */
export function useGreeting(petId: string, enabled: boolean) {
  const name = `crumbie-greeting-${petId}`;
  const [seen, setSeen] = useState<string | null>(null);

  useEffect(() => {
    if (!enabled) return setSeen(null); // 새 대화를 열 때마다 새로 읽는다
    const old = Object.entries(read(name)).filter(([, day]) => day !== today());
    setSeen(old.map(([key]) => `seen=${encodeURIComponent(key)}`).join("&"));
  }, [enabled, name]);

  const { data, error } = useApi<Greeting>(seen === null ? null : `/pets/${petId}/greeting?${seen}`);

  useEffect(() => {
    if (!data || !data.key.includes(":")) return;
    try {
      const rows = { [data.key]: today(), ...read(name) };
      localStorage.setItem(name, JSON.stringify(Object.fromEntries(Object.entries(rows).slice(-KEEP))));
    } catch {
      // 저장하지 못하면 다음 날 한 번 더 인사할 뿐이다
    }
  }, [data, name]);

  return { greeting: data, failed: Boolean(error) };
}
