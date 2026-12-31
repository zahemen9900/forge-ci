import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  Box,
  ChevronRight,
  CircleX,
  Cpu,
  GitBranch,
  GitPullRequest,
  ListOrdered,
  LoaderCircle,
  Search,
} from "lucide-react";
import {
  useActivity,
  type ActivityJob,
  type ActivityView,
} from "../../api/activity";
import { jobStatus, stamp, statusName } from "../../api/ci";
import { useSession } from "../../api/github";
import { EmptyState } from "../../components/EmptyState";
import { Badge } from "../../components/ProjectPage";
import { Select } from "../../components/Select";
import { Dot } from "../runs/JobActivity";
import { duration, elapsed, useNow } from "../runs/timing";
import { chosen, filters } from "./feed";
import "../../styles/ci.css";
import "../../styles/feed.css";

const PART = 50;

export function ActivityPage() {
  const session = useSession();
  const user = session.isSuccess ? session.data : undefined;
  return (
    <div className="ci feed-page">
      <h1>All activity</h1>
      {session.isPending ? (
        <p role="status">Checking session…</p>
      ) : session.isError ? (
        <p role="alert">Unable to verify access. Check your connection.</p>
      ) : user?.login && user.cache_id ? (
        <Feed key={user.cache_id} cacheId={user.cache_id} />
      ) : (
        <Empty />
      )}
    </div>
  );
}

function Empty() {
  return (
    <EmptyState
      title="No jobs yet"
      description="Jobs of every connected repository will appear here when a workflow runs."
    />
  );
}

function Feed({ cacheId }: { cacheId: string }) {
  const activity = useActivity(cacheId);
  if (activity.isPending) return <p role="status">Loading activity…</p>;
  return (
    <>
      {activity.isError && (
        <p role="alert">
          Unable to load activity. Forge CI will keep trying.
          {activity.data && " This is what it last showed."}
        </p>
      )}
      {activity.data && (
        <>
          <Summary view={activity.data} />
          {activity.data.jobs.length ? (
            <Jobs view={activity.data} />
          ) : (
            <Empty />
          )}
        </>
      )}
    </>
  );
}

function Summary({ view }: { view: ActivityView }) {
  const { summary, workers } = view;
  const online = workers.filter((w) => w.online);
  const offline = workers.length - online.length;
  const cards = [
    [
      "Running now",
      LoaderCircle,
      summary.running,
      "running",
      "on your servers",
    ],
    ["Queued", ListOrdered, summary.queued, "queued", "waiting for a server"],
    [
      "Failed recently",
      CircleX,
      summary.failed_24h,
      "failed",
      "in the last 24 hours",
    ],
    [
      "Servers busy",
      Cpu,
      online.filter((w) => w.busy).length,
      "servers",
      !workers.length
        ? "none connected"
        : "of " +
          online.length +
          " online" +
          (offline ? " · " + offline + " offline" : ""),
    ],
  ] as const;
  return (
    <dl className="feed-cards" aria-label="Summary">
      {cards.map(([name, Icon, count, kind, note]) => (
        <div key={name} data-kind={kind} data-some={count > 0}>
          <dt>
            <Icon size={16} />
            {name}
          </dt>
          <dd>
            <strong>{count}</strong> <small>{note}</small>
          </dd>
        </div>
      ))}
    </dl>
  );
}

