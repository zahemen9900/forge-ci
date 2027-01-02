import { test, expect, type Page } from "@playwright/test";

const NOW = Math.floor(Date.now() / 1000);
const long = "feat/" + "a-very-long-branch-name-".repeat(5);
type Job = Record<string, unknown> & { id: number; status: string };
function job(id: number, changes: Record<string, unknown> = {}): Job {
  const status = (changes.status as string) ?? "in_progress";
  const done = status === "completed";
  return {
    id,
    project_id: 11,
    project_name: "acme/one",
    run_id: 100 + id,
    workflow: "CI",
    name: "Job " + id,
    branch: "main",
    sha: "a".repeat(40),
    event: "push",
    url: `https://github.com/acme/one/actions/runs/${100 + id}/job/${id}`,
    status,
    conclusion: done ? "success" : null,
    runnable: true,
    created: NOW - 1300 - id,
    started: status === "queued" ? null : NOW - 1290,
    completed: done ? NOW - 200 - id : null,
    pull: null,
    worker: status === "queued" ? null : "vps",
    ...changes,
  };
}
const two = { project_id: 12, project_name: "acme/" + "long-name-".repeat(7) };

async function fixture(page: Page) {
  const state = {
    signedIn: true,
    now: NOW,
    jobs: [
      job(1, { name: "Unit tests" }),
      job(2, { ...two, name: "Deploy", status: "queued", branch: long }),
      job(3, {
        ...two,
        name: "Browser tests " + "with-a-long-name".repeat(6),
        status: "completed",
        conclusion: "failure",
        worker: "bashrack-vps",
        completed: NOW - 7200,
        created: NOW - 9000,
        pull: 41,
        branch: long,
      }),
      job(4, { name: "Lint", status: "completed" }),
    ],
  };
  const seen: string[] = [];
  const worker = {
    mode: "active",
    ready: true,
    reason: "ready",
    capabilities: ["linux"],
    free_mb: 6800,
    last_seen: NOW,
  };
  await page.route("**/health/ready", (route) =>
    route.fulfill({
      json: {
        status: "ok",
        checks: [{ name: "database", status: "ok", detail: null }],
      },
    }),
  );
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname.slice(8);
    seen.push(path);
    const count = (status: string) =>
      state.jobs.filter((j) => j.status === status).length;
    const mine = (id: number) => ({
      enabled: true,
      runs_on: ["forge"],
      failure: null,
      jobs: state.jobs.filter((j) => j.project_id === id),
    });
    if (path === "auth/logout") {
      state.signedIn = false;
      return route.fulfill({ status: 204 });
    }
    const replies: Record<string, unknown> = {
      session: state.signedIn
        ? {
            configured: true,
            github: true,
            login: "sam",
            csrf: "x",
            cache_id: "sam",
          }
        : { configured: true, github: true },
      projects: [
        { id: 11, name: "acme/one" },
        { id: 12, name: two.project_name },
      ].map((p) => ({ ...p, active: true, has_runs: true, role: "viewer" })),
      activity: {
        now: state.now,
        enabled: true,
        projects: [
          { id: 11, name: "acme/one" },
          { id: 12, name: two.project_name },
        ],
        summary: {
          running: count("in_progress"),
          queued: count("queued"),
          failed_24h: 1,
        },
        workers: [
          { ...worker, id: "vps", online: true, busy: true, remote: false },
          {
            ...worker,
            id: "bashrack-vps",
            online: true,
            busy: false,
            remote: true,
          },
        ],
        jobs: state.jobs,
      },
      "projects/11/actions": mine(11),
      "projects/12/actions": mine(12),
      storage: { logs: 0, artifacts: 0, cache: null, unmeasured: 1 },
    };
    if (/(actions|pulls)\/\d+/.test(path))
      return route.fulfill({ status: 404 });
    return route.fulfill({ json: replies[path] ?? [] });
  });
  return { state, seen };
}
async function fits(page: Page, name: string) {
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: test.info().outputPath(name + ".png"),
    fullPage: true,
  });
}
const palette = (page: Page) =>
  page.getByRole("dialog", { name: "Command palette" });

