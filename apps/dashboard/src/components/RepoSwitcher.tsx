import { Box, Check, ChevronsUpDown } from "lucide-react";
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
} from "react";
import { createPortal } from "react-dom";

type Repo = { id: number; name: string };

/** Find what was typed in "owner/name" or in "name" alone. Repeating a letter moves on. */
function match(repos: Repo[], typed: string, from: number) {
  const same = [...typed].every((c) => c === typed[0]);
  const text = same ? typed[0] : typed;
  const start = same ? from + 1 : from;
  for (let i = 0; i < repos.length; i++) {
    const at = (start + i + repos.length) % repos.length;
    const name = repos[at].name.toLowerCase();
    if (name.startsWith(text) || name.split("/").pop()!.startsWith(text))
      return at;
  }
  return -1;
}

function place(trigger: HTMLElement): CSSProperties {
  const box = trigger.getBoundingClientRect();
  const width = document.documentElement.clientWidth;
  const top = box.bottom + 6;
  // Long names may use the space beside the sidebar. Grow towards the wider side.
  const side =
    box.left + box.right > width
      ? { right: width - box.right, maxWidth: Math.min(420, box.right - 12) }
      : { left: box.left, maxWidth: Math.min(420, width - box.left - 12) };
  return {
    top,
    ...side,
    minWidth: box.width,
    maxHeight: Math.max(120, Math.min(380, window.innerHeight - top - 12)),
  };
}

/** A select-only combobox. Focus stays on the button and the active option is announced. */
export function RepoSwitcher({
  repos,
  selected,
  onSelect,
}: {
  repos: Repo[];
  selected?: Repo;
  onSelect: (id: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const [current, setCurrent] = useState<{ id?: number; at: number }>({
    at: 0,
  });
  const [style, setStyle] = useState<CSSProperties>({});
  const trigger = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const typed = useRef({ text: "", at: 0 });
  const id = useId();
  // The list can change while the menu is open. Stay on the same repository.
  const same = repos.findIndex((r) => r.id === current.id);
  const active =
    same < 0 ? Math.min(current.at, Math.max(0, repos.length - 1)) : same;
  const point = (at: number) => setCurrent({ id: repos[at]?.id, at });

  useLayoutEffect(() => {
    if (!open) return;
    const move = () => trigger.current && setStyle(place(trigger.current));
    move();
    const outside = (e: PointerEvent) => {
      const target = e.target as Node;
      if (!trigger.current?.contains(target) && !list.current?.contains(target))
        setOpen(false);
    };
    window.addEventListener("resize", move);
    window.addEventListener("scroll", move, true);
    document.addEventListener("pointerdown", outside);
    return () => {
      window.removeEventListener("resize", move);
      window.removeEventListener("scroll", move, true);
      document.removeEventListener("pointerdown", outside);
    };
  }, [open]);
  // Not on hover: the list would move under the pointer.
  const [reveal, setReveal] = useState(0);
  useEffect(() => {
    if (open)
      list.current
        ?.querySelector('[data-active="true"]')
        ?.scrollIntoView?.({ block: "nearest" });
  }, [open, reveal]);

  function show(at = repos.findIndex((r) => r.id === selected?.id)) {
    point(Math.max(0, at));
    setReveal((n) => n + 1);
    setOpen(true);
  }
  function choose(at: number) {
    const repo = repos[at];
    if (!repo) return;
    setOpen(false);
    if (repo.id !== selected?.id) onSelect(repo.id);
  }
  function onKeyDown(e: KeyboardEvent) {
    const last = repos.length - 1;
    const moves: Record<string, number> = {
      ArrowDown: Math.min(last, active + 1),
      ArrowUp: Math.max(0, active - 1),
      PageDown: Math.min(last, active + 10),
      PageUp: Math.max(0, active - 10),
      Home: 0,
      End: last,
    };
    if (e.ctrlKey || e.metaKey) return;
    if (e.key === "Tab") {
      if (open) choose(active);
      return;
    }
    if (e.key === "Escape") {
      if (!open) return;
      setOpen(false);
    } else if (e.key === "Enter" || e.key === " ") {
      if (open) choose(active);
      else show();
    } else if (e.key in moves) {
      if (open || e.key === "Home" || e.key === "End") show(moves[e.key]);
      else show();
    } else if (e.key.length === 1 && !e.altKey) {
      const now = Date.now();
      const text = now - typed.current.at < 600 ? typed.current.text : "";
      typed.current = { text: text + e.key.toLowerCase(), at: now };
      const from = open
        ? active
        : repos.findIndex((r) => r.id === selected?.id);
      const found = match(repos, typed.current.text, from);
      show(found < 0 ? Math.max(0, from) : found);
    } else return;
    e.preventDefault();
  }

  return (
    <>
      <button
        ref={trigger}
        type="button"
        className="switcher"
        role="combobox"
        aria-label="Repository"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-activedescendant={open ? id + active : undefined}
        title={selected?.name}
        onClick={() => {
          // Safari does not focus a clicked button.
          trigger.current?.focus();
          if (open) setOpen(false);
          else show();
        }}
        onKeyDown={onKeyDown}
        onBlur={() => setOpen(false)}
      >
        <Box size={17} />
        <span>{selected?.name ?? "Choose repository"}</span>
        <ChevronsUpDown size={15} />
      </button>
      {open &&
        createPortal(
          <div
            ref={list}
            id={id}
            className="repo-menu"
            role="listbox"
            aria-label="Repositories"
            style={style}
            // Keep the focus on the button, also while dragging the scrollbar.
            onMouseDown={(e) => e.preventDefault()}
          >
            {repos.map((repo, i) => (
              <div
                key={repo.id}
                id={id + i}
                role="option"
                aria-selected={repo.id === selected?.id}
                data-active={i === active}
                title={repo.name}
                onPointerMove={() => point(i)}
                onClick={() => choose(i)}
              >
                <span>{repo.name}</span>
                {repo.id === selected?.id && <Check size={15} />}
              </div>
            ))}
            {!repos.length && (
              <div
                id={id + 0}
                role="option"
                aria-selected={false}
                aria-disabled
              >
                No repository has run CI yet
              </div>
            )}
          </div>,
          document.body,
        )}
    </>
  );
}
