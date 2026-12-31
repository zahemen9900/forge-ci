import { Bell, BellOff, BellRing } from "lucide-react";
import {
  toggleNotifications,
  useNotificationState,
  type NotificationState,
} from "./preference";

const notes: Record<NotificationState, string> = {
  on: "You will hear about builds that end while the dashboard is open in a tab.",
  off: "Get a message from your browser when a build succeeds or fails.",
  denied:
    "Your browser has blocked notifications from this address. Allow them in its site settings first.",
  unsupported: "This browser does not support notifications here.",
};
const locked = (state: NotificationState) =>
  state === "denied" || state === "unsupported";

export function NotificationBell() {
  const state = useNotificationState();
  if (state === "unsupported") return null;
  const Icon = state === "on" ? BellRing : state === "off" ? Bell : BellOff;
  return (
    <button
      className="bell"
      aria-label="Build notifications"
      aria-pressed={state === "on"}
      title={state === "on" ? "Turn off build notifications" : notes[state]}
      disabled={locked(state)}
      onClick={() => void toggleNotifications()}
    >
      <Icon size={18} />
    </button>
  );
}

export function NotificationSettings() {
  const state = useNotificationState();
  return (
    <section className="appearance">
      <div>
        <h2 id="notifications-title">Build notifications</h2>
        <p id="notifications-note">{notes[state]}</p>
      </div>
      <button
        className="toggle"
        role="switch"
        aria-checked={state === "on"}
        aria-labelledby="notifications-title"
        aria-describedby="notifications-note"
        disabled={locked(state)}
        onClick={() => void toggleNotifications()}
      >
        <i aria-hidden="true" />
        {state === "on" ? "On" : "Off"}
      </button>
    </section>
  );
}
