import type { DiffSpan } from "./diff";

export type TokenKind =
  | "plain"
  | "comment"
  | "string"
  | "keyword"
  | "type"
  | "number"
  | "fn"
  | "prop";

export type SyntaxToken = {
  text: string;
  kind: TokenKind;
};

export type HighlightSegment = {
  text: string;
  kind: TokenKind;
  changed: boolean;
};

export type Lang =
  | "ts"
  | "py"
  | "sql"
  | "css"
  | "yaml"
  | "json"
  | "sh"
  | "md"
  | "go"
  | "rust"
  | "html"
  | "toml";

const MAX_HIGHLIGHT_CHARS = 1200;

const EXT_MAP: Record<string, Lang> = {
  ts: "ts",
  tsx: "ts",
  mts: "ts",
  cts: "ts",
  js: "ts",
  jsx: "ts",
  mjs: "ts",
  cjs: "ts",
  py: "py",
  pyi: "py",
  sql: "sql",
  css: "css",
  scss: "css",
  less: "css",
  yml: "yaml",
  yaml: "yaml",
  json: "json",
  jsonc: "json",
  sh: "sh",
  bash: "sh",
  zsh: "sh",
  md: "md",
  mdx: "md",
  go: "go",
  rs: "rust",
  html: "html",
  htm: "html",
  xml: "html",
  svg: "html",
  toml: "toml",
};

const LANG_ALIASES: Record<string, Lang> = {
  typescript: "ts",
  javascript: "ts",
  python: "py",
  shell: "sh",
  shellsession: "sh",
  markdown: "md",
  golang: "go",
  rust: "rust",
  dockerfile: "sh",
  ...EXT_MAP,
};

/** Detect a syntax language from a file path or fenced code-block info string. */
export function detectLang(pathOrLang?: string | null): Lang | null {
  if (!pathOrLang) return null;
  const cleaned = pathOrLang.trim().toLowerCase();
  if (!cleaned) return null;
  if (LANG_ALIASES[cleaned]) return LANG_ALIASES[cleaned];
  const base = cleaned.split("/").pop() ?? cleaned;
  if (base === "dockerfile" || base === "makefile") return "sh";
  const dot = base.lastIndexOf(".");
  if (dot === -1) return null;
  return EXT_MAP[base.slice(dot + 1)] ?? null;
}

const KEYWORDS: Record<Lang, Set<string>> = {
  ts: new Set([
    "async",
    "await",
    "break",
    "case",
    "catch",
    "class",
    "const",
    "continue",
    "default",
    "delete",
    "do",
    "else",
    "enum",
    "export",
    "extends",
    "false",
    "finally",
    "for",
    "from",
    "function",
    "if",
    "implements",
    "import",
    "in",
    "instanceof",
    "interface",
    "let",
    "new",
    "null",
    "of",
    "private",
    "protected",
    "public",
    "readonly",
    "return",
    "static",
    "super",
    "switch",
    "this",
    "throw",
    "true",
    "try",
    "type",
    "typeof",
    "undefined",
    "var",
    "void",
    "while",
    "yield",
    "as",
    "satisfies",
  ]),
  py: new Set([
    "and",
    "as",
    "assert",
    "async",
    "await",
    "break",
    "class",
    "continue",
    "def",
    "del",
    "elif",
    "else",
    "except",
    "False",
    "finally",
    "for",
    "from",
    "global",
    "if",
    "import",
    "in",
    "is",
    "lambda",
    "match",
    "case",
    "None",
    "nonlocal",
    "not",
    "or",
    "pass",
    "raise",
    "return",
    "True",
    "try",
    "while",
    "with",
    "yield",
    "self",
  ]),
  sql: new Set([
    "select",
    "from",
    "where",
    "insert",
    "into",
    "values",
    "update",
    "set",
    "delete",
    "create",
    "table",
    "index",
    "alter",
    "drop",
    "join",
    "left",
    "right",
    "inner",
    "outer",
    "on",
    "as",
    "and",
    "or",
    "not",
    "null",
    "is",
    "in",
    "exists",
    "distinct",
    "order",
    "by",
    "group",
    "having",
    "limit",
    "offset",
    "union",
    "all",
    "case",
    "when",
    "then",
    "else",
    "end",
    "returning",
    "conflict",
    "do",
    "nothing",
    "begin",
    "commit",
    "true",
    "false",
    "desc",
    "asc",
    "filter",
    "over",
  ]),
  css: new Set([
    "from",
    "to",
    "and",
    "not",
    "only",
    "important",
    "inherit",
    "initial",
    "unset",
    "none",
    "auto",
    "solid",
    "transparent",
  ]),
  yaml: new Set(["true", "false", "null", "yes", "no", "on", "off"]),
  json: new Set(["true", "false", "null"]),
  sh: new Set([
    "if",
    "then",
    "else",
    "elif",
    "fi",
    "for",
    "in",
    "do",
    "done",
    "while",
    "case",
    "esac",
    "function",
    "return",
    "exit",
    "export",
    "local",
    "set",
    "true",
    "false",
    "FROM",
    "RUN",
    "COPY",
    "WORKDIR",
    "ENV",
    "ARG",
    "CMD",
    "ENTRYPOINT",
    "EXPOSE",
    "USER",
  ]),
  md: new Set(),
  go: new Set([
    "break",
    "case",
    "chan",
    "const",
    "continue",
    "default",
    "defer",
    "else",
    "fallthrough",
    "for",
    "func",
    "go",
    "goto",
    "if",
    "import",
    "interface",
    "map",
    "package",
    "range",
    "return",
    "select",
    "struct",
    "switch",
    "type",
    "var",
    "true",
    "false",
    "nil",
  ]),
  rust: new Set([
    "as",
    "async",
    "await",
    "break",
    "const",
    "continue",
    "crate",
    "else",
    "enum",
    "extern",
    "false",
    "fn",
    "for",
    "if",
    "impl",
    "in",
    "let",
    "loop",
    "match",
    "mod",
    "move",
    "mut",
    "pub",
    "ref",
    "return",
    "self",
    "Self",
    "static",
    "struct",
    "super",
    "trait",
    "true",
    "type",
    "unsafe",
    "use",
    "where",
    "while",
  ]),
  html: new Set(),
  toml: new Set(["true", "false"]),
};

