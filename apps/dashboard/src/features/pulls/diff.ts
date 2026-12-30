import type { PullFile, PullReviewComment } from "../../api/github";

export type DiffSpan = {
  text: string;
  changed: boolean;
};

export type DiffLine = {
  kind: "context" | "add" | "del" | "meta";
  text: string;
  oldLine: number | null;
  newLine: number | null;
  spans?: DiffSpan[];
};

export type DiffHunk = {
  header: string;
  oldStart: number;
  oldCount: number;
  newStart: number;
  newCount: number;
  section: string;
  lines: DiffLine[];
};

export type SplitRow = {
  left: DiffLine | null;
  right: DiffLine | null;
};

export type ReviewThread = {
  id: number;
  path: string;
  line: number | null;
  originalLine: number | null;
  side: "LEFT" | "RIGHT";
  outdated: boolean;
  diffHunk: string;
  reviewId: number | null;
  comments: PullReviewComment[];
};

export type FileTreeNode =
  | {
      kind: "dir";
      name: string;
      path: string;
      children: FileTreeNode[];
    }
  | {
      kind: "file";
      name: string;
      path: string;
      file: PullFile;
    };

const HUNK_RE = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$/;
const TOKEN_RE = /[A-Za-z0-9_]+|\s+|[^\sA-Za-z0-9_]/g;
const MAX_INLINE_CHARS = 1200;

/** Parse a unified diff patch string from GitHub into structured hunks with exact line numbers. */
export function parsePatch(patch?: string | null): DiffHunk[] {
  if (!patch) return [];
  const rawLines = patch.replace(/\r\n/g, "\n").split("\n");
  const hunks: DiffHunk[] = [];
  let current: DiffHunk | null = null;
  let oldLine = 0;
  let newLine = 0;

  for (let i = 0; i < rawLines.length; i++) {
    const raw = rawLines[i];
    // GitHub patches often end with a trailing newline; ignore the empty final slot.
    if (i === rawLines.length - 1 && raw === "") break;
    const match = HUNK_RE.exec(raw);
    if (match) {
      oldLine = Number(match[1]);
      newLine = Number(match[3]);
      current = {
        header: raw,
        oldStart: oldLine,
        oldCount: match[2] === undefined ? 1 : Number(match[2]),
        newStart: newLine,
        newCount: match[4] === undefined ? 1 : Number(match[4]),
        section: match[5].trim(),
        lines: [],
      };
      hunks.push(current);
      continue;
    }
    if (!current) continue;
    if (raw.startsWith("+")) {
      current.lines.push({
        kind: "add",
        text: raw.slice(1),
        oldLine: null,
        newLine: newLine++,
      });
    } else if (raw.startsWith("-")) {
      current.lines.push({
        kind: "del",
        text: raw.slice(1),
        oldLine: oldLine++,
        newLine: null,
      });
    } else if (raw.startsWith("\\")) {
      current.lines.push({
        kind: "meta",
        text: raw,
        oldLine: null,
        newLine: null,
      });
    } else {
      current.lines.push({
        kind: "context",
        text: raw.startsWith(" ") ? raw.slice(1) : raw,
        oldLine: oldLine++,
        newLine: newLine++,
      });
    }
  }

  return hunks;
}

/** Highlight changed tokens between a deleted and added line using common prefix/suffix trimming. */
export function inlineDiff(
  oldText: string,
  newText: string,
): { oldSpans: DiffSpan[]; newSpans: DiffSpan[] } {
  if (
    oldText === newText ||
    oldText.length > MAX_INLINE_CHARS ||
    newText.length > MAX_INLINE_CHARS
  ) {
    return {
      oldSpans: [{ text: oldText, changed: false }],
      newSpans: [{ text: newText, changed: false }],
    };
  }
  const a = oldText.match(TOKEN_RE) ?? [];
  const b = newText.match(TOKEN_RE) ?? [];
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) {
    start++;
  }
  let endA = a.length;
  let endB = b.length;
  while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
    endA--;
    endB--;
  }
  // If literally everything changed, skip noisy full-line highlight.
  if (start === 0 && endA === a.length && endB === b.length) {
    return {
      oldSpans: [{ text: oldText, changed: false }],
      newSpans: [{ text: newText, changed: false }],
    };
  }
  const build = (tokens: string[], midEnd: number): DiffSpan[] => {
    const spans: DiffSpan[] = [];
    const push = (text: string, changed: boolean) => {
      if (!text) return;
      const prev = spans[spans.length - 1];
      if (prev && prev.changed === changed) prev.text += text;
      else spans.push({ text, changed });
    };
    push(tokens.slice(0, start).join(""), false);
    push(tokens.slice(start, midEnd).join(""), true);
    push(tokens.slice(midEnd).join(""), false);
    return spans.length ? spans : [{ text: "", changed: false }];
  };
  return {
    oldSpans: build(a, endA),
    newSpans: build(b, endB),
  };
}

/** Attach intra-line word highlights to consecutive deletion/addition pairs in a hunk. */
export function annotateHunk(hunk: DiffHunk): DiffHunk {
  const lines = hunk.lines.map((l) => ({ ...l }));
  let i = 0;
  while (i < lines.length) {
    if (lines[i].kind !== "del") {
      i++;
      continue;
    }
    const delStart = i;
    while (i < lines.length && lines[i].kind === "del") i++;
    const addStart = i;
    while (i < lines.length && lines[i].kind === "add") i++;
    const delCount = addStart - delStart;
    const addCount = i - addStart;
    const pairs = Math.min(delCount, addCount);
    if (pairs > 0 && Math.abs(delCount - addCount) <= 4) {
      for (let k = 0; k < pairs; k++) {
        const delLine = lines[delStart + k];
        const addLine = lines[addStart + k];
        const { oldSpans, newSpans } = inlineDiff(delLine.text, addLine.text);
        delLine.spans = oldSpans;
        addLine.spans = newSpans;
      }
    }
  }
  return { ...hunk, lines };
}

