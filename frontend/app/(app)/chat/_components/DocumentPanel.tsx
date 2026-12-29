"use client";

import { useEffect, useRef, useState } from "react";
import { Icon } from "../../../_components/Icon";
import { ErrorText } from "../../../_components/ui";
import { api, remove, sendForm, sendJson } from "../../../_lib/api";
import { usePet } from "../../../_lib/pet";
import type { MedicalDocument, MedicalDraft, MedicalVisit } from "../../../_lib/types";
import { useAction } from "../../../_lib/useApi";
import { MaskEditor, NO_MASK, renderMask, type Mask } from "./MaskEditor";
import { AiMessage } from "./parts";
import { VisitForm, type VisitInput } from "./VisitForm";

const POLL_MS = 1200;
const EMPTY: MedicalDraft = {
  visited_on: null,
  hospital_name: null,
  visit_type: null,
  summary: null,
  items: [],
  document_type: null,
  weight_kg: null,
  uncertain: [],
};

type Props = {
  file: File;
  /** 문서를 처음 보낼 때 대화가 없으면 만든다 */
  getConversation: () => Promise<string>;
  /** 저장하거나 문서를 보내 대화가 바뀌었을 때 */
  onRefresh: () => Promise<void>;
  onRetake: () => void;
  onClose: () => void;
};

/**
 * 진료 문서: 직접 가리기·동의 → 서버 안 검사 → 읽은 값 검토(또는 직접 입력) → 승인
 * (FR-021, FR-023, FR-048, FR-052, FR-054, FR-055, FR-057, NFR-007, NFR-008, API-052~056, 095)
 */
