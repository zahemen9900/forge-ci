import { useState } from "react";
import { Cpu, HardDrive, History, Plus } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { EmptyState } from "../../components/EmptyState";
import { Badge, ProjectPage } from "../../components/ProjectPage";
import {
  useAction,
  useRead,
  useRuns,
  stamp,
  bytes,
  day,
  jobStatus,
  statusName,
  terminal,
  type ActionsJob,
  type ActionsView,
  type Job,
  type Scope,
  type Storage,
  type Worker,
} from "../../api/ci";
import { runId } from "../runs/graph";
import { Dot, When } from "../runs/JobActivity";
import { duration, elapsed, useNow } from "../runs/timing";
import { AddWorker, RemoveWorker } from "./WorkerDialogs";

const modes = { pause: "paused", drain: "draining", resume: "active" };
const empty = (
  <EmptyState
    title="No workers registered"
    description="Registered workers will report their availability and capacity here."
  />
);
export function WorkersPage() {
  return <ProjectPage title="Workers" content={Workers} empty={empty} />;
}

function Usage({ cache, logs, artifacts, unmeasured, network }: Storage) {
  const waiting = <span className="waiting">Not measured yet</span>;
  // Only native pipelines keep these here.
  const native = [
    ["Logs", logs],
    ["Artifacts", artifacts],
  ] as const;
  return (
    <>
      <dl>
        <div>
          <dt>Cache</dt>
          <dd>{cache === null ? waiting : bytes(cache)}</dd>
          {cache !== null && !!unmeasured && (
            <dd className="note">
              {unmeasured === 1 ? "1 worker has" : unmeasured + " workers have"}{" "}
              not reported yet
            </dd>
          )}
        </div>
        {native.map(
          ([name, size]) =>
            size > 0 && (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{bytes(size)}</dd>
              </div>
            ),
        )}
        <div>
          <dt>Network, last 30 days</dt>
          {network ? (
            <>
              <dd>
                {bytes(network.sent)} sent · {bytes(network.received)} received
              </dd>
              <dd className="note">Measured since {day(network.since)}</dd>
            </>
          ) : (
            <dd>{waiting}</dd>
          )}
        </div>
      </dl>
      <p>
        The cache holds downloads and builds that make the next job faster.
        GitHub keeps the logs and artifacts of Actions jobs.
      </p>
    </>
  );
}

