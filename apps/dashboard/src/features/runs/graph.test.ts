import { describe, expect, it } from "vitest";
import type { ActionsJob } from "../../api/ci";
import {
  columns,
  groupRuns,
  jobEstimate,
  links,
  runEstimate,
  stages,
} from "./graph";

let next = 1;
function job(
  name: string,
  created: number,
  completed: number | null,
  changes: Partial<ActionsJob> = {},
): ActionsJob {
  return {
    id: next++,
    run_id: 1,
    event: "push",
    workflow: "Release",
    name,
    branch: "main",
    sha: "c".repeat(40),
    url: "https://github.com/acme/one/actions/runs/1/job/9",
    status: completed === null ? "in_progress" : "completed",
    conclusion: completed === null ? null : "success",
    runnable: true,
    created,
    started: created + 2,
    completed,
    ...changes,
  };
}
// The times of a real release run: version, then checks, then two publish jobs.
const release = (run = 1, at = 0) => [
  job("Version", at, at + 6, { run_id: run }),
  job("Package", at + 6, at + 129, { run_id: run }),
  job("Dashboard", at + 6, at + 79, { run_id: run }),
  job("Static", at + 6, at + 25, { run_id: run }),
  job("PyPI", at + 129, at + 148, { run_id: run }),
  job("GitHub", at + 148, at + 159, { run_id: run }),
];
const names = (jobs: ActionsJob[], job: string) => {
  const needs = links(jobs).get(jobs.find((j) => j.name === job)!.id)!;
  return needs.map((id) => jobs.find((j) => j.id === id)!.name);
};

describe("links", () => {
  it("follows a real release from its times alone", () => {
    const jobs = release();
    expect(names(jobs, "Version")).toEqual([]);
    expect(names(jobs, "Static")).toEqual(["Version"]);
    expect(names(jobs, "PyPI")).toEqual(["Package", "Dashboard", "Static"]);
    expect(names(jobs, "GitHub")).toEqual(["PyPI"]);
  });
  it("ignores skipped jobs and one second of rounding", () => {
    const jobs = [
      job("Build", 0, 51),
      job("Companion", 0, 0, { conclusion: "skipped" }),
      job("Deploy", 50, null),
    ];
    expect(names(jobs, "Deploy")).toEqual(["Build"]);
  });
});

describe("groupRuns", () => {
  it("lists the newest run first with its total time and address", () => {
    const [newer, older] = groupRuns([...release(1), ...release(2, 1000)]);
    expect([newer.id, older.id]).toEqual([2, 1]);
    expect(newer.completed! - newer.created).toBe(159);
    expect(newer.url).toBe("https://github.com/acme/one/actions/runs/1");
  });
  it("replaces a repeated job but keeps matrix jobs that share a name", () => {
    const failed = job("Build", 0, 10, { conclusion: "failure" });
    const again = job("Build", 60, 70);
    expect(groupRuns([failed, again])[0].jobs).toEqual([again]);
    expect(groupRuns([failed, again])[0].status).toBe("succeeded");
    const matrix = [job("Test", 0, 10), job("Test", 0, 12)];
    expect(groupRuns(matrix)[0].jobs).toHaveLength(2);
  });
  it("stays running between two stages that share one runner", () => {
    const queued = { status: "queued", started: null };
    const jobs = [job("Build", 0, 10), job("Deploy", 10, null, queued)];
    expect(groupRuns(jobs)[0]).toMatchObject({
      status: "running",
      completed: null,
    });
  });
});

describe("stages", () => {
  it("shows what comes next, from the last successful run", () => {
    const live = [
      job("Version", 1000, 1006, { run_id: 2 }),
      job("Package", 1006, null, { run_id: 2 }),
    ];
    const runs = groupRuns([...release(), ...live]);
    const found = stages(runs[0], runs);
    expect(columns(found).map((c) => c.map((s) => s.name))).toEqual([
      ["Version"],
      ["Package", "Dashboard", "Static"],
      ["PyPI"],
      ["GitHub"],
    ]);
    expect(found.find((s) => s.name === "PyPI")).toMatchObject({
      status: "waiting",
      job: null,
      needs: [String(live[1].id), "next:Dashboard", "next:Static"],
    });
  });
  it("adds nothing to a finished run", () => {
    const failed = job("Version", 1000, 1006, {
      run_id: 2,
      conclusion: "failure",
    });
    const runs = groupRuns([...release(), failed]);
    expect(stages(runs[0], runs)).toHaveLength(1);
  });
});

describe("estimates", () => {
  it("uses the middle of past successful times", () => {
    const past = [10, 20, 90].map((s, i) =>
      job("Build", 0, s, { run_id: 10 + i, started: 0 }),
    );
    const failed = job("Build", 0, 1, { run_id: 20, conclusion: "failure" });
    const live = job("Build", 500, null, { run_id: 30 });
    const jobs = [live, failed, ...past];
    expect(jobEstimate(live, jobs)).toBe(20);
    const runs = groupRuns(jobs);
    expect(runEstimate(runs[0], runs)).toBe(20);
  });
  it("gives none without history", () => {
    const live = job("Build", 500, null);
    expect(jobEstimate(live, [live])).toBeNull();
  });
});
