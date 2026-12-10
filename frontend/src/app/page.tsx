"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";

import ContactFeedback from "@/components/ContactFeedback";
import { ThemeSwitcher } from "@/components/ThemeProvider";

type HealthState =
  | { status: "checking" }
  | { status: "connected" }
  | { status: "unavailable"; message: string };

type HealthResponse = {
  status: string;
};

type CurrentUser = {
  id: string;
  email: string;
  full_name: string | null;
  profile_image: string | null;
};

type AuthState =
  | { status: "loading" }
  | { status: "anonymous" }
  | { status: "authenticated"; user: CurrentUser }
  | { status: "error"; message: string };

async function fetchBackendHealth(): Promise<HealthResponse> {
  const response = await fetch("/api/health", { cache: "no-store" });
  const result = (await response.json()) as HealthResponse & { detail?: string };

  if (!response.ok) {
    throw new Error(result.detail ?? "The backend health check failed.");
  }
  if (result.status !== "ok") {
    throw new Error("The backend returned an unexpected health status.");
  }

  return result;
}

async function getBackendHealthState(): Promise<HealthState> {
  try {
    await fetchBackendHealth();
    return { status: "connected" };
  } catch (error) {
    return {
      status: "unavailable",
      message:
        error instanceof Error ? error.message : "The backend health check failed.",
    };
  }
}

