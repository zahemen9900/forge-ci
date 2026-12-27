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
          role: "maintainer",
          active: true,
          sync_status: "done",
        },
        {
          id: 12,
          name: "acme/two",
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
  await page.getByLabel("Repository").selectOption("12");
  await expect(page.getByText("No pull requests yet")).toBeVisible();
  await expect(page.getByRole("button", { name: "Refresh" })).toHaveCount(0);
  await page.getByLabel("Repository").selectOption("11");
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
