import { Fragment, useState, type ReactNode } from "react";
import { Check, CheckSquare, Copy, Square } from "lucide-react";
import { detectLang, tokenizeLine } from "./highlight";

const SAFE_LINK = /^https?:\/\/[^\s<>"]+$/;
const TABLE_SEP = /^\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?$/;
const HEADING_RE = /^(#{1,6})\s+(.+)$/;
const UL_RE = /^[-*+]\s+(.*)$/;
const OL_RE = /^\d+\.\s+(.*)$/;
const TASK_RE = /^\[( |x|X)\]\s+(.*)$/;
const HR_RE = /^(?:---+|\*\*\*+|___+|<hr\s*\/?>)\s*$/i;
const FENCE_RE = /^(`{3,}|~{3,})\s*([A-Za-z0-9_+.-]*)\s*$/;
const DETAILS_OPEN_RE = /^<details(\s[^>]*)?>$/i;
const DETAILS_CLOSE_RE = /^<\/details>$/i;
const HTML_LIST_OPEN_RE = /^<(ol|ul)(\s[^>]*)?>$/i;
const HTML_HEADING_RE = /^<h([1-6])(?:\s[^>]*)?>([\s\S]+?)<\/h\1>$/i;

const ENTITIES: Record<string, string> = {
  nbsp: "\u00A0",
  amp: "&",
  lt: "<",
  gt: ">",
  quot: '"',
  apos: "'",
  "#39": "'",
  "#x27": "'",
  middot: "·",
  mdash: "—",
  ndash: "–",
  hellip: "…",
  rarr: "→",
  larr: "←",
};

function decodeEntities(text: string): string {
  return text.replace(
    /&(nbsp|amp|lt|gt|quot|apos|#39|#x27|middot|mdash|ndash|hellip|rarr|larr);/gi,
    (full, name: string) => ENTITIES[name.toLowerCase()] ?? full,
  );
}

function unescapeProse(text: string): string {
  return decodeEntities(
    text.replace(/\\([\\`*{}\]()#+\-.!_|~<>])/g, "$1"),
  );
}

function readAttr(attrs: string, name: string): string | null {
  const re = new RegExp(
    `(?:^|\\s)${name}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s"'=<>` + "`" + `]+))`,
    "i",
  );
  const m = re.exec(attrs);
  if (!m) return null;
  return decodeEntities(m[1] ?? m[2] ?? m[3] ?? "");
}

function safeHref(raw: string | null | undefined): string | null {
  if (!raw) return null;
  const cleaned = decodeEntities(raw.trim());
  return SAFE_LINK.test(cleaned) ? cleaned : null;
}

/**
 * Strip HTML comments and normalize wrapper-only layout tags outside fenced code blocks
 * and inline backtick code spans, without ever executing or injecting raw HTML.
 */
