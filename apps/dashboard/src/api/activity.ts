import { useQuery } from "@tanstack/react-query";
import { api, CACHE_GC_TIME } from "./github";
import type { ActionsJob, Worker } from "./ci";

export type ActivityJob = ActionsJob & {
  run_id: number;
  project_id: number;
  project_name: string;
};
export type ActivityWorker = Worker & { busy: boolean };
/** Recent jobs of every repository the signed-in person can open. */
export type ActivityView = {
  /** The API's clock, because this computer's can be wrong. */
  now: number;
  enabled: boolean;
  projects: { id: number; name: string }[];
  summary: { running: number; queued: number; failed_24h: number };
  workers: ActivityWorker[];
  jobs: ActivityJob[];
};

async function read() {
  const view = await api<ActivityView>("activity");
  if (!Array.isArray(view.jobs)) throw Error("Unexpected response");
  return view;
}

/**
 * Only the shell passes `live`. Everything else reads what it fetched, so the
 * page, the notifications and the tab icon cost one request together.
 */
export function useActivity(cacheId?: string, live = false) {
  return useQuery({
    queryKey: ["private", cacheId, "activity"],
    queryFn: read,
    enabled: !!cacheId,
    retry: false,
    staleTime: 4_000,
    gcTime: CACHE_GC_TIME,
    // A hidden tab still has to notice the end of a build.
    refetchInterval: live ? () => (document.hidden ? 15_000 : 5_000) : false,
    refetchIntervalInBackground: live,
    refetchOnWindowFocus: live,
  });
}
