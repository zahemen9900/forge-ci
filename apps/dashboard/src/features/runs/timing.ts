import { useEffect, useState } from "react";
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
