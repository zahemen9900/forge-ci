import { useQuery } from "@tanstack/react-query";

export type Project = {
  id: number;
  name: string;
  active: boolean;
  has_runs: boolean;
  role: "administrator" | "maintainer" | "viewer";
  synced: number | null;
  sync_status: string | null;
  failure: string | null;
};
export type PullRun = {
  id: number;
  workflow: string;
  sha: string;
  created: number;
  completed: number | null;
  /** The different states among its jobs. */
  states: { status: string; conclusion: string | null; runnable: boolean }[];
};
export type Pull = {
  number: number;
  title: string;
  author: string;
  head_sha: string;
  base_sha: string;
  ref: string;
  fork: boolean;
  draft: boolean;
  simulated_lanes: string[];
  // An older API leaves these out, and lists only open pull requests.
  state?: "open" | "closed";
  /** Null while open, or until GitHub was asked. */
  closed?: number | null;
  merged?: number | null;
  runs?: PullRun[];
};
type Session = {
  cache_id?: string;
  configured: boolean;
  github?: boolean;
  login?: string;
  csrf?: string;
};

export function api<T>(path: string): Promise<T>;
export function api(path: string, csrf: string | undefined): Promise<void>;
export async function api(path: string, csrf?: string): Promise<unknown> {
  const response = await fetch("/api/v1/" + path, {
    cache: "no-store",
    signal: AbortSignal.timeout(8000),
    ...(csrf
      ? {
          method: "POST",
          headers: {
            "X-CSRF-Token": csrf,
            "Idempotency-Key": crypto.randomUUID(),
          },
        }
      : {}),
  });
  if (!response.ok) throw Error("Request failed");
  return response.status === 204 ? undefined : response.json();
}

export function useSession() {
  return useQuery({
    queryKey: ["session"],
    queryFn: () => api<Session>("session"),
    retry: false,
    refetchOnWindowFocus: "always",
    refetchInterval: 30000,
    gcTime: 0,
    staleTime: 10000,
  });
}

export function useProjects(cacheId?: string) {
  return useQuery({
    queryKey: ["private", cacheId, "projects"],
    queryFn: () => api<Project[]>("projects"),
    enabled: !!cacheId,
    retry: false,
    gcTime: 0,
    refetchInterval: 5000,
  });
}
