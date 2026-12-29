import { useEffect, useRef, useState, type ReactNode } from "react";
import { Check, Circle, Copy, LoaderCircle, X } from "lucide-react";
import type { Worker } from "../../api/ci";
import "../../styles/activity.css";

const NAME = /^[a-z0-9][a-z0-9-]{0,31}$/;
// The same characters that the command accepts, without those a shell would change.
const LOGIN = /^([A-Za-z0-9_][\w.-]*@)?[A-Za-z0-9_][\w.:-]*$/;

function Dialog({
  title,
  close,
  children,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current;
    const previous = document.activeElement;
    el?.showModal();
    return () => {
      el?.close();
      if (previous instanceof HTMLElement) previous.focus();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={close}
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div className="spread dialog-title">
        <h3>{title}</h3>
        <button aria-label="Close" onClick={close}>
          <X size={17} />
        </button>
      </div>
      <div className="worker-dialog">{children}</div>
    </dialog>
  );
}

function Command({ text, disabled }: { text: string; disabled?: boolean }) {
  // Remember what was copied, so a later change asks for a new copy.
  const [copied, setCopied] = useState("");
  const [failed, setFailed] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(text);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }
  const done = copied === text;
  return (
    <>
      <div className="command">
        <code aria-label="Command">{text}</code>
        <button className="primary" onClick={copy} disabled={disabled}>
          {done ? <Check size={15} /> : <Copy size={15} />}
          {done ? "Copied" : "Copy"}
        </button>
      </div>
      {failed && (
        <p role="alert">
          Your browser blocked copying. Select the command instead.
        </p>
      )}
    </>
  );
}

function Step({
  state,
  children,
}: {
  state: "done" | "now" | "later";
  children: ReactNode;
}) {
  const Icon =
    state === "done" ? Check : state === "now" ? LoaderCircle : Circle;
  return (
    <li data-state={state} aria-current={state === "now" ? "step" : undefined}>
      <Icon size={16} />
      <span>{children}</span>
    </li>
  );
}

function suggest(taken: string[]) {
  let n = 2;
  while (taken.includes("vps-" + n)) n++;
  return "vps-" + n;
}

export function AddWorker({
  workers,
  close,
}: {
  workers: Worker[];
  close: () => void;
}) {
  // A name that appears while this is open is the worker being added.
  const [before] = useState(() => workers.map((w) => w.id));
  const [name, setName] = useState(() => suggest(before));
  const [login, setLogin] = useState("");
  const problem = !NAME.test(name)
    ? "Use lowercase letters, digits and dashes for the name."
    : name === "vps" || before.includes(name)
      ? "Another worker already has this name."
      : login && !LOGIN.test(login)
        ? "Use an address such as root@203.0.113.7. For a key file, leave this empty and the command asks for it."
        : "";
  const added = problem ? undefined : workers.find((w) => w.id === name);
  const joined = Boolean(added);
  const online = Boolean(added?.online);
  return (
    <Dialog title="Add a worker" close={close}>
      <p>
        Every worker runs one job at a time for all your repositories. Another
        VPS lets jobs and matrix shards run side by side.
      </p>
      <div className="fields">
        <label>
          Name
          <input
            value={name}
            maxLength={32}
            spellCheck={false}
            autoComplete="off"
            disabled={joined}
            onChange={(e) => setName(e.target.value.trim())}
          />
        </label>
        <label>
          SSH login (optional)
          <input
            value={login}
            placeholder="root@203.0.113.7"
            spellCheck={false}
            autoComplete="off"
            autoCapitalize="none"
            disabled={joined}
            onChange={(e) => setLogin(e.target.value.trim())}
          />
        </label>
      </div>
      {problem ? (
        <p role="alert">{problem}</p>
      ) : (
        <>
          <h4>Run this on the computer where you use forge</h4>
          <Command
            text={
              "forge workers add " +
              (login ? login + " " : "") +
              "--name " +
              name
            }
          />
          <p>
            It shows what CI may use and asks before it changes anything. This
            page never sees how you log in.
          </p>
          <ol className="join-steps" aria-live="polite">
            <Step state={joined ? "done" : "now"}>
              {joined ? "Servers connected" : "Waiting for the command"}
            </Step>
            <Step state={online ? "done" : joined ? "now" : "later"}>
              {online
                ? "Forge CI installed"
                : "Install Forge CI (takes several minutes)"}
            </Step>
            <Step state={online ? "done" : "later"}>
              {online ? name + " is online" : "Ready for jobs"}
            </Step>
          </ol>
        </>
      )}
      <div className="dialog-end">
        <button className={online ? "primary" : undefined} onClick={close}>
          {online ? "Done" : "Close"}
        </button>
      </div>
    </Dialog>
  );
}

export function RemoveWorker({
  worker,
  present,
  close,
}: {
  worker: string;
  present: boolean;
  close: () => void;
}) {
  return (
    <Dialog title={"Remove " + worker} close={close}>
      {present ? (
        <>
          <h4>Run this on the computer where you use forge</h4>
          <Command text={"forge workers remove " + worker} />
          <p>
            It stops new jobs first, then removes Forge CI and its caches from
            that VPS. A job that is running there stops. If the VPS no longer
            exists, it is removed from this list.
          </p>
        </>
      ) : (
        <p role="status">{worker} is removed.</p>
      )}
      <div className="dialog-end">
        <button onClick={close}>{present ? "Close" : "Done"}</button>
      </div>
    </Dialog>
  );
}
