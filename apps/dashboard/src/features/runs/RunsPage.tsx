import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Download, ListChecks, Play, Package } from "lucide-react";
import { EmptyState } from "../../components/EmptyState";
import { Badge, ProjectPage } from "../../components/ProjectPage";
import {
  useAction,
  useRead,
  useRuns,
  stamp,
  bytes,
  terminal,
  type Scope,
  type Run,
  type Job,
  type Artifact,
  type ActionsView,
} from "../../api/ci";
import type { Pull } from "../../api/github";
import { ActionsRuns, type Place } from "./RunViews";
import { Logs } from "./Logs";

const empty = (
  <EmptyState
    title="No runs yet"
    description="Build history and logs will appear here after the first run."
  />
);
export function RunsPage() {
  return <ProjectPage title="Runs" content={History} empty={empty} />;
}

function History(scope: Scope) {
  const [params, setParams] = useSearchParams();
  const [creating, setCreating] = useState(false);
  const history = useRuns(scope);
  const actions = useRead<ActionsView>(
    scope,
    "projects/" + scope.project.id + "/actions",
  );
  const runs = history.data?.filter((r) => r.project_id === scope.project.id);
  const requested = params.get("run") || null;
  const selected = requested
    ? runs?.find((r) => r.id === requested)
    : runs?.[0];
  const place: Place = {
    workflow: params.get("workflow"),
    run: Number(params.get("actions")) || null,
    job: Number(params.get("job")) || null,
  };
  // Keep polling from changing the run under an approval or cancellation.
  useEffect(() => {
    if (!requested && selected)
      setParams(
        (old) => {
          const next = new URLSearchParams(old);
          next.set("project", String(scope.project.id));
          next.set("run", selected.id);
          return next;
        },
        { replace: true },
      );
  }, [requested, selected, scope.project.id, setParams]);
  function select(run: Run) {
    setParams({ project: String(scope.project.id), run: run.id });
  }
  function go(next: Partial<Place>, replace = false) {
    const to = { ...place, ...next };
    setParams(
      {
        project: String(scope.project.id),
        ...(requested ? { run: requested } : {}),
        ...(to.workflow ? { workflow: to.workflow } : {}),
        ...(to.run ? { actions: String(to.run) } : {}),
        ...(to.job ? { job: String(to.job) } : {}),
      },
      { replace },
    );
  }
  const canWrite =
    scope.project.role === "administrator" ||
    scope.project.role === "maintainer";
  if (history.isPending || actions.isPending)
    return <p role="status">Loading runs…</p>;
  if (history.isError)
    return <p role="alert">Unable to load runs. Check repository access.</p>;
  const enabled = actions.data?.enabled ? actions.data : undefined;
  const github = enabled && (
    <ActionsRuns scope={scope} data={enabled} place={place} go={go} />
  );
  // Native pipelines are optional. Hide them until someone uses one, and while
  // a GitHub run has the whole page.
  if (github && ((!runs?.length && !requested) || place.run || place.job))
    return github;
  return (
    <>
      {actions.isError ? (
        <p role="alert">Unable to load GitHub Actions jobs.</p>
      ) : (
        github
      )}
      {canWrite && (
        <div className="new-run">
          <button
            className="primary"
            aria-expanded={creating}
            onClick={() => setCreating(!creating)}
          >
            <Play size={15} />
            {creating ? "Close form" : "New run"}
          </button>
          {creating && (
            <Trigger
              scope={scope}
              done={(run) => {
                setCreating(false);
                select(run);
              }}
            />
          )}
        </div>
      )}
      {!runs?.length && !requested ? (
        empty
      ) : (
        <div className="run-layout">
          <section className="history" aria-label="Run history">
            <h2>
              <ListChecks />
              Run history
            </h2>
            {runs?.map((r) => (
              <button
                key={r.id}
                aria-pressed={r.id === selected?.id}
                onClick={() => select(r)}
              >
                <span>
                  {r.pipeline} · #{r.number}
                </span>
                <Badge status={r.status} />
                <small>
                  {r.sha.slice(0, 8)} · {stamp(r.created)}
                </small>
              </button>
            ))}
          </section>
          {selected ? (
            <RunDetail
              key={selected.id}
              run={selected}
              scope={scope}
              canWrite={canWrite}
              done={select}
            />
          ) : (
            requested && (
              <LinkedRun
                scope={scope}
                id={requested}
                canWrite={canWrite}
                done={select}
              />
            )
          )}
        </div>
      )}
    </>
  );
}

