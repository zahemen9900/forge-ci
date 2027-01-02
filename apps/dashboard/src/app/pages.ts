import {
  Activity,
  Cpu,
  GitPullRequest,
  LayoutGrid,
  Settings,
  SquareTerminal,
} from "lucide-react";

/** The sidebar and the command palette list the same pages. */
export const pages = [
  ["/", "Overview", LayoutGrid],
  ["/activity", "All activity", Activity],
  ["/runs", "Runs", SquareTerminal],
  ["/pulls", "Pull requests", GitPullRequest],
  ["/workers", "Workers", Cpu],
  ["/settings", "Settings", Settings],
] as const;
