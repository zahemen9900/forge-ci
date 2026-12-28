import { useSearchParams } from "react-router-dom";
import type { ComponentType, ReactNode } from "react";
import { useProjects, useSession } from "../api/github";
import type { Scope } from "../api/ci";
import { EmptyState } from "./EmptyState";
import "../styles/ci.css";

type Page = { content: ComponentType<Scope>; empty: ReactNode };
export function ProjectPage({ title, ...page }: Page & { title: string }) {
  const session = useSession();
  const user = session.data;
  return (
    <div className="ci">
      <h1>{title}</h1>
      {session.isPending ? (
        <p role="status">Checking session…</p>
      ) : session.isError ? (
        <p role="alert">Unable to verify access. Check your connection.</p>
      ) : user?.login && user.cache_id && user.csrf ? (
        <Projects
          key={user.cache_id}
          {...page}
          cacheId={user.cache_id}
          csrf={user.csrf}
        />
      ) : (
        page.empty
      )}
    </div>
  );
}
function Projects({
  cacheId,
  csrf,
  content: Content,
}: Page & Omit<Scope, "project">) {
  const [params, setParams] = useSearchParams();
  const projects = useProjects(cacheId);
  if (projects.isPending) return <p role="status">Loading repositories…</p>;
  if (projects.isError)
    return (
      <p role="alert">Repository access unavailable. Refresh your session.</p>
    );
  const requested = params.get("project");
  const project = requested
    ? projects.data.find((p) => String(p.id) === requested)
    : projects.data[0];
  if (!project && projects.data.length)
    return (
      <>
        <p role="alert">The selected repository is unavailable.</p>
        <button onClick={() => setParams({})}>
          View available repositories
        </button>
      </>
    );
  if (!project)
    return (
      <EmptyState
        title="No repositories"
        description="No repositories are available to your account."
      />
    );
  return (
    <>
      {project.active ? (
        <Content
          key={project.id + project.role}
          project={project}
          cacheId={cacheId}
          csrf={csrf}
        />
      ) : (
        <EmptyState
          title="Repository unavailable"
          description="No synchronized data is available for this repository."
        />
      )}
    </>
  );
}

export function Badge({ status }: { status: string }) {
  return (
    <span className="badge" data-status={status}>
      {status.charAt(0).toUpperCase() + status.slice(1).replaceAll("_", " ")}
    </span>
  );
}
