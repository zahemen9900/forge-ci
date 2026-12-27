import { Server } from "lucide-react";
import { useHealth } from "./useHealth";
const labels = {
  operational: "Operational",
  unreachable: "Unreachable",
  degraded: "Degraded",
  loading: "Checking...",
};
export function HealthCard() {
  const { state, checks } = useHealth();
  return (
    <section className={"health " + state} role="status" aria-live="polite">
      <h2>
        <Server />
        API health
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
  );
}
