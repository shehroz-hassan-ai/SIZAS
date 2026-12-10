import { afterEach, describe, expect, it, vi } from "vitest";

import { GET, POST } from "./route";

const routeContext = (path: string[]) => ({
  params: Promise.resolve({ path }),
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("same-origin authentication proxy", () => {
  it("forwards the Google redirect and only SIZAS auth cookies", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(null, {
        status: 302,
        headers: {
          location: "https://accounts.google.com/o/oauth2/v2/auth",
          "set-cookie": "sizas_oauth_state=state; HttpOnly; SameSite=Lax",
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const request = new Request("http://localhost:3000/api/auth/google/login", {
      headers: {
        cookie: "theme=dark; sizas_session=session-secret",
        origin: "http://localhost:3000",
      },
    });

    const response = await GET(request, routeContext(["google", "login"]));
    const upstreamHeaders = fetchMock.mock.calls[0][1].headers as Headers;

    expect(response.status).toBe(302);
    expect(response.headers.get("location")).toBe(
      "https://accounts.google.com/o/oauth2/v2/auth",
    );
    expect(response.headers.getSetCookie()).toEqual([
      "sizas_oauth_state=state; HttpOnly; SameSite=Lax",
    ]);
    expect(upstreamHeaders.get("cookie")).toBe("sizas_session=session-secret");
    expect(upstreamHeaders.get("origin")).toBe("http://localhost:3000");
    expect(upstreamHeaders.get("x-sizas-oauth-origin")).toBe(
      "http://localhost:3000",
    );
  });

  it("keeps OAuth callback values out of the internal request URL", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json(
        { detail: "Google could not complete sign-in." },
        {
          status: 502,
          headers: { "x-sizas-auth-error": "token_exchange_invalid_grant" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET(
      new Request(
        "http://localhost:3000/api/auth/google/callback?code=one-time-code&state=oauth-state",
        { headers: { cookie: "sizas_oauth_state=oauth-state" } },
      ),
      routeContext(["google", "callback"]),
    );
    const [url, init] = fetchMock.mock.calls[0] as [URL, RequestInit];
    const upstreamHeaders = new Headers(init.headers);

    expect(new URL(url.toString()).search).toBe("");
    expect(upstreamHeaders.get("x-sizas-google-oauth-code")).toBe("one-time-code");
    expect(upstreamHeaders.get("x-sizas-google-oauth-state")).toBe("oauth-state");
    expect(upstreamHeaders.get("x-sizas-oauth-origin")).toBe(
      "http://localhost:3000",
    );
    expect(response.headers.get("location")).toBe(
      "/?auth_error=google_signin_failed&auth_reason=token_exchange_invalid_grant",
    );
  });

  it("forwards CSRF headers for logout and rejects unknown proxy paths", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json({ status: "ok" }, { status: 200 }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const logout = await POST(
      new Request("http://localhost:3000/api/auth/logout", {
        method: "POST",
        headers: {
          cookie: "__Host-sizas_session=session-secret; analytics=ignored",
          origin: "https://studio.example",
          "x-csrf-token": "csrf-token",
        },
      }),
      routeContext(["logout"]),
    );
    const upstreamHeaders = fetchMock.mock.calls[0][1].headers as Headers;

    expect(logout.status).toBe(200);
    expect(upstreamHeaders.get("cookie")).toBe(
      "__Host-sizas_session=session-secret",
    );
    expect(upstreamHeaders.get("x-csrf-token")).toBe("csrf-token");
    expect(upstreamHeaders.get("origin")).toBe("https://studio.example");

    const notFound = await GET(
      new Request("http://localhost:3000/api/auth/unmapped"),
      routeContext(["unmapped"]),
    );
    expect(notFound.status).toBe(404);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("returns OAuth errors to the landing page without exposing upstream details", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json(
        { detail: "Google authentication is not configured." },
        {
          status: 503,
          headers: { "set-cookie": "sizas_oauth_state=; Max-Age=0; Path=/" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET(
      new Request("http://localhost:3000/api/auth/google/login"),
      routeContext(["google", "login"]),
    );

    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe(
      "/?auth_error=google_signin_unavailable",
    );
    expect(response.headers.getSetCookie()).toEqual([
      "sizas_oauth_state=; Max-Age=0; Path=/",
    ]);
  });

  it("forwards only allowlisted callback diagnostics to the landing page", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        Response.json(
          { detail: "Google could not complete sign-in." },
          {
            status: 502,
            headers: {
              "x-sizas-auth-error": "token_exchange_invalid_grant",
            },
          },
        ),
      ),
    );

    const response = await GET(
      new Request("http://localhost:3000/api/auth/google/callback"),
      routeContext(["google", "callback"]),
    );

    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe(
      "/?auth_error=google_signin_failed&auth_reason=token_exchange_invalid_grant",
    );
    expect(response.headers.get("x-sizas-auth-error")).toBeNull();
  });

  it("does not forward unrecognized callback diagnostic values", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        Response.json(
          { detail: "Google could not complete sign-in." },
          {
            status: 502,
            headers: {
              "x-sizas-auth-error": "secret-and-untrusted-provider-content",
            },
          },
        ),
      ),
    );

    const response = await GET(
      new Request("http://localhost:3000/api/auth/google/callback"),
      routeContext(["google", "callback"]),
    );

    expect(response.headers.get("location")).toBe(
      "/?auth_error=google_signin_failed",
    );
  });

  it("preserves successful OAuth redirects", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(null, {
          status: 302,
          headers: { location: "https://accounts.google.com/" },
        }),
      ),
    );

    const response = await GET(
      new Request("http://localhost:3000/api/auth/google/login"),
      routeContext(["google", "login"]),
    );

    expect(response.status).toBe(302);
    expect(response.headers.get("location")).toBe("https://accounts.google.com/");
  });

  it("opens the dashboard after a successful backend callback and keeps session cookies", async () => {
    const headers = new Headers({ location: "http://localhost:3000" });
    headers.append(
      "set-cookie",
      "__Host-sizas_session=session-cookie; HttpOnly; Secure; SameSite=Lax; Path=/",
    );
    headers.append(
      "set-cookie",
      "__Host-sizas_oauth_state=; Max-Age=0; Secure; HttpOnly; SameSite=Lax; Path=/",
    );
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(null, {
          status: 303,
          headers,
        }),
      ),
    );

    const response = await GET(
      new Request("http://localhost:3000/api/auth/google/callback"),
      routeContext(["google", "callback"]),
    );

    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toBe("/dashboard");
    expect(response.headers.getSetCookie()).toEqual([
      "__Host-sizas_session=session-cookie; HttpOnly; Secure; SameSite=Lax; Path=/",
      "__Host-sizas_oauth_state=; Max-Age=0; Secure; HttpOnly; SameSite=Lax; Path=/",
    ]);
  });
});
