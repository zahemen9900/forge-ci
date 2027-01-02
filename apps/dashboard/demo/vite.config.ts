/**
 * The real dashboard with sample data, for trying out changes: `npm run demo`.
 * A CI run starts every few minutes and plays out in real time.
 */
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

const REPO = "acme/storefront";
const PROJECT = 1;
const EVERY = 190;
const boot = Math.floor(Date.now() / 1000);

type Plan = {
  name: string;
  seconds: number;
  needs?: string[];
  skipped?: boolean;
  steps?: string[];
};
const node = ["Install dependencies"];
const plans: Record<string, Plan[]> = {
  CI: [
    { name: "Scope changes", seconds: 9, steps: ["List changed files"] },
    {
      name: "Lint",
      seconds: 22,
      needs: ["Scope changes"],
      steps: [...node, "Run ESLint", "Check formatting"],
    },
    {
      name: "Unit tests",
      seconds: 46,
      needs: ["Scope changes"],
      steps: [...node, "Run unit tests"],
    },
    {
      name: "Browser tests",
      seconds: 61,
      needs: ["Scope changes"],
      steps: [...node, "Install Chromium", "Run browser tests"],
    },
    {
      name: "Mobile companion",
      seconds: 0,
      needs: ["Scope changes"],
      skipped: true,
    },
    {
      name: "Build app",
      seconds: 34,
      needs: ["Lint", "Unit tests", "Browser tests"],
      steps: ["Install dependencies", "Build for production"],
    },
    {
      name: "Deploy preview",
      seconds: 17,
      needs: ["Build app"],
      steps: ["Upload release", "Check health"],
    },
  ],
  Release: [
    { name: "Version", seconds: 6 },
    { name: "checks / Package", seconds: 120, needs: ["Version"] },
    { name: "checks / Dashboard", seconds: 71, needs: ["Version"] },
    { name: "checks / Python unit", seconds: 22, needs: ["Version"] },
    { name: "checks / Python static", seconds: 17, needs: ["Version"] },
    {
      name: "Publish package",
      seconds: 16,
      needs: [
        "checks / Package",
        "checks / Dashboard",
        "checks / Python unit",
        "checks / Python static",
      ],
    },
    { name: "GitHub release", seconds: 9, needs: ["Publish package"] },
  ],
  Docs: [
    { name: "Build docs", seconds: 38, steps: [...node, "Build pages"] },
    { name: "Publish docs", seconds: 12, needs: ["Build docs"] },
  ],
  "Nightly audit": [
    { name: "Audit dependencies", seconds: 83, steps: ["Run npm audit"] },
  ],
};

type Run = {
  id: number;
  workflow: string;
  start: number;
  branch: string;
  event: string;
  fails?: string;
  pull?: number;
};
const HOUR = 3600;
const past: Run[] = [
  ["CI", 1.2, "main", "push"],
  ["Docs", 2, "docs/webhooks", "pull_request", "Build docs", 41],
  ["CI", 3.1, "feat/gift-cards", "pull_request", undefined, 40],
  ["Release", 5.5, "main", "push"],
  ["CI", 6, "feat/gift-cards", "pull_request", "Unit tests", 40],
  ["Nightly audit", 14, "main", "schedule"],
  ["CI", 21, "main", "push"],
  ["Docs", 23, "main", "push"],
  ["CI", 26, "fix/tax-rounding", "pull_request", undefined, 38],
  ["CI", 29, "fix/tax-rounding", "pull_request", "Lint", 38],
  ["Nightly audit", 38, "main", "schedule"],
  ["Release", 52, "main", "push"],
  ["Nightly audit", 62, "main", "schedule"],
  ["CI", 75, "spike/new-checkout", "pull_request", "Browser tests", 35],
].map(([workflow, hours, branch, event, fails, pull], i) => ({
  id: 52570000 - i * 731,
  workflow: workflow as string,
  start: Math.floor(boot - Number(hours) * HOUR),
  branch: branch as string,
  event: event as string,
  fails: fails as string | undefined,
  pull: pull as number | undefined,
}));
const ago = (hours: number) => Math.floor(boot - hours * HOUR);
const pulls = [
  { number: 42, title: "Save carts between visits", ref: "feat/saved-carts" },
  { number: 41, title: "Document webhook retries", ref: "docs/webhooks" },
  {
    number: 40,
    title: "Sell and redeem gift cards",
    ref: "feat/gift-cards",
    merged: ago(1.3),
  },
  {
    number: 39,
    title: "Try the new product grid",
    ref: "feat/product-grid",
    draft: true,
  },
  {
    number: 38,
    title: "Round tax on each line, not on the total",
    ref: "fix/tax-rounding",
    merged: ago(21.1),
  },
  {
    number: 35,
    title: "Spike: single-page checkout",
    ref: "spike/new-checkout",
    closed: ago(60),
  },
];

