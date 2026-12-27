import { useEffect, useState, useRef } from "react";
import { api } from "../../api/github";
import { stamp } from "../../api/ci";

type Row = { seq: number; step: string; text: string; created: number };
const limit = 2000;
function printable(value: string) {
  return value.replace(/[\p{Cc}\p{Cf}]/gu, (c) =>
    c === "\n" || c === "\t" ? c : "�",
  );
}
function line(row: Row) {
  return (
    row.seq +
    "  " +
    stamp(row.created) +
    "  " +
    printable(row.step) +
    "  " +
    printable(row.text).replace(/\n$/, "")
  );
}
export function Logs({
  job,
  attempt,
  live,
}: {
  job: string;
  attempt: string;
  live: boolean;
}) {
  const root = "jobs/" + encodeURIComponent(job) + "/logs";
  const query = "?attempt_id=" + encodeURIComponent(attempt) + "&after=";
  const [lines, setLines] = useState<string[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [state, setState] = useState("Connecting");
  const [retry, setRetry] = useState(0);
  const cursor = useRef(0);
  const output = useRef<HTMLPreElement>(null);
  const follow = useRef(true);
  const [search, setSearch] = useState("");
  useEffect(() => {
    let closed = false;
    let source: EventSource | undefined;
    function append(batch: Row[]) {
      const fresh = batch.filter((row) => row.seq > cursor.current);
      if (!fresh.length) return;
      cursor.current = fresh[fresh.length - 1].seq;
      const added = fresh.map(line);
      if (cursor.current > limit) setTruncated(true);
      setLines((prev) => [...prev, ...added].slice(-limit));
    }
    async function history() {
      while (!closed) {
        const batch = await api<Row[]>(root + query + cursor.current);
        if (closed) return;
        const before = cursor.current;
        append(batch);
        if (batch.length < 200 || before === cursor.current) {
          setState("Complete");
          return;
        }
      }
    }
    if (live) {
      source = new EventSource(
        "/api/v1/" + root + "/stream" + query + cursor.current,
      );
      source.onopen = () => setState("Live");
      source.onmessage = (e) => {
        try {
          append([JSON.parse(e.data)]);
        } catch {
          source?.close();
          setState("Disconnected");
        }
      };
      source.addEventListener("end", () => {
        source?.close();
        setState("Complete");
      });
      source.onerror = () => {
        source?.close();
        setState("Disconnected");
      };
    } else {
      history().catch(() => {
        if (!closed) setState("Disconnected");
      });
    }
    return () => {
      closed = true;
      source?.close();
    };
  }, [root, query, live, retry]);
  useEffect(() => {
    if (output.current && follow.current && !search)
      output.current.scrollTop = output.current.scrollHeight;
  }, [lines, search]);

  const matches = search
    ? lines.filter((l) => l.toLowerCase().includes(search.toLowerCase()))
    : lines;
  function download() {
    const url = URL.createObjectURL(
      new Blob([lines.join("\n")], { type: "text/plain" }),
    );
    const link = document.createElement("a");
    link.href = url;
    link.download = "attempt-" + attempt + ".txt";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return (
    <>
      <div className="row log-tools">
        <h3>Logs</h3>
        <small role="status">{state}</small>
        {state === "Disconnected" && (
          <button
            onClick={() => {
              setState("Connecting");
              setRetry(retry + 1);
            }}
          >
            Reconnect
          </button>
        )}
        <input
          type="search"
          aria-label="Search logs"
          placeholder="Search logs"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <button onClick={download} disabled={!lines.length}>
          Download loaded logs
        </button>
      </div>
      {truncated && (
        <p>Earlier output omitted. Showing the last {lines.length} entries.</p>
      )}
      <pre
        tabIndex={0}
        ref={output}
        aria-label="Log output"
        onScroll={(e) => {
          const el = e.currentTarget;
          follow.current =
            el.scrollHeight - el.scrollTop - el.clientHeight < 24;
        }}
      >
        {matches.length
          ? matches.join("\n")
          : search
            ? "No matching lines."
            : "No log output yet."}
      </pre>
    </>
  );
}
