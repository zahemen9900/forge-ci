import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  Box,
  Check,
  Copy,
  ExternalLink,
  GitPullRequest,
  RefreshCw,
  SquareTerminal,
} from "lucide-react";
import {
  failures,
  jobStatus,
  useAction,
  useRead,
  type ActionsJob,
  type ActionsView,
  type Scope,
} from "../../api/ci";
import {
  useProjects,
  useSession,
  type Project,
  type Pull,
} from "../../api/github";
import { EmptyState } from "../../components/EmptyState";
import { Loading } from "../../components/Loading";
import { Badge } from "../../components/ProjectPage";
import { RepoList } from "../../components/RepoList";
import { duration, elapsed, useNow } from "../runs/timing";
import { BRANCH, setupPrompt, type Options } from "./prompt";
import "../../styles/ci.css";
import "../../styles/setup.css";

export function NewProjectPage() {
  const session = useSession();
  const user = session.data;
  return (
    <div className="ci setup">
      <h1>Run CI on a new project</h1>
      {session.isPending ? (
        <Loading>Checking session…</Loading>
      ) : session.isError ? (
        <p role="alert">Unable to verify access. Check your connection.</p>
      ) : user?.login && user.cache_id && user.csrf ? (
        <Setup key={user.cache_id} cacheId={user.cache_id} csrf={user.csrf} />
      ) : (
        <EmptyState
          title="No repositories connected"
          description="Run forge github on your computer to connect GitHub first."
        />
      )}
    </div>
  );
}

function Setup({ cacheId, csrf }: Omit<Scope, "project">) {
  const [params, setParams] = useSearchParams();
  const projects = useProjects(cacheId);
  if (projects.isPending) return <Loading>Loading repositories…</Loading>;
  if (projects.isError)
    return (
      <p role="alert">Repository access unavailable. Refresh your session.</p>
    );
  const requested = params.get("repo");
  const repo = projects.data.find((p) => String(p.id) === requested);
  function choose(project: Project) {
    const next = new URLSearchParams(params);
    next.set("repo", String(project.id));
    setParams(next, { replace: true });
  }
  return (
    <div className="setup-grid">
      <section className="setup-repos">
        <h2>Choose a repository</h2>
        <RepoList
          repos={[...projects.data].sort(
            (a, b) => Number(a.has_runs) - Number(b.has_runs),
          )}
          row={(p) => (
            <button aria-pressed={p === repo} onClick={() => choose(p)}>
              <Box size={16} />
              <span>{p.name}</span>
              {p.has_runs && <small>CI has run</small>}
            </button>
          )}
        />
        <p>
          Missing one? Run <code>forge github</code> on your computer to connect
          it.
        </p>
      </section>
      {repo ? (
        <Guide key={repo.id} project={repo} cacheId={cacheId} csrf={csrf} />
      ) : requested ? (
        <p role="alert">
          That repository is not connected. Choose one from the list.
        </p>
      ) : (
        <EmptyState
          title="No repository selected"
          description="Choose one to get a prompt that your coding agent can use to set it up."
        />
      )}
    </div>
  );
}

function Guide(scope: Scope) {
  const { project } = scope;
  const [options, setOptions] = useState<Options>({
    mode: "move",
    push: true,
    manual: false,
    notes: "",
  });
  const actions = useRead<ActionsView>(
    scope,
    "projects/" + project.id + "/actions",
  );
  if (actions.isPending)
    return (
      <section>
        <Loading>Checking {project.name}…</Loading>
      </section>
    );
  if (actions.isError)
    return <p role="alert">Unable to check this repository. Try again soon.</p>;
  const { enabled, failure, runs_on, jobs } = actions.data;
  if (!enabled)
    return (
      <p role="alert">
        This server does not run GitHub Actions jobs yet. Run{" "}
        <code>forge setup</code> on your computer first.
      </p>
    );
  // A rate limit or an outage passes. These two need the user to act first.
  if (failure === "public_repository" || failure === "access_denied")
    return <p role="alert">{failures[failure]}</p>;
  function change(changes: Partial<Options>) {
    setOptions({ ...options, ...changes });
  }
  return (
    <div className="setup-steps">
      <section>
        <h2>{project.name}</h2>
        {project.has_runs && (
          <p>
            CI has already run here.{" "}
            <Link to={"/runs?project=" + project.id}>View its runs</Link>
          </p>
        )}
        <fieldset>
          <legend>What should change?</legend>
          <label>
            <input
              type="radio"
              name="mode"
              checked={options.mode === "move"}
              onChange={() => change({ mode: "move" })}
            />
            <span>
              Move existing checks to Forge CI
              <small>Creates a workflow if the repository has none.</small>
            </span>
          </label>
          <label>
            <input
              type="radio"
              name="mode"
              checked={options.mode === "new"}
              onChange={() => change({ mode: "new" })}
            />
            <span>
              Add a separate workflow
              <small>Existing workflows stay as they are.</small>
            </span>
          </label>
        </fieldset>
        {options.mode === "new" && (
          <fieldset>
            <legend>When should it run, besides pull requests?</legend>
            <label>
              <input
                type="checkbox"
                checked={options.push}
                onChange={(e) => change({ push: e.target.checked })}
              />
              <span>After a push to the default branch</span>
            </label>
            <label>
              <input
                type="checkbox"
                checked={options.manual}
                onChange={(e) => change({ manual: e.target.checked })}
              />
              <span>When someone starts it by hand on GitHub</span>
            </label>
          </fieldset>
        )}
        <label className="notes">
          Extra instructions (optional)
          <textarea
            rows={2}
            maxLength={2000}
            placeholder="For example: skip the end-to-end tests"
            value={options.notes}
            onChange={(e) => change({ notes: e.target.value })}
          />
        </label>
      </section>
      <Prompt text={setupPrompt(project.name, runs_on, options)} />
      <Progress scope={scope} jobs={jobs.filter((j) => j.branch === BRANCH)} />
    </div>
  );
}

