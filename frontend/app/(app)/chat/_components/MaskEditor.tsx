"use client";

import { useEffect, useRef, useState } from "react";
import { Icon } from "../../../_components/Icon";
import { drawToCanvas, toJpeg } from "../../../_lib/images";
import styles from "./document.module.css";

export type Box = { x: number; y: number; w: number; h: number };
/** 가린 상자와 남길 부분. 좌표는 원본 비율(0~1)이다 */
export type Mask = { boxes: Box[]; crop: Box | null };
export const NO_MASK: Mask = { boxes: [], crop: null };

const INK = "black"; // 실제로 전송하는 이미지에 칠하는 색이라 테마와 상관없이 검정이다

/** 상자를 칠하고 잘라낸 새 이미지. 가린 글자는 픽셀째 사라져 되살릴 수 없다 (NFR-007) */
export async function renderMask(file: Blob, { boxes, crop }: Mask) {
  const source = await drawToCanvas(file);
  const area = crop ?? { x: 0, y: 0, w: 1, h: 1 };
  const out = document.createElement("canvas");
  out.width = Math.max(1, Math.round(source.width * area.w));
  out.height = Math.max(1, Math.round(source.height * area.h));
  const ctx = out.getContext("2d");
  if (!ctx) throw new Error("이미지를 만들지 못했어요.");
  ctx.translate(-area.x * source.width, -area.y * source.height);
  ctx.drawImage(source, 0, 0);
  ctx.fillStyle = INK;
  for (const b of boxes) ctx.fillRect(b.x * source.width, b.y * source.height, b.w * source.width, b.h * source.height);
  return toJpeg(out);
}

/** 진료 문서에서 개인정보를 손가락이나 마우스로 끌어 가리거나 잘라낸다. 이 화면 안에서만 처리한다 (FR-021, FR-023) */
export function MaskEditor({ file, mask, onChange }: { file: Blob; mask: Mask; onChange: (next: Mask) => void }) {
  const [src, setSrc] = useState("");
  const [mode, setMode] = useState<"mask" | "crop">("mask");
  const [drag, setDrag] = useState<{ x: number; y: number; to: { x: number; y: number } } | null>(null);
  const area = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const url = URL.createObjectURL(file);
    setSrc(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  const at = (e: React.PointerEvent) => {
    const r = area.current?.getBoundingClientRect();
    if (!r) return { x: 0, y: 0 };
    const clamp = (v: number) => Math.min(1, Math.max(0, v));
    return { x: clamp((e.clientX - r.left) / r.width), y: clamp((e.clientY - r.top) / r.height) };
  };
  const drawing: Box | null = drag && {
    x: Math.min(drag.x, drag.to.x),
    y: Math.min(drag.y, drag.to.y),
    w: Math.abs(drag.x - drag.to.x),
    h: Math.abs(drag.y - drag.to.y),
  };

  const finish = () => {
    // 실수로 누른 아주 작은 상자는 버린다
    if (drawing && drawing.w > 0.01 && drawing.h > 0.005) {
      if (mode === "mask") onChange({ ...mask, boxes: [...mask.boxes, drawing] });
      else {
        onChange({ ...mask, crop: drawing });
        setMode("mask");
      }
    }
    setDrag(null);
  };

  const place = (b: Box) => ({ left: `${b.x * 100}%`, top: `${b.y * 100}%`, width: `${b.w * 100}%`, height: `${b.h * 100}%` });

  return (
    <div className="stack" style={{ gap: "var(--space-2)" }}>
      <p className="help">
        {mode === "mask" ? "이름·주소·연락처 위를 끌어서 가려 주세요." : "남길 부분을 끌어서 골라 주세요. 바깥은 잘라내요."}
      </p>
      <div
        ref={area}
        className={styles.canvas}
        role="group"
        aria-label={`문서 미리보기, 가린 곳 ${mask.boxes.length}개${mask.crop ? ", 잘라냄" : ""}`}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          const p = at(e);
          setDrag({ ...p, to: p });
        }}
        onPointerMove={(e) => drag && setDrag({ ...drag, to: at(e) })}
        onPointerUp={finish}
        onPointerCancel={() => setDrag(null)}
      >
        {src && <img src={src} alt="가리기 전의 진료 문서" draggable={false} />}
        {mask.boxes.map((b, i) => (
          <span key={i} className={styles.box} style={place(b)} />
        ))}
        {mask.crop && <span className={styles.crop} style={place(mask.crop)} />}
        {drawing && <span className={mode === "mask" ? styles.box : styles.crop} style={place(drawing)} />}
      </div>
      <div className="row">
        <button className="btn btn-outline btn-sm" type="button" disabled={mask.boxes.length === 0} onClick={() => onChange({ ...mask, boxes: mask.boxes.slice(0, -1) })}>
          마지막 가림 지우기
        </button>
        <button
          className="btn btn-outline btn-sm"
          type="button"
          aria-pressed={mode === "crop"}
          onClick={() => {
            if (mask.crop) onChange({ ...mask, crop: null });
            else setMode((m) => (m === "crop" ? "mask" : "crop"));
          }}
        >
          <Icon name="scissors" size={16} /> {mask.crop || mode === "crop" ? "자르기 취소" : "필요한 부분만 남기기"}
        </button>
      </div>
    </div>
  );
}
