import { useSyncExternalStore } from "react";

const key = "forge-ci.notifications";
export type NotificationState = "on" | "off" | "denied" | "unsupported";

const listeners = new Set<() => void>();
// Private browsing may disable storage. The current page still works.
let unsaved: string | null = null;

function saved() {
  try {
    return localStorage.getItem(key) ?? unsaved;
  } catch {
    return unsaved;
  }
}
function save(value: "on" | "off") {
  try {
    localStorage.setItem(key, value);
  } catch {
    unsaved = value;
  }
  for (const listener of listeners) listener();
}
export function notificationState(): NotificationState {
  if (typeof Notification === "undefined") return "unsupported";
  if (Notification.permission === "denied") return "denied";
  // The browser can take its permission back at any time.
  return Notification.permission === "granted" && saved() === "on"
    ? "on"
    : "off";
}
/** Call this from a click only. Browsers block pages that ask on their own. */
export async function toggleNotifications() {
  if (notificationState() === "on") return save("off");
  if (notificationState() === "unsupported") return;
  save((await Notification.requestPermission()) === "granted" ? "on" : "off");
}
function subscribe(listener: () => void) {
  listeners.add(listener);
  // Another tab changed the setting, or the browser's own settings did.
  addEventListener("storage", listener);
  addEventListener("focus", listener);
  return () => {
    listeners.delete(listener);
    removeEventListener("storage", listener);
    removeEventListener("focus", listener);
  };
}
export const useNotificationState = () =>
  useSyncExternalStore(subscribe, notificationState);