/** The same number for the same words, so a refresh never changes the data. */
function noise(words: string) {
  let hash = 7;
  for (const c of words) hash = (hash * 31 + c.charCodeAt(0)) >>> 0;
  return hash;
}
const hex = (run: Run) =>
  noise("sha" + run.id)
    .toString(16)
    .padStart(8, "0")
    .repeat(5);

/** GitHub creates a job when the last job it needs ends. */
function play(run: Run, now: number) {
  const ends = new Map<string, number>();
  const stopped = new Set<string>();
  return plans[run.workflow].flatMap((plan, i) => {
    const needs = plan.needs ?? [];
    const created = Math.max(run.start, ...needs.map((n) => ends.get(n)!));
    const skipped = plan.skipped || needs.some((n) => stopped.has(n));
    const started = created + (skipped ? 0 : 3);
    const change = (noise(run.id + plan.name) % 21) / 100 - 0.1;
    const completed =
      started + (skipped ? 0 : Math.round(plan.seconds * (1 + change)));
    ends.set(plan.name, completed);
    const failed = run.fails === plan.name;
    if (failed || (skipped && !plan.skipped)) stopped.add(plan.name);
    if (created > now) return [];
    const status =
      now >= completed
        ? "completed"
        : now >= started
          ? "in_progress"
          : "queued";
    const id = run.id * 100 + i;
    return [
      {
        id,
        run_id: run.id,
        workflow: run.workflow,
        name: plan.name,
        branch: run.branch,
        sha: hex(run),
        event: run.event,
        url: `https://github.com/${REPO}/actions/runs/${run.id}/job/${id}`,
        status,
        conclusion:
          status !== "completed"
            ? null
            : skipped
              ? "skipped"
              : failed
                ? "failure"
                : "success",
        runnable: true,
        pull: run.pull ?? null,
        worker:
          status === "queued" || skipped ? null : i % 3 === 1 ? "vps-2" : "vps",
        created,
        // GitHub fills this in while a job is still waiting.
        started: status === "queued" ? created : started,
        completed: status === "completed" ? completed : null,
      },
    ];
  });
}

function all() {
  const now = Math.floor(Date.now() / 1000);
  const live: Run[] = [];
  for (let n = 0; boot + n * EVERY <= now; n++)
    live.push({
      id: 52580000 + n * 17,
      workflow: "CI",
      start: boot + n * EVERY,
      branch: n % 2 ? "main" : "feat/saved-carts",
      event: n % 2 ? "push" : "pull_request",
      pull: n % 2 ? undefined : 42,
    });
  return [...live, ...past]
    .flatMap((run) => play(run, now))
    .sort((a, b) => b.created - a.created || b.id - a.id);
}
const jobs = () => all().slice(0, 100);

function pullList(state: string | null) {
  const known = all();
  return pulls
    .filter((p) => {
      const open = !p.merged && !p.closed;
      return state === "all" || open === (state !== "closed");
    })
    .map((p) => {
      const mine = known.filter((j) => j.pull === p.number);
      const ids = [...new Set(mine.map((j) => j.run_id))].slice(0, 12);
      const runs = ids.map((id) => {
        const its = mine.filter((j) => j.run_id === id);
        const open = its.some((j) => j.completed === null);
        return {
          id,
          workflow: its[0].workflow,
          sha: its[0].sha,
          created: Math.min(...its.map((j) => j.created)),
          completed: open ? null : Math.max(...its.map((j) => j.completed!)),
          states: its.map(({ status, conclusion, runnable }) => ({
            status,
            conclusion,
            runnable,
          })),
        };
      });
      const sha = noise("head" + p.number)
        .toString(16)
        .padStart(8, "0");
      return {
        draft: false,
        ...p,
        author: p.number % 2 ? "ama" : "kofi",
        state: p.merged || p.closed ? "closed" : "open",
        closed: p.merged ?? p.closed ?? null,
        merged: p.merged ?? null,
        fork: false,
        head_sha: runs[0]?.sha ?? sha.repeat(5),
        base_sha: noise("base").toString(16).padStart(8, "0").repeat(5),
        simulated_lanes: [],
        runs,
      };
    });
}