const HASH_COMMENT_LANGS = new Set<Lang>(["py", "sh", "yaml", "toml"]);
const SLASH_COMMENT_LANGS = new Set<Lang>(["ts", "css", "json", "go", "rust"]);

function pushToken(out: SyntaxToken[], kind: TokenKind, text: string) {
  if (!text) return;
  const prev = out[out.length - 1];
  if (prev && prev.kind === kind) prev.text += text;
  else out.push({ kind, text });
}

function scanQuoted(line: string, start: number, quote: string): number {
  let i = start + 1;
  while (i < line.length) {
    if (line[i] === "\\" && i + 1 < line.length) {
      i += 2;
      continue;
    }
    if (line[i] === quote) return i + 1;
    i++;
  }
  return line.length;
}

/** Lightweight single-line syntax tokenizer designed for diff lines and code previews. */
export function tokenizeLine(line: string, lang: Lang | null): SyntaxToken[] {
  if (!lang || !line || line.length > MAX_HIGHLIGHT_CHARS) {
    return [{ kind: "plain", text: line }];
  }

  // Whole-line Markdown headings / blockquotes
  if (lang === "md") {
    if (/^\s*#{1,6}\s/.test(line)) return [{ kind: "keyword", text: line }];
    if (/^\s*>/.test(line)) return [{ kind: "comment", text: line }];
    if (/^\s*```/.test(line)) return [{ kind: "prop", text: line }];
  }

  // YAML / TOML leading key: value
  const tokens: SyntaxToken[] = [];
  let i = 0;

  if (lang === "yaml") {
    const m = /^(\s*(?:-\s+)?)([A-Za-z0-9_.-]+)(\s*:)(.*)$/.exec(line);
    if (m && !m[2].startsWith("#")) {
      pushToken(tokens, "plain", m[1]);
      pushToken(tokens, "prop", m[2]);
      pushToken(tokens, "plain", m[3]);
      i = m[1].length + m[2].length + m[3].length;
    }
  } else if (lang === "toml") {
    const section = /^(\s*\[+[^\]]+\]+)(.*)$/.exec(line);
    if (section) {
      pushToken(tokens, "type", section[1]);
      i = section[1].length;
    } else {
      const kv = /^(\s*)([A-Za-z0-9_.-]+)(\s*=)/.exec(line);
      if (kv) {
        pushToken(tokens, "plain", kv[1]);
        pushToken(tokens, "prop", kv[2]);
        pushToken(tokens, "plain", kv[3]);
        i = kv[0].length;
      }
    }
  } else if (lang === "css") {
    const prop = /^(\s*)(--?[A-Za-z0-9-]+|[a-z-]+)(\s*:)/.exec(line);
    if (prop) {
      pushToken(tokens, "plain", prop[1]);
      pushToken(tokens, "prop", prop[2]);
      pushToken(tokens, "plain", prop[3]);
      i = prop[0].length;
    }
  }

  const kw = KEYWORDS[lang];

  while (i < line.length) {
    const ch = line[i];
    const rest = line.slice(i);

    // Line comments
    if (
      (HASH_COMMENT_LANGS.has(lang) && ch === "#") ||
      (SLASH_COMMENT_LANGS.has(lang) && rest.startsWith("//")) ||
      (lang === "sql" && rest.startsWith("--"))
    ) {
      pushToken(tokens, "comment", rest);
      break;
    }

    // Block comment slice on a single line (/* ... */ or leading * )
    if (
      (SLASH_COMMENT_LANGS.has(lang) || lang === "sql") &&
      rest.startsWith("/*")
    ) {
      const end = line.indexOf("*/", i + 2);
      const stop = end === -1 ? line.length : end + 2;
      pushToken(tokens, "comment", line.slice(i, stop));
      i = stop;
      continue;
    }
    if (lang === "html" && rest.startsWith("<!--")) {
      const end = line.indexOf("-->", i + 4);
      const stop = end === -1 ? line.length : end + 3;
      pushToken(tokens, "comment", line.slice(i, stop));
      i = stop;
      continue;
    }

    // HTML / JSX tags
    if (lang === "html" && ch === "<") {
      const tag = /^<\/?[A-Za-z][A-Za-z0-9:_-]*/.exec(rest);
      if (tag) {
        pushToken(tokens, "keyword", tag[0]);
        i += tag[0].length;
        continue;
      }
    }

    // Decorators / CSS @rules
    if ((lang === "py" || lang === "ts" || lang === "css") && ch === "@") {
      const dec = /^@[A-Za-z_][A-Za-z0-9_.-]*/.exec(rest);
      if (dec) {
        pushToken(tokens, "type", dec[0]);
        i += dec[0].length;
        continue;
      }
    }

    // Strings
    if (ch === '"' || ch === "'" || (ch === "`" && lang !== "sql")) {
      const stop = scanQuoted(line, i, ch);
      const text = line.slice(i, stop);
      // JSON property keys: "key":
      if (lang === "json" && /^\s*:/.test(line.slice(stop))) {
        pushToken(tokens, "prop", text);
      } else {
        pushToken(tokens, "string", text);
      }
      i = stop;
      continue;
    }

    // Numbers & hex colors in CSS
    if (lang === "css" && ch === "#") {
      const hex = /^#[0-9a-fA-F]{3,8}\b/.exec(rest);
      if (hex) {
        pushToken(tokens, "number", hex[0]);
        i += hex[0].length;
        continue;
      }
    }
    if (
      (ch >= "0" && ch <= "9") &&
      (i === 0 || !/[A-Za-z0-9_$]/.test(line[i - 1]))
    ) {
      const num = /^(?:0x[0-9a-fA-F_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:e[+-]?\d+)?)(?:px|rem|em|vh|vw|%|ms|s|fr|deg|n)?/.exec(
        rest,
      );
      if (num) {
        pushToken(tokens, "number", num[0]);
        i += num[0].length;
        continue;
      }
    }

    // Identifiers, keywords, types, functions
    if (/[A-Za-z_$]/.test(ch)) {
      const ident = /^[A-Za-z_$][A-Za-z0-9_$]*/.exec(rest);
      if (ident) {
        const word = ident[0];
        const nextChar = line[i + word.length];
        const check = lang === "sql" ? word.toLowerCase() : word;
        if (kw.has(check)) {
          pushToken(tokens, "keyword", word);
        } else if (nextChar === "(") {
          pushToken(tokens, "fn", word);
        } else if (
          (lang === "ts" || lang === "py" || lang === "go" || lang === "rust") &&
          /^[A-Z][A-Za-z0-9_]*$/.test(word) &&
          /[a-z]/.test(word)
        ) {
          pushToken(tokens, "type", word);
        } else if (lang === "html" && nextChar === "=") {
          pushToken(tokens, "prop", word);
        } else {
          pushToken(tokens, "plain", word);
        }
        i += word.length;
        continue;
      }
    }

    pushToken(tokens, "plain", ch);
    i++;
  }

  return tokens.length ? tokens : [{ kind: "plain", text: line }];
}

/**
 * Intersect syntax tokens with intra-line word-diff spans so changed tokens keep both
 * their syntax color and their diff highlight mark.
 */
export function highlightDiffLine(
  text: string,
  lang: Lang | null,
  spans?: DiffSpan[],
): HighlightSegment[] {
  const syntax = tokenizeLine(text, lang);
  if (!spans || spans.length === 0) {
    return syntax.map((t) => ({ ...t, changed: false }));
  }

  const out: HighlightSegment[] = [];
  let sIdx = 0;
  let sOff = 0;
  let dIdx = 0;
  let dOff = 0;

  while (sIdx < syntax.length && dIdx < spans.length) {
    const sTok = syntax[sIdx];
    const dSpan = spans[dIdx];
    const sRem = sTok.text.length - sOff;
    const dRem = dSpan.text.length - dOff;
    const take = Math.min(sRem, dRem);
    if (take > 0) {
      const piece = sTok.text.slice(sOff, sOff + take);
      const prev = out[out.length - 1];
      if (prev && prev.kind === sTok.kind && prev.changed === dSpan.changed) {
        prev.text += piece;
      } else {
        out.push({ text: piece, kind: sTok.kind, changed: dSpan.changed });
      }
    }
    sOff += take;
    dOff += take;
    if (sOff >= sTok.text.length) {
      sIdx++;
      sOff = 0;
    }
    if (dOff >= dSpan.text.length) {
      dIdx++;
      dOff = 0;
    }
  }

  return out;
}
