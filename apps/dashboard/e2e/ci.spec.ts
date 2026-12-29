import { test, expect, type Page } from "@playwright/test";

const sha = "3f9bc4ea".repeat(5);
const digest = "507d1730".repeat(8);
const created = 1798350400;
async function fixture(page: Page) {
  await page.route("**/health/ready", (route) =>
    route.fulfill({
      json: {
        status: "ok",
        checks: [{ name: "database", status: "ok", detail: null }],
      },
    }),
  );
  const requests: { path: string; body: unknown }[] = [];
  const cursors: string[] = [];
  let mode = "active";
  let status = "blocked";
  let attemptStatus = "running";
  const build = () => ({
    id: "run-1",
    project_id: 11,
    sha,
    number: 42,
    pipeline: "verify",
    pipeline_digest: digest,
    status,
    created,
    jobs:
      status === "blocked"
        ? []
        : [
            {
              id: "lint",
              name: "Lint",
              status: "succeeded",
              needs: [],
              attempts: [],
              cpu: 1,
              memory_mb: 512,
            },
            {
              id: "unit",
              name: "Unit tests (python=3.12)",
              status: attemptStatus,
              needs: ["Lint"],
              cpu: 2,
              memory_mb: 1024,
              attempts: [
                {
                  id: "first",
                  status: "failed",
                  worker: "linux-01",
                  started: created,
                  ended: created + 20,
                  steps: [
                    { name: "Run tests", status: "failed", exit_code: 1 },
                  ],
                },
                {
                  id: "next",
                  status: attemptStatus,
                  worker: "linux-01",
                  started: created + 20,
                  ended: null,
                  steps: [],
                },
              ],
            },
          ],
  });
  await page.route("**/api/v1/**", (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname.slice("/api/v1/".length);
    const json = (value: unknown) => route.fulfill({ json: value });
    if (req.method() === "POST") {
      expect(req.headers()["x-csrf-token"]).toBe("session-only");
      expect(req.headers()["idempotency-key"]).toBeTruthy();
      expect(req.headers()["origin"]).toBe(url.origin);
      requests.push({ path: path + url.search, body: req.postDataJSON() });
    }
    if (path === "session")
      return json({
        configured: true,
        login: "sam",
        cache_id: "fixture",
        csrf: "session-only",
      });
    if (path.endsWith("/actions"))
      return json({ enabled: false, jobs: [], runs_on: [], failure: null });
    if (path === "projects")
      return json([
        {
          id: 11,
          name: "acme/retrieval",
          active: true,
          has_runs: true,
          role: "administrator",
        },
        {
          id: 12,
          name: "acme/docs",
          active: true,
          has_runs: true,
          role: "viewer",
        },
      ]);
    if (path === "projects/11/pulls")
      return json([
        { head_sha: sha, title: "Fix index tests", number: 42, fork: false },
        { head_sha: sha, title: "External change", number: 43, fork: true },
      ]);
    if (path === "projects/11/pipelines")
      return json([{ name: "Verify changes", id: "verify", digest }]);
    if (path === "projects/12/runs") return json([]);
    if (path === "projects/11/runs")
      return json(
        req.method() === "POST"
          ? build()
          : [
              build(),
              {
                ...build(),
                id: "run-0",
                jobs: [],
                number: 41,
                status: "succeeded",
                created: created - 1200,
              },
            ],
      );
    if (path === "runs/older")
      return json({
        ...build(),
        id: "older",
        number: 4,
        jobs: [],
        status: "failed",
      });
    if (path === "runs/foreign")
      return json({ ...build(), id: "foreign", project_id: 12 });
    if (path === "runs/run-1/approve") {
      status = "running";
      return json(build());
    }
    if (path === "runs/run-1/cancel") {
      status = attemptStatus = "canceled";
      return json(build());
    }
    if (path === "runs/run-1/retry") {
      status = "blocked";
      return json(build());
    }
    if (path.endsWith("/artifacts"))
      return json(
        status === "blocked"
          ? []
          : [
              {
                id: "archive",
                attempt_id: "first",
                path: "reports/junit.xml",
                size: 2080,
                sha256: digest,
                junit: { tests: 32, failures: 1 },
              },
            ],
      );
    if (path === "jobs/unit/logs/stream") {
      const cursor = url.searchParams.get("after")!;
      cursors.push(cursor);
      const row = {
        seq: cursor === "0" ? 1 : 2,
        created: created + 21,
        step: "Test",
        text:
          cursor === "0"
            ? "Collecting tests…"
            : "<script>alert(1)</script> · Running 32 tests",
      };
      return route.fulfill({
        contentType: "text/event-stream",
        body:
          "id: " +
          row.seq +
          "\ndata: " +
          JSON.stringify(row) +
          "\n\n" +
          (cursor === "0" ? "" : "event: end\ndata: {}\n\n"),
      });
    }
    if (path === "jobs/unit/logs") {
      if (url.searchParams.get("attempt_id") !== "first") return json([]);
      return json(
        url.searchParams.get("after") === "0"
          ? Array.from({ length: 200 }, (_, i) => ({
              seq: i + 1,
              created,
              step: "Test",
              text:
                i === 0
                  ? "x".repeat(300)
                  : "Checking index shard " + i + " of 200",
            }))
          : [{ seq: 201, created, step: "Test", text: "Assertion failed" }],
      );
    }
    if (path.startsWith("workers/")) {
      mode = path.endsWith("pause")
        ? "paused"
        : path.endsWith("drain")
          ? "draining"
          : "active";
      return json({ ok: true });
    }
    if (path === "workers")
      return json([
        {
          id: "linux-01",
          mode,
          ready: true,
          reason: "ok",
          online: true,
          capabilities: ["docker", "python"],
          free_mb: 5120,
          last_seen: created + 20,
        },
        {
          id: "linux-02",
          mode: "draining",
          ready: false,
          reason: "runtime",
          online: false,
          capabilities: ["docker"],
          free_mb: 1000,
          last_seen: created,
        },
      ]);
    if (path === "storage")
      return json({
        artifacts: 8192,
        logs: 4096,
        cache: null,
        unmeasured: 2,
        network: null,
      });
    return route.fulfill({ status: 404 });
  });
  return { requests, cursors };
}