function Workers(scope: Scope) {
  const query = "?project_id=" + scope.project.id;
  const workers = useRead<Worker[]>(scope, "workers" + query);
  const storage = useRead<Storage>(scope, "storage" + query);
  const runs = useRuns(scope);
  const action = useAction(scope);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState("");
  const [params, setParams] = useSearchParams();
  const actions = useRead<ActionsView>(
    scope,
    "projects/" + scope.project.id + "/actions",
  );
  const ran = actions.data?.jobs ?? [];
  const now = useNow(ran.some((j) => jobStatus(j) === "running"));
  // The main server first, then the others in the order they were added.
  const servers = [...(workers.data ?? [])].sort(
    (a, b) => Number(a.remote ?? false) - Number(b.remote ?? false),
  );
  const preferred = servers.find((w) => w.preferred);
  const shown =
    servers.find((w) => w.id === params.get("server")) ?? servers[0];
  const total = storage.data?.cache;
  const admin = scope.project.role === "administrator";
  const jobs = runs.isError
    ? undefined
    : runs.data
        ?.filter(
          (r) => r.project_id === scope.project.id && !terminal(r.status),
        )
        .flatMap((run) =>
          run.jobs
            .filter((job) => !terminal(job.status))
            .map((job) => ({ run, job })),
        );
  return (
    <>
      <div className="spread workers-title">
        <div>
          <h2>Servers</h2>
          <p>
            Each one runs one job at a time, for all your repositories.
            {servers.length > 1 &&
              servers.some((w) => w.preferred !== undefined) &&
              (preferred
                ? ` When several are free, ${preferred.id} goes first.`
                : " When several are free, any of them can go first.")}
          </p>
        </div>
        {admin && workers.isSuccess && (
          <button className="primary" onClick={() => setAdding(true)}>
            <Plus size={16} />
            Add worker
          </button>
        )}
      </div>
      {adding && (
        <AddWorker
          workers={workers.data ?? []}
          close={() => setAdding(false)}
        />
      )}
      {removing && (
        <RemoveWorker
          worker={removing}
          present={workers.data?.some((w) => w.id === removing) ?? true}
          close={() => setRemoving("")}
        />
      )}
      {runs.isError && <p role="alert">Unable to load current jobs.</p>}
      {action.isError && (
        <p role="alert">
          Could not confirm the change. Check worker status and your access.
        </p>
      )}
      {workers.isPending ? (
        <p role="status">Loading workers…</p>
      ) : workers.isError ? (
        <p role="alert">Unable to load workers. Check repository access.</p>
      ) : !workers.data.length ? (
        empty
      ) : (
        <div className="servers">
          <div className="side-list" role="group" aria-label="Servers">
            {servers.map((w) => {
              const busy =
                ran.some(
                  (j) => j.worker === w.id && jobStatus(j) === "running",
                ) || jobs?.some(({ job }) => runsOn(job, w));
              return (
                <button
                  key={w.id}
                  aria-pressed={w === shown}
                  onClick={() =>
                    setParams(
                      { project: String(scope.project.id), server: w.id },
                      { replace: true },
                    )
                  }
                >
                  <i
                    className="server-light"
                    data-on={w.online || undefined}
                    data-busy={busy || undefined}
                  />
                  <span>
                    <strong>{w.id}</strong>
                    <small>
                      {w.remote ? "Extra worker" : "Main server"} ·{" "}
                      {servers.length > 1 && w.preferred && "Preferred · "}
                      {joining(w)
                        ? "Setting up"
                        : !w.online
                          ? "Offline"
                          : busy
                            ? "Running a job"
                            : w.mode === "active"
                              ? "Online"
                              : statusName(w.mode)}
                    </small>
                  </span>
                </button>
              );
            })}
            {servers.length > 1 && total != null && (
              <p className="servers-total">
                All servers keep {bytes(total)} of cache for{" "}
                {scope.project.name}
              </p>
            )}
          </div>
          <div className="server" key={shown.id}>
            <section className="worker" aria-label={shown.id}>
              <div className="row">
                <h2>
                  <Cpu />
                  {shown.id}
                </h2>
                <Badge
                  status={
                    shown.online
                      ? "online"
                      : joining(shown)
                        ? "setting_up"
                        : "offline"
                  }
                />
                <Badge status={shown.mode} />
                {admin && (
                  <div className="actions">
                    {Object.entries(modes)
                      .filter(([, mode]) => shown.mode !== mode)
                      .map(([name]) => (
                        <button
                          key={name}
                          disabled={action.isPending}
                          onClick={() =>
                            action.mutate({
                              path:
                                "workers/" +
                                encodeURIComponent(shown.id) +
                                "/" +
                                name +
                                query,
                            })
                          }
                        >
                          {statusName(name)}
                        </button>
                      ))}
                    {servers.length > 1 && shown.preferred !== undefined && (
                      <button
                        disabled={action.isPending}
                        onClick={() =>
                          action.mutate({
                            path:
                              "workers/" +
                              encodeURIComponent(shown.id) +
                              (shown.preferred ? "/unprefer" : "/prefer") +
                              query,
                          })
                        }
                      >
                        {shown.preferred ? "Stop preferring" : "Prefer"}
                      </button>
                    )}
                    {shown.remote && (
                      <button onClick={() => setRemoving(shown.id)}>
                        Remove
                      </button>
                    )}
                  </div>
                )}
              </div>
              <div className="worker-info">
                <div>
                  <small>Readiness</small>
                  {joining(shown)
                    ? "Waiting for the installation"
                    : !shown.online
                      ? "Offline"
                      : shown.ready
                        ? "Ready"
                        : shown.reason?.replaceAll("_", " ") || "Not ready"}
                </div>
                <div>
                  <small>Capabilities</small>
                  {shown.capabilities.join(", ") || "None reported"}
                </div>
                <div>
                  <small>Free disk</small>
                  {shown.last_seen
                    ? bytes(shown.free_mb * 1024 ** 2)
                    : "Not received"}
                </div>
                <div>
                  <small>Last heartbeat</small>
                  {shown.last_seen ? stamp(shown.last_seen) : "Not received"}
                </div>
              </div>
              {jobs
                ?.filter(({ job }) => runsOn(job, shown))
                .map(({ run, job }) => (
                  <Link
                    key={job.id}
                    to={
                      "/runs?" +
                      new URLSearchParams({
                        project: String(scope.project.id),
                        run: run.id,
                      })
                    }
                  >
                    {job.name} · PR #{run.number} · {job.cpu} CPU ·{" "}
                    {job.memory_mb} MiB
                  </Link>
                ))}
            </section>
            <section className="storage" aria-label="Project storage">
              <h2>
                <HardDrive />
                Project storage
              </h2>
              {storage.isError ? (
                <p role="alert">Unable to load storage usage.</p>
              ) : storage.isPending ? (
                <p role="status">Loading storage…</p>
              ) : (
                <Usage {...share(storage.data, shown, servers.length === 1)} />
              )}
            </section>
            <Recent
              scope={scope}
              jobs={ran.filter((j) => j.worker === shown.id)}
              now={now}
            />
          </div>
        </div>
      )}
    </>
  );
}

/** Added, but its installation has not finished. */
const joining = (w: Worker) => Boolean(w.remote && !w.last_seen);

/** A native pipeline job that this server is working on. */
const runsOn = (job: Job, w: Worker) =>
  job.attempts.some((a) => a.worker === w.id && !terminal(a.status));

/** One server's part. The totals only describe a server that is the only one. */
function share(all: Storage, w: Worker, only: boolean): Storage {
  const own = all.workers?.[w.id];
  if (!own && only) return all;
  // Native pipelines store these on the main server, wherever they ran.
  const native = w.remote
    ? { logs: 0, artifacts: 0 }
    : { logs: all.logs, artifacts: all.artifacts };
  return { ...native, ...(own ?? { cache: null, network: null }) };
}

function Recent({
  scope,
  jobs,
  now,
}: {
  scope: Scope;
  jobs: ActionsJob[];
  now: number;
}) {
  if (!jobs.length) return null;
  return (
    <section className="server-jobs" aria-label="Recent jobs">
      <h2>
        <History />
        Recent jobs
      </h2>
      <ul>
        {jobs.slice(0, 6).map((job) => {
          const time = elapsed(job, now);
          return (
            <li key={job.id}>
              <Link
                to={
                  "/runs?" +
                  new URLSearchParams({
                    project: String(scope.project.id),
                    actions: String(runId(job)),
                    job: String(job.id),
                  })
                }
              >
                <Dot status={jobStatus(job)} />
                <strong>{job.name}</strong>
                <small>
                  {job.workflow} · {job.branch}
                </small>
                <span>{time === null ? "—" : duration(time)}</span>
                <When at={job.started ?? job.created} />
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
