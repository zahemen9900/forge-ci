import { jobStatus } from "../../api/ci";
import type { ActivityJob } from "../../api/activity";

export const filters = [
  ["", "All", []],
  ["running", "Running", ["running"]],
  ["queued", "Queued", ["queued"]],
  ["failed", "Failed", ["failed", "timed_out"]],
  ["succeeded", "Succeeded", ["succeeded"]],
] as const;

export type Filter = {
  status: string;
  repo: number | null;
  server: string;
  words: string;
};

const rank = (job: ActivityJob) =>
  job.status === "in_progress" ? 0 : job.status === "completed" ? 2 : 1;
const moved = (job: ActivityJob) => job.completed ?? job.created;

/** Work in progress first, then waiting jobs, then whatever ended last. */
export function chosen(jobs: ActivityJob[], filter: Filter) {
  const wanted: readonly string[] =
    filters.find(([value]) => value === filter.status)?.[2] ?? [];
  const words = filter.words.trim().toLowerCase();
  return jobs
    .filter(
      (j) =>
        (!wanted.length || wanted.includes(jobStatus(j))) &&
        (filter.repo === null || j.project_id === filter.repo) &&
        (!filter.server || j.worker === filter.server) &&
        [
          j.name,
          j.workflow,
          j.project_name,
          j.branch,
          j.sha,
          j.worker ?? "",
          j.pull ? "#" + j.pull : "",
        ].some((v) => v.toLowerCase().includes(words)),
    )
    .sort((a, b) => rank(a) - rank(b) || moved(b) - moved(a) || b.id - a.id);
}
