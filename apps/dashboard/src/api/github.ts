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
export type PullLabel = {
  name: string;
  color: string;
};
export type PullCommit = {
  sha: string;
  message: string;
  author: string;
  author_name?: string | null;
  authored?: number | null;
  url: string;
};
export type PullFile = {
  filename: string;
  previous_filename?: string | null;
  status: string;
  additions: number;
  deletions: number;
  changes: number;
  patch?: string | null;
  patch_truncated?: boolean;
  url?: string | null;
};
export type PullComment = {
  id: number;
  author: string;
  author_association?: string | null;
  body: string;
  created: number;
  updated?: number | null;
  url: string;
};
export type PullReview = {
  id: number;
  author: string;
  state: string;
  body: string;
  submitted?: number | null;
  commit_sha?: string | null;
  url: string;
};
export type PullReviewComment = {
  id: number;
  in_reply_to?: number | null;
  review_id?: number | null;
  author: string;
  body: string;
  path: string;
  line?: number | null;
  original_line?: number | null;
  start_line?: number | null;
  side: "LEFT" | "RIGHT" | string;
  diff_hunk: string;
  commit_sha?: string | null;
  created: number;
  updated?: number | null;
  outdated: boolean;
  url: string;
};
export type PullJob = {
  id: number;
  run_id: number;
  workflow: string;
  name: string;
  status: string;
  conclusion: string | null;
  runnable: boolean;
  sha: string;
  created: number;
  started: number | null;
  completed: number | null;
  worker?: string | null;
  url: string;
};
export type PullDetail = {
  number: number;
  title: string;
  body: string;
  author: string;
  state: "open" | "closed";
  draft: boolean;
  head_sha: string;
  base_sha: string;
  ref: string;
  base_ref: string;
  fork: boolean;
  created: number | null;
  updated: number | null;
  closed: number | null;
  merged: number | null;
  merged_by: string | null;
  mergeable_state: string | null;
  labels: PullLabel[];
  assignees: string[];
  requested_reviewers: string[];
  additions: number;
  deletions: number;
  changed_files: number;
  commits_count: number;
  url: string;
  simulated_lanes: string[];
  runs: PullRun[];
  jobs: PullJob[];
  commits: PullCommit[];
  commits_truncated: boolean;
  files: PullFile[];
  files_truncated: boolean;
  comments: PullComment[];
  comments_truncated: boolean;
  reviews: PullReview[];
  review_comments: PullReviewComment[];
  review_comments_truncated: boolean;
  github_available: boolean;
  github_error: string | null;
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

/** Session-scoped in-memory cache lifetimes (evicted immediately on logout or account switch). */
export const CACHE_GC_TIME = 15 * 60_000;
export const PR_DETAIL_GC_TIME = 30 * 60_000;
export const PR_OPEN_STALE_TIME = 60_000;
export const PR_CLOSED_STALE_TIME = 5 * 60_000;

export function pullDetailKey(
  cacheId: string,
  projectId: number,
  number: number,
) {
  return ["private", cacheId, projectId, "pull-detail", number] as const;
}

export function pullDetailStaleTime(data?: PullDetail) {
  return data?.state === "closed" ? PR_CLOSED_STALE_TIME : PR_OPEN_STALE_TIME;
}

export function useSession() {
  return useQuery({
    queryKey: ["session"],
    queryFn: () => api<Session>("session"),
    retry: false,
    refetchOnWindowFocus: "always",
    refetchInterval: 30000,
    gcTime: 5 * 60_000,
    staleTime: 10000,
  });
}

export function useProjects(cacheId?: string) {
  return useQuery({
    queryKey: ["private", cacheId, "projects"],
    queryFn: () => api<Project[]>("projects"),
    enabled: !!cacheId,
    retry: false,
    staleTime: 20_000,
    gcTime: CACHE_GC_TIME,
    refetchInterval: 15_000,
  });
}
