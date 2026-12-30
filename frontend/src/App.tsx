import { Suspense, lazy, useEffect } from "react";
import ClaudeLoginModal from "./components/ClaudeLoginModal";
import SideOverlay from "./components/SideOverlay";
import { ConnectorsHost } from "./components/ConnectorsPanel";
import { ImageViewHost } from "./components/ImageView";
import StatusBar from "./components/StatusBar";
import { useTeamWatch } from "./components/together";
import Toasts from "./components/Toasts";
import TopNav from "./components/TopNav";
import UpdateBanner from "./components/UpdateBanner";
import { cls } from "./components/ui";
import { useTurnEndNotifier } from "./hooks/useTurnEndNotifier";
import { tabFromPath, useStore } from "./store/useStore";
import { Gauge, Loader2 } from "lucide-react";

// Pages are lazy-loaded so the window opens fast: only the visited tab's code is
// parsed (the eager bundle was one 5.4 MB chunk — every tab, paid up front). Vite
// splits each import() into its own cached chunk; switching tabs after the first
// visit is instant.
const PAGES: Record<string, React.LazyExoticComponent<React.FC>> = {
  dashboard: lazy(() => import("./pages/Dashboard")),
  mission: lazy(() => import("./pages/MissionControl")),
  workspace: lazy(() => import("./pages/Workspace")),
  workflows: lazy(() => import("./pages/Workflows")),
  plans: lazy(() => import("./pages/Plans")),
  team: lazy(() => import("./pages/Team")),
  settings: lazy(() => import("./pages/Settings")),
};

function PageLoading() {
  return (
    <div className="h-full min-h-[40vh] flex items-center justify-center text-muted">
      <Loader2 size={18} className="animate-spin" />
    </div>
  );
}

export default function App() {
  const tab = useStore((s) => s.tab);
  const enabledTabs = useStore((s) => s.enabledTabs);
  const loadPlugins = useStore((s) => s.loadPlugins);
  // A disabled tab is never mounted, so Vite never fetches its chunk — that, not the
  // hidden button, is what turning a plugin off actually saves.
  const allowed = !enabledTabs || enabledTabs.includes(tab);
  const Page = (allowed && PAGES[tab]) || PAGES.workspace;
  const showStatusBar = useStore((s) => s.showStatusBar);
  const setShowStatusBar = useStore((s) => s.setShowStatusBar);
  // Mounted here, not in Workspace: a turn usually finishes while you are looking at some
  // other tab, and Workspace is unmounted then.
  useTurnEndNotifier();
  useTeamWatch();
  useEffect(() => {
    loadPlugins();
    const onPop = () => useStore.setState({ tab: tabFromPath() });
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [loadPlugins]);
  const effTab = allowed ? tab : "workspace";      // must match the page actually rendered
  const fullWidth = effTab === "mission"; // canvas tab uses the whole window
  // these manage their own full-window layout
  const fullBleed = effTab === "workspace" || effTab === "workflows" || effTab === "plans" || effTab === "team";
  return (
    <div className="h-screen flex flex-col bg-bg text-text">
      <TopNav showProgress={effTab !== "workspace"} />
      <main className={cls("flex-1 min-h-0", fullBleed ? "overflow-hidden" : "overflow-y-auto")}>
        <Suspense fallback={<PageLoading />}>
          {fullBleed ? (
            <Page />
          ) : (
            <div className={fullWidth ? "px-3 py-4" : "max-w-[1500px] mx-auto p-4"}>
              <Page />
            </div>
          )}
        </Suspense>
      </main>
      {showStatusBar ? (
        <StatusBar />
      ) : (
        <button onClick={() => setShowStatusBar(true)} title="Show status bar (CPU / RAM)"
          className="fixed bottom-1.5 right-1.5 z-40 p-1.5 rounded-lg bg-panel border border-line text-muted hover:text-text shadow-card">
          <Gauge size={15} />
        </button>
      )}
      <UpdateBanner />
      <Toasts />
      <ClaudeLoginModal />
      <SideOverlay />
      <ConnectorsHost />
      <ImageViewHost />
    </div>
  );
}
