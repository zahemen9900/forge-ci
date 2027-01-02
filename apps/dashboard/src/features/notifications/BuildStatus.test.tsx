import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, useLocation } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ActivityView } from "../../api/activity";
import { job, NOW, view } from "../activity/fixture";
import { BuildStatus } from "./BuildStatus";
import { NotificationBell, NotificationSettings } from "./NotificationControl";
import { SETTLE } from "./watch";

type Sent = { title: string; onclick?: () => void; close: () => void } & {
  options: NotificationOptions;
};
let sent: Sent[];
let ask: ReturnType<typeof vi.fn<() => Promise<NotificationPermission>>>;
function browser(permission: NotificationPermission, answer = permission) {
  sent = [];
  class Fake {
    static permission = permission;
    static requestPermission = (ask = vi.fn(async () => {
      Fake.permission = answer;
      return answer;
    }));
    close = vi.fn();
    onclick?: () => void;
    constructor(
      public title: string,
      public options: NotificationOptions,
    ) {
      sent.push(this);
    }
  }
  vi.stubGlobal("Notification", Fake);
}
const icon = () =>
  document.querySelector('link[rel="icon"]')!.getAttribute("href")!;
beforeEach(() => {
  document.head.innerHTML = '<link rel="icon" href="/forge.svg">';
});
afterEach(() => {
  document.head.innerHTML = "";
});

function Address() {
  const { pathname, search } = useLocation();
  return <output data-testid="address">{pathname + search}</output>;
}
function mount(first: ActivityView) {
  vi.stubGlobal("fetch", async () => Response.json(first));
  const cache = new QueryClient();
  const tree = (cacheId?: string) => (
    <MemoryRouter>
      <QueryClientProvider client={cache}>
        {cacheId && <BuildStatus key={cacheId} cacheId={cacheId} />}
        <NotificationBell />
        <Address />
      </QueryClientProvider>
    </MemoryRouter>
  );
  const page = render(tree("sam"));
  return {
    signOut: () => page.rerender(tree()),
    next: (data: ActivityView, cacheId = "sam") =>
      act(async () => {
        cache.setQueryData(["private", cacheId, "activity"], data);
        await new Promise((done) => setTimeout(done));
      }),
    loaded: () =>
      vi.waitFor(() =>
        expect(
          cache.getQueryData(["private", "sam", "activity"]),
        ).toBeDefined(),
      ),
  };
}
const running = job(1, { project_name: "WrazyAI/work-os", pull: 41 });
const ended = {
  ...running,
  status: "completed",
  conclusion: "success",
  created: NOW - 1175 - SETTLE,
  completed: NOW - SETTLE,
};

it("asks for permission only after a click", async () => {
  browser("default", "granted");
  const page = mount(view([running]));
  await page.loaded();
  expect(ask).not.toHaveBeenCalled();
  const bell = screen.getByRole("button", { name: "Build notifications" });
  expect(bell).toHaveAttribute("aria-pressed", "false");
  await userEvent.click(bell);
  expect(ask).toHaveBeenCalledOnce();
  expect(bell).toHaveAttribute("aria-pressed", "true");
  expect(localStorage.getItem("forge-ci.notifications")).toBe("on");
  await userEvent.click(bell);
  expect(bell).toHaveAttribute("aria-pressed", "false");
  expect(localStorage.getItem("forge-ci.notifications")).toBe("off");
});

it("says when a build ends, and a click opens its run", async () => {
  localStorage.setItem("forge-ci.notifications", "on");
  browser("granted");
  const focus = vi.spyOn(window, "focus").mockImplementation(() => {});
  const old = job(9, { status: "completed", conclusion: "failure" });
  const page = mount(view([running, old]));
  await page.loaded();
  await page.next(view([ended, old]));
  expect(sent.map((n) => n.title)).toEqual([
    "WrazyAI/work-os · CI succeeded (19m 35s)",
  ]);
  expect(sent[0].options.body).toBe("main · #41");
  await page.next(view([ended, old], { now: NOW + 5 }));
  expect(sent).toHaveLength(1);
  act(() => sent[0].onclick!());
  expect(focus).toHaveBeenCalled();
  expect(sent[0].close).toHaveBeenCalled();
  expect(screen.getByTestId("address")).toHaveTextContent(
    "/runs?project=11&actions=101",
  );
});

it("sends nothing until it is turned on", async () => {
  browser("granted");
  const page = mount(view([running]));
  await page.loaded();
  await page.next(view([ended]));
  expect(sent).toEqual([]);
});

it("survives a browser that only allows notifications from a service worker", async () => {
  localStorage.setItem("forge-ci.notifications", "on");
  browser("granted");
  const { permission } = Notification;
  vi.stubGlobal(
    "Notification",
    Object.assign(
      function () {
        throw new TypeError("Illegal constructor");
      },
      { permission },
    ),
  );
  const page = mount(view([running]));
  await page.loaded();
  await page.next(view([ended]));
  expect(icon()).toBe("/forge.svg");
});

it("shows the state in the tab icon and puts it back after signing out", async () => {
  browser("default");
  const page = mount(view([running]));
  await page.loaded();
  await vi.waitFor(() => expect(icon()).toMatch(/^data:image\/svg\+xml,/));
  const amber = icon();
  await page.next(view([{ ...ended, conclusion: "failure" }]));
  expect(icon()).toMatch(/^data:image\/svg\+xml,/);
  expect(icon()).not.toBe(amber);
  page.signOut();
  expect(icon()).toBe("/forge.svg");
});

it("explains in the settings why a browser sends nothing", () => {
  browser("denied");
  const { unmount } = render(<NotificationSettings />);
  expect(screen.getByRole("switch")).toBeDisabled();
  expect(screen.getByText(/blocked/)).toBeVisible();
  unmount();
  vi.stubGlobal("Notification", undefined);
  render(<NotificationSettings />);
  expect(screen.getByRole("switch")).toBeDisabled();
  expect(screen.getByText(/does not support/)).toBeVisible();
});
