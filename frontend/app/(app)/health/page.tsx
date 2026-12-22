"use client";

import Link from "next/link";
import { useState } from "react";
import { LineChart } from "../../_components/Charts";
import { Icon } from "../../_components/Icon";
import { ErrorText, LoadState, Modal, PageHeader } from "../../_components/ui";
import { remove, sendJson } from "../../_lib/api";
import { calendarHref, fmtDate, noteTypeLabel, shortDate, visitTypeLabel } from "../../_lib/format";
import { usePet } from "../../_lib/pet";
import type { HealthNote, HealthProfile, MedicalItem, MedicalVisit, Page, Weight } from "../../_lib/types";
import { useAction, useApi, useList } from "../../_lib/useApi";
import { EditModal, type Field } from "./_components/EditModal";
import { ExportPdf } from "./_components/ExportPdf";

type Editing = { title: string; fields: Field[]; save: (v: Record<string, string>) => Promise<void> };
type Deleting = { what: string; note: string; choice?: string; run: (withChoice: boolean) => Promise<void> };

const STATUS_OPTIONS = [
  ["", "미기록"],
  ["none", "없음 (확인함)"],
  ["exists", "있음"],
] as const;

const itemText = (item: MedicalItem) =>
  [item.name, [item.value, item.unit].filter(Boolean).join(""), item.note && `(${item.note})`].filter(Boolean).join(" ");

const statusText = (status: "none" | "exists" | null, note: string | null) => (status === "none" ? "없음" : status === "exists" ? note || "있음" : null);

