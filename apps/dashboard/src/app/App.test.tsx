import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { it, expect, beforeEach, vi } from "vitest";
import { App } from "./App";
beforeEach(() => {
  vi.stubGlobal("fetch", async () =>
    Response.json({
      status: "ok",
      checks: [{ name: "database", status: "ok", detail: null }],
    }),
  );
  render(
    <MemoryRouter>
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <App />
      </QueryClientProvider>
    </MemoryRouter>,
  );
});
it("shows navigation and overview", async () => {
  expect(screen.getByText("Forge CI")).toBeVisible();
  for (const name of [
    "Overview",
    "Pull requests",
    "Runs",
    "Workers",
    "Settings",
  ])
    expect(screen.getByRole("link", { name })).toBeVisible();
  for (const name of [
    "Overview",
    "Latest builds",
    "Active runs",
    "Queued work",
    "Failed checks",
    "Workers",
    "Storage",
  ])
    expect(await screen.findByRole("heading", { name })).toBeVisible();
});
it("navigates all pages", async () => {
  const user = userEvent.setup();
  for (const [name, copy] of [
    ["Pull requests", "No pull requests yet"],
    ["Runs", "No runs yet"],
    ["Workers", "No workers registered"],
    ["Settings", "forge connect"],
  ]) {
    await user.click(screen.getByRole("link", { name }));
    expect(screen.getByRole("heading", { name })).toBeVisible();
    expect(await screen.findByText(copy)).toBeVisible();
  }
});
it("persists theme", async () => {
  expect(document.documentElement.dataset.theme).toBe("light");
  await userEvent.click(screen.getByRole("button", { name: /theme/i }));
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(localStorage.getItem("forge-ci.theme")).toBe("dark");
});
it("supports keyboard navigation", async () => {
  const user = userEvent.setup();
  await user.tab();
  expect(screen.getByRole("link", { name: /skip/i })).toHaveFocus();
  expect(document.activeElement).toHaveAttribute("href", "#main");
  await user.tab();
  expect(screen.getByRole("link", { name: "Overview" })).toHaveFocus();
});
