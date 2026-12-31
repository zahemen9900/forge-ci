import type { ActivityJob, ActivityView } from "../../api/activity";

/** Sample data for tests. */
export const NOW = 1_800_000_000;
export function job(id: number, changes: Partial<ActivityJob> = {}) {
  const done = changes.status === "completed";
  return {
    id,
    project_id: 11,
    project_name: "acme/one",
    run_id: 100 + id,
    workflow: "CI",
    name: "Job " + id,
    branch: "main",
    sha: "a".repeat(40),
    event: "push",
    url: "https://github.com/acme/one/actions/runs/100/job/" + id,
    status: "in_progress",
    conclusion: done ? "success" : null,
    runnable: true,
    created: NOW - 600,
    started: NOW - 590,
    completed: done ? NOW - 60 : null,
    pull: null,
    worker: "vps",
    ...changes,
  } satisfies ActivityJob;
}
export function view(
  jobs: ActivityJob[],
  changes: Partial<ActivityView> = {},
): ActivityView {
  return {
    now: NOW,
    enabled: true,
    projects: [
      { id: 11, name: "acme/one" },
      { id: 12, name: "acme/two" },
    ],
    summary: {
      running: jobs.filter((j) => j.status === "in_progress").length,
      queued: jobs.filter((j) => j.status === "queued").length,
      failed_24h: jobs.filter((j) => j.conclusion === "failure").length,
    },
    workers: [],
    jobs,
    ...changes,
  };
}
