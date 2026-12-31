import { useEffect, useRef, useState } from "react";
import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  ChevronRight,
  ExternalLink,
  GitBranch,
  GitMerge,
  GitPullRequest,
  GitPullRequestClosed,
  GitPullRequestDraft,
  RefreshCw,
  Search,
  X,
} from "lucide-react";
import { EmptyState } from "../../components/EmptyState";
import { statusName } from "../../api/ci";
import { runStatus } from "../runs/graph";
import { HistoryStrip } from "../runs/HistoryStrip";
import { Dot, When } from "../runs/JobActivity";
import { useNow } from "../runs/timing";
import {
  api,
  CACHE_GC_TIME,
  PR_DETAIL_GC_TIME,
  pullDetailKey,
  pullDetailStaleTime,
  useProjects,
  useSession,
  type Project,
  type Pull,
  type PullDetail,
} from "../../api/github";
import { PullRequestView } from "./PullRequestView";

function Empty() {
  return (
    <EmptyState
      title="No pull requests yet"
      description="Pull requests will appear after repository synchronization."
    />
  );
}

export function PullRequestsPage() {
  const session = useSession();
  const routeParams = useParams();
  const [params] = useSearchParams();
  const viewingPull = Boolean(
    Number(routeParams.number) || Number(params.get("pull")),
  );
  return (
    <div className="ci pull-page">
      {!viewingPull && <h1>Pull requests</h1>}
      {session.isPending ? (
        <p role="status">Checking session…</p>
      ) : session.isError ? (
        <p role="alert">Unable to verify access. Check your connection.</p>
      ) : session.data.login && session.data.csrf && session.data.cache_id ? (
        <Projects
          key={session.data.cache_id}
          cacheId={session.data.cache_id}
          csrf={session.data.csrf}
        />
      ) : (
        <Empty />
      )}
    </div>
  );
}

function Projects({ csrf, cacheId }: { csrf: string; cacheId: string }) {
  const [params] = useSearchParams();
  const projects = useProjects(cacheId);
  if (projects.isPending) return <p role="status">Loading repositories…</p>;
  if (projects.isError)
    return (
      <p role="alert">Repository access unavailable. Refresh your session.</p>
    );
  const selected = params.has("project")
    ? projects.data.find((p) => String(p.id) === params.get("project"))
    : projects.data[0];
  if (!selected && projects.data.length)
    return (
      <p role="alert">
        The selected repository is unavailable. Choose another repository.
      </p>
    );
  if (!selected) return <Empty />;
  return (
    <Repository
      cacheId={cacheId}
      project={selected}
      key={selected.id}
      csrf={csrf}
    />
  );
}

function Repository({
  project,
  csrf,
  cacheId,
}: {
  project: Project;
  csrf: string;
  cacheId: string;
}) {
  const cache = useQueryClient();
  const routeParams = useParams();
  const [params] = useSearchParams();
  const opened =
    Number(routeParams.number) || Number(params.get("pull")) || null;
  const root = "projects/" + project.id;
  const refresh = useMutation({
    mutationFn: () => api(root + "/sync", csrf),
    onSuccess: () => cache.invalidateQueries({ queryKey: ["private"] }),
  });
  const busy = ["pending", "processing"].includes(project.sync_status ?? "");
  return (
    <>
      {!opened && (
        <>
          <div className="repo-tools">
            <span>{project.role}</span>
            <span role="status">
              {busy
                ? "Sync requested"
                : project.failure
                  ? "Sync failed · " + project.failure
                  : project.active
                    ? project.synced
                      ? "Checked GitHub at " +
                        new Date(project.synced * 1000).toLocaleTimeString([], {
                          hour: "numeric",
                          minute: "2-digit",
                        })
                      : "Synchronized"
                    : "Awaiting sync"}
            </span>
            {project.role !== "viewer" && (
              <button
                disabled={busy || refresh.isPending}
                onClick={() => refresh.mutate()}
              >
                <RefreshCw size={15} />
                Refresh
              </button>
            )}
          </div>
          {refresh.isError && (
            <p role="alert">Refresh failed. Check access and try again.</p>
          )}
        </>
      )}
      {project.active ? (
        <PullList cacheId={cacheId} project={project} opened={opened} />
      ) : (
        <EmptyState
          title="Repository unavailable"
          description="No synchronized data is available for this repository."
        />
      )}
    </>
  );
}

