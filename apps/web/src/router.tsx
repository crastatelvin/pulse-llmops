import { createRootRoute, createRoute, createRouter, redirect } from "@tanstack/react-router";
import { Shell } from "./components/Shell";
import { OverviewPage } from "./features/Overview";
import { ExplorerPage } from "./features/Explorer";
import { TraceDetailPage } from "./features/TraceDetail";
import { LivePage } from "./features/Live";
import { PlaygroundPage } from "./features/Playground";
import { EvaluationsPage } from "./features/Evaluations";
import { AlertsPage } from "./features/Alerts";
import { SettingsPage } from "./features/Settings";
import { ProvidersPage } from "./features/Providers";
import { PromptsPage } from "./features/Prompts";
import { DatasetsPage } from "./features/Datasets";
import { LoginPage } from "./features/Login";
import { isAuthenticated } from "./lib/session";

const rootRoute = createRootRoute();

function requireSession() {
  if (!isAuthenticated()) throw redirect({ to: "/login" });
}

const loginRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/login",
  component: LoginPage,
});

const shellRoute = createRoute({
  getParentRoute: () => rootRoute,
  id: "shell",
  component: () => (
    <Shell>
      <Outlet />
    </Shell>
  ),
  beforeLoad: requireSession,
});

import { Outlet } from "@tanstack/react-router";

const overviewRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/",
  component: OverviewPage,
  validateSearch: (search: Record<string, unknown>) => search as { range?: string },
});

const tracesRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/traces",
  component: ExplorerPage,
  validateSearch: (search: Record<string, unknown>) =>
    search as { range?: string; model?: string; status?: string; q?: string; kind?: string; trace?: string },
});

const traceRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/traces/$traceId",
  component: TraceDetailPage,
});

const liveRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/live",
  component: LivePage,
});

const playgroundRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/playground",
  component: PlaygroundPage,
});

const evaluationsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/evaluations",
  component: EvaluationsPage,
});

const alertsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/alerts",
  component: AlertsPage,
});

const promptsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/prompts",
  component: PromptsPage,
});

const datasetsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/datasets",
  component: DatasetsPage,
});

const providersRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/providers",
  component: ProvidersPage,
});

const settingsRoute = createRoute({
  getParentRoute: () => shellRoute,
  path: "/settings",
  component: SettingsPage,
});

const routeTree = rootRoute.addChildren([
  loginRoute,
  shellRoute.addChildren([
    overviewRoute,
    tracesRoute,
    traceRoute,
    liveRoute,
    playgroundRoute,
    evaluationsRoute,
    alertsRoute,
    promptsRoute,
    datasetsRoute,
    providersRoute,
    settingsRoute,
  ]),
]);

export const router = createRouter({
  routeTree,
  defaultPreload: "intent",
  scrollRestoration: true,
});

declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }
}
