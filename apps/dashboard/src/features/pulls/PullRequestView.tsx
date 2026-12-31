import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  AlertCircle,
  ArrowLeft,
  Bot,
  Check,
  CheckCircle2,
  ChevronRight,
  Clock,
  Copy,
  EyeOff,
  ExternalLink,
  FileDiff,
  GitBranch,
  GitCommitHorizontal,
  GitMerge,
  GitPullRequest,
  GitPullRequestClosed,
  GitPullRequestDraft,
  MessageSquare,
  MessageSquareText,
  RefreshCw,
  Search,
  Server,
  ShieldCheck,
  SquareTerminal,
  Tag,
  Users,
  XCircle,
} from "lucide-react";
import {
  api,
  CACHE_GC_TIME,
  PR_DETAIL_GC_TIME,
  pullDetailKey,
  pullDetailStaleTime,
  type Project,
  type Pull,
  type PullComment,
  type PullDetail,
  type PullJob,
  type PullReview,
} from "../../api/github";
import { jobStatus, statusName } from "../../api/ci";
import { Badge } from "../../components/ProjectPage";
import { Loading } from "../../components/Loading";
import { runStatus } from "../runs/graph";
import { HistoryStrip } from "../runs/HistoryStrip";
import { Commit, Dot, When } from "../runs/JobActivity";
import { duration, useNow } from "../runs/timing";
import { DiffViewer, InlineThreadCard } from "./DiffViewer";
import { Markdown } from "./Markdown";
import {
  countTasks,
  groupReviewThreads,
  statBlocks,
  type ReviewThread,
} from "./diff";

const TABS = [
  ["overview", "Overview"],
  ["commits", "Commits"],
  ["checks", "Checks & CI"],
  ["files", "Files changed"],
] as const;
type Tab = (typeof TABS)[number][0];

type TimelineFilter = "all" | "comments" | "reviews" | "threads";

type TimelineItem =
  | { kind: "comment"; at: number; id: string; comment: PullComment }
  | {
      kind: "review";
      at: number;
      id: string;
      review: PullReview;
      threads: ReviewThread[];
    }
  | { kind: "thread"; at: number; id: string; thread: ReviewThread };

function fallbackDetail(project: Project, seed: Pull): PullDetail {
  return {
    number: seed.number,
    title: seed.title,
    body: "",
    author: seed.author,
    state: seed.state ?? "open",
    draft: seed.draft,
    head_sha: seed.head_sha,
    base_sha: seed.base_sha,
    ref: seed.ref,
    base_ref: "",
    fork: seed.fork,
    created: null,
    updated: null,
    closed: seed.closed ?? null,
    merged: seed.merged ?? null,
    merged_by: null,
    mergeable_state: null,
    labels: [],
    assignees: [],
    requested_reviewers: [],
    additions: 0,
    deletions: 0,
    changed_files: 0,
    commits_count: 0,
    url: `https://github.com/${project.name}/pull/${seed.number}`,
    simulated_lanes: seed.simulated_lanes ?? [],
    runs: seed.runs ?? [],
    jobs: [],
    commits: [],
    commits_truncated: false,
    files: [],
    files_truncated: false,
    comments: [],
    comments_truncated: false,
    reviews: [],
    review_comments: [],
    review_comments_truncated: false,
    github_available: false,
    github_error: "unavailable",
  };
}

const GITHUB_ERROR_COPY: Record<string, string> = {
  rate_limited:
    "GitHub rate-limited live reads right now. Showing synced Forge CI data — try refreshing shortly.",
  access_denied:
    "GitHub refused live pull request details. Check that the Forge CI GitHub App still has Pull requests: Read access.",
  unavailable:
    "Live GitHub details are unavailable in this mode. Showing synced Forge CI metadata and CI runs.",
  provider_error:
    "Could not reach GitHub for live diffs and comments. Showing synced Forge CI data.",
};

function isBot(author: string) {
  return author.endsWith("[bot]");
}

function reviewVerdict(state: string): {
  label: string;
  tone: "ok" | "bad" | "neutral";
} {
  switch (state) {
    case "APPROVED":
      return { label: "Approved", tone: "ok" };
    case "CHANGES_REQUESTED":
      return { label: "Changes requested", tone: "bad" };
    case "DISMISSED":
      return { label: "Dismissed", tone: "neutral" };
    default:
      return { label: "Commented", tone: "neutral" };
  }
}

