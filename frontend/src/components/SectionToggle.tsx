import { ReactNode } from "react";
import ExpandChevron from "./ExpandChevron";

export default function SectionToggle({
  expanded,
  onToggle,
  children,
}: {
  expanded: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      className="text-xs text-mute flex items-center gap-1.5 hover:text-fg"
      onClick={onToggle}
      aria-expanded={expanded}
    >
      <ExpandChevron expanded={expanded} className="" />
      {children}
    </button>
  );
}
