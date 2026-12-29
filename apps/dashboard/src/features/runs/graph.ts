import { jobStatus, terminal, type ActionsJob } from "../../api/ci";

/** One GitHub Actions run, built from its mirrored jobs. */
export type ActionsRun = {
  id: number;
  workflow: string;
  branch: string;
  sha: string;
  event: string;
  url: string;
  status: string;
  created: number;
  /** When the last job ended. Null while the run is open. */
  completed: number | null;
  /** Oldest first. A rerun replaces the job it repeats. */
  jobs: ActionsJob[];
  pull: number | null;
};
/** One box on the canvas. It has no job until GitHub creates one. */
export type Stage = {
  key: string;
  name: string;
  job: ActionsJob | null;
  status: string;
  needs: string[];
};

export const runId = (job: ActionsJob) => job.run_id ?? job.id;
const oldest = (a: ActionsJob, b: ActionsJob) =>
  a.created - b.created || a.id - b.id;

export function runStatus(
  jobs: Pick<ActionsJob, "status" | "conclusion" | "runnable">[],
) {
  const states = jobs.map(jobStatus);
  const has = (...names: string[]) => states.some((s) => names.includes(s));
  if (has("running")) return "running";
  if (!states.every(terminal)) {
    if (has("queued"))
      return states.some((s) => terminal(s) && s !== "skipped")
        ? "running"
        : "queued";
    return "blocked";
  }
  if (has("failed", "timed_out", "infrastructure_error")) return "failed";
  if (has("canceled")) return "canceled";
  return has("succeeded") ? "succeeded" : "skipped";
}

/** Group jobs into runs, newest first. */
export function groupRuns(jobs: ActionsJob[]): ActionsRun[] {
  const groups = new Map<number, ActionsJob[]>();
  for (const job of [...jobs].sort(oldest)) {
    const id = runId(job);
    // Matrix jobs can share a name, so only a finished job counts as repeated.
    const kept = (groups.get(id) ?? []).filter(
      (j) =>
        j.name !== job.name ||
        j.completed === null ||
        j.completed >= job.created,
    );
    groups.set(id, [...kept, job]);
  }
  return [...groups]
    .map(([id, group]) => {
      const last = group[group.length - 1];
      const open = group.some((j) => j.completed === null);
      return {
        id,
        workflow: last.workflow,
        branch: last.branch,
        sha: last.sha,
        event: group.find((j) => j.event)?.event ?? "",
        url: last.url.replace(/\/job\/\d+.*$/, ""),
        status: runStatus(group),
        created: group[0].created,
        completed: open
          ? null
          : Math.max(...group.map((j) => j.completed ?? j.created)),
        jobs: group,
        pull: group.find((j) => j.pull)?.pull ?? null,
      };
    })
    .sort((a, b) => b.created - a.created || b.id - a.id);
}

/**
 * Which jobs each job waited for. GitHub's jobs API leaves this out, and reading
 * the workflow file needs access that Forge CI does not ask for. GitHub creates a
 * job at the moment the last job it needs ends, so the times give the order.
 */
export function links(jobs: ActionsJob[]): Map<number, number[]> {
  const needs = new Map<number, number[]>();
  const above = new Map<number, Set<number>>();
  for (const job of [...jobs].sort(oldest)) {
    const before = jobs.filter(
      (j) =>
        j.created < job.created &&
        j.completed !== null &&
        // The two times can round to different seconds.
        j.completed <= job.created + 1 &&
        jobStatus(j) !== "skipped",
    );
    const covered = new Set(
      before.flatMap((j) => [...(above.get(j.id) ?? [])]),
    );
    const direct = before.filter((j) => !covered.has(j.id)).map((j) => j.id);
    needs.set(job.id, direct);
    above.set(job.id, new Set([...covered, ...direct]));
  }
  return needs;
}

/** The run's jobs, then those its last successful run suggests are still to come. */
export function stages(run: ActionsRun, runs: ActionsRun[]): Stage[] {
  const needs = links(run.jobs);
  const found: Stage[] = run.jobs.map((job) => ({
    key: String(job.id),
    name: job.name,
    job,
    status: jobStatus(job),
    needs: (needs.get(job.id) ?? []).map(String),
  }));
  if (terminal(run.status)) return found;
  const past = runs.filter(
    (r) =>
      r.workflow === run.workflow &&
      r.id !== run.id &&
      r.status === "succeeded",
  );
  const model = past.find((r) => r.event === run.event) ?? past[0];
  if (!model) return found;
  const present = new Map(found.map((s) => [s.name, s.key]));
  const names = new Map(model.jobs.map((j) => [j.id, j.name]));
  const order = links(model.jobs);
  const key = (name: string) => present.get(name) ?? "next:" + name;
  const coming = new Map<string, Stage>();
  for (const job of model.jobs) {
    if (present.has(job.name)) continue;
    coming.set(job.name, {
      key: key(job.name),
      name: job.name,
      job: null,
      status: "waiting",
      needs: [
        ...new Set((order.get(job.id) ?? []).map((id) => key(names.get(id)!))),
      ],
    });
  }
  return [...found, ...coming.values()];
}

/** Stages in columns. Each one comes after everything it needs. */
export function columns(all: Stage[]): Stage[][] {
  const byKey = new Map(all.map((s) => [s.key, s]));
  const depths = new Map<string, number>();
  const depth = (stage: Stage): number => {
    const known = depths.get(stage.key);
    if (known !== undefined) return known;
    // Written first, so a loop in bad data still ends.
    depths.set(stage.key, 0);
    const parents = stage.needs.flatMap((k) => byKey.get(k) ?? []);
    const value = parents.length ? Math.max(...parents.map(depth)) + 1 : 0;
    depths.set(stage.key, value);
    return value;
  };
  const found: Stage[][] = [];
  for (const stage of all) (found[depth(stage)] ??= []).push(stage);
  return found;
}

function median(values: number[]) {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2
    ? sorted[middle]
    : (sorted[middle - 1] + sorted[middle]) / 2;
}
const SAMPLES = 10;

/** How long this job usually takes, from its latest successful runs. */
export function jobEstimate(job: ActionsJob, jobs: ActionsJob[]) {
  return median(
    jobs
      .filter(
        (j) =>
          j.id !== job.id &&
          j.workflow === job.workflow &&
          j.name === job.name &&
          jobStatus(j) === "succeeded" &&
          j.started !== null &&
          j.completed !== null,
      )
      .slice(0, SAMPLES)
      .map((j) => j.completed! - j.started!),
  );
}
export function runEstimate(run: ActionsRun, runs: ActionsRun[]) {
  return median(
    runs
      .filter(
        (r) =>
          r.id !== run.id &&
          r.workflow === run.workflow &&
          r.status === "succeeded",
      )
      .slice(0, SAMPLES)
      .map((r) => r.completed! - r.created),
  );
}

export const triggers: Record<string, string> = {
  push: "Push",
  pull_request: "Pull request",
  pull_request_target: "Pull request",
  workflow_dispatch: "Started by hand",
  schedule: "Schedule",
  release: "Release",
};
export const trigger = (event: string) =>
  triggers[event] ?? (event ? event.replaceAll("_", " ") : "Trigger");
