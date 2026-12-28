import { useState, type ReactNode } from "react";
import { Search } from "lucide-react";
import type { Project } from "../api/github";

/** Every connected repository. Those where CI has run come first. */
export function RepoList({
  repos,
  row,
}: {
  repos: Project[];
  row: (repo: Project) => ReactNode;
}) {
  const [search, setSearch] = useState("");
  const word = search.trim().toLowerCase();
  const shown = repos.filter((r) => r.name.toLowerCase().includes(word));
  return (
    <div className="repo-list">
      <label>
        <Search size={16} />
        <input
          type="search"
          aria-label="Search repositories"
          placeholder={"Search " + repos.length + " repositories"}
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
      </label>
      {shown.length ? (
        <ul>
          {shown.map((repo) => (
            <li key={repo.id}>{row(repo)}</li>
          ))}
        </ul>
      ) : (
        <p>No matching repositories.</p>
      )}
    </div>
  );
}
