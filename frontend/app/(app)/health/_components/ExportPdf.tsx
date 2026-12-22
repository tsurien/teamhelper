"use client";

import { useState } from "react";
import { Icon } from "../../../_components/Icon";
import { ErrorText, Modal } from "../../../_components/ui";
import { download } from "../../../_lib/api";
import { addDays, today } from "../../../_lib/format";
import { usePet } from "../../../_lib/pet";
import { useAction } from "../../../_lib/useApi";

/** 건강기록 PDF 내보내기 (FR-056, API-087). 고른 기간의 저장된 기록만 담는다. */
export function ExportPdf({ onClose }: { onClose: () => void }) {
  const pet = usePet();
  const [from, setFrom] = useState(() => addDays(today(), -90));
  const [to, setTo] = useState(today);
  const [done, setDone] = useState(false);
  const { run, busy, error } = useAction();
  const reversed = from > to;
  const dots = (day: string) => day.replaceAll("-", ".");

  if (done)
    return (
      <Modal label="건강기록 PDF 완료" onClose={onClose}>
        <h2>PDF를 내려받았어요</h2>
        <div className="notice" role="status">
          <Icon name="check" />
          <span>
            {dots(from)} ~ {dots(to)} 건강기록이에요. 건강 정보가 담겨 있으니 보낼 곳을 확인해 주세요.
          </span>
        </div>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn btn-primary" type="button" onClick={onClose}>
            확인
          </button>
        </div>
      </Modal>
    );

  return (
    <Modal label="건강기록 PDF 내보내기" onClose={onClose}>
      <h2>건강기록 PDF 내보내기</h2>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          if (reversed) return;
          void run(async () => {
            await download(`/pets/${pet.id}/health-report?date_from=${from}&date_to=${to}`, "건강기록.pdf");
            setDone(true);
          });
        }}
      >
        <div className="grid-2">
          <div className="field">
            <label htmlFor="pdf-from">시작일</label>
            <input id="pdf-from" className="input" type="date" required max={today()} value={from} onChange={(e) => setFrom(e.target.value)} />
          </div>
          <div className="field">
            <label htmlFor="pdf-to">종료일</label>
            <input id="pdf-to" className="input" type="date" required max={today()} value={to} onChange={(e) => setTo(e.target.value)} />
          </div>
        </div>
        <ErrorText>{reversed ? "종료일이 시작일보다 빨라요. 기간을 확인해 주세요." : error}</ErrorText>
        <p className="help">
          반려동물 기본 정보, 진료 이력, 몸무게와 건강 메모를 담아요. 저장된 기록만 담고, 진단이나 처방을 추측해 적지 않아요. 진단서 원본은 보관하지 않아 들어가지 않아요.
        </p>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn btn-ghost" type="button" onClick={onClose}>
            취소
          </button>
          <button className="btn btn-primary" type="submit" disabled={reversed || busy}>
            <Icon name="download" size={18} /> {busy ? "만드는 중" : "PDF 만들기"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