export function PullRequestView({
  project,
  cacheId,
  number,
  seed,
  back,
}: {
  project: Project;
  cacheId: string;
  number: number;
  seed?: Pull;
  back: () => void;
}) {
  const cache = useQueryClient();
  const [params, setParams] = useSearchParams();
  const tab = TABS.find(([id]) => id === params.get("tab"))?.[0] ?? "overview";
  const [focusFile, setFocusFile] = useState<string | null>(null);
  const [copiedRef, setCopiedRef] = useState(false);

  const queryKey = pullDetailKey(cacheId, project.id, number);
  const detailQuery = useQuery({
    queryKey,
    queryFn: () =>
      api<PullDetail>(`projects/${project.id}/pulls/${number}/detail`),
    retry: false,
    staleTime: (query) => pullDetailStaleTime(query.state.data),
    gcTime: PR_DETAIL_GC_TIME,
    refetchInterval: (query) =>
      query.state.data?.state === "closed" ? false : 60_000,
  });

  // Explicit Refresh bypasses both client staleTime and server TTL cache.
  const forceRefresh = useMutation({
    mutationFn: () =>
      api<PullDetail>(
        `projects/${project.id}/pulls/${number}/detail?refresh=1`,
      ),
    onSuccess: (fresh) => {
      cache.setQueryData(queryKey, fresh);
    },
  });

  // Fallback to the summary endpoint if an older API doesn't expose /detail.
  const summaryFallback = useQuery({
    queryKey: ["private", cacheId, project.id, "pull-summary", number],
    queryFn: () => api<Pull>(`projects/${project.id}/pulls/${number}`),
    enabled: detailQuery.isError && !seed,
    retry: false,
    staleTime: 60_000,
    gcTime: CACHE_GC_TIME,
  });

  const detail: PullDetail | undefined =
    detailQuery.data ??
    (detailQuery.isError && (seed || summaryFallback.data)
      ? fallbackDetail(project, (seed ?? summaryFallback.data)!)
      : seed
        ? fallbackDetail(project, seed)
        : undefined);

  const loadingLive = detailQuery.isPending;

  const runs = useMemo(
    () =>
      (detail?.runs ?? []).map((r) => ({
        ...r,
        status: runStatus(r.states),
      })),
    [detail?.runs],
  );

  const now = useNow(
    runs.some((r) => r.completed === null) ||
      (detail?.jobs ?? []).some((j) => j.completed === null),
  );

  const threads = useMemo(
    () => groupReviewThreads(detail?.review_comments ?? []),
    [detail?.review_comments],
  );

  function switchTab(next: Tab) {
    const updated = new URLSearchParams(params);
    updated.set("project", String(project.id));
    if (next === "overview") updated.delete("tab");
    else updated.set("tab", next);
    setParams(updated, { replace: true });
  }

  function jumpToDiff(path: string) {
    setFocusFile(path);
    switchTab("files");
  }

  if (!detail) {
    if (detailQuery.isPending || summaryFallback.isPending) {
      return (
        <div className="pr-detail">
          <div className="pr-nav">
            <button onClick={back}>
              <ArrowLeft size={15} />
              Pull requests
            </button>
          </div>
          <Loading>Loading pull request #{number}…</Loading>
        </div>
      );
    }
    return (
      <div className="pr-detail">
        <div className="pr-nav">
          <button onClick={back}>
            <ArrowLeft size={15} />
            Pull requests
          </button>
        </div>
        <p role="alert">Pull request #{number} could not be loaded.</p>
      </div>
    );
  }

  const prState = detail.merged ? "merged" : detail.state;
  const StateIcon = {
    merged: GitMerge,
    closed: GitPullRequestClosed,
    open: detail.draft ? GitPullRequestDraft : GitPullRequest,
  }[prState];

  const reviewIds = new Set(detail.reviews.map((r) => r.id));
  const attachedReviewIds = new Set(
    threads
      .map((t) => t.reviewId)
      .filter((id): id is number => id !== null && reviewIds.has(id)),
  );
  const discussionCount =
    detail.comments.length +
    detail.reviews.filter(
      (r) =>
        r.body.trim() ||
        r.state !== "COMMENTED" ||
        attachedReviewIds.has(r.id),
    ).length +
    threads.filter((t) => !t.reviewId || !reviewIds.has(t.reviewId)).length;
  const filesCount = detail.changed_files || detail.files.length;
  const commitsCount = detail.commits_count || detail.commits.length;
  const latestRun = runs[0];

  function copyBranch() {
    navigator.clipboard?.writeText(detail!.ref).catch(() => {});
    setCopiedRef(true);
    window.setTimeout(() => setCopiedRef(false), 1500);
  }

  return (
    <div className="pr-detail" data-pull={prState} data-draft={detail.draft || undefined}>
      <div className="pr-nav">
        <button onClick={back}>
          <ArrowLeft size={15} />
          Pull requests
        </button>
        <div className="pr-nav-actions">
          <button
            disabled={detailQuery.isFetching || forceRefresh.isPending}
            onClick={() => forceRefresh.mutate()}
          >
            <RefreshCw
              size={14}
              className={
                detailQuery.isFetching || forceRefresh.isPending
                  ? "spin"
                  : undefined
              }
            />
            Refresh
          </button>
          <a href={detail.url} target="_blank" rel="noreferrer">
            View on GitHub <ExternalLink size={14} />
          </a>
        </div>
      </div>

      <header className="pr-hero">
        <div className="pr-title-row">
          <h1>
            {detail.title} <span className="pr-num">#{detail.number}</span>
          </h1>
        </div>

        <div className="pr-meta-row">
          <span
            className="pr-state-pill"
            data-pull={prState}
            data-draft={detail.draft || undefined}
          >
            <StateIcon size={15} aria-hidden="true" />
            {statusName(prState)}
            {prState === "open" && detail.draft && " draft"}
          </span>

          <span className="pr-author">
            <span className="mini-avatar" aria-hidden="true">
              {detail.author.slice(0, 2).toUpperCase()}
            </span>
            <strong>@{detail.author}</strong>
          </span>

          <span className="pr-branch-flow">
            {detail.base_ref && (
              <>
                <code>{detail.base_ref}</code>
                <span className="branch-arrow" aria-hidden="true">
                  ←
                </span>
              </>
            )}
            <code className="with-icon">
              <GitBranch size={12} />
              {detail.ref}
            </code>
            <button
              className="icon-ghost"
              onClick={copyBranch}
              title="Copy head branch name"
              aria-label="Copy head branch name"
            >
              {copiedRef ? <Check size={12} /> : <Copy size={12} />}
            </button>
            {detail.fork && <span className="pill-muted">Fork</span>}
          </span>

          {detail.merged ? (
            <span className="pr-time">
              Merged{detail.merged_by ? ` by @${detail.merged_by}` : ""}{" "}
              <When at={detail.merged} />
            </span>
          ) : detail.closed ? (
            <span className="pr-time">
              Closed <When at={detail.closed} />
            </span>
          ) : detail.created ? (
            <span className="pr-time">
              Opened <When at={detail.created} />
            </span>
          ) : null}

          {(detail.additions > 0 || detail.deletions > 0 || filesCount > 0) && (
            <span className="pr-diff-pill">
              <span className="stat-add">+{detail.additions.toLocaleString()}</span>
              <span className="stat-del">−{detail.deletions.toLocaleString()}</span>
              <span className="pr-diff-files">
                · {filesCount} {filesCount === 1 ? "file" : "files"}
              </span>
            </span>
          )}
        </div>

        {detail.labels.length > 0 && (
          <div className="pr-labels" aria-label="Labels">
            {detail.labels.map((lb) => (
              <span
                key={lb.name}
                className="pr-label"
                style={{ ["--label-color" as string]: "#" + lb.color }}
              >
                <i aria-hidden="true" />
                {lb.name}
              </span>
            ))}
          </div>
        )}
      </header>

      {forceRefresh.isError && (
        <p role="alert">
          Could not refresh pull request details. Showing cached data.
        </p>
      )}

      {!loadingLive && !detail.github_available && (
        <div className="pr-notice warn" role="status">
          <AlertCircle size={16} />
          <span>
            {GITHUB_ERROR_COPY[detail.github_error ?? "unavailable"] ??
              GITHUB_ERROR_COPY.provider_error}
          </span>
        </div>
      )}

      <div className="pr-tabs" role="tablist" aria-label="Pull request sections">
        {TABS.map(([id, label]) => {
          const count =
            id === "overview"
              ? discussionCount
              : id === "commits"
                ? commitsCount
                : id === "checks"
                  ? runs.length
                  : filesCount;
          return (
            <button
              key={id}
              role="tab"
              aria-selected={tab === id}
              onClick={() => switchTab(id)}
            >
              {id === "overview" && <MessageSquareText size={15} />}
              {id === "commits" && <GitCommitHorizontal size={15} />}
              {id === "checks" &&
                (latestRun ? (
                  <Dot status={latestRun.status} />
                ) : (
                  <SquareTerminal size={15} />
                ))}
              {id === "files" && <FileDiff size={15} />}
              <span>{label}</span>
              {count > 0 && <small className="tab-count">{count}</small>}
            </button>
          );
        })}
      </div>

      {loadingLive && !detailQuery.data && (
        <div className="pr-loading-bar" role="status">
          <RefreshCw size={14} className="spin" />
          <span>Loading live commits, file diffs, and comments from GitHub…</span>
        </div>
      )}

      {tab === "overview" && (
        <OverviewTab
          project={project}
          detail={detail}
          runs={runs}
          threads={threads}
          now={now}
          onOpenChecks={() => switchTab("checks")}
          onOpenFiles={() => switchTab("files")}
          onJumpToDiff={jumpToDiff}
        />
      )}

      {tab === "commits" && (
        <CommitsTab
          commits={detail.commits}
          truncated={detail.commits_truncated}
          prUrl={detail.url}
          githubAvailable={detail.github_available}
        />
      )}

      {tab === "checks" && (
        <ChecksTab
          project={project}
          detail={detail}
          runs={runs}
          now={now}
        />
      )}

      {tab === "files" && (
        <DiffViewer
          files={detail.files}
          filesTruncated={detail.files_truncated}
          threads={threads}
          prUrl={detail.url}
          focusFile={focusFile}
          onClearFocus={() => setFocusFile(null)}
        />
      )}
    </div>
  );
}

