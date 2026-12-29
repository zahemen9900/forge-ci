import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { HistoryStrip } from "./HistoryStrip";

const run = {
  id: 1,
  workflow: "CI",
  status: "failed",
  sha: "a".repeat(40),
  branch: "topic",
  event: "pull_request",
  created: 1700000000,
  completed: 1700000132,
};
const job = {
  id: 5,
  workflow: "CI",
  name: "Unit tests",
  branch: "topic",
  sha: run.sha,
  url: "",
  status: "completed",
  conclusion: "failure",
  runnable: true,
  created: run.created,
  started: run.created,
  completed: run.completed,
};

it("describes a run while it is pointed at or focused", async () => {
  const choose = vi.fn();
  render(
    <HistoryStrip
      runs={[
        { ...run, jobs: [job] },
        { ...run, id: 2, status: "succeeded" },
      ]}
      now={0}
      action="Show this run"
      choose={choose}
    />,
  );
  const user = userEvent.setup();
  // Oldest first, so the newest is on the right.
  const [older, newest] = screen.getAllByRole("button");
  expect(screen.queryByRole("tooltip")).toBeNull();
  await user.hover(newest);
  const tip = screen.getByRole("tooltip");
  for (const text of ["Failed", "2m 12s", "topic", "aaaaaaaa", "Pull request"])
    expect(tip).toHaveTextContent(text);
  expect(tip).toHaveTextContent("Failed at Unit tests");
  expect(newest).toHaveAttribute("aria-describedby", tip.id);
  expect(newest).not.toHaveAttribute("title");
  await user.hover(older);
  expect(screen.getByRole("tooltip")).toHaveTextContent("Succeeded");
  fireEvent.keyDown(window, { key: "Escape" });
  expect(screen.queryByRole("tooltip")).toBeNull();
  await user.click(newest);
  expect(choose).toHaveBeenCalledExactlyOnceWith(1);
});

it("stays open while the pointer moves onto the card", async () => {
  const choose = vi.fn();
  render(
    <HistoryStrip
      runs={[run]}
      now={0}
      action="Show this run"
      choose={choose}
    />,
  );
  const user = userEvent.setup();
  const wait = () => new Promise((done) => setTimeout(done, 250));
  await user.hover(screen.getByRole("button"));
  // The gap between the bar and the card.
  await user.hover(document.body);
  await user.hover(screen.getByRole("tooltip"));
  await act(wait);
  await user.click(screen.getByText("Show this run"));
  expect(choose).toHaveBeenCalledExactlyOnceWith(1);
  await user.hover(document.body);
  await act(wait);
  expect(screen.queryByRole("tooltip")).toBeNull();
});