function Jobs({ view }: { view: ActivityView }) {
  const { jobs, projects, workers } = view;
  const [params, setParams] = useSearchParams();
  const [words, setWords] = useState("");
  const [parts, setParts] = useState(1);
  const now = useNow(jobs.some((j) => jobStatus(j) === "running"));
  const status = params.get("status") ?? "";
  const repo = Number(params.get("repo")) || null;
  const server = params.get("server") ?? "";
  const shown = useMemo(
    () => chosen(jobs, { status, repo, server, words }),
    [jobs, status, repo, server, words],
  );
  const servers = [
    ...new Set([
      ...workers.map((w) => w.id),
      // A server that was removed keeps its history.
      ...jobs.flatMap((j) => j.worker ?? []),
      ...(server ? [server] : []),
    ]),
  ];
  function filter(changes: Record<string, string | number>) {
    setParts(1);
    setParams(
      (old) => {
        const next = new URLSearchParams(old);
        for (const [key, value] of Object.entries(changes))
          if (value) next.set(key, String(value));
          else next.delete(key);
        return next;
      },
      { replace: true },
    );
  }
  const visible = shown.slice(0, parts * PART);
  const more = Math.min(PART, shown.length - visible.length);
  return (
    <section className="feed" aria-label="Jobs of every repository">
      <div className="feed-tools">
        <div className="segments" role="group" aria-label="Job status">
          {filters.map(([value, name]) => (
            <button
              key={value}
              aria-pressed={value === status}
              onClick={() => filter({ status: value })}
            >
              {name}
            </button>
          ))}
        </div>
        <label>
          <Search size={16} />
          <input
            type="search"
            aria-label="Search activity"
            placeholder="Search activity"
            value={words}
            onChange={(e) => {
              setParts(1);
              setWords(e.target.value);
            }}
          />
        </label>
        <Select
          label="Repository"
          listLabel="Repositories"
          className="status-select"
          icon={<Box size={16} />}
          value={repo ?? 0}
          placeholder="Unavailable repository"
          onSelect={(id) => filter({ repo: id })}
          options={[
            { value: 0, label: "All repositories" },
            ...projects.map((p) => ({ value: p.id, label: p.name })),
          ]}
        />
        <Select
          label="Server"
          listLabel="Servers"
          className="status-select"
          icon={<Cpu size={16} />}
          value={server}
          onSelect={(id) => filter({ server: id })}
          options={[
            { value: "", label: "All servers" },
            ...servers.map((id) => ({ value: id, label: id })),
          ]}
        />
      </div>
      {!shown.length ? (
        <div className="empty">
          <h3>No matching jobs</h3>
          <button
            onClick={() => {
              setWords("");
              filter({ status: "", repo: "", server: "" });
            }}
          >
            Clear filters
          </button>
        </div>
      ) : (
        <ul className="feed-list" aria-label="Jobs">
          {visible.map((job) => (
            <Line key={job.id} job={job} now={now} />
          ))}
        </ul>
      )}
      {more > 0 && (
        <button className="feed-more" onClick={() => setParts(parts + 1)}>
          Show {more} more
        </button>
      )}
    </section>
  );
}

function Line({ job, now }: { job: ActivityJob; now: number }) {
  const state = jobStatus(job);
  const time = elapsed(job, now);
  const at = job.completed ?? job.created;
  return (
    <li>
      <Dot status={state} />
      <span className="job-title">
        {/* This link covers the whole line. */}
        <Link
          to={`/runs?project=${job.project_id}&actions=${job.run_id}&job=${job.id}`}
          aria-label={`${job.name}, ${job.workflow} in ${job.project_name}, ${statusName(state)}`}
        >
          <strong title={job.name}>{job.name}</strong>
        </Link>
        <small title={job.workflow}>{job.workflow}</small>
      </span>
      <span className="feed-where">
        <span title={job.project_name}>{job.project_name}</span>
        <small title={job.branch}>
          <GitBranch size={13} />
          <span>{job.branch}</span>
        </small>
      </span>
      <span className="feed-pull">
        {job.pull ? (
          <Link
            to={`/pulls?project=${job.project_id}&pull=${job.pull}`}
            aria-label={`Pull request ${job.pull} in ${job.project_name}`}
          >
            <GitPullRequest size={13} />#{job.pull}
          </Link>
        ) : null}
      </span>
      <small className="feed-server" title={job.worker ?? undefined}>
        {job.worker && (
          <>
            <Cpu size={13} />
            <span>{job.worker}</span>
          </>
        )}
      </small>
      <Badge status={state} />
      <span className="feed-time">
        <code>{time === null ? "—" : duration(time)}</code>
        <time dateTime={new Date(at * 1000).toISOString()} title={stamp(at)}>
          {new Date(at * 1000).toLocaleString(undefined, {
            month: "short",
            day: "numeric",
            hour: "2-digit",
            minute: "2-digit",
          })}
        </time>
      </span>
      <ChevronRight size={15} />
    </li>
  );
}
