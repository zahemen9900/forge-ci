import { HealthCard } from "../health/HealthCard";
import {
  Activity,
  ListOrdered,
  CircleX,
  Cpu,
  HardDrive,
  GitBranch,
  Layers,
} from "lucide-react";
const metrics = [
  ["Active runs", Activity],
  ["Queued work", ListOrdered],
  ["Failed checks", CircleX],
] as const;
export function OverviewPage() {
  return (
    <>
      <div className="heading">
        <h1>Overview</h1>
        <span className="tag">Local workspace</span>
      </div>
      <HealthCard />
      <div className="metrics">
        {metrics.map(([label, Icon]) => (
          <section key={label}>
            <h2>
              <Icon />
              {label}
            </h2>
            <p>
              <span aria-hidden="true">—</span> Awaiting data
            </p>
          </section>
        ))}
      </div>
      <div className="lower">
        <section className="builds">
          <h2>
            <GitBranch />
            Latest builds
          </h2>
          <div className="blank">
            <Layers />
            <h3>Waiting for the first build</h3>
            <p>
              Commit checks and build results will appear here once CI is
              connected.
            </p>
          </div>
        </section>
        <div className="side">
          <section>
            <h2>
              <Cpu />
              Workers
            </h2>
            <p>No workers registered</p>
          </section>
          <section>
            <h2>
              <HardDrive />
              Storage
            </h2>
            <p>Usage data unavailable</p>
          </section>
        </div>
      </div>
    </>
  );
}
