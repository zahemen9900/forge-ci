import { terminal } from "../../api/ci";
import type { ActivityJob, ActivityView } from "../../api/activity";
import { groupRuns, type ActionsRun } from "../runs/graph";

export type ProjectRun = {
  key: string;
  project: { id: number; name: string };
  run: ActionsRun;
};
/** Seconds a run must stay finished. GitHub creates a job only when those it needs end. */
export const SETTLE = 15;
/** Seconds a failure keeps the tab icon red. */
const RECENT = 3600;

/** Runs of every repository. Run numbers can repeat between repositories. */
export function projectRuns(jobs: ActivityJob[]): ProjectRun[] {
  const projects = new Map<number, ActivityJob[]>();
  for (const job of jobs) {
    const list = projects.get(job.project_id);
    if (list) list.push(job);
    else projects.set(job.project_id, [job]);
  }
  return [...projects].flatMap(([id, list]) =>
    groupRuns(list).map((run) => ({
      key: id + "/" + run.id,
      project: { id, name: list[0].project_name },
      run,
    })),
  );
}

/** Notices runs that end after they were seen open. Never those that had already ended. */
export class RunWatcher {
  private open = new Set<string>();

  update(view: ActivityView): ProjectRun[] {
    return projectRuns(view.jobs).filter(({ key, run }) => {
      if (["running", "queued"].includes(run.status)) {
        this.open.add(key);
        return false;
      }
      if (
        !this.open.has(key) ||
        !terminal(run.status) ||
        run.completed === null ||
        view.now - run.completed < SETTLE
      )
        return false;
      this.open.delete(key);
      return run.status === "succeeded" || run.status === "failed";
    });
  }
}

export type IconState = "idle" | "running" | "failed";
export function iconState(view: ActivityView): IconState {
  const runs = projectRuns(view.jobs);
  if (runs.some(({ run }) => run.status === "running")) return "running";
  // Only the newest result of a workflow on a branch counts, so a fix clears the icon.
  const latest = new Map<string, ActionsRun>();
  for (const { project, run } of runs) {
    if (run.status !== "succeeded" && run.status !== "failed") continue;
    const key = JSON.stringify([project.id, run.workflow, run.branch]);
    const known = latest.get(key);
    if (!known || known.created < run.created) latest.set(key, run);
  }
  return [...latest.values()].some(
    (run) =>
      run.status === "failed" && (run.completed ?? 0) >= view.now - RECENT,
  )
    ? "failed"
    : "idle";
}
