export default function ExpandChevron({
  expanded,
  className = "text-mute text-lg leading-none",
}: {
  expanded: boolean;
  className?: string;
}) {
  return (
    <span aria-hidden="true" className={`${className} transition-transform ${expanded ? "rotate-90" : ""}`}>
      &rsaquo;
    </span>
  );
}
