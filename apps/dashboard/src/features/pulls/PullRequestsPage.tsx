import { EmptyState } from "../../components/EmptyState";
export function PullRequestsPage() {
  return (
    <>
      <h1>Pull requests</h1>
      <EmptyState
        title="No pull requests yet"
        description="Pull requests will appear here when a repository is connected."
      />
    </>
  );
}
