import { useCallback, useEffect, useRef } from "react";
import { Routes, Route, NavLink, Navigate, useLocation } from "react-router-dom";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AuthProvider, useAuth } from "./lib/auth";
import { api } from "./lib/api";
import { useHealthLive } from "./lib/useHealthLive";
import { needsSetup, useSetupState } from "./lib/setup";
import PullToRefresh from "./components/PullToRefresh";
import OpenModeBanner from "./components/OpenModeBanner";
import UpdateBanner from "./components/UpdateBanner";
import Home from "./routes/Home";
import Feed from "./routes/Feed";
import SettingsRoute from "./routes/Settings";
import Login from "./routes/Login";
import Setup from "./routes/Setup";

// Audicle mark: a custom "A" with a five-bar audio waveform for the crossbar.
// Geometry from branding/mark-mono.svg (currentColor so it inherits text-accent).
function Mark({ className = "" }: { className?: string }) {
  return (
    <svg viewBox="0 0 160 160" width="28" height="28" className={className} aria-hidden="true">
      <path
        d="M 30 130 L 80 26 L 130 130"
        stroke="currentColor"
        strokeWidth="10"
        fill="none"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
      {[
        [56, 100],
        [68, 86],
        [80, 74],
        [92, 86],
        [104, 100],
      ].map(([x, y]) => (
        <line
          key={x}
          x1={x}
          y1={y}
          x2={x}
          y2={112}
          stroke="currentColor"
          strokeWidth="6"
          strokeLinecap="round"
        />
      ))}
    </svg>
  );
}

const TABS: [string, string][] = [
  ["/", "Home"],
  ["/feed", "Feed"],
  ["/settings", "Settings"],
];

function Shell() {
  const { status, loading, failed, refresh } = useAuth();
  const location = useLocation();
  const pageWidth = location.pathname === "/settings" ? "max-w-5xl" : "max-w-2xl";
  const mainRef = useRef<HTMLElement>(null);
  const previousPath = useRef(location.pathname);
  const healthQ = useHealthLive();
  const qc = useQueryClient();
  const locked = !!status?.password_set && !status.authenticated;
  const setupQ = useSetupState(!loading && !failed && !locked && !status?.setup_complete);
  // App-wide pull-to-refresh: a no-arg invalidate refetches every active
  // query, so a pull on Home/Feed/Settings refreshes whatever that page shows.
  const refreshAll = useCallback(() => qc.invalidateQueries(), [qc]);
  const logoutM = useMutation({
    mutationFn: () => api("/api/v1/auth/logout", { method: "POST" }),
    onSuccess: () => refresh(),
  });

  useEffect(() => {
    if (previousPath.current !== location.pathname) {
      previousPath.current = location.pathname;
      mainRef.current?.focus({ preventScroll: true });
      window.scrollTo({ top: 0, behavior: "auto" });
    }
  }, [location.pathname]);

  // Hold a neutral splash until auth status resolves so protected UI never
  // flashes before the gate decides.
  if (loading || (!failed && !locked && setupQ.isLoading)) return <div className="min-h-screen bg-ink" />;
  if (failed) {
    return (
      <main className="min-h-screen safe-x py-10 text-danger">
        <h1 className="text-xl font-bold mb-2">Authentication status unavailable</h1>
        <p className="text-fg text-sm mb-4" role="alert">The app could not verify your session.</p>
        <button className="btn-ghost" onClick={() => refresh()}>
          Retry
        </button>
      </main>
    );
  }
  // Full lockdown: with a password set and no session, the password box is the
  // only thing rendered -- no header, nav, or page content.
  if (locked) {
    return (
      <main className="min-h-screen safe-x">
        <Login />
      </main>
    );
  }

  if (setupQ.data && needsSetup(setupQ.data) && location.pathname !== "/setup") {
    return <Navigate to="/setup" replace />;
  }

  return (
    <div className="min-h-screen flex flex-col">
      <PullToRefresh onRefresh={refreshAll} />
      <a
        className="skip-link"
        href="#main-content"
        onClick={(event) => {
          event.preventDefault();
          mainRef.current?.focus({ preventScroll: true });
          window.scrollTo({ top: 0, behavior: "auto" });
        }}
      >
        Skip to main content
      </a>
      <header className="safe-top sticky top-0 z-20 bg-ink/95 backdrop-blur-md border-b border-line">
        <div className={`${pageWidth} mx-auto safe-x`}>
          <div className="flex items-center justify-between py-1.5">
            <NavLink to="/" className="flex items-center gap-2.5 text-accent min-h-11">
              <Mark className="shrink-0" />
              <span className="wordmark text-lg text-fg">audicle</span>
            </NavLink>
            <div className="flex items-center gap-1">
              {status?.password_set && status?.authenticated && (
                <button
                  className="text-xs text-mute hover:text-fg min-h-11 min-w-11 px-2"
                  disabled={logoutM.isPending}
                  onClick={() => logoutM.mutate()}
                >
                  Sign out
                </button>
              )}
              <a
                href="https://github.com/ttlequals0/Audicle"
                target="_blank"
                rel="noreferrer"
                className="text-xs text-mute hover:text-fg min-h-11 min-w-11 inline-flex items-center justify-center px-2"
              >
                {healthQ.data ? `v${healthQ.data.version}` : ""}
              </a>
            </div>
          </div>
          <nav className="flex" aria-label="Primary">
            {TABS.map(([to, label]) => (
              <NavLink
                key={to}
                to={to}
                end={to === "/"}
                className={({ isActive }) => `tab-btn ${isActive ? "active" : ""}`}
              >
                {label}
              </NavLink>
            ))}
          </nav>
        </div>
        <div className="accent-line" />
      </header>

      <UpdateBanner pageWidth={pageWidth} />
      {location.pathname !== "/setup" && <OpenModeBanner pageWidth={pageWidth} />}

      <main
        ref={mainRef}
        id="main-content"
        tabIndex={-1}
        className={`flex-1 ${pageWidth} mx-auto w-full safe-x py-6 relative z-10 safe-bottom`}
      >
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/feed" element={<Feed />} />
          <Route path="/settings" element={<SettingsRoute />} />
          <Route path="/setup" element={<Setup />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <Shell />
    </AuthProvider>
  );
}
