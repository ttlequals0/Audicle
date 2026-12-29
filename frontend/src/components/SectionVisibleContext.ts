import { createContext } from "react";

// True while the section body is on screen; children holding a secret read it to drop it.
export const SectionVisibleContext = createContext(true);
