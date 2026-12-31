import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  Box,
  GitPullRequest,
  Moon,
  Play,
  RefreshCw,
  Search,
  Sun,
  X,
} from "lucide-react";
import { useActivity } from "../api/activity";
import { statusName, type ActionsJob, type ActionsView } from "../api/ci";
import type { Project, Pull } from "../api/github";
import { pages } from "../app/pages";
import { useTheme } from "../app/theme";
import { groupRuns } from "../features/runs/graph";
import { Dot, When } from "../features/runs/JobActivity";
import { find, type Item } from "./palette";
import "../styles/palette.css";

type Props = {
  repos: Project[];
  project?: Project;
  cacheId?: string;
  /** Change the repository and stay on the page. */
  openRepo: (id: number) => void;
  close: () => void;
};

/** What the dashboard has loaded for the open repository. Opening the palette loads nothing. */
function useLoaded(cacheId?: string, project?: Project) {
  const cache = useQueryClient();
  const activity = useActivity(cacheId);
  const projectId = project?.id;
  const saved = useMemo(() => {
    const read = <T,>(...key: string[]) =>
      cache
        .getQueriesData<T>({
          queryKey: ["private", cacheId, projectId, ...key],
        })
        .map(([, data]) => data);
    const lists = read<Pull[]>("pulls").flatMap((list) =>
      Array.isArray(list) ? list : [],
    );
    return {
      pulls: [...new Map(lists.map((p) => [p.number, p])).values()].sort(
        (a, b) => b.number - a.number,
      ),
      jobs: read<ActionsView>("ci", `projects/${projectId}/actions`).flatMap(
        (view) => view?.jobs ?? [],
      ),
    };
  }, [cache, cacheId, projectId]);
  const runs = useMemo(() => {
    const live = activity.data?.jobs.filter((j) => j.project_id === projectId);
    // The live list is the newer one.
    const jobs = new Map<number, ActionsJob>(
      [...saved.jobs, ...(live ?? [])].map((j) => [j.id, j]),
    );
    return groupRuns([...jobs.values()]);
  }, [activity.data, projectId, saved.jobs]);
  return { pulls: project ? saved.pulls : [], runs: project ? runs : [] };
}

