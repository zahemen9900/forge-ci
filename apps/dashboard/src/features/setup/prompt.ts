export const BRANCH = "forge-ci/setup";

export type Options = {
  mode: "move" | "new";
  push: boolean;
  manual: boolean;
  notes: string;
};

/** Everything a coding agent needs to know about the runner. See docs/worker-runtime.md. */
export function setupPrompt(
  repo: string,
  runsOn: string[],
  { mode, push, manual, notes }: Options,
) {
  const line = "runs-on: [" + runsOn.join(", ") + "]";
  const triggers = [
    "`pull_request`",
    ...(push ? ["pushes to the default branch"] : []),
    ...(manual ? ["`workflow_dispatch`"] : []),
  ].join(", ");
  const create = `Use the repository's own lint, type check, test and build commands. Read them from its files and do not invent any. Prefer one job over several that repeat the same install. Give the workflow \`permissions: contents: read\` and give each job a \`timeout-minutes\`.`;
  const task =
    mode === "move"
      ? `1. Read every file in \`.github/workflows\` and work out what each job does.
2. Set the line above on every job that can run there under the limits below. Leave all other jobs as they are.
3. Keep the existing triggers, but make sure at least one moved job runs on \`pull_request\`. Never use \`pull_request_target\`.
4. If the repository has no workflows, create \`.github/workflows/ci.yml\` for \`pull_request\` and pushes to the default branch. ${create}`
      : `1. Read the repository and any existing workflows. Do not change the existing workflows.
2. Create \`.github/workflows/forge-ci.yml\` with the line above on every job.
3. Run it on: ${triggers}. Never use \`pull_request_target\`.
4. ${create}`;
  const extra = notes.trim();
  return `Set up Forge CI for the GitHub repository ${repo}.

Forge CI runs GitHub Actions jobs on our own server. GitHub sends a job there when the job has this line:

    ${line}

If you are not already in a clone of ${repo}, clone it first. Start from the latest default branch.

## What to change

${task}

## Limits of the runner

- Linux x86-64 only. Keep Windows, macOS and ARM jobs on GitHub's runners.
- No Docker inside jobs. Keep jobs that use \`services:\`, \`container:\`, \`docker build\` or container actions on GitHub's runners.
- Keep deploy, publish and release jobs on GitHub's runners.
- Do not add other labels to \`runs-on\`. A job that asks for an unknown label is never picked up.
- Node 22, Node 24, uv, Python 3, git and common build tools are installed. Install anything else in the workflow. \`sudo\` works.
- Downloads for npm, pnpm, Yarn, pip, uv, Go, Cargo, Gradle, Maven and Playwright are already kept on the server. In moved jobs, remove \`actions/cache\` steps and \`cache:\` options that only store those downloads.
- The server runs few jobs at a time, so do not add a matrix.

## How to deliver it

1. Change only workflow files. Do not change secrets, and do not skip or weaken a check to make it pass.
2. Commit to a branch named exactly \`${BRANCH}\`. The Forge CI dashboard looks for that name. If the branch exists, continue on it.
3. Push it and open a pull request against the default branch. If GitHub refuses the push because the login lacks the workflow scope, ask me to run \`gh auth refresh -h github.com -s workflow\`.
4. In the pull request, list the jobs that now run on Forge CI and those that stay on GitHub, with the reason for each.
5. Watch the checks. If one fails because of this change, fix it and push again. If it already failed before, say so and leave it.
6. Do not merge. Give me the link to the pull request.
${extra ? "\n## Also\n\n" + extra + "\n" : ""}`;
}
