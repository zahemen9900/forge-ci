import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { WorkersPage } from "./WorkersPage";

const worker = {
  id: "vps",
  mode: "active",
  ready: true,
  reason: "ready",
  online: true,
  last_seen: 1700000000,
  capabilities: ["linux"],
  free_mb: 2048,
  remote: false,
};
async function show(
  storage: object,
  workers: object[] = [worker],
  runs: object[] = [],
) {
  const replies: [string, unknown][] = [
    ["/session", { login: "sam", csrf: "x", cache_id: "sam" }],
    ["/projects", [{ id: 5, name: "a/b", active: true, role: "viewer" }]],
    ["/storage?project_id=5", { logs: 0, artifacts: 0, ...storage }],
    ["/workers?project_id=5", workers],
    ["/runs", runs],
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

it("starts with the main server and shows each server's own storage", async () => {
  const network = { sent: 1024, received: 2048, since: 1700000000 };
  await show(
    {
      logs: 512,
      cache: 5 * 1024,
      network,
      workers: {
        vps: { cache: 3 * 1024, network },
        "vps-2": { cache: 2 * 1024, network: null },
      },
    },
    [{ ...worker, id: "vps-2", remote: true, free_mb: 4096 }, worker],
  );
  const list = screen.getByRole("group", { name: "Servers" });
  const [main, extra] = within(list).getAllByRole("button");
  expect(main).toHaveTextContent("vpsMain server");
  expect(main).toHaveAttribute("aria-pressed", "true");
  expect(list).toHaveTextContent("All servers keep 5 KiB of cache for a/b");
  const storage = () => screen.getByRole("region", { name: "Project storage" });
  expect(storage()).toHaveTextContent("3 KiB");
  expect(storage()).toHaveTextContent("512 B");
  expect(screen.getByText("2 GiB")).toBeVisible();
  await userEvent.click(extra);
  expect(storage()).toHaveTextContent("2 KiB");
  expect(storage()).toHaveTextContent("Not measured yet");
  // The main server keeps the logs of native pipelines.
  expect(storage()).not.toHaveTextContent("512 B");
  expect(screen.getByText("4 GiB")).toBeVisible();
});

it("does not give one server the total of all, and shows native jobs", async () => {
  const attempt = { id: "a", status: "running", worker: "vps-2", steps: [] };
  const job = { id: "j", name: "Unit", status: "running", attempts: [attempt] };
  await show(
    { logs: 512, cache: 5 * 1024 },
    [worker, { ...worker, id: "vps-2", remote: true }],
    [{ id: "r", project_id: 5, number: 3, status: "running", jobs: [job] }],
  );
  const list = screen.getByRole("group", { name: "Servers" });
  const extra = within(list).getByRole("button", { name: /vps-2/ });
  expect(await within(extra).findByText(/Running a job/)).toBeVisible();
  await userEvent.click(extra);
  expect(screen.getAllByText("Not measured yet")).toHaveLength(2);
  expect(screen.queryByText("Logs")).toBeNull();
  expect(screen.getByText(/All servers keep 5 KiB/)).toBeVisible();
});

it("says which server goes first, but only when there is a choice", async () => {
  const main = { ...worker, preferred: true };
  await show({ cache: 0 }, [
    main,
    { ...worker, id: "vps-2", remote: true, preferred: false },
  ]);
  expect(
    screen.getByText(/When several are free, vps goes first/),
  ).toBeVisible();
  expect(screen.getByText(/Main server · Preferred/)).toBeVisible();
  // Viewers see it and cannot change it.
  expect(screen.queryByRole("button", { name: "Stop preferring" })).toBeNull();
});

it("does not mention a preference for a single server", async () => {
  await show({ cache: 0 }, [{ ...worker, preferred: true }]);
  expect(screen.queryByText(/goes first/)).toBeNull();
  expect(screen.queryByText(/Preferred/)).toBeNull();
});

it.each([
  ["busy", "Waiting, the processor is busy"],
  ["memory", "Waiting, memory is low"],
  ["pressure", "Waiting, the server is busy or low on memory or disk"],
])("says why a server waits: %s", async (reason, text) => {
  await show({ cache: 0 }, [{ ...worker, ready: false, reason }]);
  expect(screen.getByText(text)).toBeVisible();
});