type ActionProps = { scope: Scope; done: (run: Run) => void };
// The project history only includes the 50 newest runs.
function LinkedRun({
  scope,
  id,
  ...props
}: ActionProps & { id: string; canWrite: boolean }) {
  const result = useRead<Run>(scope, "runs/" + encodeURIComponent(id));
  if (result.isPending) return <p role="status">Loading run…</p>;
  if (
    result.isError ||
    result.data.id !== id ||
    result.data.project_id !== scope.project.id
  )
    return <p role="alert">This run is unavailable. Select another run.</p>;
  return <RunDetail key={id} run={result.data} scope={scope} {...props} />;
}

function Trigger({ scope, done }: ActionProps) {
  const root = "projects/" + scope.project.id;
  const [offset, setOffset] = useState(0);
  const [head, setHead] = useState("");
  const [definition, setDefinition] = useState("");
  const pulls = useRead<Pull[]>(
    scope,
    root + "/pulls?limit=51&offset=" + offset,
    15000,
  );
  const pipelines = useRead<{ id: string; name: string; digest: string }[]>(
    scope,
    root + "/pipelines",
    15000,
  );
  const start = useAction<Run>(scope, done);
  if (pulls.isError || pipelines.isError)
    return <p role="alert">Unable to load pull requests or pipelines.</p>;
  if (pulls.isPending || pipelines.isPending)
    return <p role="status">Loading run options…</p>;
  const choices = pulls.data.slice(0, 50);
  const headId = (p: Pull) => p.number + "-" + p.head_sha;
  const pull = choices.find((p) => headId(p) === head && !p.fork && !p.draft);
  const pipeline = pipelines.data.find(
    (p) => p.id + "-" + p.digest === definition,
  );
  return (
    <section>
      <div className="row">
        <label>
          Pull request
          <select
            value={pull ? head : ""}
            onChange={(e) => setHead(e.target.value)}
          >
            <option value="">Choose an open pull request</option>
            {choices.map((p) => (
              <option
                key={p.number}
                disabled={p.fork || p.draft}
                value={headId(p)}
              >
                #{p.number} {p.title} ·{" "}
                {p.fork
                  ? "Fork unavailable"
                  : p.draft
                    ? "Draft unavailable"
                    : p.head_sha.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
        {(offset > 0 || pulls.data.length > 50) && (
          <>
            <button disabled={!offset} onClick={() => setOffset(offset - 50)}>
              Previous
            </button>
            <button
              disabled={pulls.data.length <= 50}
              onClick={() => setOffset(offset + 50)}
            >
              Next
            </button>
          </>
        )}
        <label>
          Pipeline
          <select
            value={pipeline ? definition : ""}
            onChange={(e) => setDefinition(e.target.value)}
          >
            <option value="">Choose a trusted pipeline</option>
            {pipelines.data.map((p) => (
              <option key={p.id} value={p.id + "-" + p.digest}>
                {p.name} · {p.digest.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
        <button
          className="primary"
          disabled={!pull || !pipeline || start.isPending}
          onClick={() =>
            pull &&
            pipeline &&
            start.mutate({
              path: root + "/runs",
              body: {
                sha: pull.head_sha,
                number: pull.number,
                pipeline: pipeline.id,
                pipeline_digest: pipeline.digest,
              },
            })
          }
        >
          Start run
        </button>
      </div>
      {!pipelines.data.length && <p>No trusted pipelines configured.</p>}
      {!choices.length && <p>No open pull requests on this page.</p>}
      {start.isError && (
        <p role="alert">
          Could not confirm submission. Check history and refresh the pull
          request before trying again.
        </p>
      )}
    </section>
  );
}

function RunDetail({
  scope,
  run,
  canWrite,
  done,
}: ActionProps & { run: Run; canWrite: boolean }) {
  const root = "runs/" + encodeURIComponent(run.id);
  const action = useAction<Run>(scope, done);
  const artifacts = useRead<Artifact[]>(scope, root + "/artifacts");
  const [jobId, setJobId] = useState("");
  const job =
    run.jobs.find((j) => j.id === jobId) ??
    run.jobs.find((j) => j.status === "running" || j.status === "failed") ??
    run.jobs[0];
  const approve =
    scope.project.role === "administrator" && run.status === "blocked";
  return (
    <section>
      <div className="row">
        <h2>
          {run.pipeline} · PR #{run.number}
        </h2>
        <Badge status={run.status} />
        {canWrite && (
          <div className="actions">
            {approve && (
              <button
                className="primary"
                disabled={action.isPending}
                onClick={() =>
                  action.mutate({
                    path: root + "/approve",
                    body: {
                      sha: run.sha,
                      pipeline_digest: run.pipeline_digest,
                    },
                  })
                }
              >
                Approve run
              </button>
            )}
            {terminal(run.status) ? (
              <button
                disabled={action.isPending}
                onClick={() => action.mutate({ path: root + "/retry" })}
              >
                Retry run
              </button>
            ) : (
              <button
                disabled={action.isPending}
                onClick={() => action.mutate({ path: root + "/cancel" })}
              >
                Cancel run
              </button>
            )}
          </div>
        )}
      </div>
      {action.isError && (
        <p role="alert">
          Could not confirm the action. Refresh to check the run and your
          access.
        </p>
      )}
      <details open={run.status === "blocked"}>
        <summary>
          Commit {run.sha.slice(0, 8)} · {stamp(run.created)}
        </summary>
        <p>
          Run <code>{run.id}</code>
        </p>
        <p>
          Head SHA <code>{run.sha}</code>
        </p>
        <p>
          Pipeline digest <code>{run.pipeline_digest}</code>
        </p>
      </details>
      {run.status === "blocked" && (
        <p>
          Administrator approval is required for this commit and pipeline
          version.
        </p>
      )}
      <div className="jobs">
        {run.jobs.map((j) => (
          <button
            key={j.id}
            aria-pressed={job === j}
            onClick={() => setJobId(j.id)}
          >
            <span>
              {j.name}
              {j.needs.length > 0 && <small>Needs {j.needs.join(", ")}</small>}
            </span>
            <Badge status={j.status} />
          </button>
        ))}
      </div>
      {job && <JobDetail job={job} key={job.id} />}
      <h2 className="artifacts">
        <Package />
        Artifacts
      </h2>
      {artifacts.isError ? (
        <p role="alert">Unable to load artifacts.</p>
      ) : artifacts.isPending ? (
        <p role="status">Loading artifacts…</p>
      ) : !artifacts.data.length ? (
        <p>No artifacts uploaded.</p>
      ) : (
        artifacts.data.map((a) => {
          const owner = run.jobs.find((j) =>
            j.attempts.some((at) => at.id === a.attempt_id),
          );
          return (
            <article key={a.id}>
              <a
                href={
                  "/api/v1/artifacts/" + encodeURIComponent(a.id) + "/download"
                }
                download
              >
                <Download size={16} />
                {a.path}
              </a>
              <small>
                {bytes(a.size)} ·{" "}
                {owner
                  ? owner.name +
                    " · Attempt " +
                    (owner.attempts.findIndex((at) => at.id === a.attempt_id) +
                      1)
                  : a.attempt_id}
                {a.junit &&
                  " · " +
                    a.junit.tests +
                    (a.junit.tests === 1 ? " test · " : " tests · ") +
                    a.junit.failures +
                    (a.junit.failures === 1 ? " failure" : " failures")}
              </small>
              <details>
                <summary>SHA-256</summary>
                <code>{a.sha256}</code>
              </details>
            </article>
          );
        })
      )}
    </section>
  );
}
function JobDetail({ job }: { job: Job }) {
  const [selected, setSelected] = useState("");
  const attempt =
    job.attempts.find((a) => a.id === selected) ?? job.attempts.at(-1);
  if (!attempt) return <p>No attempts yet.</p>;
  return (
    <>
      <div className="row">
        <select
          aria-label="Attempt"
          value={attempt.id}
          onChange={(e) => setSelected(e.target.value)}
        >
          {job.attempts.map((a, i) => (
            <option key={a.id} value={a.id}>
              Attempt {i + 1} · {a.status.replaceAll("_", " ")}
            </option>
          ))}
        </select>
        <small>
          {attempt.worker} · {job.cpu} CPU · {job.memory_mb} MiB
        </small>
      </div>
      <small>
        Claimed {stamp(attempt.started)}
        {attempt.ended != null &&
          " · " + (attempt.ended - attempt.started) + "s elapsed"}
      </small>
      {attempt.steps.map((s, i) => (
        <div key={i} className="row step">
          {s.name} <Badge status={s.status} />
          {s.exit_code !== null && <small>Exit {s.exit_code}</small>}
        </div>
      ))}
      <Logs
        key={attempt.id}
        job={job.id}
        attempt={attempt.id}
        live={!terminal(attempt.status)}
      />
    </>
  );
}
