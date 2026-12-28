import { expect, it } from "vitest";
import { BRANCH, setupPrompt } from "./prompt";

const base = { mode: "move", push: true, manual: false, notes: " " } as const;
const runsOn = ["self-hosted", "forge"];
it("names the repository, the runner line and the branch to watch", () => {
  const text = setupPrompt("acme/app", runsOn, base);
  for (const part of [
    "acme/app",
    "    runs-on: [self-hosted, forge]\n",
    "`" + BRANCH + "`",
    "Do not merge",
    "Keep the existing triggers",
  ])
    expect(text).toContain(part);
  expect(text).not.toContain("## Also");
});
it("applies the chosen options", () => {
  const text = setupPrompt("acme/app", runsOn, {
    mode: "new",
    push: false,
    manual: true,
    notes: "Skip e2e",
  });
  expect(text).toContain("Do not change the existing workflows");
  expect(text).toContain("Run it on: `pull_request`, `workflow_dispatch`.");
  expect(text).toContain("## Also\n\nSkip e2e");
});
