import { Fragment, type ReactNode } from "react";
import { CheckSquare, Square } from "lucide-react";

const SAFE_LINK = /^https?:\/\/[^\s<>]+$/;
const INLINE_RE =
  /`([^`\n]+)`|\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)|\*\*([^*\n]+)\*\*|~~([^~\n]+)~~|\*([^*\n]+)\*|(https?:\/\/[^\s<>)"]+)/g;

function renderInline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let key = 0;
  INLINE_RE.lastIndex = 0;

  let match: RegExpExecArray | null;
  while ((match = INLINE_RE.exec(text)) !== null) {
    if (match.index > last) {
      out.push(text.slice(last, match.index));
    }
    const [full, code, linkLabel, linkHref, bold, strike, italic, bareUrl] =
      match;
    if (code !== undefined) {
      out.push(<code key={key++}>{code}</code>);
    } else if (linkLabel !== undefined && linkHref !== undefined) {
      if (SAFE_LINK.test(linkHref)) {
        out.push(
          <a key={key++} href={linkHref} target="_blank" rel="noreferrer">
            {linkLabel}
          </a>,
        );
      } else {
        out.push(full);
      }
    } else if (bold !== undefined) {
      out.push(<strong key={key++}>{bold}</strong>);
    } else if (strike !== undefined) {
      out.push(<del key={key++}>{strike}</del>);
    } else if (italic !== undefined) {
      out.push(<em key={key++}>{italic}</em>);
    } else if (bareUrl !== undefined) {
      // Strip trailing punctuation often adjacent to prose URLs.
      const cleaned = bareUrl.replace(/[.,;:!?]+$/, "");
      const trailing = bareUrl.slice(cleaned.length);
      if (SAFE_LINK.test(cleaned)) {
        out.push(
          <Fragment key={key++}>
            <a href={cleaned} target="_blank" rel="noreferrer">
              {cleaned}
            </a>
            {trailing}
          </Fragment>,
        );
      } else {
        out.push(full);
      }
    }
    last = match.index + full.length;
  }

  if (last < text.length) {
    out.push(text.slice(last));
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

const TABLE_SEP = /^\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?$/;
const HEADING_RE = /^(#{1,6})\s+(.+)$/;
const UL_RE = /^[-*+]\s+(.*)$/;
const OL_RE = /^\d+\.\s+(.*)$/;
const TASK_RE = /^\[( |x|X)\]\s+(.*)$/;
const HR_RE = /^(?:---+|\*\*\*+|___+)\s*$/;

/** Safe, zero-HTML-injection GitHub-Flavored Markdown renderer built with React elements. */
export function Markdown({ text }: { text: string }) {
  const normalized = text.replace(/\r\n/g, "\n").trim();
  if (!normalized) return null;

  const lines = normalized.split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let key = 0;

  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }

    // Fenced code block (including GitHub ```suggestion blocks)
    const fence = /^(`{3,}|~{3,})\s*([A-Za-z0-9_+.-]*)\s*$/.exec(line.trim());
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
      if (lang === "suggestion") {
        blocks.push(
          <div className="md-suggestion" key={key++}>
            <div className="md-suggestion-head">Suggested change</div>
            <pre>
              <code>{body.join("\n")}</code>
            </pre>
          </div>,
        );
      } else {
        blocks.push(
          <div className="md-code" key={key++}>
            {lang && <span className="md-code-lang">{lang}</span>}
            <pre>
              <code>{body.join("\n")}</code>
            </pre>
          </div>,
        );
      }
      continue;
    }

    // Horizontal rule
    if (HR_RE.test(line.trim())) {
      blocks.push(<hr key={key++} />);
      i++;
      continue;
    }

    // Headings (rendered h3..h6 so page hierarchy stays valid)
    const heading = HEADING_RE.exec(line);
    if (heading) {
      const level = Math.min(6, Math.max(3, heading[1].length + 2));
      const content = renderInline(heading[2].trim());
      if (level === 3) blocks.push(<h3 key={key++}>{content}</h3>);
      else if (level === 4) blocks.push(<h4 key={key++}>{content}</h4>);
      else if (level === 5) blocks.push(<h5 key={key++}>{content}</h5>);
      else blocks.push(<h6 key={key++}>{content}</h6>);
      i++;
      continue;
    }

    // Blockquote
    if (line.trimStart().startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trimStart().startsWith(">")) {
        quoteLines.push(lines[i].trimStart().replace(/^>\s?/, ""));
        i++;
      }
      blocks.push(
        <blockquote key={key++}>
          <Markdown text={quoteLines.join("\n")} />
        </blockquote>,
      );
      continue;
    }

    // Markdown table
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

    // Unordered list (with optional GitHub task checkboxes)
    if (UL_RE.test(line.trimStart())) {
      const items: { text: string; checked?: boolean }[] = [];
      while (i < lines.length) {
        const m = UL_RE.exec(lines[i].trimStart());
        if (!m) break;
        const task = TASK_RE.exec(m[1]);
        if (task) {
          items.push({ text: task[2], checked: task[1].toLowerCase() === "x" });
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
                  <CheckSquare size={15} className="task-done" aria-label="Completed task" />
                ) : (
                  <Square size={15} className="task-open" aria-label="Incomplete task" />
                ))}
              <span>{renderInline(item.text)}</span>
            </li>
          ))}
        </ul>,
      );
      continue;
    }

    // Ordered list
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

    // Paragraph (join consecutive plain lines until next block syntax)
    const para: string[] = [line];
    i++;
    while (i < lines.length) {
      const next = lines[i];
      const trimmed = next.trim();
      if (
        !trimmed ||
        /^(`{3,}|~{3,})/.test(trimmed) ||
        HEADING_RE.test(next) ||
        trimmed.startsWith(">") ||
        UL_RE.test(next.trimStart()) ||
        OL_RE.test(next.trimStart()) ||
        HR_RE.test(trimmed) ||
        (next.includes("|") &&
          i + 1 < lines.length &&
          TABLE_SEP.test(lines[i + 1].trim()))
      ) {
        break;
      }
      para.push(next);
      i++;
    }
    blocks.push(
      <p key={key++}>
        {para.map((pLine, idx) => (
          <Fragment key={idx}>
            {idx > 0 && <br />}
            {renderInline(pLine)}
          </Fragment>
        ))}
      </p>,
    );
  }

  return <div className="md-body">{blocks}</div>;
}
