"use client";

import { Icon } from "../../../_components/Icon";
import { categories } from "../../../_lib/format";
import type { SearchConditions } from "../../../_lib/types";

const dots = (day: string) => day.replaceAll("-", ".");

/** 적용한 검색 조건. 하나씩 빼면 남은 조건으로 다시 찾고, 모두 빼면 null을 준다 */
export function SearchChips({ conditions, onChange }: { conditions: SearchConditions; onChange: (next: SearchConditions | null) => void }) {
  const { date_from, date_to, activity_types, tags, keywords } = conditions;
  const chips: { label: string; without: SearchConditions }[] = [];
  if (date_from || date_to)
    chips.push({
      label: `${date_from ? dots(date_from) : ""} ~ ${date_to ? dots(date_to) : ""}`,
      without: { ...conditions, date_from: null, date_to: null },
    });
  for (const type of activity_types)
    chips.push({ label: categories[type].label, without: { ...conditions, activity_types: activity_types.filter((x) => x !== type) } });
  for (const tag of tags) chips.push({ label: `#${tag}`, without: { ...conditions, tags: tags.filter((x) => x !== tag) } });
  for (const word of keywords) chips.push({ label: word, without: { ...conditions, keywords: keywords.filter((x) => x !== word) } });

  return chips.map((chip) => (
    <button key={chip.label} type="button" className="chip is-on" aria-label={`${chip.label} 조건 빼기`} onClick={() => onChange(chips.length > 1 ? chip.without : null)}>
      {chip.label} <Icon name="x" size={14} />
    </button>
  ));
}
