import { afterEach, describe, expect, it, vi } from "vitest";

import { DELETE, GET, POST, PUT } from "./route";

const routeContext = (path: string[]) => ({
  params: Promise.resolve({ path }),
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("authenticated backend proxy", () => {
  it("forwards ZIP imports with only the session cookie and security headers", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json({ files_imported: 2, files_skipped: 0, bytes_imported: 12 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const response = await PUT(
      new Request(
        "http://localhost:3000/api/backend/projects/123e4567-e89b-12d3-a456-426614174000/workspace/archive",
        {
          method: "PUT",
          headers: {
            cookie: "theme=dark; sizas_session=session-secret",
            origin: "http://localhost:3000",
            "x-csrf-token": "csrf-value",
            "content-type": "application/zip",
          },
          body: new Uint8Array([1, 2, 3]),
        },
      ),
      routeContext(["projects", "123e4567-e89b-12d3-a456-426614174000", "workspace", "archive"]),
    );

    const [url, options] = fetchMock.mock.calls[0] as [URL, RequestInit];
    const headers = new Headers(options.headers);
    expect(response.status).toBe(200);
    expect(url.toString()).toContain("/api/v1/projects/123e4567-e89b-12d3-a456-426614174000/workspace/archive");
    expect(headers.get("cookie")).toBe("sizas_session=session-secret");
    expect(headers.get("origin")).toBe("http://localhost:3000");
    expect(headers.get("x-csrf-token")).toBe("csrf-value");
    expect(headers.get("content-type")).toBe("application/zip");
    expect(Array.from(new Uint8Array(options.body as ArrayBuffer))).toEqual([1, 2, 3]);
  });

  it("allows owner-scoped archive downloads and forwards attachment headers", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response("archive-bytes", {
        headers: {
          "content-type": "application/zip",
          "content-disposition": "attachment; filename=project.zip",
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const response = await GET(
      new Request(
        "http://localhost:3000/api/backend/projects/123e4567-e89b-12d3-a456-426614174000/workspace/archive",
        { headers: { cookie: "sizas_session=session-secret" } },
      ),
      routeContext([
        "projects",
        "123e4567-e89b-12d3-a456-426614174000",
        "workspace",
        "archive",
      ]),
    );

    expect(response.status).toBe(200);
    expect(response.headers.get("content-disposition")).toBe(
      "attachment; filename=project.zip",
    );
    expect(await response.text()).toBe("archive-bytes");
    const [url] = fetchMock.mock.calls[0] as [URL, RequestInit];
    expect(url.toString()).toContain(
      "/api/v1/projects/123e4567-e89b-12d3-a456-426614174000/workspace/archive",
    );
  });

  it("allows project file creation and owner-scoped workspace additions", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json({ id: "project-id" }, { status: 201 }))
      .mockResolvedValueOnce(Response.json({ files_imported: 1, bytes_imported: 7 }));
    vi.stubGlobal("fetch", fetchMock);
    const projectId = "123e4567-e89b-12d3-a456-426614174000";
    const created = await POST(
      new Request("http://localhost:3000/api/backend/projects/from-files", {
        method: "POST",
        headers: {
          cookie: "sizas_session=session-secret",
          origin: "http://localhost:3000",
          "x-csrf-token": "csrf-value",
          "content-type": "application/json",
        },
        body: JSON.stringify({ name: "Source", files: [{ path: "main.py", content: "x = 1\n" }] }),
      }),
      routeContext(["projects", "from-files"]),
    );
    const added = await PUT(
      new Request(
        `http://localhost:3000/api/backend/projects/${projectId}/workspace/files`,
        {
          method: "PUT",
          headers: {
            cookie: "sizas_session=session-secret",
            origin: "http://localhost:3000",
            "x-csrf-token": "csrf-value",
            "content-type": "application/json",
          },
          body: JSON.stringify({ files: [{ path: "extra.py", content: "x = 2\n" }] }),
        },
      ),
      routeContext(["projects", projectId, "workspace", "files"]),
    );

    expect(created.status).toBe(201);
    expect(added.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[0][0])).toContain("/api/v1/projects/from-files");
    expect(String(fetchMock.mock.calls[1][0])).toContain(
      `/api/v1/projects/${projectId}/workspace/files`,
    );
  });

  it("allows only scoped project-history routes and bounded history queries", async () => {
    const fetchMock = vi.fn().mockResolvedValue(Response.json([]));
    vi.stubGlobal("fetch", fetchMock);
    const projectId = "123e4567-e89b-12d3-a456-426614174000";
    const history = await GET(
      new Request(
        `http://localhost:3000/api/backend/projects/${projectId}/history?limit=20`,
      ),
      routeContext(["projects", projectId, "history"]),
    );
    const invalidLimit = await GET(
      new Request(
        `http://localhost:3000/api/backend/projects/${projectId}/history?limit=101`,
      ),
      routeContext(["projects", projectId, "history"]),
    );

    expect(history.status).toBe(200);
    expect(invalidLimit.status).toBe(400);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0][0])).toContain("/history?limit=20");
  });

  it("allows project file reads and downloads through the protected proxy", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(
        Response.json({ path: "src/updated.py", content: "value = 2\n" }),
      )
      .mockResolvedValueOnce(
        new Response("value = 2\n", {
          headers: {
            "content-type": "text/plain; charset=utf-8",
            "content-disposition": "attachment; filename*=UTF-8''updated.py",
          },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const projectPath = [
      "projects",
      "123e4567-e89b-12d3-a456-426614174000",
      "workspace",
      "file",
    ];
    const viewed = await GET(
      new Request(
        "http://localhost:3000/api/backend/projects/123e4567-e89b-12d3-a456-426614174000/workspace/file?path=src%2Fupdated.py",
        { headers: { cookie: "sizas_session=session-secret" } },
      ),
      routeContext(projectPath),
    );
    const downloaded = await GET(
      new Request(
        "http://localhost:3000/api/backend/projects/123e4567-e89b-12d3-a456-426614174000/workspace/file/download?path=src%2Fupdated.py",
        { headers: { cookie: "sizas_session=session-secret" } },
      ),
      routeContext([...projectPath, "download"]),
    );

    expect(await viewed.json()).toEqual({
      path: "src/updated.py",
      content: "value = 2\n",
    });
    expect(downloaded.status).toBe(200);
    expect(downloaded.headers.get("content-disposition")).toContain("updated.py");
    expect(await downloaded.text()).toBe("value = 2\n");
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[0][0])).toContain("path=src%2Fupdated.py");
    expect(String(fetchMock.mock.calls[1][0])).toContain("path=src%2Fupdated.py");
  });

  it("rejects unapproved routes and query parameters without contacting the backend", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const invalidPath = await GET(
      new Request("http://localhost:3000/api/backend/admin/anything"),
      routeContext(["admin", "anything"]),
    );
    const invalidQuery = await GET(
      new Request("http://localhost:3000/api/backend/agent/tasks?user_id=other"),
      routeContext(["agent", "tasks"]),
    );

    expect(invalidPath.status).toBe(404);
    expect(invalidQuery.status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("allows authenticated project-index requests", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json({
        files_seen: 1,
        files_indexed: 1,
        files_unchanged: 0,
        files_skipped: 0,
        chunks_indexed: 2,
        chunks_removed: 0,
        embedding_model: "mock-hash-embedding-v1",
        vector_storage: "postgresql-bytea-exact-cosine",
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const response = await POST(
      new Request(
        "http://localhost:3000/api/backend/projects/123e4567-e89b-12d3-a456-426614174000/index",
        {
          method: "POST",
          headers: {
            cookie: "sizas_session=session-secret",
            origin: "http://localhost:3000",
            "x-csrf-token": "csrf-value",
          },
        },
      ),
      routeContext(["projects", "123e4567-e89b-12d3-a456-426614174000", "index"]),
    );

    expect(response.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledOnce();
    const [, options] = fetchMock.mock.calls[0] as [URL, RequestInit];
    expect(new Headers(options.headers).get("x-csrf-token")).toBe("csrf-value");
  });

  it("allows only authenticated assistant conversation and message routes", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json([{ id: "conversation-id" }]))
      .mockResolvedValueOnce(Response.json({ id: "message-id" }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    vi.stubGlobal("fetch", fetchMock);
    const conversationId = "123e4567-e89b-12d3-a456-426614174000";

    const conversations = await GET(
      new Request("http://localhost:3000/api/backend/assistant/conversations"),
      routeContext(["assistant", "conversations"]),
    );
    const messages = await POST(
      new Request(
        `http://localhost:3000/api/backend/assistant/conversations/${conversationId}/messages`,
        {
          method: "POST",
          headers: {
            cookie: "sizas_session=session-secret",
            origin: "http://localhost:3000",
            "x-csrf-token": "csrf-value",
            "content-type": "application/json",
          },
          body: JSON.stringify({ content: "Explain this project" }),
        },
      ),
      routeContext(["assistant", "conversations", conversationId, "messages"]),
    );
    const cleared = await DELETE(
      new Request(
        `http://localhost:3000/api/backend/assistant/conversations/${conversationId}`,
        { method: "DELETE", headers: { cookie: "sizas_session=session-secret" } },
      ),
      routeContext(["assistant", "conversations", conversationId]),
    );
    const invalidId = await GET(
      new Request("http://localhost:3000/api/backend/assistant/conversations/not-a-uuid/messages"),
      routeContext(["assistant", "conversations", "not-a-uuid", "messages"]),
    );

    expect(conversations.status).toBe(200);
    expect(messages.status).toBe(200);
    expect(cleared.status).toBe(204);
    expect(invalidId.status).toBe(404);
    expect(fetchMock).toHaveBeenCalledTimes(3);
    const [, options] = fetchMock.mock.calls[1] as [URL, RequestInit];
    expect(new Headers(options.headers).get("cookie")).toBe("sizas_session=session-secret");
    expect(new Headers(options.headers).get("x-csrf-token")).toBe("csrf-value");
  });

  it("allows only the administrator read routes and validates their queries", async () => {
    const fetchMock = vi.fn().mockResolvedValue(Response.json({ total_users: 3 }));
    vi.stubGlobal("fetch", fetchMock);
    const summary = await GET(
      new Request("http://localhost:3000/api/backend/admin/summary", {
        headers: { cookie: "sizas_session=session-secret" },
      }),
      routeContext(["admin", "summary"]),
    );
    const users = await GET(
      new Request(
        "http://localhost:3000/api/backend/admin/users?role=admin&session_status=active&limit=25&offset=0",
        { headers: { cookie: "sizas_session=session-secret" } },
      ),
      routeContext(["admin", "users"]),
    );
    const invalid = await GET(
      new Request("http://localhost:3000/api/backend/admin/tasks?status=unknown"),
      routeContext(["admin", "tasks"]),
    );
    const invalidLimit = await GET(
      new Request("http://localhost:3000/api/backend/admin/users?limit=101"),
      routeContext(["admin", "users"]),
    );

    expect(summary.status).toBe(200);
    expect(users.status).toBe(200);
    expect(invalid.status).toBe(400);
    expect(invalidLimit.status).toBe(400);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    const [, options] = fetchMock.mock.calls[1] as [URL, RequestInit];
    expect(new Headers(options.headers).get("cookie")).toBe("sizas_session=session-secret");
  });
});
