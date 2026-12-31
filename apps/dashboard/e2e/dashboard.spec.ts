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
  await page.route("**/api/v1/projects/11/pulls**", (route) => {
    const pathname = new URL(route.request().url()).pathname;
    if (pathname.endsWith("/detail")) return route.fulfill({ status: 404 });
    return route.fulfill({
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
    });
  });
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
  await page.getByRole("button", { name: "Improve retrieval tests" }).click();
  await expect(
    page.getByRole("heading", { name: /Improve retrieval tests/ }),
  ).toBeVisible();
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
  await page.getByRole("button", { name: "Pull requests" }).click();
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
  await expect(page.getByLabel("Job status")).toHaveText("Failed");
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

test("closed pull requests stay listed, and their older runs open", async ({
  page,
}) => {
  const now = Math.floor(Date.now() / 1000);
  const base = { author: "ama", base_sha: "b".repeat(40), fork: false };
  const pull = { ...base, draft: false, simulated_lanes: [] };
  const done = { status: "completed", conclusion: "success", runnable: true };
  const run = {
    id: 900,
    workflow: "CI",
    sha: "a".repeat(40),
    created: now - 90000,
    completed: now - 89900,
    states: [done],
  };
  const list = [
    { ...pull, number: 9, title: "Still open", ref: "nine", state: "open" },
    {
      ...pull,
      number: 8,
      title: "Merged work",
      ref: "eight",
      head_sha: run.sha,
      state: "closed",
      closed: now - 80000,
      merged: now - 80000,
      runs: [
        run,
        { ...run, id: 899, states: [{ ...done, conclusion: "failure" }] },
      ],
    },
  ];
  await page.route("**/health/ready", (route) =>
    route.fulfill({ json: { status: "ok", checks: [] } }),
  );
  await page.route("**/api/v1/**", (route) => {
    const url = new URL(route.request().url());
    const json = (value: unknown) => route.fulfill({ json: value });
    switch (url.pathname.slice("/api/v1/".length)) {
      case "session":
        return json({ configured: true, login: "x", cache_id: "x", csrf: "x" });
      case "projects":
        return json([
          { id: 5, name: "a/b", active: true, has_runs: true, role: "viewer" },
        ]);
      case "projects/5/pulls/4":
      case "projects/5/pulls/4/detail":
        return route.fulfill({ status: 404 });
      case "projects/5/pulls/3":
        return json({ ...list[1], number: 3, title: "On a later page" });
      case "projects/5/pulls/3/detail":
      case "projects/5/pulls/8/detail":
        return route.fulfill({ status: 404 });
      case "projects/5/pulls": {
        const state = url.searchParams.get("state");
        return json(list.filter((p) => state === "all" || p.state === state));
      }
      case "projects/5/actions":
        if (url.searchParams.get("run") === "901")
          return route.fulfill({ status: 503 });
        return json({
          enabled: true,
          runs_on: ["self-hosted", "forge"],
          failure: null,
          // Only asking for the run finds it.
          jobs:
            url.searchParams.get("run") === "900"
              ? [
                  {
                    ...done,
                    id: 1,
                    run_id: 900,
                    workflow: "CI",
                    name: "Test",
                    branch: "eight",
                    sha: run.sha,
                    url: "https://github.com/a/b/actions/runs/900/job/1",
                    created: run.created,
                    started: run.created,
                    completed: run.completed,
                    pull: 8,
                    worker: "vps-2",
                  },
                ]
              : [],
        });
      default:
        return json([]);
    }
  });
  await page.goto("/pulls");
  await expect(page.getByText("Still open")).toBeVisible();
  await page.getByRole("button", { name: "Closed", exact: true }).click();
  await expect(page.getByText("Still open")).toHaveCount(0);
  const strip = page.getByRole("group", { name: "Runs of #8" });
  await expect(strip.getByRole("button")).toHaveCount(2);
  await strip.getByRole("button").last().hover();
  await expect(page.getByRole("tooltip")).toContainText("Succeeded1m 40s");
  await page.getByRole("button", { name: "Merged work" }).click();
  await expect(
    page.getByRole("heading", { name: /Merged work/ }),
  ).toBeVisible();
  await page.getByRole("link", { name: /Open run/ }).click();
  await expect(page).toHaveURL(/runs\?project=5&actions=900/);
  await expect(page.getByRole("heading", { name: "CI #900" })).toBeVisible();
  await page.getByRole("button", { name: /^Test/ }).click();
  await expect(page.getByLabel("Job details")).toContainText("vps-2");
  // Link from a run opens the pull request's own view.
  await page.getByRole("link", { name: "#8" }).click();
  await expect(
    page.getByRole("heading", { name: /Merged work/ }),
  ).toBeVisible();
  // A link can name one that the current page of the list does not have.
  await page.goto("/pulls?project=5&pull=3");
  await expect(
    page.getByRole("heading", { name: /On a later page/ }),
  ).toBeVisible();
  // A failed request is not mistaken for something that is gone.
  await page.goto("/pulls?project=5&pull=4");
  await expect(page.getByRole("alert")).toContainText("#4 could not be loaded");
  await page.goto("/runs?project=5&actions=901");
  await expect(page.getByRole("alert")).toContainText("Unable to load");
});