test("all activity lists every repository, filters it and opens the right job", async ({
  page,
}) => {
  const { seen } = await fixture(page);
  await page.goto("/?project=11");
  await page.getByRole("link", { name: "All activity" }).click();
  await expect(page).toHaveURL(/activity\?project=11/);
  await expect(page.locator(".context")).toContainText("All repositories");
  const lines = page.getByRole("list", { name: "Jobs" }).getByRole("listitem");
  await expect(lines).toHaveCount(4);
  await expect(lines.first()).toContainText("Unit tests");
  await expect(page.locator(".feed-cards")).toContainText("of 2 online");
  await fits(page, "activity");
  const status = page.getByRole("group", { name: "Job status" });
  await status.getByRole("button", { name: "Failed" }).click();
  await expect(lines).toHaveCount(1);
  await page.getByRole("link", { name: /^Pull request 41/ }).click();
  await expect(page).toHaveURL("/pulls?project=12&pull=41");
  await page.goBack();
  await expect(lines).toHaveCount(1);
  // Anywhere on the line opens the job.
  const line = (await lines.first().boundingBox())!;
  await lines.first().click({ position: { x: line.width - 40, y: 20 } });
  await expect(page).toHaveURL("/runs?project=12&actions=103&job=3");
  await page.goto("/activity?project=11");
  await page.getByRole("combobox", { name: "Repository" }).first().click();
  await page.getByRole("option", { name: two.project_name }).click();
  await expect(lines).toHaveCount(2);
  // The page and the shell share one request.
  const before = seen.filter((p) => p === "activity").length;
  await page.waitForTimeout(6000);
  const after = seen.filter((p) => p === "activity").length;
  expect(after - before).toBeGreaterThanOrEqual(1);
  expect(after - before).toBeLessThanOrEqual(2);
});

test("columns line up between rows on a mid-width screen", async ({ page }) => {
  await fixture(page);
  await page.setViewportSize({ width: 1040, height: 844 });
  await page.goto("/activity?project=12");
  await expect(page.getByRole("link", { name: /^Unit tests/ })).toBeVisible();
  for (const column of [".feed-where", ".badge", ".feed-time"]) {
    const starts = await page
      .locator(".feed-list li " + column)
      .evaluateAll((all) => all.map((e) => e.getBoundingClientRect().left));
    expect(starts.length).toBeGreaterThan(1);
    expect(new Set(starts.map(Math.round)).size, column).toBe(1);
  }
  const spill = await page
    .locator(".feed-time")
    .evaluateAll((all) => all.map((e) => e.scrollWidth - e.clientWidth));
  expect(Math.max(...spill)).toBe(0);
  await fits(page, "activity-mid");
});

for (const width of [390, 360])
  test(`nothing is wider than a ${width}px screen, in both themes`, async ({
    page,
  }) => {
    await fixture(page);
    await page.setViewportSize({ width, height: 844 });
    await page.emulateMedia({ reducedMotion: "reduce" });
    for (const theme of ["light", "dark"]) {
      await page.goto("/activity?project=12");
      await page.evaluate(
        (value) => localStorage.setItem("forge-ci.theme", value),
        theme,
      );
      await page.reload();
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      await expect(
        page.getByRole("link", { name: /^Unit tests/ }),
      ).toBeVisible();
      await fits(page, "activity-" + theme);
      for (const button of await page.locator(".toolbar > *").all())
        if (await button.isVisible()) {
          const box = (await button.boundingBox())!;
          expect(box.x + box.width).toBeLessThanOrEqual(width);
        }
      await page.getByRole("button", { name: "Open command palette" }).click();
      await palette(page).getByRole("combobox").fill("acme");
      const box = (await palette(page).boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width);
      await fits(page, "palette-" + theme);
      await page.keyboard.press("Escape");
      await page.goto("/settings?project=12");
      await expect(
        page.getByRole("switch", { name: "Build notifications" }),
      ).toBeVisible();
      await fits(page, "settings-" + theme);
    }
  });

