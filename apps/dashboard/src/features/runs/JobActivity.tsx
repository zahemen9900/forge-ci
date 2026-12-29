import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Check,
  CircleDashed,
  Clock3,
  GitBranch,
  Copy,
  ExternalLink,
  ChevronRight,
  LoaderCircle,
  Minus,
  TriangleAlert,
  X,
  Timer,
  GitCommitHorizontal,
} from "lucide-react";
import { jobStatus, stamp, type ActionsJob, type Scope } from "../../api/ci";
import { ActionOutput } from "./ActionOutput";
import { Badge } from "../../components/ProjectPage";
import { Terrain } from "../../components/Terrain";

import { duration, elapsed, eta } from "./timing";
import { jobEstimate } from "./graph";

const hasOutput = (state: string) =>
  !["queued", "blocked", "skipped"].includes(state);
export function Dot({ status }: { status: string }) {
  const Icon =
    (
      {
        succeeded: Check,
        failed: X,
        running: LoaderCircle,
        queued: Clock3,
        blocked: TriangleAlert,
        waiting: CircleDashed,
      } as Record<string, typeof Check>
    )[status] ?? Minus;
  return (
    <i aria-hidden="true" className="dot" data-state={status}>
      <Icon size={14} strokeWidth={2.7} />
    </i>
  );
}

type Props = {
  jobs: ActionsJob[];
  now: number;
  inspect: (job: ActionsJob) => void;
};
export function Spotlight({ jobs, now, inspect }: Props) {
  const running = jobs.find((j) => jobStatus(j) === "running");
  const job = running ?? jobs[0];
  const time = elapsed(job, now);
  return (
    <button className="summit" onClick={() => inspect(job)}>
      <Terrain />
      <span className="focus-job">
        <span className="eyebrow">
          {running
            ? "Running now"
            : "Latest job · " + jobStatus(job).replaceAll("_", " ")}
        </span>
        <strong title={job.name}>{job.name}</strong>
        <span className="job-ref">
          <span title={job.workflow}>{job.workflow}</span>{" "}
          <GitBranch size={15} />
          <span title={job.branch}>{job.branch}</span>{" "}
          <code>{job.sha.slice(0, 8)}</code>
        </span>
      </span>
      <span className="elapsed">
        {time !== null && (
          <>
            <Timer size={16} />
            {duration(time)}
          </>
        )}
        <ChevronRight size={16} />
      </span>
    </button>
  );
}
export function Performance({ jobs, now, inspect }: Props) {
  const samples = jobs
    .flatMap((job) => {
      const seconds = elapsed(job, now);
      return seconds === null ? [] : [{ job, seconds }];
    })
    .sort((a, b) => (b.job.started ?? 0) - (a.job.started ?? 0))
    .slice(0, 10)
    .reverse();
  if (!samples.length) return null;
  const peak = Math.max(...samples.map((s) => s.seconds));
  const unit = peak > 120 ? 60 : 10;
  const max = Math.max(unit, Math.ceil(peak / unit) * unit);
  return (
    <section className="performance" aria-label="Performance chart">
      <div className="chart-title">
        <h2>Job duration</h2>
        <small>
          Last {samples.length} timed {samples.length === 1 ? "job" : "jobs"} ·
          Oldest first
        </small>
      </div>
      <div className="plot">
        <div className="axis">
          <code>{duration(max)}</code>
          <code>{duration(max / 2)}</code>
          <code>0s</code>
        </div>
        {samples.map(({ job, seconds }) => {
          const text =
            job.name + " · " + jobStatus(job) + " · " + duration(seconds);
          return (
            <button
              key={job.id}
              data-state={jobStatus(job)}
              title={text}
              aria-label={"Inspect " + text}
              onClick={() => inspect(job)}
            >
              <span
                className="column"
                style={{ height: Math.max(2, (100 * seconds) / max) + "%" }}
              >
                <code>{duration(seconds)}</code>
              </span>
              <span className="plot-label">{job.name}</span>
            </button>
          );
        })}
      </div>
    </section>
  );
}

/** Local time, with UTC on hover. */
export function When({ at }: { at: number }) {
  const date = new Date(at * 1000);
  return (
    <time dateTime={date.toISOString()} title={date.toUTCString()}>
      {date.toLocaleString(undefined, {
        year: "numeric",
        month: "short",
        day: "numeric",
        hour: "numeric",
        minute: "2-digit",
        timeZoneName: "short",
      })}
    </time>
  );
}
export function Commit({ sha }: { sha: string }) {
  const [message, setMessage] = useState("");
  async function copy() {
    try {
      await navigator.clipboard.writeText(sha);
      setMessage("Copied");
    } catch {
      setMessage("Copy unavailable");
    }
  }
  return (
    <span className="commit">
      <code title={sha}>{sha.slice(0, 8)}</code>
      <button
        onClick={copy}
        title="Copy commit SHA"
        aria-label="Copy commit SHA"
      >
        <Copy size={13} />
      </button>
      <span role="status">{message}</span>
    </span>
  );
}