export function DocumentPanel({ file, getConversation, onRefresh, onRetake, onClose }: Props) {
  const pet = usePet();
  const base = `/pets/${pet.id}/medical-documents`;
  const [mask, setMask] = useState<Mask>(NO_MASK);
  const [consent, setConsent] = useState(false);
  const [doc, setDoc] = useState<MedicalDocument | null>(null);
  const [manual, setManual] = useState(false);
  const [remasking, setRemasking] = useState(false);
  const uploadKey = useRef("");
  const saveKey = useRef({ body: "", key: "" });
  const { run, busy, error } = useAction();
  const working = doc?.status === "uploaded" || doc?.status === "processing";
  const docId = doc?.id;

  useEffect(() => {
    if (!working || !docId) return;
    const timer = setInterval(() => {
      api<MedicalDocument>(`${base}/${docId}`).then(setDoc, () => undefined);
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [working, docId, base]);

  const upload = () =>
    run(async () => {
      const form = new FormData();
      form.set("file", await renderMask(file, mask), "document.jpg");
      if (doc) {
        setDoc(await sendForm<MedicalDocument>(`${base}/${doc.id}/masking-confirmation`, form));
        setRemasking(false);
        return;
      }
      form.set("conversation_id", await getConversation());
      form.set("consent", "true");
      uploadKey.current ||= crypto.randomUUID();
      setDoc(await sendForm<MedicalDocument>(base, form, uploadKey.current));
    });

  const cancel = () =>
    run(async () => {
      if (doc && ["uploaded", "processing", "needs_confirmation", "review"].includes(doc.status)) await remove(`${base}/${doc.id}`);
      if (doc) await onRefresh();
      onClose();
    });

  const save = async (input: VisitInput) => {
    const isOpen = doc && ["uploaded", "processing", "needs_confirmation", "review"].includes(doc.status);
    const path = manual ? `/pets/${pet.id}/medical-visits` : `${base}/${doc?.id}/approval`;
    const body = manual && isOpen ? { ...input, document_id: doc.id } : input;
    // 같은 내용을 다시 보낼 때만 같은 키를 쓴다
    const text = JSON.stringify([path, body]);
    if (saveKey.current.body !== text) saveKey.current = { body: text, key: crypto.randomUUID() };
    await sendJson<MedicalVisit>("POST", path, body, saveKey.current.key);
    await onRefresh();
    onClose();
  };

  const fallback = (
    <>
      <button className="btn btn-secondary btn-sm" type="button" disabled={busy} onClick={() => setManual(true)}>
        이미지 없이 직접 입력
      </button>
      <button className="btn btn-ghost btn-sm" type="button" disabled={busy} onClick={() => void cancel()}>
        취소
      </button>
    </>
  );

  if (manual || doc?.status === "review")
    return (
      <>
        <AiMessage>{manual ? "진료 내용을 직접 적어 주세요. 이미지는 외부 AI로 보내지 않아요." : "문서에서 읽은 내용이에요. 틀린 곳을 고친 뒤 저장해 주세요."}</AiMessage>
        <VisitForm key={manual ? "manual" : "read"} draft={manual ? EMPTY : (doc?.draft ?? EMPTY)} manual={manual} onSave={save} onCancel={() => void cancel()} />
        <ErrorText>{error}</ErrorText>
      </>
    );

  if (working)
    return (
      <AiMessage>
        <span role="status">개인정보가 남아 있는지 서버 안에서 확인하고 필요한 항목을 읽고 있어요…</span>
      </AiMessage>
    );

  if (doc && ["failed", "expired", "cancelled"].includes(doc.status))
    return (
      <div className="proposal">
        <div className="notice is-warm" role="alert">
          <Icon name="info" />
          <span>{doc.status === "expired" ? "시간이 지나 문서를 폐기했어요." : "문서를 읽지 못했어요."} 문서 이미지는 남기지 않았어요. 다시 찍거나 직접 입력해 주세요.</span>
        </div>
        <div className="row">
          <button className="btn btn-primary btn-sm" type="button" onClick={onRetake}>
            다른 사진 고르기
          </button>
          {fallback}
        </div>
      </div>
    );

  if (doc?.status === "needs_confirmation" && !remasking)
    return (
      <div className="proposal">
        <div className="notice is-warm" role="alert">
          <Icon name="shield" />
          <span>
            <b>외부 AI로 보내지 않았어요.</b> 개인정보로 보이는 글자가 남아 있어요: {doc.unresolved_labels.join(", ")}. 동의했더라도 개인정보가 남아 있으면 보내지 않아요.
          </span>
        </div>
        {doc.masked_count > 0 && <p className="help">연락처처럼 분명한 {doc.masked_count}곳은 이미 가렸어요.</p>}
        <ErrorText>{error}</ErrorText>
        <div className="row">
          <button
            className="btn btn-primary btn-sm"
            type="button"
            disabled={busy}
            onClick={() => void run(async () => setDoc(await sendForm<MedicalDocument>(`${base}/${doc.id}/masking-confirmation`, new FormData())))}
          >
            남은 곳 자동으로 가리기
          </button>
          <button className="btn btn-outline btn-sm" type="button" disabled={busy} onClick={() => setRemasking(true)}>
            직접 더 가리기
          </button>
          {fallback}
        </div>
      </div>
    );

  return (
    <>
      <AiMessage>보내기 전에 개인정보를 가려 주세요. 연락처·이메일·주민등록번호는 서버에서 한 번 더 찾아 가려요.</AiMessage>
      <div className="proposal">
        <strong>개인정보 가리기</strong>
        <MaskEditor file={file} mask={mask} onChange={setMask} />
        {!doc && (
          <label className="row small" style={{ flexWrap: "nowrap", alignItems: "flex-start" }}>
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
            <span>가린 이미지를 외부 AI로 보내 진료일·병원·검사·처방·소견을 읽는 데 동의해요.</span>
          </label>
        )}
        <ErrorText>{error}</ErrorText>
        <div className="row">
          <button className="btn btn-primary btn-sm" type="button" disabled={busy || (!doc && !consent)} onClick={() => void upload()}>
            검사하고 읽기
          </button>
          {!doc && (
            <button className="btn btn-outline btn-sm" type="button" disabled={busy} onClick={onRetake}>
              <Icon name="camera" size={16} /> 다른 사진 고르기
            </button>
          )}
          {fallback}
        </div>
        <p className="help">원본과 가린 이미지는 읽고 나면 바로 폐기해요. 대화에는 “진료 문서를 보냈어요”라는 글만 남아요.</p>
      </div>
    </>
  );
}
