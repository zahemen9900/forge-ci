import { describe, expect, it } from "vitest";
import { detectLang, highlightDiffLine, tokenizeLine } from "./highlight";
import { inlineDiff } from "./diff";

describe("detectLang", () => {
  it("maps file extensions, special filenames, and fenced block aliases", () => {
    expect(detectLang("apps/api/pulls.py")).toBe("py");
    expect(detectLang("src/lib/work-os-admin.test.mts")).toBe("ts");
    expect(detectLang("styles/pulls.css")).toBe("css");
    expect(detectLang("migrations/001.sql")).toBe("sql");
    expect(detectLang(".github/workflows/checks.yml")).toBe("yaml");
    expect(detectLang("Dockerfile")).toBe("sh");
    expect(detectLang("typescript")).toBe("ts");
    expect(detectLang("unknown.bin")).toBeNull();
  });
});

describe("tokenizeLine", () => {
  it("tokenizes TypeScript keywords, types, functions, strings, numbers, and comments", () => {
    const tokens = tokenizeLine(
      'const limit: Response = computeLimit("fast", 42); // note',
      "ts",
    );
    expect(tokens.find((t) => t.text === "const")?.kind).toBe("keyword");
    expect(tokens.find((t) => t.text === "Response")?.kind).toBe("type");
    expect(tokens.find((t) => t.text === "computeLimit")?.kind).toBe("fn");
    expect(tokens.find((t) => t.text === '"fast"')?.kind).toBe("string");
    expect(tokens.find((t) => t.text === "42")?.kind).toBe("number");
    expect(tokens.find((t) => t.text === "// note")?.kind).toBe("comment");
  });

  it("tokenizes Python keywords, decorators, and comments", () => {
    const tokens = tokenizeLine("def decode(n=10): # chunk", "py");
    expect(tokens.find((t) => t.text === "def")?.kind).toBe("keyword");
    expect(tokens.find((t) => t.text === "decode")?.kind).toBe("fn");
    expect(tokens.find((t) => t.text === "10")?.kind).toBe("number");
    expect(tokens.find((t) => t.text === "# chunk")?.kind).toBe("comment");
  });

  it("tokenizes JSON keys separately from string values", () => {
    const tokens = tokenizeLine('  "version": "0.1.7",', "json");
    expect(tokens.find((t) => t.text === '"version"')?.kind).toBe("prop");
    expect(tokens.find((t) => t.text === '"0.1.7"')?.kind).toBe("string");
  });
});

describe("highlightDiffLine", () => {
  it("preserves exact text while intersecting syntax tokens with intra-line diff spans", () => {
    const oldText = "const maxMinutes = 2;";
    const newText = "const maxMinutes = 10;";
    const { oldSpans, newSpans } = inlineDiff(oldText, newText);
    const oldSegs = highlightDiffLine(oldText, "ts", oldSpans);
    const newSegs = highlightDiffLine(newText, "ts", newSpans);

    expect(oldSegs.map((s) => s.text).join("")).toBe(oldText);
    expect(newSegs.map((s) => s.text).join("")).toBe(newText);
    expect(oldSegs.find((s) => s.text === "2")).toEqual({
      text: "2",
      kind: "number",
      changed: true,
    });
    expect(newSegs.find((s) => s.text === "10")).toEqual({
      text: "10",
      kind: "number",
      changed: true,
    });
    expect(newSegs.find((s) => s.text === "const")).toEqual({
      text: "const",
      kind: "keyword",
      changed: false,
    });
  });
});
