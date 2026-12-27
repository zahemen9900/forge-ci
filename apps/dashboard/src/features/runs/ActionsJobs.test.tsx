import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { ActionsJobs } from "./ActionsJobs";
import type { ActionsJob, ActionsView } from "../../api/ci";

const job: ActionsJob = {
  id: 1,
  workflow: "Tests",
  name: "Unit",
  branch: "main",
  sha: "c".repeat(40),
  url: "https://github.com/acme/one/actions/runs/1/job/1",
  status: "completed",
  conclusion: "success",
  runnable: true,
  created: 1798350400,
  started: 1798350400,
  completed: 1798350475,
};
const view = (changes: Partial<ActionsView>): ActionsView => ({
  enabled: true,
  runs_on: ["self-hosted", "forge"],
  failure: null,
  jobs: [],
  ...changes,
});
it("shows the one line to change before the first job", () => {
  render(<ActionsJobs data={view({})} />);
  expect(screen.getByText("runs-on: [self-hosted, forge]")).toBeVisible();
});
it("links each job to its logs and reports its result", () => {
  const states = [
    [{}, "Succeeded"],
    [{ conclusion: "failure" }, "Failed"],
    [{ status: "in_progress", conclusion: null }, "Running"],
    [{ status: "queued", conclusion: null }, "Queued"],
    [{ status: "queued", conclusion: null, runnable: false }, "Blocked"],
  ] as const;
  const jobs = states.map(([changes], id) => ({ ...job, ...changes, id }));
  render(<ActionsJobs data={view({ jobs })} />);
  for (const [, label] of states) expect(screen.getByText(label)).toBeVisible();
  expect(screen.getAllByRole("link")[0]).toHaveAttribute("href", job.url);
  expect(screen.getAllByText(/1m 15s/)[0]).toBeVisible();
  expect(screen.getByText(/Not picked up/)).toBeVisible();
});
it("explains why a public repository is refused", () => {
  render(<ActionsJobs data={view({ failure: "public_repository" })} />);
  expect(screen.getByRole("alert")).toHaveTextContent("is public");
  expect(screen.queryByText(/runs-on/)).toBeNull();
});
