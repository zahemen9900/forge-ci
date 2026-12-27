import { it, expect, vi } from "vitest";
import { fetchHealth } from "./client";
const db = { name: "database", status: "ok", detail: null };
import { good, degraded } from "./health.fixture.json";
function mock(status: number, data: unknown) {
  vi.stubGlobal(
    "fetch",
    async () => new Response(JSON.stringify(data), { status }),
  );
}
it("accepts real readiness states", async () => {
  mock(200, good);
  expect(await fetchHealth()).toEqual(good);
  mock(503, degraded);
  expect(await fetchHealth()).toEqual(degraded);
});
it("rejects malformed responses and inconsistent states", async () => {
  for (const [status, data] of [
    [500, good],
    [200, degraded],
    [503, good],
    [200, { ...good, extra: 1 }],
    ...[
      [],
      "bad",
      [null],
      [db, db],
      [{ ...db, name: "other" }],
      [{ ...db, detail: 42 }],
      [{ ...db, extra: true }],
      [{ ...db, status: "unavailable" }],
    ].map((checks) => [200, { ...good, checks }]),
  ] as [number, unknown][]) {
    mock(status, data);
    await expect(fetchHealth()).rejects.toThrow();
  }
  vi.stubGlobal("fetch", async () => new Response("bad"));
  await expect(fetchHealth()).rejects.toThrow();
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  await expect(fetchHealth()).rejects.toThrow();
});
it("bounds stalled requests", async () => {
  vi.useFakeTimers();
  vi.stubGlobal(
    "fetch",
    (_: string, { signal }: RequestInit) =>
      new Promise((_, reject) =>
        signal!.addEventListener("abort", () => reject(new Error("timeout"))),
      ),
  );
  const failed = expect(fetchHealth()).rejects.toThrow();
  await vi.advanceTimersByTimeAsync(5001);
  await failed;
});
