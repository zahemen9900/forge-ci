import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { it, expect, vi } from "vitest";
import { RunsPage } from "./RunsPage";

function show(role: string, fail = false) {
  const fetch = vi.fn(async (url: string) => {
    if (url.endsWith("/session"))
      return Response.json({ login: "sam", csrf: "secret", cache_id: "alice" });
    if (url.endsWith("/projects"))
      return Response.json([
        { id: 5, name: "sample/project", active: true, role },
      ]);
    if (url.endsWith("/runs"))
      return fail
        ? new Response(null, { status: 403 })
        : Response.json([
            {
              id: "build",
              project_id: 5,
              number: 12,
              sha: "c".repeat(40),
              pipeline: "Tests",
              pipeline_digest: "a".repeat(64),
              status: "blocked",
              created: 1723200000,
              jobs: [],
            },
          ]);
    return Response.json([]);
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <MemoryRouter>
      <QueryClientProvider client={new QueryClient()}>
        <RunsPage />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  return fetch;
}
it("keeps viewer access read-only", async () => {
  const fetch = show("viewer");
  expect(
    await screen.findAllByText("Blocked").then((items) => items[0]),
  ).toBeVisible();
  expect(
    screen.queryByRole("button", { name: /cancel|approve|retry|new run/i }),
  ).toBeNull();
  expect(fetch.mock.calls.some(([url]) => url.endsWith("/pipelines"))).toBe(
    false,
  );
});
it("keeps approval restricted to administrators", async () => {
  show("maintainer");
  expect(
    await screen.findByRole("button", { name: "Cancel run" }),
  ).toBeVisible();
  expect(screen.queryByRole("button", { name: /approve/i })).toBeNull();
});
it("reports unavailable history separately from empty history", async () => {
  show("viewer", true);
  expect(await screen.findByRole("alert")).toHaveTextContent(
    "Unable to load runs",
  );
  expect(screen.queryByText("No runs yet")).toBeNull();
});