function preprocessMarkdown(raw: string): string {
  const normalized = raw.replace(/\r\n/g, "\n");
  const lines = normalized.split("\n");
  const segments: { code: boolean; text: string }[] = [];
  let buf: string[] = [];
  let inFence: string | null = null;

  for (const line of lines) {
    if (!inFence) {
      const m = FENCE_RE.exec(line.trim());
      if (m) {
        if (buf.length) {
          segments.push({ code: false, text: buf.join("\n") });
          buf = [];
        }
        inFence = m[1][0].repeat(m[1].length);
        buf.push(line);
        continue;
      }
      buf.push(line);
    } else {
      buf.push(line);
      if (line.trim().startsWith(inFence)) {
        segments.push({ code: true, text: buf.join("\n") });
        buf = [];
        inFence = null;
      }
    }
  }
  if (buf.length) {
    segments.push({ code: inFence !== null, text: buf.join("\n") });
  }

  return segments
    .map((seg) => {
      if (seg.code) return seg.text;
      // Preserve inline backtick spans while stripping HTML comments outside them.
      const parts = seg.text.split(/(`[^`\n]+`)/g);
      let cleaned = parts
        .map((part, idx) =>
          idx % 2 === 1 ? part : part.replace(/<!--[\s\S]*?-->/g, ""),
        )
        .join("");

      // Remove empty layout wrappers (<dl>, <dd>, <dt>, <div>, <p>, and <h6> wrapping <details>).
      cleaned = cleaned.replace(
        /<\/?(?:dl|dd|dt|div|p)(?:\s[^>]*)?>/gi,
        "\n",
      );
      cleaned = cleaned.replace(
        /<h[1-6](?:\s[^>]*)?>\s*(?=<details\b)/gi,
        "\n",
      );
      cleaned = cleaned.replace(/(<\/details>)\s*<\/h[1-6]>/gi, "$1\n");

      // Ensure block-level <details>, </details>, <ol>, </ol>, <ul>, </ul> sit on their own lines.
      cleaned = cleaned.replace(
        /(<details(?:\s[^>]*)?>|<\/details>|<\/?(?:ol|ul)(?:\s[^>]*)?>)/gi,
        "\n$1\n",
      );

      // Collapse multi-line <summary>...</summary> onto one logical line for clean parsing.
      cleaned = cleaned.replace(
        /<summary(?:\s[^>]*)?>([\s\S]*?)<\/summary>/gi,
        (_, inner: string) =>
          `\n<summary>${inner.replace(/\s*\n\s*/g, " ").trim()}</summary>\n`,
      );

      // Collapse multi-line <a ...>...</a> and <picture>...</picture> and <img ...> tags so
      // wrapped attributes don't split across paragraph lines.
      cleaned = cleaned.replace(
        /<picture(?:\s[^>]*)?>([\s\S]*?)<\/picture>/gi,
        (full) => full.replace(/\s*\n\s*/g, " "),
      );
      cleaned = cleaned.replace(
        /<img\b[^>]*>/gi,
        (full) => full.replace(/\s*\n\s*/g, " "),
      );
      cleaned = cleaned.replace(
        /<a\b[^>]*>([\s\S]*?)<\/a>/gi,
        (full) => full.replace(/\s*\n\s*/g, " "),
      );

      // Remove leading-only standalone <br> right after <summary> or block boundaries.
      cleaned = cleaned.replace(/(<\/summary>)\s*(?:<br\s*\/?>\s*)+/gi, "$1\n");
      cleaned = cleaned.replace(/^\s*(?:<br\s*\/?>\s*)+$/gim, "");

      return cleaned;
    })
    .join("\n");
}

function renderPictureOrImg(html: string, key: number): ReactNode {
  const imgMatch = /<img\b([^>]*)>/i.exec(html);
  const attrs = imgMatch ? imgMatch[1] : "";
  const alt = (readAttr(attrs, "alt") ?? readAttr(attrs, "title") ?? "").trim();
  if (!alt) return null;
  return (
    <span className="md-img-badge" key={key}>
      {alt}
    </span>
  );
}

/** Find matching closing tag for simple inline HTML pairs (handles nesting of the same tag). */
function findClosingTag(text: string, tag: string, from: number): number {
  const openRe = new RegExp(`<${tag}(?:\\s[^>]*)?>`, "gi");
  const closeRe = new RegExp(`</${tag}>`, "gi");
  let depth = 1;
  let pos = from;
  while (pos < text.length) {
    openRe.lastIndex = pos;
    closeRe.lastIndex = pos;
    const nextOpen = openRe.exec(text);
    const nextClose = closeRe.exec(text);
    if (!nextClose) return -1;
    if (nextOpen && nextOpen.index < nextClose.index) {
      depth++;
      pos = nextOpen.index + nextOpen[0].length;
    } else {
      depth--;
      if (depth === 0) return nextClose.index;
      pos = nextClose.index + nextClose[0].length;
    }
  }
  return -1;
}

/** Match `[label](url)` or `[label](<url>)`, allowing one level of balanced brackets in `label`. */
function matchMarkdownLink(
  text: string,
  start: number,
): { label: string; href: string; end: number } | null {
  if (text[start] !== "[") return null;
  let depth = 0;
  let closeBracket = -1;
  for (let i = start; i < text.length; i++) {
    const ch = text[i];
    if (ch === "\n") return null;
    if (ch === "\\" && i + 1 < text.length) {
      i++;
      continue;
    }
    if (ch === "[") depth++;
    else if (ch === "]") {
      depth--;
      if (depth === 0) {
        closeBracket = i;
        break;
      }
    }
  }
  if (closeBracket === -1 || text[closeBracket + 1] !== "(") return null;
  const label = text.slice(start + 1, closeBracket);
  const afterParen = closeBracket + 2;
  if (text[afterParen] === "<") {
    const closeAngle = text.indexOf(">)", afterParen + 1);
    if (closeAngle === -1) return null;
    const rawHref = text.slice(afterParen + 1, closeAngle);
    const href = safeHref(rawHref);
    if (!href) return null;
    return { label, href, end: closeAngle + 2 };
  }
  const closeParen = text.indexOf(")", afterParen);
  if (closeParen === -1) return null;
  const rawHref = text.slice(afterParen, closeParen);
  const href = safeHref(rawHref);
  if (!href) return null;
  return { label, href, end: closeParen + 1 };
}

const INLINE_TRIGGER =
  /`|<br\s*\/?>|<picture\b|<img\b|<a\b|<\/?(?:strong|b|em|i|code|sup|sub|del|s)\b|!\[|\[|\*\*|~~|\*|https?:\/\//i;

function renderInline(text: string, depth = 0): ReactNode[] {
  if (depth > 8) return [unescapeProse(text)];
  const out: ReactNode[] = [];
  let pos = 0;
  let key = 0;

  while (pos < text.length) {
    const rest = text.slice(pos);
    const m = INLINE_TRIGGER.exec(rest);
    if (!m) {
      out.push(unescapeProse(rest));
      break;
    }
    if (m.index > 0) {
      out.push(unescapeProse(rest.slice(0, m.index)));
      pos += m.index;
    }

    const slice = text.slice(pos);

    // 1. Inline backtick code span
    if (slice.startsWith("`")) {
      const end = text.indexOf("`", pos + 1);
      if (end !== -1 && !text.slice(pos + 1, end).includes("\n")) {
        out.push(<code key={key++}>{text.slice(pos + 1, end)}</code>);
        pos = end + 1;
        continue;
      }
      out.push("`");
      pos += 1;
      continue;
    }

    // 2. HTML <br>
    const brMatch = /^<br\s*\/?>/i.exec(slice);
    if (brMatch) {
      out.push(<br key={key++} />);
      pos += brMatch[0].length;
      continue;
    }

    // 3. HTML <picture>...</picture>
    const picMatch = /^<picture(?:\s[^>]*)?>([\s\S]*?)<\/picture>/i.exec(slice);
    if (picMatch) {
      const node = renderPictureOrImg(picMatch[1], key++);
      if (node) out.push(node);
      pos += picMatch[0].length;
      continue;
    }

    // 4. Standalone HTML <img ...>
    const imgMatch = /^<img\b[^>]*>/i.exec(slice);
    if (imgMatch) {
      const node = renderPictureOrImg(imgMatch[0], key++);
      if (node) out.push(node);
      pos += imgMatch[0].length;
      continue;
    }

    // 5. HTML <a href="...">...</a>
    const aOpen = /^<a\b([^>]*)>/i.exec(slice);
    if (aOpen) {
      const closeIdx = findClosingTag(text, "a", pos + aOpen[0].length);
      if (closeIdx !== -1) {
        const inner = text.slice(pos + aOpen[0].length, closeIdx);
        const href = safeHref(readAttr(aOpen[1], "href"));
        const children = renderInline(inner, depth + 1);
        if (href) {
          out.push(
            <a key={key++} href={href} target="_blank" rel="noreferrer">
              {children.length ? children : href}
            </a>,
          );
        } else {
          out.push(<Fragment key={key++}>{children}</Fragment>);
        }
        pos = closeIdx + "</a>".length;
        continue;
      }
    }

    // 6. Safe HTML inline formatting pairs
    const tagOpen =
      /^<(strong|b|em|i|code|sup|sub|del|s)(?:\s[^>]*)?>/i.exec(slice);
    if (tagOpen) {
      const tag = tagOpen[1].toLowerCase();
      const closeIdx = findClosingTag(text, tag, pos + tagOpen[0].length);
      if (closeIdx !== -1) {
        const inner = text.slice(pos + tagOpen[0].length, closeIdx);
        const endPos = closeIdx + `</${tag}>`.length;
        if (tag === "code") {
          out.push(<code key={key++}>{decodeEntities(inner)}</code>);
        } else {
          const children = renderInline(inner, depth + 1);
          if (tag === "strong" || tag === "b")
            out.push(<strong key={key++}>{children}</strong>);
          else if (tag === "em" || tag === "i")
            out.push(<em key={key++}>{children}</em>);
          else if (tag === "sup") out.push(<sup key={key++}>{children}</sup>);
          else if (tag === "sub") out.push(<sub key={key++}>{children}</sub>);
          else out.push(<del key={key++}>{children}</del>);
        }
        pos = endPos;
        continue;
      }
    }

    // 7. Markdown image ![alt](url) or ![alt](<url>)
    if (slice.startsWith("![")) {
      const parsed = matchMarkdownLink(text, pos + 1);
      if (parsed) {
        const alt = decodeEntities(parsed.label).trim();
        if (alt) {
          out.push(
            <span className="md-img-badge" key={key++}>
              {alt}
            </span>,
          );
        }
        pos = parsed.end;
        continue;
      }
    }

    // 8. Markdown link [label](url) or [label](<url>)
    if (slice.startsWith("[")) {
      const parsed = matchMarkdownLink(text, pos);
      if (parsed) {
        out.push(
          <a key={key++} href={parsed.href} target="_blank" rel="noreferrer">
            {renderInline(parsed.label, depth + 1)}
          </a>,
        );
        pos = parsed.end;
        continue;
      }
    }

    // 9. Bold **...**
    if (slice.startsWith("**")) {
      const end = text.indexOf("**", pos + 2);
      if (end !== -1 && end > pos + 2 && !text.slice(pos + 2, end).includes("\n")) {
        out.push(
          <strong key={key++}>
            {renderInline(text.slice(pos + 2, end), depth + 1)}
          </strong>,
        );
        pos = end + 2;
        continue;
      }
    }

    // 10. Strikethrough ~~...~~
    if (slice.startsWith("~~")) {
      const end = text.indexOf("~~", pos + 2);
      if (end !== -1 && end > pos + 2 && !text.slice(pos + 2, end).includes("\n")) {
        out.push(
          <del key={key++}>
            {renderInline(text.slice(pos + 2, end), depth + 1)}
          </del>,
        );
        pos = end + 2;
        continue;
      }
    }

    // 11. Italic *...*
    if (slice.startsWith("*") && !slice.startsWith("**")) {
      const end = text.indexOf("*", pos + 1);
      if (
        end !== -1 &&
        end > pos + 1 &&
        text[pos + 1] !== " " &&
        text[end - 1] !== " " &&
        !text.slice(pos + 1, end).includes("\n")
      ) {
        out.push(
          <em key={key++}>
            {renderInline(text.slice(pos + 1, end), depth + 1)}
          </em>,
        );
        pos = end + 1;
        continue;
      }
    }

    // 12. Bare https:// or http:// URL (skip if inside a raw attribute like attr="https://...")
    const prevChar = pos > 0 ? text[pos - 1] : "";
    const bareMatch =
      prevChar !== '"' && prevChar !== "'" && prevChar !== "="
        ? /^https?:\/\/[^\s<>)"]+/.exec(slice)
        : null;
    if (bareMatch) {
      const rawUrl = bareMatch[0];
      const cleaned = rawUrl.replace(/[.,;:!?]+$/, "");
      const trailing = rawUrl.slice(cleaned.length);
      const href = safeHref(cleaned);
      if (href) {
        out.push(
          <Fragment key={key++}>
            <a href={href} target="_blank" rel="noreferrer">
              {cleaned}
            </a>
            {trailing}
          </Fragment>,
        );
        pos += rawUrl.length;
        continue;
      }
    }

    // Fallback: consume 1 character safely as plain text.
    out.push(text[pos]);
    pos += 1;
  }

  return out;
}

function splitTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((cell) => cell.trim());
}

function renderHeading(level: number, content: ReactNode[], key: number) {
  const clamped = Math.min(6, Math.max(3, level));
  if (clamped === 3) return <h3 key={key}>{content}</h3>;
  if (clamped === 4) return <h4 key={key}>{content}</h4>;
  if (clamped === 5) return <h5 key={key}>{content}</h5>;
  return <h6 key={key}>{content}</h6>;
}

function CopyCodeButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  function copy() {
    navigator.clipboard?.writeText(text).catch(() => {});
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  }
  return (
    <button
      type="button"
      className="md-copy-btn"
      onClick={copy}
      aria-label={copied ? "Copied code" : "Copy code"}
      title="Copy code"
    >
      {copied ? <Check size={13} /> : <Copy size={13} />}
      <span>{copied ? "Copied" : "Copy"}</span>
    </button>
  );
}

function HighlightedCode({ text, lang }: { text: string; lang: string }) {
  const detected = detectLang(lang);
  if (!detected) return <code>{text}</code>;
  const lines = text.split("\n");
  return (
    <code>
      {lines.map((line, lIdx) => (
        <Fragment key={lIdx}>
          {lIdx > 0 && "\n"}
          {tokenizeLine(line, detected).map((tok, tIdx) =>
            tok.kind === "plain" ? (
              <Fragment key={tIdx}>{tok.text}</Fragment>
            ) : (
              <span key={tIdx} className={"tok-" + tok.kind}>
                {tok.text}
              </span>
            ),
          )}
        </Fragment>
      ))}
    </code>
  );
}

function parseBlocks(lines: string[], depth = 0): ReactNode[] {
  const blocks: ReactNode[] = [];
  let i = 0;
  let key = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();
    if (!trimmed) {
      i++;
      continue;
    }

    // 1. Fenced code block (including GitHub ```suggestion blocks)
    const fence = FENCE_RE.exec(trimmed);
    if (fence) {
      const marker = fence[1][0].repeat(fence[1].length);
      const lang = fence[2].toLowerCase();
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].trim().startsWith(marker)) {
        body.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      const rawCode = body.join("\n");
      if (lang === "suggestion") {
        blocks.push(
          <div className="md-suggestion" key={key++}>
            <div className="md-suggestion-head">
              <span>Suggested change</span>
              <CopyCodeButton text={rawCode} />
            </div>
            <pre>
              <code>{rawCode}</code>
            </pre>
          </div>,
        );
      } else {
        blocks.push(
          <div className="md-code" key={key++}>
            <div className="md-code-head">
              <span className="md-code-lang">{lang || "text"}</span>
              <CopyCodeButton text={rawCode} />
            </div>
            <pre>
              <HighlightedCode text={rawCode} lang={lang} />
            </pre>
          </div>,
        );
      }
      continue;
    }

    // 2. Collapsible <details>...</details> (supports nesting!)
    const detailsOpen = DETAILS_OPEN_RE.exec(trimmed);
    if (detailsOpen && depth < 6) {
      const defaultOpen = /\bopen\b/i.test(detailsOpen[1] ?? "");
      const inner: string[] = [];
      let nesting = 1;
      let inCodeFence: string | null = null;
      i++;
      while (i < lines.length && nesting > 0) {
        const curTrim = lines[i].trim();
        if (!inCodeFence) {
          const fm = FENCE_RE.exec(curTrim);
          if (fm) {
            inCodeFence = fm[1][0].repeat(fm[1].length);
          } else if (DETAILS_OPEN_RE.test(curTrim)) {
            nesting++;
          } else if (DETAILS_CLOSE_RE.test(curTrim)) {
            nesting--;
            if (nesting === 0) {
              i++;
              break;
            }
          }
        } else if (curTrim.startsWith(inCodeFence)) {
          inCodeFence = null;
        }
        inner.push(lines[i]);
        i++;
      }

      let summaryText = "Details";
      const bodyLines: string[] = [];
      let foundSummary = false;
      for (const item of inner) {
        if (!foundSummary) {
          const sm = /^<summary(?:\s[^>]*)?>([\s\S]*?)<\/summary>$/i.exec(
            item.trim(),
          );
          if (sm) {
            summaryText = sm[1].trim() || "Details";
            foundSummary = true;
            continue;
          }
        }
        bodyLines.push(item);
      }

      blocks.push(
        <details
          className="md-details"
          key={key++}
          open={defaultOpen || undefined}
        >
          <summary>{renderInline(summaryText)}</summary>
          <div className="md-details-body">
            {parseBlocks(bodyLines, depth + 1)}
          </div>
        </details>,
      );
      continue;
    }

    // Stray closing </details> if unmatched
    if (DETAILS_CLOSE_RE.test(trimmed)) {
      i++;
      continue;
    }

    // 3. HTML <ol> / <ul> lists
    const htmlListOpen = HTML_LIST_OPEN_RE.exec(trimmed);
    if (htmlListOpen) {
      const tag = htmlListOpen[1].toLowerCase();
      const closeRe = new RegExp(`^</${tag}>$`, "i");
      const rawInner: string[] = [];
      i++;
      while (i < lines.length && !closeRe.test(lines[i].trim())) {
        rawInner.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      const joined = rawInner.join("\n");
      const items: string[] = [];
      const liRe = /<li(?:\s[^>]*)?>([\s\S]*?)<\/li>/gi;
      let liMatch: RegExpExecArray | null;
      while ((liMatch = liRe.exec(joined)) !== null) {
        items.push(liMatch[1].trim());
      }
      if (items.length > 0) {
        const listItems = items.map((item, idx) => (
          <li key={idx}>{renderInline(item.replace(/\s*\n\s*/g, " "))}</li>
        ));
        blocks.push(
          tag === "ol" ? (
            <ol className="md-list" key={key++}>
              {listItems}
            </ol>
          ) : (
            <ul className="md-list" key={key++}>
              {listItems}
            </ul>
          ),
        );
      }
      continue;
    }

    // 4. Horizontal rule
    if (HR_RE.test(trimmed)) {
      blocks.push(<hr key={key++} />);
      i++;
      continue;
    }

    // 5. Markdown headings (#..######) or single-line HTML headings (<h1>..<h6>)
    const heading = HEADING_RE.exec(line);
    if (heading) {
      blocks.push(
        renderHeading(heading[1].length + 2, renderInline(heading[2].trim()), key++),
      );
      i++;
      continue;
    }
    const htmlHeading = HTML_HEADING_RE.exec(trimmed);
    if (htmlHeading) {
      blocks.push(
        renderHeading(
          Number(htmlHeading[1]) + 2,
          renderInline(htmlHeading[2].trim()),
          key++,
        ),
      );
      i++;
      continue;
    }

    // 6. Blockquote
    if (trimmed.startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trimStart().startsWith(">")) {
        quoteLines.push(lines[i].trimStart().replace(/^>\s?/, ""));
        i++;
      }
      blocks.push(
        <blockquote key={key++}>{parseBlocks(quoteLines, depth + 1)}</blockquote>,
      );
      continue;
    }

    // 7. Markdown table
    if (
      line.includes("|") &&
      i + 1 < lines.length &&
      TABLE_SEP.test(lines[i + 1].trim())
    ) {
      const headers = splitTableRow(line);
      i += 2;
      const bodyRows: string[][] = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        bodyRows.push(splitTableRow(lines[i]));
        i++;
      }
      blocks.push(
        <div className="md-table-wrap" key={key++}>
          <table>
            <thead>
              <tr>
                {headers.map((cell, idx) => (
                  <th key={idx}>{renderInline(cell)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {bodyRows.map((row, rIdx) => (
                <tr key={rIdx}>
                  {headers.map((_, cIdx) => (
                    <td key={cIdx}>{renderInline(row[cIdx] ?? "")}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }

    // 8. Unordered list (with optional GitHub task checkboxes)
    if (UL_RE.test(line.trimStart())) {
      const items: { text: string; checked?: boolean }[] = [];
      while (i < lines.length) {
        const m = UL_RE.exec(lines[i].trimStart());
        if (!m) break;
        const task = TASK_RE.exec(m[1].trimStart());
        if (task) {
          items.push({
            text: task[2].trim(),
            checked: task[1].toLowerCase() === "x",
          });
        } else {
          items.push({ text: m[1] });
        }
        i++;
      }
      blocks.push(
        <ul className="md-list" key={key++}>
          {items.map((item, idx) => (
            <li
              key={idx}
              className={item.checked !== undefined ? "md-task" : undefined}
            >
              {item.checked !== undefined &&
                (item.checked ? (
                  <CheckSquare
                    size={15}
                    className="task-done"
                    aria-label="Completed task"
                  />
                ) : (
                  <Square
                    size={15}
                    className="task-open"
                    aria-label="Incomplete task"
                  />
                ))}
              <span>{renderInline(item.text)}</span>
            </li>
          ))}
        </ul>,
      );
      continue;
    }

    // 9. Ordered list
    if (OL_RE.test(line.trimStart())) {
      const items: string[] = [];
      while (i < lines.length) {
        const m = OL_RE.exec(lines[i].trimStart());
        if (!m) break;
        items.push(m[1]);
        i++;
      }
      blocks.push(
        <ol className="md-list" key={key++}>
          {items.map((item, idx) => (
            <li key={idx}>{renderInline(item)}</li>
          ))}
        </ol>,
      );
      continue;
    }

    // 10. Paragraph (join consecutive plain lines until next block syntax)
    const para: string[] = [line];
    i++;
    while (i < lines.length) {
      const next = lines[i];
      const nextTrim = next.trim();
      if (
        !nextTrim ||
        FENCE_RE.test(nextTrim) ||
        DETAILS_OPEN_RE.test(nextTrim) ||
        DETAILS_CLOSE_RE.test(nextTrim) ||
        HTML_LIST_OPEN_RE.test(nextTrim) ||
        HTML_HEADING_RE.test(nextTrim) ||
        HEADING_RE.test(next) ||
        nextTrim.startsWith(">") ||
        UL_RE.test(next.trimStart()) ||
        OL_RE.test(next.trimStart()) ||
        HR_RE.test(nextTrim) ||
        (next.includes("|") &&
          i + 1 < lines.length &&
          TABLE_SEP.test(lines[i + 1].trim()))
      ) {
        break;
      }
      para.push(next);
      i++;
    }
    const renderedLines = para
      .map((pLine) => renderInline(pLine))
      .filter((nodes) =>
        nodes.some((n) =>
          typeof n === "string" ? n.trim().length > 0 : n !== null && n !== false,
        ),
      );
    if (renderedLines.length > 0) {
      blocks.push(
        <p key={key++}>
          {renderedLines.map((nodes, idx) => (
            <Fragment key={idx}>
              {idx > 0 && <br />}
              {nodes}
            </Fragment>
          ))}
        </p>,
      );
    }
  }

  return blocks;
}

/** Safe, zero-HTML-injection GitHub-Flavored Markdown renderer built with React elements. */
export function Markdown({ text }: { text: string }) {
  const prepared = preprocessMarkdown(text).trim();
  if (!prepared) return null;
  const blocks = parseBlocks(prepared.split("\n"));
  if (!blocks.length) return null;
  return <div className="md-body">{blocks}</div>;
}
