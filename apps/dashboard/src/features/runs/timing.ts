import { jobStatus, type ActionsJob } from "../../api/ci";
export function duration(seconds: number) {
  const value = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(value / 60);
  return (mins ? mins + "m " : "") + (value % 60) + "s";
}
export function elapsed(job: ActionsJob, now: number) {
  if (job.started == null) return null;
  const end = job.completed ?? (jobStatus(job) === "running" ? now : null);
  return end === null ? null : Math.max(0, end - job.started);
}
