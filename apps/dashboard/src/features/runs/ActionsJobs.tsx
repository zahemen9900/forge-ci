import { ExternalLink } from "lucide-react";
import { Badge } from "../../components/ProjectPage";
import { stamp, type ActionsJob, type ActionsView } from "../../api/ci";

const failures: Record<string, string> = {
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
function state(job: ActionsJob) {
  if (job.status === "in_progress") return "running";
  if (job.status !== "completed") return job.runnable ? "queued" : "blocked";
  return results[job.conclusion ?? ""] ?? job.conclusion ?? "canceled";
}
function duration(job: ActionsJob) {
  if (!job.started || !job.completed) return "";
  const total = Math.max(0, job.completed - job.started);
  const minutes = Math.floor(total / 60);
  return ` · ${minutes ? minutes + "m " : ""}${total % 60}s`;
}

export function ActionsJobs({ data }: { data: ActionsView }) {
  return (
    <section className="actions-jobs" aria-label="GitHub Actions jobs">
      <h2>GitHub Actions</h2>
      {data.failure && (
        <p role="alert">{failures[data.failure] ?? failures.provider_error}</p>
      )}
      {data.jobs.length ? (
        <ul>
          {data.jobs.map((job) => (
            <li key={job.id}>
              <div>
                <a href={job.url} target="_blank" rel="noreferrer">
                  {job.name}
                  <ExternalLink size={14} aria-hidden="true" />
                  <span className="visually-hidden">Logs on GitHub</span>
                </a>
                <small>
                  {job.workflow} · {job.branch} · {job.sha.slice(0, 8)}
                </small>
                <small>
                  {stamp(job.started ?? job.created)}
                  {duration(job)}
                </small>
                {state(job) === "blocked" && (
                  <small>
                    Not picked up: it comes from a fork or asks for a label this
                    VPS does not have.
                  </small>
                )}
              </div>
              <Badge status={state(job)} />
            </li>
          ))}
        </ul>
      ) : (
        !data.failure && (
          <div className="snippet">
            <p>
              No jobs yet. To run a job on your VPS, change this line in its
              workflow file:
            </p>
            <code>runs-on: [{data.runs_on.join(", ")}]</code>
          </div>
        )
      )}
    </section>
  );
}
