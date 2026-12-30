import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  ChevronRight,
  ExternalLink,
  GitBranch,
  GitMerge,
  GitPullRequest,
  GitPullRequestClosed,
  GitPullRequestDraft,
  RefreshCw,
} from "lucide-react";
import { EmptyState } from "../../components/EmptyState";
import { Badge } from "../../components/ProjectPage";
import { statusName } from "../../api/ci";
import { runStatus } from "../runs/graph";
import { HistoryStrip } from "../runs/HistoryStrip";
import { Dot, When } from "../runs/JobActivity";
import { duration, useNow } from "../runs/timing";
import {
  api,
  useProjects,
  useSession,
  type Project,
  type Pull,
} from "../../api/github";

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
  return (
    <div className="ci pull-page">
      <h1>Pull requests</h1>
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
    <>
      <Repository
        cacheId={cacheId}
        project={selected}
        key={selected.id}
        csrf={csrf}
      />
    </>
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
  const root = "projects/" + project.id;
  const refresh = useMutation({
    mutationFn: () => api(root + "/sync", csrf),
    onSuccess: () => cache.invalidateQueries({ queryKey: ["private"] }),
  });
  const busy = ["pending", "processing"].includes(project.sync_status ?? "");
  return (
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
      {project.active ? (
        <PullList cacheId={cacheId} project={project} />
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
const onPage = (list: Pull[], number: number) =>
  list.slice(0, size).some((p) => p.number === number);

function PullList({ project, cacheId }: { project: Project; cacheId: string }) {
  const [params, setParams] = useSearchParams();
  const view = views.find(([v]) => v === params.get("state"))?.[0] ?? "all";
  const opened = Number(params.get("pull")) || null;
  const [offset, setOffset] = useState(0);
  const pulls = useQuery({
    queryKey: ["private", cacheId, project.id, project.synced, offset, view],
    queryFn: () =>
      api<Pull[]>(
        `projects/${project.id}/pulls?limit=26&offset=${offset}&state=${view}`,
      ),
    retry: false,
    gcTime: 0,
    refetchInterval: 15000,
  });
  // In the address, so Back from a run returns to the same place.
  function go(next: { state?: View; pull?: number | null }) {
    const to = { state: view, pull: opened, ...next };
    setParams(
      {
        project: String(project.id),
        ...(to.state !== "all" ? { state: to.state } : {}),
        ...(to.pull ? { pull: String(to.pull) } : {}),
      },
      { replace: true },
    );
  }
  // An older API ignores the choice and answers with open ones.
  const found = pulls.data?.filter(
    (p) => view === "all" || (p.state ?? "open") === view,
  );
  // A link can name one that is on another page of the list.
  const elsewhere = !!found && !!opened && !onPage(found, opened);
  const linked = useQuery({
    queryKey: ["private", cacheId, project.id, project.synced, "pull", opened],
    queryFn: () => api<Pull>(`projects/${project.id}/pulls/${opened}`),
    enabled: elsewhere,
    retry: false,
    gcTime: 0,
    refetchInterval: 15000,
  });
  const listed = [
    ...(elsewhere && linked.data ? [linked.data] : []),
    ...(found?.slice(0, size) ?? []),
  ];
  function turn(to: number) {
    setOffset(to);
    go({ pull: null });
  }
  const now = useNow(
    listed.some((p) => p.runs?.some((r) => r.completed === null)),
  );
  return (
    <>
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
      {elsewhere && linked.isPending && (
        <p role="status">Loading pull request #{opened}…</p>
      )}
      {elsewhere && linked.isError && !linked.data && (
        <p role="alert">Pull request #{opened} could not be loaded.</p>
      )}
      {pulls.isPending ? (
        <p role="status">Loading pull requests…</p>
      ) : !found ? (
        <p role="alert">Unable to load pull requests.</p>
      ) : !listed.length ? (
        <EmptyState title={nothing[view][0]} description={nothing[view][1]} />
      ) : (
        <section className="pulls" aria-label="Pull requests">
          {listed.map((p) => (
            <PullRow
              key={p.number}
              project={project}
              pull={p}
              now={now}
              open={p.number === opened}
              toggle={() => go({ pull: p.number === opened ? null : p.number })}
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
  toggle,
}: {
  project: Project;
  pull: Pull;
  now: number;
  open: boolean;
  toggle: () => void;
}) {
  const navigate = useNavigate();
  const row = useRef<HTMLElement>(null);
  const [linked] = useState(open);
  useEffect(() => {
    // Opened by a link from a run.
    if (linked) row.current?.scrollIntoView?.({ block: "nearest" });
  }, [linked]);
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
    <article ref={row} data-pull={state} data-draft={p.draft || undefined}>
      <Icon size={19} aria-hidden="true" />
      <div className="pull-main">
        <h2>
          <button aria-expanded={open} onClick={toggle}>
            {p.title}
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
      {open && (
        <div className="pull-more">
          {runs.length > 0 && (
            <ul>
              {runs.map((r) => (
                <li key={r.id}>
                  <Link to={address(r.id)}>
                    <Dot status={r.status} />
                    <strong>{r.workflow}</strong>
                    <code>{r.sha.slice(0, 8)}</code>
                    <Badge status={r.status} />
                    <span>{duration((r.completed ?? now) - r.created)}</span>
                    <When at={r.created} />
                    <ChevronRight size={16} />
                  </Link>
                </li>
              ))}
            </ul>
          )}
          <dl>
            <dt>Head SHA</dt>
            <dd>{p.head_sha}</dd>
            <dt>Base SHA</dt>
            <dd>{p.base_sha}</dd>
          </dl>
        </div>
      )}
    </article>
  );
}
