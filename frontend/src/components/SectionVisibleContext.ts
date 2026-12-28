import { createContext, useContext } from "react";

// True while a CollapsibleSection's body is on screen: expanded, matched and in the active category.
// Children stay mounted after a first open, so a child that holds a secret reads this to know when to drop it.
export const SectionVisibleContext = createContext(true);

export function useSectionVisible(): boolean {
  return useContext(SectionVisibleContext);
}
