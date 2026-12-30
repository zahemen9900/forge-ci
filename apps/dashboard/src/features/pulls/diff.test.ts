import { describe, expect, it } from "vitest";
import {
  annotateHunk,
  buildFileTree,
  buildSplitRows,
  groupReviewThreads,
  inlineDiff,
  parsePatch,
  statBlocks,
} from "./diff";

describe("parsePatch", () => {
  it("parses hunks, line numbers, additions, deletions, and no-newline markers", () => {
    const patch = [
      "@@ -10,4 +10,5 @@ function greet() {",
      " const a = 1;",
      "-const b = 2;",
      "+const b = 3;",
      "+const c = 4;",
      " return a + b;",
      "\\ No newline at end of file",
    ].join("\n");
    const hunks = parsePatch(patch);
    expect(hunks).toHaveLength(1);
    expect(hunks[0].oldStart).toBe(10);
    expect(hunks[0].newStart).toBe(10);
    expect(hunks[0].section).toBe("function greet() {");
    expect(hunks[0].lines.map((l) => [l.kind, l.oldLine, l.newLine])).toEqual([
      ["context", 10, 10],
      ["del", 11, null],
      ["add", null, 11],
      ["add", null, 12],
      ["context", 12, 13],
      ["meta", null, null],
    ]);
  });

  it("returns empty array for missing patch", () => {
    expect(parsePatch(null)).toEqual([]);
    expect(parsePatch("")).toEqual([]);
  });
});

describe("inlineDiff and annotateHunk", () => {
  it("highlights only the changed token between deleted and added lines", () => {
    const { oldSpans, newSpans } = inlineDiff(
      "const timeout = 1000;",
      "const timeout = 5000;",
    );
    expect(oldSpans.filter((s) => s.changed).map((s) => s.text)).toEqual([
      "1000",
    ]);
    expect(newSpans.filter((s) => s.changed).map((s) => s.text)).toEqual([
      "5000",
    ]);
  });

  it("pairs consecutive deletions and additions in unified and split views", () => {
    const [hunk] = parsePatch(
      "@@ -1,2 +1,3 @@\n-const x = 1;\n+const x = 2;\n+const y = 3;\n",
    );
    const annotated = annotateHunk(hunk);
    expect(annotated.lines[0].spans?.some((s) => s.changed)).toBe(true);
    expect(annotated.lines[1].spans?.some((s) => s.changed)).toBe(true);

    const rows = buildSplitRows(hunk);
    expect(rows).toHaveLength(2);
    expect(rows[0].left?.text).toBe("const x = 1;");
    expect(rows[0].right?.text).toBe("const x = 2;");
    expect(rows[1].left).toBeNull();
    expect(rows[1].right?.text).toBe("const y = 3;");
  });
});

describe("buildFileTree", () => {
  it("compresses single-child folders and sorts directories before files", () => {
    const tree = buildFileTree([
      {
        filename: "README.md",
        status: "modified",
        additions: 2,
        deletions: 1,
        changes: 3,
      },
      {
        filename: "apps/api/src/pulls.py",
        status: "added",
        additions: 50,
        deletions: 0,
        changes: 50,
      },
      {
        filename: "apps/api/src/projects.py",
        status: "modified",
        additions: 10,
        deletions: 2,
        changes: 12,
      },
    ]);
    expect(tree).toHaveLength(2);
    expect(tree[0].kind).toBe("dir");
    if (tree[0].kind === "dir") {
      expect(tree[0].name).toBe("apps/api/src");
      expect(tree[0].children.map((c) => c.name)).toEqual([
        "projects.py",
        "pulls.py",
      ]);
    }
    expect(tree[1].kind).toBe("file");
    expect(tree[1].name).toBe("README.md");
  });
});

describe("groupReviewThreads and statBlocks", () => {
  it("groups replies chronologically under root comments", () => {
    const threads = groupReviewThreads([
      {
        id: 2,
        in_reply_to: 1,
        author: "alice",
        body: "Fixed!",
        path: "a.ts",
        line: 5,
        side: "RIGHT",
        diff_hunk: "",
        created: 200,
        outdated: false,
        url: "https://github.com/a/b/pull/1#r2",
      },
      {
        id: 1,
        author: "bob",
        body: "Rename this",
        path: "a.ts",
        line: 5,
        side: "RIGHT",
        diff_hunk: "@@ -1 +1 @@",
        created: 100,
        outdated: false,
        url: "https://github.com/a/b/pull/1#r1",
      },
    ]);
    expect(threads).toHaveLength(1);
    expect(threads[0].comments.map((c) => c.id)).toEqual([1, 2]);
  });

  it("computes 5 proportional diff stat blocks", () => {
    expect(statBlocks(10, 0)).toEqual(["add", "add", "add", "add", "add"]);
    expect(statBlocks(0, 10)).toEqual(["del", "del", "del", "del", "del"]);
    expect(statBlocks(0, 0)).toEqual([
      "neutral",
      "neutral",
      "neutral",
      "neutral",
      "neutral",
    ]);
    expect(statBlocks(3, 1)).toEqual(["add", "add", "add", "add", "del"]);
  });
});
