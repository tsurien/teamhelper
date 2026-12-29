"use client";

import Link from "next/link";
import { use, useState } from "react";
import { Icon } from "../../_components/Icon";
import { EmptyState, ErrorText, LoadState, PageHeader } from "../../_components/ui";
import { sendJson } from "../../_lib/api";
import { addDays, firstParam, toIso, type SearchParams } from "../../_lib/format";
import { usePet } from "../../_lib/pet";
import type { FeedMonth, FeedPost, FeedSearchResult, Page, SearchConditions } from "../../_lib/types";
import { useAction, useApi, useList } from "../../_lib/useApi";
import { SearchChips } from "./_components/SearchChips";
import { PostTile, tileId } from "./_components/PostTile";
import { PostViewer } from "./_components/PostViewer";
import styles from "./feed.module.css";

const PAGE_SIZE = 24; // 4열·3열 그리드에서 모두 줄이 맞는 수
const monthLabel = (ym: string) => `${ym.slice(0, 4)}년 ${Number(ym.slice(5, 7))}월`;
const lastDay = (ym: string) => addDays(toIso(new Date(Number(ym.slice(0, 4)), Number(ym.slice(5, 7)), 1)), -1);

/** 통합 피드: 사진과 기록을 최신순 그리드로 보고, 누르면 상세 창이 열린다 (FR-028~FR-038, FR-041) */
export default function FeedPage({ searchParams }: { searchParams: SearchParams }) {
  const pet = usePet();
  const initialId = firstParam(use(searchParams).post) ?? null;
  const [openId, setOpenId] = useState<string | null>(initialId);
  const [q, setQ] = useState("");
  const [month, setMonth] = useState(""); // 빈 값 = 전체 기간
  const [found, setFound] = useState<FeedSearchResult | null>(null); // 검색 중일 때만 있다
  const searching = useAction();

  const months = useApi<Page<FeedMonth>>(`/pets/${pet.id}/feed/months`);
  const period = month ? `&date_from=${month}-01&date_to=${lastDay(month)}` : "";
  const feed = useList<FeedPost>(`/pets/${pet.id}/feed?limit=${PAGE_SIZE}${period}`);
  const list = found ? found.items : (feed.items ?? []);
  const inList = list.find((p) => p.id === openId);
  // 다른 화면에서 링크로 왔을 때처럼 목록에 없는 게시물은 따로 읽는다
  const single = useApi<FeedPost>(openId && !inList ? `/pets/${pet.id}/feed-posts/${openId}` : null);
  const open = inList ?? (openId ? single.data : null);

  const search = (body: { query?: string; conditions?: SearchConditions; cursor?: string }) =>
    searching.run(async () => {
      const page = await sendJson<FeedSearchResult>("POST", `/pets/${pet.id}/feed-searches`, { limit: PAGE_SIZE, ...body });
      setFound((old) => (body.cursor && old ? { ...page, items: [...old.items, ...page.items] } : page));
    });

  const clearSearch = () => {
    setFound(null);
    setQ("");
    searching.clear();
  };

  /** 상세에서 고치거나 지운 결과를 목록에 반영한다. post가 없으면 삭제한 것이다 */
  const changed = (id: string, post: FeedPost | null) => {
    const apply = (items: FeedPost[]) =>
      items
        .flatMap((p) => (p.id !== id ? [p] : post ? [post] : []))
        .sort((a, b) => b.activity_date.localeCompare(a.activity_date) || b.posted_at.localeCompare(a.posted_at));
    if (found) setFound({ ...found, items: apply(found.items) });
    feed.setItems(apply);
    if (!inList) single.setData(post);
    void months.reload();
  };

  const close = () => {
    if (openId) document.getElementById(tileId(openId))?.focus();
    setOpenId(null);
    window.history.replaceState(null, "", "/feed");
  };

  const hasMore = found ? found.next_cursor !== null : feed.hasMore;
  const total = months.data?.items.reduce((sum, m) => sum + (!month || m.month === month ? m.post_count : 0), 0);

  return (
    <>
      <PageHeader
        title="통합 피드"
        desc="챗봇에 남긴 사진과 기록이 한곳에 모여요."
        actions={
          <>
            <Link href="/feed/album" className="btn btn-outline">
              <Icon name="book" /> 앨범 만들기
            </Link>
            <Link href="/chat" className="btn btn-primary">
              <Icon name="camera" /> 챗봇으로 기록하기
            </Link>
          </>
        }
      />

      {/* 자연어 복합 검색 (FR-041, API-040) */}
      <div className="stack" style={{ marginBottom: "var(--space-4)", gap: "var(--space-2)" }}>
        <form
          className="composer-box"
          style={{ alignItems: "center", paddingLeft: "var(--space-3)" }}
          role="search"
          onSubmit={(e) => {
            e.preventDefault();
            if (q.trim()) void search({ query: q.trim() });
            else clearSearch();
          }}
        >
          <Icon name="search" className="muted" />
          <label htmlFor="feed-q" className="sr-only">
            피드 검색
          </label>
          <input
            id="feed-q"
            className="input"
            style={{ border: 0, background: "transparent", minHeight: 42, padding: "0 var(--space-2)" }}
            placeholder="작년 여름 바다 사진"
            maxLength={200}
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <button type="submit" className="btn btn-secondary btn-sm" disabled={searching.busy}>
            {searching.busy ? "찾는 중" : "찾기"}
          </button>
        </form>
        {found && (
          <div className="row">
            <SearchChips conditions={found.conditions} onChange={(conditions) => (conditions ? void search({ conditions }) : clearSearch())} />
            <button type="button" className="btn btn-ghost btn-sm" onClick={clearSearch}>
              조건 지우기
            </button>
          </div>
        )}
        <ErrorText>{searching.error}</ErrorText>
        <p className="help">
          날짜, 기록, 태그, 연결한 활동으로 찾아요. 기록에 없는 사진 속 장면은 추측하지 않아요. 조건을 바꿔가며 찾으려면{" "}
          <Link href="/chat" className="link">
            챗봇에서 이어서 검색
          </Link>
          해 보세요.
        </p>
      </div>

      <div className="row between" style={{ marginBottom: "var(--space-3)" }}>
        <span className="muted small num" role="status">
          최신순 · 게시물 {found ? `${list.length}개${hasMore ? " 이상" : ""}` : `${total ?? 0}개`}
        </span>
        {!found && (
          <div className="row">
            <label htmlFor="feed-month" className="small">
              기간
            </label>
            <select id="feed-month" className="input" style={{ width: "auto" }} value={month} onChange={(e) => setMonth(e.target.value)}>
              <option value="">전체 기간</option>
              {months.data?.items.map((m) => (
                <option key={m.month} value={m.month}>
                  {monthLabel(m.month)} ({m.post_count})
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      {!found && !feed.items ? (
        <LoadState error={feed.error} onRetry={feed.reload} />
      ) : list.length === 0 ? (
        found ? (
          <EmptyState title="조건에 맞는 기록이 없어요" desc="기간이나 조건을 줄여보세요. 사진에 설명이나 태그를 적어두면 다음에 더 쉽게 찾을 수 있어요." />
        ) : (
          <EmptyState title="아직 기록이 없어요" desc="챗봇에 사진이나 오늘 있었던 일을 알려주세요." />
        )
      ) : (
        <div className="stack">
          <div className={styles.grid}>
            {list.map((p) => (
              <PostTile key={p.id} post={p} onOpen={() => setOpenId(p.id)} />
            ))}
          </div>
          {hasMore && (
            <button
              className="btn btn-outline"
              type="button"
              style={{ justifySelf: "center" }}
              disabled={feed.loadingMore || searching.busy}
              onClick={() => (found?.next_cursor ? void search({ conditions: found.conditions, cursor: found.next_cursor }) : void feed.more())}
            >
              이전 기록 더 보기
            </button>
          )}
          <ErrorText>{found ? "" : feed.error}</ErrorText>
        </div>
      )}

      {openId && !open && single.error && (
        <p className="help is-error" role="alert">
          게시물을 찾을 수 없어요. 이미 삭제했을 수 있어요.
        </p>
      )}
      {open && <PostViewer post={open} list={list} onMove={setOpenId} onClose={close} onChanged={changed} />}
    </>
  );
}
