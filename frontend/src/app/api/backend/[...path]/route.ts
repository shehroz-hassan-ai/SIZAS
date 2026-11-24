type RouteContext = {
  params: Promise<{ path: string[] }>;
};

const backendApiUrl = process.env.BACKEND_API_URL ?? "http://127.0.0.1:8000";
const UUID = "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}";
const MAX_PROXY_BODY_BYTES = 100_000_000;
const allowedSessionCookies = [
  "sizas_session=",
  "__Host-sizas_session=",
];

function isAllowedRoute(method: string, path: string): boolean {
  if (
    method === "GET" &&
    [
      "admin/summary",
      "admin/users",
      "admin/projects",
      "admin/tasks",
      "admin/activity",
      "admin/health",
      "assistant/conversations",
      "agent/config",
      "dashboard/summary",
      "projects",
      "agent/tasks",
    ].includes(path)
  ) {
    return true;
  }
  if (method === "GET" && new RegExp(`^admin/users/${UUID}$`).test(path)) return true;
  if (method === "POST" && ["projects", "agent/tasks"].includes(path)) return true;
  if (method === "POST" && path === "assistant/conversations") return true;
  const assistantConversation = new RegExp(
    `^assistant/conversations/${UUID}$`,
  );
  const assistantMessages = new RegExp(
    `^assistant/conversations/${UUID}/messages$`,
  );
  if (assistantMessages.test(path)) return ["GET", "POST"].includes(method);
  if (assistantConversation.test(path)) return method === "DELETE";
  if (method === "POST" && path === "projects/from-files") return true;
  if (method === "PUT" && new RegExp(`^projects/${UUID}/workspace/files$`).test(path)) {
    return true;
  }
  if (new RegExp(`^projects/${UUID}$`).test(path)) {
    return ["GET", "PATCH", "DELETE"].includes(method);
  }
  if (new RegExp(`^projects/${UUID}/workspace$`).test(path)) return method === "GET";
  if (new RegExp(`^projects/${UUID}/history(?:/${UUID})?$`).test(path)) {
    return method === "GET";
  }
  if (new RegExp(`^projects/${UUID}/index$`).test(path)) return method === "POST";
  if (new RegExp(`^projects/${UUID}/workspace/file(?:/download)?$`).test(path)) {
    return method === "GET";
  }
  if (new RegExp(`^projects/${UUID}/workspace/archive$`).test(path)) {
    return ["GET", "PUT"].includes(method);
  }
  const task = new RegExp(`^agent/tasks/${UUID}$`);
  const taskChild = new RegExp(`^agent/tasks/${UUID}/(start|steps|logs|report|changes)$`);
  const changeAction = new RegExp(
    `^agent/tasks/${UUID}/changes/${UUID}/(approve|reject)$`,
  );
  if (task.test(path)) return method === "GET";
  if (taskChild.test(path)) {
    const action = path.split("/").at(-1);
    return action === "start" ? method === "POST" : method === "GET";
  }
  return changeAction.test(path) && method === "POST";
}

function validateQuery(method: string, path: string, search: URLSearchParams): boolean {
  const allowedAdminQueries: Record<string, Set<string>> = {
    "admin/users": new Set(["search", "role", "session_status", "limit", "offset"]),
    "admin/projects": new Set(["search", "limit", "offset"]),
    "admin/tasks": new Set(["search", "status", "limit", "offset"]),
    "admin/activity": new Set(["limit", "offset"]),
  };
  const allowed =
    method === "GET" && path === "agent/tasks"
      ? new Set(["project_id", "limit"])
      : method === "GET" && /^agent\/tasks\/[^/]+\/logs$/.test(path)
        ? new Set(["limit"])
        : method === "GET" &&
            new RegExp(`^projects/${UUID}/workspace/file(?:/download)?$`).test(path)
          ? new Set(["path"])
          : method === "GET" && new RegExp(`^projects/${UUID}/history$`).test(path)
            ? new Set(["limit"])
        : method === "GET" && allowedAdminQueries[path]
          ? allowedAdminQueries[path]
          : new Set<string>();
  for (const [key, value] of search) {
    if (!allowed.has(key)) return false;
    if (key === "project_id" && !new RegExp(`^${UUID}$`).test(value)) return false;
    const maximumLimit =
      path.startsWith("admin/") || new RegExp(`^projects/${UUID}/history$`).test(path)
        ? 100
        : 200;
    if (key === "limit" && (!/^\d{1,3}$/.test(value) || Number(value) < 1 || Number(value) > maximumLimit)) {
      return false;
    }
    if (key === "offset" && (!/^\d{1,7}$/.test(value) || Number(value) > 1_000_000)) return false;
    if (key === "search" && value.length > 100) return false;
    if (key === "path" && (value.length < 1 || value.length > 1024)) return false;
    if (key === "role" && !["user", "admin"].includes(value)) return false;
    if (key === "session_status" && !["active", "inactive"].includes(value)) return false;
    if (
      key === "status" &&
      !["queued", "running", "completed", "failed", "awaiting_approval"].includes(value)
    ) return false;
  }
  return true;
}