/** One job. Its links, times and date stay at the top while the rest scrolls. */
export function JobPanel({
  job,
  jobs,
  now,
  scope,
  link,
  close,
}: {
  job: ActionsJob;
  /** Recent jobs, used to estimate the time left. */
  jobs: ActionsJob[];
  now: number;
  scope?: Scope;
  link?: { to: string; text: string };
  close?: () => void;
}) {
  const time = elapsed(job, now);
  const state = jobStatus(job);
  const open = state === "queued" || state === "running";
  const events: [string, number | null][] = [["Created", job.created]];
  // GitHub gives a waiting job a start time too.
  if (job.started != null && state !== "queued" && state !== "blocked")
    events.push(["Started", job.started]);
  if (job.completed != null) events.push(["Completed", job.completed]);
  else if (state === "queued") events.push(["Waiting for a runner", null]);
  else if (state === "running") events.push(["Executing job", null]);
  return (
    <>
      <header className="job-top">
        <div className="job-bar">
          <Dot status={state} />
          <h2>{job.name}</h2>
          <div className="job-links">
            {link && (
              <Link to={link.to}>
                {link.text} <ChevronRight size={14} />
              </Link>
            )}
            <a href={job.url} target="_blank" rel="noreferrer">
              View logs on GitHub <ExternalLink size={14} />
            </a>
          </div>
          {close && (
            <button className="job-close" aria-label="Close" onClick={close}>
              <X size={16} />
            </button>
          )}
        </div>
        <dl className="facts">
          {open ? (
            <div>
              <dt>ETA</dt>
              <dd>
                {eta(jobEstimate(job, jobs), state === "running" ? time : null)}
              </dd>
            </div>
          ) : (
            <div>
              <dt>Total time</dt>
              <dd>{time === null ? "—" : duration(time)}</dd>
            </div>
          )}
          {state === "running" && (
            <div>
              <dt>Running for</dt>
              <dd>{duration(time ?? 0)}</dd>
            </div>
          )}
          {job.started != null && hasOutput(state) && (
            <div>
              <dt>Queue time</dt>
              <dd>{duration(job.started - job.created)}</dd>
            </div>
          )}
          {job.worker && (
            <div>
              <dt>Server</dt>
              <dd>{job.worker}</dd>
            </div>
          )}
          <div>
            <dt>
              {state === "queued" || state === "blocked" ? "Queued" : "Ran"}
            </dt>
            <dd>
              <When
                at={
                  state === "queued" || state === "blocked"
                    ? job.created
                    : (job.started ?? job.created)
                }
              />
            </dd>
          </div>
        </dl>
      </header>
      <div className="inspector">
        <div className="identity">
          <Badge status={state} />
          <span className="with-icon">
            <GitBranch size={15} />
            {job.branch}
          </span>
          <span className="with-icon">
            <GitCommitHorizontal size={17} />
            <Commit sha={job.sha} />
          </span>
          <span>{job.workflow}</span>
        </div>
        {scope && hasOutput(state) && <ActionOutput job={job} scope={scope} />}
        {state === "skipped" && (
          <p className="log-note">This job was skipped, so it has no logs.</p>
        )}
        {state === "blocked" && (
          <p>
            Not picked up: it comes from a fork or asks for a label this VPS
            does not have.
          </p>
        )}
        <details open={state === "queued" || state === "blocked"}>
          <summary>Job activity</summary>
          <ol>
            {events.map(([name, date], i) => (
              <li key={name}>
                <Dot status={i === events.length - 1 ? state : "succeeded"} />
                {name}
                {date !== null && <small>{stamp(date)}</small>}
              </li>
            ))}
          </ol>
        </details>
      </div>
    </>
  );
}
export function JobDialog({
  scope,
  job,
  jobs,
  now,
  close,
}: {
  job: ActionsJob;
  jobs: ActionsJob[];
  now: number;
  close: () => void;
  scope?: Scope;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current;
    const previous = document.activeElement;
    el?.showModal();
    return () => {
      el?.close();
      if (previous instanceof HTMLElement) previous.focus();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className="job-dialog"
      aria-label="Job details"
      onCancel={close}
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <JobPanel
        scope={scope}
        job={job}
        jobs={jobs}
        now={now}
        close={close}
        link={
          scope && {
            to: "/runs?project=" + scope.project.id + "&job=" + job.id,
            text: "View in runs",
          }
        }
      />
    </dialog>
  );
}
