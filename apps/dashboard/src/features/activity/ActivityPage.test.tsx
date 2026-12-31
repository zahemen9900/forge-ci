import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { ActivityPage } from "./ActivityPage";
import { job, NOW, view } from "./fixture";

const worker = {
  mode: "active",
  ready: true,
  reason: "ready",
  last_seen: NOW,
  capabilities: [],
  free_mb: 1,
};
const jobs = [
  job(1, { status: "completed", name: "Lint", completed: NOW - 5 }),
  job(2, { name: "Unit tests", worker: "vps" }),
  job(3, {
    status: "queued",
    name: "Deploy",
    worker: null,
    started: null,
    project_id: 12,
    project_name: "acme/two",
  }),
  job(4, {
    status: "completed",
    conclusion: "failure",
    name: "Browser tests",
    worker: "bashrack-vps",
    pull: 41,
    project_id: 12,
    project_name: "acme/two",
  }),
  job(5, { status: "completed", conclusion: "timed_out", name: "Slow" }),
];
function Address() {
  const { pathname, search } = useLocation();
  return <output data-testid="address">{pathname + search}</output>;
}
async function show(body: unknown, at = "/activity", status = 200) {
  vi.stubGlobal("fetch", async (url: string) =>
    url.endsWith("/session")
      ? Response.json({ login: "sam", csrf: "x", cache_id: "sam" })
      : Response.json(body, { status }),
  );
  render(
    <MemoryRouter initialEntries={[at]}>
      <QueryClientProvider client={new QueryClient()}>
        <ActivityPage />
        <Address />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}
// Role queries walk the whole page, which is slow with many rows.
const listed = () =>
  [...screen.getByLabelText("Jobs").querySelectorAll("li strong")].map(
    (name) => name.textContent,
  );

it("lists open work first, then what ended last, over every repository", async () => {
  await show(view(jobs));
  await screen.findByText("Unit tests");
  expect(listed()).toEqual([
    "Unit tests",
    "Deploy",
    "Lint",
    "Slow",
    "Browser tests",
  ]);
  expect(screen.getAllByText("acme/two").length).toBeGreaterThan(0);
});

it("links to the job, its run and its pull request", async () => {
  await show(view(jobs));
  expect(
    await screen.findByRole("link", { name: /Browser tests/ }),
  ).toHaveAttribute("href", "/runs?project=12&actions=104&job=4");
  expect(
    screen.getByRole("link", { name: "Pull request 41 in acme/two" }),
  ).toHaveAttribute("href", "/pulls?project=12&pull=41");
});

it("counts work and servers", async () => {
  await show(
    view(jobs, {
      summary: { running: 1, queued: 4, failed_24h: 9 },
      workers: [
        { ...worker, id: "vps", online: true, busy: true },
        { ...worker, id: "bashrack-vps", online: true, busy: false },
        // It stopped answering in the middle of a job.
        { ...worker, id: "old", online: false, busy: true },
      ],
    }),
  );
  const card = async (name: string) =>
    (await screen.findByText(name, { selector: "dt" })).closest("div")!
      .textContent;
  expect(await card("Running now")).toContain("1");
  expect(await card("Queued")).toContain("4");
  expect(await card("Failed recently")).toContain("9");
  expect(await card("Servers busy")).toContain("1 of 2 online");
  expect(await card("Servers busy")).toContain("1 offline");
});

it("filters by status, repository, server and words, and can clear them", async () => {
  const user = userEvent.setup();
  await show(view(jobs));
  await screen.findByText("Unit tests");
  const status = screen.getByRole("group", { name: "Job status" });
  await user.click(within(status).getByRole("button", { name: "Failed" }));
  expect(listed()).toEqual(["Slow", "Browser tests"]);
  expect(screen.getByTestId("address")).toHaveTextContent("status=failed");
  await user.click(screen.getByRole("combobox", { name: "Repository" }));
  await user.click(screen.getByRole("option", { name: "acme/two" }));
  expect(listed()).toEqual(["Browser tests"]);
  await user.click(within(status).getByRole("button", { name: "All" }));
  await user.click(screen.getByRole("combobox", { name: "Server" }));
  await user.click(screen.getByRole("option", { name: "bashrack-vps" }));
  expect(listed()).toEqual(["Browser tests"]);
  await user.click(screen.getByRole("searchbox"));
  await user.paste("nothing like this");
  expect(screen.getByText("No matching jobs")).toBeVisible();
  await user.click(screen.getByRole("button", { name: "Clear filters" }));
  expect(listed()).toHaveLength(5);
});

it.each([
  ["acme/two", ["Deploy", "Browser tests"]],
  ["#41", ["Browser tests"]],
  ["unit", ["Unit tests"]],
])("searches for %s", async (words, expected) => {
  await show(view(jobs));
  await screen.findByText("Unit tests");
  await userEvent.type(screen.getByRole("searchbox"), words);
  expect(listed()).toEqual(expected);
});

it("opens with the filters in its address", async () => {
  await show(view(jobs), "/activity?project=11&status=queued&repo=12");
  await screen.findByText("Deploy");
  expect(listed()).toEqual(["Deploy"]);
});

it("shows long lists in parts", async () => {
  await show(view(Array.from({ length: 70 }, (_, i) => job(i + 1))));
  await screen.findByText("Job 70");
  expect(listed()).toHaveLength(50);
  await userEvent.click(
    screen.getByText("Show 20 more", { selector: "button" }),
  );
  expect(listed()).toHaveLength(70);
});

it("says when nothing ran, and when it could not be loaded", async () => {
  await show(view([]));
  expect(await screen.findByText("No jobs yet")).toBeVisible();
});
it("says when activity could not be loaded", async () => {
  await show({}, "/activity", 500);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Unable to load activity",
  );
});
