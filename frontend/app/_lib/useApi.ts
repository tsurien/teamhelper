"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import type { Page } from "./types";

const messageOf = (error: unknown) => (error instanceof ApiError ? error.message : "연결하지 못했어요. 인터넷을 확인하고 다시 시도해 주세요.");

/** 조회. path가 바뀌면 다시 읽고, 늦게 온 이전 응답은 버린다. path가 null이면 읽지 않는다. */
export function useApi<T>(path: string | null) {
  const [state, setState] = useState<{ path: string | null; data: T | null; error: string }>({ path: null, data: null, error: "" });
  const latest = useRef(0);

  const reload = useCallback(async () => {
    if (path === null) return;
    const turn = ++latest.current;
    try {
      const data = await api<T>(path);
      if (turn === latest.current) setState({ path, data, error: "" });
    } catch (error) {
      if (turn === latest.current) setState((s) => ({ path, data: s.path === path ? s.data : null, error: messageOf(error) }));
    }
  }, [path]);

  useEffect(() => {
    void reload();
    return () => {
      latest.current++;
    };
  }, [reload]);

  const setData = useCallback((data: T | null) => setState({ path, data, error: "" }), [path]);

  const isCurrent = state.path === path;
  return { data: isCurrent ? state.data : null, error: isCurrent ? state.error : "", loading: path !== null && !isCurrent, reload, setData };
}

/** 커서로 이어 읽는 목록. path에는 cursor를 뺀 조건만 적는다. */
export function useList<T>(path: string | null) {
  const { data, error, loading, reload, setData } = useApi<Page<T>>(path);
  const action = useAction();
  const next = data?.next_cursor ?? null;

  const more = () =>
    action.run(async () => {
      if (!path || !data || !next) return;
      const page = await api<Page<T>>(`${path}${path.includes("?") ? "&" : "?"}cursor=${encodeURIComponent(next)}`);
      setData({ items: [...data.items, ...page.items], next_cursor: page.next_cursor });
    });

  return {
    items: data?.items ?? null,
    error: error || action.error,
    loading,
    hasMore: next !== null,
    loadingMore: action.busy,
    more,
    reload,
    /** 저장하거나 지운 결과를 다시 읽지 않고 목록에 반영한다 */
    setItems: (change: (items: T[]) => T[]) => data && setData({ ...data, items: change(data.items) }),
  };
}

/** 저장·삭제처럼 한 번씩 보내는 요청. 보내는 동안 다시 누르지 못하게 하고, 실패하면 문구를 준다. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const running = useRef(false);

  const run = useCallback(async (work: () => Promise<void>, onError?: (error: ApiError) => boolean) => {
    if (running.current) return false;
    running.current = true;
    setBusy(true);
    setError("");
    try {
      await work();
      return true;
    } catch (error) {
      // onError가 true를 주면 화면이 직접 처리한 오류다
      if (!(error instanceof ApiError && onError?.(error))) setError(messageOf(error));
      return false;
    } finally {
      running.current = false;
      setBusy(false);
    }
  }, []);

  return { run, busy, error, clear: useCallback(() => setError(""), []) };
}
