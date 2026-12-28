import { useState } from "react";
import { Terminal, Sun, Moon, Copy, Check } from "lucide-react";
import { useTheme } from "../../app/theme";
const commands = [
  ["forge github", "Add personal or organization repositories"],
  ["forge repos", "Refresh the repositories you enabled on GitHub"],
  ["forge setup", "Upgrade Forge CI or change its CPU and memory limits"],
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
