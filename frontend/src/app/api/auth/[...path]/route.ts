type RouteParams = {
  params: Promise<{ path: string[] }>;
};

const backendApiUrl = process.env.BACKEND_API_URL ?? "http://127.0.0.1:8000";
const safeCallbackErrorCodes = new Set([
  "identity_audience",
  "identity_claim_length",
  "identity_email",
  "identity_email_unverified",
  "identity_expiration",
  "identity_invalid_claims",
  "identity_issuer",
  "identity_nonce",
  "identity_optional_claim",
  "identity_subject",
  "identity_token_signature_or_claims",
  "missing_authorization_code",
  "oauth_not_configured",
  "oauth_transaction_unreadable",
  "provider_access_denied",
  "provider_account_selection_required",
  "provider_admin_policy_enforced",
  "provider_consent_required",
  "provider_disallowed_useragent",
  "provider_interaction_required",
  "provider_invalid_client",
  "provider_invalid_grant",
  "provider_invalid_request",
  "provider_invalid_scope",
  "provider_login_required",
  "provider_org_internal",
  "provider_redirect_uri_mismatch",
  "provider_server_error",
  "provider_temporarily_unavailable",
  "provider_unauthorized_client",
  "provider_unknown",
  "provider_unsupported_grant_type",
  "provider_unsupported_response_type",
  "state_cookie_mismatch",
  "state_transaction_missing",
  "token_exchange_invalid_client",
  "token_exchange_invalid_grant",
  "token_exchange_invalid_request",
  "token_exchange_transport_error",
  "token_exchange_unauthorized_client",
  "token_exchange_unknown",
  "token_exchange_unsupported_grant_type",
  "token_response_invalid_json",
  "token_response_missing_id_token",
]);
const backendRoutes: Record<string, { method: "GET" | "POST"; path: string }> = {
  "google/login": { method: "GET", path: "google/login" },
  "google/callback": { method: "GET", path: "google/callback" },
  me: { method: "GET", path: "me" },
  csrf: { method: "GET", path: "csrf" },
  logout: { method: "POST", path: "logout" },
};

async function proxyAuthRequest(request: Request, context: RouteParams) {
  const { path } = await context.params;
  const route = backendRoutes[path.join("/")];

  if (!route || route.method !== request.method) {
    return Response.json({ detail: "Not found." }, { status: 404 });
  }

  const headers = new Headers();
  const cookieHeader = request.headers.get("cookie");
  if (cookieHeader) {
    const authCookies = cookieHeader
      .split(";")
      .map((cookie) => cookie.trim())
      .filter((cookie) =>
        [
          "sizas_session=",
          "__Host-sizas_session=",
          "sizas_oauth_state=",
          "__Host-sizas_oauth_state=",
        ].some((name) => cookie.startsWith(name)),
      );
    if (authCookies.length > 0) headers.set("cookie", authCookies.join("; "));
  }
  for (const name of ["origin", "x-csrf-token"]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }

  const url = new URL(`${backendApiUrl}/api/v1/auth/${route.path}`);
  const incomingUrl = new URL(request.url);
  if (
    path.join("/") === "google/login" ||
    path.join("/") === "google/callback"
  ) {
    headers.set("x-sizas-oauth-origin", incomingUrl.origin);
  }
  if (path.join("/") === "google/callback") {
    for (const name of ["code", "state", "error"] as const) {
      const value = incomingUrl.searchParams.get(name);
      if (value) headers.set(`x-sizas-google-oauth-${name}`, value);
    }
  } else {
    url.search = incomingUrl.search;
  }

  let upstream: Response;
  try {
    upstream = await fetch(url, {
      method: route.method,
      headers,
      cache: "no-store",
      redirect: "manual",
    });
  } catch {
    return Response.json(
      { detail: "Authentication service is unavailable." },
      { status: 502 },
    );
  }

  const responseHeaders = new Headers({ "cache-control": "no-store" });
  for (const name of ["content-type", "location"]) {
    const value = upstream.headers.get(name);
    if (value) responseHeaders.set(name, value);
  }
  for (const cookie of upstream.headers.getSetCookie()) {
    responseHeaders.append("set-cookie", cookie);
  }

  if (path.join("/") === "google/callback" && upstream.status === 303) {
    responseHeaders.set("location", "/dashboard");
    return new Response(null, { status: 303, headers: responseHeaders });
  }

  if (
    upstream.status >= 400 &&
    (path.join("/") === "google/login" || path.join("/") === "google/callback")
  ) {
    const authError =
      path.join("/") === "google/login"
        ? "google_signin_unavailable"
        : "google_signin_failed";
    const reason = upstream.headers.get("x-sizas-auth-error");
    const safeReason =
      reason && safeCallbackErrorCodes.has(reason) ? `&auth_reason=${reason}` : "";
    responseHeaders.set("location", `/?auth_error=${authError}${safeReason}`);
    return new Response(null, { status: 303, headers: responseHeaders });
  }

  return new Response(upstream.body, {
    status: upstream.status,
    headers: responseHeaders,
  });
}

export async function GET(request: Request, context: RouteParams) {
  return proxyAuthRequest(request, context);
}

export async function POST(request: Request, context: RouteParams) {
  return proxyAuthRequest(request, context);
}
