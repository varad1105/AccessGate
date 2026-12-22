import { createContext, useContext, useEffect, useState } from "react";
import {
  BrowserRouter,
  Link,
  Navigate,
  NavLink,
  Outlet,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Activity, ClipboardList, Database, Inbox, LogOut, Network, ScrollText, ShieldCheck } from "lucide-react";

import { AuthProvider, useAuth, type Role } from "./auth/AuthProvider";
import { LoadingSkeleton, notifyToast, SessionExpiredDialog, ToastRegion } from "./components/feedback";
import { useEventStream } from "./hooks/useEventStream";
import { AuditPage } from "./auditPage";
import { OwnerRequestDetailPage } from "./ownerPages";
import {
  DatasetDetailPage,
  DatasetsPage,
  LineagePage,
  LoginPage,
  NotAllowedPage,
  NotFoundPage,
  RequestDetailPage,
  RequestsPage,
} from "./pages";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 15_000 },
  },
});

const roleHome: Record<Role, string> = {
  consumer: "/datasets",
  owner: "/inbox",
  auditor: "/audit",
};

const LiveStatusContext = createContext<ReturnType<typeof useEventStream> | null>(null);

function safeReturnPath(value: unknown): string | null {
  return typeof value === "string" && value.startsWith("/") && !value.startsWith("//")
    ? value
    : null;
}

function ProtectedRoute({ roles }: { roles: Role[] }) {
  const { user, loading } = useAuth();
  const location = useLocation();

  if (loading) return <div className="page-wrap"><LoadingSkeleton rows={3} /></div>;
  if (!user) {
    const returnTo = `${location.pathname}${location.search}${location.hash}`;
    return <Navigate to="/login" replace state={{ returnTo }} />;
  }
  if (!roles.includes(user.role)) return <NotAllowedPage />;
  return <Outlet />;
}

function ConsoleLayout() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const stream = useContext(LiveStatusContext);
  const nav: Array<[string, string, typeof Database]> = user?.role === "owner"
    ? [["/datasets", "Datasets", Database], ["/inbox", "Inbox", Inbox], ["/lineage", "Lineage", Network], ["/audit", "Audit", ScrollText]]
    : user?.role === "auditor"
      ? [["/datasets", "Datasets", Database], ["/lineage", "Lineage", Network], ["/audit", "Audit", ScrollText]]
      : [["/datasets", "Datasets", Database], ["/my-requests", "My requests", ClipboardList], ["/lineage", "Lineage", Network]];

  async function signOut() {
    await logout();
    navigate("/login", { replace: true, state: null });
    notifyToast("You have signed out.");
  }

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">Skip to content</a>
      <header className="topbar">
        <Link className="brand" to={user ? roleHome[user.role] : "/login"}>
          <span className="brand-mark"><ShieldCheck size={19} aria-hidden="true" /></span>
          <span>AccessGate</span>
        </Link>
        <div className="topbar-tools">
          <span className={`stream-status ${stream?.status ?? "reconnecting"}`} title={stream?.lastEventId ? `Last event ${stream.lastEventId}` : "Live updates"}>
            <Activity size={15} aria-hidden="true" />
            <span>{stream?.status === "connected" ? "Live" : "Reconnecting"}</span>
          </span>
          {user && (
            <span className="user-chip">
              <span className="user-avatar" aria-hidden="true">{user.display_name.slice(0, 1).toUpperCase()}</span>
              <span className="user-meta">
                <span className="user-label">{user.display_name}</span>
                <span className="user-role">{user.role}</span>
              </span>
            </span>
          )}
          <button className="icon-button" type="button" onClick={signOut} aria-label="Sign out" title="Sign out">
            <LogOut size={18} aria-hidden="true" />
          </button>
        </div>
      </header>

      <nav className="primary-nav" aria-label="Main navigation">
        {nav.map(([to, label, Icon]) => (
          <NavLink key={to} to={to} end={to === "/datasets" || to === "/inbox" || to === "/audit"}>
            <Icon size={16} aria-hidden="true" />
            <span>{label}</span>
          </NavLink>
        ))}
      </nav>

      <main id="main-content" className="page-wrap" tabIndex={-1}><Outlet /></main>
    </div>
  );
}

function SessionExpiryHandler() {
  const { login, logout } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const [returnTo, setReturnTo] = useState<string | null>(null);

  useEffect(() => {
    const handleExpired = (event: Event) => {
      const detail = (event as CustomEvent<{ returnTo?: string }>).detail;
      setReturnTo(safeReturnPath(detail?.returnTo) ?? `${location.pathname}${location.search}${location.hash}`);
    };
    window.addEventListener("accessgate:session-expired", handleExpired);
    return () => window.removeEventListener("accessgate:session-expired", handleExpired);
  }, [location.hash, location.pathname, location.search]);

  async function reauthenticate(username: string, password: string) {
    const user = await login(username, password);
    setReturnTo(null);
    navigate(returnTo ?? roleHome[user.role], { replace: true });
  }

  return (
    <SessionExpiredDialog
      open={returnTo !== null}
      onSubmit={reauthenticate}
      onSignOut={async () => {
        await logout();
        setReturnTo(null);
        navigate("/login", { replace: true });
      }}
    />
  );
}

function RouterApp() {
  const { user } = useAuth();
  const stream = useEventStream(user?.id ?? null);
  const landingPath = user ? roleHome[user.role] : "/login";

  return (
    <LiveStatusContext.Provider value={stream}>
      <Routes>
        <Route path="/login" element={<LoginPage roleHome={roleHome} />} />
        <Route element={<ProtectedRoute roles={["consumer", "owner", "auditor"]} />}>
          <Route element={<ConsoleLayout />}>
            <Route index element={<Navigate to={landingPath} replace />} />
            <Route path="datasets" element={<DatasetsPage />} />
            <Route path="datasets/:id" element={<DatasetDetailPage />} />
            <Route path="lineage" element={<LineagePage />} />
          </Route>
        </Route>
        <Route element={<ProtectedRoute roles={["owner", "auditor"]} />}>
          <Route element={<ConsoleLayout />}>
            <Route path="audit" element={<AuditPage />} />
          </Route>
        </Route>
        <Route element={<ProtectedRoute roles={["consumer"]} />}>
          <Route element={<ConsoleLayout />}>
            <Route path="my-requests" element={<RequestsPage mode="mine" />} />
            <Route path="my-requests/:id" element={<RequestDetailPage />} />
          </Route>
        </Route>
        <Route element={<ProtectedRoute roles={["owner"]} />}>
          <Route element={<ConsoleLayout />}>
            <Route path="inbox" element={<RequestsPage mode="inbox" />} />
            <Route path="inbox/:id" element={<OwnerRequestDetailPage />} />
          </Route>
        </Route>
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
      <SessionExpiryHandler />
      <ToastRegion />
    </LiveStatusContext.Provider>
  );
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthProvider>
          <RouterApp />
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  );
}