async function capture(page: Page, name: string) {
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

test("run lifecycle, stream resume, paginated history, worker controls and project isolation", async ({
  page,
}) => {
  const { requests, cursors } = await fixture(page);
  const button = (name: string) =>
    page.getByRole("button", { name, exact: true });
  await page.goto("/runs");
  await button("New run").click();
  await expect(
    page.getByRole("option", { name: /Fork unavailable/ }),
  ).toBeDisabled();
  await page
    .getByRole("combobox", { name: "Pull request", exact: true })
    .selectOption({ index: 1 });
  await page
    .getByRole("combobox", { name: "Pipeline", exact: true })
    .selectOption({ index: 1 });
  await button("Start run").click();
  await expect(button("Start run")).toHaveCount(0);
  expect(requests[0]).toEqual({
    path: "projects/11/runs",
    body: { sha, pipeline_digest: digest, pipeline: "verify", number: 42 },
  });
  await button("Approve run").focus();
  await page.keyboard.press("Enter");
  await button("Reconnect").click();
  await expect(page.locator("pre")).toContainText("<script>alert(1)</script>");
  await expect(page.locator("pre")).toContainText("Collecting");
  expect(cursors).toEqual(["0", "1"]);
  expect(requests[1]).toEqual({
    path: "runs/run-1/approve",
    body: { sha, pipeline_digest: digest },
  });
  await expect(page.getByText(/32 tests · 1 failure/)).toBeVisible();
  await expect(
    page.getByRole("link", { name: "reports/junit.xml" }),
  ).toHaveAttribute("href", "/api/v1/artifacts/archive/download");
  await capture(page, "runs");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await button("Switch to dark theme").click();
  await page.getByLabel("Attempt", { exact: true }).selectOption("first");
  await expect(page.locator("pre")).toContainText("Assertion failed");
  await expect(page.locator("pre")).not.toContainText("Collecting");
  await capture(page, "narrow-runs");
  await page.getByLabel("Search logs").fill("assertion");
  await expect(page.locator("pre")).not.toContainText("xxxx");
  const downloaded = page.waitForEvent("download");
  await button("Download loaded logs").click();
  expect((await downloaded).suggestedFilename()).toBe("attempt-first.txt");
  await page.getByRole("link", { name: "Workers" }).click();
  await expect(page.getByText("Offline").first()).toBeVisible();
  await expect(page.getByText("5 GiB")).toBeVisible();
  await expect(page.getByRole("link", { name: /Unit tests/ })).toBeVisible();
  await capture(page, "narrow-workers");
  await page.setViewportSize({ width: 1280, height: 850 });
  await button("Switch to light theme").click();
  await capture(page, "workers");
  await button("Pause").first().click();
  const server = page.getByRole("region", { name: "linux-01" });
  await expect(server.getByText("Paused")).toBeVisible();
  await button("Drain").click();
  await expect(server.getByText("Draining")).toBeVisible();
  await button("Resume").click();
  await expect(server.getByText("Active")).toBeVisible();
  await page.getByRole("link", { name: /Unit tests/ }).click();
  await button("Cancel run").click();
  await button("Retry run").click();
  await expect(button("Approve run")).toBeVisible();
  expect(requests.slice(2).map((r) => r.path)).toEqual([
    "workers/linux-01/pause?project_id=11",
    "workers/linux-01/drain?project_id=11",
    "workers/linux-01/resume?project_id=11",
    "runs/run-1/cancel",
    "runs/run-1/retry",
  ]);
  await page.getByRole("combobox", { name: "Repository" }).click();
  await page.getByRole("option").nth(1).click();
  await expect(page.getByText("No runs yet")).toBeVisible();
  await expect(button("New run")).toHaveCount(0);
  await expect(page.getByText(sha)).toHaveCount(0);
  await page.goto("/runs?project=11&run=older");
  await expect(
    page.getByRole("heading", { name: "verify · PR #4", exact: true }),
  ).toBeVisible();
  await page.goto("/runs?project=11&run=foreign");
  await expect(page.getByRole("alert")).toContainText(
    "This run is unavailable",
  );
  await page.goto("/runs?project=11&run=missing");
  await expect(page.getByRole("alert")).toContainText(
    "This run is unavailable",
  );
  await expect(button("Cancel run")).toHaveCount(0);
  await page.goto("/workers?project=12");
  await expect(page.getByRole("region", { name: "linux-01" })).toBeVisible();
  await expect(button("Pause")).toHaveCount(0);
  await expect(button("Resume")).toHaveCount(0);
  await expect(button("Drain")).toHaveCount(0);
});

test("Actions steps expand inline and collapse back to the job log", async ({
  page,
}) => {
  await fixture(page);
  await page.route("**/projects/11/actions", (route) =>
    route.fulfill({
      json: {
        enabled: true,
        runs_on: ["self-hosted"],
        failure: null,
        jobs: [
          {
            id: 1,
            name: "Build",
            workflow: "CI",
            sha,
            branch: "main",
            created,
            started: created,
            completed: created + 10,
            status: "completed",
            conclusion: "success",
            runnable: true,
            url: "https://github.com/acme/retrieval/actions/runs/1/job/1",
          },
        ],
      },
    }),
  );
  let release!: () => void;
  const response = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/projects/11/actions/1*", async (route) => {
    const step = new URL(route.request().url()).searchParams.get("step");
    if (step === "1") await response;
    return route.fulfill({
      json: {
        steps: ["Set up job", "Checkout"].map((name, i) => ({
          name,
          number: i + 1,
          status: "completed",
          conclusion: "success",
        })),
        logs: step ? "Output for " + step : "Full job output",
        log_state: "available",
      },
    });
  });
  await page.goto("/runs?project=11&job=1");
  const setup = page.getByRole("button", { name: /Set up job/ });
  await setup.click();
  await expect(setup).toHaveAttribute("aria-expanded", "true");
  const panel = setup.locator("+ div");
  await expect(panel.getByRole("status")).toBeAttached();
  const before = await panel.boundingBox();
  release();
  await expect(panel.locator("pre")).toHaveText("Output for 1");
  expect(await panel.boundingBox()).toEqual(before);
  const checkout = page.getByRole("button", { name: /Checkout/ });
  await checkout.press("Enter");
  await expect(setup).toHaveAttribute("aria-expanded", "false");
  await expect(checkout.locator("+ div pre")).toHaveText("Output for 2");
  await checkout.click();
  await expect(page.getByText("Full job output")).toBeVisible();
});

