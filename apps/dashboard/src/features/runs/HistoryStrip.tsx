import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { GitBranch, GitCommitHorizontal } from "lucide-react";
import { jobStatus, statusName, type ActionsJob } from "../../api/ci";
import { Dot, When } from "./JobActivity";
import { trigger } from "./graph";
import { duration } from "./timing";

export type Mark = {
  id: number;
  workflow: string;
  status: string;
  sha: string;
  created: number;
  completed: number | null;
  branch?: string;
  event?: string;
  jobs?: ActionsJob[];
};

/** Recent runs as small bars, oldest first. Pointing at one describes it. */
export function HistoryStrip({
  runs,
  now,
  action,
  choose,
  current,
  title,
}: {
  runs: Mark[];
  now: number;
  /** What a click does, such as "Show this run". */
  action: string;
  choose: (id: number) => void;
  current?: number;
  title?: string;
}) {
  const [over, setOver] = useState<{ id: number; at: HTMLElement } | null>(
    null,
  );
  const tip = useId();
  // Leaves time to move across the gap and onto the card.
  const leaving = useRef(0);
  const stay = () => clearTimeout(leaving.current);
  useEffect(() => stay, []);
  const run = runs.find((r) => r.id === over?.id);
  useEffect(() => {
    if (!over) return;
    const hide = () => setOver(null);
    const key = (e: KeyboardEvent) => e.key === "Escape" && hide();
    window.addEventListener("scroll", hide, true);
    window.addEventListener("resize", hide);
    window.addEventListener("keydown", key);
    return () => {
      window.removeEventListener("scroll", hide, true);
      window.removeEventListener("resize", hide);
      window.removeEventListener("keydown", key);
    };
  }, [over]);
  return (
    <div
      className="history-strip"
      role="group"
      aria-label={title ?? "Recent runs"}
      // The card is a child in React, so these also cover pointing at it.
      onPointerEnter={stay}
      onPointerLeave={() => {
        stay();
        leaving.current = window.setTimeout(() => setOver(null), 180);
      }}
    >
      {title === undefined && <small>Recent runs</small>}
      {[...runs].reverse().map((r) => (
        <button
          key={r.id}
          data-state={r.status}
          aria-pressed={current === undefined ? undefined : r.id === current}
          aria-label={
            action +
            ": " +
            [r.workflow, statusName(r.status), r.branch ?? r.sha.slice(0, 8)]
              .concat(new Date(r.created * 1000).toLocaleString())
              .join(", ")
          }
          aria-describedby={over?.id === r.id ? tip : undefined}
          onPointerEnter={(e) => setOver({ id: r.id, at: e.currentTarget })}
          onFocus={(e) => {
            // A click also focuses. Then the pointer decides.
            if (!e.currentTarget.matches(":focus-visible")) return;
            stay();
            setOver({ id: r.id, at: e.currentTarget });
          }}
          onBlur={() => setOver(null)}
          onClick={() => choose(r.id)}
        />
      ))}
      {run &&
        over &&
        createPortal(
          <Tip
            id={tip}
            run={run}
            at={over.at}
            now={now}
            action={action}
            choose={() => choose(run.id)}
          />,
          document.body,
        )}
    </div>
  );
}

function Tip({
  id,
  run,
  at,
  now,
  action,
  choose,
}: {
  id: string;
  run: Mark;
  at: HTMLElement;
  now: number;
  action: string;
  choose: () => void;
}) {
  const card = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = card.current;
    if (!el) return;
    const box = at.getBoundingClientRect();
    const middle = box.left + box.width / 2;
    const width = document.documentElement.clientWidth;
    const left = Math.min(
      Math.max(10, middle - el.offsetWidth / 2),
      width - el.offsetWidth - 10,
    );
    const above = box.top - el.offsetHeight - 11;
    el.style.left = left + "px";
    el.style.top = (above < 8 ? box.bottom + 11 : above) + "px";
    el.dataset.side = above < 8 ? "below" : "above";
    el.style.setProperty("--point", middle - left + "px");
  });
  const failed = run.jobs?.filter((j) => jobStatus(j) === "failed") ?? [];
  const waiting = ["queued", "blocked"].includes(run.status);
  const spent = duration((run.completed ?? now) - run.created);
  return (
    <div className="run-tip" role="tooltip" id={id} ref={card}>
      <div className="tip-top" data-state={run.status}>
        <Dot status={run.status} />
        <strong>{statusName(run.status)}</strong>
        <span>{waiting ? "Waiting" : spent}</span>
      </div>
      <b>{run.workflow}</b>
      {run.branch && (
        <p>
          <GitBranch size={14} />
          <span>{run.branch}</span>
        </p>
      )}
      <p>
        <GitCommitHorizontal size={14} />
        <code>{run.sha.slice(0, 8)}</code>
        {run.event && <span>{trigger(run.event)}</span>}
      </p>
      {failed.length > 0 && (
        <p className="tip-failed">
          Failed at {failed[0].name}
          {failed.length > 1 && " and " + (failed.length - 1) + " more"}
        </p>
      )}
      <footer>
        <When at={run.created} />
        {/* Keyboards use the bar itself. Keep its focus, or the card would close. */}
        <span onMouseDown={(e) => e.preventDefault()} onClick={choose}>
          {action}
        </span>
      </footer>
    </div>
  );
}
