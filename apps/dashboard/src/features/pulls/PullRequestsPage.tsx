import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { GitPullRequest, RefreshCw } from "lucide-react";
import { EmptyState } from "../../components/EmptyState";
import { api, useSession, type Project, type Pull } from "../../api/github";

function Empty() {
  return (
    <EmptyState
      title="No pull requests yet"
      description="Open pull requests will appear after repository synchronization."
    />
  );
}
export function PullRequestsPage() {
  const session = useSession();
  return (
    <>
      <h1>Pull requests</h1>
      {session.isPending ? (
        <p role="status">Checking session…</p>
      ) : session.isError ? (
        <p role="alert">Unable to verify access. Check your connection.</p>
      ) : session.data.login && session.data.csrf && session.data.cache_id ? (
        <Projects
          key={session.data.cache_id}
          cacheId={session.data.cache_id}
          csrf={session.data.csrf}
        />
      ) : (
        <Empty />
      )}
    </>
  );
}

function Projects({ csrf, cacheId }: { csrf: string; cacheId: string }) {
  const [params, setParams] = useSearchParams();
  const projects = useQuery({
    queryKey: ["private", cacheId, "projects"],
    queryFn: () => api<Project[]>("projects"),
    retry: false,
    gcTime: 0,
    refetchInterval: 5000,
  });
  if (projects.isPending) return <p role="status">Loading repositories…</p>;
  if (projects.isError)
    return (
      <p role="alert">Repository access unavailable. Refresh your session.</p>
    );
  const selected =
    projects.data.find((p) => String(p.id) === params.get("project")) ??
    projects.data[0];
  if (!selected) return <Empty />;
  return (
    <>
      <label className="repository">
        Repository
        <select
          onChange={(e) => setParams({ project: e.target.value })}
          value={selected.id}
        >
          {projects.data.map((project) => (
            <option key={project.id} value={project.id}>
              {project.name}
            </option>
          ))}
        </select>
      </label>
      <Repository
        cacheId={cacheId}
        project={selected}
        key={selected.id}
        csrf={csrf}
      />
    </>
  );
}
function Repository({
  project,
  csrf,
  cacheId,
}: {
  project: Project;
  csrf: string;
  cacheId: string;
}) {
  const cache = useQueryClient();
  const root = "projects/" + project.id;
  const refresh = useMutation({
    mutationFn: () => api(root + "/sync", csrf),
    onSuccess: () => cache.invalidateQueries({ queryKey: ["private"] }),
  });
  const busy = ["pending", "processing"].includes(project.sync_status ?? "");
  return (
    <>
      <div className="repo-tools">
        <span>{project.role}</span>
        <span role="status">
          {busy
            ? "Sync requested"
            : project.failure
              ? "Sync failed · " + project.failure
              : project.active
                ? "Open · head commits"
                : "Awaiting sync"}
        </span>
        {project.role !== "viewer" && (
          <button
            disabled={busy || refresh.isPending}
            onClick={() => refresh.mutate()}
          >
            <RefreshCw size={15} />
            Refresh
          </button>
        )}
      </div>
      {refresh.isError && (
        <p role="alert">Refresh failed. Check access and try again.</p>
      )}
      {project.active ? (
        <PullList cacheId={cacheId} project={project} />
      ) : (
        <EmptyState
          title="Repository unavailable"
          description="No synchronized data is available for this repository."
        />
      )}
    </>
  );
}
function PullList({ project, cacheId }: { project: Project; cacheId: string }) {
  const [offset, setOffset] = useState(0);
  const size = 25;
  const pulls = useQuery({
    queryKey: ["private", cacheId, project.id, project.synced, offset],
    queryFn: () =>
      api<Pull[]>(
        "projects/" + project.id + "/pulls?limit=26&offset=" + offset,
      ),
    retry: false,
    gcTime: 0,
    refetchInterval: 15000,
  });
  if (pulls.isPending) return <p role="status">Loading pull requests…</p>;
  if (pulls.isError) return <p role="alert">Unable to load pull requests.</p>;
  return (
    <>
      {pulls.data.length === 0 ? (
        <Empty />
      ) : (
        <section className="pulls" aria-label="Open pull requests">
          {pulls.data.slice(0, size).map((p) => (
            <article key={p.number}>
              <GitPullRequest size={19} />
              <div>
                <h2>
                  <a
                    href={
                      "https://github.com/" + project.name + "/pull/" + p.number
                    }
                  >
                    {p.title}
                  </a>
                </h2>
                <p>
                  #{p.number} · @{p.author} {p.draft && "· Draft"}{" "}
                  {p.fork && "· Fork"}
                </p>
                <details>
                  <summary>
                    {p.ref} · {p.head_sha.slice(0, 8)}
                  </summary>
                  <dl>
                    <dt>Head SHA</dt>
                    <dd>{p.head_sha}</dd>
                    <dt>Base SHA</dt>
                    <dd>{p.base_sha}</dd>
                  </dl>
                </details>
              </div>
              <div className="simulation">
                <span>
                  {p.simulated_lanes.length
                    ? "Simulated · " + p.simulated_lanes.join(", ")
                    : "No preview"}
                </span>
                <p>Not executed</p>
              </div>
            </article>
          ))}
        </section>
      )}
      {(offset > 0 || pulls.data.length > size) && (
        <div className="repo-tools">
          <button disabled={!offset} onClick={() => setOffset(offset - size)}>
            Previous
          </button>
          <button
            disabled={pulls.data.length <= size}
            onClick={() => setOffset(offset + size)}
          >
            Next
          </button>
        </div>
      )}
    </>
  );
}
