import { test, expect } from "@playwright/test";
test.beforeEach(async ({ page }) => {
  await page.route("**/health/ready", (route) =>
    route.fulfill({
      json: {
        status: "ok",
        checks: [{ name: "database", status: "ok", detail: null }],
      },
    }),
  );
  await page.route("**/api/v1/session", (route) =>
    route.fulfill({ json: { configured: false } }),
  );
  await page.goto("/");
});
test("dashboard shell reports operational health and navigates", async ({
  page,
}) => {
  await expect(page.getByText("Forge CI")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(page.getByText("Operational")).toBeVisible();
  await expect(page.getByText("database: ok")).toBeVisible();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");
  await expect(page.locator("main")).toBeFocused();
  await page.getByRole("link", { name: "Pull requests" }).click();
  await expect(
    page.getByRole("heading", { name: "Pull requests", exact: true }),
  ).toBeVisible();
  await expect(page.getByText("No pull requests yet")).toBeVisible();
});
test("narrow viewport has no horizontal overflow", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.getByRole("button", { name: /theme/ }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await page.getByRole("link", { name: "Runs" }).click();
  await expect(page.getByText("No runs yet")).toBeVisible();
});

test("private projects, role changes, exact identity and logout", async ({
  page,
}) => {
  let authenticated = false;
  let refreshed = false;
  await page.route("**/api/v1/session", (route) =>
    route.fulfill({
      json: authenticated
        ? {
            configured: true,
            github: true,
            login: "alice",
            csrf: "test-only",
            cache_id: "fixture-account",
          }
        : { configured: true, github: true },
    }),
  );
  await page.goto("/pulls");
  await expect(
    page.getByRole("link", { name: "Sign in with GitHub" }),
  ).toHaveAttribute("href", "/api/v1/auth/github");
  authenticated = true;
  await page.route("**/api/v1/projects", (route) =>
    route.fulfill({
      json: [
        {
          id: 11,
          name: "acme/one",
          has_runs: true,
          role: "maintainer",
          active: true,
          sync_status: "done",
        },
        {
          id: 12,
          name: "acme/two",
          has_runs: true,
          role: "viewer",
          active: true,
          sync_status: "done",
        },
      ],
    }),
  );
  await page.route("**/api/v1/projects/11/pulls*", (route) =>
    route.fulfill({
      json: [
        {
          title: "Improve retrieval tests",
          author: "alice",
          ref: "feature/retrieval",
          head_sha: "a".repeat(40),
          base_sha: "b".repeat(40),
          number: 7,
          simulated_lanes: ["SDK"],
          fork: false,
          draft: false,
        },
        {
          title: "Document wheel inspection",
          author: "sam",
          ref: "docs/long-branch-" + "x".repeat(40),
          head_sha: "c".repeat(40),
          base_sha: "b".repeat(40),
          number: 8,
          simulated_lanes: [],
          fork: true,
          draft: true,
        },
      ],
    }),
  );
  await page.route("**/api/v1/projects/12/pulls*", (route) =>
    route.fulfill({ json: [] }),
  );
  await page.route("**/api/v1/projects/11/sync", (route) => {
    refreshed = route.request().headers()["x-csrf-token"] === "test-only";
    return route.fulfill({ status: 202, json: { duplicate: false } });
  });
  await page.route("**/api/v1/auth/logout", (route) => {
    authenticated = false;
    return route.fulfill({ status: 204 });
  });
  await page.reload();
  await expect(page.getByText("Improve retrieval tests")).toBeVisible();
  await expect(page.getByText("Simulated · SDK")).toBeVisible();
  await page.locator("summary").first().click();
  await expect(page.getByText("a".repeat(40), { exact: true })).toBeVisible();
  await page.screenshot({
    path: test.info().outputPath("pulls.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: test.info().outputPath("narrow.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: "Refresh" }).click();
  await expect.poll(() => refreshed).toBeTruthy();
  const menu = page.getByRole("combobox", { name: "Repository" });
  await menu.click();
  await page.getByRole("option", { name: "acme/two" }).click();
  await expect(page.getByText("No pull requests yet")).toBeVisible();
  await expect(page.getByRole("button", { name: "Refresh" })).toHaveCount(0);
  await menu.press("ArrowDown");
  await menu.press("ArrowUp");
  await menu.press("Enter");
  await expect(page.getByText("Improve retrieval tests")).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(
    page.getByRole("link", { name: "Sign in with GitHub" }),
  ).toBeVisible();
  await expect(page.getByText("Improve retrieval tests")).toHaveCount(0);
});

test("switching accounts hides cached projects before the next response", async ({
  page,
}) => {
  let user = "alice";
  await page.clock.install();
  await page.route("**/api/v1/session", (route) =>
    route.fulfill({
      json: {
        configured: true,
        github: true,
        login: user,
        csrf: user,
        cache_id: user,
      },
    }),
  );
  await page.route("**/api/v1/projects", (route) =>
    route.fulfill({
      json: [{ id: 11, name: "private/alpha", role: "viewer", active: true }],
    }),
  );
  await page.route("**/api/v1/projects/11/pulls*", (route) =>
    route.fulfill({
      json: [
        {
          title: "Private change",
          head_sha: "a".repeat(40),
          number: 1,
          simulated_lanes: [],
        },
      ],
    }),
  );
  await page.goto("/pulls");
  await expect(page.getByText("Private change")).toBeVisible();
  user = "bob";
  let release!: () => void;
  const delay = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/v1/projects", async (route) => {
    await delay;
    await route.fulfill({ json: [] });
  });
  await page.clock.fastForward(31000);
  try {
    await expect(page.locator(".account")).toContainText("@bob");
    await expect(page.getByText("Private change")).toHaveCount(0, {
      timeout: 900,
    });
    await expect(page.getByLabel("Repository")).toHaveCount(0);
  } finally {
    release();
  }
});

