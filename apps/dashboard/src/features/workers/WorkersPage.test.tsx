import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { WorkersPage } from "./WorkersPage";

async function show(storage: object) {
  const replies: [string, unknown][] = [
    ["/session", { login: "sam", csrf: "x", cache_id: "sam" }],
    ["/projects", [{ id: 5, name: "a/b", active: true, role: "viewer" }]],
    ["/storage?project_id=5", { logs: 0, artifacts: 0, ...storage }],
  ];
  vi.stubGlobal("fetch", async (url: string) =>
    Response.json(replies.find(([path]) => url.endsWith(path))?.[1] ?? []),
  );
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient()}>
        <WorkersPage />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  expect(await screen.findByText("Cache")).toBeVisible();
}

it("does not show zero for something nobody measured", async () => {
  await show({ cache: null, unmeasured: 1, network: null });
  expect(screen.getAllByText("Not measured yet")).toHaveLength(2);
  expect(screen.queryByText(/0 B/)).toBeNull();
  expect(screen.queryByText("Logs")).toBeNull();
  expect(screen.getByText(/GitHub keeps the logs/)).toBeVisible();
});

it("shows measured sizes, and which workers are missing", async () => {
  await show({
    cache: 0,
    logs: 1024,
    unmeasured: 1,
    network: { sent: 2048, received: 1024 ** 3, since: 1700000000 },
  });
  expect(screen.getByText("0 B")).toBeVisible();
  expect(screen.getByText("1 worker has not reported yet")).toBeVisible();
  expect(screen.getByText("1 KiB")).toBeVisible();
  expect(screen.getByText("2 KiB sent · 1 GiB received")).toBeVisible();
  expect(screen.getByText(/Measured since/)).toBeVisible();
});

it("accepts the answer of an older API", async () => {
  await show({ cache: 0 });
  expect(screen.getByText("0 B")).toBeVisible();
  expect(screen.getAllByText("Not measured yet")).toHaveLength(1);
});
