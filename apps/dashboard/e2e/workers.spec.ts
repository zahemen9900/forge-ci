import { test, expect, type Page } from "@playwright/test";

type Extra = { online: boolean; last_seen: number } | null;

async function fixture(page: Page, role = "administrator") {
  const state: { extra: Extra; preferred: string } = {
    extra: null,
    preferred: "vps",
  };
  const posts: string[] = [];
  const now = Math.floor(Date.now() / 1000);
  const worker = {
    mode: "active",
    ready: true,
    reason: "ready",
    capabilities: ["linux"],
    free_mb: 6800,
  };
  await page.route("**/health/ready", (route) =>
    route.fulfill({ json: { status: "ok", checks: [] } }),
  );
  await page.route("**/api/v1/**", (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.slice("/api/v1/".length);
    const json = (value: unknown) => route.fulfill({ json: value });
    if (route.request().method() === "POST") posts.push(path);
    const choice = /^workers\/(.+)\/(un)?prefer$/.exec(path);
    if (choice) {
      state.preferred = choice[2] ? "" : choice[1];
      return json({ ok: true });
    }
    if (path === "session")
      return json({
        configured: true,
        login: "sam",
        cache_id: "fixture",
        csrf: "session-only",
      });
    if (path === "projects")
      return json([
        { id: 11, name: "acme/app", active: true, has_runs: true, role },
      ]);
    if (path === "storage")
      return json({ logs: 0, artifacts: 0, cache: null, unmeasured: 1 });
    if (path === "workers")
      return json([
        {
          ...worker,
          id: "vps",
          online: true,
          last_seen: now,
          remote: false,
          preferred: state.preferred === "vps",
        },
        ...(state.extra
          ? [
              {
                ...worker,
                id: "vps-2",
                remote: true,
                preferred: state.preferred === "vps-2",
                ...state.extra,
              },
            ]
          : []),
      ]);
    return json([]);
  });
  return { state, posts, now };
}

async function capture(page: Page, name: string) {
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({ path: test.info().outputPath(name + ".png") });
}

test("a worker is added with one command and followed until it is online", async ({
  page,
}) => {
  const { state, posts, now } = await fixture(page);
  await page.goto("/workers");
  await page.getByRole("button", { name: "Add worker" }).click();
  const dialog = page.getByRole("dialog", { name: "Add a worker" });
  const command = dialog.getByLabel("Command");
  await expect(command).toHaveText("forge workers add --name vps-2");
  await dialog.getByLabel("SSH login (optional)").fill("root@203.0.113.7");
  await expect(command).toHaveText(
    "forge workers add root@203.0.113.7 --name vps-2",
  );
  await capture(page, "add-light");
  for (const bad of ["root@host; id", "-oProxyCommand=id", "$(id)"]) {
    await dialog.getByLabel("SSH login (optional)").fill(bad);
    await expect(dialog.getByRole("alert")).toBeVisible();
    await expect(command).toHaveCount(0);
  }
  await dialog.getByLabel("SSH login (optional)").fill("");
  await dialog.getByLabel("Name").fill("vps");
  await expect(dialog.getByRole("alert")).toContainText("already has");
  await dialog.getByLabel("Name").fill("vps-2");
  await expect(dialog.getByText("Waiting for the command")).toBeVisible();

  state.extra = { online: false, last_seen: 0 };
  await expect(dialog.getByText("Servers connected")).toBeVisible({
    timeout: 8000,
  });
  await capture(page, "add-installing");
  await page.keyboard.press("Escape");
  await expect(page.getByText("Setting up")).toBeVisible();
  await page.evaluate(() => {
    document.documentElement.dataset.theme = "dark";
  });
  await capture(page, "list-dark");

  state.extra = { online: true, last_seen: now };
  await expect(page.getByText("Setting up")).toHaveCount(0, { timeout: 8000 });
  // The main server is shown first, and cannot be removed here.
  await expect(page.getByRole("region", { name: "vps" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Remove" })).toHaveCount(0);
  await page.getByRole("button", { name: /^vps-2/ }).click();
  await page.getByRole("button", { name: "Remove" }).click();
  const remove = page.getByRole("dialog", { name: "Remove vps-2" });
  await expect(remove.getByLabel("Command")).toHaveText(
    "forge workers remove vps-2",
  );
  await capture(page, "remove-dark");
  state.extra = null;
  await expect(remove.getByText("vps-2 is removed.")).toBeVisible({
    timeout: 8000,
  });
  expect(posts).toEqual([]);
});

test("the dialog fits a phone and finishes online", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  const { state, now } = await fixture(page);
  await page.goto("/workers");
  await page.getByRole("button", { name: "Add worker" }).click();
  await page
    .getByLabel("SSH login (optional)")
    .fill("deploy@a-rather-long-hostname.example.com:2222");
  state.extra = { online: true, last_seen: now };
  await expect(page.getByText("vps-2 is online")).toBeVisible({
    timeout: 8000,
  });
  await capture(page, "add-narrow");
  await page.getByRole("button", { name: "Done" }).click();
  await capture(page, "list-narrow");
});

test("only an administrator can add a worker", async ({ page }) => {
  await fixture(page, "maintainer");
  await page.goto("/workers");
  await expect(page.getByRole("heading", { name: "Servers" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Add worker" })).toHaveCount(0);
});

test("an administrator chooses which server goes first", async ({ page }) => {
  const { state, posts, now } = await fixture(page);
  state.extra = { online: true, last_seen: now };
  await page.goto("/workers?project=11&server=vps-2");
  await expect(page.getByText("vps goes first.")).toBeVisible();
  await page.getByRole("button", { name: "Prefer", exact: true }).click();
  await expect(page.getByText("vps-2 goes first.")).toBeVisible();
  await capture(page, "preferred");
  await page.getByRole("button", { name: "Stop preferring" }).click();
  await expect(page.getByText("any of them can go first.")).toBeVisible();
  expect(posts).toEqual(["workers/vps-2/prefer", "workers/vps-2/unprefer"]);
});