test("workflows open as a graph, and a run fills the page", async ({
  page,
}) => {
  await fixture(page);
  const now = Math.floor(Date.now() / 1000);
  const job = (
    id: number,
    run: number,
    name: string,
    start: number,
    end: number | null,
  ) => ({
    id,
    run_id: run,
    name,
    workflow: "CI",
    event: "push",
    sha,
    branch: "main",
    created: start,
    started: start,
    completed: end,
    status: end ? "completed" : "in_progress",
    conclusion: end ? "success" : null,
    runnable: true,
    url: `https://github.com/acme/retrieval/actions/runs/${run}/job/${id}`,
  });
  const old = now - 5000;
  const jobs = [
    job(22, 2, "Test", now - 20, null),
    job(21, 2, "Build", now - 80, now - 20),
    job(13, 1, "Deploy", old + 660, old + 670),
    job(12, 1, "Test", old + 60, old + 660),
    job(11, 1, "Build", old, old + 60),
  ];
  let failure: string | null = null;
  await page.route("**/projects/11/actions", (route) =>
    route.fulfill({
      json: { enabled: true, runs_on: ["self-hosted"], failure, jobs },
    }),
  );
  await page.route("**/projects/11/actions/*", (route) =>
    route.fulfill({
      json: { steps: [], logs: "Done", log_state: "available" },
    }),
  );
  const stage = (name: RegExp) =>
    page.locator("button.flow-stage").and(page.getByRole("button", { name }));
  await page.goto("/runs?project=11");
  await expect(page.getByRole("heading", { name: /All jobs/ })).toBeVisible();
  await page.getByRole("button", { name: /^CI 2 runs/ }).click();
  await expect(stage(/^Build, succeeded/)).toBeEnabled();
  await expect(stage(/^Test, running.*About 9m/)).toBeEnabled();
  // Only the last successful run says that this one is still to come.
  await expect(stage(/^Deploy, waiting/)).toBeDisabled();
  await expect(page.locator(".react-flow__edge")).toHaveCount(3);

  const view = page.locator(".react-flow__viewport");
  const before = await view.getAttribute("style");
  await page.getByRole("button", { name: "Zoom In" }).click();
  await expect(view).not.toHaveAttribute("style", before!);

  const details = page.getByRole("complementary", { name: "Job details" });
  await stage(/^Build/).click();
  await expect(details.getByRole("heading", { name: "Build" })).toBeVisible();
  await page.getByRole("button", { name: "Open run" }).click();
  await expect(details.getByText("No step selected")).toBeVisible();
  await expect(page.getByLabel("Run details")).toContainText("1 of 3");
  await capture(page, "run");
  await stage(/^Test/).click();
  await expect(details).toContainText("ETA");
  await expect(
    details.getByRole("link", { name: "View logs on GitHub" }),
  ).toHaveAttribute("href", jobs[0].url);
  await expect(page).toHaveURL(/actions=2&job=22/);
  await page.setViewportSize({ width: 390, height: 844 });
  await capture(page, "narrow-run");
  await page.getByRole("button", { name: "CI", exact: true }).click();
  await page.getByRole("button", { name: "Close workflow" }).click();
  await expect(page.getByRole("heading", { name: /All jobs/ })).toBeVisible();

  await page.goto("/?project=11");
  await page.locator(".job-line button").last().click();
  const dialog = page.getByRole("dialog", { name: "Job details" });
  await expect(dialog).toContainText("Total time1m 0s");
  await dialog.getByRole("link", { name: "View in runs" }).click();
  await expect(details.getByRole("heading", { name: "Build" })).toBeVisible();

  // On a phone, choosing another stage brings it into the canvas at a readable size.
  for (let i = 0; i < 8; i++)
    jobs.push(job(30 + i, 1, `Check ${i}`, old + 60, old + 600));
  await page.setViewportSize({ width: 360, height: 640 });
  await page.goto("/runs?project=11&actions=1&job=30");
  const inside = (name: RegExp) =>
    stage(name).evaluate((el) => {
      const box = el.getBoundingClientRect();
      const canvas = el.closest(".react-flow")!.getBoundingClientRect();
      return (
        box.width > 120 &&
        box.left >= canvas.left &&
        box.right <= canvas.right &&
        box.top >= canvas.top &&
        box.bottom <= canvas.bottom
      );
    });
  await expect.poll(() => inside(/^Check 0/)).toBe(true);
  expect(await inside(/^Check 7/)).toBe(false);
  await stage(/^Check 7/).evaluate((el: HTMLElement) => el.click());
  await expect(page).toHaveURL(/job=37/);
  await expect.poll(() => inside(/^Check 7/)).toBe(true);

  // A sync problem does not squeeze the graph into the list's column.
  failure = "provider_error";
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto("/runs?project=11&workflow=CI");
  await expect(page.getByRole("alert")).toBeVisible();
  const graph = page.getByRole("region", { name: "CI workflow" });
  expect((await graph.boundingBox())!.width).toBeGreaterThan(600);

  // Near the bottom of the window, the status menu opens upwards.
  await page.setViewportSize({ width: 1280, height: 330 });
  await page.goto("/runs?project=11");
  const status = page.getByRole("combobox", { name: "Job status" });
  await status.evaluate((el) => el.scrollIntoView({ block: "end" }));
  await status.focus();
  await status.press("ArrowDown");
  // Every status of these jobs, and all of them together.
  await expect(page.getByRole("option")).toHaveCount(3);
  for (const option of await page.getByRole("option").all())
    await expect(option).toBeInViewport({ ratio: 0.9 });
});

