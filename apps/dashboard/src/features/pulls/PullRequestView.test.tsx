import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import type { Project, PullDetail } from "../../api/github";
import { PullRequestView } from "./PullRequestView";

const project: Project = {
  id: 11,
  name: "acme/one",
  active: true,
  has_runs: true,
  role: "administrator",
  synced: 1798452000,
  sync_status: "done",
  failure: null,
};

const detailFixture: PullDetail = {
  number: 42,
  title: "Add streaming diff inspector",
  body: "## Summary\n- [x] Parse patches\n- [x] Render inline threads",
  author: "alice",
  state: "open",
  draft: false,
  head_sha: "a".repeat(40),
  base_sha: "b".repeat(40),
  ref: "feat/diff-inspector",
  base_ref: "main",
  fork: false,
  created: 1798450000,
  updated: 1798451000,
  closed: null,
  merged: null,
  merged_by: null,
  mergeable_state: "clean",
  labels: [{ name: "dashboard", color: "ef581d" }],
  assignees: ["alice"],
  requested_reviewers: ["carol"],
  additions: 14,
  deletions: 3,
  changed_files: 2,
  commits_count: 1,
  url: "https://github.com/acme/one/pull/42",
  simulated_lanes: [],
  runs: [
    {
      id: 900,
      workflow: "CI",
      sha: "a".repeat(40),
      created: 1798450500,
      completed: 1798450620,
      states: [{ status: "completed", conclusion: "success", runnable: true }],
    },
  ],
  jobs: [
    {
      id: 501,
      run_id: 900,
      workflow: "CI",
      name: "Unit tests",
      status: "completed",
      conclusion: "success",
      runnable: true,
      sha: "a".repeat(40),
      created: 1798450500,
      started: 1798450505,
      completed: 1798450620,
      worker: "vps-1",
      url: "https://github.com/acme/one/actions/runs/900/job/501",
    },
  ],
  commits: [
    {
      sha: "a".repeat(40),
      message: "feat: build diff viewer\n\nSupports unified and split modes.",
      author: "alice",
      author_name: "Alice Dev",
      authored: 1798450100,
      url: "https://github.com/acme/one/commit/" + "a".repeat(40),
    },
  ],
  commits_truncated: false,
  files: [
    {
      filename: "src/diff.ts",
      status: "modified",
      additions: 10,
      deletions: 3,
      changes: 13,
      patch:
        "@@ -1,3 +1,4 @@\n export const mode = 'unified';\n-export const limit = 10;\n+export const limit = 25;\n export const ok = true;\n",
      url: "https://github.com/acme/one/blob/aaa/src/diff.ts",
    },
    {
      filename: "README.md",
      status: "added",
      additions: 4,
      deletions: 0,
      changes: 4,
      patch: "@@ -0,0 +1,2 @@\n+# Diff Viewer\n+Fast and clean.\n",
      url: "https://github.com/acme/one/blob/aaa/README.md",
    },
  ],
  files_truncated: false,
  comments: [
    {
      id: 1,
      author: "bob",
      author_association: "MEMBER",
      body: "Love how clean the split mode is!",
      created: 1798450700,
      url: "https://github.com/acme/one/pull/42#issuecomment-1",
    },
  ],
  comments_truncated: false,
  reviews: [
    {
      id: 2,
      author: "bob",
      state: "APPROVED",
      body: "LGTM!",
      submitted: 1798450800,
      commit_sha: "a".repeat(40),
      url: "https://github.com/acme/one/pull/42#pullrequestreview-2",
    },
  ],
  review_comments: [
    {
      id: 3,
      review_id: 2,
      author: "bob",
      body: "Good bump to 25.",
      path: "src/diff.ts",
      line: 2,
      original_line: 2,
      side: "RIGHT",
      diff_hunk: "@@ -1,3 +1,4 @@\n+export const limit = 25;",
      created: 1798450790,
      outdated: false,
      url: "https://github.com/acme/one/pull/42#discussion_r3",
    },
  ],
  review_comments_truncated: false,
  github_available: true,
  github_error: null,
};

function renderView(detail: PullDetail = detailFixture) {
  vi.stubGlobal("fetch", async () => Response.json(detail));
  const back = vi.fn();
  render(
    <MemoryRouter initialEntries={["/pulls?project=11&pull=42"]}>
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <PullRequestView
          project={project}
          cacheId="test"
          number={42}
          back={back}
        />
      </QueryClientProvider>
    </MemoryRouter>,
  );
  return { back };
}

