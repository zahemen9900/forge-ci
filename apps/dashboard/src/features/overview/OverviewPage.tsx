import { Terrain } from "../../components/Terrain";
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
  reasonName,
  useRead,
  type ActionsView,
  type Scope,
  type Storage,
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

      content={Live}
      empty={<Waiting />}
    />
  );
}

function Live(scope: Scope) {
  const id = scope.project.id;
  const actions = useRead<ActionsView>(scope, `projects/${id}/actions`);
  const workers = useRead<Worker[]>(scope, `workers?project_id=${id}`);
  const storage = useRead<Storage>(scope, `storage?project_id=${id}`);
  const { cache, logs, artifacts } = storage.data ?? { cache: undefined };
  const used =
    cache === undefined
      ? "Checking storage…"
      : cache === null
        ? "Storage not measured yet"
        : bytes(cache + logs + artifacts) + " used";
  return (
    <>
      <div className="resources">
        <Link to={"/workers?project=" + id}>
          <Cpu size={16} />
          {workers.isError
            ? "Unable to load workers"
            : workers.data?.length === 1
              ? workers.data.map((w) => (
                  <span key={w.id}>
                    {w.id}:{" "}
                    {!w.online
                      ? "offline"
                      : w.mode && w.mode !== "active"
                        ? w.mode
                        : w.ready
                          ? "ready"
                          : reasonName(w.reason).toLowerCase()}
                  </span>
                ))
              : workers.data
                ? workers.data.filter((w) => w.online).length +
                  " of " +
                  workers.data.length +
                  " workers online"
                : "Checking workers…"}
        </Link>
        <Link to={"/workers?project=" + id}>
          <HardDrive size={16} />
          {storage.isError ? "Storage unavailable" : used}
        </Link>
      </div>
      {actions.isError ? (
        <p role="alert">Unable to load jobs.</p>
      ) : actions.isPending ? (
        <p role="status">Loading activity…</p>
      ) : actions.data.enabled ? (
        <ActionsJobs scope={scope} data={actions.data} overview />
      ) : (
        <Link className="summit" to={"/runs?project=" + id}>
          <Terrain />
          <span className="focus-job">
            <span className="eyebrow">Native pipelines</span>
            <strong>View runs</strong>Inspect jobs, attempts and artifacts
          </span>
        </Link>
      )}
    </>
  );
}

function Waiting() {
  return (
    <>
      <div className="summit">
        <Terrain />
        <div className="focus-job">
          <span className="eyebrow">Getting started</span>
          <strong>Connect your first repository</strong>
          <span>
            Run <code>forge github</code> from your computer to set up GitHub
            Actions.
          </span>
        </div>
      </div>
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