function OverviewTab({
  project,
  detail,
  runs,
  threads,
  now,
  onOpenChecks,
  onOpenFiles,
  onJumpToDiff,
}: {
  project: Project;
  detail: PullDetail;
  runs: (PullDetail["runs"][number] & { status: string })[];
  threads: ReviewThread[];
  now: number;
  onOpenChecks: () => void;
  onOpenFiles: () => void;
  onJumpToDiff: (path: string) => void;
}) {
  const navigate = useNavigate();
  const [timelineFilter, setTimelineFilter] = useState<TimelineFilter>("all");
  const [hideBots, setHideBots] = useState(false);
  const [hideOutdated, setHideOutdated] = useState(false);
  const tasks = useMemo(() => countTasks(detail.body), [detail.body]);

  // Build unified chronological timeline of comments, reviews (with their threads), and standalone threads.
  const timeline = useMemo<TimelineItem[]>(() => {
    const threadsByReview = new Map<number, ReviewThread[]>();
    const standalone: ReviewThread[] = [];
    const reviewIds = new Set(detail.reviews.map((r) => r.id));

    for (const thread of threads) {
      if (thread.reviewId && reviewIds.has(thread.reviewId)) {
        const list = threadsByReview.get(thread.reviewId) ?? [];
        list.push(thread);
        threadsByReview.set(thread.reviewId, list);
      } else {
        standalone.push(thread);
      }
    }

    const items: TimelineItem[] = [];
    for (const comment of detail.comments) {
      items.push({
        kind: "comment",
        at: comment.created,
        id: "c-" + comment.id,
        comment,
      });
    }
    for (const review of detail.reviews) {
      const attached = threadsByReview.get(review.id) ?? [];
      // Skip empty COMMENTED reviews that have no attached threads.
      if (
        review.state === "COMMENTED" &&
        !review.body.trim() &&
        !attached.length
      ) {
        continue;
      }
      items.push({
        kind: "review",
        at: review.submitted ?? attached[0]?.comments[0]?.created ?? 0,
        id: "r-" + review.id,
        review,
        threads: attached,
      });
    }
    for (const thread of standalone) {
      items.push({
        kind: "thread",
        at: thread.comments[0]?.created ?? 0,
        id: "t-" + thread.id,
        thread,
      });
    }

    items.sort((a, b) => a.at - b.at);
    return items;
  }, [detail.comments, detail.reviews, threads]);

  const botCount = useMemo(
    () =>
      timeline.filter((item) =>
        item.kind === "comment"
          ? isBot(item.comment.author)
          : item.kind === "review"
            ? isBot(item.review.author)
            : isBot(item.thread.comments[0]?.author ?? ""),
      ).length,
    [timeline],
  );

  const outdatedCount = useMemo(
    () => threads.filter((t) => t.outdated).length,
    [threads],
  );

  const visibleTimeline = useMemo(() => {
    const out: TimelineItem[] = [];
    for (const item of timeline) {
      if (timelineFilter === "comments" && item.kind !== "comment") continue;
      if (timelineFilter === "reviews" && item.kind !== "review") continue;
      if (
        timelineFilter === "threads" &&
        item.kind !== "thread" &&
        !(item.kind === "review" && item.threads.length > 0)
      ) {
        continue;
      }

      if (item.kind === "comment") {
        if (hideBots && isBot(item.comment.author)) continue;
        out.push(item);
        continue;
      }

      if (item.kind === "thread") {
        if (hideOutdated && item.thread.outdated) continue;
        if (hideBots && isBot(item.thread.comments[0]?.author ?? "")) continue;
        out.push(item);
        continue;
      }

      if (hideBots && isBot(item.review.author)) continue;
      const keptThreads = hideOutdated
        ? item.threads.filter((t) => !t.outdated)
        : item.threads;
      if (
        hideOutdated &&
        item.threads.length > 0 &&
        keptThreads.length === 0 &&
        !item.review.body.trim() &&
        item.review.state === "COMMENTED"
      ) {
        continue;
      }
      if (timelineFilter === "threads" && keptThreads.length === 0) continue;
      out.push(
        keptThreads === item.threads
          ? item
          : { ...item, threads: keptThreads },
      );
    }
    return out;
  }, [timeline, timelineFilter, hideBots, hideOutdated]);

  // Deduplicated latest review verdict per reviewer.
  const reviewers = useMemo(() => {
    const latest = new Map<string, PullReview>();
    for (const review of detail.reviews) {
      if (review.author === detail.author && review.state === "COMMENTED")
        continue;
      const prev = latest.get(review.author);
      if (
        !prev ||
        review.state === "APPROVED" ||
        review.state === "CHANGES_REQUESTED" ||
        (prev.state === "COMMENTED" &&
          (review.submitted ?? 0) >= (prev.submitted ?? 0))
      ) {
        latest.set(review.author, review);
      }
    }
    return [...latest.values()];
  }, [detail.reviews, detail.author]);

  const latestRun = runs[0];
  const latestRunJobs = useMemo(
    () =>
      latestRun
        ? detail.jobs.filter((j) => j.run_id === latestRun.id)
        : [],
    [detail.jobs, latestRun],
  );
  const blocks = statBlocks(detail.additions, detail.deletions);

  return (
    <div className="pr-overview-grid">
      <div className="pr-main-col">
        <section className="pr-card pr-description" aria-label="Pull request description">
          <header className="pr-card-head">
            <span className="mini-avatar" aria-hidden="true">
              {detail.author.slice(0, 2).toUpperCase()}
            </span>
            <strong>@{detail.author}</strong>
            <span className="pr-card-sub">
              {detail.created ? (
                <>
                  opened <When at={detail.created} />
                </>
              ) : (
                "author"
              )}
            </span>
            {tasks.total > 0 && (
              <span className="task-summary">
                <CheckCircle2 size={13} />
                {tasks.done} of {tasks.total} tasks
              </span>
            )}
          </header>
          <div className="pr-card-body">
            {detail.body.trim() ? (
              <Markdown text={detail.body} />
            ) : (
              <p className="muted-empty">No description provided.</p>
            )}
          </div>
        </section>

        {(runs.length > 0 || detail.simulated_lanes.length > 0) && (
          <section className="pr-card pr-ci-card" aria-label="CI checks summary">
            <header className="pr-card-head spread">
              <div className="row">
                <SquareTerminal size={17} />
                <h2>Forge CI checks</h2>
                {latestRun && <Badge status={latestRun.status} />}
              </div>
              <button className="link-btn" onClick={onOpenChecks}>
                All checks ({runs.length}) <ChevronRight size={14} />
              </button>
            </header>
            <div className="pr-card-body">
              {latestRun && (
                <div className="pr-ci-summary">
                  <div className="pr-ci-latest">
                    <Dot status={latestRun.status} />
                    <div>
                      <strong>{latestRun.workflow}</strong>
                      <small>
                        <code>{latestRun.sha.slice(0, 8)}</code> ·{" "}
                        {duration(
                          Math.max(
                            0,
                            (latestRun.completed ?? now) - latestRun.created,
                          ),
                        )}{" "}
                        · <When at={latestRun.created} />
                      </small>
                    </div>
                    <Link
                      className="pr-open-run"
                      to={`/runs?project=${project.id}&actions=${latestRun.id}`}
                    >
                      Open run <ChevronRight size={14} />
                    </Link>
                  </div>

                  {runs.length > 1 && (
                    <div className="pr-ci-strip">
                      <HistoryStrip
                        title={`CI runs of #${detail.number}`}
                        runs={runs}
                        now={now}
                        action="Open this run"
                        choose={(id) =>
                          navigate(`/runs?project=${project.id}&actions=${id}`)
                        }
                      />
                    </div>
                  )}

                  {latestRunJobs.length > 0 && (
                    <ul className="pr-job-list">
                      {latestRunJobs.map((job) => {
                        const st = jobStatus(job);
                        return (
                          <li key={job.id}>
                            <Link
                              to={`/runs?project=${project.id}&actions=${job.run_id}&job=${job.id}`}
                            >
                              <Dot status={st} />
                              <strong>{job.name}</strong>
                              {job.worker && (
                                <span className="worker-chip">
                                  <Server size={12} />
                                  {job.worker}
                                </span>
                              )}
                              <Badge status={st} />
                              <span className="job-time">
                                {job.started
                                  ? duration(
                                      Math.max(
                                        0,
                                        (job.completed ?? now) - job.started,
                                      ),
                                    )
                                  : "—"}
                              </span>
                              <ChevronRight size={14} />
                            </Link>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </div>
              )}

              {detail.simulated_lanes.length > 0 && (
                <p className="pr-lanes">
                  Simulated preview lanes: {detail.simulated_lanes.join(", ")}
                </p>
              )}
            </div>
          </section>
        )}

        <section className="pr-timeline-section" aria-label="Activity and comments">
          <div className="pr-timeline-head">
            <h2>
              <MessageSquare size={18} />
              Discussion & reviews
              <small>{timeline.length}</small>
            </h2>
            {timeline.length > 0 && (
              <div className="pr-timeline-controls">
                {outdatedCount > 0 && (
                  <button
                    className="diff-tool-btn"
                    aria-pressed={hideOutdated}
                    onClick={() => setHideOutdated((v) => !v)}
                  >
                    <EyeOff size={14} />
                    <span>Hide outdated ({outdatedCount})</span>
                  </button>
                )}
                {botCount > 0 && (
                  <button
                    className="diff-tool-btn"
                    aria-pressed={hideBots}
                    onClick={() => setHideBots((v) => !v)}
                  >
                    <Bot size={14} />
                    <span>Hide bots ({botCount})</span>
                  </button>
                )}
                <div
                  className="segments diff-segments"
                  role="group"
                  aria-label="Filter timeline"
                >
                  {(
                    [
                      ["all", "All"],
                      ["comments", "Comments"],
                      ["reviews", "Reviews"],
                      ["threads", "Code threads"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      aria-pressed={timelineFilter === id}
                      onClick={() => setTimelineFilter(id)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>

          {!visibleTimeline.length ? (
            <div className="empty pr-empty-compact">
              <MessageSquare />
              <h3>
                {timeline.length === 0
                  ? "No comments or reviews yet"
                  : "No matching activity"}
              </h3>
              <p>
                {timeline.length === 0
                  ? "Comments, code reviews, and inline diff threads left on GitHub will appear here."
                  : "Try clearing your discussion filters to see the rest of the activity."}
              </p>
              {timeline.length > 0 && (
                <button
                  onClick={() => {
                    setTimelineFilter("all");
                    setHideBots(false);
                    setHideOutdated(false);
                  }}
                >
                  Reset filters
                </button>
              )}
            </div>
          ) : (
            <div className="pr-timeline">
              {visibleTimeline.map((item) => {
                if (item.kind === "comment") {
                  const c = item.comment;
                  return (
                    <article key={item.id} className="timeline-card">
                      <header className="comment-head">
                        <span className="mini-avatar" aria-hidden="true">
                          {c.author.slice(0, 2).toUpperCase()}
                        </span>
                        <strong>@{c.author}</strong>
                        {isBot(c.author) && (
                          <span className="pill-bot">
                            <Bot size={11} />
                            Bot
                          </span>
                        )}
                        {c.author_association && (
                          <span className="pill-muted">
                            {c.author_association.toLowerCase()}
                          </span>
                        )}
                        <span className="pr-card-sub">
                          commented <When at={c.created} />
                        </span>
                        <a
                          href={c.url}
                          target="_blank"
                          rel="noreferrer"
                          className="comment-ext"
                          aria-label="View comment on GitHub"
                          title="View on GitHub"
                        >
                          <ExternalLink size={13} />
                        </a>
                      </header>
                      <div className="comment-content">
                        <Markdown text={c.body} />
                      </div>
                    </article>
                  );
                }

                if (item.kind === "review") {
                  const r = item.review;
                  const verdict = reviewVerdict(r.state);
                  return (
                    <article
                      key={item.id}
                      className="timeline-card review-card"
                      data-verdict={verdict.tone}
                    >
                      <header className="comment-head">
                        <span className="mini-avatar" aria-hidden="true">
                          {r.author.slice(0, 2).toUpperCase()}
                        </span>
                        <strong>@{r.author}</strong>
                        {isBot(r.author) && (
                          <span className="pill-bot">
                            <Bot size={11} />
                            Bot
                          </span>
                        )}
                        <span className="review-pill" data-tone={verdict.tone}>
                          {verdict.tone === "ok" && <CheckCircle2 size={13} />}
                          {verdict.tone === "bad" && <XCircle size={13} />}
                          {verdict.label}
                        </span>
                        {r.submitted && (
                          <span className="pr-card-sub">
                            <When at={r.submitted} />
                          </span>
                        )}
                        <a
                          href={r.url}
                          target="_blank"
                          rel="noreferrer"
                          className="comment-ext"
                          aria-label="View review on GitHub"
                          title="View on GitHub"
                        >
                          <ExternalLink size={13} />
                        </a>
                      </header>
                      {r.body.trim() && (
                        <div className="comment-content">
                          <Markdown text={r.body} />
                        </div>
                      )}
                      {item.threads.length > 0 && (
                        <div className="review-threads">
                          {item.threads.map((thread) => (
                            <InlineThreadCard
                              key={thread.id}
                              thread={thread}
                              showHunk
                              onJumpToFile={onJumpToDiff}
                            />
                          ))}
                        </div>
                      )}
                    </article>
                  );
                }

                return (
                  <article key={item.id} className="timeline-card">
                    <InlineThreadCard
                      thread={item.thread}
                      showHunk
                      onJumpToFile={onJumpToDiff}
                    />
                  </article>
                );
              })}
            </div>
          )}
        </section>
      </div>

      <aside className="pr-side-col" aria-label="Pull request details">
        <section className="pr-side-card">
          <h3>
            <FileDiff size={15} />
            Changes
          </h3>
          <div className="side-diff-summary">
            <span className="stat-add">+{detail.additions.toLocaleString()}</span>
            <span className="stat-del">−{detail.deletions.toLocaleString()}</span>
            <span className="stat-blocks" aria-hidden="true">
              {blocks.map((b, i) => (
                <i key={i} data-b={b} />
              ))}
            </span>
          </div>
          <dl className="side-kv">
            <div>
              <dt>Files changed</dt>
              <dd>{detail.changed_files || detail.files.length}</dd>
            </div>
            <div>
              <dt>Commits</dt>
              <dd>{detail.commits_count || detail.commits.length}</dd>
            </div>
            <div>
              <dt>Comments</dt>
              <dd>
                {detail.comments.length + detail.review_comments.length}
              </dd>
            </div>
          </dl>
          {detail.files.length > 0 && (
            <button className="side-action" onClick={onOpenFiles}>
              Inspect changed files <ChevronRight size={14} />
            </button>
          )}
        </section>

        <section className="pr-side-card">
          <h3>
            <ShieldCheck size={15} />
            Reviews
          </h3>
          {reviewers.length === 0 && detail.requested_reviewers.length === 0 ? (
            <p className="muted-empty">No reviews yet</p>
          ) : (
            <ul className="side-people">
              {reviewers.map((r) => {
                const v = reviewVerdict(r.state);
                return (
                  <li key={r.author}>
                    <span className="mini-avatar" aria-hidden="true">
                      {r.author.slice(0, 2).toUpperCase()}
                    </span>
                    <strong>@{r.author}</strong>
                    <span className="review-pill" data-tone={v.tone}>
                      {v.label}
                    </span>
                  </li>
                );
              })}
              {detail.requested_reviewers
                .filter((u) => !reviewers.some((r) => r.author === u))
                .map((u) => (
                  <li key={u}>
                    <span className="mini-avatar" aria-hidden="true">
                      {u.slice(0, 2).toUpperCase()}
                    </span>
                    <strong>@{u}</strong>
                    <span className="pill-muted">
                      <Clock size={11} /> Requested
                    </span>
                  </li>
                ))}
            </ul>
          )}
        </section>

        {detail.assignees.length > 0 && (
          <section className="pr-side-card">
            <h3>
              <Users size={15} />
              Assignees
            </h3>
            <ul className="side-people">
              {detail.assignees.map((u) => (
                <li key={u}>
                  <span className="mini-avatar" aria-hidden="true">
                    {u.slice(0, 2).toUpperCase()}
                  </span>
                  <strong>@{u}</strong>
                </li>
              ))}
            </ul>
          </section>
        )}

        {detail.labels.length > 0 && (
          <section className="pr-side-card">
            <h3>
              <Tag size={15} />
              Labels
            </h3>
            <div className="pr-labels">
              {detail.labels.map((lb) => (
                <span
                  key={lb.name}
                  className="pr-label"
                  style={{ ["--label-color" as string]: "#" + lb.color }}
                >
                  <i aria-hidden="true" />
                  {lb.name}
                </span>
              ))}
            </div>
          </section>
        )}

        <section className="pr-side-card">
          <h3>
            <GitCommitHorizontal size={15} />
            Git references
          </h3>
          <dl className="side-shas">
            <dt>Head SHA</dt>
            <dd>
              <Commit sha={detail.head_sha} />
              <code className="full-sha">{detail.head_sha}</code>
            </dd>
            <dt>Base SHA</dt>
            <dd>
              <Commit sha={detail.base_sha} />
              <code className="full-sha">{detail.base_sha}</code>
            </dd>
          </dl>
        </section>
      </aside>
    </div>
  );
}

function CommitsTab({
  commits,
  truncated,
  prUrl,
  githubAvailable,
}: {
  commits: PullDetail["commits"];
  truncated: boolean;
  prUrl: string;
  githubAvailable: boolean;
}) {
  const [search, setSearch] = useState("");
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [copiedSha, setCopiedSha] = useState<string | null>(null);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return commits;
    return commits.filter(
      (c) =>
        c.message.toLowerCase().includes(q) ||
        c.author.toLowerCase().includes(q) ||
        c.sha.toLowerCase().includes(q),
    );
  }, [commits, search]);

  if (!commits.length) {
    return (
      <div className="empty">
        <GitCommitHorizontal />
        <h3>{githubAvailable ? "No commits found" : "Commits unavailable"}</h3>
        <p>
          {githubAvailable
            ? "This pull request has no commits to list."
            : "Live commit history could not be loaded from GitHub."}
        </p>
      </div>
    );
  }

  return (
    <div className="pr-commits">
      {truncated && (
        <div className="pr-notice" role="status">
          <span>Showing the first {commits.length} commits from GitHub.</span>
          <a href={prUrl + "/commits"} target="_blank" rel="noreferrer">
            View all commits on GitHub <ExternalLink size={13} />
          </a>
        </div>
      )}

      {commits.length > 5 && (
        <label className="diff-search commits-search">
          <Search size={15} />
          <input
            type="search"
            aria-label="Filter commits"
            placeholder="Filter commits by message, author, or SHA…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </label>
      )}

      <section className="commits-card" aria-label="Pull request commits">
        <ol className="commit-list">
          {filtered.map((commit) => {
            const [headline, ...rest] = commit.message
              .replace(/\r\n/g, "\n")
              .split("\n");
            const body = rest.join("\n").trim();
            const isOpen = !!expanded[commit.sha];
            return (
              <li key={commit.sha} className="commit-item">
                <div className="commit-dot" aria-hidden="true">
                  <GitCommitHorizontal size={15} />
                </div>
                <div className="commit-main">
                  <div className="commit-top">
                    <strong>{headline || "(no commit message)"}</strong>
                    {body && (
                      <button
                        className="commit-more-btn"
                        aria-expanded={isOpen}
                        onClick={() =>
                          setExpanded((prev) => ({
                            ...prev,
                            [commit.sha]: !prev[commit.sha],
                          }))
                        }
                      >
                        {isOpen ? "Hide details" : "···"}
                      </button>
                    )}
                  </div>
                  <div className="commit-meta">
                    <span className="mini-avatar" aria-hidden="true">
                      {commit.author.slice(0, 2).toUpperCase()}
                    </span>
                    <span>
                      {commit.author_name && commit.author_name !== commit.author
                        ? `${commit.author_name} (@${commit.author})`
                        : `@${commit.author}`}
                    </span>
                    {commit.authored && <When at={commit.authored} />}
                  </div>
                  {body && isOpen && <pre className="commit-body">{body}</pre>}
                </div>
                <div className="commit-actions">
                  <button
                    className="sha-btn"
                    title="Copy full SHA"
                    onClick={() => {
                      navigator.clipboard?.writeText(commit.sha).catch(() => {});
                      setCopiedSha(commit.sha);
                      window.setTimeout(() => setCopiedSha(null), 1500);
                    }}
                  >
                    <code>{commit.sha.slice(0, 8)}</code>
                    {copiedSha === commit.sha ? (
                      <Check size={12} />
                    ) : (
                      <Copy size={12} />
                    )}
                  </button>
                  <a
                    className="icon-link"
                    href={commit.url}
                    target="_blank"
                    rel="noreferrer"
                    aria-label={"View commit " + commit.sha.slice(0, 8) + " on GitHub"}
                    title="View commit on GitHub"
                  >
                    <ExternalLink size={14} />
                  </a>
                </div>
              </li>
            );
          })}
        </ol>
      </section>
    </div>
  );
}

function ChecksTab({
  project,
  detail,
  runs,
  now,
}: {
  project: Project;
  detail: PullDetail;
  runs: (PullDetail["runs"][number] & { status: string })[];
  now: number;
}) {
  const jobsByRun = useMemo(() => {
    const map = new Map<number, PullJob[]>();
    for (const job of detail.jobs) {
      const list = map.get(job.run_id) ?? [];
      list.push(job);
      map.set(job.run_id, list);
    }
    return map;
  }, [detail.jobs]);

  if (!runs.length && !detail.simulated_lanes.length) {
    return (
      <div className="empty">
        <SquareTerminal />
        <h3>No CI runs here yet</h3>
        <p>
          {detail.fork
            ? "Pull requests from forks run on GitHub instead of your private servers."
            : "GitHub Actions workflows triggered by this pull request will appear here."}
        </p>
      </div>
    );
  }

  return (
    <div className="pr-checks">
      {detail.simulated_lanes.length > 0 && (
        <section className="pr-card">
          <div className="pr-card-body">
            <strong>Simulated preview lanes:</strong>{" "}
            {detail.simulated_lanes.join(", ")}
          </div>
        </section>
      )}

      {runs.map((run) => {
        const runJobs = jobsByRun.get(run.id) ?? [];
        const runUrl = `/runs?project=${project.id}&actions=${run.id}`;
        return (
          <section key={run.id} className="pr-card pr-run-card">
            <header className="pr-card-head spread">
              <div className="row">
                <Dot status={run.status} />
                <h3>{run.workflow}</h3>
                <code>#{run.id}</code>
                <code>{run.sha.slice(0, 8)}</code>
                <Badge status={run.status} />
              </div>
              <div className="row">
                <small>
                  {duration(Math.max(0, (run.completed ?? now) - run.created))} ·{" "}
                  <When at={run.created} />
                </small>
                <Link className="pr-open-run" to={runUrl}>
                  Workflow graph <ChevronRight size={14} />
                </Link>
              </div>
            </header>

            {runJobs.length > 0 ? (
              <ul className="pr-job-list">
                {runJobs.map((job) => {
                  const st = jobStatus(job);
                  return (
                    <li key={job.id}>
                      <Link to={`${runUrl}&job=${job.id}`}>
                        <Dot status={st} />
                        <strong>{job.name}</strong>
                        {job.worker && (
                          <span className="worker-chip">
                            <Server size={12} />
                            {job.worker}
                          </span>
                        )}
                        <Badge status={st} />
                        <span className="job-time">
                          {job.started
                            ? duration(
                                Math.max(
                                  0,
                                  (job.completed ?? now) - job.started,
                                ),
                              )
                            : "—"}
                        </span>
                        <ChevronRight size={14} />
                      </Link>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <div className="pr-card-body">
                <Link to={runUrl}>
                  Open run #{run.id} <ChevronRight size={14} />
                </Link>
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
}
