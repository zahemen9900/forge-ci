import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent, { type UserEvent } from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { App } from "../app/App";
import { job, view } from "../features/activity/fixture";

beforeEach(() => {
  // jsdom does not open dialogs.
  HTMLDialogElement.prototype.showModal ??= function () {
    this.open = true;
  };
  HTMLDialogElement.prototype.close ??= function () {
    this.open = false;
  };
});
const project = { active: true, has_runs: true, role: "viewer" };
const projects = [
  { ...project, id: 11, name: "acme/one" },
  { ...project, id: 12, name: "acme/two" },
  { ...project, id: 13, name: "bash/quiet", has_runs: false },
];
const pull = {
  number: 41,
  title: "Sell gift cards",
  ref: "feat/gifts",
  author: "ama",
  head_sha: "b".repeat(40),
  base_sha: "c".repeat(40),
  simulated_lanes: [],
};
const jobs = [
  job(1, { workflow: "Release", run_id: 900 }),
  job(2, { project_id: 12, project_name: "acme/two", workflow: "Elsewhere" }),
];
function Address() {
  const { pathname, search } = useLocation();
  return <output data-testid="address">{pathname + search}</output>;
}
const requests: string[] = [];
async function start(at = "/settings?project=11") {
  requests.length = 0;
  vi.stubGlobal("fetch", async (url: string) => {
    requests.push(url);
    const path = url.replace("/api/v1/", "").replace(/\?.*/, "");
    const replies: Record<string, unknown> = {
      session: { configured: true, login: "sam", csrf: "x", cache_id: "sam" },
      projects,
      activity: view(jobs),
      "/health/ready": {
        status: "ok",
        checks: [{ name: "database", status: "ok", detail: null }],
      },
    };
    if (path.endsWith("/detail")) return new Response(null, { status: 404 });
    return Response.json(replies[path] ?? []);
  });
  const cache = new QueryClient();
  cache.setQueryData(["private", "sam", 11, "pulls", "all", 0], [pull]);
  cache.setQueryData(
    ["private", "sam", 12, "pulls", "all", 0],
    [{ ...pull, number: 77, title: "Other repository" }],
  );
  render(
    <MemoryRouter initialEntries={[at]}>
      <QueryClientProvider client={cache}>
        <App />
        <Address />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  await screen.findByText("@sam");
  await screen.findByRole("combobox", { name: "Repository" });
  return userEvent.setup();
}
// Role queries walk the whole app, so only the first test looks by role.
const box = () => screen.getByLabelText("Search or jump to");
const active = () =>
  document.getElementById(box().getAttribute("aria-activedescendant")!);
const palette = () => box().closest("dialog")!;
const options = () =>
  [...palette().querySelectorAll('[role="option"] strong')].map(
    (name) => name.textContent,
  );
async function search(user: UserEvent, words: string) {
  await user.clear(box());
  await user.paste(words);
}
const address = () => screen.getByTestId("address").textContent;

it("opens with Ctrl+K or ⌘K, also while typing, and closes with the same keys", async () => {
  const user = await start();
  const field = screen.getByRole("searchbox", { name: "Search repositories" });
  await user.click(field);
  await user.keyboard("k");
  expect(screen.queryByRole("dialog", { name: "Command palette" })).toBeNull();
  await user.keyboard("{Control>}k{/Control}");
  expect(
    screen.getByRole("combobox", { name: "Search or jump to" }),
  ).toHaveFocus();
  await user.keyboard("{Control>}k{/Control}");
  expect(screen.queryByRole("dialog", { name: "Command palette" })).toBeNull();
  expect(field).toHaveFocus();
  expect(field).toHaveValue("k");
  await user.keyboard("{Meta>}k{/Meta}");
  expect(box()).toHaveFocus();
  await user.keyboard("{Escape}");
  expect(field).toHaveFocus();
});

it("opens from the toolbar and lists every page", async () => {
  const user = await start();
  await user.click(
    screen.getByRole("button", { name: "Open command palette" }),
  );
  const pages = screen.getByRole("group", { name: "Pages" });
  expect(
    within(pages)
      .getAllByRole("option")
      .map((o) => o.querySelector("strong")!.textContent),
  ).toEqual([
    "Overview",
    "All activity",
    "Runs",
    "Pull requests",
    "Workers",
    "Settings",
    "Run CI on a new project",
  ]);
});

it("moves with the arrow keys, wraps around and opens with Enter", async () => {
  const user = await start();
  await user.keyboard("{Control>}k{/Control}");
  const all = screen.getAllByRole("option");
  expect(active()).toBe(all[0]);
  await user.keyboard("{ArrowUp}");
  expect(active()).toBe(all.at(-1));
  await user.keyboard("{ArrowDown}{ArrowDown}");
  expect(active()).toBe(all[1]);
  expect(active()).toHaveAttribute("aria-selected", "true");
  await user.keyboard("{Enter}");
  expect(address()).toBe("/activity?project=11");
  expect(screen.queryByRole("dialog", { name: "Command palette" })).toBeNull();
});

it("switches the repository and stays on the page", async () => {
  const user = await start("/settings?project=11");
  await user.keyboard("{Control>}k{/Control}quiet{Enter}");
  expect(address()).toBe("/settings?project=13");
  await user.keyboard("{Control>}k{/Control}two");
  expect(options()[0]).toBe("acme/two");
});

it("does not open another repository's pull request with the same number", async () => {
  const user = await start("/pulls/41?project=11");
  await user.keyboard("{Control>}k{/Control}acme/two{Enter}");
  expect(address()).toBe("/pulls?project=12");
});

it("finds loaded pull requests and runs of the open repository only", async () => {
  const user = await start();
  await user.keyboard("{Control>}k{/Control}#41");
  expect(options()).toEqual(["#41 Sell gift cards"]);
  await search(user, "other repository");
  expect(screen.queryByText("#77 Other repository")).toBeNull();
  await search(user, "gifts");
  await user.keyboard("{Enter}");
  expect(address()).toBe("/pulls?project=11&pull=41");
  await user.keyboard("{Control>}k{/Control}");
  await search(user, "elsewhere");
  expect(options()).toEqual([]);
  expect(screen.getByText(/Nothing matches/)).toBeVisible();
  await search(user, "release");
  await user.keyboard("{Enter}");
  expect(address()).toBe("/runs?project=11&actions=900");
});

it("runs the quick actions", async () => {
  const user = await start();
  await user.keyboard("{Control>}k{/Control}dark{Enter}");
  expect(document.documentElement.dataset.theme).toBe("dark");
  const before = requests.filter((r) => r.endsWith("/projects")).length;
  await user.keyboard("{Control>}k{/Control}refresh{Enter}");
  await vi.waitFor(() =>
    expect(requests.filter((r) => r.endsWith("/projects")).length).toBe(
      before + 1,
    ),
  );
});