const views = [
  ["all", "All"],
  ["open", "Open"],
  ["closed", "Closed"],
] as const;
type View = (typeof views)[number][0];

const ciFilters = [
  ["all", "Any CI"],
  ["passing", "Passing"],
  ["failing", "Failing"],
  ["running", "Running"],
] as const;
type CiFilter = (typeof ciFilters)[number][0];

function pullCiBucket(pull: Pull): Exclude<CiFilter, "all"> | "none" {
  const latest = pull.runs?.[0];
  if (!latest) return "none";
  const status = runStatus(latest.states);
  if (status === "succeeded") return "passing";
  if (["running", "queued", "blocked"].includes(status)) return "running";
  return "failing";
}
const nothing: Record<View, [string, string]> = {
  all: [
    "No pull requests yet",
    "Pull requests appear here once they are open or have run CI on your servers.",
  ],
  open: ["No open pull requests", "New ones appear here within five minutes."],
  closed: [
    "No closed pull requests",
    "Closed ones stay here while their runs are kept, usually 30 days.",
  ],
};

const size = 25;

function PullList({
  project,
  cacheId,
  opened,
}: {
  project: Project;
  cacheId: string;
  opened: number | null;
}) {
  const cache = useQueryClient();
  const navigate = useNavigate();
  const routeParams = useParams();
  const [params, setParams] = useSearchParams();
  const view = views.find(([v]) => v === params.get("state"))?.[0] ?? "all";
  const ci = ciFilters.find(([v]) => v === params.get("ci"))?.[0] ?? "all";
  const query = params.get("q") ?? "";
  const [offset, setOffset] = useState(0);
  const lastSynced = useRef(project.synced);
  // Refresh cached PR lists in place when GitHub sync finishes, without flashing blank.
  useEffect(() => {
    if (project.synced && project.synced !== lastSynced.current) {
      lastSynced.current = project.synced;
      void cache.invalidateQueries({
        queryKey: ["private", cacheId, project.id, "pulls"],
      });
    }
  }, [cache, cacheId, project.id, project.synced]);
  const pulls = useQuery({
    queryKey: ["private", cacheId, project.id, "pulls", view, offset],
    queryFn: () =>
      api<Pull[]>(
        `projects/${project.id}/pulls?limit=26&offset=${offset}&state=${view}`,
      ),
    placeholderData: keepPreviousData,
    staleTime: 30_000,
    gcTime: CACHE_GC_TIME,
    retry: false,
    refetchInterval: 15000,
  });

  function prefetchPull(number: number) {
    const key = pullDetailKey(cacheId, project.id, number);
    const existing = cache.getQueryData<PullDetail>(key);
    void cache.prefetchQuery({
      queryKey: key,
      queryFn: () =>
        api<PullDetail>(`projects/${project.id}/pulls/${number}/detail`),
      staleTime: pullDetailStaleTime(existing),
      gcTime: PR_DETAIL_GC_TIME,
    });
  }

  function mergeSearch(
    prev: URLSearchParams,
    next: {
      state?: View;
      pull?: number | null;
      ci?: CiFilter;
      q?: string;
    },
  ) {
    const nextParams = new URLSearchParams(prev);
    nextParams.set("project", String(project.id));
    if (next.state !== undefined) {
      if (next.state === "all") nextParams.delete("state");
      else nextParams.set("state", next.state);
    }
    if (next.ci !== undefined) {
      if (next.ci === "all") nextParams.delete("ci");
      else nextParams.set("ci", next.ci);
    }
    if (next.q !== undefined) {
      if (!next.q) nextParams.delete("q");
      else nextParams.set("q", next.q);
    }
    if (next.pull !== undefined) {
      if (!next.pull) nextParams.delete("pull");
      else nextParams.set("pull", String(next.pull));
    }
    return nextParams;
  }

  function go(next: {
    state?: View;
    pull?: number | null;
    ci?: CiFilter;
    q?: string;
  }) {
    if (routeParams.number) {
      navigate({
        pathname: "/pulls",
        search: "?" + mergeSearch(params, next).toString(),
      });
    } else {
      setParams((prev) => mergeSearch(prev, next), {
        replace: next.pull === undefined || next.pull === opened,
      });
    }
  }

  // An older API ignores the choice and answers with open ones.
  const found = pulls.data?.filter(
    (p) => view === "all" || (p.state ?? "open") === view,
  );
  const pageItems = found?.slice(0, size) ?? [];
  const trimmedQuery = query.trim().toLowerCase();
  const hasFilters = Boolean(trimmedQuery || ci !== "all");
  const listed = pageItems.filter((p) => {
    if (ci !== "all" && pullCiBucket(p) !== ci) return false;
    if (!trimmedQuery) return true;
    return (
      p.title.toLowerCase().includes(trimmedQuery) ||
      ("#" + p.number).includes(trimmedQuery) ||
      String(p.number).includes(trimmedQuery) ||
      p.author.toLowerCase().includes(trimmedQuery) ||
      ("@" + p.author).toLowerCase().includes(trimmedQuery) ||
      (p.ref ?? "").toLowerCase().includes(trimmedQuery)
    );
  });
  const now = useNow(
    !opened && pageItems.some((p) => p.runs?.some((r) => r.completed === null)),
  );

  if (opened) {
    const seed =
      pulls.data?.find((p) => p.number === opened) ??
      cache
        .getQueriesData<Pull[]>({
          queryKey: ["private", cacheId, project.id, "pulls"],
        })
        .flatMap(([, list]) => list ?? [])
        .find((p) => p.number === opened);
    return (
      <PullRequestView
        key={opened}
        project={project}
        cacheId={cacheId}
        number={opened}
        seed={seed}
        back={() => go({ pull: null })}
      />
    );
  }

  function turn(to: number) {
    setOffset(to);
    go({ pull: null });
  }
  const ciCounts = {
    passing: pageItems.filter((p) => pullCiBucket(p) === "passing").length,
    failing: pageItems.filter((p) => pullCiBucket(p) === "failing").length,
    running: pageItems.filter((p) => pullCiBucket(p) === "running").length,
  };
  const anyRuns = pageItems.some((p) => (p.runs?.length ?? 0) > 0);

  return (
    <>
      <div className="pulls-toolbar">
        <div className="segments" role="group" aria-label="Show">
          {views.map(([value, name]) => (
            <button
              key={value}
              aria-pressed={value === view}
              onClick={() => {
                setOffset(0);
                go({ state: value, pull: null });
              }}
            >
              {name}
            </button>
          ))}
        </div>

        <label className="pulls-search">
          <Search size={15} />
          <input
            type="search"
            aria-label="Filter pull requests"
            placeholder="Search title, #number, branch, or @author…"
            value={query}
            onChange={(e) => go({ q: e.target.value })}
          />
          {query && (
            <button
              type="button"
              className="pulls-search-clear"
              aria-label="Clear search"
              onClick={() => go({ q: "" })}
            >
              <X size={13} />
            </button>
          )}
        </label>

        {(anyRuns || ci !== "all") && (
          <div className="segments pulls-ci-filter" role="group" aria-label="Filter by CI status">
            {ciFilters.map(([value, name]) => {
              const count = value === "all" ? null : ciCounts[value];
              return (
                <button
                  key={value}
                  aria-pressed={value === ci}
                  onClick={() => go({ ci: value })}
                >
                  {value !== "all" && (
                    <Dot
                      status={
                        value === "passing"
                          ? "succeeded"
                          : value === "failing"
                            ? "failed"
                            : "running"
                      }
                    />
                  )}
                  <span>{name}</span>
                  {count !== null && count > 0 && (
                    <small className="filter-count">{count}</small>
                  )}
                </button>
              );
            })}
          </div>
        )}
      </div>

      {hasFilters && found && (
        <div className="pulls-filter-meta">
          <small>
            Showing {listed.length} of {pageItems.length} pull{" "}
            {pageItems.length === 1 ? "request" : "requests"}
          </small>
          <button
            className="link-btn"
            onClick={() => go({ q: "", ci: "all" })}
          >
            Clear filters
          </button>
        </div>
      )}

      {pulls.isPending ? (
        <p role="status">Loading pull requests…</p>
      ) : !found ? (
        <p role="alert">Unable to load pull requests.</p>
      ) : !listed.length ? (
        hasFilters ? (
          <div className="empty">
            <h3>No matching pull requests</h3>
            <p>
              Try adjusting your search text or CI status filter to see more
              pull requests.
            </p>
            <button onClick={() => go({ q: "", ci: "all" })}>
              Clear filters
            </button>
          </div>
        ) : (
          <EmptyState title={nothing[view][0]} description={nothing[view][1]} />
        )
      ) : (
        <section className="pulls" aria-label="Pull requests">
          {listed.map((p) => (
            <PullRow
              key={p.number}
              project={project}
              pull={p}
              now={now}
              open={() => go({ pull: p.number })}
              prefetch={() => prefetchPull(p.number)}
            />
          ))}
        </section>
      )}
      {(offset > 0 || (found?.length ?? 0) > size) && (
        <div className="repo-tools">
          <button disabled={!offset} onClick={() => turn(offset - size)}>
            Previous
          </button>
          <button
            disabled={(found?.length ?? 0) <= size}
            onClick={() => turn(offset + size)}
          >
            Next
          </button>
        </div>
      )}
    </>
  );
}

