import { useSession, api } from "../api/github";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { NavLink, Outlet } from "react-router-dom";
import {
  LayoutGrid,
  GitPullRequest,
  SquareTerminal,
  Cpu,
  Settings,
  Moon,
  Sun,
  Anvil,
} from "lucide-react";
import { useTheme } from "./theme";

const pages = [
  ["/", "Overview", LayoutGrid],
  ["/pulls", "Pull requests", GitPullRequest],
  ["/runs", "Runs", SquareTerminal],
  ["/workers", "Workers", Cpu],
  ["/settings", "Settings", Settings],
] as const;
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
  const user = session.data?.login;
  const locked = session.data?.configured && !user;
  return (
    <>
      <a className="skip" href="#main">
        Skip to content
      </a>
      <header>
        <div className="bar">
          <strong>
            <span className="mark">
              <Anvil size={21} />
            </span>
            Forge CI
          </strong>
          <nav aria-label="Primary">
            {pages.map(([to, label, Icon]) => (
              <NavLink key={to} to={to}>
                <Icon size={17} />
                {label}
              </NavLink>
            ))}
          </nav>
          <button
            onClick={toggle}
            aria-label={
              "Switch to " + (theme === "dark" ? "light" : "dark") + " theme"
            }
          >
            {theme === "dark" ? <Sun size={19} /> : <Moon size={19} />}
          </button>
        </div>
      </header>
      <main id="main" tabIndex={-1}>
        {user && (
          <div className="account">
            @{user}
            <button disabled={logout.isPending} onClick={() => logout.mutate()}>
              Sign out
            </button>
            {logout.isError && (
              <span role="alert">Could not sign out. Try again.</span>
            )}
          </div>
        )}
        {locked ? (
          <div className="empty">
            <h1>Forge CI</h1>
            {session.data?.github ? (
              <>
                <p>Sign in to view your repositories.</p>
                <a className="sign-in" href="/api/v1/auth/github">
                  Sign in with GitHub
                </a>
              </>
            ) : (
              <p>
                Your sign-in link has expired. Run <code>forge open</code> on
                your computer to get a new one.
              </p>
            )}
          </div>
        ) : (
          <Outlet />
        )}
      </main>
    </>
  );
}