test("pull request detail view shows commits, comments, reviews, and diffs", async ({
  page,
}) => {
  const now = Math.floor(Date.now() / 1000);
  const sha = "a".repeat(40);
  const detail = {
    number: 132,
    title: "Translate uploaded signing videos up to 10 minutes",
    body: "## Summary\n- [x] Chunk video decoding\n- [x] Merge transcripts\n\nSee [design doc](https://github.com/acme/app).",
    author: "zahemen9900",
    state: "open",
    draft: false,
    head_sha: sha,
    base_sha: "b".repeat(40),
    ref: "claude/long-signing-videos",
    base_ref: "main",
    fork: false,
    created: now - 7200,
    updated: now - 1800,
    closed: null,
    merged: null,
    merged_by: null,
    mergeable_state: "clean",
    labels: [{ name: "sign2text", color: "ef581d" }],
    assignees: ["zahemen9900"],
    requested_reviewers: ["ama"],
    additions: 48,
    deletions: 12,
    changed_files: 2,
    commits_count: 2,
    url: "https://github.com/acme/app/pull/132",
    simulated_lanes: [],
    runs: [
      {
        id: 700,
        workflow: "CI",
        sha,
        created: now - 1200,
        completed: now - 1020,
        states: [{ status: "completed", conclusion: "success", runnable: true }],
      },
    ],
    jobs: [
      {
        id: 701,
        run_id: 700,
        workflow: "CI",
        name: "Backend tests",
        status: "completed",
        conclusion: "success",
        runnable: true,
        sha,
        created: now - 1200,
        started: now - 1190,
        completed: now - 1020,
        worker: "vps-1",
        url: "https://github.com/acme/app/actions/runs/700/job/701",
      },
    ],
    commits: [
      {
        sha,
        message: "feat: chunk signing video translation\n\nHandles up to 10m uploads.",
        author: "zahemen9900",
        author_name: "Zahemen",
        authored: now - 3600,
        url: "https://github.com/acme/app/commit/" + sha,
      },
    ],
    commits_truncated: false,
    files: [
      {
        filename: "apps/api/video/chunker.py",
        status: "modified",
        additions: 36,
        deletions: 12,
        changes: 48,
        patch:
          "@@ -10,4 +10,5 @@ def decode_chunks(video):\n     limit = 60\n-    max_minutes = 2\n+    max_minutes = 10\n+    overlap_sec = 1.5\n     return split(video, max_minutes)\n",
        url: "https://github.com/acme/app/blob/aaa/apps/api/video/chunker.py",
      },
      {
        filename: "docs/video-limits.md",
        status: "added",
        additions: 12,
        deletions: 0,
        changes: 12,
        patch: "@@ -0,0 +1,2 @@\n+# Long Videos\n+Supports up to 10 minutes.\n",
        url: "https://github.com/acme/app/blob/aaa/docs/video-limits.md",
      },
    ],
    files_truncated: false,
    comments: [
      {
        id: 1,
        author: "ama",
        author_association: "COLLABORATOR",
        body: "Tested a 9-minute clip — memory stayed flat!",
        created: now - 900,
        url: "https://github.com/acme/app/pull/132#issuecomment-1",
      },
    ],
    comments_truncated: false,
    reviews: [
      {
        id: 2,
        author: "ama",
        state: "APPROVED",
        body: "Clean implementation.",
        submitted: now - 600,
        commit_sha: sha,
        url: "https://github.com/acme/app/pull/132#pullrequestreview-2",
      },
    ],
    review_comments: [
      {
        id: 3,
        review_id: 2,
        author: "ama",
        body: "Great choice on the 1.5s overlap window.",
        path: "apps/api/video/chunker.py",
        line: 13,
        original_line: 13,
        side: "RIGHT",
        diff_hunk: "@@ -10,4 +10,5 @@ def decode_chunks(video):\n+    overlap_sec = 1.5",
        created: now - 650,
        outdated: false,
        url: "https://github.com/acme/app/pull/132#discussion_r3",
      },
    ],
    review_comments_truncated: false,
    github_available: true,
    github_error: null,
  };
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname.slice(8);
    if (path === "session")
      return route.fulfill({
        json: { configured: true, login: "zahemen9900", cache_id: "z", csrf: "x" },
      });
    if (path === "projects")
      return route.fulfill({
        json: [
          {
            id: 5,
            name: "acme/app",
            active: true,
            has_runs: true,
            role: "administrator",
          },
        ],
      });
    if (path === "projects/5/pulls")
      return route.fulfill({
        json: [
          {
            number: 132,
            title: detail.title,
            author: detail.author,
            state: "open",
            draft: false,
            head_sha: sha,
            base_sha: detail.base_sha,
            ref: detail.ref,
            fork: false,
            simulated_lanes: [],
            runs: detail.runs,
          },
        ],
      });
    if (path === "projects/5/pulls/132/detail")
      return route.fulfill({ json: detail });
    return route.fulfill({ json: [] });
  });

  await page.goto("/pulls/132?project=5");
  await expect(
    page.getByRole("heading", { name: /Translate uploaded signing videos/ }),
  ).toBeVisible();
  await expect(page.getByText("2 of 2 tasks")).toBeVisible();
  await expect(page.getByText("Backend tests")).toBeVisible();
  await expect(page.getByText("Tested a 9-minute clip")).toBeVisible();
  await expect(page.getByText("Clean implementation.")).toBeVisible();

  // Switch to Files changed tab via review comment jump button.
  await page.getByRole("button", { name: "View in diff" }).click();
  await expect(
    page.getByRole("tab", { name: /Files changed/ }),
  ).toHaveAttribute("aria-selected", "true");
  await expect(
    page.getByText("Great choice on the 1.5s overlap window."),
  ).toBeVisible();
  await page.getByRole("button", { name: "Split" }).click();
  await expect(page.getByRole("button", { name: "Split" })).toHaveAttribute(
    "aria-pressed",
    "true",
  );

  // Commits tab
  await page.getByRole("tab", { name: /Commits/ }).click();
  await expect(
    page.getByText("feat: chunk signing video translation"),
  ).toBeVisible();

  // No horizontal overflow on a narrow phone viewport.
  await page.setViewportSize({ width: 390, height: 844 });
  for (const tabName of [/Overview/, /Commits/, /Checks & CI/, /Files changed/]) {
    await page.getByRole("tab", { name: tabName }).click();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
      `mobile overflow on ${tabName}`,
    ).toBe(true);
  }
});