/** 건강관리: 몸무게, 건강 프로필, 건강 메모, 진료 이력 (FR-047~FR-057, API-041~051) */
export default function HealthPage() {
  const pet = usePet();
  const base = `/pets/${pet.id}`;
  const [tab, setTab] = useState<"notes" | "visits">("notes");
  const weights = useApi<Page<Weight>>(`${base}/weights`);
  const notes = useList<HealthNote>(`${base}/health-notes?limit=20`);
  const visits = useList<MedicalVisit>(`${base}/medical-visits?limit=20`);
  const profile = useApi<HealthProfile>(`${base}/health-profile`);
  const [editing, setEditing] = useState<Editing | null>(null);
  const [deleting, setDeleting] = useState<Deleting | null>(null);
  const [withChoice, setWithChoice] = useState(false);
  const [exporting, setExporting] = useState(false);
  const deletion = useAction();

  const sorted = [...(weights.data?.items ?? [])].sort((a, b) => a.measured_on.localeCompare(b.measured_on));
  const last = sorted.at(-1);
  const prev = sorted.at(-2);
  const diff = last && prev ? last.weight_kg - prev.weight_kg : 0;

  const askDelete = (next: Deleting) => {
    deletion.clear();
    setWithChoice(false);
    setDeleting(next);
  };

  return (
    <>
      <PageHeader
        title="건강관리"
        desc={`${pet.name}의 몸무게, 건강 메모, 진료 이력을 관리해요.`}
        actions={
          <>
            <button className="btn btn-outline" type="button" onClick={() => setExporting(true)}>
              <Icon name="download" /> PDF 내보내기
            </button>
            <Link href="/chat" className="btn btn-primary">
              <Icon name="file" /> 챗봇으로 건강 기록 남기기
            </Link>
          </>
        }
      />

      <div className="stack-lg">
        {/* 몸무게: 건강관리의 측정 항목은 몸무게만 있다 (FR-050, FR-051) */}
        <section className="card">
          <div className="card-head">
            <h2>몸무게 변화</h2>
            {last && (
              <span className="muted small num">
                최근 {fmtDate(last.measured_on)} <b style={{ color: "var(--color-text)" }}>{last.weight_kg}kg</b>
                {prev && ` · 지난 측정보다 ${diff > 0 ? "▲ " : diff < 0 ? "▼ " : ""}${Number(Math.abs(diff).toFixed(2))}kg`}
              </span>
            )}
          </div>
          {!weights.data ? (
            <LoadState error={weights.error} onRetry={weights.reload} />
          ) : sorted.length > 1 ? (
            <LineChart unit="kg" series={[{ name: "몸무게", color: "var(--pet-1)", points: sorted.slice(-12).map((w) => ({ x: shortDate(w.measured_on), y: w.weight_kg })) }]} />
          ) : (
            <p className="muted small">몸무게를 두 번 이상 기록하면 그래프를 보여드려요. 챗봇에 “오늘 몸무게 4.2kg”처럼 알려주세요.</p>
          )}
          {sorted.length > 0 && (
            <div className="table-wrap" style={{ marginTop: "var(--space-4)" }}>
              <table className="table">
                <thead>
                  <tr>
                    <th>측정일</th>
                    <th>몸무게</th>
                    <th>입력 출처</th>
                    <th>
                      <span className="sr-only">관리</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {[...sorted].reverse().map((w) => (
                    <tr key={w.id}>
                      <td>{fmtDate(w.measured_on, true)}</td>
                      <td className="num">{w.weight_kg} kg</td>
                      <td className="muted small">{w.source === "chat" ? "챗봇 입력" : "진료 기록"}</td>
                      <td style={{ textAlign: "right" }}>
                        <button
                          className="btn btn-ghost btn-sm"
                          type="button"
                          aria-label={`${fmtDate(w.measured_on)} 몸무게 수정`}
                          onClick={() =>
                            setEditing({
                              title: "몸무게 수정",
                              fields: [
                                { name: "date", label: "측정일", type: "date", value: w.measured_on, required: true },
                                { name: "kg", label: "몸무게 (kg)", type: "number", value: String(w.weight_kg), required: true },
                              ],
                              save: async (v) => {
                                await sendJson<Weight>("PATCH", `${base}/weights/${w.id}`, { measured_on: v.date, weight_kg: Number(v.kg) });
                                await weights.reload();
                              },
                            })
                          }
                        >
                          수정
                        </button>
                        <button
                          className="btn btn-ghost btn-sm"
                          type="button"
                          aria-label={`${fmtDate(w.measured_on)} 몸무게 삭제`}
                          onClick={() =>
                            askDelete({
                              what: `${fmtDate(w.measured_on)} 몸무게 ${w.weight_kg}kg`,
                              note: "그래프에서도 사라져요.",
                              run: async () => {
                                await remove(`${base}/weights/${w.id}`);
                                await weights.reload();
                              },
                            })
                          }
                        >
                          삭제
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* 건강 프로필: 미기록은 "없음"과 구분 (FR-049) */}
        <section className="card">
          <div className="card-head">
            <h2>건강 프로필</h2>
            {profile.data && (
              <button
                className="btn btn-ghost btn-sm"
                type="button"
                onClick={() => {
                  const now = profile.data;
                  if (!now) return;
                  setEditing({
                    title: "건강 프로필 수정",
                    fields: [
                      {
                        name: "neutered",
                        label: "중성화",
                        type: "select",
                        value: now.is_neutered === null ? "" : String(now.is_neutered),
                        options: [
                          ["", "미기록"],
                          ["true", "했어요"],
                          ["false", "안 했어요"],
                        ],
                      },
                      { name: "allergy", label: "알레르기", type: "select", value: now.allergy_status ?? "", options: STATUS_OPTIONS },
                      { name: "allergyNote", label: "알레르기 내용", type: "text", value: now.allergy_note ?? "", help: "알레르기가 있을 때만 저장해요." },
                      { name: "condition", label: "기존 질환", type: "select", value: now.condition_status ?? "", options: STATUS_OPTIONS },
                      { name: "conditionNote", label: "기존 질환 내용", type: "text", value: now.condition_note ?? "", help: "기존 질환이 있을 때만 저장해요." },
                    ],
                    save: async (v) => {
                      // 내용을 적고 상태를 고르지 않았으면 있는 것으로 본다
                      const statusOf = (status: string, note: string) => status || (note.trim() ? "exists" : null);
                      const allergy = statusOf(v.allergy, v.allergyNote);
                      const condition = statusOf(v.condition, v.conditionNote);
                      const next = await sendJson<HealthProfile>("PUT", `${base}/health-profile`, {
                        is_neutered: v.neutered === "" ? null : v.neutered === "true",
                        allergy_status: allergy,
                        allergy_note: allergy === "exists" ? v.allergyNote.trim() || null : null,
                        condition_status: condition,
                        condition_note: condition === "exists" ? v.conditionNote.trim() || null : null,
                      });
                      profile.setData(next);
                    },
                  });
                }}
              >
                <Icon name="pencil" size={16} /> 수정
              </button>
            )}
          </div>
          {!profile.data ? (
            <LoadState error={profile.error} onRetry={profile.reload} />
          ) : (
            <div className="grid-3">
              {(
                [
                  ["중성화", profile.data.is_neutered === null ? null : profile.data.is_neutered ? "했어요" : "안 했어요"],
                  ["알레르기", statusText(profile.data.allergy_status, profile.data.allergy_note)],
                  ["기존 질환", statusText(profile.data.condition_status, profile.data.condition_note)],
                ] as const
              ).map(([k, v]) => (
                <div key={k} className="stack" style={{ gap: 2 }}>
                  <span className="muted small">{k}</span>
                  {v ? (
                    <strong>{v}</strong>
                  ) : (
                    <span className="badge" style={{ justifySelf: "start" }}>
                      미기록
                    </span>
                  )}
                </div>
              ))}
            </div>
          )}
        </section>

        {/* 건강 메모 (FR-053) / 진료 이력 (FR-052) */}
        <section className="card">
          <div className="seg" role="group" aria-label="기록 종류" style={{ marginBottom: "var(--space-3)" }}>
            <button type="button" aria-pressed={tab === "notes"} onClick={() => setTab("notes")}>
              건강 메모
            </button>
            <button type="button" aria-pressed={tab === "visits"} onClick={() => setTab("visits")}>
              진료 이력
            </button>
          </div>

          {tab === "notes" ? (
            <>
              <p className="help">챗봇에 말한 증상과 투약 내용이 자동으로 저장돼요. 병원 방문 횟수에는 들어가지 않아요.</p>
              {!notes.items && <LoadState error={notes.error} onRetry={notes.reload} />}
              <ul className="list">
                {notes.items?.map((n) => {
                  const visit = visits.items?.find((v) => v.id === n.medical_visit_id);
                  return (
                    <li key={n.id} className="list-row" style={{ alignItems: "flex-start" }}>
                      <div className="grow stack" style={{ gap: 4 }}>
                        <div className="row">
                          <span className="badge">{noteTypeLabel[n.note_type]}</span>
                          <span className="muted small">{fmtDate(n.noted_on, true)}</span>
                        </div>
                        <p>{n.content}</p>
                        {n.medical_visit_id && (
                          <span className="small muted">
                            <Icon name="link" size={12} /> {visit && `${fmtDate(visit.visited_on)} ${visit.hospital_name ?? ""} `}진료와 연결됨
                          </span>
                        )}
                      </div>
                      <div className="row" style={{ flexWrap: "nowrap", gap: 0 }}>
                        <button
                          className="icon-btn"
                          type="button"
                          aria-label={`${fmtDate(n.noted_on)} 건강 메모 수정`}
                          onClick={() =>
                            setEditing({
                              title: "건강 메모 수정",
                              fields: [
                                { name: "date", label: "날짜", type: "date", value: n.noted_on, required: true },
                                { name: "type", label: "종류", type: "select", value: n.note_type, options: Object.entries(noteTypeLabel) },
                                { name: "text", label: "내용", type: "textarea", value: n.content, required: true },
                                {
                                  name: "visit",
                                  label: "관련 진료",
                                  type: "select",
                                  value: n.medical_visit_id ?? "",
                                  options: [["", "연결 안 함"], ...(visits.items ?? []).map((v) => [v.id, `${fmtDate(v.visited_on, true)} ${v.hospital_name ?? v.summary}`] as const)],
                                },
                              ],
                              save: async (v) => {
                                await sendJson<HealthNote>("PATCH", `${base}/health-notes/${n.id}`, {
                                  noted_on: v.date,
                                  note_type: v.type,
                                  content: v.text.trim(),
                                  medical_visit_id: v.visit || null,
                                });
                                await notes.reload();
                              },
                            })
                          }
                        >
                          <Icon name="pencil" size={16} />
                        </button>
                        <button
                          className="icon-btn"
                          type="button"
                          aria-label={`${fmtDate(n.noted_on)} 건강 메모 삭제`}
                          onClick={() =>
                            askDelete({
                              what: `${fmtDate(n.noted_on)} 건강 메모`,
                              note: "연결된 진료 이력은 그대로 남아요.",
                              run: async () => {
                                await remove(`${base}/health-notes/${n.id}`);
                                notes.setItems((xs) => xs.filter((x) => x.id !== n.id));
                              },
                            })
                          }
                        >
                          <Icon name="trash" size={16} />
                        </button>
                      </div>
                    </li>
                  );
                })}
                {notes.items?.length === 0 && <li className="muted small">건강 메모가 없어요. 챗봇에 “오늘 기침했어”처럼 알려주세요.</li>}
              </ul>
              {notes.hasMore && (
                <button className="btn btn-outline btn-sm" type="button" disabled={notes.loadingMore} onClick={() => void notes.more()}>
                  이전 메모 더 보기
                </button>
              )}
            </>
          ) : (
            <>
              <p className="help">진료 문서에서 읽거나 직접 입력하고 보호자가 승인한 내용이에요. 승인한 진료는 병원 방문 1회로 세고, 같은 방문을 글로도 남겼다면 연결해 한 번만 세요.</p>
              {!visits.items && <LoadState error={visits.error} onRetry={visits.reload} />}
              <ul className="list">
                {visits.items?.map((r) => (
                  <li key={r.id} className="list-row" style={{ alignItems: "flex-start" }}>
                    <span className="date-box">
                      <span className="tiny">{Number(r.visited_on.slice(5, 7))}월</span>
                      <b className="num">{Number(r.visited_on.slice(8))}</b>
                    </span>
                    <div className="grow stack" style={{ gap: 4 }}>
                      <div className="row">
                        <span className="badge">{visitTypeLabel[r.visit_type]}</span>
                        <strong>{r.summary}</strong>
                      </div>
                      <span className="muted small">
                        {r.hospital_name ?? "병원 미기록"} · {r.visited_on.slice(0, 4)}년 · {r.entry_method === "extracted" ? "진료 문서 추출" : "직접 입력"}
                        {r.activity && (
                          <>
                            {" · "}
                            <Link href={calendarHref({ id: r.activity.id, date: r.activity.date ?? r.visited_on })} className="link">
                              병원 방문 활동과 연결됨
                            </Link>
                          </>
                        )}
                      </span>
                      <ul className="small" style={{ paddingLeft: "var(--space-4)", listStyle: "disc" }}>
                        {r.items.map((it, i) => (
                          <li key={i}>{itemText(it)}</li>
                        ))}
                      </ul>
                    </div>
                    <div className="row" style={{ flexWrap: "nowrap", gap: 0 }}>
                      <button
                        className="icon-btn"
                        type="button"
                        aria-label={`${fmtDate(r.visited_on)} 진료 이력 수정`}
                        onClick={() =>
                          setEditing({
                            title: "진료 이력 수정",
                            fields: [
                              { name: "date", label: "진료일", type: "date", value: r.visited_on, required: true },
                              { name: "hospital", label: "병원", type: "text", value: r.hospital_name ?? "" },
                              { name: "type", label: "구분", type: "select", value: r.visit_type, options: Object.entries(visitTypeLabel) },
                              { name: "summary", label: "진료 내용", type: "text", value: r.summary, required: true },
                            ],
                            save: async (v) => {
                              await sendJson<MedicalVisit>("PATCH", `${base}/medical-visits/${r.id}`, {
                                visited_on: v.date,
                                hospital_name: v.hospital.trim() || null,
                                visit_type: v.type,
                                summary: v.summary.trim(),
                              });
                              await visits.reload();
                            },
                          })
                        }
                      >
                        <Icon name="pencil" size={16} />
                      </button>
                      <button
                        className="icon-btn"
                        type="button"
                        aria-label={`${fmtDate(r.visited_on)} 진료 이력 삭제`}
                        onClick={() =>
                          askDelete({
                            what: `${fmtDate(r.visited_on)} ${r.hospital_name ?? ""} 진료`,
                            note: "연결된 건강 메모는 남고 연결만 풀려요.",
                            choice: r.activity ? "연결된 병원 방문 활동도 함께 삭제해요 (캘린더·통계에서 1회 빠짐)" : undefined,
                            run: async (withActivity) => {
                              await remove(`${base}/medical-visits/${r.id}${r.activity ? `?delete_activity=${withActivity}` : ""}`);
                              await Promise.all([visits.reload(), notes.reload(), weights.reload()]);
                            },
                          })
                        }
                      >
                        <Icon name="trash" size={16} />
                      </button>
                    </div>
                  </li>
                ))}
                {visits.items?.length === 0 && <li className="muted small">진료 이력이 없어요. 챗봇에 진단서 사진을 올려주세요.</li>}
              </ul>
              {visits.hasMore && (
                <button className="btn btn-outline btn-sm" type="button" disabled={visits.loadingMore} onClick={() => void visits.more()}>
                  이전 진료 더 보기
                </button>
              )}
            </>
          )}
        </section>

        <div className="notice">
          <Icon name="shield" />
          <span>
            진료 문서 원본은 보관하지 않아요. 필요한 진료 항목만 저장하고 원본과 임시 파일은 바로 폐기해요. 크럼비는 질병 진단, 정상·이상 판정, 치료·투약량 추천을 하지
            않아요.
          </span>
        </div>
      </div>

      {exporting && <ExportPdf onClose={() => setExporting(false)} />}
      {editing && <EditModal title={editing.title} fields={editing.fields} onSave={editing.save} onClose={() => setEditing(null)} />}
      {deleting && (
        <Modal label="건강 기록 삭제" alert onClose={() => setDeleting(null)}>
          <h2>이 기록을 삭제할까요?</h2>
          <p className="muted">
            {deleting.what} 기록을 삭제해요. {deleting.note}
          </p>
          {deleting.choice && (
            <label className="row small" style={{ flexWrap: "nowrap", alignItems: "flex-start" }}>
              <input type="checkbox" checked={withChoice} onChange={(e) => setWithChoice(e.target.checked)} />
              <span>{deleting.choice}</span>
            </label>
          )}
          <ErrorText>{deletion.error}</ErrorText>
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button className="btn btn-ghost" type="button" onClick={() => setDeleting(null)}>
              취소
            </button>
            <button
              className="btn btn-danger is-filled"
              type="button"
              disabled={deletion.busy}
              onClick={() =>
                void deletion.run(async () => {
                  await deleting.run(withChoice);
                  setDeleting(null);
                })
              }
            >
              삭제하기
            </button>
          </div>
        </Modal>
      )}
    </>
  );
}
