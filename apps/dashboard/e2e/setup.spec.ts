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
    if (path === "workers")
      return json([
        {
          id: "vps",
          mode: "active",
          ready: true,
          reason: "ready",
          online: true,
          capabilities: ["linux"],
          free_mb: 9000,
          last_seen: now,
          remote: false,
        },
      ]);
    if (path === "storage")
      return json({
        logs: 0,
        artifacts: 0,
        cache: 3.4 * 2 ** 30,
        unmeasured: 1,
        network: { received: 9e9, sent: 2.1e8, since: now - 5 * 86400 },
      });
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
  const options = page.getByRole("option");
  await menu.click();
  await expect(options).toHaveText(["acme/app", "acme/api"]);
  await menu.press("Escape");
  await expect(options).toHaveCount(0);
  const all = page.locator(".repositories li");
  await expect(all).toHaveCount(26);
  await capture(page, "settings");
  await page.getByLabel("Search repositories").fill("QUIET-5");
  await expect(all).toHaveCount(1);
  await all.getByRole("link", { name: "acme/quiet-5" }).first().click();
  // The open repository is named even though CI has not run in it.
  await expect(menu).toHaveText("acme/quiet-5");
  await menu.click();
  await expect(options).toHaveText(["acme/app", "acme/api", "acme/quiet-5"]);
  await expect(page.getByRole("option", { selected: true })).toHaveText(
    "acme/quiet-5",
  );
  await page.locator("main").click();
  await expect(options).toHaveCount(0);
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
  const chosen = page.locator('button.flow-stage[aria-pressed="true"]');
  await expect(chosen).toContainText("Job 25");
  await expect(chosen).toBeInViewport();
  await expect(
    page
      .getByRole("complementary", { name: "Job details" })
      .getByRole("heading", { name: "Job 25" }),
  ).toBeVisible();
  await capture(page, "view-in-runs");
  await page.reload();
  await expect(chosen).toContainText("Job 25");
  await page.getByRole("button", { name: "All jobs" }).click();
  await page.getByRole("button", { name: /^Job 24/ }).click();
  await expect(page).toHaveURL(/actions=124$/);
  await expect(page.getByText("No step selected")).toBeVisible();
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

test("the repository menu fits every layout and is never cut off", async ({
  page,
}) => {
  await fixture(page);
  const long = "acme/" + "a-very-long-repository-name-".repeat(4) + "end";
  await page.route("**/api/v1/projects", (route) =>
    route.fulfill({
      json: Array.from({ length: 40 }, (_, i) => ({
        id: i + 1,
        name: i === 1 ? long : "acme/service-" + (i + 1),
        has_runs: true,
        active: true,
        role: "administrator",
      })),
    }),
  );
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/workers");
  await expect(page.getByText("3.4 GiB")).toBeVisible();
  await expect(page.getByText("GitHub keeps the logs")).toBeVisible();
  const menu = page.getByRole("combobox", { name: "Repository" });
  const list = page.getByRole("listbox", { name: "Repositories" });
  for (const [name, width, height] of [
    ["wide", 1280, 800],
    ["tablet", 820, 700],
    ["phone", 360, 640],
  ] as const) {
    await page.setViewportSize({ width, height });
    for (const theme of ["light", "dark"]) {
      const html = page.locator("html");
      if ((await html.getAttribute("data-theme")) !== theme)
        await page.getByRole("button", { name: /theme/ }).click();
      await capture(page, `storage-${name}-${theme}`);
      await menu.focus();
      await menu.press("ArrowDown");
      await menu.press("ArrowDown");
      await expect(list).toBeVisible();
      expect(
        await list.evaluate((el) => getComputedStyle(el).animationName),
      ).toBe("none");
      const box = (await list.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width);
      expect(box.y + box.height).toBeLessThanOrEqual(height);
      // Nothing on the page covers its far corner.
      expect(
        await page.evaluate(
          ([x, y]) =>
            !!document.elementFromPoint(x, y)?.closest(".select-menu"),
          [box.x + box.width - 25, box.y + box.height - 25],
        ),
      ).toBe(true);
      await expect(list.getByTitle(long)).toBeInViewport();
      await capture(page, `menu-${name}-${theme}`);
      await menu.press("End");
      await expect(page.getByRole("option").last()).toBeInViewport();
      await menu.press("Escape");
      await expect(list).toHaveCount(0);
      await expect(menu).toBeFocused();
    }
  }
  await menu.pressSequentially("service-30");
  await menu.press("Enter");
  await expect(page).toHaveURL(/project=30$/);
  await expect(menu).toHaveText("acme/service-30");
});
