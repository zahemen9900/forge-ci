import { useState } from "react";
import { Link } from "react-router-dom";
import { Terminal, Sun, Moon, Copy, Check } from "lucide-react";
import { useTheme } from "../../app/theme";
import { useProjects, useSession } from "../../api/github";
import { Loading } from "../../components/Loading";
import { NotificationSettings } from "../notifications/NotificationControl";
import { RepoList } from "../../components/RepoList";
const commands = [
  ["forge github", "Connect an account or change repositories"],
  ["forge repos", "Refresh the repositories you enabled on GitHub"],
  ["forge update", "Update Forge CI on your computer and servers"],
  ["forge setup", "Change the CPU and memory limits or use another VPS"],
  ["forge status", "Show services and recent messages"],
  ["forge uninstall", "Remove Forge CI from the VPS"],
];
function CopyCommand({ command }: { command: string }) {
  const [status, setStatus] = useState("");
  async function copy() {
    try {
      await navigator.clipboard.writeText(command);
      setStatus("Copied");
    } catch {
      setStatus("Select the command to copy");
    }
  }
  return (
    <button
      onClick={copy}
      title={"Copy " + command}
      aria-label={"Copy " + command}
    >
      {status === "Copied" ? <Check size={15} /> : <Copy size={15} />}
      <span role="status">{status}</span>
    </button>
  );
}
function Repositories() {
  const session = useSession();
  const user = session.isSuccess ? session.data : undefined;
  const projects = useProjects(user?.login ? user.cache_id : undefined);
  if (!user?.login) return null;
  return (
    <section className="repositories">
      <h2>Repositories</h2>
      <p>
        Everything connected to Forge CI. The menu in the sidebar lists only
        repositories where CI has run.
      </p>
      {projects.isError ? (
        <p role="alert">Unable to load repositories.</p>
      ) : projects.isPending ? (
        <Loading>Loading repositories…</Loading>
      ) : (
        <RepoList
          repos={projects.data}
          row={(p) => (
            <>
              <Link to={"/?project=" + p.id}>{p.name}</Link>
              {p.has_runs ? (
                <small>CI has run</small>
              ) : (
                <Link
                  to={"/new?repo=" + p.id}
                  aria-label={"Set up CI for " + p.name}
                >
                  Set up CI
                </Link>
              )}
            </>
          )}
        />
      )}
    </section>
  );
}
export function SettingsPage() {
  const { theme, toggle } = useTheme();

  return (
    <>
      <h1>Settings</h1>
      <section className="appearance">
        <div>
          <h2>Appearance</h2>
          <p>Choose how Forge CI looks in this browser.</p>
        </div>
        <div className="modes">
          {(["light", "dark"] as const).map((mode) => (
            <button
              key={mode}
              aria-pressed={mode === theme}
              onClick={() => {
                if (mode !== theme) toggle();
              }}
            >
              {mode === "light" ? <Sun size={16} /> : <Moon size={16} />}
              {mode === "light" ? "Light" : "Dark"}
            </button>
          ))}
        </div>
      </section>
      <NotificationSettings />
      <Repositories />
      <section className="commands">
        <h2>
          <Terminal />
          Change settings from your computer
        </h2>
        <p>The dashboard cannot change your VPS. Use these commands:</p>
        <dl>
          {commands.map(([command, description]) => (
            <div key={command}>
              <dt>
                <code>{command}</code>
              </dt>
              <dd>
                {description}
                <CopyCommand command={command} />
              </dd>
            </div>
          ))}
        </dl>
      </section>
    </>
  );
}