function forwardedCookies(request: Request): string | null {
  const cookieHeader = request.headers.get("cookie");
  if (!cookieHeader) return null;
  const cookies = cookieHeader
    .split(";")
    .map((cookie) => cookie.trim())
    .filter((cookie) => allowedSessionCookies.some((name) => cookie.startsWith(name)));
  return cookies.length ? cookies.join("; ") : null;
}

async function proxyBackendRequest(request: Request, context: RouteContext): Promise<Response> {
  const { path: segments } = await context.params;
  const path = segments.join("/");
  if (!isAllowedRoute(request.method, path)) {
    return Response.json({ detail: "Not found." }, { status: 404 });
  }

  const incomingUrl = new URL(request.url);
  if (!validateQuery(request.method, path, incomingUrl.searchParams)) {
    return Response.json({ detail: "Invalid query parameters." }, { status: 400 });
  }

  const headers = new Headers();
  const cookie = forwardedCookies(request);
  if (cookie) headers.set("cookie", cookie);
  for (const name of ["origin", "x-csrf-token", "content-type", "accept"]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }

  let body: ArrayBuffer | undefined;
  if (!["GET", "HEAD"].includes(request.method)) {
    const declaredLength = request.headers.get("content-length");
    if (declaredLength && Number(declaredLength) > MAX_PROXY_BODY_BYTES) {
      return Response.json({ detail: "Request body is too large." }, { status: 413 });
    }
    if (request.body) {
      const reader = request.body.getReader();
      const chunks: Uint8Array[] = [];
      let totalBytes = 0;
      try {
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          totalBytes += value.byteLength;
          if (totalBytes > MAX_PROXY_BODY_BYTES) {
            await reader.cancel();
            return Response.json({ detail: "Request body is too large." }, { status: 413 });
          }
          chunks.push(value);
        }
      } finally {
        reader.releaseLock();
      }
      const bytes = new Uint8Array(totalBytes);
      let offset = 0;
      for (const chunk of chunks) {
        bytes.set(chunk, offset);
        offset += chunk.byteLength;
      }
      body = bytes.buffer;
    }
  }

  const upstreamUrl = new URL(`/api/v1/${path}`, backendApiUrl);
  upstreamUrl.search = incomingUrl.search;
  let upstream: Response;
  try {
    upstream = await fetch(upstreamUrl, {
      method: request.method,
      headers,
      body: body?.byteLength ? body : undefined,
      cache: "no-store",
      redirect: "manual",
    });
  } catch {
    return Response.json(
      { detail: "Backend API is unavailable. Confirm it is running and BACKEND_API_URL is correct." },
      { status: 502 },
    );
  }

  const responseHeaders = new Headers({ "cache-control": "no-store" });
  for (const name of ["content-type", "content-disposition"]) {
    const value = upstream.headers.get(name);
    if (value) responseHeaders.set(name, value);
  }
  return new Response(upstream.body, {
    status: upstream.status,
    headers: responseHeaders,
  });
}

export async function GET(request: Request, context: RouteContext) {
  return proxyBackendRequest(request, context);
}

export async function POST(request: Request, context: RouteContext) {
  return proxyBackendRequest(request, context);
}

export async function PATCH(request: Request, context: RouteContext) {
  return proxyBackendRequest(request, context);
}

export async function PUT(request: Request, context: RouteContext) {
  return proxyBackendRequest(request, context);
}

export async function DELETE(request: Request, context: RouteContext) {
  return proxyBackendRequest(request, context);
}
