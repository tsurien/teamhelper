"use client";

import { useState } from "react";
import { Icon } from "../../../_components/Icon";
import { ErrorText } from "../../../_components/ui";
import { fmtDate, itemCategoryLabel, today, visitTypeLabel } from "../../../_lib/format";
import { usePet } from "../../../_lib/pet";
import type { Activity, DocumentType, MedicalDraft, MedicalItem, MedicalVisitCreate, Page, VisitType } from "../../../_lib/types";
import { useAction, useApi } from "../../../_lib/useApi";
import styles from "./document.module.css";
import { CardStatus } from "./parts";

export type VisitInput = Omit<MedicalVisitCreate, "document_id">;

const documentTypeLabel: Record<DocumentType, string> = { diagnosis: "진단서", test_result: "검사결과지", prescription: "처방전", other: "기타" };

/** 서버가 읽지 못했다고 알려주는 항목 이름 (6.27) */
const fieldLabel: Record<string, string> = {
  visited_on: "진료일",
  hospital_name: "병원",
  visit_type: "구분",
  summary: "진료 내용",
  items: "검사·처방·소견",
  document_type: "문서 종류",
  weight_kg: "몸무게",
};

type Props = { draft: MedicalDraft; manual: boolean; onSave: (input: VisitInput) => Promise<void>; onCancel: () => void };

