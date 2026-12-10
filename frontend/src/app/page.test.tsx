import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup } from "@testing-library/react";

import ThemeProvider from "@/components/ThemeProvider";

import Home from "./page";

function renderHome() {
  return render(
    <ThemeProvider>
      <Home />
    </ThemeProvider>,
  );
}

describe("studio health status", () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    window.history.replaceState(null, "", "/");
  });

  beforeEach(() => {
    vi.stubGlobal("fetch", vi.fn());
  });

  it("shows a connected status when the backend responds successfully", async () => {
    vi.mocked(fetch).mockImplementation((input) =>
      Promise.resolve(
        String(input) === "/api/auth/me"
          ? new Response(null, { status: 401 })
          : new Response(JSON.stringify({ status: "ok" }), { status: 200 }),
      ),
    );

    renderHome();

    expect(await screen.findByText("Backend API connected")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Sign in with Google" })).toHaveAttribute(
      "type",
      "submit",
    );
  });

  it("shows the backend error and allows retrying when the API is unavailable", async () => {
    const healthResponses = [
      new Response(
          JSON.stringify({ status: "unavailable", detail: "Backend is offline." }),
          { status: 502 },
        ),
      new Response(JSON.stringify({ status: "ok" }), { status: 200 }),
    ];
    vi.mocked(fetch).mockImplementation((input) =>
      Promise.resolve(
        String(input) === "/api/auth/me"
          ? new Response(null, { status: 401 })
          : healthResponses.shift() ?? new Response(JSON.stringify({ status: "ok" }), { status: 200 }),
      ),
    );

    renderHome();

    expect(await screen.findByText("Backend is offline.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Check again" }));

    await waitFor(() => {
      expect(screen.getByText("Backend API connected")).toBeInTheDocument();
    });
  });

  it("shows a safe message when the Google OAuth proxy returns to the landing page", async () => {
    window.history.replaceState(null, "", "/?auth_error=google_signin_unavailable");
    vi.mocked(fetch).mockImplementation((input) =>
      Promise.resolve(
        String(input) === "/api/auth/me"
          ? new Response(null, { status: 401 })
          : Response.json({ status: "ok" }),
      ),
    );

    renderHome();

    expect(
      await screen.findByText("Google sign-in is currently unavailable. Please try again later."),
    ).toHaveAttribute("role", "alert");
    expect(window.location.search).toBe("");
  });

  it("shows safe callback diagnosis without retaining it in the URL", async () => {
    window.history.replaceState(
      null,
      "",
      "/?auth_error=google_signin_failed&auth_reason=token_exchange_invalid_grant",
    );
    vi.mocked(fetch).mockImplementation((input) =>
      Promise.resolve(
        String(input) === "/api/auth/me"
          ? new Response(null, { status: 401 })
          : Response.json({ status: "ok" }),
      ),
    );

    renderHome();

    expect(
      await screen.findByText(
        "Google sign-in could not be completed. Please try again. Google rejected the authorization code; it may be expired, reused, or have a callback/PKCE mismatch.",
      ),
    ).toHaveAttribute("role", "alert");
    expect(window.location.search).toBe("");
  });

  it("explains Google identity-token verification failures", async () => {
    window.history.replaceState(
      null,
      "",
      "/?auth_error=google_signin_failed&auth_reason=identity_token_signature_or_claims",
    );
    vi.mocked(fetch).mockImplementation((input) =>
      Promise.resolve(
        String(input) === "/api/auth/me"
          ? new Response(null, { status: 401 })
          : Response.json({ status: "ok" }),
      ),
    );

    renderHome();

    expect(
      await screen.findByText(
        "Google sign-in could not be completed. Please try again. Google's identity token could not be verified. Check that the configured OAuth client matches the sign-in app.",
      ),
    ).toHaveAttribute("role", "alert");
  });

  it("uses a CSRF-protected logout request for an authenticated user", async () => {
    vi.mocked(fetch).mockImplementation((input) => {
      switch (String(input)) {
        case "/api/health":
          return Promise.resolve(Response.json({ status: "ok" }));
        case "/api/auth/me":
          return Promise.resolve(Response.json({
            id: "user-id",
            email: "person@example.com",
            full_name: "SIZAS User",
            profile_image: null,
          }));
        case "/api/auth/csrf":
          return Promise.resolve(Response.json({ csrf_token: "logout-csrf" }));
        case "/api/auth/logout":
          return Promise.resolve(Response.json({ status: "ok" }));
        default:
          return Promise.reject(new Error("Unexpected request"));
      }
    });

    renderHome();

    fireEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("button", { name: "Sign in with Google" })).toBeInTheDocument();

    const logoutCall = vi.mocked(fetch).mock.calls.find(
      ([input]) => String(input) === "/api/auth/logout",
    );
    expect(logoutCall).toBeDefined();
    expect(new Headers(logoutCall?.[1]?.headers).get("x-csrf-token")).toBe("logout-csrf");
    expect(logoutCall?.[1]?.method).toBe("POST");
  });
});
