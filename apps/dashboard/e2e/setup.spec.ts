import { test, expect, type Page } from "@playwright/test";

const now = Math.floor(Date.now() / 1000);
const job = (id: number, changes: object = {}) => ({
  id,
  run_id: 100 + id,
  event: "push",
  name: "Job " + id,
  workflow: "CI",
  sha: String(id % 10).repeat(40),
  branch: "main",
  created: now - id * 600,
  started: now - id * 600 + 20,
  completed: now - id * 600 + 220,
  status: "completed",
  conclusion: "success",
  runnable: true,
  url: "https://github.com/acme/app/actions/runs/1/job/" + id,
  ...changes,
});
const setup = { branch: "forge-ci/setup" };

async function fixture(page: Page) {
  const state = {
    fresh: [] as object[],
    pulls: [] as object[],
    failure: null as string | null,
    syncs: 0,
    release: () => {},
  };
  const held = new Promise<void>((resolve) => {
    state.release = resolve;
  });
  await page.route("**/health/ready", (route) =>
    route.fulfill({
      json: {
        status: "ok",
        checks: [{ name: "database", status: "ok", detail: null }],
      },
    }),
  );
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname.slice(8);
    const json = (value: unknown) => route.fulfill({ json: value });
    const view = (jobs: object[], failure: string | null = null) =>
      json({ enabled: true, runs_on: ["self-hosted", "forge"], failure, jobs });
    const repo = (id: number, name: string, has_runs: boolean) => ({
      id,
      name,
      has_runs,
      active: true,
      role: "administrator",
    });
    if (path === "session")
      return json({
        configured: true,
        login: "sam",
        cache_id: "fixture",
        csrf: "x",
      });
    if (path === "projects")
      return json([
        repo(1, "acme/app", true),
        repo(2, "acme/api", true),
        ...Array.from({ length: 24 }, (_, i) =>
          repo(i + 3, "acme/quiet-" + (i + 3), false),
        ),
      ]);
    if (path === "projects/1/actions")
      return view(Array.from({ length: 30 }, (_, i) => job(i + 1)));
    if (/^projects\/1\/actions\//.test(path)) {
      await held;
      return json({
        runner: "forge-1",
        labels: [],
        steps: [],
        logs: "Log of " + path.split("/").pop(),
        log_state: "available",
        truncated: false,
      });
    }
    if (path === "projects/5/actions") return view(state.fresh, state.failure);
    if (path === "projects/5/pulls") return json(state.pulls);
    if (path.endsWith("/sync")) {
      state.syncs++;
      return json({ duplicate: false });
    }
    if (path.endsWith("/actions")) return view([]);
    if (path === "storage") return json({ logs: 0, artifacts: 0, cache: 0 });
    return json([]);
  });
  return state;
}
async function capture(page: Page, name: string) {
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: test.info().outputPath(name + ".png"),
    animations: "disabled",
  });
}

test("the menu lists only repositories with CI, and settings lists all", async ({
  page,
}) => {
  await fixture(page);
  await page.goto("/settings");
  const menu = page.getByRole("combobox", { name: "Repository", exact: true });
  await expect(menu.getByRole("option")).toHaveText(["acme/app", "acme/api"]);
  const all = page.locator(".repositories li");
  await expect(all).toHaveCount(26);
  await capture(page, "settings");
  await page.getByLabel("Search repositories").fill("QUIET-5");
  await expect(all).toHaveCount(1);
  await all.getByRole("link", { name: "acme/quiet-5" }).first().click();
  // The open repository is named even though CI has not run in it.
  await expect(menu.getByRole("option")).toHaveText([
    "acme/app",
    "acme/api",
    "acme/quiet-5",
  ]);
  await expect(menu).toHaveValue("5");
  await page.getByRole("link", { name: /let your coding agent/ }).click();
  await expect(
    page.getByRole("heading", { name: "acme/quiet-5" }),
  ).toBeVisible();
});

test("job details show a spinner and open the same job in Runs", async ({
  page,
}) => {
  const state = await fixture(page);
  await page.goto("/?project=1");
  await page.locator(".job-line button").nth(24).click();
  const dialog = page.getByRole("dialog", { name: "Job details" });
  const spinner = dialog.locator(".loading svg");
  await expect(spinner).toBeVisible();
  expect(
    await spinner.evaluate((el) => getComputedStyle(el).animationName),
  ).toBe("spin");
  await capture(page, "loading");
  state.release();
  await expect(dialog.locator("pre")).toHaveText("Log of 25");
  await expect(spinner).toHaveCount(0);
  await dialog.getByRole("link", { name: "View in runs" }).click();
  await expect(page).toHaveURL(/\/runs\?project=1&job=25$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  const chosen = page.locator('.job-line [aria-pressed="true"]');
  await expect(chosen).toContainText("Job 25");
  await expect(chosen).toBeInViewport();
  await expect(page.locator(".inspector h2")).toHaveText("Job 25");
  await capture(page, "view-in-runs");
  await page.getByRole("button", { name: /^Job 24/ }).click();
  await expect(page).toHaveURL(/job=24$/);
  await page.reload();
  await expect(page.locator(".inspector h2")).toHaveText("Job 24");
  await page.goto("/runs?project=1&job=999");
  await expect(page.getByRole("alert")).toContainText(
    "no longer in the recent",
  );
});

test("a new project gets a prompt, then shows its pull request and build", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const state = await fixture(page);
  await page.goto("/");
  await page.getByRole("link", { name: "Run CI on a new project" }).click();
  await expect(page.getByText("No repository selected")).toBeVisible();
  await page.getByRole("button", { name: "acme/quiet-5" }).click();
  await expect(page).toHaveURL(/repo=5/);
  await page.getByRole("button", { name: "Copy prompt" }).click();
  await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();
  const text = await page.evaluate(() => navigator.clipboard.readText());
  expect(text).toContain("runs-on: [self-hosted, forge]");
  expect(text).toContain("acme/quiet-5");
  // Changing an option makes the copy stale.
  await page.getByLabel(/Add a separate workflow/).check();
  await expect(page.getByRole("button", { name: "Copy prompt" })).toBeVisible();
  await capture(page, "new-project");
  expect(state.syncs).toBe(0);
  state.fresh = [
    job(9, {
      ...setup,
      name: "verify",
      status: "in_progress",
      completed: null,
    }),
    job(9, { ...setup, id: 8, name: "verify", conclusion: "failure" }),
    job(3, { ...setup, name: "old" }),
    job(4),
  ];
  const progress = page.locator(".progress");
  await expect(progress.getByText("Running")).toBeVisible({ timeout: 8000 });
  await expect(progress.locator("li")).toHaveCount(1);
  await expect.poll(() => state.syncs).toBe(1);
  state.pulls = [
    { number: 12, title: "Run CI on Forge", ref: setup.branch, fork: false },
  ];
  state.fresh = [job(9, { ...setup, name: "verify" })];
  await expect(progress.getByRole("link", { name: /#12/ })).toHaveAttribute(
    "href",
    "https://github.com/acme/quiet-5/pull/12",
    { timeout: 8000 },
  );
  await expect(progress.getByText("3m 20s")).toBeVisible({ timeout: 8000 });
  await progress.scrollIntoViewIfNeeded();
  await capture(page, "progress");
  expect(state.syncs).toBe(1);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: /dark theme/ }).click();
  await capture(page, "narrow");
  state.failure = "public_repository";
  await expect(page.getByRole("alert")).toContainText("is public", {
    timeout: 8000,
  });
  await expect(page.getByLabel("Setup prompt")).toHaveCount(0);
});