/** 진료 내용 검토·직접 입력. 비워둔 값은 추측하지 않고 미기록으로 남긴다 (FR-048, FR-052, FR-054, FR-057) */
export function VisitForm({ draft, manual, onSave, onCancel }: Props) {
  const pet = usePet();
  const [date, setDate] = useState(draft.visited_on ?? "");
  const [hospital, setHospital] = useState(draft.hospital_name ?? "");
  const [visitType, setVisitType] = useState<VisitType>(draft.visit_type ?? "consultation");
  const [documentType, setDocumentType] = useState<DocumentType>(draft.document_type ?? "diagnosis");
  const [summary, setSummary] = useState(draft.summary ?? "");
  const [weight, setWeight] = useState(draft.weight_kg?.toString() ?? "");
  const [items, setItems] = useState<MedicalItem[]>(draft.items);
  const [choice, setChoice] = useState(""); // "new" 또는 같은 방문인 활동 id
  const [duplicate, setDuplicate] = useState<"none" | "found" | "accepted">("none");
  const { run, busy, error } = useAction();

  // 같은 날 이미 기록한 병원 방문이 있으면 같은 방문인지 묻는다
  const sameDay = useApi<Page<Activity>>(date ? `/pets/${pet.id}/activities?activity_type=vet&date_from=${date}&date_to=${date}` : null);
  const candidates = sameDay.data?.items ?? [];
  const mustChoose = candidates.length > 0 && !choice;
  const patchItem = (i: number, next: Partial<MedicalItem>) => setItems((xs) => xs.map((x, j) => (j === i ? { ...x, ...next } : x)));

  const submit = () =>
    run(
      () =>
        onSave({
          visited_on: date,
          hospital_name: hospital.trim() || null,
          visit_type: visitType,
          document_type: documentType,
          summary: summary.trim(),
          items: items.filter((i) => i.name.trim()),
          weight_kg: weight ? Number(weight) : null,
          acknowledge_duplicate: duplicate === "accepted",
          visit_choice: candidates.length === 0 ? null : choice === "new" ? "new_visit" : "same_visit",
          activity_id: candidates.length > 0 && choice !== "new" ? choice : null,
        }),
      (e) => {
        if (e.code === "duplicate_visit") setDuplicate("found");
        if (e.code === "same_visit_choice_required") void sameDay.reload();
        return e.code === "duplicate_visit";
      },
    );

  return (
    <form
      className="proposal"
      onSubmit={(e) => {
        e.preventDefault();
        if (!mustChoose) void submit();
      }}
    >
      <div className="row between">
        <strong>{manual ? "진료 내용 직접 입력" : "읽은 내용 검토"}</strong>
        <CardStatus state="draft" />
      </div>
      {draft.uncertain.length > 0 && <p className="help">확실히 읽지 못한 항목: {draft.uncertain.map((name) => fieldLabel[name] ?? name).join(", ")}</p>}
      <div className="grid-2">
        <div className="field">
          <label htmlFor="visit-date">진료일 (필수)</label>
          <input
            id="visit-date"
            className="input"
            type="date"
            required
            max={today()}
            value={date}
            onChange={(e) => {
              setDate(e.target.value);
              setChoice("");
              setDuplicate("none");
            }}
          />
        </div>
        <div className="field">
          <label htmlFor="visit-hospital">병원 (선택)</label>
          <input id="visit-hospital" className="input" maxLength={100} placeholder="비워두면 미기록" value={hospital} onChange={(e) => setHospital(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="visit-type">구분</label>
          <select id="visit-type" className="input" value={visitType} onChange={(e) => setVisitType(e.target.value as VisitType)}>
            {Object.entries(visitTypeLabel).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="visit-document">문서 종류</label>
          <select id="visit-document" className="input" value={documentType} onChange={(e) => setDocumentType(e.target.value as DocumentType)}>
            {Object.entries(documentTypeLabel).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </div>
      </div>
      <div className="field">
        <label htmlFor="visit-summary">진료 내용 (필수)</label>
        <input id="visit-summary" className="input" required maxLength={500} value={summary} onChange={(e) => setSummary(e.target.value)} />
      </div>
      <div className="field">
        <label htmlFor="visit-weight">몸무게 kg (선택)</label>
        <input id="visit-weight" className="input" type="number" step="0.01" min="0.01" placeholder="비워두면 미기록" value={weight} onChange={(e) => setWeight(e.target.value)} />
      </div>
      <fieldset className="stack" style={{ gap: "var(--space-2)", border: 0, padding: 0, margin: 0 }}>
        <legend className="small" style={{ fontWeight: 700 }}>
          검사·처방·소견 (선택)
        </legend>
        {items.map((item, i) => (
          <div key={i} className={styles.items}>
            <input className="input" aria-label={`${i + 1}번째 항목 이름`} placeholder="이름" value={item.name} onChange={(e) => patchItem(i, { name: e.target.value })} />
            <input className="input" aria-label={`${i + 1}번째 항목 값`} placeholder="값" value={item.value ?? ""} onChange={(e) => patchItem(i, { value: e.target.value || null })} />
            <select
              className="input"
              aria-label={`${i + 1}번째 항목 종류`}
              value={item.category}
              onChange={(e) => patchItem(i, { category: e.target.value as MedicalItem["category"] })}
            >
              {Object.entries(itemCategoryLabel).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
            <button className="icon-btn" type="button" aria-label={`${i + 1}번째 항목 빼기`} onClick={() => setItems((xs) => xs.filter((_, j) => j !== i))}>
              <Icon name="x" size={16} />
            </button>
          </div>
        ))}
        <div>
          <button
            className="btn btn-ghost btn-sm"
            type="button"
            onClick={() => setItems((xs) => [...xs, { category: "test", name: "", value: null, unit: null, note: null }])}
          >
            <Icon name="plus" size={16} /> 항목 더하기
          </button>
        </div>
      </fieldset>

      {candidates.length > 0 && (
        <fieldset className="stack" style={{ gap: "var(--space-2)", border: 0, padding: 0, margin: 0 }}>
          <legend className="notice is-warm" style={{ marginBottom: "var(--space-2)" }}>
            <Icon name="info" />
            <span>{fmtDate(date)}에 기록한 병원 방문이 있어요. 같은 방문인가요?</span>
          </legend>
          {candidates.map((a) => (
            <label key={a.id} className="row small" style={{ flexWrap: "nowrap" }}>
              <input type="radio" name="visit" checked={choice === a.id} onChange={() => setChoice(a.id)} />
              <span>같은 방문이에요: “{a.title}” (병원 방문 횟수 그대로)</span>
            </label>
          ))}
          <label className="row small" style={{ flexWrap: "nowrap" }}>
            <input type="radio" name="visit" checked={choice === "new"} onChange={() => setChoice("new")} />
            <span>다른 방문이에요. 병원 방문을 1회 새로 기록해요</span>
          </label>
        </fieldset>
      )}
      {duplicate !== "none" && (
        <label className="row small" style={{ flexWrap: "nowrap", alignItems: "flex-start" }}>
          <input type="checkbox" checked={duplicate === "accepted"} onChange={(e) => setDuplicate(e.target.checked ? "accepted" : "found")} />
          <span>같은 날, 같은 병원의 진료 기록이 이미 있어요. 그래도 새로 저장할게요.</span>
        </label>
      )}
      <ErrorText>{error}</ErrorText>
      <div className="row">
        <button className="btn btn-primary btn-sm" type="submit" disabled={busy || mustChoose || duplicate === "found"}>
          확인하고 저장하기
        </button>
        <button className="btn btn-ghost btn-sm" type="button" disabled={busy} onClick={onCancel}>
          저장 안 함
        </button>
      </div>
      <p className="help">비워둔 값은 미기록으로 남겨요. 승인하기 전에는 병원 방문 횟수에 들어가지 않아요.</p>
    </form>
  );
}
