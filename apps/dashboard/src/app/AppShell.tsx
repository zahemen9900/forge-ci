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
        <Outlet />
      </main>
    </>
  );
}
