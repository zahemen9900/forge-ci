import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Check,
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

import { duration, elapsed } from "./timing";
export function Dot({ status }: { status: string }) {
  const Icon =
    (
      {
        succeeded: Check,
        failed: X,
        running: LoaderCircle,
        queued: Clock3,
        blocked: TriangleAlert,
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

export function Inspector({
  job,
  now,
  scope,
  linked = false,
}: {
  job: ActionsJob;
  now: number;
  scope?: Scope;
  linked?: boolean;
}) {
  const [message, setMessage] = useState("");
  const time = elapsed(job, now);
  const state = jobStatus(job);
  const events: [string, number | null][] = [["Created", job.created]];
  if (job.started != null) events.push(["Started", job.started]);
  if (job.completed != null) events.push(["Completed", job.completed]);
  else if (state === "queued") events.push(["Waiting for a runner", null]);
  else if (state === "running") events.push(["Executing job", null]);
  async function copy() {
    try {
      await navigator.clipboard.writeText(job.sha);
      setMessage("Copied");
    } catch {
      setMessage("Copy unavailable");
    }
  }
  return (
    <div className="inspector">
      <div className="spread">
        <span className="eyebrow">{job.workflow}</span>
        <Badge status={state} />
      </div>
      <h2>{job.name}</h2>
      <div className="identity">
        <GitBranch size={15} />
        {job.branch}
        <GitCommitHorizontal size={17} />
        <code title={job.sha}>{job.sha.slice(0, 8)}</code>
        <button
          onClick={copy}
          title="Copy commit SHA"
          aria-label="Copy commit SHA"
        >
          <Copy size={14} />
        </button>
        <span role="status">{message}</span>
      </div>
      <dl>
        <div>
          <dt>Duration</dt>
          <dd>{time === null ? "—" : duration(time)}</dd>
        </div>
        <div>
          <dt>Queue time</dt>
          <dd>
            {job.started == null ? "—" : duration(job.started - job.created)}
          </dd>
        </div>
      </dl>
      {scope && state !== "queued" && state !== "blocked" && (
        <ActionOutput job={job} scope={scope} />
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
      {state === "blocked" && (
        <p>
          Not picked up: it comes from a fork or asks for a label this VPS does
          not have.
        </p>
      )}
      {linked && scope && (
        <Link
          className="log-link"
          to={"/runs?project=" + scope.project.id + "&job=" + job.id}
        >
          View in runs <ChevronRight size={16} />
        </Link>
      )}
      <a className="log-link" href={job.url} target="_blank" rel="noreferrer">
        View logs on GitHub <ExternalLink size={16} />
      </a>
    </div>
  );
}
export function JobDialog({
  scope,
  job,
  now,
  close,
}: {
  job: ActionsJob;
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
      aria-label="Job details"
      onCancel={close}
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div className="spread dialog-title">
        <h3>Job details</h3>
        <button aria-label="Close" onClick={close}>
          <X size={17} />
        </button>
      </div>
      <Inspector scope={scope} job={job} now={now} linked />
    </dialog>
  );
}
