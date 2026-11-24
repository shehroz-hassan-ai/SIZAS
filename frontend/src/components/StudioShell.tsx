"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import type { CurrentUser } from "@/lib/api";
import AssistantPanel from "@/components/AssistantPanel";
import ContactFeedback from "@/components/ContactFeedback";
import { ThemeSwitcher } from "@/components/ThemeProvider";

type SessionValue = {
  user: CurrentUser;
  refreshUser: () => Promise<void>;
};

type SessionState =
  | { status: "loading" }
  | { status: "anonymous" }
  | { status: "authenticated"; user: CurrentUser }
  | { status: "error"; message: string };

const SessionContext = createContext<SessionValue | null>(null);

const navigation = [
  { href: "/dashboard", label: "Overview", glyph: "O" },
  { href: "/projects", label: "Projects", glyph: "P" },
  { href: "/workspace", label: "Copilot", glyph: "C" },
  { href: "/tasks", label: "Tasks", glyph: "T" },
  { href: "/settings", label: "Settings", glyph: "S" },
  { href: "/admin", label: "Admin", glyph: "A" },
];

export function useSession(): SessionValue {
  const context = useContext(SessionContext);
  if (!context) throw new Error("useSession must be used inside StudioShell.");
  return context;
}

export default function StudioShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [session, setSession] = useState<SessionState>({ status: "loading" });
  const [authError, setAuthError] = useState<string | null>(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const refreshUser = useCallback(async () => {
    setSession({ status: "loading" });
    try {
      const response = await fetch("/api/auth/me", {
        cache: "no-store",
        credentials: "same-origin",
      });
      if (response.status === 401) {
        setSession({ status: "anonymous" });
        return;
      }
      if (!response.ok) {
        throw new Error("Your session could not be verified.");
      }
      const user = (await response.json()) as CurrentUser;
      setSession({ status: "authenticated", user });
    } catch (error) {
      setSession({
        status: "error",
        message:
          error instanceof Error ? error.message : "Your session could not be verified.",
      });
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => { void refreshUser(); }, 0);
    return () => window.clearTimeout(timer);
  }, [refreshUser]);

  useEffect(() => {
    if (session.status === "anonymous") router.replace("/");
  }, [router, session.status]);

  const signOut = async () => {
    setAuthError(null);
    try {
      const csrf = await fetch("/api/auth/csrf", {
        cache: "no-store",
        credentials: "same-origin",
      });
      if (!csrf.ok) throw new Error("Unable to prepare a secure sign-out request.");
      const payload = (await csrf.json()) as { csrf_token: string };
      const response = await fetch("/api/auth/logout", {
        method: "POST",
        headers: { "X-CSRF-Token": payload.csrf_token },
        credentials: "same-origin",
      });
      if (!response.ok) throw new Error("Sign-out failed. Please try again.");
      setSession({ status: "anonymous" });
      router.replace("/");
    } catch (error) {
      setAuthError(error instanceof Error ? error.message : "Sign-out failed.");
    }
  };

  const contextValue = useMemo(
    () =>
      session.status === "authenticated"
        ? { user: session.user, refreshUser }
        : null,
    [refreshUser, session],
  );

  if (session.status === "loading") {
    return (
      <main className="full-screen-state" aria-live="polite">
        <span className="spinner" aria-hidden="true" />
        <p>Verifying your SIZAS session…</p>
      </main>
    );
  }

  if (session.status === "anonymous") return null;

  if (session.status === "error") {
    return (
      <main className="full-screen-state">
        <div className="state-card">
          <span className="eyebrow">SESSION CHECK</span>
          <h1>We could not verify your session.</h1>
          <p role="alert">{session.message}</p>
          <button className="button button-primary" onClick={() => void refreshUser()}>
            Retry
          </button>
          <Link className="text-link" href="/">
            Return to sign in
          </Link>
        </div>
      </main>
    );
  }

  if (!contextValue) return null;

  const initials = (session.user.full_name || session.user.email)
    .split(/\s+/)
    .map((part) => part[0] ?? "")
    .slice(0, 2)
    .join("")
    .toUpperCase();
  const visibleNavigation = navigation.filter(
    (item) => item.href !== "/admin" || session.user.role === "admin",
  );

  return (
    <SessionContext.Provider value={contextValue}>
      <div className="app-shell">
        <aside className={`sidebar${mobileMenuOpen ? " sidebar-open" : ""}`}>
          <Link className="brand" href="/dashboard" aria-label="SIZAS dashboard">
            <span className="brand-mark">S</span>
            <span>SIZAS</span>
          </Link>
          <div className="sidebar-caption">CODE INTELLIGENCE STUDIO</div>
          <nav className="primary-nav" aria-label="Main navigation">
            {visibleNavigation.map((item) => {
              const active =
                pathname === item.href ||
                (item.href !== "/dashboard" && pathname.startsWith(`${item.href}/`));
              return (
                <Link
                  aria-current={active ? "page" : undefined}
                  className={`nav-link${active ? " nav-link-active" : ""}`}
                  href={item.href}
                  key={item.href}
                  onClick={() => setMobileMenuOpen(false)}
                >
                  <span className="nav-glyph" aria-hidden="true">
                    {item.glyph}
                  </span>
                  {item.label}
                </Link>
              );
            })}
          </nav>
          <div className="sidebar-bottom">
            <div className="sidebar-status">
              <span className="status-dot" />
              <span>Workspace secured</span>
            </div>
            <ContactFeedback compact />
            <div className="user-card">
              <span className="avatar">{initials || "U"}</span>
              <span className="user-card-copy">
                <strong>{session.user.full_name || "SIZAS user"}</strong>
                <span>{session.user.email}</span>
              </span>
              <button
                className="icon-button"
                type="button"
                title="Sign out"
                aria-label="Sign out"
                onClick={() => void signOut()}
              >
                ↗
              </button>
            </div>
            {authError && <p className="inline-error" role="alert">{authError}</p>}
          </div>
        </aside>
        <div className="main-column">
          <header className="app-header">
            <button
              className="menu-toggle"
              type="button"
              aria-expanded={mobileMenuOpen}
              aria-label={mobileMenuOpen ? "Close navigation" : "Open navigation"}
              onClick={() => setMobileMenuOpen((open) => !open)}
            >
              Menu
            </button>
            <div className="breadcrumb">
              <span>SIZAS</span>
              <span className="breadcrumb-separator">/</span>
              <span>
                {visibleNavigation.find(
                  (item) =>
                    pathname === item.href || pathname.startsWith(`${item.href}/`),
                )?.label ?? "Workspace"}
              </span>
            </div>
            <div className="header-actions">
              <span className="connection-pill">
                <span className="status-dot" />
                Authenticated workspace
              </span>
              <ThemeSwitcher />
            </div>
          </header>
          <main className="page-content">{children}</main>
        </div>
          <AssistantPanel user={session.user} />
      </div>
    </SessionContext.Provider>
  );
}