test("navigating across pages and pull requests reuses cached data without reloading", async ({
  page,
}) => {
  const now = Math.floor(Date.now() / 1000);
  const sha = "d".repeat(40);
  const counts: Record<string, number> = {};
  let version = 1;
  await page.route("**/api/v1/**", (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.slice(8);
    const key = path + (url.searchParams.get("refresh") ? "?refresh=1" : "");
    counts[key] = (counts[key] ?? 0) + 1;
    if (path === "session")
      return route.fulfill({
        json: { configured: true, login: "alice", cache_id: "alice-1", csrf: "x" },
      });
    if (path === "projects")
      return route.fulfill({
        json: [
          {
            id: 5,
            name: "acme/app",
            active: true,
            has_runs: true,
            role: "administrator",
          },
        ],
      });
    if (path === "projects/5/pulls")
      return route.fulfill({
        json: [
          {
            number: 132,
            title: "Cached pull request",
            author: "alice",
            state: "open",
            draft: false,
            head_sha: sha,
            base_sha: "b".repeat(40),
            ref: "feat/cache",
            fork: false,
            simulated_lanes: [],
            runs: [],
          },
        ],
      });
    if (path === "projects/5/pulls/132/detail") {
      if (url.searchParams.get("refresh") === "1") version = 2;
      return route.fulfill({
        json: {
          number: 132,
          title:
            version === 1
              ? "Cached pull request"
              : "Refreshed pull request",
          body: "Cached body",
          author: "alice",
          state: "open",
          draft: false,
          head_sha: sha,
          base_sha: "b".repeat(40),
          ref: "feat/cache",
          base_ref: "main",
          fork: false,
          created: now - 3600,
          updated: now - 100,
          closed: null,
          merged: null,
          merged_by: null,
          mergeable_state: "clean",
          labels: [],
          assignees: [],
          requested_reviewers: [],
          additions: 5,
          deletions: 1,
          changed_files: 1,
          commits_count: 1,
          url: "https://github.com/acme/app/pull/132",
          simulated_lanes: [],
          runs: [],
          jobs: [],
          commits: [],
          commits_truncated: false,
          files: [],
          files_truncated: false,
          comments: [],
          comments_truncated: false,
          reviews: [],
          review_comments: [],
          review_comments_truncated: false,
          github_available: true,
          github_error: null,
        },
      });
    }
    if (path === "projects/5/actions")
      return route.fulfill({
        json: { enabled: true, runs_on: ["self-hosted"], failure: null, jobs: [] },
      });
    if (path === "storage")
      return route.fulfill({
        json: { cache: 1024, logs: 0, artifacts: 0, unmeasured: 0, network: null },
      });
    return route.fulfill({ json: [] });
  });

  // Load Pull requests list -> open PR #132 -> visit Overview & Workers -> return to Pull requests & PR #132.
  await page.goto("/pulls?project=5");
  await expect(page.getByText("Cached pull request")).toBeVisible();
  await page.getByRole("button", { name: "Cached pull request" }).click();
  await expect(
    page.getByRole("heading", { name: /Cached pull request/ }),
  ).toBeVisible();

  await page.getByRole("link", { name: "Overview", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await page.getByRole("link", { name: "Workers", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Workers", exact: true }),
  ).toBeVisible();

  await page.getByRole("link", { name: "Pull requests", exact: true }).click();
  await expect(page.getByText("Cached pull request")).toBeVisible();
  await page.getByRole("button", { name: "Cached pull request" }).click();
  await expect(
    page.getByRole("heading", { name: /Cached pull request/ }),
  ).toBeVisible();

  // Neither the PR list nor the PR detail view refetched on navigation back.
  expect(counts["projects/5/pulls"]).toBe(1);
  expect(counts["projects/5/pulls/132/detail"]).toBe(1);

  // Explicit Refresh bypasses cache with refresh=1 and updates the view in place.
  await page.getByRole("button", { name: "Refresh" }).click();
  await expect(
    page.getByRole("heading", { name: /Refreshed pull request/ }),
  ).toBeVisible();
  expect(counts["projects/5/pulls/132/detail?refresh=1"]).toBe(1);
});

test("pull request list filters by search text and CI status and preserves filters on back", async ({
  page,
}) => {
  const now = Math.floor(Date.now() / 1000);
  const sha = "e".repeat(40);
  const pulls = [
    {
      number: 132,
      title: "Translate uploaded signing videos",
      author: "zahemen9900",
      state: "open",
      draft: false,
      head_sha: sha,
      base_sha: "b".repeat(40),
      ref: "claude/long-signing-videos",
      fork: false,
      simulated_lanes: [],
      runs: [
        {
          id: 1,
          workflow: "CI",
          sha,
          created: now - 300,
          completed: now - 100,
          states: [{ status: "completed", conclusion: "success", runnable: true }],
        },
      ],
    },
    {
      number: 128,
      title: "Exp 13 multiview pipeline",
      author: "zahemen9900",
      state: "open",
      draft: false,
      head_sha: sha,
      base_sha: "b".repeat(40),
      ref: "codex/exp13-pipeline",
      fork: false,
      simulated_lanes: [],
      runs: [
        {
          id: 2,
          workflow: "CI",
          sha,
          created: now - 200,
          completed: now - 50,
          states: [{ status: "completed", conclusion: "failure", runnable: true }],
        },
      ],
    },
  ];
  await page.route("**/api/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname.slice(8);
    if (path === "session")
      return route.fulfill({
        json: { configured: true, login: "zahemen9900", cache_id: "z", csrf: "x" },
      });
    if (path === "projects")
      return route.fulfill({
        json: [{ id: 5, name: "acme/app", active: true, has_runs: true, role: "administrator" }],
      });
    if (path === "projects/5/pulls") return route.fulfill({ json: pulls });
    if (path === "projects/5/pulls/128/detail")
      return route.fulfill({ status: 404 });
    return route.fulfill({ json: [] });
  });

  await page.goto("/pulls?project=5");
  await expect(page.getByText("Translate uploaded signing videos")).toBeVisible();
  await expect(page.getByText("Exp 13 multiview pipeline")).toBeVisible();

  // Filter by CI status -> Failing
  await page.getByRole("button", { name: /Failing/ }).click();
  await expect(page.getByText("Exp 13 multiview pipeline")).toBeVisible();
  await expect(page.getByText("Translate uploaded signing videos")).toHaveCount(0);

  // Open PR #128 and go Back -> filter is preserved.
  await page.getByRole("button", { name: "Exp 13 multiview pipeline" }).click();
  await expect(page.getByRole("heading", { name: /Exp 13 multiview pipeline/ })).toBeVisible();
  await page.getByRole("button", { name: "Pull requests" }).click();
  await expect(page.getByRole("button", { name: /Failing/ })).toHaveAttribute("aria-pressed", "true");

  // Search by branch prefix -> claude/
  await page.getByRole("button", { name: "Any CI" }).click();
  await page.getByLabel("Filter pull requests").fill("claude/");
  await expect(page.getByText("Translate uploaded signing videos")).toBeVisible();
  await expect(page.getByText("Exp 13 multiview pipeline")).toHaveCount(0);
});
