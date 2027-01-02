import type { ReactNode } from "react";

export const groups = [
  "Pages",
  "Repositories",
  "Pull requests",
  "Runs",
  "Actions",
] as const;
export type Item = {
  id: string;
  group: (typeof groups)[number];
  label: string;
  /** Shown after the label, and searched. */
  note?: string;
  /** Searched, but not shown. */
  words?: string;
  icon?: ReactNode;
  run: () => void;
};
export type Found = { name: Item["group"]; items: Item[] };

const BROWSE = 6;
const SEARCH = 8;

/** Zero when a word is missing. A match at the start of a word counts more. */
function score(item: Item, words: string[]) {
  const label = item.label.toLowerCase();
  const rest = ((item.note ?? "") + " " + (item.words ?? "")).toLowerCase();
  let total = 0;
  for (const word of words) {
    const at = label.indexOf(word);
    if (at === 0) total += 5;
    else if (at > 0) total += /[a-z0-9]/.test(label[at - 1]) ? 2 : 4;
    else if (rest.includes(word)) total += 1;
    else return 0;
  }
  return total;
}
/** The letters in order, with gaps. Higher when they are close together. */
function loose(item: Item, letters: string) {
  const label = item.label.toLowerCase();
  const first = label.indexOf(letters[0]);
  let at = first;
  for (const letter of letters.slice(1)) {
    if (at < 0) return 0;
    at = label.indexOf(letter, at + 1);
  }
  return at < 0 ? 0 : letters.length / (at - first + 1);
}

/** What matches, in groups. The group with the best match comes first. */
export function find(items: Item[], query: string): Found[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const pick = (rate: (item: Item) => number, limit: number) =>
    groups
      .map((name) => ({
        name,
        // Sorting keeps the given order of equal matches.
        rated: items
          .filter((i) => i.group === name)
          .map((item) => ({ item, rate: rate(item) }))
          .filter((r) => r.rate > 0)
          .sort((a, b) => b.rate - a.rate)
          .slice(0, name === "Pages" ? undefined : limit),
      }))
      .filter((g) => g.rated.length)
      .sort((a, b) => b.rated[0].rate - a.rated[0].rate)
      .map((g) => ({ name: g.name, items: g.rated.map((r) => r.item) }));
  if (!words.length) return pick(() => 1, BROWSE);
  const exact = pick((item) => score(item, words), SEARCH);
  // Only without a real match, because loose ones are often not what was meant.
  return exact.length
    ? exact
    : pick((item) => loose(item, words.join("")), SEARCH);
}