test("the command palette works with the keyboard alone", async ({ page }) => {
  await fixture(page);
  await page.goto("/runs?project=11");
  const field = page.getByRole("searchbox", { name: "Search jobs" });
  await field.focus();
  await page.keyboard.press("Control+k");
  const box = palette(page).getByRole("combobox");
  await expect(box).toBeFocused();
  await page.screenshot({ path: test.info().outputPath("palette.png") });
  // The page behind cannot take the focus.
  for (let i = 0; i < 4; i++) {
    await page.keyboard.press("Tab");
    expect(
      await page.evaluate(
        () => !document.activeElement?.closest(".shell > :not(dialog)"),
      ),
    ).toBe(true);
  }
  await page.keyboard.press("Escape");
  await expect(palette(page)).toHaveCount(0);
  await expect(field).toBeFocused();
  // Another repository, on the same page.
  await page.keyboard.press("Control+k");
  await box.fill("long-name");
  await expect(
    palette(page).getByRole("option", { selected: true }),
  ).toContainText(two.project_name);
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/runs\?project=12$/);
  await page.keyboard.press("Control+k");
  await page.keyboard.type("103");
  await expect(
    palette(page).getByRole("option", { selected: true }),
  ).toContainText("Failed");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL("/runs?project=12&actions=103");
  await page.keyboard.press("Control+k");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", { name: "All activity" }),
  ).toBeVisible();
  await page.keyboard.press("Control+k");
  await page.keyboard.type("dark");
  await page.keyboard.press("Enter");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.keyboard.press("Control+k");
  await page.screenshot({ path: test.info().outputPath("palette-dark.png") });
  // A click beside it closes it.
  await page.mouse.click(5, 5);
  await expect(palette(page)).toHaveCount(0);
});

test("a build that ends is announced once, and signing out restores the icon", async ({
  page,
}) => {
  await page.addInitScript(() => {
    const log: string[] = [];
    let asked = 0;
    class Fake {
      static permission = "default";
      static requestPermission() {
        asked++;
        Fake.permission = "granted";
        return Promise.resolve("granted");
      }
      onclick?: () => void;
      constructor(title: string) {
        log.push(title);
        Object.assign(window, { latest: this });
      }
      close() {}
    }
    Object.assign(window, {
      Notification: Fake,
      sent: () => ({ log, asked }),
    });
  });
  const sent = () =>
    page.evaluate(() => (window as unknown as { sent: () => object }).sent());
  const { state } = await fixture(page);
  await page.goto("/settings?project=11");
  const icon = page.locator("link[rel=icon]");
  await expect(icon).toHaveAttribute("href", /^data:image\/svg\+xml,.*f0a21a/);
  expect(await sent()).toEqual({ log: [], asked: 0 });
  await page.getByRole("switch", { name: "Build notifications" }).click();
  await expect(page.getByRole("switch")).toHaveAttribute(
    "aria-checked",
    "true",
  );
  await expect(
    page.getByRole("button", { name: "Build notifications" }),
  ).toHaveAttribute("aria-pressed", "true");
  await page.screenshot({ path: test.info().outputPath("settings.png") });
  state.now = NOW + 60;
  state.jobs[0] = {
    ...state.jobs[0],
    status: "completed",
    conclusion: "failure",
    created: NOW - 1175,
    completed: NOW,
  };
  const title = "acme/one · CI failed (19m 35s)";
  await expect
    .poll(sent, { timeout: 9000 })
    .toEqual({ log: [title], asked: 1 });
  await expect(icon).toHaveAttribute("href", /e0403f/);
  await page.evaluate(() =>
    (window as unknown as { latest: { onclick(): void } }).latest.onclick(),
  );
  await expect(page).toHaveURL("/runs?project=11&actions=101");
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(
    page.getByRole("link", { name: "Sign in with GitHub" }),
  ).toBeVisible();
  await expect(icon).toHaveAttribute("href", "/forge.svg");
});
