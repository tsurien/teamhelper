"use client";

import { useEffect, useState } from "react";
import { Icon } from "../../../../_components/Icon";
import { ErrorText, Polaroid, Tape } from "../../../../_components/ui";
import { api, download, sendJson } from "../../../../_lib/api";
import { fmtDate, shortDate } from "../../../../_lib/format";
import { usePet } from "../../../../_lib/pet";
import type { Album, AlbumPage } from "../../../../_lib/types";
import { useAction } from "../../../../_lib/useApi";
import type { AlbumPhoto } from "../page";
import styles from "../album.module.css";

const POLL_MS = 1500;
const layoutOf = (count: number): AlbumPage["layout"] => (count === 1 ? "single" : count === 2 ? "two" : "grid");

type Props = {
  album: Album;
  photos: Map<string, AlbumPhoto>;
  onChange: (next: Album) => void;
  onRestart: () => void;
};

/** 목록에서 i번째 항목을 by만큼 옮긴다 */
function moved<T>(xs: T[], i: number, by: number) {
  const next = [...xs];
  const [x] = next.splice(i, 1);
  next.splice(i + by, 0, x);
  return next;
}

/** 앨범 미리보기·PDF (FR-059~FR-063). 확정하면 PDF를 만들어 바로 내려받는다. 보관·완료 알림·재진입은 없다 */
export function AlbumPreview({ album, photos, onChange, onRestart }: Props) {
  const pet = usePet();
  const url = `/pets/${pet.id}/albums/${album.id}`;
  const [downloaded, setDownloaded] = useState(false);
  const { run, busy, error } = useAction();
  const { status } = album;
  const waiting = status === "preparing" || status === "rendering";
  const renderFailed = status === "failed" && album.pages.length > 0;
  const editable = status === "review" || renderFailed;
  const setPages = (pages: AlbumPage[]) => onChange({ ...album, pages });
  const patch = (i: number, next: Partial<AlbumPage>) => setPages(album.pages.map((p, j) => (j === i ? { ...p, ...next } : p)));

  // 준비나 PDF 만들기가 끝날 때까지 상태를 물어본다
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(() => {
      api<Album>(url).then(
        (next) => next.status !== status && onChange(next),
        () => undefined, // 잠깐 끊겨도 다음 차례에 다시 묻는다
      );
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [waiting, status, url, onChange]);

  const approve = () =>
    run(async () => {
      const pages = album.pages.map((p) => ({ ...p, text: p.text?.trim() || null }));
      onChange(await sendJson<Album>("POST", `${url}/approval`, { title: album.title.trim(), pages }, crypto.randomUUID()));
    });

  const dateOf = (page: AlbumPage) => photos.get(page.photo_ids[0])?.date;
  const srcOf = (id: string) => photos.get(id)?.photo.thumbnail_url ?? `/api/v1/pets/${pet.id}/photos/${id}/image?size=thumbnail`;
  const cover = album.pages.at(0)?.photo_ids.at(0);

  return (
    <>
      <ErrorText>{error}</ErrorText>
      {status === "review" && (
        <div className="notice is-warm">
          <Icon name="pencil" />
          <div className="row between" style={{ flex: 1 }}>
            <span>이렇게 붙여봤어요. 순서와 글을 확인해 주세요. 확정하기 전에는 PDF를 만들지 않아요.</span>
            <span className="row">
              <button className="btn btn-ghost btn-sm" type="button" onClick={onRestart}>
                사진 다시 고르기
              </button>
              <button className="btn btn-primary btn-sm" type="button" disabled={busy || album.pages.length === 0 || !album.title.trim()} onClick={() => void approve()}>
                확정하고 PDF 만들기
              </button>
            </span>
          </div>
        </div>
      )}
      {waiting && (
        <div className="notice" role="status">
          <span className="typing" aria-hidden="true">
            <i />
            <i />
            <i />
          </span>
          <div className="row between" style={{ flex: 1 }}>
            <span>{status === "preparing" ? "크럼비가 사진을 붙이고 있어요…" : "크럼비가 PDF를 만들고 있어요."} 이 화면을 벗어나면 만들기가 취소돼요.</span>
            <button className="btn btn-ghost btn-sm" type="button" onClick={onRestart}>
              취소하기
            </button>
          </div>
        </div>
      )}
      {status === "failed" && (
        <div className="notice is-warm" role="alert">
          <Icon name="alert" />
          <div className="row between" style={{ flex: 1 }}>
            <span>{renderFailed ? "PDF를 만들지 못했어요. 고친 순서와 글은 그대로 있어요." : "앨범을 구성하지 못했어요. 잠시 뒤 다시 시도해 주세요."}</span>
            <button className="btn btn-primary btn-sm" type="button" disabled={busy} onClick={() => (renderFailed ? void approve() : onRestart())}>
              다시 시도하기
            </button>
          </div>
        </div>
      )}
      {status === "completed" && (
        <div className="notice" role="status">
          <Icon name="check" />
          <div className="row between" style={{ flex: 1 }}>
            <span>
              {downloaded
                ? "앨범 PDF를 내려받았어요. 크럼비에는 남겨두지 않아요."
                : "앨범 PDF가 준비됐어요. 지금 내려받아 주세요. 이 화면을 벗어나면 다시 받을 수 없어요."}
            </span>
            {downloaded ? (
              <button className="btn btn-outline btn-sm" type="button" onClick={onRestart}>
                새 앨범 만들기
              </button>
            ) : (
              <button
                className="btn btn-primary btn-sm"
                type="button"
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    await download(`${url}/file`, `${album.title}.pdf`);
                    setDownloaded(true);
                  })
                }
              >
                <Icon name="download" size={16} /> PDF 내려받기
              </button>
            )}
          </div>
        </div>
      )}

      <section className={styles.cover}>
        <Tape pos="corner-tl" />
        <Tape pos="corner-tr" index={1} />
        {cover && (
          <div className={styles.coverPhoto}>
            <Polaroid src={srcOf(cover)} alt="앨범 표지 사진" />
          </div>
        )}
        {editable ? (
          <div className="field" style={{ width: "min(360px, 100%)" }}>
            <label htmlFor="album-title">앨범 제목</label>
            <input id="album-title" className="input" maxLength={60} value={album.title} onChange={(e) => onChange({ ...album, title: e.target.value })} />
          </div>
        ) : (
          <h1>
            <span className="highlight">{album.title}</span>
          </h1>
        )}
        <p className="muted num">
          {fmtDate(album.period_start, true)} ~ {fmtDate(album.period_end, true)}
        </p>
      </section>

      {album.pages.map((page, i) => (
        <section key={[...page.photo_ids].sort()[0]} className={styles.page} aria-label={`${i + 1}쪽`}>
          <div className="row between">
            <span className="muted small num">
              {i + 1}쪽{dateOf(page) && ` · ${shortDate(dateOf(page) ?? "")}`}
            </span>
            {editable && (
              <span className="row" style={{ gap: 0 }}>
                <button className="btn btn-ghost btn-sm" type="button" disabled={i === 0} onClick={() => setPages(moved(album.pages, i, -1))}>
                  앞으로
                </button>
                <button className="btn btn-ghost btn-sm" type="button" disabled={i === album.pages.length - 1} onClick={() => setPages(moved(album.pages, i, 1))}>
                  뒤로
                </button>
                <button className="btn btn-ghost btn-sm" type="button" onClick={() => setPages(album.pages.filter((_, j) => j !== i))}>
                  이 쪽 빼기
                </button>
              </span>
            )}
          </div>
          <div className={styles.photos}>
            {page.photo_ids.map((id, k) => (
              <div key={id} className="stack" style={{ gap: "var(--space-1)" }}>
                <Polaroid src={srcOf(id)} alt={`${i + 1}쪽 ${k + 1}번째 사진`} ratio="4 / 3" />
                {editable && (
                  <span className="row" style={{ justifyContent: "center", gap: 0 }}>
                    <button className="icon-btn" type="button" aria-label={`${i + 1}쪽 ${k + 1}번째 사진 앞으로`} disabled={k === 0} onClick={() => patch(i, { photo_ids: moved(page.photo_ids, k, -1) })}>
                      <Icon name="left" size={16} />
                    </button>
                    <button
                      className="icon-btn"
                      type="button"
                      aria-label={`${i + 1}쪽 ${k + 1}번째 사진 뒤로`}
                      disabled={k === page.photo_ids.length - 1}
                      onClick={() => patch(i, { photo_ids: moved(page.photo_ids, k, 1) })}
                    >
                      <Icon name="right" size={16} />
                    </button>
                    {page.photo_ids.length > 1 && (
                      <button
                        className="icon-btn"
                        type="button"
                        aria-label={`${i + 1}쪽 ${k + 1}번째 사진 빼기`}
                        onClick={() => {
                          const photo_ids = page.photo_ids.filter((x) => x !== id);
                          patch(i, { photo_ids, layout: layoutOf(photo_ids.length) });
                        }}
                      >
                        <Icon name="x" size={16} />
                      </button>
                    )}
                  </span>
                )}
              </div>
            ))}
          </div>
          {editable ? (
            <div className="field">
              <label htmlFor={`album-text-${i}`}>{i + 1}쪽 글</label>
              <textarea
                id={`album-text-${i}`}
                maxLength={500}
                className="input"
                rows={2}
                style={{ padding: "var(--space-3) var(--space-4)", resize: "vertical" }}
                placeholder="비워두면 사진만 넣어요"
                value={page.text ?? ""}
                onChange={(e) => patch(i, { text: e.target.value })}
              />
            </div>
          ) : (
            page.text && <p className={styles.text}>{page.text}</p>
          )}
        </section>
      ))}

      {album.pages.length === 0 && status === "review" && <p className="muted">남은 쪽이 없어요. 사진을 다시 골라주세요.</p>}
      <p className="help">앨범은 크럼비에 따로 모아두지 않아요. 이 화면을 벗어나면 고친 내용이 사라져요. 내려받은 파일은 나중에 기록을 고쳐도 바뀌지 않아요.</p>
    </>
  );
}
