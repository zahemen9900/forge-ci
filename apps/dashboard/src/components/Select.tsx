import { Check, ChevronsUpDown } from "lucide-react";
import {
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";

type Value = string | number;
export type Option<T extends Value> = {
  value: T;
  label: string;
  /** Shown before the label. */
  mark?: ReactNode;
};

/** Find what was typed in "owner/name" or in "name" alone. Repeating a letter moves on. */
function match(options: Option<Value>[], typed: string, from: number) {
  const same = [...typed].every((c) => c === typed[0]);
  const text = same ? typed[0] : typed;
  const start = same ? from + 1 : from;
  for (let i = 0; i < options.length; i++) {
    const at = (start + i + options.length) % options.length;
    const name = options[at].label.toLowerCase();
    if (name.startsWith(text) || name.split("/").pop()!.startsWith(text))
      return at;
  }
  return -1;
}

function place(trigger: HTMLElement, count: number): CSSProperties {
  const box = trigger.getBoundingClientRect();
  const width = document.documentElement.clientWidth;
  // Open upwards when the options do not fit below and there is more space above.
  const below = window.innerHeight - box.bottom - 18;
  const above = box.top - 18;
  const wanted = Math.min(380, count * 36 + 12);
  const up = below < wanted && above > below;
  // Long names may use the space beside the sidebar. Grow towards the wider side.
  const side =
    box.left + box.right > width
      ? { right: width - box.right, maxWidth: Math.min(420, box.right - 12) }
      : { left: box.left, maxWidth: Math.min(420, width - box.left - 12) };
  return {
    ...(up
      ? { bottom: window.innerHeight - box.top + 6 }
      : { top: box.bottom + 6 }),
    ...side,
    minWidth: box.width,
    maxHeight: Math.min(380, up ? above : below),
  };
}

/** A select-only combobox. Focus stays on the button and the active option is announced. */
export function Select<T extends Value>({
  label,
  listLabel = label,
  options,
  value,
  onSelect,
  icon,
  placeholder = "",
  empty,
  className = "",
}: {
  label: string;
  listLabel?: string;
  options: Option<T>[];
  value?: T;
  onSelect: (value: T) => void;
  icon?: ReactNode;
  placeholder?: string;
  /** Shown when there is nothing to choose. */
  empty?: string;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [current, setCurrent] = useState<{ value?: T; at: number }>({
    at: 0,
  });
  const [style, setStyle] = useState<CSSProperties>({});
  const trigger = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const typed = useRef({ text: "", at: 0 });
  const id = useId();
  // The list can change while the menu is open. Stay on the same option.
  const same = options.findIndex((o) => o.value === current.value);
  const chosen = options.findIndex((o) => o.value === value);
  const selected = options[chosen];
  const active =
    same < 0 ? Math.min(current.at, Math.max(0, options.length - 1)) : same;
  const point = (at: number) => setCurrent({ value: options[at]?.value, at });

  useLayoutEffect(() => {
    if (!open) return;
    const move = () =>
      trigger.current && setStyle(place(trigger.current, options.length));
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
  }, [open, options.length]);
  // Not on hover: the list would move under the pointer.
  const [reveal, setReveal] = useState(0);
  useEffect(() => {
    if (open)
      list.current
        ?.querySelector('[data-active="true"]')
        ?.scrollIntoView?.({ block: "nearest" });
  }, [open, reveal]);

  function show(at = chosen) {
    point(Math.max(0, at));
    setReveal((n) => n + 1);
    setOpen(true);
  }
  function choose(at: number) {
    const option = options[at];
    if (!option) return;
    setOpen(false);
    if (at !== chosen) onSelect(option.value);
  }
  function onKeyDown(e: KeyboardEvent) {
    const last = options.length - 1;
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
      const from = open ? active : chosen;
      const found = match(options, typed.current.text, from);
      show(found < 0 ? Math.max(0, from) : found);
    } else return;
    e.preventDefault();
  }

  return (
    <>
      <button
        ref={trigger}
        type="button"
        className={"switcher " + className}
        role="combobox"
        aria-label={label}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-activedescendant={open ? id + active : undefined}
        title={selected?.label}
        onClick={() => {
          // Safari does not focus a clicked button.
          trigger.current?.focus();
          if (open) setOpen(false);
          else show();
        }}
        onKeyDown={onKeyDown}
        onBlur={() => setOpen(false)}
      >
        {icon ?? selected?.mark}
        <span>{selected?.label ?? placeholder}</span>
        <ChevronsUpDown size={15} />
      </button>
      {open &&
        createPortal(
          <div
            ref={list}
            id={id}
            className="select-menu"
            role="listbox"
            aria-label={listLabel}
            style={style}
            // Keep the focus on the button, also while dragging the scrollbar.
            onMouseDown={(e) => e.preventDefault()}
          >
            {options.map((option, i) => (
              <div
                key={option.value}
                id={id + i}
                role="option"
                aria-selected={i === chosen}
                data-active={i === active}
                title={option.label}
                onPointerMove={() => point(i)}
                onClick={() => choose(i)}
              >
                {option.mark}
                <span>{option.label}</span>
                {i === chosen && <Check size={15} />}
              </div>
            ))}
            {!options.length && empty && (
              <div
                id={id + 0}
                role="option"
                aria-selected={false}
                aria-disabled
              >
                {empty}
              </div>
            )}
          </div>,
          document.body,
        )}
    </>
  );
}
