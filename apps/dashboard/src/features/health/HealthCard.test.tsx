import { render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { it, expect, vi } from "vitest";
import { HealthCard } from "./HealthCard";
function mount() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <HealthCard />
    </QueryClientProvider>,
  );
  return client;
}
const ok = () =>
  Response.json({
    status: "ok",
    checks: [{ name: "database", status: "ok", detail: null }],
  });
it("shows pending", () => {
  vi.stubGlobal("fetch", () => new Promise(() => {}));
  mount();
  expect(screen.getByText("Checking...")).toBeVisible();
});
it("drops stale success and recovers", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(ok())
      .mockRejectedValueOnce(Error())
      .mockResolvedValueOnce(ok()),
  );
  const client = mount();
  expect(await screen.findByText("Operational")).toBeVisible();
  await client.invalidateQueries();
  expect(await screen.findByText("Unreachable")).toBeVisible();
  expect(screen.queryByText("database: ok")).toBeNull();
  await client.invalidateQueries();
  expect(await screen.findByText("Operational")).toBeVisible();
});
it("shows degraded and escapes detail", async () => {
  const detail = "<img src=x onerror=alert(1)>";
  vi.stubGlobal("fetch", async () =>
    Response.json(
      {
        status: "unavailable",
        checks: [{ name: "database", status: "unavailable", detail }],
      },
      { status: 503 },
    ),
  );
  mount();
  expect(await screen.findByText("Degraded")).toBeVisible();
  expect(screen.getByRole("status")).toHaveTextContent(detail);
  expect(document.querySelector("img")).toBeNull();
});
