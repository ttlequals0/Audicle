import { useState, useEffect, useId, useRef, type ReactNode } from "react";
import { sectionSlug } from "../lib/settingsSections";
import { SectionVisibleContext } from "./SectionVisibleContext";
import { useSettingsSearch } from "./SettingsSearchContext";

interface CollapsibleSectionProps {
  title: string;
  description?: string;
  badge?: ReactNode;
  active?: boolean;
  defaultOpen?: boolean;
  children: ReactNode;
  storageKey?: string;
  /** Read as the initial state while `storageKey` has none yet, so a renamed key keeps the saved layout. */
  legacyStorageKey?: string;
  /**
   * Identity for the Settings search. Defaults to the title, which is what
   * every caller outside the Settings page relies on. A section whose key is
   * absent from the active match set hides itself; a section in the set opens
   * itself, so a match is never buried behind a collapsed header.
   */
  searchKey?: string;
  /** Opens the section when it turns true, as the deep link to it does. */
  openRequested?: boolean;
}

export function usePersistentOpen(
  key: string,
  defaultOpen: boolean,
  legacyKey?: string,
): [boolean, (v: boolean) => void] {
  const [open, setOpen] = useState<boolean>(() => {
    try {
      const stored = localStorage.getItem(key) ?? (legacyKey ? localStorage.getItem(legacyKey) : null);
      return stored === null ? defaultOpen : stored === "true";
    } catch {
      return defaultOpen;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem(key, String(open));
    } catch {
      /* ignore quota/availability errors */
    }
  }, [key, open]);
  return [open, setOpen];
}

export default function CollapsibleSection({
  title,
  description,
  badge,
  active = true,
  defaultOpen = false,
  children,
  storageKey,
  legacyStorageKey,
  searchKey,
  openRequested = false,
}: CollapsibleSectionProps) {
  const key = storageKey ?? `settings-section-${sectionSlug(title)}`;
  const [open, setOpen] = usePersistentOpen(key, defaultOpen, legacyStorageKey);
  const toggleRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!openRequested) return;
    setOpen(true);
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    toggleRef.current?.scrollIntoView({ block: "start", behavior: reduced ? "auto" : "smooth" });
    toggleRef.current?.focus({ preventScroll: true });
  }, [openRequested, setOpen]);
  const matches = useSettingsSearch();
  const resolvedKey = searchKey ?? title;

  const id = useId();
  const searching = matches !== null;
  const isMatch = !searching || matches.has(resolvedKey);
  const expanded = searching && isMatch ? true : open;
  // Mount children on first open and keep them mounted while hidden so widget
  // queries and drafts survive category switches and search.
  const shouldMount = active && isMatch && expanded;
  const [visited, setVisited] = useState(shouldMount);
  if (shouldMount && !visited) setVisited(true);

  return (
    <section className="section" hidden={!isMatch}>
      <h3>
        <button
          ref={toggleRef}
          type="button"
          onClick={() => setOpen(!open)}
          className="w-full flex items-center justify-between px-5 py-4 text-left scroll-mt-28"
          aria-expanded={expanded}
          aria-controls={`${id}-body`}
          aria-labelledby={`${id}-title`}
          aria-describedby={description ? `${id}-description` : undefined}
          // While searching the section is already open and its state is driven
          // by the query, so the toggle would only be able to fight it.
          disabled={searching}
        >
          <span className="min-w-0">
            <span className="flex items-center gap-2">
              <span id={`${id}-title`} className="section-title">{title}</span>
              {badge && <span className="format-badge normal-case">{badge}</span>}
            </span>
            {description && <span id={`${id}-description`} className="section-description">{description}</span>}
          </span>
          <span
            aria-hidden="true"
            className={`text-mute text-lg leading-none transition-transform ${
              expanded ? "rotate-90" : ""
            }`}
          >
            &rsaquo;
          </span>
        </button>
      </h3>
      <div id={`${id}-body`} hidden={!expanded} className="px-5 pb-5 space-y-3">
        {(visited || shouldMount) && (
          <SectionVisibleContext.Provider value={shouldMount}>{children}</SectionVisibleContext.Provider>
        )}
      </div>
    </section>
  );
}
