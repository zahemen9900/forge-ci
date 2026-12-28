import { test, expect } from "@playwright/test";
import { spawn, execFileSync, type ChildProcess } from "node:child_process";
import { existsSync } from "node:fs";
import { once } from "node:events";

test("installed wheel: uninitialized → migrated → offline → recovered", async ({
  page,
  request,
}) => {
  const cwd = process.env.TEST_WORK!;
  const python = process.env.TEST_PYTHON!;
  const target = new URL(process.env.FORGE_CI_PROXY_TARGET!);
  const db = cwd + "/test %?#.db";
  const env = {
    FORGE_CI_PORT: target.port,
    FORGE_CI_DATABASE_PATH: db,
    FORGE_CI_ENVIRONMENT: "test",
  };
  let server: ChildProcess | undefined;
  async function start() {
    server = spawn(python, ["-I", "-m", "forge_ci"], {
      cwd,
      env,
      stdio: "inherit",
    });
    await expect
      .poll(
        async () => {
          if (server?.exitCode != null)
            throw Error("API exited during startup");
          return request
            .get(target.origin + "/health/live", { timeout: 1000 })
            .then((r) => r.status())
            .catch(() => 0);
        },
        // The first start of a new install reads every package from a cold disk.
        { timeout: 30000 },
      )
      .toBe(200);
  }
  async function stop() {
    if (!server || server.exitCode !== null || server.signalCode !== null)
      return;
    const exited = once(server, "exit");
    server.kill();
    const timer = setTimeout(() => server?.kill("SIGKILL"), 3000);
    try {
      await exited;
    } finally {
      clearTimeout(timer);
    }
  }
  const ready = (status: number) =>
    page.waitForResponse(
      (r) => r.url().endsWith("/health/ready") && r.status() === status,
      { timeout: 25000 },
    );
  const card = page.getByRole("status");
  try {
    await start();
    const first = ready(503);
    await page.goto("/");
    await first;
    await expect(card).toContainText("Degraded");
    expect(existsSync(db)).toBe(false);
    const healthy = ready(200);
    execFileSync(
      python,
      ["-I", "-m", "forge_ci.migrations", "upgrade", "head"],
      { cwd, env, timeout: 10000 },
    );
    await healthy;
    await expect(card).toContainText("Operational");
    await expect(card).toContainText("database: ok");
    await page.screenshot({
      path: test.info().outputPath("desktop.png"),
      fullPage: true,
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole("button", { name: /theme/ }).click();
    await page.screenshot({
      path: test.info().outputPath("mobile.png"),
      fullPage: true,
    });
    await stop();
    await expect(card).toContainText("Unreachable", { timeout: 23000 });
    await start();
    await expect(card).toContainText("Operational", { timeout: 23000 });
  } finally {
    await stop();
  }
});
