import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { App } from "./app/App";
import "./styles/global.css";
import "./styles/activity.css";
import "./styles/runs.css";
import "./styles/pulls.css";
createRoot(document.getElementById("root")!).render(
  <QueryClientProvider
    client={
      new QueryClient({
        defaultOptions: { queries: { refetchOnWindowFocus: false } },
      })
    }
  >
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </QueryClientProvider>,
);