export default function Home() {
  const [health, setHealth] = useState<HealthState>({ status: "checking" });
  const [auth, setAuth] = useState<AuthState>({ status: "loading" });
  const [authActionError, setAuthActionError] = useState<string | null>(null);
  const [oauthError, setOauthError] = useState<string | null>(null);

  const checkBackend = useCallback(async () => {
    setHealth({ status: "checking" });
    setHealth(await getBackendHealthState());
  }, []);

  useEffect(() => {
    const url = new URL(window.location.href);
    const authError = url.searchParams.get("auth_error");
    const authReason = url.searchParams.get("auth_reason");
    if (authError) {
      url.searchParams.delete("auth_error");
      url.searchParams.delete("auth_reason");
      window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
      const message =
        authError === "google_signin_unavailable"
          ? "Google sign-in is currently unavailable. Please try again later."
          : authError === "google_signin_failed"
            ? "Google sign-in could not be completed. Please try again."
            : null;
      const diagnosis =
        authError === "google_signin_failed" && authReason
          ? {
              identity_audience:
                "Google identity was issued for a different OAuth client.",
              identity_nonce:
                "The Google identity did not match this sign-in attempt.",
              identity_token_signature_or_claims:
                "Google's identity token could not be verified. Check that the configured OAuth client matches the sign-in app.",
              missing_authorization_code:
                "Google returned without an authorization code.",
              oauth_not_configured:
                "The backend Google OAuth client configuration is incomplete.",
              oauth_transaction_unreadable:
                "The sign-in transaction could not be verified; start again.",
              provider_access_denied:
                "Google access was denied or the sign-in was cancelled.",
              provider_admin_policy_enforced:
                "Google Workspace policy blocked this sign-in.",
              provider_org_internal:
                "This Google OAuth client is limited to its organization.",
              provider_redirect_uri_mismatch:
                "Google rejected the registered callback URL.",
              state_cookie_mismatch:
                "The sign-in cookie did not match; use localhost consistently.",
              state_transaction_missing:
                "The sign-in request expired or was already used; start again.",
              token_exchange_invalid_client:
                "Google rejected the OAuth client configuration.",
              token_exchange_invalid_grant:
                "Google rejected the authorization code; it may be expired, reused, or have a callback/PKCE mismatch.",
              token_exchange_transport_error:
                "The backend could not reach Google's token service.",
              token_response_invalid_json:
                "Google returned an invalid token response.",
              token_response_missing_id_token:
                "Google's token response did not contain an identity token.",
            }[authReason] ?? null
          : null;
      if (message) {
        const displayedMessage = diagnosis
          ? `${message} ${diagnosis}`
          : message;
        void Promise.resolve().then(() => setOauthError(displayedMessage));
      }
    }
  }, []);

  useEffect(() => {
    let active = true;
    void getBackendHealthState().then((nextHealth) => {
      if (active) {
        setHealth(nextHealth);
      }
    });

    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    void fetch("/api/auth/me", { cache: "no-store" })
      .then(async (response) => {
        if (response.status === 401) {
          return { status: "anonymous" } as const;
        }
        if (!response.ok) {
          throw new Error("Unable to check your sign-in status.");
        }
        return {
          status: "authenticated",
          user: (await response.json()) as CurrentUser,
        } as const;
      })
      .then((result) => {
        if (active) setAuth(result);
      })
      .catch((error: unknown) => {
        if (active) {
          setAuth({
            status: "error",
            message:
              error instanceof Error ? error.message : "Unable to check your sign-in status.",
          });
        }
      });

    return () => {
      active = false;
    };
  }, []);

  const signOut = async () => {
    setAuthActionError(null);
    try {
      const csrfResponse = await fetch("/api/auth/csrf", { cache: "no-store" });
      if (!csrfResponse.ok) {
        throw new Error("Unable to prepare a secure sign-out request.");
      }
      const { csrf_token: csrfToken } = (await csrfResponse.json()) as {
        csrf_token: string;
      };
      const response = await fetch("/api/auth/logout", {
        method: "POST",
        headers: { "X-CSRF-Token": csrfToken },
      });
      if (!response.ok) {
        throw new Error("Sign-out failed. Please try again.");
      }
      setAuth({ status: "anonymous" });
    } catch (error) {
      setAuthActionError(
        error instanceof Error ? error.message : "Sign-out failed. Please try again.",
      );
    }
  };

  return (
    <main className="studio">
      <header className="topbar">
        <Link className="brand" href="/" aria-label="SIZAS home">
          <span className="brand-mark" aria-hidden="true">
            S
          </span>
          <span>SIZAS</span>
        </Link>
        <span className="topbar-label">CODE INTELLIGENCE STUDIO</span>
        <div className="account-actions">
          <ThemeSwitcher />
          {auth.status === "authenticated" ? (
            <>
              <span className="account-email">{auth.user.full_name || auth.user.email}</span>
              <Link className="sign-in-button" href="/dashboard">Open dashboard</Link>
              <button className="sign-in-button" type="button" onClick={() => void signOut()}>
                Sign out
              </button>
            </>
          ) : auth.status === "loading" ? (
            <span className="version-pill">CHECKING SESSION</span>
          ) : (
            <form action="/api/auth/google/login" method="get">
              <button className="sign-in-button" type="submit">
                <span aria-hidden="true" className="google-mark">G</span>
                Sign in with Google
              </button>
            </form>
          )}
        </div>
      </header>

      <section className="hero" aria-labelledby="welcome-heading">
        <p className="eyebrow">AUTONOMOUS CODE INTELLIGENCE</p>
        <h1 id="welcome-heading">
          Understand the problem.
          <br />
          <span>Build the fix.</span>
        </h1>
        <p className="hero-copy">
          A focused workspace for investigating bugs and shaping reliable code
          repairs.
        </p>
      </section>

      <section className="workspace-card" aria-labelledby="workspace-heading">
        <div className="card-heading">
          <div>
            <p className="eyebrow">WORKSPACE STATUS</p>
            <h2 id="workspace-heading">Your studio is taking shape</h2>
          </div>
          <span className="status-icon" aria-hidden="true">
            &gt;_
          </span>
        </div>
        <p className="card-copy">
          Create a private project workspace, describe an investigation, and review
          the agent’s persisted tool results before approving any proposed code changes.
        </p>
        <div className="connection-row" aria-live="polite">
          <span
            className={`connection-dot connection-dot--${health.status}`}
            aria-hidden="true"
          />
          <span>
            {health.status === "checking" && "Checking backend connection…"}
            {health.status === "connected" && "Backend API connected"}
            {health.status === "unavailable" && "Backend API unavailable"}
          </span>
          <button
            className="retry-button"
            type="button"
            onClick={() => void checkBackend()}
            disabled={health.status === "checking"}
          >
            {health.status === "checking" ? "Checking" : "Check again"}
          </button>
        </div>
        {health.status === "unavailable" && (
          <p className="connection-error" role="status">
            {health.message}
          </p>
        )}
        {auth.status === "error" && (
          <p className="connection-error" role="status">{auth.message}</p>
        )}
        {oauthError && (
          <p className="connection-error" role="alert">{oauthError}</p>
        )}
        {authActionError && (
          <p className="connection-error" role="alert">{authActionError}</p>
        )}
      </section>

      <footer className="footer">
        <span>BUILT FOR CLEARER DEBUGGING</span>
        <ContactFeedback />
        <span>LOCAL DEVELOPMENT</span>
      </footer>
    </main>
  );
}
