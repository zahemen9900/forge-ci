import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api, CACHE_GC_TIME, type Project } from "./github";

export type Scope = { project: Project; cacheId: string; csrf: string };
export type Attempt = {
  id: string;
  status: string;
  worker: string;
  started: number;
  ended: number | null;
  steps: { name: string; status: string; exit_code: number | null }[];
};
export type Job = {
  id: string;
  name: string;
  status: string;
  needs: string[];
  attempts: Attempt[];
  cpu: number;
  memory_mb: number;
};
export type Run = {
  id: string;
  project_id: number;
  number: number;
  sha: string;
  pipeline: string;
  pipeline_digest: string;
  status: string;
  created: number;
  jobs: Job[];
};
export type Artifact = {
  id: string;
  attempt_id: string;
  path: string;
  size: number;
  sha256: string;
  junit: { tests: number; failures: number } | null;
};
const reasons: Record<string, string> = {
  memory: "Waiting, memory is low",
  disk: "Waiting, disk space is low",
  busy: "Waiting, the processor is busy",
  // An older worker does not say which.
  pressure: "Waiting, the server is busy or low on memory or disk",
};
/** Why a server that is online takes no jobs. */
export const reasonName = (reason?: string) =>
  reasons[reason ?? ""] ?? (reason?.replaceAll("_", " ") || "Not ready");

export type Worker = {
  id: string;
  mode: string;
  ready: boolean;
  reason: string;
  last_seen: number;
  online: boolean;
  capabilities: string[];
  free_mb: number;
  /** On another server, added with `forge workers add`. */
  remote?: boolean;
  /** Takes the next job when several servers are free. An older API leaves it out. */
  preferred?: boolean;
};

type Network = { received: number; sent: number; since: number };
export type Storage = {
  logs: number;
  artifacts: number;
  // Null until a worker has measured. An older API leaves out the last two.
  cache: number | null;
  unmeasured?: number;
  network?: Network | null;
  /** Each server's own share. An older API only has the totals above. */
  workers?: Record<string, { cache: number | null; network: Network | null }>;
};

export type ActionsJob = {
  run_id?: number;
  event?: string;
  id: number;
  workflow: string;
  name: string;
  branch: string;
  sha: string;
  url: string;
  status: string;
  conclusion: string | null;
  runnable: boolean;
  created: number;
  started: number | null;
  completed: number | null;
  /** An older API leaves these out. */
  pull?: number | null;
  /** The server it ran on. */
  worker?: string | null;
};
export type ActionsView = {
  enabled: boolean;
  runs_on: string[];
  failure: string | null;
  jobs: ActionsJob[];
};

export const failures: Record<string, string> = {
  public_repository:
    "This repository is public, so its jobs stay on GitHub. A stranger's pull request could otherwise run code on your VPS.",
  access_denied:
    "GitHub refused access. Check that your Forge CI app is still installed on this repository.",
  rate_limited: "GitHub is limiting requests. Forge CI will retry shortly.",
  provider_error: "GitHub could not be reached. Forge CI will keep retrying.",
};

const results: Record<string, string> = {
  success: "succeeded",
  failure: "failed",
  cancelled: "canceled",
};
export function jobStatus(
  job: Pick<ActionsJob, "status" | "conclusion" | "runnable">,
) {
  if (job.status === "in_progress") return "running";
  if (job.status !== "completed") return job.runnable ? "queued" : "blocked";
  return results[job.conclusion ?? ""] ?? job.conclusion ?? "canceled";
}

export const statusName = (status: string) =>
  status.charAt(0).toUpperCase() + status.slice(1).replaceAll("_", " ");
export const terminal = (status: string) =>
  [
    "succeeded",
    "failed",
    "canceled",
    "timed_out",
    "infrastructure_error",
    "skipped",
  ].includes(status);
export const stamp = (seconds: number) =>
  new Date(seconds * 1000).toLocaleString();
export const day = (seconds: number) =>
  new Date(seconds * 1000).toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
  });
export const bytes = (value: number) => {
  const i = Math.min(3, Math.max(0, Math.floor(Math.log2(value) / 10)));
  return (
    (value / 1024 ** i).toLocaleString(undefined, {
      maximumFractionDigits: 2,
    }) +
    " " +
    ["B", "KiB", "MiB", "GiB"][i]
  );
};
function prefix({ project, cacheId }: Scope) {
  return ["private", cacheId, project.id, "ci"];
}
export function useRead<T>(
  scope: Scope,
  path: string,
  interval: number | false = 5000,
  revision?: string,
  staleTime?: number,
) {
  const freshFor =
    staleTime ?? (interval === false ? 5 * 60_000 : Math.min(interval, 10_000));
  return useQuery({
    queryKey: [...prefix(scope), path, ...(revision ? [revision] : [])],
    queryFn: () => api<T>(path),
    staleTime: freshFor,
    gcTime: CACHE_GC_TIME,
    retry: false,
    refetchInterval: interval,
  });
}
export function useRuns(scope: Scope) {
  return useRead<Run[]>(scope, "projects/" + scope.project.id + "/runs", 3000);
}

export function useAction<T>(scope: Scope, done?: (result: T) => void) {
  const cache = useQueryClient();
  return useMutation({
    mutationFn: async ({
      path,
      body = {},
    }: {
      path: string;
      body?: object;
    }) => {
      const response = await fetch("/api/v1/" + path, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": scope.csrf,
          "Idempotency-Key": crypto.randomUUID(),
        },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(10000),
      });
      if (!response.ok) throw Error("Action failed");
      return (await response.json()) as T;
    },
    retry: false,
    gcTime: 0,
    onSuccess: async (result) => {
      await cache.invalidateQueries({ queryKey: prefix(scope) });
      done?.(result);
    },
  });
}
