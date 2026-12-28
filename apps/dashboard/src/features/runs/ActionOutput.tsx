import { useMemo, useState } from "react";
import { RefreshCw, Terminal, Download, ChevronRight } from "lucide-react";
import { useRead, type ActionsJob, type Scope } from "../../api/ci";
import { duration } from "./timing";
import { Badge } from "../../components/ProjectPage";

type Step = {
  number: number;
  name: string;
  status: string;
  conclusion: string | null;
  started: number | null;
  completed: number | null;
};
type Output = {
  runner: string | null;
  labels: string[];
  steps: Step[];
  log_state: "pending" | "available" | "unavailable";
  logs: string;
  truncated: boolean;
};
const status = (step: Step) =>
  step.conclusion === "success"
    ? "succeeded"
    : step.conclusion === "failure"
      ? "failed"
      : (step.conclusion ??
        (step.status === "in_progress" ? "running" : step.status));
export function ActionOutput({
  scope,
  job,
}: {
  scope: Scope;
  job: ActionsJob;
}) {
  const [step, setStep] = useState<number | null>(null);
  const [query, setQuery] = useState("");
  const path = "projects/" + scope.project.id + "/actions/" + job.id;
  const result = useRead<Output>(
    scope,
    path + (step == null ? "" : "?step=" + step),
    job.status === "in_progress" ? 15000 : false,
    job.status,
  );
  const data = result.data;
  const text = data?.logs ?? "";
  const matches = useMemo(() => {
    const word = query.trim().toLowerCase();
    if (!word) return text;
    return text
      .split("\n")
      .filter((line) => line.toLowerCase().includes(word))
      .join("\n");
  }, [query, text]);
  function download() {
    const url = URL.createObjectURL(
      new Blob([text], { type: "text/plain;charset=utf-8" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = "job-" + job.id + (step ? "-step-" + step : "") + ".txt";
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function choose(value: number | null) {
    setStep(value);
    setQuery("");
  }
  return (
    <div className="output">
      {data && !result.isError && (
        <>
          <div className="run-meta">
            {job.run_id && <code>Run #{job.run_id}</code>}
            {job.event && <span>{job.event}</span>}
            <span>{data.runner || "Runner unassigned"}</span>
            {data.labels?.map((l) => (
              <code key={l}>{l}</code>
            ))}
          </div>
          {!!data.steps?.length && (
            <div className="step-list">
              <div className="spread">
                <h3>Steps</h3>
                <small>
                  {data.steps.filter((s) => s.status === "completed").length} of{" "}
                  {data.steps.length} complete
                </small>
              </div>
              {data.steps.map((s) => (
                <button
                  key={s.number}
                  aria-pressed={step === s.number}
                  onClick={() => choose(step === s.number ? null : s.number)}
                >
                  <span>{s.name}</span>
                  {s.started && s.completed ? (
                    <code>{duration(s.completed - s.started)}</code>
                  ) : null}
                  <Badge status={status(s)} />
                  <ChevronRight size={14} />
                </button>
              ))}
            </div>
          )}
        </>
      )}
      <div className="log-header">
        <h3>
          <Terminal size={16} />
          {step ? "Step " + step + " logs" : "Job logs"}
        </h3>
        {step !== null && (
          <button onClick={() => choose(null)}>All logs</button>
        )}
        <button
          title="Refresh logs"
          aria-label="Refresh logs"
          disabled={result.isFetching}
          onClick={() => void result.refetch()}
        >
          <RefreshCw size={15} />
        </button>
      </div>
      {result.isError ? (
        <p role="alert">
          Unable to load this job. Refresh or check access on GitHub.
        </p>
      ) : result.isPending ? (
        <p role="status">Loading steps and logs…</p>
      ) : data?.log_state === "available" ? (
        <>
          <div className="output-tools">
            <input
              aria-label="Search job logs"
              type="search"
              placeholder="Search logs"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <button onClick={download} disabled={!text}>
              <Download size={15} />
              Download
            </button>
          </div>
          {data.truncated && (
            <small>
              Showing complete lines from the first 512 KiB. Download includes
              this preview only.
            </small>
          )}
          <pre aria-label="Job log output" tabIndex={0}>
            {matches || (query ? "No matching lines." : "No log output.")}
          </pre>
        </>
      ) : (
        <p className="log-note">
          {data?.log_state === "pending"
            ? "Waiting for GitHub to publish output. Checking every 15 seconds while running."
            : "GitHub hasn’t returned this log. It may be processing or expired."}
        </p>
      )}
    </div>
  );
}