export function CommandPalette({
  repos,
  project,
  cacheId,
  openRepo,
  close,
}: Props) {
  const navigate = useNavigate();
  const cache = useQueryClient();
  const { theme, toggle } = useTheme();
  const { pulls, runs } = useLoaded(cacheId, project);
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const id = useId();

  useEffect(() => {
    const el = dialog.current;
    const previous = document.activeElement;
    el?.showModal();
    el?.querySelector("input")?.focus();
    return () => {
      el?.close();
      // The page may have changed and taken the old place with it.
      const back =
        previous instanceof HTMLElement &&
        previous !== document.body &&
        previous.isConnected
          ? previous
          : document.getElementById("main");
      back?.focus();
    };
  }, []);

  const search = project ? "?project=" + project.id : "";
  const go = (to: string) => () => navigate(to);
  const items: Item[] = [
    ...[...pages, ["/new", "Run CI on a new project", Play] as const].map(
      ([to, label, Icon]): Item => ({
        id: "page" + to,
        group: "Pages",
        label,
        icon: <Icon size={17} />,
        run: go(to + search),
      }),
    ),
    ...repos.map((repo): Item => ({
      id: "repo" + repo.id,
      group: "Repositories",
      label: repo.name,
      note: repo === project ? "Open now" : undefined,
      icon: <Box size={17} />,
      run: () => openRepo(repo.id),
    })),
    ...pulls.map((pull): Item => ({
      id: "pull" + pull.number,
      group: "Pull requests",
      label: `#${pull.number} ${pull.title}`,
      note: pull.ref,
      words: pull.author,
      icon: <GitPullRequest size={17} />,
      run: go(`/pulls${search}&pull=${pull.number}`),
    })),
    ...runs.map((run): Item => ({
      id: "run" + run.id,
      group: "Runs",
      label: run.workflow,
      note: run.branch,
      words: `${run.id} ${run.status} ${run.sha}`,
      icon: <Dot status={run.status} />,
      run: go(`/runs${search}&actions=${run.id}`),
    })),
    {
      id: "theme",
      group: "Actions",
      label: `Switch to ${theme === "dark" ? "light" : "dark"} theme`,
      words: "toggle light dark appearance",
      icon: theme === "dark" ? <Sun size={17} /> : <Moon size={17} />,
      run: toggle,
    },
    ...(cacheId
      ? [
          {
            id: "refresh",
            group: "Actions" as const,
            label: "Refresh repositories",
            words: "reload update",
            icon: <RefreshCw size={17} />,
            run: () =>
              void cache.invalidateQueries({
                queryKey: ["private", cacheId],
              }),
          },
        ]
      : []),
  ];
  const created = new Map(runs.map((r) => ["run" + r.id, r]));
  const found = find(items, query);
  const flat = found.flatMap((g) => g.items);
  // New data can arrive while this is open. Stay on the same choice.
  const active = Math.max(
    0,
    flat.findIndex((i) => i.id === picked),
  );
  const optionId = (item: Item) => id + item.id;

  function choose(item?: Item) {
    if (!item) return;
    // Give the focus back first, so that a new page can take it.
    close();
    item.run();
  }
  function move(to: number) {
    const item = flat[(to + flat.length) % flat.length];
    if (!item) return;
    setPicked(item.id);
    document
      .getElementById(optionId(item))
      ?.scrollIntoView?.({ block: "nearest" });
  }
  function onKeyDown(e: KeyboardEvent) {
    // Enter may only be accepting a suggestion of the keyboard.
    if (e.nativeEvent.isComposing) return;
    if (e.key === "ArrowDown") move(active + 1);
    else if (e.key === "ArrowUp") move(active - 1);
    else if (e.key === "Enter") choose(flat[active]);
    else if (e.key === "Escape") close();
    else return;
    e.preventDefault();
  }

  return (
    <dialog
      ref={dialog}
      className="palette"
      aria-label="Command palette"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div className="palette-box">
        <Search size={18} aria-hidden="true" />
        <input
          type="text"
          role="combobox"
          aria-label="Search or jump to"
          aria-autocomplete="list"
          aria-expanded={flat.length > 0}
          aria-controls={id}
          aria-activedescendant={
            flat[active] ? optionId(flat[active]) : undefined
          }
          placeholder="Search pages, repositories, runs…"
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          enterKeyHint="go"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setPicked("");
            list.current?.scrollTo?.({ top: 0 });
          }}
          onKeyDown={onKeyDown}
        />
        <button type="button" aria-label="Close" onClick={close}>
          <X size={17} />
        </button>
      </div>
      <div
        ref={list}
        id={id}
        className="palette-list"
        role="listbox"
        aria-label="Results"
        // Keep the focus in the box.
        onMouseDown={(e) => e.preventDefault()}
      >
        {found.map((group) => (
          <div key={group.name} role="group" aria-labelledby={id + group.name}>
            <h3 role="presentation" id={id + group.name}>
              {group.name}
            </h3>
            {group.items.map((item) => {
              const run = created.get(item.id);
              return (
                <div
                  key={item.id}
                  id={optionId(item)}
                  role="option"
                  aria-selected={item === flat[active]}
                  onPointerMove={() => setPicked(item.id)}
                  onClick={() => choose(item)}
                >
                  {item.icon}
                  <strong>{item.label}</strong>
                  {item.note && <span>{item.note}</span>}
                  {run && (
                    <small>
                      {statusName(run.status)} · <When at={run.created} />
                    </small>
                  )}
                </div>
              );
            })}
          </div>
        ))}
      </div>
      <p role="status" className={flat.length ? "visually-hidden" : ""}>
        {flat.length
          ? flat.length + (flat.length === 1 ? " result" : " results")
          : `Nothing matches “${query.trim()}”.`}
      </p>
      <footer aria-hidden="true">
        <span>
          <kbd>↑</kbd>
          <kbd>↓</kbd> Move
        </span>
        <span>
          <kbd>Enter</kbd> Open
        </span>
        <span>
          <kbd>Esc</kbd> Close
        </span>
      </footer>
    </dialog>
  );
}
