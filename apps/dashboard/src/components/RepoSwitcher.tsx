import { Box } from "lucide-react";
import { Select } from "./Select";

type Repo = { id: number; name: string };

export function RepoSwitcher({
  repos,
  selected,
  onSelect,
}: {
  repos: Repo[];
  selected?: Repo;
  onSelect: (id: number) => void;
}) {
  return (
    <Select
      label="Repository"
      listLabel="Repositories"
      icon={<Box size={17} />}
      options={repos.map((r) => ({ value: r.id, label: r.name }))}
      value={selected?.id}
      onSelect={onSelect}
      placeholder={selected?.name ?? "Choose repository"}
      empty="No repository has run CI yet"
    />
  );
}
