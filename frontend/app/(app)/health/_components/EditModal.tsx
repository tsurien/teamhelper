"use client";

import { useState } from "react";
import { ErrorText, Modal } from "../../../_components/ui";
import { useAction } from "../../../_lib/useApi";

export type Field = {
  name: string;
  label: string;
  type: "text" | "date" | "number" | "select" | "textarea";
  value: string;
  required?: boolean;
  help?: string;
  /** select일 때 [값, 이름] */
  options?: readonly (readonly [string, string])[];
};

/** 건강 기록 수정 폼. 어떤 값을 고치는지는 호출하는 쪽이 fields로 정한다. */
export function EditModal({
  title,
  fields,
  onSave,
  onClose,
}: {
  title: string;
  fields: Field[];
  onSave: (values: Record<string, string>) => Promise<void>;
  onClose: () => void;
}) {
  const [values, setValues] = useState(() => Object.fromEntries(fields.map((f) => [f.name, f.value])));
  const { run, busy, error } = useAction();
  return (
    <Modal label={title} onClose={onClose}>
      <h2>{title}</h2>
      <form
        className="stack"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await onSave(values);
            onClose();
          });
        }}
      >
        {fields.map((f) => (
          <div className="field" key={f.name}>
            <label htmlFor={`edit-${f.name}`}>{f.label}</label>
            {f.type === "select" ? (
              <select id={`edit-${f.name}`} className="input" value={values[f.name]} onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}>
                {f.options?.map(([value, label]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            ) : f.type === "textarea" ? (
              <textarea
                id={`edit-${f.name}`}
                className="input"
                rows={3}
                required={f.required}
                value={values[f.name]}
                onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}
              />
            ) : (
              <input
                id={`edit-${f.name}`}
                className="input"
                type={f.type}
                required={f.required}
                {...(f.type === "number" ? { step: "0.01", min: "0.01" } : {})}
                value={values[f.name]}
                onChange={(e) => setValues({ ...values, [f.name]: e.target.value })}
              />
            )}
            {f.help && <span className="help">{f.help}</span>}
          </div>
        ))}
        <ErrorText>{error}</ErrorText>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn btn-ghost" type="button" onClick={onClose}>
            취소
          </button>
          <button className="btn btn-primary" type="submit" disabled={busy}>
            저장하기
          </button>
        </div>
      </form>
    </Modal>
  );
}
