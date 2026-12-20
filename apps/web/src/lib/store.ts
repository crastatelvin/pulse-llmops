/** Small global store: session, project, display preferences. */
import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { Project } from "./api";

type Density = "compact" | "comfortable";
type Theme = "dark" | "light";

interface Session {
  email: string;
  projectId: string;
  projectName: string;
  projects: Project[];
}

interface State {
  session: Session | null;
  density: Density;
  theme: Theme;
  commandOpen: boolean;
  setSession: (session: Session | null) => void;
  setProjects: (projects: Project[]) => void;
  setDensity: (density: Density) => void;
  setTheme: (theme: Theme) => void;
  setCommandOpen: (open: boolean) => void;
}

export const useStore = create<State>()(
  persist(
    (set) => ({
      session: null,
      density: "compact",
      theme: "dark",
      commandOpen: false,
      setSession: (session) => set({ session }),
      setProjects: (projects) =>
        set((state) =>
          state.session ? { session: { ...state.session, projects } } : { session: state.session },
        ),
      setDensity: (density) => set({ density }),
      setTheme: (theme) => set({ theme }),
      setCommandOpen: (commandOpen) => set({ commandOpen }),
    }),
    {
      name: "pulse.prefs",
      partialize: (state) => ({ density: state.density, theme: state.theme, session: state.session }),
    },
  ),
);

export function applyPrefs(state: Pick<State, "density" | "theme">) {
  document.documentElement.dataset.density = state.density;
  document.documentElement.dataset.theme = state.theme;
}