/** Convert an annotated hunk into paired left/right rows for side-by-side split diff view. */
export function buildSplitRows(hunk: DiffHunk): SplitRow[] {
  const annotated = annotateHunk(hunk);
  const rows: SplitRow[] = [];
  const { lines } = annotated;
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.kind === "context" || line.kind === "meta") {
      rows.push({ left: line, right: line });
      i++;
      continue;
    }
    const dels: DiffLine[] = [];
    const adds: DiffLine[] = [];
    while (i < lines.length && lines[i].kind === "del") {
      dels.push(lines[i++]);
    }
    while (i < lines.length && lines[i].kind === "add") {
      adds.push(lines[i++]);
    }
    const count = Math.max(dels.length, adds.length);
    for (let k = 0; k < count; k++) {
      rows.push({
        left: dels[k] ?? null,
        right: adds[k] ?? null,
      });
    }
  }
  return rows;
}

/** Group flat GitHub PR review comments into root+reply threads sorted chronologically. */
export function groupReviewThreads(
  comments: PullReviewComment[],
): ReviewThread[] {
  const sorted = [...comments].sort(
    (a, b) => a.created - b.created || a.id - b.id,
  );
  const byId = new Map<number, ReviewThread>();
  const threads: ReviewThread[] = [];

  for (const comment of sorted) {
    const parent = comment.in_reply_to
      ? byId.get(comment.in_reply_to)
      : undefined;
    if (parent) {
      parent.comments.push(comment);
      byId.set(comment.id, parent);
      continue;
    }
    const thread: ReviewThread = {
      id: comment.id,
      path: comment.path,
      line: comment.line ?? null,
      originalLine: comment.original_line ?? null,
      side: comment.side === "LEFT" ? "LEFT" : "RIGHT",
      outdated: comment.outdated,
      diffHunk: comment.diff_hunk,
      reviewId: comment.review_id ?? null,
      comments: [comment],
    };
    threads.push(thread);
    byId.set(comment.id, thread);
  }

  return threads;
}

/** Build a compressed directory tree from a flat list of changed files. */
export function buildFileTree(files: PullFile[]): FileTreeNode[] {
  type DirMap = {
    name: string;
    path: string;
    dirs: Map<string, DirMap>;
    files: PullFile[];
  };
  const root: DirMap = { name: "", path: "", dirs: new Map(), files: [] };

  for (const file of files) {
    const parts = file.filename.split("/");
    let cur = root;
    let prefix = "";
    for (let i = 0; i < parts.length - 1; i++) {
      const part = parts[i];
      prefix = prefix ? prefix + "/" + part : part;
      let next = cur.dirs.get(part);
      if (!next) {
        next = { name: part, path: prefix, dirs: new Map(), files: [] };
        cur.dirs.set(part, next);
      }
      cur = next;
    }
    cur.files.push(file);
  }

  function flatten(dir: DirMap): FileTreeNode[] {
    const dirNodes: FileTreeNode[] = [...dir.dirs.values()]
      .sort((a, b) => a.name.localeCompare(b.name))
      .map((child) => {
        let compressed = child;
        let name = child.name;
        while (compressed.dirs.size === 1 && compressed.files.length === 0) {
          const only = [...compressed.dirs.values()][0];
          name += "/" + only.name;
          compressed = only;
        }
        return {
          kind: "dir" as const,
          name,
          path: compressed.path,
          children: flatten(compressed),
        };
      });
    const fileNodes: FileTreeNode[] = [...dir.files]
      .sort((a, b) => a.filename.localeCompare(b.filename))
      .map((file) => ({
        kind: "file" as const,
        name: file.filename.split("/").pop() ?? file.filename,
        path: file.filename,
        file,
      }));
    return [...dirNodes, ...fileNodes];
  }

  return flatten(root);
}

/** Five-block visual proportion bar for additions vs deletions. */
export function statBlocks(
  additions: number,
  deletions: number,
): ("add" | "del" | "neutral")[] {
  const total = additions + deletions;
  if (total === 0) return Array(5).fill("neutral");
  const addCount =
    additions === 0
      ? 0
      : deletions === 0
        ? 5
        : Math.max(1, Math.min(4, Math.round((additions / total) * 5)));
  const delCount = deletions === 0 ? 0 : Math.min(5 - addCount, Math.max(1, 5 - addCount));
  const out: ("add" | "del" | "neutral")[] = [];
  for (let i = 0; i < addCount; i++) out.push("add");
  for (let i = 0; i < delCount; i++) out.push("del");
  while (out.length < 5) out.push("neutral");
  return out;
}

/** Count GitHub markdown task list checkboxes in a PR body. */
export function countTasks(text: string): { done: number; total: number } {
  const matches = text.match(/^\s*[-*+]\s+\[( |x|X)\]\s+/gm);
  if (!matches) return { done: 0, total: 0 };
  const done = matches.filter((m) => /\[[xX]\]/.test(m)).length;
  return { done, total: matches.length };
}
