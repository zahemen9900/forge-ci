import { Route, Routes } from "react-router-dom";
import { AppShell } from "./AppShell";
import { ThemeProvider } from "./theme";
import { OverviewPage } from "../features/overview/OverviewPage";
import { ActivityPage } from "../features/activity/ActivityPage";
import { PullRequestsPage } from "../features/pulls/PullRequestsPage";
import { RunsPage } from "../features/runs/RunsPage";
import { WorkersPage } from "../features/workers/WorkersPage";
import { NewProjectPage } from "../features/setup/NewProjectPage";
import { SettingsPage } from "../features/settings/SettingsPage";
export function App() {
  return (
    <ThemeProvider>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<OverviewPage />} />
          <Route path="activity" element={<ActivityPage />} />
          <Route path="pulls" element={<PullRequestsPage />} />
          <Route path="pulls/:number" element={<PullRequestsPage />} />
          <Route path="runs" element={<RunsPage />} />
          <Route path="workers" element={<WorkersPage />} />
          <Route path="new" element={<NewProjectPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<h1>Page not found</h1>} />
        </Route>
      </Routes>
    </ThemeProvider>
  );
}
