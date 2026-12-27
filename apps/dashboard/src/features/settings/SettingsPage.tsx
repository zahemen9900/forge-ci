const commands = [
  ["forge repos", "Refresh the repositories you enabled on GitHub"],
  ["forge connect", "Upgrade Forge CI or change its CPU and memory limits"],
  ["forge status", "Show services and recent messages"],
  ["forge uninstall", "Remove Forge CI from the VPS"],
];
export function SettingsPage() {
  return (
    <>
      <h1>Settings</h1>
      <section className="commands">
        <h2>Change settings from your computer</h2>
        <p>The dashboard cannot change your VPS. Use these commands:</p>
        <dl>
          {commands.map(([command, description]) => (
            <div key={command}>
              <dt>
                <code>{command}</code>
              </dt>
              <dd>{description}</dd>
            </div>
          ))}
        </dl>
      </section>
    </>
  );
}
