"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../../../_components/Icon";
import { ErrorText, PageHeader, PhotoThumb } from "../../../_components/ui";
import { api, sendJson } from "../../../_lib/api";
import { addDays, shortDate, today } from "../../../_lib/format";
import { usePet } from "../../../_lib/pet";
import type { Album, FeedPost, Page, Photo } from "../../../_lib/types";
import { useAction, useApi } from "../../../_lib/useApi";
import { AlbumPreview } from "./_components/AlbumPreview";
import styles from "./album.module.css";

const MAX_ALBUM_PHOTOS = 30;
export type AlbumPhoto = { photo: Photo; date: string };

/** 앨범 만들기 (FR-058~FR-063, API-088, 096~099). 고르기부터 PDF까지 이 화면에서 끝나고, 벗어나면 남지 않는다 */
export default function AlbumPage() {
  const pet = usePet();
  const [album, setAlbum] = useState<Album | null>(null);
  const [photos, setPhotos] = useState<Map<string, AlbumPhoto>>(new Map());
  const openId = useRef<string | null>(null);

  const show = useCallback((next: Album | null) => {
    openId.current = next?.id ?? null;
    setAlbum(next);
  }, []);

  /** 만들던 앨범을 지운다. 화면을 닫는 중에도 보내지게 keepalive를 쓴다 */
  const discard = useCallback(() => {
    if (!openId.current) return;
    void api<void>(`/pets/${pet.id}/albums/${openId.current}`, { method: "DELETE", keepalive: true }).catch(() => undefined);
    openId.current = null;
  }, [pet.id]);

  useEffect(() => {
    window.addEventListener("pagehide", discard);
    return () => {
      window.removeEventListener("pagehide", discard);
      discard();
    };
  }, [discard]);

  return (
    <div className="stack-lg">
      <div>
        <Link href="/feed" className="btn btn-ghost btn-sm">
          <Icon name="left" size={18} /> 통합 피드
        </Link>
      </div>
      {/* 돌아왔을 때 고른 기간과 사진이 남아 있도록 숨기기만 한다 */}
      <div hidden={album !== null}>
        <AlbumRequest
          onCreated={(next, all) => {
            setPhotos(all);
            show(next);
            window.scrollTo(0, 0);
          }}
        />
      </div>
      {album && (
        <AlbumPreview
          album={album}
          photos={photos}
          onChange={show}
          onRestart={() => {
            discard();
            setAlbum(null);
          }}
        />
      )}
    </div>
  );
}

