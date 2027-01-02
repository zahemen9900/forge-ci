import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useActivity } from "../../api/activity";
import { duration } from "../runs/timing";
import { iconUrl } from "./favicon";
import { notificationState } from "./preference";
import { iconState, RunWatcher, type ProjectRun } from "./watch";

function notify({ key, project, run }: ProjectRun, open: () => void) {
  const time = duration((run.completed ?? run.created) - run.created);
  try {
    const notification = new Notification(
      `${project.name} · ${run.workflow} ${run.status} (${time})`,
      {
        body: run.branch + (run.pull ? " · #" + run.pull : ""),
        icon: "/apple-touch-icon.png",
        // Two open tabs, or a second report about a run, show one notification.
        tag: "forge-ci/" + key,
      },
    );
    notification.onclick = () => {
      window.focus();
      open();
      notification.close();
    };
  } catch {
    /* Some phones allow notifications only from a service worker. */
  }
}

/**
 * Keeps activity current for the whole dashboard, and reports it outside the page.
 * Use a key with the account, so nothing carries over to the next one.
 */
export function BuildStatus({ cacheId }: { cacheId: string }) {
  const { data } = useActivity(cacheId, true);
  const navigate = useNavigate();
  const [watcher] = useState(() => new RunWatcher());
  useEffect(() => {
    if (!data) return;
    // Always watch, so that turning notifications on also covers what runs already.
    const ended = watcher.update(data);
    if (notificationState() !== "on") return;
    for (const found of ended)
      notify(found, () =>
        navigate(`/runs?project=${found.project.id}&actions=${found.run.id}`),
      );
  }, [data, watcher, navigate]);
  const icon = data ? iconUrl(iconState(data)) : null;
  useEffect(() => {
    const link = document.querySelector('link[rel="icon"]');
    const plain = link?.getAttribute("href");
    if (!link || !plain || !icon) return;
    link.setAttribute("href", icon);
    return () => link.setAttribute("href", plain);
  }, [icon]);
  return null;
}