test("server details refresh for admins and stay private for viewers", async ({
  page,
}) => {
  await fixture(page);
  let requests = 0;
  await page.route("**/projects/*/server", (route) =>
    route.fulfill({
      json: {
        system: "Linux",
        architecture: "x86_64",
        cpus: 8,
        load: ++requests,
        uptime: 86400,
        disk_total: 2 ** 30,
        disk_free: 2 ** 29,
        memory_total: null,
        memory_available: null,
      },
    }),
  );
  await page.goto("/runs?project=11");
  await expect(
    page.getByText("administrator", { exact: true }).first(),
  ).toBeVisible();
  expect(requests).toBe(0);
  const button = page.getByRole("button", { name: "View server details" });
  await button.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Server details" });
  await expect(dialog.getByText("Linux · x86_64")).toBeVisible();
  await expect(dialog.getByRole("progressbar")).toHaveAttribute(
    "value",
    String(2 ** 29),
  );
  await dialog.getByRole("button", { name: "Refresh" }).click();
  await expect.poll(() => requests).toBe(2);
  await page.keyboard.press("Escape");
  await expect(button).toBeFocused();
  await page.goto("/runs?project=12");
  await expect(page.getByText("viewer", { exact: true }).first()).toBeVisible();
  await button.click();
  await expect(
    dialog.getByText(/available to project administrators/),
  ).toBeVisible();
  expect(requests).toBe(2);
});
