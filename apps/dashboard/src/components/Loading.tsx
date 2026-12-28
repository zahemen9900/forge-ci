import type { ReactNode } from "react";
import { LoaderCircle } from "lucide-react";
export function Loading({ children }: { children: ReactNode }) {
  return (
    <p role="status" className="loading">
      <LoaderCircle size={22} aria-hidden="true" />
      {children}
    </p>
  );
}
