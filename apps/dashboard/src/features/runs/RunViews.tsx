import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  ArrowLeft,
  ExternalLink,
  GitBranch,
  GitPullRequest,
  Layers,
  Maximize2,
  MousePointerClick,
  X,
} from "lucide-react";
import {
  failures,
  jobStatus,
  terminal,
  useRead,
  type ActionsJob,
  type ActionsView,
  type Scope,
} from "../../api/ci";
import { Badge } from "../../components/ProjectPage";
import { ActionsJobs } from "./ActionsJobs";
import { FlowCanvas } from "./FlowCanvas";
import { HistoryStrip } from "./HistoryStrip";
import { Commit, Dot, JobPanel, When } from "./JobActivity";
import {
  groupRuns,
  runEstimate,
  runId,
  stages,
  trigger,
  type ActionsRun,
} from "./graph";
import { duration, eta, useNow } from "./timing";

/** What the page's address points at. */
export type Place = {
  workflow: string | null;
  run: number | null;
  job: number | null;
};
type Go = (next: Partial<Place>, replace?: boolean) => void;
type Shared = {
  scope: Scope;
  jobs: ActionsJob[];
  runs: ActionsRun[];
  now: number;
  go: Go;
};

type Views = { scope: Scope; data: ActionsView; place: Place; go: Go };

/** The page, after fetching a chosen run that is too old for the recent list. */
export function ActionsRuns(props: Views) {
  const { data, place } = props;
  if (place.run === null || data.jobs.some((j) => runId(j) === place.run))
    return <Runs {...props} />;
  return <OlderRun key={place.run} {...props} />;
}
function OlderRun(props: Views) {
  const { scope, data, place } = props;
  const older = useRead<ActionsView>(
    scope,
    "projects/" + scope.project.id + "/actions?run=" + place.run,
  );
  if (older.isPending) return <p role="status">Loading this run…</p>;
  if (!older.data)
    return <p role="alert">Unable to load this run. Trying again shortly.</p>;
  const known = new Set(data.jobs.map((j) => j.id));
  const found = older.data.jobs.filter(
    (j) => runId(j) === place.run && !known.has(j.id),
  );
  return <Runs {...props} data={{ ...data, jobs: [...data.jobs, ...found] }} />;
}

/** Every workflow with its jobs, one workflow's graph, or one run in full. */
function Runs({ scope, data, place, go }: Views) {
  const { jobs } = data;
  const runs = useMemo(() => groupRuns(jobs), [jobs]);
  const now = useNow(jobs.some((j) => !terminal(jobStatus(j))));
  const shared = { scope, jobs, runs, now, go };
  const job = jobs.find((j) => j.id === place.job);
  // Older links name only the job.
  const wanted = place.run ?? (job ? runId(job) : null);
  const run = runs.find((r) => r.id === wanted);
  const failure = data.failure && (
    <p role="alert">{failures[data.failure] ?? failures.provider_error}</p>
  );
  if (run)
    return (
      <>
        {failure}
        <RunView
          key={run.id}
          {...shared}
          run={run}
          job={job && runId(job) === run.id ? job : undefined}
          from={place.workflow}
        />
      </>
    );
  const missing = (place.run !== null || place.job !== null) && (
    <p role="alert">
      That run is no longer in the recent list. Choose another one.
    </p>
  );
  if (!jobs.length)
    return (
      <>
        {missing}
        <ActionsJobs scope={scope} data={data} />
      </>
    );
  const workflows = [...new Set(runs.map((r) => r.workflow))].map((name) => ({
    name,
    runs: runs.filter((r) => r.workflow === name),
  }));
  const workflow = workflows.find((w) => w.name === place.workflow);
  return (
    <>
      {missing}
      {workflow && failure}
      <div className="workflows">
        <div className="side-list" role="group" aria-label="Workflows">
          <h2>Workflows</h2>
          <button
            aria-pressed={!workflow}
            onClick={() => go({ workflow: null, run: null, job: null })}
          >
            <Layers size={18} />
            <span>
              <strong>All jobs</strong>
              <small>{jobs.length} recent</small>
            </span>
          </button>
          {workflows.map((w) => (
            <button
              key={w.name}
              title={w.name}
              aria-pressed={w === workflow}
              onClick={() => go({ workflow: w.name, run: null, job: null })}
            >
              <Dot status={w.runs[0].status} />
              <span>
                <strong>{w.name}</strong>
                <small>
                  {w.runs.length} {w.runs.length === 1 ? "run" : "runs"}
                </small>
              </span>
            </button>
          ))}
        </div>
        {workflow ? (
          <WorkflowView key={workflow.name} {...shared} list={workflow.runs} />
        ) : (
          <ActionsJobs
            scope={scope}
            data={data}
            // A run opens with nothing chosen, on purpose.
            open={(j) => go({ run: runId(j), job: null })}
          />
        )}
      </div>
    </>
  );
}