/** 한 번에 100개씩 끝까지 읽는다 */
async function readPosts(path: string) {
  const posts: FeedPost[] = [];
  let cursor: string | null = null;
  do {
    const page: Page<FeedPost> = await api(`${path}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
    posts.push(...page.items);
    cursor = page.next_cursor;
  } while (cursor);
  return posts;
}

/** 기간·주제·사진을 고르면 배열과 문구를 제안한다 (FR-058, FR-059) */
function AlbumRequest({ onCreated }: { onCreated: (album: Album, photos: Map<string, AlbumPhoto>) => void }) {
  const pet = usePet();
  const [from, setFrom] = useState(() => addDays(today(), -30));
  const [to, setTo] = useState(today);
  const [topic, setTopic] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [candidates, setCandidates] = useState<AlbumPhoto[] | null>(null);
  const loading = useAction();
  const creating = useAction();
  const { run: load } = loading;
  const reversed = from > to;

  useEffect(() => {
    if (!from || !to || from > to) return;
    let current = true;
    setCandidates(null);
    void (async () => {
      const posts = await readPosts(`/pets/${pet.id}/feed?limit=100&date_from=${from}&date_to=${to}`).catch(() => null);
      if (!current) return;
      if (!posts) return void load(() => Promise.reject(new Error("load")));
      const all = posts.reverse().flatMap((p) => p.photos.map((photo) => ({ photo, date: p.activity_date })));
      setCandidates(all);
      setPicked(all.slice(-MAX_ALBUM_PHOTOS).map((c) => c.photo.id));
    })();
    return () => {
      current = false;
    };
  }, [from, to, pet.id, load]);

  const tooMany = picked.length > MAX_ALBUM_PHOTOS;
  const problem = reversed
    ? "종료일이 시작일보다 빨라요. 기간을 확인해 주세요."
    : candidates?.length === 0
      ? "이 기간에는 피드에 저장한 사진이 없어요. 기간을 바꿔주세요."
      : tooMany
        ? `사진은 ${MAX_ALBUM_PHOTOS}장까지 넣을 수 있어요. ${picked.length - MAX_ALBUM_PHOTOS}장을 빼주세요.`
        : "";

  return (
    <>
      <PageHeader title="앨범 만들기" desc="피드에 저장한 사진과 기록으로 앨범 PDF를 만들어 바로 내려받아요." />

      <form
        className="stack-lg"
        onSubmit={(e) => {
          e.preventDefault();
          if (problem || !candidates || picked.length === 0) return;
          void creating.run(async () => {
            const album = await sendJson<Album>(
              "POST",
              `/pets/${pet.id}/albums`,
              { topic: topic.trim() || null, date_from: from, date_to: to, photo_ids: candidates.map((c) => c.photo.id).filter((id) => picked.includes(id)) },
              crypto.randomUUID(),
            );
            onCreated(album, new Map(candidates.map((c) => [c.photo.id, c])));
          });
        }}
      >
        <section className="card card-lg stack">
          <h2>기간과 주제</h2>
          <div className="grid-3">
            <div className="field">
              <label htmlFor="album-from">시작일</label>
              <input id="album-from" className="input" type="date" required max={today()} value={from} onChange={(e) => setFrom(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="album-to">종료일</label>
              <input id="album-to" className="input" type="date" required max={today()} value={to} onChange={(e) => setTo(e.target.value)} />
            </div>
            <div className="field">
              <label htmlFor="album-topic">주제 (선택)</label>
              <input id="album-topic" className="input" maxLength={60} value={topic} onChange={(e) => setTopic(e.target.value)} placeholder="겨울 여행" />
            </div>
          </div>
        </section>

        <section className="card card-lg stack">
          <div className="row between">
            <h2>사진 고르기</h2>
            <span className="row">
              <span className="muted small num" role="status">
                {candidates?.length ?? 0}장 중 {picked.length}장
              </span>
              <button className="btn btn-ghost btn-sm" type="button" onClick={() => setPicked((candidates ?? []).map((c) => c.photo.id))}>
                모두 고르기
              </button>
              <button className="btn btn-ghost btn-sm" type="button" onClick={() => setPicked([])}>
                모두 빼기
              </button>
            </span>
          </div>
          <ErrorText>{problem || loading.error}</ErrorText>
          {!reversed && !candidates && !loading.error && <p className="muted small">사진을 불러오는 중이에요</p>}
          {!reversed && candidates && candidates.length > 0 && (
            <div className={styles.picker}>
              {candidates.map(({ photo, date }) => (
                <label key={photo.id} className={styles.pick}>
                  <PhotoThumb src={photo.thumbnail_url} alt="" />
                  <span className="row small" style={{ gap: 6 }}>
                    <input
                      type="checkbox"
                      aria-label={`${shortDate(date)} 사진${photo.comment ? ` ${photo.comment}` : ""}`}
                      checked={picked.includes(photo.id)}
                      onChange={() => setPicked((xs) => (xs.includes(photo.id) ? xs.filter((x) => x !== photo.id) : [...xs, photo.id]))}
                    />
                    <span className="num">{shortDate(date)}</span>
                  </span>
                </label>
              ))}
            </div>
          )}
        </section>

        <div className="stack" style={{ gap: "var(--space-2)", justifyItems: "end" }}>
          <ErrorText>{creating.error}</ErrorText>
          <button className="btn btn-primary" type="submit" disabled={problem !== "" || !candidates || picked.length === 0 || creating.busy}>
            앨범 구성 제안받기
          </button>
          <p className="help">저장한 기록만 써요. 기록에 없는 일이나 건강 정보는 지어내지 않아요. 다음 화면에서 고친 뒤 만들 수 있어요.</p>
        </div>
      </form>
    </>
  );
}