function detail(id: number, step: number | null) {
  const job = all().find((j) => j.id === id);
  if (!job) return null;
  const plan = plans[job.workflow].find((p) => p.name === job.name)!;
  const names = [
    "Set up job",
    "Run actions/checkout@v4",
    ...(plan.steps ?? ["Run"]),
    "Complete job",
  ];
  const now = Math.floor(Date.now() / 1000);
  const usual = Math.max(plan.seconds, 1);
  const length = job.completed ? job.completed - job.started : usual;
  // The project's own steps take most of the time.
  const weights = names.map((_, i) =>
    i < 2 || i === names.length - 1 ? 1 : 6,
  );
  const total = weights.reduce((a, b) => a + b, 0);
  const failing = job.conclusion === "failure" ? names.length - 2 : -1;
  let used = 0;
  const steps = names.map((name, i) => {
    const started = job.started + Math.round((length * used) / total);
    used += weights[i];
    const completed = job.started + Math.round((length * used) / total);
    const done = job.completed !== null || now >= completed;
    return {
      number: i + 1,
      name,
      status: done ? "completed" : now >= started ? "in_progress" : "pending",
      conclusion: done ? (i === failing ? "failure" : "success") : null,
      started: now >= started ? started : null,
      completed: done ? completed : null,
    };
  });
  const line = (at: number, text: string) =>
    new Date(at * 1000).toISOString() + " " + text;
  const logs = steps
    .filter((s) => step === null || s.number === step)
    .flatMap((s) => [
      line(s.started ?? 0, "##[group]" + s.name),
      ...Array.from({ length: 6 }, (_, i) =>
        line((s.started ?? 0) + i, `sample output ${i + 1} of 6`),
      ),
      ...(s.conclusion === "failure"
        ? [line(s.completed ?? 0, "##[error]Process completed with code 1.")]
        : []),
      line(s.completed ?? 0, "##[endgroup]"),
    ])
    .join("\n");
  const ready = job.status === "completed";
  return {
    steps,
    runner: "forge-demo-" + String(job.id).slice(-4),
    labels: ["self-hosted", "forge"],
    log_state: ready ? "available" : "pending",
    logs: ready ? logs : "",
    truncated: false,
  };
}

function servers(now: number) {
  return [
    { id: "vps", free_mb: 48200, remote: false },
    { id: "vps-2", free_mb: 112640, remote: true },
    { id: "vps-3", free_mb: 0, remote: true, online: false, last_seen: 0 },
  ].map((w) => ({
    mode: "active",
    ready: true,
    reason: "ready",
    online: true,
    capabilities: ["linux"],
    last_seen: now,
    ...w,
  }));
}

const root = "/api/v1/projects/" + PROJECT;
function answer(url: URL): unknown {
  const now = Math.floor(Date.now() / 1000);
  switch (url.pathname) {
    case "/health/ready":
      return {
        status: "ok",
        checks: [{ name: "database", status: "ok", detail: null }],
      };
    case "/api/v1/session":
      return {
        configured: true,
        github: true,
        login: "demo",
        cache_id: "demo",
        csrf: "demo",
      };
    case "/api/v1/projects":
      return [
        {
          id: PROJECT,
          name: REPO,
          active: true,
          has_runs: true,
          role: "administrator",
          synced: now,
          sync_status: "done",
          failure: null,
        },
      ];
    case root + "/actions":
      return {
        enabled: true,
        runs_on: ["self-hosted", "forge"],
        failure: null,
        jobs: url.searchParams.has("run")
          ? all().filter(
              (j) => String(j.run_id) === url.searchParams.get("run"),
            )
          : jobs(),
      };
    case "/api/v1/activity": {
      const known = jobs();
      const count = (status: string) =>
        known.filter((j) => j.status === status).length;
      return {
        now,
        enabled: true,
        projects: [{ id: PROJECT, name: REPO }],
        summary: {
          running: count("in_progress"),
          queued: count("queued"),
          failed_24h: known.filter(
            (j) => j.conclusion === "failure" && j.completed! > ago(24),
          ).length,
        },
        workers: servers(now).map((w) => ({
          ...w,
          busy: known.some(
            (j) => j.status === "in_progress" && j.worker === w.id,
          ),
        })),
        jobs: known.map((j) => ({
          ...j,
          project_id: PROJECT,
          project_name: REPO,
        })),
      };
    }
    case root + "/pulls":
      return pullList(url.searchParams.get("state"));
    case root + "/runs":
    case root + "/pipelines":
      return [];
    case "/api/v1/workers":
      return servers(now);
    case "/api/v1/storage": {
      const main = { received: 9.1e9, sent: 6.4e8, since: ago(24 * 19) };
      const extra = { received: 3.7e9, sent: 2.1e8, since: ago(24 * 4) };
      return {
        logs: 734003,
        artifacts: 0,
        cache: 6.3e9,
        unmeasured: 1,
        network: {
          received: main.received + extra.received,
          sent: main.sent + extra.sent,
          since: main.since,
        },
        workers: {
          vps: { cache: 4.4e9, network: main },
          "vps-2": { cache: 1.9e9, network: extra },
          "vps-3": { cache: null, network: null },
        },
      };
    }
  }
  const job = url.pathname.match(/\/actions\/(\d+)$/);
  const step = url.searchParams.get("step");
  return job && detail(Number(job[1]), step === null ? null : Number(step));
}

const api: Plugin = {
  name: "demo-api",
  configureServer(server) {
    server.middlewares.use((req, res, next) => {
      const url = new URL(req.url ?? "/", "http://demo");
      if (!/^\/(api|health)\//.test(url.pathname)) return next();
      const body = req.method === "GET" ? answer(url) : null;
      res.statusCode = body ? 200 : 404;
      res.setHeader("Content-Type", "application/json");
      res.end(JSON.stringify(body ?? { detail: "Not in the demo" }));
    });
  },
};

export default defineConfig({ plugins: [react(), api] });
