import { expect, it } from "vitest";
import { job, NOW, view } from "../activity/fixture";
import type { ActivityJob } from "../../api/activity";
import { iconState, RunWatcher, SETTLE } from "./watch";

const run = (changes: Partial<ActivityJob> = {}, id = 1) =>
  job(id, { run_id: 500, ...changes });
const done = (changes: Partial<ActivityJob> = {}, id = 1) =>
  run({ status: "completed", completed: NOW - SETTLE, ...changes }, id);
const names = (found: ReturnType<RunWatcher["update"]>) =>
  found.map((f) => [f.project.name, f.run.workflow, f.run.status]);

it("stays quiet about runs that had ended before the page opened", () => {
  const watcher = new RunWatcher();
  const old = view([done(), done({ run_id: 501, conclusion: "failure" }, 2)]);
  expect(watcher.update(old)).toEqual([]);
  expect(watcher.update(old)).toEqual([]);
});

it.each([
  ["success", "succeeded"],
  ["failure", "failed"],
  ["timed_out", "failed"],
])("reports a watched run once when it ends with %s", (conclusion, status) => {
  const watcher = new RunWatcher();
  expect(watcher.update(view([run()]))).toEqual([]);
  const end = view([done({ conclusion })]);
  expect(names(watcher.update(end))).toEqual([["acme/one", "CI", status]]);
  expect(watcher.update(end)).toEqual([]);
});

it("also watches a run that was still queued", () => {
  const watcher = new RunWatcher();
  watcher.update(view([run({ status: "queued", started: null })]));
  expect(watcher.update(view([done()]))).toHaveLength(1);
});

it.each(["cancelled", "skipped"])("does not report a %s run", (conclusion) => {
  const watcher = new RunWatcher();
  watcher.update(view([run()]));
  expect(watcher.update(view([done({ conclusion })]))).toEqual([]);
});

it("waits for every job, and for a next job that GitHub has not created yet", () => {
  const watcher = new RunWatcher();
  const lint = done({ name: "Lint" });
  watcher.update(view([run({ name: "Lint" }), run({ name: "Test" }, 2)]));
  // One of the two ended.
  expect(watcher.update(view([lint, run({ name: "Test" }, 2)]))).toEqual([]);
  const test = done({ name: "Test", completed: NOW }, 2);
  // Both ended just now, but a job that needs them may follow.
  expect(watcher.update(view([lint, test]))).toEqual([]);
  const deploy = run({ name: "Deploy", created: NOW }, 3);
  expect(watcher.update(view([lint, test, deploy]))).toEqual([]);
  const end = [lint, test, done({ name: "Deploy", completed: NOW + 60 }, 3)];
  expect(watcher.update(view(end, { now: NOW + 61 }))).toEqual([]);
  const [found] = watcher.update(view(end, { now: NOW + 60 + SETTLE }));
  expect(found.run.completed! - found.run.created).toBe(660);
});

it("keeps equal run numbers of two repositories apart", () => {
  const other = { project_id: 12, project_name: "acme/two" };
  const watcher = new RunWatcher();
  watcher.update(view([run(), run(other, 2)]));
  expect(names(watcher.update(view([run(), done(other, 2)])))).toEqual([
    ["acme/two", "CI", "succeeded"],
  ]);
});

it("reports a rerun again", () => {
  const watcher = new RunWatcher();
  const first = done({ conclusion: "failure" });
  watcher.update(view([run()]));
  expect(watcher.update(view([first]))).toHaveLength(1);
  const again = { name: first.name, created: NOW };
  watcher.update(view([first, run(again, 2)]));
  const end = view([first, done({ ...again, completed: NOW + 60 }, 2)], {
    now: NOW + 60 + SETTLE,
  });
  expect(names(watcher.update(end))).toEqual([["acme/one", "CI", "succeeded"]]);
});

it("picks the tab icon from what runs now and what failed lately", () => {
  const failed = done({ conclusion: "failure" });
  expect(iconState(view([]))).toBe("idle");
  expect(iconState(view([done()]))).toBe("idle");
  expect(iconState(view([failed]))).toBe("failed");
  expect(iconState(view([failed, run({ run_id: 501 }, 2)]))).toBe("running");
  // Later success of the same workflow on the same branch.
  const fixed = done({ run_id: 501, created: NOW - 300 }, 2);
  expect(iconState(view([failed, fixed]))).toBe("idle");
  expect(iconState(view([failed, { ...fixed, branch: "other" }]))).toBe(
    "failed",
  );
  const hours = { created: NOW - 9000, completed: NOW - 7200 };
  expect(iconState(view([{ ...failed, ...hours }]))).toBe("idle");
});
