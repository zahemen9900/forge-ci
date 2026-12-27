import {
  createContext,
  useContext,
  useState,
  useLayoutEffect,
  type ReactNode,
} from "react";
type Theme = "light" | "dark";
const key = "forge-ci.theme";
const Context = createContext<{ theme: Theme; toggle: () => void } | null>(
  null,
);
function initial(): Theme {
  try {
    const saved = localStorage.getItem(key);
    if (saved === "dark" || saved === "light") return saved;
  } catch {
    /* Private browsing may disable storage. */
  }
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}
export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setTheme] = useState(initial);
  useLayoutEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);
  function toggle() {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    try {
      localStorage.setItem(key, next);
    } catch {
      /* The current session still works. */
    }
  }
  return (
    <Context.Provider value={{ theme, toggle }}>{children}</Context.Provider>
  );
}
export function useTheme() {
  const state = useContext(Context);
  if (!state) throw new Error("Missing theme provider");
  return state;
}
