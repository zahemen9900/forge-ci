import type { IconState } from "./watch";

const colors = { running: "#f0a21a", failed: "#e0403f" };

/** The Forge mark with a dot, or null for the plain icon. */
export function iconUrl(state: IconState) {
  if (state === "idle") return null;
  // The same shape as public/forge.svg, with room cut out around the dot.
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><mask id="m"><path fill="#fff" d="M0 0h32v32H0z"/><circle cx="24" cy="24" r="10"/></mask><path mask="url(#m)" fill="#ef581d" d="M2 4h29l-5 7H7zm6 10h17l-5 7H13zm0 4 8 10H8z"/><circle cx="24" cy="24" r="7.5" fill="${colors[state]}"/></svg>`;
  return "data:image/svg+xml," + encodeURIComponent(svg);
}
