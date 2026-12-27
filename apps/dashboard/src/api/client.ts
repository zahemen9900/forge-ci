import type { HealthCheck, ReadyHealthResponse } from "./types";
export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}
function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}
function check(value: unknown): value is HealthCheck {
  return (
    record(value) &&
    Object.keys(value).length === 3 &&
    typeof value.name === "string" &&
    [...value.name].length >= 1 &&
    [...value.name].length <= 64 &&
    (value.status === "ok" || value.status === "unavailable") &&
    (value.detail === null ||
      (typeof value.detail === "string" && [...value.detail].length <= 200))
  );
}
function valid(data: unknown, status: number): data is ReadyHealthResponse {
  if (
    !record(data) ||
    Object.keys(data).length !== 2 ||
    !Array.isArray(data.checks) ||
    !data.checks.every(check)
  )
    return false;
  const names = new Set(data.checks.map((item) => item.name));
  const ok = data.checks.every((item) => item.status === "ok");
  return (
    names.size === data.checks.length &&
    names.has("database") &&
    status === (ok ? 200 : 503) &&
    data.status === (ok ? "ok" : "unavailable")
  );
}
export async function fetchHealth(
  signal?: AbortSignal,
): Promise<ReadyHealthResponse> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 5000);
  const abort = () => controller.abort();
  if (signal?.aborted) abort();
  signal?.addEventListener("abort", abort);
  try {
    const r = await fetch("/health/ready", {
      headers: { Accept: "application/json" },
      signal: controller.signal,
    });
    const data: unknown = await r.json().catch(() => null);
    if (!valid(data, r.status))
      throw new ApiError(r.status, "Invalid readiness response");
    return data;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
  }
}
