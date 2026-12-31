import { expect, it } from "vitest";
import { find, type Item } from "./palette";

const item = (label: string, group: Item["group"] = "Pages", words = "") =>
  ({ id: label, label, group, words, run: () => {} }) as unknown as Item;
const items = [
  item("Overview"),
  item("Workers"),
  item("acme/work-os", "Repositories"),
  item("acme/storefront", "Repositories"),
  item("#7 Rework caching", "Pull requests", "perf/cache"),
];
const labels = (query: string) =>
  find(items, query).flatMap((g) => g.items.map((i) => i.label));

it("keeps the given order without a query", () => {
  expect(find(items, "  ").map((g) => g.name)).toEqual([
    "Pages",
    "Repositories",
    "Pull requests",
  ]);
});
it("puts the best match first, also across groups", () => {
  expect(labels("work")).toEqual([
    "Workers",
    "acme/work-os",
    "#7 Rework caching",
  ]);
  expect(labels("work-os")[0]).toBe("acme/work-os");
  expect(labels("store")[0]).toBe("acme/storefront");
});
it("needs every word, in any order and any case", () => {
  expect(labels("CACHE rework")).toEqual(["#7 Rework caching"]);
  expect(labels("work nothing")).toEqual([]);
});
it("falls back to letters in order", () => {
  expect(labels("stfr")).toEqual(["acme/storefront"]);
  expect(labels("ovw")).toEqual(["Overview"]);
  expect(labels("zq")).toEqual([]);
});
it("limits each group", () => {
  const many = Array.from({ length: 30 }, (_, i) =>
    item("acme/r" + i, "Repositories"),
  );
  expect(find(many, "")[0].items).toHaveLength(6);
  expect(find(many, "acme")[0].items).toHaveLength(8);
});
