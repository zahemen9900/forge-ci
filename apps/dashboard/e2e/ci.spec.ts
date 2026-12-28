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
  await expect(page.getByText("Paused")).toBeVisible();
  await button("Drain").first().click();
  await expect(page.getByText("Draining")).toHaveCount(2);
  await button("Resume").first().click();
  await expect(page.getByText("Active")).toBeVisible();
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
  await expect(page.getByText("linux-01")).toBeVisible();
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
  await page.goto("/runs?project=11");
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
