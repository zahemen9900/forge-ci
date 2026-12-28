import { HealthCard } from "../health/HealthCard";
import {
  Activity,
  ListOrdered,
  CircleX,
  Cpu,
  HardDrive,
  GitBranch,
  Layers,
} from "lucide-react";
import { Link } from "react-router-dom";
import { ProjectPage } from "../../components/ProjectPage";
import {
  bytes,
  jobStatus,
  useRead,
  type ActionsView,
  type Scope,
  type Worker,
} from "../../api/ci";
import { ActionsJobs } from "../runs/ActionsJobs";

const metrics = [
  ["Active runs", Activity],
  ["Queued work", ListOrdered],
  ["Failed checks", CircleX],
] as const;
export function OverviewPage() {
  return (
    <ProjectPage
      title="Overview"
      // Outside the signed-in content, so an outage cannot hide it.
      top={<HealthCard />}
      content={Live}
      empty={<Waiting />}
    />
  );
}

function Live(scope: Scope) {
  const id = scope.project.id;
  const actions = useRead<ActionsView>(scope, `projects/${id}/actions`);
  const workers = useRead<Worker[]>(scope, `workers?project_id=${id}`);
  const storage = useRead<{ logs: number; artifacts: number; cache: number }>(
    scope,
    `storage?project_id=${id}`,
  );
  const jobs = actions.data?.jobs;
  const count = (status: string) =>
    jobs?.filter((job) => jobStatus(job) === status).length ?? "—";
  const used = storage.data
    ? bytes(Object.values(storage.data).reduce((sum, size) => sum + size, 0))
    : "—";
  const counts = ["running", "queued", "failed"];
  return (
    <>
      <div className="metrics">
        {metrics.map(([label, Icon], index) => (
          <section key={label}>
            <h2>
              <Icon />
              {label}
            </h2>
            <p>
              <span>{count(counts[index])}</span> recent jobs
            </p>
          </section>
        ))}
      </div>
      <div className="lower">
        <div className="builds">
          {actions.isError ? (
            <p role="alert">Unable to load jobs.</p>
          ) : actions.data?.enabled ? (
            <ActionsJobs
              data={{ ...actions.data, jobs: actions.data.jobs.slice(0, 5) }}
            />
          ) : (
            <Link to={"/runs?project=" + id}>View runs</Link>
          )}
        </div>
        <div className="side">
          <section>
            <h2>
              <Cpu />
              Workers
            </h2>
            {workers.data?.map((w) => (
              <p key={w.id}>
                {w.id}: {!w.online ? "offline" : w.ready ? "ready" : w.reason}
              </p>
            ))}
            {workers.data?.length === 0 && <p>No workers registered</p>}
            {workers.isError && <p role="alert">Unable to load workers.</p>}
          </section>
          <section>
            <h2>
              <HardDrive />
              Storage
            </h2>
            <p>{used} used by this repository</p>
          </section>
        </div>
      </div>
    </>
  );
}

function Waiting() {
  return (
    <>
      <div className="metrics">
        {metrics.map(([label, Icon]) => (
          <section key={label}>
            <h2>
              <Icon />
              {label}
            </h2>
            <p>
              <span aria-hidden="true">—</span> Awaiting data
            </p>
          </section>
        ))}
      </div>
      <div className="lower">
        <section className="builds">
          <h2>
            <GitBranch />
            Latest builds
          </h2>
          <div className="blank">
            <Layers />
            <h3>Waiting for the first build</h3>
            <p>
              Commit checks and build results will appear here once CI is
              connected.
            </p>
          </div>
        </section>
        <div className="side">
          <section>
            <h2>
              <Cpu />
              Workers
            </h2>
            <p>No workers registered</p>
          </section>
          <section>
            <h2>
              <HardDrive />
              Storage
            </h2>
            <p>Usage data unavailable</p>
          </section>
        </div>
      </div>
    </>
  );
}
