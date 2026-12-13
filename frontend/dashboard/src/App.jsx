import { HashRouter, NavLink, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./auth.jsx";
import { Alert, Loading } from "./ui.jsx";
import Account from "./pages/Account.jsx";
import Analytics from "./pages/Analytics.jsx";
import ApplicationForm from "./pages/ApplicationForm.jsx";
import Applications from "./pages/Applications.jsx";
import Conversations from "./pages/Conversations.jsx";
import Login from "./pages/Login.jsx";
import Settings from "./pages/Settings.jsx";
import Sources from "./pages/Sources.jsx";
import Unanswered from "./pages/Unanswered.jsx";
import Users from "./pages/Users.jsx";
import Websites from "./pages/Websites.jsx";

function RequireRole({ min, children }) {
  const { can } = useAuth();
  if (!can(min)) return <Alert tone="warn">This page needs the {min} role or higher.</Alert>;
  return children;
}

function Shell() {
  const { user, logout, can } = useAuth();
  const nav = [
    ["/sources", "Sources", "staff"],
    ["/websites", "Websites", "admin"],
    ["/conversations", "Conversations", "staff"],
    ["/applications", "Applications", "staff"],
    ["/application-form", "Application form", "staff"],
    ["/unanswered", "Unanswered", "staff"],
    ["/analytics", "Analytics", "staff"],
    ["/settings", "Settings", "staff"],
    ["/users", "Staff", "admin"],
    ["/account", "My account", "staff"],
  ].filter(([, , min]) => can(min));

  return (
    <div className="shell">
      <aside>
        <div className="brand">
          <span className="logo" aria-hidden="true">A</span>
          <div>
            <strong>Admission Bot</strong>
            <span className="muted">Staff dashboard</span>
          </div>
        </div>
        <nav>
          {nav.map(([to, label]) => (
            <NavLink key={to} to={to}>{label}</NavLink>
          ))}
        </nav>
        <div className="who">
          <span>{user.email}</span>
          <span className="muted">{user.role}</span>
          <button className="btn btn-small" onClick={logout}>Sign out</button>
        </div>
      </aside>
      <main>
        <Routes>
          <Route path="/sources" element={<Sources />} />
          <Route path="/websites" element={<RequireRole min="admin"><Websites /></RequireRole>} />
          <Route path="/conversations" element={<Conversations />} />
          <Route path="/applications" element={<Applications />} />
          <Route path="/application-form" element={<ApplicationForm />} />
          <Route path="/unanswered" element={<Unanswered />} />
          <Route path="/analytics" element={<Analytics />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="/users" element={<RequireRole min="admin"><Users /></RequireRole>} />
          <Route path="/account" element={<Account />} />
          <Route path="*" element={<Navigate to="/sources" replace />} />
        </Routes>
      </main>
    </div>
  );
}

function Gate() {
  const { status } = useAuth();
  if (status === "loading") return <Loading what="Signing in" />;
  return status === "in" ? <Shell /> : <Login />;
}

export default function App() {
  return (
    <AuthProvider>
      <HashRouter>
        <Gate />
      </HashRouter>
    </AuthProvider>
  );
}
