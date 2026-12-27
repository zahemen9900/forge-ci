import { EmptyState } from "../../components/EmptyState";
export function RunsPage() {
  return (
    <>
      <h1>Runs</h1>
      <EmptyState
        title="No runs yet"
        description="Build history and logs will appear here after the first run."
      />
    </>
  );
}
