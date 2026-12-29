import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";
import { RepoSwitcher } from "./RepoSwitcher";

const repos = ["acme/app", "acme/api", "beta/tools", "acme/web"].map(
  (name, i) => ({ id: i + 1, name }),
);
function setup(selected: number | undefined = 0, items = repos) {
  const onSelect = vi.fn();
  render(
    <>
      <RepoSwitcher
        repos={items}
        selected={selected < 0 ? undefined : items[selected]}
        onSelect={onSelect}
      />
      <button>Next</button>
    </>,
  );
  const box = screen.getByRole("combobox", { name: "Repository" });
  const active = () =>
    document.getElementById(box.getAttribute("aria-activedescendant")!)
      ?.textContent;
  return { onSelect, box, active, user: userEvent.setup() };
}

it("opens with the pointer and selects", async () => {
  const { box, user, onSelect } = setup();
  expect(box).toHaveAttribute("aria-expanded", "false");
  await user.click(box);
  const list = screen.getByRole("listbox");
  expect(box).toHaveAttribute("aria-expanded", "true");
  expect(box).toHaveAttribute("aria-controls", list.id);
  expect(within(list).getAllByRole("option")).toHaveLength(4);
  expect(screen.getByRole("option", { selected: true })).toHaveTextContent(
    "acme/app",
  );
  await user.click(screen.getByRole("option", { name: "acme/web" }));
  expect(onSelect).toHaveBeenCalledExactlyOnceWith(4);
  expect(screen.queryByRole("listbox")).toBeNull();
  expect(box).toHaveFocus();
});

it("follows the keyboard", async () => {
  const { box, user, onSelect, active } = setup();
  await user.tab();
  expect(box).toHaveFocus();
  await user.keyboard("{ArrowDown}");
  expect(active()).toBe("acme/app");
  await user.keyboard("{ArrowUp}{ArrowDown}{ArrowDown}");
  expect(active()).toBe("beta/tools");
  await user.keyboard("{End}{ArrowDown}");
  expect(active()).toBe("acme/web");
  await user.keyboard("{Home}");
  expect(active()).toBe("acme/app");
  await user.keyboard("{End}{Escape}");
  expect(screen.queryByRole("listbox")).toBeNull();
  expect(box).toHaveFocus();
  expect(onSelect).not.toHaveBeenCalled();
  await user.keyboard(" {ArrowDown} ");
  expect(onSelect).toHaveBeenCalledExactlyOnceWith(2);
  // Choosing the open repository again changes nothing.
  await user.keyboard("{Enter}{Enter}");
  expect(onSelect).toHaveBeenCalledOnce();
  await user.keyboard("{End}{Tab}");
  expect(onSelect).toHaveBeenLastCalledWith(4);
  expect(screen.getByRole("button", { name: "Next" })).toHaveFocus();
});

it("finds a repository by typing its owner or its name", async () => {
  const { user, active } = setup();
  await user.tab();
  await user.keyboard("too");
  expect(active()).toBe("beta/tools");
  await new Promise((resolve) => setTimeout(resolve, 650));
  // One letter again moves to the next match.
  await user.keyboard("a");
  expect(active()).toBe("acme/web");
  await user.keyboard("a");
  expect(active()).toBe("acme/app");
  await new Promise((resolve) => setTimeout(resolve, 650));
  await user.keyboard("{End}acme/ap");
  expect(active()).toBe("acme/app");
  await user.keyboard("i");
  expect(active()).toBe("acme/api");
});

it("stays on the same repository when the list changes", async () => {
  const onSelect = vi.fn();
  const menu = (items: typeof repos) => (
    <RepoSwitcher repos={items} selected={repos[0]} onSelect={onSelect} />
  );
  const { rerender } = render(menu(repos));
  const user = userEvent.setup();
  await user.tab();
  await user.keyboard("{Enter}{ArrowDown}{ArrowDown}");
  rerender(menu([{ id: 9, name: "acme/new" }, ...repos]));
  expect(document.querySelector('[data-active="true"]')).toHaveTextContent(
    "beta/tools",
  );
  await user.keyboard("{Enter}");
  expect(onSelect).toHaveBeenCalledExactlyOnceWith(3);
});

it("closes when something else is used", async () => {
  const { box, user, onSelect } = setup();
  await user.click(box);
  await user.click(document.body);
  expect(screen.queryByRole("listbox")).toBeNull();
  await user.click(box);
  await user.click(box);
  expect(screen.queryByRole("listbox")).toBeNull();
  expect(onSelect).not.toHaveBeenCalled();
});

it("asks for a choice when the address names an unknown repository", async () => {
  const { box, user, onSelect } = setup(-1);
  expect(box).toHaveTextContent("Choose repository");
  await user.click(box);
  expect(screen.queryByRole("option", { selected: true })).toBeNull();
  await user.keyboard("{Enter}");
  expect(onSelect).toHaveBeenCalledExactlyOnceWith(1);
});

it("explains an empty list", async () => {
  const { box, user, onSelect } = setup(-1, []);
  await user.click(box);
  expect(screen.getByRole("option")).toHaveTextContent("No repository has run");
  await user.keyboard("{End}{ArrowUp}a{Enter}");
  expect(onSelect).not.toHaveBeenCalled();
});
