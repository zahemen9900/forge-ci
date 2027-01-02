import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { App } from "../../app/App";

it("shows real worker and job state after sign-in", async () => {
  const replies: [string, unknown][] = [
    ["/session", { login: "sam", csrf: "x", cache_id: "sam" }],
    ["/projects", [{ id: 5, name: "a/b", active: true, role: "viewer" }]],
    ["/projects/5/actions", { enabled: true, runs_on: ["forge"], jobs: [] }],
    [
      "/workers?project_id=5",
      [{ id: "vps", online: true, ready: false, reason: "busy" }],
    ],
    [
      "/storage?project_id=5",
      {
        logs: 1024,
        artifacts: 0,
        cache: 2048,
        unmeasured: 0,
        network: { received: 5000, sent: 5000, since: 1 },
      },
    ],
  ];
  vi.stubGlobal("fetch", async (url: string) =>
    Response.json(replies.find(([path]) => url.endsWith(path))?.[1] ?? {}),
  );
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient()}>
        <App />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  expect(
    await screen.findByText("vps: waiting, the processor is busy"),
  ).toBeVisible();
  expect(await screen.findByText("runs-on: [forge]")).toBeVisible();
  // Network use is not storage.
  expect(await screen.findByText("3 KiB used")).toBeVisible();
  expect(screen.queryByText(/Awaiting data|No workers/)).toBeNull();
});

it("still shows API health when the session check fails", async () => {
  vi.stubGlobal("fetch", async () => {
    throw new TypeError("offline");
  });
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
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Unable to verify",
  );
  expect(await screen.findByText("Unreachable")).toBeVisible();
});
