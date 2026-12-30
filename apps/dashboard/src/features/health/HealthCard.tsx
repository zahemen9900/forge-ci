import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, CACHE_GC_TIME, type Project } from "../../api/github";
import { ChevronRight, RefreshCw, Server, X } from "lucide-react";
import { useHealth } from "./useHealth";
const labels = {
  operational: "Operational",
  unreachable: "Unreachable",
  degraded: "Degraded",
  loading: "Checking...",
};

type Metrics = {
  system: string;
  architecture: string;
  cpus: number | null;
  uptime: number | null;
  load: number | null;
  memory_total: number | null;
  memory_available: number | null;
  disk_total: number | null;
  disk_free: number | null;
};
function capacity(bytes: number) {
  return (
    (bytes / 2 ** 30).toLocaleString(undefined, { maximumFractionDigits: 1 }) +
    " GiB"
  );
}
function Usage({
  label,
  total,
  free,
}: {
  label: string;
  total: number | null;
  free: number | null;
}) {
  if (!total || free == null) return null;
  const used = Math.max(0, total - free);
  return (
    <div className="host-usage">
      <div className="spread">
        <strong>{label}</strong>
        <span>
          {capacity(used)} of {capacity(total)}
        </span>
      </div>
      <progress aria-label={label + " used"} max={total} value={used} />
    </div>
  );
}
function uptime(seconds: number) {
  const days = Math.floor(seconds / 86400);
  return (
    (days ? days + "d " : "") +
    Math.floor((seconds % 86400) / 3600) +
    "h " +
    Math.floor((seconds % 3600) / 60) +
    "m"
  );
}
export function HealthCard({
  project,
  cacheId,
}: {
  project?: Project;
  cacheId?: string;
}) {
  const { state, checks, refresh, fetching, checked } = useHealth();
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const admin = project?.role === "administrator" && !!cacheId;
  const host = useQuery({
    queryKey: ["private", cacheId, project?.id, "server"],
    enabled: open && admin,
    queryFn: () => api<Metrics>("projects/" + project?.id + "/server"),
    refetchInterval: open && admin ? 15000 : false,
    staleTime: 10_000,
    gcTime: CACHE_GC_TIME,
    retry: false,
  });
  const data = host.data;
  return (
    <>
      <section className={"health " + state} role="status" aria-live="polite">
        <h2>
          <Server />
          API health
          <button
            aria-label="View server details"
            aria-haspopup="dialog"
            onClick={() => {
              setOpen(true);
              dialog.current?.showModal();
            }}
          >
            <ChevronRight size={16} />
          </button>
        </h2>
        <b>{labels[state]}</b>
        <div>
          {checks.map((check) => (
            <div key={check.name}>
              <span>
                {check.name}: {check.status}
              </span>
              {check.detail && <small>{check.detail}</small>}
            </div>
          ))}
          {state === "unreachable" && "Check the local API connection."}
        </div>
      </section>
      <dialog
        ref={dialog}
        className="server-details"
        aria-labelledby="server-title"
        onClose={() => setOpen(false)}
      >
        <div className="spread dialog-title">
          <h2 id="server-title">
            <Server size={20} />
            Server details
          </h2>
          <button
            aria-label="Close server details"
            onClick={() => dialog.current?.close()}
          >
            <X size={17} />
          </button>
        </div>
        {open && (
          <div className="server-body">
            <div className={"spread " + state}>
              <code>{window.location.host}</code>
              <b>{labels[state]}</b>
            </div>
            <dl>
              {checks.map((c) => (
                <div key={c.name}>
                  <dt>{c.name}</dt>
                  <dd>
                    {c.status === "ok" ? "Healthy" : "Unavailable"}
                    {c.detail && <small>{c.detail}</small>}
                  </dd>
                </div>
              ))}
            </dl>
            {state === "unreachable" && (
              <p role="alert">
                Couldn’t reach the API. Check your connection and refresh.
              </p>
            )}
            <h3>API host</h3>
            {!admin ? (
              <p>Host metrics are available to project administrators.</p>
            ) : host.isError ? (
              <p role="alert">
                Host metrics are unavailable. Refresh to try again.
              </p>
            ) : !data ? (
              <p role="status">Checking server resources…</p>
            ) : (
              <>
                <dl>
                  <div>
                    <dt>System</dt>
                    <dd>
                      {data.system} · {data.architecture}
                    </dd>
                  </div>
                  <div>
                    <dt>Uptime</dt>
                    <dd>
                      {data.uptime == null
                        ? "Unavailable"
                        : uptime(data.uptime)}
                    </dd>
                  </div>
                  <div>
                    <dt>Logical CPUs</dt>
                    <dd>{data.cpus ?? "Unavailable"}</dd>
                  </div>
                  <div>
                    <dt>Load average (1 min)</dt>
                    <dd>{data.load ?? "Unavailable"}</dd>
                  </div>
                </dl>
                <Usage
                  label="Memory"
                  total={data.memory_total}
                  free={data.memory_available}
                />
                <Usage
                  label="Database volume"
                  total={data.disk_total}
                  free={data.disk_free}
                />
              </>
            )}
            <div className="spread server-footer">
              <small>
                {checked
                  ? "API checked at " + new Date(checked).toLocaleTimeString()
                  : "Checking API…"}
              </small>
              <button
                disabled={fetching || host.isFetching}
                onClick={() => {
                  void refresh();
                  if (admin) void host.refetch();
                }}
              >
                <RefreshCw size={14} />
                Refresh
              </button>
            </div>
          </div>
        )}
      </dialog>
    </>
  );
}
