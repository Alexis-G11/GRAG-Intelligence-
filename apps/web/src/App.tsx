import type { FormEvent } from "react";
import { useEffect, useMemo, useState } from "react";
import { Activity, BookOpen, Boxes, Check, ChevronDown, Plus, FileSearch, Files, GitBranch, LayoutDashboard, Search, Settings, ShieldCheck, Sparkles, Users, UploadCloud, Send, RefreshCw, LogOut } from "lucide-react";
import logoUrl from "./assets/georag-logo.png";

const API = import.meta.env.VITE_API_URL ?? "";
const SUPABASE_URL = import.meta.env.VITE_SUPABASE_URL ?? "";
const SUPABASE_ANON_KEY = import.meta.env.VITE_SUPABASE_ANON_KEY ?? "";
const NETWORK_MESSAGE = "We can't reach the GEORAG server right now. Check your connection and try again in a moment.";

// FastAPI returns `detail` as a string, or as a list of validation errors (HTTP 422).
// Never pass an object to Error(), which would show "[object Object]".
function apiErrorMessage(body: any, fallback: string): string {
  const detail = body?.detail;
  if (typeof detail === "string" && detail.trim()) return detail;
  // Validation errors (HTTP 422) are technical, e.g. "String should have at least 20
  // characters"; show the caller's plain-language message instead.
  return fallback;
}

// Supabase Auth errors use msg, error_description or message, plus an error_code.
function supabaseErrorMessage(data: any, fallback: string): string {
  const code = String(data?.error_code ?? data?.code ?? "");
  const text = String(data?.msg ?? data?.error_description ?? data?.message ?? "");
  if (code === "over_email_send_rate_limit" || /rate limit/i.test(text)) return "Too many emails have been requested. Please wait a few minutes and try again.";
  if (code === "email_not_confirmed" || /not confirmed/i.test(text)) return "Please confirm your email address first. Check your inbox for the confirmation link.";
  if (code === "invalid_credentials" || /invalid login credentials/i.test(text)) return "Email or password is incorrect.";
  if (code === "user_already_exists" || /already registered/i.test(text)) return "An account with this email already exists. Sign in or reset your password.";
  if (code === "otp_expired") return "This link is invalid or has expired. Please request a new one.";
  if (code === "same_password") return "Choose a password you have not used before.";
  return text && text.length < 200 ? text : fallback;
}

function friendlyError(e: unknown, fallback: string): string {
  if (e instanceof TypeError) return NETWORK_MESSAGE;
  return e instanceof Error && e.message ? e.message : fallback;
}
type Role = "administrator" | "manager" | "analyst" | "viewer";
type User = { id: string; email: string; full_name: string; role: Role; platform_role?: string; is_active: boolean; email_verified: boolean };
type Doc = { id: string; filename: string; content_type: string; size_bytes: number; status: string; collection_id: string | null; created_at: string; processing_error?: string | null };
type Page = "Overview" | "Documents" | "Search" | "AI Assistant" | "Knowledge Graph" | "Activity" | "Users & Access" | "Settings" | "Platform Admin";
type Session = { access_token: string; expires_in: number; user: User };
type Organisation = { id: string; name: string; slug: string; status: string; role: Role };
const pages: { name: Page; icon: typeof LayoutDashboard; group: string }[] = [
  { name: "Overview", icon: LayoutDashboard, group: "WORKSPACE" }, { name: "Documents", icon: Files, group: "WORKSPACE" },
  { name: "Search", icon: FileSearch, group: "WORKSPACE" }, { name: "AI Assistant", icon: Sparkles, group: "INSIGHTS" },
  { name: "Knowledge Graph", icon: GitBranch, group: "INSIGHTS" }, { name: "Activity", icon: Activity, group: "ADMINISTRATION" },
  { name: "Users & Access", icon: Users, group: "ADMINISTRATION" }, { name: "Settings", icon: Settings, group: "ADMINISTRATION" },
  { name: "Platform Admin", icon: ShieldCheck, group: "PLATFORM" },
];

