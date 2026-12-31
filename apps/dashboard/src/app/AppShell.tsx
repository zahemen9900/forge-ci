import { useEffect, useRef, useState } from "react";
import { useSession, useProjects, api } from "../api/github";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useNavigate,
  useSearchParams,
} from "react-router-dom";
import {
  ArrowUpRight,
  Layers,
  SquareTerminal,
  Moon,
  Sun,
  Box,
  LogOut,
  Play,
  Search,
} from "lucide-react";
import { CommandPalette } from "../components/CommandPalette";
import { RepoSwitcher } from "../components/RepoSwitcher";
import { Terrain } from "../components/Terrain";
import { HealthCard } from "../features/health/HealthCard";
import { BuildStatus } from "../features/notifications/BuildStatus";
import { NotificationBell } from "../features/notifications/NotificationControl";
import { pages } from "./pages";
import { useTheme } from "./theme";

const shortcut = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘K" : "Ctrl K";

export function AppShell() {
  const { theme, toggle } = useTheme();
  const session = useSession();
  const cache = useQueryClient();
  const logout = useMutation({
    mutationFn: () => api("auth/logout", session.data?.csrf),
    onSuccess: async () => {
      await cache.cancelQueries({ queryKey: ["session"] });
      cache.removeQueries({ queryKey: ["private"] });
      cache.setQueryData(["session"], {
        configured: true,
        github: session.data?.github,
      });
    },
  });
  const user = session.isSuccess ? session.data.login : undefined;
  const cacheId = user && !session.isError ? session.data?.cache_id : undefined;
  const prevCacheId = useRef<string | undefined>(cacheId);
  // Evict cached private queries immediately on logout, expiry, or account switch.
  useEffect(() => {
    const prev = prevCacheId.current;
    prevCacheId.current = cacheId;
    if (prev && prev !== cacheId) {
      cache.removeQueries({
        queryKey: ["private"],
        predicate: (query) => query.queryKey[1] !== cacheId,
      });
    }
  }, [cache, cacheId]);
  const locked = session.data?.configured && !user;
  const [params] = useSearchParams();
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const everywhere = pathname === "/activity";
  const projects = useProjects(cacheId);
  const repos =
    projects.isSuccess && user && !session.isError ? projects.data : [];
  const id = params.get("project");
  const project = id ? repos.find((p) => String(p.id) === id) : repos[0];
  // The open repository stays listed, so the menu never shows a wrong name.
  const listed = repos.filter((p) => p.has_runs || p === project);
  const search = project ? "?project=" + project.id : "";
  function openRepo(id: number) {
    navigate({
      // The same number is a different pull request in another repository.
      pathname: pathname.startsWith("/pulls/") ? "/pulls" : pathname,
      // This page lists every repository, so show only the chosen one.
      search: "?project=" + id + (everywhere ? "&repo=" + id : ""),
    });
  }
  const [searching, setSearching] = useState(false);
  useEffect(() => {
    if (locked) return;
    const press = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey) return;
      if (e.key.toLowerCase() !== "k") return;
      // Browsers use the same keys for their address bar.
      e.preventDefault();
      if (!e.repeat) setSearching((open) => !open);
    };
    window.addEventListener("keydown", press);
    return () => {
      window.removeEventListener("keydown", press);
      setSearching(false);
    };
  }, [locked]);
  if (locked) {
    return (
      <main className="auth-screen">
        <div className="auth-panel">
          <div className="auth-banner">
            <Terrain />
            <strong className="brand">
              <img src="/forge.svg" width="36" alt="" />
              Forge CI
            </strong>
            <button
              onClick={toggle}
              aria-label={
                "Switch to " + (theme === "dark" ? "light" : "dark") + " theme"
              }
            >
              {theme === "dark" ? <Sun size={18} /> : <Moon size={18} />}
            </button>
          </div>
          <div className="auth-body">
            {session.data?.github ? (
              <>
                <h1>Sign in to Forge CI</h1>
                <p>
                  Use the GitHub account that has access to your repositories.
                </p>
                <a className="sign-in" href="/api/v1/auth/github">
                  Sign in with GitHub <ArrowUpRight size={17} />
                </a>
              </>
            ) : (
              <>
                <h1>Get a new sign-in link</h1>
                <p>
                  Run this command in your terminal to reopen the dashboard.
                  Each link works only once.
                </p>
                <code>
                  <SquareTerminal size={17} />
                  forge open
                </code>
              </>
            )}
          </div>
        </div>
      </main>
    );
  }
  return (
    <div className="shell">
      <a className="skip" href="#main">
        Skip to content
      </a>
      <aside className="rail">
        <strong className="brand">
          <img src="/forge.svg" width="33" height="33" alt="" />
          Forge CI
        </strong>
        {repos.length > 0 && (
          <RepoSwitcher repos={listed} selected={project} onSelect={openRepo} />
        )}
        <nav aria-label="Primary">
          {pages.map(([to, label, Icon]) => (
            <NavLink key={to} to={{ pathname: to, search }}>
              <Icon size={18} />
              {label}
            </NavLink>
          ))}
        </nav>
        <HealthCard project={project} cacheId={session.data?.cache_id} />
      </aside>
      <div className="workspace">
        <header className="toolbar">
          <div className="context">
            {everywhere && project ? (
              <>
                <Layers size={16} />
                <strong>All repositories</strong>
              </>
            ) : project ? (
              <>
                <Box size={16} />
                <strong>{project.name}</strong>
                <span>{project.role}</span>
              </>
            ) : (
              "Workspace"
            )}
          </div>
          <button
            className="palette-open"
            aria-label="Open command palette"
            aria-haspopup="dialog"
            aria-keyshortcuts="Control+K Meta+K"
            title={"Search or jump to (" + shortcut + ")"}
            onClick={() => setSearching(true)}
          >
            <Search size={16} />
            <span>Search</span>
            <kbd>{shortcut}</kbd>
          </button>
          {repos.length > 0 && (
            <Link
              className="run-new"
              to={{ pathname: "/new", search }}
              aria-label="Run CI on a new project"
            >
              <Play size={15} />
              <span>Run CI on a new project</span>
            </Link>
          )}
          {user && <NotificationBell />}
          <button
            className="theme"
            onClick={toggle}
            aria-label={
              "Switch to " + (theme === "dark" ? "light" : "dark") + " theme"
            }
          >
            {theme === "dark" ? <Sun size={18} /> : <Moon size={18} />}
          </button>
          {user && (
            <div className="account">
              <span className="avatar">{user.slice(0, 2).toUpperCase()}</span>
              <strong>@{user}</strong>
              <button
                aria-label="Sign out"
                title="Sign out"
                disabled={logout.isPending}
                onClick={() => logout.mutate()}
              >
                <LogOut size={16} />
              </button>
            </div>
          )}
        </header>
        <main id="main" tabIndex={-1}>
          {logout.isError && <p role="alert">Could not sign out. Try again.</p>}
          <Outlet />
        </main>
      </div>
      {cacheId && <BuildStatus key={cacheId} cacheId={cacheId} />}
      {searching && (
        <CommandPalette
          key={"palette/" + cacheId}
          repos={repos}
          project={project}
          cacheId={cacheId}
          openRepo={openRepo}
          close={() => setSearching(false)}
        />
      )}
    </div>
  );
}