describe("PullRequestView", () => {
  it("shows overview, CI checks, comments, commits, and interactive unified/split diffs", async () => {
    const user = userEvent.setup();
    renderView();

    expect(
      await screen.findByRole("heading", { name: /Add streaming diff inspector/ }),
    ).toBeVisible();
    expect(screen.getByText("2 of 2 tasks")).toBeVisible();
    expect(screen.getByText("Unit tests")).toBeVisible();
    expect(screen.getByText("vps-1")).toBeVisible();
    expect(screen.getByText("Love how clean the split mode is!")).toBeVisible();
    expect(screen.getByText("LGTM!")).toBeVisible();
    expect(screen.getByText("Good bump to 25.")).toBeVisible();

    // Jump straight from a review thread in Overview into Files changed!
    await user.click(screen.getByRole("button", { name: "View in diff" }));
    expect(
      screen.getByRole("tab", { name: /Files changed/ }),
    ).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("25")).toBeVisible();
    expect(screen.getByText("10")).toBeVisible();
    expect(screen.getByText("Good bump to 25.")).toBeVisible();

    // Switch to split diff view and filter files.
    await user.click(screen.getByRole("button", { name: "Split" }));
    expect(screen.getByRole("button", { name: "Split" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await user.type(screen.getByLabelText("Filter changed files"), "README");
    expect(screen.getByText("Fast and clean.")).toBeVisible();
    expect(screen.queryByText("Good bump to 25.")).toBeNull();

    // Commits tab
    await user.click(screen.getByRole("tab", { name: /Commits/ }));
    expect(screen.getByText("feat: build diff viewer")).toBeVisible();
    await user.click(screen.getByRole("button", { name: "···" }));
    expect(
      screen.getByText("Supports unified and split modes."),
    ).toBeVisible();

    // Checks tab
    await user.click(screen.getByRole("tab", { name: /Checks & CI/ }));
    expect(screen.getByText("Unit tests")).toBeVisible();
  });

  it("shows graceful notice when live GitHub data is unavailable", async () => {
    renderView({
      ...detailFixture,
      github_available: false,
      github_error: "rate_limited",
      files: [],
      commits: [],
      comments: [],
      reviews: [],
      review_comments: [],
    });
    expect(
      await screen.findByText(/GitHub rate-limited live reads right now/),
    ).toBeVisible();
    expect(screen.getByText("Unit tests")).toBeVisible();
  });

  it("bypasses server cache with refresh=1 when clicking Refresh", async () => {
    const user = userEvent.setup();
    const urls: string[] = [];
    vi.stubGlobal("fetch", async (url: string) => {
      urls.push(String(url));
      return Response.json(
        String(url).includes("refresh=1")
          ? { ...detailFixture, title: "Updated diff inspector title" }
          : detailFixture,
      );
    });
    render(
      <MemoryRouter initialEntries={["/pulls?project=11&pull=42"]}>
        <QueryClientProvider
          client={
            new QueryClient({ defaultOptions: { queries: { retry: false } } })
          }
        >
          <PullRequestView
            project={project}
            cacheId="test"
            number={42}
            back={vi.fn()}
          />
        </QueryClientProvider>
      </MemoryRouter>,
    );
    expect(
      await screen.findByRole("heading", { name: /Add streaming diff inspector/ }),
    ).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    expect(
      await screen.findByRole("heading", { name: /Updated diff inspector title/ }),
    ).toBeVisible();
    expect(urls).toEqual([
      "/api/v1/projects/11/pulls/42/detail",
      "/api/v1/projects/11/pulls/42/detail?refresh=1",
    ]);
  });

  it("hides bot noise and outdated review threads via discussion focus toggles", async () => {
    const user = userEvent.setup();
    renderView({
      ...detailFixture,
      comments: [
        ...detailFixture.comments,
        {
          id: 99,
          author: "coderabbitai[bot]",
          body: "Automated bot summary",
          created: 1798450750,
          url: "https://github.com/acme/one/pull/42#issuecomment-99",
        },
      ],
      review_comments: [
        ...detailFixture.review_comments,
        {
          id: 4,
          review_id: 2,
          author: "bob",
          body: "Old outdated nit",
          path: "src/diff.ts",
          line: null,
          original_line: 1,
          side: "RIGHT",
          diff_hunk: "@@ -1 +1 @@",
          created: 1798450795,
          outdated: true,
          url: "https://github.com/acme/one/pull/42#discussion_r4",
        },
      ],
    });

    expect(await screen.findByText("Automated bot summary")).toBeVisible();
    expect(screen.getByText("Old outdated nit")).toBeVisible();

    await user.click(screen.getByRole("button", { name: /Hide bots/ }));
    expect(screen.queryByText("Automated bot summary")).toBeNull();
    expect(screen.getByText("Love how clean the split mode is!")).toBeVisible();

    await user.click(screen.getByRole("button", { name: /Hide outdated/ }));
    expect(screen.queryByText("Old outdated nit")).toBeNull();
    expect(screen.getByText("Good bump to 25.")).toBeVisible();
  });
});
