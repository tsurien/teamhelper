"use client";

import { use, useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../../_components/Icon";
import { ErrorText, LoadState, Mascot, Modal, PhotoThumb } from "../../_components/ui";
import { remove, sendForm, sendJson } from "../../_lib/api";
import { MAX_PHOTOS, addDays, dayOf, firstParam, today, type SearchParams } from "../../_lib/format";
import { IMAGE_TYPES, checkPhotos, fitPhoto } from "../../_lib/images";
import { useCheckIn } from "../../_lib/checkIn";
import { usePet } from "../../_lib/pet";
import type { ChatReply, Conversation, Message, PhotoUpload } from "../../_lib/types";
import { useAction, useList } from "../../_lib/useApi";
import { DocumentPanel } from "./_components/DocumentPanel";
import { MessageView, UserMessage } from "./_components/MessageView";
import { AiMessage } from "./_components/parts";
import { useGreeting } from "./_components/useGreeting";
import { useVoice } from "./_components/useVoice";

/** 챗봇 시작 안내·입력 예시 (FR-018). 사진 예시는 문장을 넣고 파일 고르기를 연다 */
const examples = [
  { icon: "📷", title: "사진 등록", text: "공원에서 산책하다가 친구를 만났어", photo: true },
  { icon: "🗂️", title: "여러 상황 사진", text: "오늘 공원에서 산책하고 병원도 다녀왔어", photo: true },
  { icon: "🐾", title: "활동 기록", text: "오늘 저녁에 40분 산책했어" },
  { icon: "⚖️", title: "건강 기록", text: "오늘 몸무게 4.2kg이고 기침을 두 번 했어" },
  { icon: "🗓️", title: "일정 등록", text: "다음 주 화요일 오후 3시에 발톱 정리 예약" },
  { icon: "🔎", title: "사진 찾기", text: "작년 여름 바다 사진 찾아줘" },
  { icon: "📖", title: "앨범 만들기", text: "지난 여행 사진으로 앨범 만들어줘" },
  { icon: "🍇", title: "위험 음식 질문", text: "강아지가 포도 먹어도 돼?" },
  { icon: "🩺", title: "질병 정보 질문", text: "슬개골 탈구가 뭐야?" },
];

type Attached = { file: File; url: string };
type Pending = { text: string; voice: boolean; photos: Attached[] };

const groupOf = (c: Conversation) => {
  const day = dayOf(c.last_message_at ?? c.created_at);
  if (day === today()) return "오늘";
  if (day === addDays(today(), -1)) return "어제";
  return day > addDays(today(), -7) ? "지난 7일" : "이전";
};

export default function ChatPage({ searchParams }: { searchParams: SearchParams }) {
  const pet = usePet();
  const [active, setActive] = useState<string | null>(firstParam(use(searchParams).session) || null);
  const [input, setInput] = useState("");
  const [voiceUsed, setVoiceUsed] = useState(false); // 음성을 글로 바꾼 입력인지 (FR-022)
  const [photos, setPhotos] = useState<Attached[]>([]);
  const [photoError, setPhotoError] = useState("");
  const [documentFile, setDocumentFile] = useState<File | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [showSessions, setShowSessions] = useState(false);
  const [deleting, setDeleting] = useState<Conversation | null>(null);

  const sessions = useList<Conversation>("/conversations?limit=30");
  const messages = useList<Message>(active ? `/conversations/${active}/messages?limit=30` : null);
  const latest = useRef(messages);
  latest.current = messages;
  const sending = useAction();
  const removing = useAction();
  const voice = useVoice(pet.id, (text) => {
    setInput((v) => (v.trim() ? `${v.trim()} ${text}` : text));
    setVoiceUsed(true);
  });

  const photoInput = useRef<HTMLInputElement>(null);
  const documentInput = useRef<HTMLInputElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const attempt = useRef({ body: "", key: "" }); // 실패한 요청을 다시 보내도 두 번 저장하지 않는다
  const uploaded = useRef<{ photos: Attached[]; key: string; id: string | null } | null>(null);

  const shown = messages.items ? [...messages.items].reverse() : [];
  const last = shown.at(-1);
  const title = sessions.items?.find((s) => s.id === active)?.title ?? (active ? "대화" : "새 대화");
  const groups = Array.from(new Set((sessions.items ?? []).map(groupOf)));

  useEffect(() => {
    if (last || pending || documentFile) end.current?.scrollIntoView({ block: "end" });
    // 새 메시지가 왔을 때만 내린다. 이전 메시지를 더 읽을 때는 그대로 둔다
  }, [last?.id, pending, documentFile, sending.busy]);

  const openSession = (id: string | null) => {
    setActive(id);
    setShowSessions(false);
    setInput("");
    setVoiceUsed(false);
    setPhotos([]);
    setPhotoError("");
    setDocumentFile(null);
    sending.clear();
    voice.cancel();
    window.history.replaceState(null, "", id ? `/chat?session=${id}` : "/chat");
  };

  const { reload: reloadMessages } = messages;
  const { reload: reloadSessions } = sessions;

  // 크럼비가 먼저 물은 것이 있으면 빈 첫 화면 대신 그 대화를 연다. 한 번만 하므로 새 대화를 막지 않는다
  const { checkIn, answered } = useCheckIn();
  const greeted = useRef<string | null>(null);
  const waiting = checkIn?.conversation_id ?? null;
  const idle = !active && !input && photos.length === 0 && !pending && !documentFile;
  useEffect(() => {
    if (!waiting || greeted.current === waiting) return;
    if (idle) {
      setActive(waiting);
      window.history.replaceState(null, "", `/chat?session=${waiting}`);
    }
    greeted.current = waiting;
    void reloadSessions();
  }, [waiting, idle, reloadSessions]);

  const { greeting, failed: noGreeting } = useGreeting(pet.id, !active && !pending && !documentFile);

  /** 첫 메시지를 보낼 때 대화를 만든다. 만든 뒤 전송이 실패해도 그 대화를 이어 쓴다 */
  const getConversation = async () => {
    if (active) return active;
    const { id } = await sendJson<Conversation>("POST", "/conversations", {});
    setActive(id);
    window.history.replaceState(null, "", `/chat?session=${id}`);
    return id;
  };

  const refresh = useCallback(async () => {
    await Promise.all([reloadMessages(), reloadSessions()]);
  }, [reloadMessages, reloadSessions]);

  /** 같은 내용을 다시 보내면 같은 키를 쓴다 */
  const post = async (path: string, body: object) => {
    const text = JSON.stringify([path, body]);
    if (attempt.current.body !== text) attempt.current = { body: text, key: crypto.randomUUID() };
    const reply = await sendJson<ChatReply>("POST", path, body, attempt.current.key);
    attempt.current = { body: "", key: "" };
    if (path.startsWith(`/conversations/${waiting}/`)) answered();
    void reloadSessions();
    // 첫 메시지면 보내는 사이에 대화가 새로 생겨 목록이 바뀌었으므로 지금 목록에 붙인다
    const now = latest.current;
    if (now.items) now.setItems((xs) => [reply.assistant_message, reply.user_message, ...xs]);
    else await now.reload();
  };

  const upload = async () => {
    // 같은 사진을 다시 보낼 때는 이미 올린 것을 쓴다
    const now = uploaded.current?.photos === photos ? uploaded.current : { photos, key: crypto.randomUUID(), id: null };
    uploaded.current = now;
    if (now.id) return now.id;
    const form = new FormData();
    for (const { file } of photos) form.append("files", await fitPhoto(file), file.name);
    const { id } = await sendForm<PhotoUpload>(`/pets/${pet.id}/photo-uploads`, form, now.key);
    now.id = id;
    return id;
  };

  const send = () => {
    const text = input.trim();
    if (!text && photos.length === 0) return;
    setPending({ text, voice: voiceUsed, photos });
    setInput("");
    void sending
      .run(async () => {
        const photo_upload_id = photos.length > 0 ? await upload() : null;
        const conversation = await getConversation();
        await post(`/conversations/${conversation}/messages`, {
          content: text || null,
          input_source: voiceUsed ? "voice" : "text",
          photo_upload_id,
        });
      })
      .then((ok) => {
        setPending(null);
        if (!ok) return setInput((v) => v || text); // 적은 글을 잃지 않게 돌려놓는다
        photos.forEach((p) => URL.revokeObjectURL(p.url));
        uploaded.current = null;
        setPhotos([]);
        setVoiceUsed(false);
      });
  };

  /** 이어 묻기 버튼. 입력창에 적던 글과 사진은 그대로 둔다 */
  const ask = (text: string) => {
    setPending({ text, voice: false, photos: [] });
    void sending
      .run(() => post(`/conversations/${active}/messages`, { content: text, input_source: "text", photo_upload_id: null }))
      .then(() => setPending(null));
  };

  const attach = (files: File[]) => {
    const problem = checkPhotos([...photos.map((p) => p.file), ...files]);
    setPhotoError(problem);
    if (!problem) setPhotos((xs) => [...xs, ...files.map((file) => ({ file, url: URL.createObjectURL(file) }))]);
  };

  const attachDocument = (file: File) => {
    const problem = checkPhotos([file]);
    setPhotoError(problem);
    if (!problem) setDocumentFile(file);
  };

  const recording = voice.state !== "idle";

  return (
    <div className="chat-layout">
      {/* 과거 대화 목록 (FR-025, FR-026) */}
      <aside className={`card chat-sessions${showSessions ? " is-open" : ""}`} aria-label="대화 목록">
        <strong className="small">대화 목록</strong>
        <button className="btn btn-primary btn-block" type="button" onClick={() => openSession(null)}>
          <Icon name="plus" /> 새 대화
        </button>
        <div className="list">
          {sessions.error && <LoadState error={sessions.error} onRetry={() => void sessions.reload()} />}
          {groups.map((g) => (
            <div key={g}>
              <div className="session-group">{g}</div>
              {(sessions.items ?? [])
                .filter((s) => groupOf(s) === g)
                .map((s) => (
                  <div key={s.id} className="row" style={{ flexWrap: "nowrap", gap: 0 }}>
                    <button type="button" className={`session-item${active === s.id ? " is-active" : ""}`} onClick={() => openSession(s.id)}>
                      <span className="grow ellipsis">{s.title}</span>
                      <span className="tiny num">
                        {Number(dayOf(s.last_message_at ?? s.created_at).slice(5, 7))}.{Number(dayOf(s.last_message_at ?? s.created_at).slice(8))}
                      </span>
                    </button>
                    <button type="button" className="icon-btn" aria-label={`${s.title} 대화 삭제`} onClick={() => setDeleting(s)}>
                      <Icon name="trash" size={16} />
                    </button>
                  </div>
                ))}
            </div>
          ))}
          {sessions.hasMore && (
            <button className="btn btn-ghost btn-sm btn-block" type="button" disabled={sessions.loadingMore} onClick={() => void sessions.more()}>
              이전 대화 더 보기
            </button>
          )}
        </div>
      </aside>

      <section className="card chat-main">
        <div className="row" style={{ padding: "var(--space-2) var(--space-4)", minHeight: 56, borderBottom: "1px solid var(--color-border)", flexWrap: "nowrap" }}>
          <button className="icon-btn chat-mobile-bar" type="button" aria-label="대화 목록" aria-expanded={showSessions} onClick={() => setShowSessions((v) => !v)}>
            <Icon name="chat" />
          </button>
          <h1 className="ellipsis" style={{ font: "var(--text-h3)" }}>
            {title}
          </h1>
        </div>

        <div className="chat-scroll">
          <div className="chat-inner">
            {active ? (
              <>
                {messages.hasMore && (
                  <button className="btn btn-ghost btn-sm" type="button" disabled={messages.loadingMore} onClick={() => void messages.more()}>
                    이전 메시지 더 보기
                  </button>
                )}
                {!messages.items && !pending && (messages.loading || messages.error) && <LoadState error={messages.error} onRetry={() => void messages.reload()} />}
                {shown.map((m) => (
                  <MessageView
                    key={m.id}
                    message={m}
                    isLast={m.id === last?.id && !documentFile}
                    busy={sending.busy}
                    onAction={(action_id) => void sending.run(() => post(`/conversations/${active}/actions`, { action_id }))}
                    onAsk={ask}
                    onRefresh={() => void refresh()}
                  />
                ))}
              </>
            ) : pending || documentFile ? null : (
              <div className="chat-welcome">
                <Mascot size={64} />
                <h2 aria-live="polite" style={{ minHeight: "1.5em", maxWidth: 560, wordBreak: "keep-all" }}>
                  {greeting?.text ?? (noGreeting ? "반가워요! 무엇이든 들려주세요." : "")}
                </h2>
                {greeting && greeting.replies.length > 0 && (
                  <div className="row" style={{ justifyContent: "center" }}>
                    {greeting.replies.map((r) => (
                      <button
                        key={r.label}
                        type="button"
                        className="btn btn-outline btn-sm"
                        onClick={() => {
                          setInput(r.text);
                          document.getElementById("chat-input")?.focus();
                        }}
                      >
                        {r.label}
                      </button>
                    ))}
                  </div>
                )}
                <p className="muted small">
                  사진과 활동, 건강, 일정은 알려주시면 바로 저장해요.
                  <br />
                  여러 상황이 섞인 사진과 진료 문서는 확인을 받은 뒤에 저장해요.
                </p>
                <div className="suggest-grid">
                  {examples.map((s) => (
                    <button
                      key={s.title}
                      type="button"
                      className="suggest-card"
                      onClick={() => {
                        setInput(s.text);
                        if (s.photo) photoInput.current?.click();
                      }}
                    >
                      <b>
                        <span aria-hidden="true">{s.icon}</span>
                        {s.title}
                      </b>
                      <span className="muted">{s.photo ? `(사진 첨부) ${s.text}` : s.text}</span>
                    </button>
                  ))}
                </div>
                <p className="help">위험 음식과 질병의 일반 정보는 답해 드리지만, 진단·처방·투약량은 안내하지 않아요.</p>
              </div>
            )}
            {pending && (
              <UserMessage voice={pending.voice} photos={pending.photos.map((p) => ({ id: p.url, src: p.url }))}>
                {pending.text}
              </UserMessage>
            )}
            {sending.busy && (
              <AiMessage>
                <span className="typing" role="status" aria-label="크럼비가 답을 쓰고 있어요">
                  <i />
                  <i />
                  <i />
                </span>
              </AiMessage>
            )}
            {documentFile && (
              <DocumentPanel
                key={`${documentFile.name}-${documentFile.lastModified}`}
                file={documentFile}
                getConversation={getConversation}
                onRefresh={refresh}
                onRetake={() => documentInput.current?.click()}
                onClose={() => setDocumentFile(null)}
              />
            )}
            <div ref={end} />
          </div>
        </div>

        {/* 입력창: 사진+글 / 글 / 음성 (FR-022, FR-028) */}
        <div className="composer">
          <form
            className="composer-inner"
            onSubmit={(e) => {
              e.preventDefault();
              if (!sending.busy) send();
            }}
          >
            {photos.length > 0 && (
              <div className="msg-photos" style={{ justifyContent: "flex-start" }}>
                {photos.map((p, i) => (
                  <div key={p.url} className="stack" style={{ gap: 0, justifyItems: "center" }}>
                    <PhotoThumb src={p.url} alt={`첨부한 사진 ${i + 1}`} />
                    <button
                      className="icon-btn"
                      type="button"
                      disabled={sending.busy}
                      aria-label={`첨부한 사진 ${i + 1} 빼기`}
                      onClick={() => {
                        URL.revokeObjectURL(p.url);
                        setPhotos((xs) => xs.filter((x) => x !== p));
                      }}
                    >
                      <Icon name="x" size={16} />
                    </button>
                  </div>
                ))}
              </div>
            )}
            {recording ? (
              <div className="composer-box" style={{ alignItems: "center", paddingLeft: "var(--space-4)" }} role="status">
                <span className="typing" aria-hidden="true">
                  <i />
                  <i />
                  <i />
                </span>
                <span className="stack" style={{ flex: 1, gap: 2 }}>
                  <span aria-live="polite">{voice.text || (voice.state === "connecting" ? "마이크를 연결하고 있어요…" : "말씀해 주세요…")}</span>
                  <span className="muted tiny num">{voice.state === "finishing" ? "마지막 말을 글로 바꾸고 있어요" : `듣고 있어요 · 0:${String(voice.seconds).padStart(2, "0")} / 최대 0:30`}</span>
                </span>
                <button className="btn btn-ghost btn-sm" type="button" onClick={voice.cancel}>
                  취소
                </button>
                <button className="btn btn-primary btn-sm" type="button" disabled={voice.state !== "listening"} onClick={voice.finish}>
                  멈춤
                </button>
              </div>
            ) : (
              <div className="composer-box">
                <button className="icon-btn" type="button" aria-label="사진 첨부" title={`사진 첨부 (한 번에 ${MAX_PHOTOS}장까지)`} disabled={sending.busy} onClick={() => photoInput.current?.click()}>
                  <Icon name="camera" />
                </button>
                <button className="icon-btn" type="button" aria-label="진료 문서 첨부" title="진단서·검사결과지·처방전 첨부" disabled={documentFile !== null} onClick={() => documentInput.current?.click()}>
                  <Icon name="file" />
                </button>
                <label className="sr-only" htmlFor="chat-input">
                  메시지 입력
                </label>
                <textarea
                  id="chat-input"
                  rows={1}
                  placeholder="메시지 입력"
                  value={input}
                  maxLength={2000}
                  onChange={(e) => {
                    setInput(e.target.value);
                    if (!e.target.value) setVoiceUsed(false);
                  }}
                  onKeyDown={(e) => {
                    // 한글을 조합하는 중의 Enter는 글자를 확정하는 키라 보내지 않는다
                    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return;
                    e.preventDefault();
                    if (!sending.busy) send();
                  }}
                />
                <button
                  className="icon-btn"
                  type="button"
                  aria-label="음성으로 입력"
                  title="음성으로 입력"
                  disabled={sending.busy}
                  onClick={() => void voice.start()}
                >
                  <Icon name="mic" />
                </button>
                <button className="send-btn" type="submit" aria-label="보내기" disabled={sending.busy || (!input.trim() && photos.length === 0)}>
                  <Icon name="send" />
                </button>
              </div>
            )}
            <ErrorText>{sending.error || photoError}</ErrorText>
            {voice.error ? (
              <p className="help is-error row" role="alert">
                {voice.error}
                <button className="btn btn-outline btn-sm" type="button" onClick={() => void voice.start()}>
                  다시 말하기
                </button>
              </p>
            ) : (
              <p className="help" role={voiceUsed ? "status" : undefined}>
                {voiceUsed
                  ? "음성을 글로 바꿨어요. 확인하고 고친 뒤 보내주세요. 보내기 전에는 기록하지 않고, 음성 원본은 남기지 않아요."
                  : `사진은 한 번에 ${MAX_PHOTOS}장, 음성은 30초까지 보낼 수 있어요. 진료 문서와 음성 원본은 처리한 뒤 바로 폐기해요.`}
              </p>
            )}
            <input
              ref={photoInput}
              type="file"
              hidden
              multiple
              accept={IMAGE_TYPES.join(",")}
              aria-label="사진 파일"
              onChange={(e) => {
                attach(Array.from(e.target.files ?? []));
                e.target.value = "";
              }}
            />
            <input
              ref={documentInput}
              type="file"
              hidden
              accept={IMAGE_TYPES.join(",")}
              aria-label="진료 문서 파일"
              onChange={(e) => {
                if (e.target.files?.[0]) attachDocument(e.target.files[0]);
                e.target.value = "";
              }}
            />
          </form>
        </div>
      </section>

      {deleting && (
        <Modal label="대화 삭제" alert onClose={() => setDeleting(null)}>
          <h2>대화를 삭제할까요?</h2>
          <p className="muted">“{deleting.title}” 대화만 삭제돼요. 저장한 피드 게시물·건강 기록·일정은 그대로 남아요.</p>
          <ErrorText>{removing.error}</ErrorText>
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button className="btn btn-ghost" type="button" onClick={() => setDeleting(null)}>
              취소
            </button>
            <button
              className="btn btn-danger is-filled"
              type="button"
              disabled={removing.busy}
              onClick={() =>
                void removing.run(async () => {
                  await remove(`/conversations/${deleting.id}`);
                  sessions.setItems((xs) => xs.filter((x) => x.id !== deleting.id));
                  if (active === deleting.id) openSession(null);
                  setDeleting(null);
                })
              }
            >
              삭제하기
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}