async function establishSession(accessToken: string, refreshToken: string): Promise<User> {
  const response = await fetch(API + "/api/v1/auth/session", {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + accessToken, "X-GRAG-Session": "1" },
    body: JSON.stringify({ refresh_token: refreshToken }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(apiErrorMessage(data, "Could not establish a secure session."));
  return data.user as User;
}

async function request(path: string, token: string, init: RequestInit = {}) {
  const send = (accessToken: string) => fetch(API + "/api/v1" + path, {
    ...init,
    credentials: "include",
    headers: { ...(init.body instanceof FormData ? {} : { "Content-Type": "application/json" }), Authorization: "Bearer " + accessToken, ...(sessionStorage.getItem("grag-organisation-id") ? { "X-Organisation-ID": sessionStorage.getItem("grag-organisation-id")! } : {}), ...init.headers },
  });
  let response: Response;
  try { response = await send(token); } catch { throw new Error(NETWORK_MESSAGE); }
  if (response.status === 401) {
    try {
      const refreshed = await fetch(API + "/api/v1/auth/session/refresh", {
        method: "POST",
        credentials: "include",
        headers: { "X-GRAG-Session": "1" },
      });
      const next = await refreshed.json().catch(() => ({}));
      if (refreshed.ok && next.access_token) {
        const saved = sessionStorage.getItem("grag-session");
        const current = saved ? JSON.parse(saved) as Session : null;
        if (current) {
          const updated = { ...current, access_token: next.access_token, expires_in: next.expires_in ?? 3600 };
          sessionStorage.setItem("grag-session", JSON.stringify(updated));
          window.dispatchEvent(new Event("grag-session-refresh"));
        }
        response = await send(next.access_token);
      }
    } catch { /* keep the original API response if refresh fails */ }
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(apiErrorMessage(body, response.status === 422 ? "Some of the information was not accepted. Please check it and try again." : "Something went wrong (" + response.status + "). Please try again."));
  }
  return response.status === 204 ? null : response.json();
}

export default function App() {
  const [session, setSession] = useState<Session | null>(() => {
    const raw = sessionStorage.getItem("grag-session");
    if (!raw) return null;
    try {
      const parsed = JSON.parse(raw) as Session;
      const safe = { access_token: parsed.access_token, expires_in: parsed.expires_in, user: parsed.user };
      sessionStorage.setItem("grag-session", JSON.stringify(safe));
      return safe;
    } catch {
      sessionStorage.removeItem("grag-session");
      return null;
    }
  });
  const [page, setPage] = useState<Page>("Overview");
  const [api, setApi] = useState("checking");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [authNotice, setAuthNotice] = useState("");
  const [recoveryToken, setRecoveryToken] = useState("");
  const [recoveryType, setRecoveryType] = useState<"recovery" | "invite">("recovery");
  const [organisations, setOrganisations] = useState<Organisation[]>([]);
  const [organisationId, setOrganisationId] = useState(() => sessionStorage.getItem("grag-organisation-id") ?? "");
  const [workspaceRole, setWorkspaceRole] = useState("");
  const [workspaceMenu, setWorkspaceMenu] = useState(false);
  const [creatingWorkspace, setCreatingWorkspace] = useState(false);
  const [newWorkspaceName, setNewWorkspaceName] = useState("");

  useEffect(() => {
    fetch(API + "/api/v1/health").then((r) => { if (!r.ok) throw new Error(); setApi("online"); }).catch(() => setApi("offline"));
  }, []);

  useEffect(() => {
    const fragment = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    const accessToken = fragment.get("access_token");
    const refreshToken = fragment.get("refresh_token") ?? "";
    const authType = fragment.get("type");
    const query = new URLSearchParams(window.location.search);
    const linkError = fragment.get("error_description") ?? query.get("error_description");
    if (linkError) {
      window.history.replaceState({}, "", window.location.pathname);
      const code = fragment.get("error_code") ?? query.get("error_code") ?? "";
      setError(code === "otp_expired" ? "This email link is invalid or has expired. Please request a new one." : linkError);
      return;
    }
    if (!accessToken) return;
    window.history.replaceState({}, "", window.location.pathname);
    if (authType === "recovery" || authType === "invite") {
      setRecoveryType(authType);
      setRecoveryToken(accessToken);
      return;
    }
    establishSession(accessToken, refreshToken)
      .then((user) => {
        saveSession({ access_token: accessToken, expires_in: 3600, user });
        setAuthNotice("Email verified. Your account is ready.");
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Email confirmation failed."));
  }, []);

  useEffect(() => {
    const refreshSession = () => {
      const raw = sessionStorage.getItem("grag-session");
      setSession(raw ? JSON.parse(raw) as Session : null);
    };
    window.addEventListener("grag-session-refresh", refreshSession);
    return () => window.removeEventListener("grag-session-refresh", refreshSession);
  }, []);

  useEffect(() => {
    if (!session) return;
    let active = true;
    request("/auth/me", session.access_token).then((user: User) => {
      if (active) setSession((current) => current ? { ...current, user } : null);
    }).catch(() => {
      if (active) {
        sessionStorage.removeItem("grag-session");
        setSession(null);
      }
    });
    request("/organisations", session.access_token).then(async (items: Organisation[]) => {
      if (!active) return;
      setOrganisations(items);
      let selected = items.find((item) => item.id === sessionStorage.getItem("grag-organisation-id"));
      if (!selected && items.length) selected = items[0];
      if (!selected) {
        // Every account gets its own workspace on first sign-in, so this only happens if the server is still catching up.
        setError("Your workspace is still being set up. Please refresh the page in a moment.");
        return;
      }
      if (active) {
        sessionStorage.setItem("grag-organisation-id", selected.id);
        setOrganisationId(selected.id);
        setWorkspaceRole(selected.role ?? "");
        setError("");
      }
    }).catch((e) => { if (active) setError((e as Error).message); });
    return () => { active = false; };
  }, [session?.access_token]);

  function saveSession(next: Session) {
    const safe = { access_token: next.access_token, expires_in: next.expires_in, user: next.user };
    sessionStorage.setItem("grag-session", JSON.stringify(safe));
    setSession(safe);
  }
  async function signOut() {
    if (session) {
      try {
        await fetch(API + "/api/v1/auth/session/logout", {
          method: "POST",
          credentials: "include",
          headers: { Authorization: "Bearer " + session.access_token, "X-GRAG-Session": "1" },
        });
      } catch { /* local sign-out still proceeds */ }
    }
    sessionStorage.removeItem("grag-session");
    sessionStorage.removeItem("grag-organisation-id");
    setOrganisations([]);
    setOrganisationId("");
    setWorkspaceRole("");
    setSession(null);
    setPage("Overview");
    setError("");
    setNotice("");
  }
  async function login(email: string, password: string) {
    setError("");
    setAuthNotice("");
    try {
      if (!SUPABASE_URL || !SUPABASE_ANON_KEY) throw new Error("Supabase Auth is not configured in the frontend environment.");
      const response = await fetch(SUPABASE_URL + "/auth/v1/token?grant_type=password", {
        method: "POST",
        headers: { "Content-Type": "application/json", apikey: SUPABASE_ANON_KEY },
        body: JSON.stringify({ email, password }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(supabaseErrorMessage(data, "Email or password is incorrect."));
      const profileResponse = await fetch(API + "/api/v1/auth/me", { headers: { Authorization: "Bearer " + data.access_token } });
      const profile = await profileResponse.json().catch(() => ({}));
      if (!profileResponse.ok) throw new Error(apiErrorMessage(profile, "Could not load your account."));
      const secureProfile = await establishSession(data.access_token, data.refresh_token);
      saveSession({ access_token: data.access_token, expires_in: data.expires_in, user: secureProfile });
    } catch (e) { setError(friendlyError(e, "Sign-in failed. Please try again.")); }
  }

  async function requestPasswordReset(email: string) {
    if (!SUPABASE_URL || !SUPABASE_ANON_KEY) throw new Error("Supabase Auth is not configured.");
    const response = await fetch(SUPABASE_URL + "/auth/v1/recover?redirect_to=" + encodeURIComponent(window.location.origin), {
      method: "POST",
      headers: { "Content-Type": "application/json", apikey: SUPABASE_ANON_KEY },
      body: JSON.stringify({ email }),
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(supabaseErrorMessage(data, "Could not request a password reset."));
    }
  }

  async function completePasswordReset(password: string) {
    if (!recoveryToken) throw new Error("The password-reset session is missing or expired. Request a new reset email.");
    const response = await fetch(SUPABASE_URL + "/auth/v1/user", {
      method: "PUT",
      headers: { "Content-Type": "application/json", apikey: SUPABASE_ANON_KEY, Authorization: "Bearer " + recoveryToken },
      body: JSON.stringify({ password }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(supabaseErrorMessage(data, "Could not update your password."));
    try {
      await fetch(API + "/api/v1/auth/session/logout", {
        method: "POST",
        credentials: "include",
        headers: { Authorization: "Bearer " + recoveryToken, "X-GRAG-Session": "1" },
      });
    } catch { /* local sign-out still proceeds */ }
    sessionStorage.removeItem("grag-session");
    sessionStorage.removeItem("grag-organisation-id");
    setSession(null);
    setRecoveryToken("");
    setAuthNotice(recoveryType === "invite" ? "Your password is set. Sign in to open your workspace." : "Your password has been updated. Sign in with your new password.");
  }

  async function register(fullName: string, email: string, password: string) {
    setError("");
    setAuthNotice("");
    if (!SUPABASE_URL || !SUPABASE_ANON_KEY) throw new Error("Supabase Auth is not configured in the frontend environment.");
    const response = await fetch(SUPABASE_URL + "/auth/v1/signup?redirect_to=" + encodeURIComponent(window.location.origin), {
      method: "POST",
      headers: { "Content-Type": "application/json", apikey: SUPABASE_ANON_KEY },
      body: JSON.stringify({ email, password, data: { full_name: fullName } }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(supabaseErrorMessage(data, "Account registration failed."));
    setAuthNotice("Check your email and confirm your account, then sign in. Your own workspace is created automatically.");
  }

  if (recoveryToken) return <PasswordReset invite={recoveryType === "invite"} onSubmit={completePasswordReset} />;
  if (!session) return <Login api={api} error={error} notice={authNotice} onLogin={login} onRegister={register} onForgotPassword={requestPasswordReset} onClearMessages={() => { setError(""); setAuthNotice(""); }} />;
  const role = workspaceRole || session.user.role;
  const canManage = role === "administrator" || role === "manager";
  const canUpload = canManage || role === "analyst";
  const currentWorkspace = organisations.find((org) => org.id === organisationId);
  async function switchWorkspace(id: string) {
    setWorkspaceMenu(false);
    if (id === organisationId) return;
    const target = organisations.find((org) => org.id === id);
    sessionStorage.setItem("grag-organisation-id", id);
    setOrganisationId(id);
    setWorkspaceRole(target?.role ?? "");
    setPage("Overview");
    setError("");
    setNotice("");
    try {
      const current = await request("/organisations/current", session!.access_token);
      setWorkspaceRole(current.role ?? "");
      setNotice("Switched to " + (current.name ?? target?.name ?? "workspace") + ".");
    } catch (err) { setError((err as Error).message); }
  }
  async function createWorkspace(event: FormEvent) {
    event.preventDefault();
    const name = newWorkspaceName.trim();
    if (name.length < 2) { setError("Give the new workspace a name of at least 2 characters."); return; }
    try {
      const created: Organisation = await request("/organisations", session!.access_token, { method: "POST", body: JSON.stringify({ name }) });
      setOrganisations((items) => [...items, created].sort((a, b) => a.name.localeCompare(b.name)));
      setNewWorkspaceName("");
      setCreatingWorkspace(false);
      sessionStorage.setItem("grag-organisation-id", created.id);
      setOrganisationId(created.id);
      setWorkspaceRole(created.role ?? "administrator");
      setWorkspaceMenu(false);
      setPage("Overview");
      setError("");
      setNotice("Created and switched to " + created.name + ".");
    } catch (err) { setError((err as Error).message); }
  }
  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand"><img className="brand-icon brand-logo" src={logoUrl} alt="" /><div><b>GEORAG</b></div></div>
        <div className="workspace-switcher">
          <button type="button" className={workspaceMenu ? "workspace open" : "workspace"} aria-haspopup="listbox" aria-expanded={workspaceMenu} onClick={() => setWorkspaceMenu((open) => !open)}><span>{(currentWorkspace?.name ?? "W").slice(0, 1).toUpperCase()}</span><div><b>{currentWorkspace?.name ?? "Workspace"}</b><small>{organisations.length > 1 ? organisations.length + " workspaces · switch" : "Private workspace"}</small></div><ChevronDown size={15} /></button>
          {workspaceMenu && <div className="workspace-menu" role="listbox">
            <small className="workspace-menu-label">YOUR WORKSPACES</small>
            {organisations.map((org) => <button type="button" role="option" aria-selected={org.id === organisationId} key={org.id} className={org.id === organisationId ? "workspace-option current" : "workspace-option"} onClick={() => switchWorkspace(org.id)}><span>{org.name.slice(0, 1).toUpperCase()}</span><div><b>{org.name}</b><small>{org.role}</small></div>{org.id === organisationId && <Check size={14} />}</button>)}
            {creatingWorkspace
              ? <form className="workspace-create" onSubmit={createWorkspace}><input autoFocus placeholder="New workspace name" value={newWorkspaceName} maxLength={120} onChange={(e) => setNewWorkspaceName(e.target.value)} /><button className="primary" type="submit">Create</button></form>
              : <button type="button" className="workspace-option add" onClick={() => setCreatingWorkspace(true)}><Plus size={14} /> New workspace</button>}
          </div>}
        </div>
        {["WORKSPACE", "INSIGHTS", "ADMINISTRATION", "PLATFORM"].map((group) => {
          const items = pages.filter((item) => item.group === group && (item.name !== "Users & Access" || role === "administrator") && (item.name !== "Settings" || canManage) && (item.name !== "Platform Admin" || session.user.platform_role === "super_admin"));
          if (items.length === 0) return null;
          return (
          <section className="nav-group" key={group}><label>{group}</label>
            {items.map(({ name, icon: Icon }) => (
              <button key={name} className={page === name ? "nav active" : "nav"} onClick={() => { setPage(name); setError(""); setNotice(""); }}><Icon size={17} />{name}</button>
            ))}
          </section>
          );
        })}
        <div className="sidebar-foot"><ShieldCheck size={17} /><span>Private workspace<small>Only your workspace members can see your data</small></span></div>
        <button className="profile-button" onClick={signOut}><span className="avatar">{session.user.full_name.slice(0,1).toUpperCase()}</span><span><b>{session.user.full_name}</b><small>{role}</small></span><LogOut size={16}/></button>
      </aside>
      <main>
        <header><span>Workspace　/　<b>{page}</b></span><span className="header-tools">{organisations.length > 1 && <select className="mobile-switch" aria-label="Switch workspace" value={organisationId} onChange={(e) => switchWorkspace(e.target.value)}>{organisations.map((org) => <option key={org.id} value={org.id}>{org.name}</option>)}</select>}<span className={"api " + api}>● API {api}</span></span></header>
        <div className="content">
          {error && <div className="alert error">{error}</div>}{notice && <div className="alert success">{notice}</div>}
          <div key={organisationId || "none"} style={{ display: "contents" }}>
          {page === "Overview" && <Overview onNavigate={(next) => { setPage(next); setError(""); setNotice(""); }} canAdminister={role === "administrator"} canManage={canManage} />}
          {page === "Documents" && <Documents token={session.access_token} canUpload={canUpload} canManage={canManage} onNotice={setNotice} onError={setError} />}
          {page === "AI Assistant" && <Assistant token={session.access_token} onError={setError} />}
          {page === "Search" && <Assistant token={session.access_token} searchOnly onError={setError} />}
          {page === "Knowledge Graph" && <Graph token={session.access_token} onError={setError} />}
          {page === "Users & Access" && role === "administrator" && <UsersPanel token={session.access_token} onError={setError} />}
          {page === "Activity" && <Jobs token={session.access_token} onError={setError} />}
          {page === "Settings" && <SettingsPanel user={session.user} />}
          {page === "Platform Admin" && session.user.platform_role === "super_admin" && <PlatformPanel token={session.access_token} onError={setError} />}
          </div>
          <footer>GEORAG</footer>
        </div>
      </main>
    </div>
  );
}

function Login({
  api, error, notice, onLogin, onRegister, onForgotPassword, onClearMessages,
}: {
  api: string;
  error: string;
  notice: string;
  onLogin: (email: string, password: string) => void;
  onRegister: (fullName: string, email: string, password: string) => Promise<void>;
  onForgotPassword: (email: string) => Promise<void>;
  onClearMessages: () => void;
}) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [localError, setLocalError] = useState("");
  const [resetNotice, setResetNotice] = useState("");
  const [busy, setBusy] = useState(false);

  const passwordRules = [
    { label: "At least 12 characters", valid: password.length >= 12 },
    { label: "One uppercase letter (A-Z)", valid: /[A-Z]/.test(password) },
    { label: "One lowercase letter (a-z)", valid: /[a-z]/.test(password) },
    { label: "One number (0-9)", valid: /[0-9]/.test(password) },
    { label: "One special character (!@#$%)", valid: /[^A-Za-z0-9\s]/.test(password) },
  ];
  const passwordIsValid = passwordRules.every((rule) => rule.valid);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setLocalError("");
    if (mode === "login") {
      onLogin(email, password);
      return;
    }
    if (!passwordIsValid) {
      setLocalError("Please meet all password requirements.");
      return;
    }
    if (password !== confirmPassword) {
      setLocalError("Your passwords do not match.");
      return;
    }
    setBusy(true);
    try {
      await onRegister(fullName, email, password);
      setMode("login");
      setPassword("");
      setConfirmPassword("");
    } catch (err) {
      setLocalError(friendlyError(err, "Account registration failed."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-screen">
      <form className="login-card" onSubmit={submit}>
        <img className="brand-icon brand-logo" src={logoUrl} alt="GEORAG" />
        <div className="eyebrow">PRIVATE DOCUMENT WORKSPACE</div>
        <h1>{mode === "login" ? "Welcome back." : "Create your account."}</h1>
        <p>{mode === "login" ? "Sign in to your knowledge workspace." : "Create a free account. Your private workspace is ready as soon as you sign in."}</p>
        {(resetNotice || notice) && <div className="alert success">{resetNotice || notice}</div>}
        {(error || localError) && <div className="alert error">{localError || error}</div>}
        {mode === "register" && (
          <label>Full name
            <input type="text" required minLength={2} maxLength={160} autoComplete="name" value={fullName} onChange={(e) => setFullName(e.target.value)} placeholder="Your full name"/>
          </label>
        )}
        <label>Email address
          <input type="email" required autoComplete="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com"/>
        </label>
        <label>Password
          <input type="password" required autoComplete={mode === "login" ? "current-password" : "new-password"} minLength={mode === "register" ? 12 : 1} maxLength={128} value={password} onChange={(e) => setPassword(e.target.value)} placeholder={mode === "login" ? "Enter your password" : "Create a strong password"}/>
        </label>
        {mode === "register" && (
          <>
            <div className="password-rules">
              <b>Password requirements</b>
              {passwordRules.map((rule) => (
                <div className={rule.valid ? "rule met" : "rule"} key={rule.label}>
                  <span>{rule.valid ? "✓" : "○"}</span>{rule.label}
                </div>
              ))}
            </div>
            <label>Confirm password
              <input type="password" required autoComplete="new-password" minLength={12} maxLength={128} value={confirmPassword} onChange={(e) => setConfirmPassword(e.target.value)} placeholder="Enter your password again"/>
            </label>
          </>
        )}
        <button className="primary" type="submit" disabled={busy || (mode === "register" && (!passwordIsValid || password !== confirmPassword || fullName.trim().length < 2))}>
          {busy ? "Creating account…" : mode === "login" ? "Sign in" : "Create account"}
        </button>
        {mode === "login" && (
          <button type="button" className="link" disabled={busy || !email.trim()} onClick={async () => {
            setBusy(true); setLocalError(""); setResetNotice("");
            try { await onForgotPassword(email); setResetNotice("If this address has an account, a password-reset email is on its way."); }
            catch (err) { setLocalError(friendlyError(err, "Could not request a password reset.")); }
            finally { setBusy(false); }
          }}>Forgot password?</button>
        )}
        {mode === "login" ? (
          <div className="auth-switch">
            <span>Don't have an account?</span>
            <button type="button" className="secondary" onClick={() => { setMode("register"); setLocalError(""); setResetNotice(""); onClearMessages(); }}>Create Account</button>
          </div>
        ) : (
          <div className="auth-switch">
            <span>Already have an account?</span>
            <button type="button" className="secondary" onClick={() => { setMode("login"); setLocalError(""); setResetNotice(""); onClearMessages(); }}>Back to Sign In</button>
          </div>
        )}
        {api === "offline" && <small className="muted">We can't reach the GEORAG server right now. Sign-in may not work until it is back.</small>}
      </form>
    </div>
  );
}

function PasswordReset({ invite = false, onSubmit }: { invite?: boolean; onSubmit: (password: string) => Promise<void> }) {
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const valid = password.length >= 12 && /[A-Z]/.test(password) && /[a-z]/.test(password) && /[0-9]/.test(password) && /[^A-Za-z0-9\s]/.test(password);
  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    if (!valid || password !== confirmation) { setError("Use a strong password and make sure both entries match."); return; }
    setBusy(true);
    try { await onSubmit(password); }
    catch (err) { setError(friendlyError(err, "Password update failed.")); }
    finally { setBusy(false); }
  }
  return <div className="login-screen"><form className="login-card" onSubmit={submit}>
    <img className="brand-icon brand-logo" src={logoUrl} alt="GEORAG" /><div className="eyebrow">{invite ? "WELCOME TO GEORAG" : "ACCOUNT RECOVERY"}</div>
    <h1>{invite ? "Set your password." : "Choose a new password."}</h1><p>Use at least 12 characters, including uppercase, lowercase, a number and a special character.</p>
    {error && <div className="alert error">{error}</div>}
    <label>New password<input type="password" required minLength={12} maxLength={128} autoComplete="new-password" value={password} onChange={event=>setPassword(event.target.value)}/></label>
    <label>Confirm new password<input type="password" required minLength={12} maxLength={128} autoComplete="new-password" value={confirmation} onChange={event=>setConfirmation(event.target.value)}/></label>
    <button className="primary" disabled={busy || !valid || password!==confirmation}>{busy?"Saving…":invite?"Set password":"Update password"}</button>
  </form></div>;
}

function Overview({ onNavigate, canAdminister, canManage }: { onNavigate: (page: Page) => void; canAdminister: boolean; canManage: boolean }) {
  const manageTarget: Page = canAdminister ? "Users & Access" : canManage ? "Settings" : "Activity";
  return <><div className="eyebrow">PRIVATE DOCUMENT WORKSPACE</div><h1>Good work starts with <em>understanding.</em></h1><p className="intro">Search across your organisation's knowledge, connect information, and find answers hidden between documents.</p><div className="hero"><div><span className="eyebrow">YOUR KNOWLEDGE, CONNECTED</span><h2>One question.<br/>The whole picture.</h2><p>Bring scattered documents together. Ask complex questions and trace every answer back to its source.</p><button onClick={() => onNavigate("AI Assistant")}>Explore AI assistant ↗</button></div><div className="hero-graphic"><img className="core core-logo" src={logoUrl} alt="GEORAG" /><span className="bubble one"><Files/>Documents</span><span className="bubble two"><GitBranch/>Relationships</span><span className="bubble three"><Sparkles/>Insights</span></div></div><div className="section-title"><div><h3>Your workspace</h3><p>Open the library to upload and manage organisational files.</p></div><button className="link" onClick={() => onNavigate("Documents")}>Open library →</button></div><div className="stats"><button type="button" className="stat stat-link" onClick={() => onNavigate("Documents")}><div>Document library<Files/></div><strong>Open</strong><small>Upload and track processing →</small></button><button type="button" className="stat stat-link" onClick={() => onNavigate("AI Assistant")}><div>AI research<Sparkles/></div><strong>Ready</strong><small>Ask questions about your documents →</small></button><button type="button" className="stat stat-link" onClick={() => onNavigate("Knowledge Graph")}><div>Knowledge graph<GitBranch/></div><strong>Explore</strong><small>After documents are indexed →</small></button><button type="button" className="stat stat-link" onClick={() => onNavigate(manageTarget)}><div>Administration<Users/></div><strong>Manage</strong><small>{canAdminister ? "Users and workspace roles →" : canManage ? "Workspace settings →" : "Workspace activity →"}</small></button></div></>;
}

function Documents({ token, canUpload, canManage, onNotice, onError }: { token: string; canUpload: boolean; canManage: boolean; onNotice: (v:string)=>void; onError:(v:string)=>void }) {
  const [documents,setDocuments]=useState<Doc[]>([]); const [busy,setBusy]=useState(false); const [files,setFiles]=useState<File[]>([]); const [inputKey,setInputKey]=useState(0);
  async function load(){ try{setDocuments(await request("/documents",token));}catch(e){onError((e as Error).message);} }
  useEffect(()=>{load();},[token]);
  // Refresh automatically while documents are still being processed.
  const pending=documents.some(doc=>doc.status==="queued"||doc.status==="processing");
  useEffect(()=>{ if(!pending)return; const timer=window.setInterval(()=>{ request("/documents",token).then(setDocuments).catch(()=>{}); },5000); return ()=>window.clearInterval(timer); },[pending,token]);
  async function upload(){ if(!files.length)return; setBusy(true);onError("");try{const form=new FormData();files.forEach(file=>form.append("files",file));const result=await request("/documents/bulk-upload",token,{method:"POST",body:form});const succeeded=result.filter((item:any)=>item.document).length;const dispatchFailures=result.filter((item:any)=>item.document?.processing_error).length;onNotice("Uploaded "+succeeded+" of "+result.length+" files."+(dispatchFailures?" "+dispatchFailures+" file(s) are saved but waiting for the worker queue. Check Activity for details.":" Processing continues in the background."));setFiles([]);setInputKey(k=>k+1);await load();}catch(e){onError((e as Error).message);}finally{setBusy(false);} }
  async function reindex(){setBusy(true);onError("");try{const result=await request("/documents/reindex",token,{method:"POST"});onNotice("Queued "+result.queued+" of "+result.total+" documents for reindexing.");await load();}catch(e){onError((e as Error).message);}finally{setBusy(false);}}
  async function remove(id:string){if(!window.confirm("Delete this document and its extracted knowledge?"))return;try{await request("/documents/"+id,token,{method:"DELETE"});await load();onNotice("Document removed.");}catch(e){onError((e as Error).message);}}
  return <><div className="page-head"><div><div className="eyebrow">WORKSPACE LIBRARY</div><h1>Documents</h1><p className="intro">Upload, organise and monitor your source documents.</p></div><div className="header-actions">{canManage&&<button className="secondary" disabled={busy} onClick={reindex}>Reindex workspace</button>}<button className="secondary" onClick={load}><RefreshCw size={15}/> Refresh</button></div></div>{canUpload&&<div className="panel upload-panel"><div><UploadCloud size={24}/><div><b>Add documents in a batch</b><p>PDF, DOCX, TXT, Markdown, HTML, CSV and XLSX. Up to 30 MB per file, 50 per batch.</p></div></div><input key={inputKey} type="file" multiple accept=".pdf,.docx,.txt,.md,.html,.htm,.csv,.xlsx" onChange={e=>setFiles(Array.from(e.target.files??[]))}/><button className="primary" disabled={!files.length||busy} onClick={upload}>{busy?"Uploading…":files.length===0?"Choose files to upload":files.length===1?"Upload 1 file":"Upload "+files.length+" files"}</button></div>}<div className="panel"><div className="table-head"><h3>Document library</h3><span>{documents.length} files</span></div>{documents.length===0?<p className="muted">No documents have been uploaded yet.</p>:<div className="table-wrap"><table><thead><tr><th>File</th><th>Size</th><th>Status</th><th>Added</th><th/></tr></thead><tbody>{documents.map(doc=><tr key={doc.id}><td><b>{doc.filename}</b></td><td>{(doc.size_bytes/1024/1024).toFixed(2)} MB</td><td><span className={"pill "+doc.status}>{doc.status}</span>{doc.processing_error&&<p className="error-text">{doc.processing_error}</p>}</td><td>{new Date(doc.created_at).toLocaleDateString()}</td><td>{canUpload&&<button className="danger-link" onClick={()=>remove(doc.id)}>Delete</button>}</td></tr>)}</tbody></table></div>}</div></>;
}

function Assistant({token,searchOnly=false,onError}:{token:string;searchOnly?:boolean;onError:(v:string)=>void}){
 const [question,setQuestion]=useState("");const [answer,setAnswer]=useState<any>(null);const [results,setResults]=useState<any[]|null>(null);const [busy,setBusy]=useState(false);
 async function ask(e:FormEvent){e.preventDefault();if(!question.trim())return;setBusy(true);onError("");try{if(searchOnly){const result=await request("/assistant/search",token,{method:"POST",body:JSON.stringify({question})});setResults(result.results);}else{const result=await request("/assistant/ask",token,{method:"POST",body:JSON.stringify({question})});setAnswer(result);}}catch(err){onError((err as Error).message);}finally{setBusy(false);}}
 const where=(source:any)=>(source.filename??source.document_id)+(source.page_number?" · page "+source.page_number:"");
 return <><div className="eyebrow">{searchOnly?"EVIDENCE SEARCH":"CONVERSATIONAL GRAPHRAG"}</div><h1>{searchOnly?"Search your knowledge":"Ask your documents."}</h1><p className="intro">{searchOnly?"Shows the exact sentences from your documents that match your search.":"Short answers in your documents' own words, with the exact supporting quotes."}</p><form className="ask-form" onSubmit={ask}><textarea value={question} onChange={e=>setQuestion(e.target.value)} placeholder={searchOnly?"Search for a term, name or topic…":"Ask a question about your documents…"} rows={3}/><button className="primary" disabled={busy||question.trim().length<3}>{busy?(searchOnly?"Searching…":"Researching…"):<><Send size={15}/> {searchOnly?"Search":"Ask"}</>}</button></form>
 {searchOnly&&results&&<div className="panel answer-panel"><div className="table-head"><h3>Matches</h3><span>{results.length} found</span></div>{results.length===0?<p className="muted">No matching passages in this workspace.</p>:results.map((source:any)=><div className="source" key={source.chunk_id}><b>{where(source)}</b><blockquote>{source.excerpt||source.content}</blockquote><details><summary>Show full passage</summary><p>{source.content}</p></details></div>)}</div>}
 {!searchOnly&&answer&&<div className="panel answer-panel"><div className="table-head"><h3>Answer</h3><span className={answer.insufficient_evidence?"pill failed":"pill indexed"}>{answer.insufficient_evidence?"Not in documents":"From your documents"}</span></div><p className="answer-text">{answer.answer}</p>{(answer.quotes??[]).length>0&&<><h3>Exact wording</h3>{answer.quotes.map((quote:any,index:number)=><blockquote key={index}>“{quote.text}” <small>[{quote.source}]</small></blockquote>)}</>}{answer.sources.length>0&&<><h3>Sources</h3>{answer.sources.map((source:any)=><div className="source" key={source.chunk_id}><b>[{source.label}] {where(source)}</b><details><summary>Show full passage</summary><p>{source.content}</p></details></div>)}</>}</div>}</>;
}

function Graph({token,onError}:{token:string;onError:(v:string)=>void}){
 const [graph,setGraph]=useState<any>({nodes:[],edges:[]});
 const [selected,setSelected]=useState<string|null>(null);
 useEffect(()=>{request("/graph/overview",token).then(setGraph).catch(e=>onError((e as Error).message));},[token]);
 const layout=useMemo(()=>{
   const width=900,height=520, nodes=graph.nodes as any[];
   const positioned=nodes.map((node:any,index:number)=>{
     const angle=(2*Math.PI*index)/Math.max(nodes.length,1);
     const radius=nodes.length>28?Math.min(210,90+nodes.length*2):170;
     return {...node,x:width/2+Math.cos(angle)*radius,y:height/2+Math.sin(angle)*radius};
   });
   return {width,height,nodes:positioned,byId:new Map(positioned.map((n:any)=>[n.id,n]))};
 },[graph]);
 const active=layout.nodes.find((n:any)=>n.id===selected);
 return <><div className="eyebrow">CONNECTED KNOWLEDGE</div><h1>Knowledge graph</h1><p className="intro">Explore documents, extracted entities and relationships. Select a node to inspect it.</p><div className="panel graph-panel"><div className="table-head"><h3>Knowledge network</h3><span>{graph.nodes.length} nodes · {graph.edges.length} relationships</span></div>{graph.nodes.length===0?<p className="muted">No graph data yet. Upload and successfully index documents first.</p>:<div className="graph-canvas"><svg viewBox="0 0 900 520" role="img" aria-label="Knowledge graph showing documents, entities and their relationships"><g>{graph.edges.map((edge:any,index:number)=>{const source=layout.byId.get(edge.source) as any;const target=layout.byId.get(edge.target) as any;if(!source||!target)return null;return <g key={index}><line x1={source.x} y1={source.y} x2={target.x} y2={target.y} className="graph-edge"/><text x={(source.x+target.x)/2} y={(source.y+target.y)/2-4} className="graph-edge-label">{edge.label}</text></g>;})}</g><g>{layout.nodes.map((node:any)=>{const document=node.labels?.includes("Document");return <g key={node.id} transform={"translate("+node.x+" "+node.y+")"} onClick={()=>setSelected(node.id)} className="graph-node-mark" role="button" tabIndex={0} onKeyDown={e=>{if(e.key==="Enter"||e.key===" ")setSelected(node.id);}}><circle r={document?13:10} className={document?"graph-document-node": "graph-entity-node"}/><text y={document?30:27} textAnchor="middle" className="graph-node-label">{String(node.label??"").slice(0,24)}</text></g>;})}</g></svg></div>}{active&&<div className="selected-node"><b>{active.label}</b><span>{active.labels?.join(", ")} · {active.type}</span><button className="danger-link" onClick={()=>setSelected(null)}>Clear selection</button></div>}</div></>;
}

function UsersPanel({token,onError}:{token:string;onError:(v:string)=>void}){
 const [members,setMembers]=useState<any[]>([]);
 const [events,setEvents]=useState<any[]>([]);
 const [email,setEmail]=useState("");
 const [name,setName]=useState("");
 const [role,setRole]=useState<Exclude<Role,"administrator">>("viewer");
 const [busy,setBusy]=useState(false);
 async function load(){
   try{
     const [memberRows,eventRows]=await Promise.all([
       request("/organisations/members",token),
       request("/organisations/audit-events?limit=50",token),
     ]);
     setMembers(memberRows);setEvents(eventRows);
   }catch(e){onError((e as Error).message);}
 }
 useEffect(()=>{load();},[token]);
 async function invite(e:FormEvent){
   e.preventDefault();setBusy(true);
   try{
     await request("/organisations/members/invite",token,{method:"POST",body:JSON.stringify({email,full_name:name,role})});
     setEmail("");setName("");onError("");await load();
   }catch(e){onError((e as Error).message);}finally{setBusy(false);}
 }
 async function updateRole(id:string,nextRole:Role){
   try{await request("/organisations/members/"+id+"/role",token,{method:"PATCH",body:JSON.stringify({role:nextRole})});await load();}
   catch(e){onError((e as Error).message);}
 }
 async function toggleStatus(id:string,active:boolean){
   try{await request("/organisations/members/"+id+"/status?active="+active,token,{method:"PATCH"});await load();}
   catch(e){onError((e as Error).message);}
 }
 return <><div className="eyebrow">ORGANISATION ADMINISTRATION</div><h1>Users & access</h1><p className="intro">Invite people into this organisation and manage their workspace permissions.</p><form className="panel user-form" onSubmit={invite}><h3>Invite a member</h3><input placeholder="Full name" required minLength={2} value={name} onChange={e=>setName(e.target.value)}/><input type="email" placeholder="Email address" required value={email} onChange={e=>setEmail(e.target.value)}/><select value={role} onChange={e=>setRole(e.target.value as Exclude<Role,"administrator">)}><option value="viewer">Viewer</option><option value="analyst">Analyst</option><option value="manager">Manager</option></select><button className="primary" disabled={busy}>{busy?"Sending invitation…":"Send invitation"}</button><small className="muted">The invitation is sent by Supabase Auth. The member becomes active after confirming their email and signing in.</small></form><div className="panel"><h3>Organisation members</h3>{members.map(member=><div className="user-row" key={member.id}><div><b>{member.full_name}</b><small>{member.email} · {member.status}</small></div><select value={member.role} onChange={e=>updateRole(member.id,e.target.value as Role)}><option value="administrator">Administrator</option><option value="manager">Manager</option><option value="analyst">Analyst</option><option value="viewer">Viewer</option></select><button className="danger-link" onClick={()=>toggleStatus(member.id,member.status!=="active")}>{member.status==="active"?"Suspend":"Activate"}</button></div>)}</div><div className="panel"><h3>Recent security activity</h3>{events.length===0?<p className="muted">No recorded activity yet.</p>:events.map(event=><div className="job-row" key={event.id}><div><b>{event.action}</b><small>{event.target_type} · {event.target_id??"No target"} · {new Date(event.created_at).toLocaleString()}</small></div></div>)}</div></>;
}

function Jobs({token,onError}:{token:string;onError:(v:string)=>void}){const [jobs,setJobs]=useState<any[]>([]);useEffect(()=>{request("/ingestion/jobs",token).then(setJobs).catch(e=>onError(e.message));},[token]);return <><div className="eyebrow">PROCESSING</div><h1>Activity</h1><p className="intro">Monitor document ingestion jobs and processing failures.</p><div className="panel">{jobs.length===0?<p className="muted">No ingestion activity yet.</p>:jobs.map(job=><div className="job-row" key={job.id}><div><b>{job.stage}</b><small>{job.document_id} · {new Date(job.created_at).toLocaleString()}</small>{job.error_message&&<p className="error-text">{job.error_message}</p>}</div><span className={"pill "+job.stage}>{job.attempts} attempts</span></div>)}</div></>;}
function PlatformPanel({token,onError}:{token:string;onError:(v:string)=>void}){
 const [overview,setOverview]=useState<any>(null);
 const [organisations,setOrganisations]=useState<any[]>([]);
 async function load(){
   try{
     const [stats,items]=await Promise.all([request("/platform/overview",token),request("/platform/organisations",token)]);
     setOverview(stats);setOrganisations(items);
   }catch(e){onError((e as Error).message);}
 }
 useEffect(()=>{load();},[token]);
 async function setStatus(id:string,status:string){
   try{await request("/platform/organisations/"+id+"/status",token,{method:"PATCH",body:JSON.stringify({status})});await load();}
   catch(e){onError((e as Error).message);}
 }
 return <><div className="eyebrow">PLATFORM OPERATIONS</div><h1>Platform administration</h1><p className="intro">Manage organisations across the GEORAG platform. This area is separate from organisation workspaces.</p>{overview&&<div className="stats"><div className="stat"><div>Organisations<Boxes/></div><strong>{overview.organisations}</strong></div><div className="stat"><div>Users<Users/></div><strong>{overview.users}</strong></div><div className="stat"><div>Memberships<ShieldCheck/></div><strong>{overview.memberships}</strong></div><div className="stat"><div>Active workspaces<Activity/></div><strong>{overview.active_organisations}</strong></div></div>}<div className="panel"><div className="table-head"><h3>All organisations</h3><button className="secondary" onClick={load}>Refresh</button></div>{organisations.map(org=><div className="user-row" key={org.id}><div><b>{org.name}</b><small>{org.slug} · Owner: {org.created_by_email??"Unknown"}</small></div><span className={"pill "+org.status}>{org.status}</span><button className="danger-link" onClick={()=>setStatus(org.id,org.status==="active"?"suspended":"active")}>{org.status==="active"?"Suspend":"Reactivate"}</button></div>)}</div></>;
}

function SettingsPanel({user}:{user:User}){return <><div className="eyebrow">SYSTEM CONFIGURATION</div><h1>Settings</h1><p className="intro">Deployment settings are managed by the server operator.</p><div className="panel"><h3>Signed-in account</h3><p>{user.full_name} · {user.email}</p><p className="muted">Role: {user.role}</p><p className="muted">AI provider keys, database credentials and storage secrets are configured on the backend and are never exposed in this browser.</p></div></>;}
