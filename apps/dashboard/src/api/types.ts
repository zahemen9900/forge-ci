export type HealthStatus = "ok" | "unavailable";
export type HealthCheck = {
  name: string;
  status: HealthStatus;
  detail: string | null;
};
export type ReadyHealthResponse = {
  status: HealthStatus;
  checks: HealthCheck[];
};
