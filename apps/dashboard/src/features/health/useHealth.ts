import { useQuery } from "@tanstack/react-query";
import { fetchHealth } from "../../api/client";
export function useHealth() {
  const query = useQuery({
    queryKey: ["health"],
    queryFn: ({ signal }) => fetchHealth(signal),
    refetchInterval: 15000,
    retry: false,
    networkMode: "always",
  });
  const state = query.isError
    ? "unreachable"
    : query.isPending
      ? "loading"
      : query.data.status === "ok"
        ? "operational"
        : "degraded";
  return {
    state,
    refresh: query.refetch,
    fetching: query.isFetching,
    checked: query.isError ? query.errorUpdatedAt : query.dataUpdatedAt,
    checks: query.isSuccess ? query.data.checks : [],
  } as const;
}
