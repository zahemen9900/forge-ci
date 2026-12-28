import { useState, useEffect } from "react";
import { Search, GitBranch, ChevronRight, ExternalLink } from "lucide-react";
import { Terrain } from "../../components/Terrain";
import { duration, elapsed } from "./timing";
import {
  Dot,
  Performance,
  Spotlight,
  Inspector,
  JobDialog,
} from "./JobActivity";
import { Badge } from "../../components/ProjectPage";
import {
  jobStatus,
  stamp,
  type ActionsJob,
  type ActionsView,
  type Scope,
} from "../../api/ci";

const failures: Record<string, string> = {
  public_repository:
    "This repository is public, so its jobs stay on GitHub. A stranger's pull request could otherwise run code on your VPS.",
  access_denied:
    "GitHub refused access. Check that your Forge CI app is still installed on this repository.",
  rate_limited: "GitHub is limiting requests. Forge CI will retry shortly.",
  provider_error: "GitHub could not be reached. Forge CI will keep retrying.",
};
export function ActionsJobs({
  scope,
  data,
  overview = false,
  split = false,
}: {
  data: ActionsView;
  scope?: Scope;
  overview?: boolean;
  split?: boolean;
}) {
  const { jobs } = data;
  const [filter, setFilter] = useState("");
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now() / 1000);
  const running = jobs.some((j) => jobStatus(j) === "running");
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, [running]);
  const statuses = [...new Set(jobs.map(jobStatus))];
  const shown = jobs.filter(
    (j) =>
      (!filter || jobStatus(j) === filter) &&
      [j.name, j.workflow, j.branch, j.sha].some((v) =>
        v.toLowerCase().includes(search.trim().toLowerCase()),
      ),
  );
  const selected = split
    ? (shown.find((j) => j.id === picked) ?? shown[0])
    : jobs.find((j) => j.id === picked);
  function inspect(job: ActionsJob) {
    setPicked(job.id);
  }
  return (
    <div className="activity" role="region" aria-label="GitHub Actions jobs">
      {data.failure && (
        <p role="alert">{failures[data.failure] ?? failures.provider_error}</p>
      )}
      {!jobs.length ? (
        !data.failure && (
          <>
            {overview && (
              <div className="summit">
                <Terrain />
                <div className="focus-job">
                  <span className="eyebrow">GitHub Actions</span>
                  <strong>Waiting for the first job</strong>Activity and timing
                  will appear here when a workflow runs.
                </div>
              </div>
            )}
            <section className="snippet">
              <h2>GitHub Actions</h2>
              <p>
                No jobs yet. To run a job on your VPS, change this line in its
                workflow file:
              </p>
              <code>runs-on: [{data.runs_on.join(", ")}]</code>
            </section>
          </>
        )
      ) : (
        <>
          {overview && (
            <>
              <Spotlight jobs={jobs} now={now} inspect={inspect} />
              <div className="summary-counts">
                {["queued", "succeeded", "failed"].map((s) => (
                  <button
                    key={s}
                    aria-pressed={filter === s}
                    onClick={() => {
                      setSearch("");
                      setFilter(filter === s ? "" : s);
                    }}
                  >
                    <Dot status={s} />
                    <span>{s === "succeeded" ? "Passed" : s}</span>
                    <strong>
                      {jobs.filter((j) => jobStatus(j) === s).length}
                    </strong>
                    <ChevronRight size={16} />
                  </button>
                ))}
              </div>
              <Performance jobs={jobs} now={now} inspect={inspect} />
            </>
          )}
          <div className="job-tools">
            <h2>
              {overview ? "Recent jobs" : "GitHub Actions"}{" "}
              <small>{shown.length}</small>
            </h2>
            <label>
              <Search size={16} />
              <input
                type="search"
                aria-label="Search jobs"
                placeholder="Search jobs"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </label>
            <select
              aria-label="Job status"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            >
              <option value="">All statuses</option>
              {[...new Set([...statuses, ...(filter ? [filter] : [])])].map(
                (s) => (
                  <option key={s} value={s}>
                    {s.replaceAll("_", " ")}
                  </option>
                ),
              )}
            </select>
          </div>
          {!shown.length ? (
            <div className="empty">
              <h3>No matching jobs</h3>
              <button
                onClick={() => {
                  setSearch("");
                  setFilter("");
                }}
              >
                Clear filters
              </button>
            </div>
          ) : (
            <div className={split ? "job-board split" : "job-board"}>
              <div className="job-list">
                {shown.map((job) => {
                  const state = jobStatus(job),
                    time = elapsed(job, now);
                  return (
                    <div className="job-line" key={job.id}>
                      <button
                        aria-pressed={
                          split ? job.id === selected?.id : undefined
                        }
                        onClick={() => inspect(job)}
                      >
                        <Dot status={state} />
                        <span
                          className="job-title"
                          title={
                            job.name + " · " + job.workflow + " · " + job.branch
                          }
                        >
                          <strong>{job.name}</strong>
                          <small>
                            {job.workflow} ·{" "}
                            {split ? job.branch : job.sha.slice(0, 8)}
                          </small>
                          {!split && state === "blocked" && (
                            <small>
                              Not picked up: fork or unsupported runner labels.
                            </small>
                          )}
                        </span>
                        {!split && (
                          <span className="branch" title={job.branch}>
                            <GitBranch size={14} />
                            <span>{job.branch}</span>
                          </span>
                        )}
                        <Badge status={state} />
                        <code>{time === null ? "—" : duration(time)}</code>
                        {!split && (
                          <small title={stamp(job.created)}>
                            {new Date(job.created * 1000).toLocaleString(
                              undefined,
                              {
                                month: "short",
                                day: "numeric",
                                hour: "2-digit",
                                minute: "2-digit",
                              },
                            )}
                          </small>
                        )}
                      </button>
                      {!split && (
                        <a
                          href={job.url}
                          target="_blank"
                          rel="noreferrer"
                          title="Logs on GitHub"
                          aria-label={job.name + " logs on GitHub"}
                        >
                          <ExternalLink size={15} />
                        </a>
                      )}
                    </div>
                  );
                })}
              </div>
              {split && selected && (
                <Inspector
                  scope={scope}
                  key={selected.id}
                  job={selected}
                  now={now}
                />
              )}
            </div>
          )}
          {!split && selected && (
            <JobDialog
              scope={scope}
              key={selected.id}
              job={selected}
              now={now}
              close={() => setPicked(null)}
            />
          )}
        </>
      )}
    </div>
  );
}