test("Summit chart inspects timed jobs, preserves repository and respects saved appearance", async ({
  page,
}) => {
  const jobs = ["success", "failure", null].map((conclusion, id) => ({
    id: id + 1,
    name: ["Compile", "Test API", "Publish"][id],
    workflow: "CI",
    sha: "a".repeat(40),
    branch: "feat/" + "long-branch".repeat(8),
    url: "https://github.com/acme/app/actions/runs/1/job/" + (id + 1),
    status: conclusion ? "completed" : "queued",
    conclusion,
    runnable: true,
    created: 1700000000 + id * 300,
    started: conclusion ? 1700000005 + id * 300 : null,
    completed: conclusion ? 1700000080 + id * 300 : null,
  }));
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname.slice(8);
    const data: Record<string, unknown> = {
      session: {
        configured: true,
        login: "alice",
        cache_id: "alice",
        csrf: "x",
      },
      projects: [{ id: 17, name: "acme/app", role: "viewer", active: true }],
      "projects/17/actions": { enabled: true, jobs, runs_on: ["forge"] },
      "projects/17/actions/2": {
        runner: "ubuntu-01",
        labels: ["linux"],
        steps: [
          {
            number: 1,
            name: "Check styles",
            status: "completed",
            conclusion: "failure",
            started: null,
            completed: null,
          },
        ],
        logs:
          new URL(route.request().url()).searchParams.get("step") === "1"
            ? "Step output"
            : "Start job\n<em>Failure</em>",
        log_state: "available",
        truncated: false,
      },
      storage: {
        cache: 3 * 2 ** 30,
        logs: 0,
        artifacts: 0,
        unmeasured: 0,
        network: { received: 9e9, sent: 2e8, since: 1700000000 },
      },
    };
    return route.fulfill({ json: data[path] ?? [] });
  });
  await page.goto("/");
  await expect(page.locator("link[rel=icon]")).toHaveAttribute(
    "href",
    "/forge.svg",
  );
  const chart = page.getByRole("region", { name: "Performance chart" });
  await expect(chart.getByRole("button")).toHaveCount(2);
  const bar = chart.getByRole("button", { name: /Test API.*1m 15s/ });
  await bar.focus();
  await bar.press("Enter");
  const modal = page.getByRole("dialog");
  await expect(
    modal.getByRole("link", { name: "View logs on GitHub" }),
  ).toHaveAttribute("href", jobs[1].url);
  await expect(modal.getByText("5s", { exact: true })).toBeVisible();
  const output = modal.getByLabel("Job log output");
  await expect(output).toContainText("<em>Failure</em>");
  await modal.getByLabel("Search job logs").fill("failure");
  await expect(output).not.toContainText("Start job");
  await modal.getByRole("button", { name: /Check styles/ }).click();
  await expect(output).toHaveText("Step output");
  await page.keyboard.press("Escape");
  await expect(modal).toHaveCount(0);
  await expect(bar).toBeFocused();
  await page.getByRole("button", { name: /^failed 1$/i }).click();
  await expect(page.getByLabel("Job status")).toHaveValue("failed");
  await page.getByLabel("Search jobs").fill("no such job");
  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(page.getByLabel("Search jobs")).toHaveValue("");
  await page.getByRole("link", { name: "Runs", exact: true }).click();
  await expect(page).toHaveURL(/runs\?project=17/);
  await page.getByRole("button", { name: /Publish/ }).click();
  await expect(page.getByText("Waiting for a runner")).toBeVisible();
  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByRole("button", { name: "Dark", exact: true }).click();
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.setViewportSize({ width: 390, height: 844 });
  for (const name of [
    "Overview",
    "Runs",
    "Workers",
    "Pull requests",
    "Settings",
  ]) {
    await page.getByRole("link", { name, exact: true }).click();
    await expect(
      page.getByRole("heading", { name, exact: true }).first(),
    ).toBeVisible();
    await expect(
      page.getByText(/Loading (runs|activity|workers|pull requests)/),
    ).toHaveCount(0);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(390);
  }
});
