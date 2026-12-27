import { EmptyState } from "../../components/EmptyState";
export function SettingsPage() {
  return (
    <>
      <h1>Settings</h1>
      <EmptyState
        title="Setup pending"
        description="Project access and repository settings are planned for a later release."
      />
    </>
  );
}
