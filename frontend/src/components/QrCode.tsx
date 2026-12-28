import { useMemo } from "react";
import qrcode from "qrcode-generator";

function qrPath(value: string) {
  const qr = qrcode(0, "M");
  qr.addData(value);
  qr.make();
  const n = qr.getModuleCount();
  const quiet = 4;
  let d = "";
  for (let y = 0; y < n; y++) {
    for (let x = 0; x < n; x++) {
      if (qr.isDark(y, x)) d += `M${x + quiet} ${y + quiet}h1v1h-1z`;
    }
  }
  return { d, size: n + quiet * 2 };
}

// Inline SVG so no CSP image rule or network call is involved. The quiet zone is
// part of the viewBox; dark modules on white, as scanners need.
export default function QrCode({
  value,
  label,
  className = "w-44 h-44",
}: {
  value: string;
  label: string;
  className?: string;
}) {
  const { d, size } = useMemo(() => qrPath(value), [value]);
  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`0 0 ${size} ${size}`}
      className={`rounded-md bg-white text-black ${className}`}
      shapeRendering="crispEdges"
    >
      <path d={d} fill="currentColor" />
    </svg>
  );
}
