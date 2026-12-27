import { EmptyState } from "../../components/EmptyState";
export function WorkersPage() {
  return (
    <>
      <h1>Workers</h1>
      <EmptyState
        title="No workers registered"
        description="Registered workers will report their availability and capacity here."
      />
    </>
  );
}
