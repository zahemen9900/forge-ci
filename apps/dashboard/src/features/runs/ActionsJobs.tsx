import { useState } from "react";
import { Link } from "react-router-dom";
import {
  Search,
  GitBranch,
  ChevronRight,
  ExternalLink,
  ListFilter,
} from "lucide-react";
import { Select } from "../../components/Select";
import { Terrain } from "../../components/Terrain";
import { duration, elapsed, useNow } from "./timing";
import { Dot, Performance, Spotlight, JobDialog } from "./JobActivity";
import { Badge } from "../../components/ProjectPage";
import {
  failures,
  jobStatus,
  stamp,
  statusName,
  type ActionsJob,
  type ActionsView,
  type Scope,
} from "../../api/ci";

export function ActionsJobs({
  scope,
  data,
  overview = false,
  open,
}: {
  data: ActionsView;
  scope?: Scope;
  overview?: boolean;
  /** Open the job's run instead of a dialog with the job. */
  open?: (job: ActionsJob) => void;
}) {
  const { jobs } = data;
  const [filter, setFilter] = useState("");
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<number | null>(null);
  const now = useNow(jobs.some((j) => jobStatus(j) === "running"));
  const statuses = [...new Set(jobs.map(jobStatus))];
  const shown = jobs.filter(
    (j) =>
      (!filter || jobStatus(j) === filter) &&
      [j.name, j.workflow, j.branch, j.sha].some((v) =>
        v.toLowerCase().includes(search.trim().toLowerCase()),
      ),
  );
  const selected = jobs.find((j) => j.id === picked);
  const inspect = open ?? ((job: ActionsJob) => setPicked(job.id));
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
              {scope && (
                <Link
                  to={
                    "/new?project=" +
                    scope.project.id +
                    "&repo=" +
                    scope.project.id
                  }
                >
                  Or let your coding agent do it <ChevronRight size={16} />
                </Link>
              )}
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
              {overview ? "Recent jobs" : "All jobs"}{" "}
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
            <Select
              label="Job status"
              className="status-select"
              value={filter}
              onSelect={setFilter}
              options={[
                {
                  value: "",
                  label: "All statuses",
                  mark: <ListFilter size={16} />,
                },
                ...[...new Set([...statuses, ...(filter ? [filter] : [])])].map(
                  (s) => ({
                    value: s,
                    label: statusName(s),
                    mark: <Dot status={s} />,
                  }),
                ),
              ]}
            />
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
            <div className="job-board">
              <div className="job-list">
                {shown.map((job) => {
                  const state = jobStatus(job),
                    time = elapsed(job, now);
                  return (
                    <div className="job-line" key={job.id}>
                      <button onClick={() => inspect(job)}>
                        <Dot status={state} />
                        <span
                          className="job-title"
                          title={
                            job.name + " · " + job.workflow + " · " + job.branch
                          }
                        >
                          <strong>{job.name}</strong>
                          <small>
                            {job.workflow} · {job.sha.slice(0, 8)}
                          </small>
                          {state === "blocked" && (
                            <small>
                              Not picked up: fork or unsupported runner labels.
                            </small>
                          )}
                        </span>
                        <span className="branch" title={job.branch}>
                          <GitBranch size={14} />
                          <span>{job.branch}</span>
                        </span>
                        <Badge status={state} />
                        <code>{time === null ? "—" : duration(time)}</code>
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
                      </button>
                      <a
                        href={job.url}
                        target="_blank"
                        rel="noreferrer"
                        title="Logs on GitHub"
                        aria-label={job.name + " logs on GitHub"}
                      >
                        <ExternalLink size={15} />
                      </a>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
          {selected && (
            <JobDialog
              scope={scope}
              key={selected.id}
              job={selected}
              jobs={jobs}
              now={now}
              close={() => setPicked(null)}
            />
          )}
        </>
      )}
    </div>
  );
}
