import { memo } from "react";
export const Terrain = memo(function Terrain() {
  const lines = [];
  for (let j = 0; j < 48; j++) {
    let d = "";
    for (let i = 0; i <= 165; i++) {
      const x = i * 4;
      let y = 128 + j * 2.3;
      for (const [cx, h, w] of [
        [170, 48, 66],
        [348, 86, 72],
        [485, 62, 54],
        [639, 96, 82],
      ])
        y -= h * Math.exp(-(((x - cx - j * 1.4) / w) ** 2)) * (1 - j * 0.009);
      y +=
        Math.sin(x * 0.055 + j * 0.11) * 5 +
        Math.cos(x * 0.013 - j * 0.12) * 10 +
        Math.sin(x * 0.13 + j * 0.3) * 1.3;
      d += (i ? "L" : "M") + x + " " + y.toFixed(1);
    }
    lines.push(
      <path
        key={j}
        d={d}
        stroke={"rgba(255," + (178 - j * 2) + ",64," + (0.96 - j * 0.012) + ")"}
        fill="none"
        strokeWidth=".9"
      />,
    );
  }
  return (
    <svg
      aria-hidden="true"
      className="terrain"
      viewBox="0 0 660 190"
      preserveAspectRatio="none"
    >
      {lines}
    </svg>
  );
});
