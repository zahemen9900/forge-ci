import { useEffect, useState } from "react";
import { jobStatus, type ActionsJob } from "../../api/ci";
export function duration(seconds: number) {
  const value = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(value / 60);
  return (mins ? mins + "m " : "") + (value % 60) + "s";
}
export function elapsed(job: ActionsJob, now: number) {
  const state = jobStatus(job);
  // A skipped job never ran, whatever its times say.
  if (job.started == null || state === "skipped") return null;
  const end = job.completed ?? (state === "running" ? now : null);
  return end === null ? null : Math.max(0, end - job.started);
}
/** The current time in seconds. It ticks only while something is running. */
export function useNow(running: boolean) {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(timer);
  }, [running]);
  return now;
}
/** What to show as the time left. `spent` is null before the work starts. */
export function eta(estimate: number | null, spent: number | null) {
  if (estimate === null) return "No estimate yet";
  if (spent === null) return "About " + duration(estimate) + " after it starts";
  const left = estimate - spent;
  if (left >= 1) return "About " + duration(left) + " left";
  // Times always vary a little, so only point out a real delay.
  return -left < Math.max(10, estimate / 4)
    ? "Any moment now"
    : "Longer than usual";
}