const HISTORY = 16;
/** A workflow's graph, drawn from its latest run or an earlier one. */
function WorkflowView({
  scope,
  jobs,
  runs,
  now,
  go,
  list,
}: Shared & { list: ActionsRun[] }) {
  const [shownId, setShownId] = useState<number | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  const run = list.find((r) => r.id === shownId) ?? list[0];
  const all = useMemo(() => stages(run, runs), [run, runs]);
  const job = run.jobs.find((j) => j.id === picked);
  const usual = runEstimate(run, runs);
  const ended = list.filter((r) => terminal(r.status));
  const passed = ended.filter((r) => r.status === "succeeded").length;
  const openRun = (chosen: number | null) =>
    go({ workflow: run.workflow, run: run.id, job: chosen });
  return (
    <section className="workflow-view" aria-label={run.workflow + " workflow"}>
      <header className="view-bar">
        <div>
          <h2>
            {run.workflow} <Badge status={run.status} />
          </h2>
          <small>
            {run === list[0] ? "Latest run" : "Earlier run"} ·{" "}
            <When at={run.created} />
          </small>
        </div>
        <div className="view-actions">
          <button onClick={() => openRun(null)}>
            <Maximize2 size={14} />
            Open run
          </button>
          <button
            aria-label="Close workflow"
            title="Back to all jobs"
            onClick={() => go({ workflow: null, run: null, job: null })}
          >
            <X size={16} />
          </button>
        </div>
      </header>
      <div className="stagebox">
        <FlowCanvas
          run={run}
          all={all}
          jobs={jobs}
          now={now}
          chosen={job?.id ?? null}
          select={(j) => setPicked(j.id === picked ? null : j.id)}
        />
        {job && (
          <aside className="drawer" aria-label="Job details" key={job.id}>
            <JobPanel
              scope={scope}
              job={job}
              jobs={jobs}
              now={now}
              close={() => setPicked(null)}
            />
          </aside>
        )}
      </div>
      <footer className="view-foot">
        <dl className="facts">
          <div>
            <dt>Usual time</dt>
            <dd>{usual === null ? "—" : duration(usual)}</dd>
          </div>
          <div>
            <dt>Passed</dt>
            <dd>
              {ended.length ? passed + " of " + ended.length + " runs" : "—"}
            </dd>
          </div>
        </dl>
        <HistoryStrip
          runs={list.slice(0, HISTORY)}
          now={now}
          action="Show this run"
          current={run.id}
          choose={(id) => {
            setPicked(null);
            setShownId(id === list[0].id ? null : id);
          }}
        />
      </footer>
    </section>
  );
}

/** One run across the whole page: its graph and facts, then the chosen job. */
function RunView({
  scope,
  jobs,
  runs,
  now,
  go,
  run,
  job,
  from,
}: Shared & { run: ActionsRun; job?: ActionsJob; from: string | null }) {
  const all = useMemo(() => stages(run, runs), [run, runs]);
  const side = useRef<HTMLElement>(null);
  const chosen = job?.id;
  useEffect(() => {
    // On a narrow screen the details open below the graph, out of sight.
    if (chosen && matchMedia("(max-width: 960px)").matches)
      side.current?.scrollIntoView({ block: "start" });
  }, [chosen]);
  const open = !terminal(run.status);
  const spent = Math.max(0, (run.completed ?? now) - run.created);
  const finished = run.jobs.filter((j) => terminal(jobStatus(j))).length;
  return (
    <div className="run-view">
      <header className="run-head">
        <button onClick={() => go({ workflow: from, run: null, job: null })}>
          <ArrowLeft size={15} />
          {from ?? "All jobs"}
        </button>
        <h2>
          {run.workflow} <code>#{run.id}</code>
        </h2>
        <Badge status={run.status} />
        <a href={run.url} target="_blank" rel="noreferrer">
          View on GitHub <ExternalLink size={14} />
        </a>
      </header>
      <div className="run-split">
        <div className="run-main">
          <FlowCanvas
            run={run}
            all={all}
            jobs={jobs}
            now={now}
            chosen={job?.id ?? null}
            select={(j) =>
              go(
                {
                  workflow: from,
                  run: run.id,
                  job: j.id === job?.id ? null : j.id,
                },
                true,
              )
            }
          />
          <dl className="facts run-facts" aria-label="Run details">
            <div>
              <dt>{open ? "ETA" : "Total time"}</dt>
              <dd>
                {open ? eta(runEstimate(run, runs), spent) : duration(spent)}
              </dd>
            </div>
            {open && (
              <div>
                <dt>Running for</dt>
                <dd>{duration(spent)}</dd>
              </div>
            )}
            <div>
              <dt>Ran</dt>
              <dd>
                <When at={run.created} />
              </dd>
            </div>
            <div>
              <dt>Jobs done</dt>
              <dd>
                {finished} of {all.length}
              </dd>
            </div>
            <div>
              <dt>Trigger</dt>
              <dd>{trigger(run.event)}</dd>
            </div>
            <div>
              <dt>Branch</dt>
              <dd className="with-icon">
                <GitBranch size={14} />
                {run.branch}
              </dd>
            </div>
            {run.pull && (
              <div>
                <dt>Pull request</dt>
                <dd>
                  <Link
                    className="with-icon"
                    to={
                      "/pulls?project=" + scope.project.id + "&pull=" + run.pull
                    }
                  >
                    <GitPullRequest size={14} />#{run.pull}
                  </Link>
                </dd>
              </div>
            )}
            <div>
              <dt>Commit</dt>
              <dd>
                <Commit sha={run.sha} />
              </dd>
            </div>
          </dl>
        </div>
        <aside className="run-side" ref={side} aria-label="Job details">
          {job ? (
            <JobPanel
              key={job.id}
              scope={scope}
              job={job}
              jobs={jobs}
              now={now}
              close={() => go({ workflow: from, run: run.id, job: null }, true)}
            />
          ) : (
            <div className="blank">
              <MousePointerClick />
              <h3>No step selected</h3>
              <p>
                To see details, click a step in the workflow. Its logs and
                timing will open here.
              </p>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
