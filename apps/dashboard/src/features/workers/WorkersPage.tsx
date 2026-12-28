import { useState } from "react";
import { Cpu, HardDrive, Plus } from "lucide-react";
import { Link } from "react-router-dom";
import { EmptyState } from "../../components/EmptyState";
import { Badge, ProjectPage } from "../../components/ProjectPage";
import {
  useAction,
  useRead,
  useRuns,
  stamp,
  bytes,
  day,
  terminal,
  type Scope,
  type Storage,
  type Worker,
} from "../../api/ci";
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
      <section className="storage">
        <h2>
          <HardDrive />
          Project storage
        </h2>
        {storage.isError ? (
          <p role="alert">Unable to load storage usage.</p>
        ) : storage.isPending ? (
          <p role="status">Loading storage…</p>
        ) : (
          <Usage {...storage.data} />
        )}
      </section>
      <div className="spread workers-title">
        <div>
          <h2>Servers</h2>
          <p>Each one runs one job at a time, for all your repositories.</p>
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
        workers.data.map((w) => {
          const current = jobs?.filter(({ job }) =>
            job.attempts.some((a) => a.worker === w.id && !terminal(a.status)),
          );
          // Added, but its installation has not finished.
          const joining = Boolean(w.remote && !w.last_seen);
          return (
            <section className="worker" key={w.id}>
              <div className="row">
                <h2>
                  <Cpu />
                  {w.id}
                </h2>
                <Badge
                  status={
                    w.online ? "online" : joining ? "setting_up" : "offline"
                  }
                />
                <Badge status={w.mode} />
                {admin && (
                  <div className="actions">
                    {Object.entries(modes)
                      .filter(([, mode]) => w.mode !== mode)
                      .map(([name]) => (
                        <button
                          key={name}
                          disabled={action.isPending}
                          onClick={() =>
                            action.mutate({
                              path:
                                "workers/" +
                                encodeURIComponent(w.id) +
                                "/" +
                                name +
                                query,
                            })
                          }
                        >
                          {name[0].toUpperCase() + name.slice(1)}
                        </button>
                      ))}
                    {w.remote && (
                      <button onClick={() => setRemoving(w.id)}>Remove</button>
                    )}
                  </div>
                )}
              </div>
              <div className="worker-info">
                <div>
                  <small>Readiness</small>
                  {joining
                    ? "Waiting for the installation"
                    : !w.online
                      ? "Offline"
                      : w.ready
                        ? "Ready"
                        : w.reason?.replaceAll("_", " ") || "Not ready"}
                </div>
                <div>
                  <small>Capabilities</small>
                  {w.capabilities.join(", ") || "None reported"}
                </div>
                <div>
                  <small>Free disk</small>
                  {w.last_seen ? bytes(w.free_mb * 1024 ** 2) : "Not received"}
                </div>
                <div>
                  <small>Last heartbeat</small>
                  {w.last_seen ? stamp(w.last_seen) : "Not received"}
                </div>
              </div>
              {current?.map(({ run, job }) => (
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
          );
        })
      )}
    </>
  );
}