function Prompt({ text }: { text: string }) {
  // Remember what was copied, so a later change asks for a new copy.
  const [copied, setCopied] = useState("");
  const [failed, setFailed] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(text);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }
  const done = copied === text;
  return (
    <section>
      <div className="spread">
        <h2>Give this to your coding agent</h2>
        <button className="primary" onClick={copy}>
          {done ? <Check size={15} /> : <Copy size={15} />}
          {done ? "Copied" : "Copy prompt"}
        </button>
      </div>
      <p role={failed ? "alert" : undefined}>
        {failed
          ? "Your browser blocked copying. Select the text below instead."
          : "Paste it into Claude Code, Codex, OpenCode or a similar tool on your computer. It opens a pull request and does not merge it."}
      </p>
      <pre aria-label="Setup prompt" tabIndex={0}>
        {text}
      </pre>
    </section>
  );
}

function Progress({ scope, jobs }: { scope: Scope; jobs: ActionsJob[] }) {
  const { project } = scope;
  const root = "projects/" + project.id;
  const pulls = useRead<Pull[]>(scope, root + "/pulls?limit=100");
  const sync = useAction(scope);
  const pull = pulls.data?.find((p) => p.ref === BRANCH && !p.fork);
  // Jobs are newest first. Show the newest commit and the last try of each job.
  const latest = jobs.filter(
    (job, i) =>
      job.sha === jobs[0].sha &&
      jobs.findIndex(
        (j) =>
          j.sha === job.sha &&
          j.name === job.name &&
          j.workflow === job.workflow,
      ) === i,
  );
  const now = useNow(latest.some((j) => jobStatus(j) === "running"));
  const canSync = project.role !== "viewer";
  // Pull requests refresh every five minutes, but a job shows that one is there.
  const early = canSync && !pull && pulls.isSuccess && jobs.length > 0;
  const asked = useRef(false);
  const { mutate } = sync;
  useEffect(() => {
    if (!early || asked.current) return;
    asked.current = true;
    mutate({ path: root + "/sync" });
  }, [early, mutate, root]);
  return (
    <section className="progress">
      <div className="spread">
        <h2>Progress</h2>
        {canSync && !pull && (
          <button
            disabled={sync.isPending}
            onClick={() => mutate({ path: root + "/sync" })}
          >
            <RefreshCw size={15} />
            Check now
          </button>
        )}
      </div>
      {sync.isError && (
        <p role="alert">Could not check GitHub. Try again in a moment.</p>
      )}
      <div className="stage">
        <GitPullRequest size={18} />
        <div>
          <h3>Pull request</h3>
          {pull ? (
            <a
              href={
                "https://github.com/" + project.name + "/pull/" + pull.number
              }
              target="_blank"
              rel="noreferrer"
            >
              #{pull.number} {pull.title} <ExternalLink size={14} />
            </a>
          ) : (
            <p>
              No open pull request from <code>{BRANCH}</code>.{" "}
              {jobs.length > 0
                ? "It may be merged or closed."
                : "It appears here after your agent opens it."}
            </p>
          )}
          {pull && <p>Review it, then merge or close it on GitHub.</p>}
        </div>
      </div>
      <div className="stage">
        <SquareTerminal size={18} />
        <div>
          <h3>Build</h3>
          {latest.length ? (
            <ul>
              {latest.map((job) => {
                const time = elapsed(job, now);
                return (
                  <li key={job.id}>
                    <Link to={"/runs?project=" + project.id + "&job=" + job.id}>
                      {job.name}
                    </Link>
                    <Badge status={jobStatus(job)} />
                    <code>{time === null ? "—" : duration(time)}</code>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p>Jobs and their duration appear here when they start.</p>
          )}
        </div>
      </div>
    </section>
  );
}