function PullRow({
  project,
  pull: p,
  now,
  open,
  prefetch,
}: {
  project: Project;
  pull: Pull;
  now: number;
  open: () => void;
  prefetch: () => void;
}) {
  const navigate = useNavigate();
  const hoverTimer = useRef<number | null>(null);
  function schedulePrefetch() {
    if (hoverTimer.current !== null) return;
    hoverTimer.current = window.setTimeout(() => {
      hoverTimer.current = null;
      prefetch();
    }, 150);
  }
  function cancelPrefetch() {
    if (hoverTimer.current !== null) {
      window.clearTimeout(hoverTimer.current);
      hoverTimer.current = null;
    }
  }
  useEffect(() => cancelPrefetch, []);
  const state = p.merged ? "merged" : (p.state ?? "open");
  const Icon = {
    merged: GitMerge,
    closed: GitPullRequestClosed,
    open: p.draft ? GitPullRequestDraft : GitPullRequest,
  }[state];
  const runs = (p.runs ?? []).map((r) => ({
    ...r,
    status: runStatus(r.states),
  }));
  const address = (run: number) =>
    "/runs?project=" + project.id + "&actions=" + run;
  const ended = p.merged ?? p.closed;
  return (
    <article data-pull={state} data-draft={p.draft || undefined}>
      <Icon size={19} aria-hidden="true" />
      <div className="pull-main">
        <h2>
          <button
            onClick={open}
            onPointerEnter={schedulePrefetch}
            onPointerLeave={cancelPrefetch}
            onFocus={schedulePrefetch}
            onBlur={cancelPrefetch}
          >
            <span>{p.title}</span>
            <ChevronRight size={15} className="pull-open-chevron" aria-hidden="true" />
          </button>
        </h2>
        <p>
          <b>
            {statusName(state)}
            {state === "open" && p.draft && " draft"}
          </b>
          <span>#{p.number}</span>
          <span>@{p.author}</span>
          {p.ref && (
            <span className="with-icon">
              <GitBranch size={13} />
              {p.ref}
            </span>
          )}
          {p.fork && <span>Fork</span>}
          {ended && (
            <span>
              {state === "merged" ? "Merged" : "Closed"} <When at={ended} />
            </span>
          )}
        </p>
      </div>
      <div className="pull-runs">
        {runs.length ? (
          <HistoryStrip
            title={"Runs of #" + p.number}
            runs={runs}
            now={now}
            action="Open this run"
            choose={(id) => navigate(address(id))}
          />
        ) : (
          <small>
            {p.simulated_lanes.length
              ? "Simulated · " + p.simulated_lanes.join(", ")
              : p.fork
                ? "Forks run on GitHub"
                : "No runs here yet"}
          </small>
        )}
      </div>
      <a
        className="pull-link"
        href={"https://github.com/" + project.name + "/pull/" + p.number}
        target="_blank"
        rel="noreferrer"
        title="View on GitHub"
        aria-label={"#" + p.number + " on GitHub"}
      >
        <ExternalLink size={16} />
      </a>
    </article>
  );
}
