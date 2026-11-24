import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "./api";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("authenticated API client", () => {
  it("fetches a CSRF token before creating an agent task", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json({ csrf_token: "csrf-value" }))
      .mockResolvedValueOnce(Response.json({
        id: "task-id",
        project_id: "project-id",
        status: "queued",
        objective: "Investigate the issue",
        plan: null,
        result_data: null,
        created_at: "2025-01-01T00:00:00Z",
        updated_at: "2025-01-01T00:00:00Z",
      }));
    vi.stubGlobal("fetch", fetchMock);

    await api.createTask({
      project_id: "project-id",
      objective: "Investigate the issue",
      approved_checks: [],
    });

    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][0]).toBe("/api/auth/csrf");
    expect(fetchMock.mock.calls[1][0]).toBe("/api/backend/agent/tasks");
    const options = fetchMock.mock.calls[1][1] as RequestInit;
    expect(options.method).toBe("POST");
    expect(new Headers(options.headers).get("x-csrf-token")).toBe("csrf-value");
    expect(JSON.parse(String(options.body))).toEqual({
      project_id: "project-id",
      objective: "Investigate the issue",
      approved_checks: [],
    });
  });

  it("posts assistant messages through the authenticated proxy with a CSRF token", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json({ csrf_token: "csrf-value" }))
      .mockResolvedValueOnce(Response.json({
        user_message: { id: "user-message", role: "user", content: "Explain this" },
        assistant_message: { id: "assistant-message", role: "assistant", content: "A response" },
        agent_task: null,
      }));
    vi.stubGlobal("fetch", fetchMock);

    const result = await api.sendAssistantMessage("conversation-id", {
      content: "Explain this",
      client_message_id: "client-message-id",
    });

    expect(result.assistant_message.content).toBe("A response");
    expect(fetchMock.mock.calls[1][0]).toBe(
      "/api/backend/assistant/conversations/conversation-id/messages",
    );
    const options = fetchMock.mock.calls[1][1] as RequestInit;
    expect(options.method).toBe("POST");
    expect(new Headers(options.headers).get("x-csrf-token")).toBe("csrf-value");
    expect(JSON.parse(String(options.body))).toEqual({
      content: "Explain this",
      client_message_id: "client-message-id",
    });
  });

  it("uploads a raw ZIP body through the authenticated proxy", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json({ csrf_token: "csrf-value" }))
      .mockResolvedValueOnce(Response.json({
        files_imported: 3,
        files_skipped: 1,
        bytes_imported: 42,
      }));
    vi.stubGlobal("fetch", fetchMock);
    const archive = new File(["zip-bytes"], "project.zip", { type: "application/zip" });

    const result = await api.uploadProjectArchive("project-id", archive);

    expect(result.files_imported).toBe(3);
    expect(fetchMock.mock.calls[1][0]).toBe(
      "/api/backend/projects/project-id/workspace/archive",
    );
    const options = fetchMock.mock.calls[1][1] as RequestInit;
    expect(options.method).toBe("PUT");
    expect(new Headers(options.headers).get("content-type")).toBe("application/zip");
    expect(options.body).toBe(archive);
  });

  it("reads project code and creates safe download URLs", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json({ path: "src/updated file.py", content: "value = 2\n" }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const file = await api.projectFile("project-id", "src/updated file.py");

    expect(file).toEqual({ path: "src/updated file.py", content: "value = 2\n" });
    expect(fetchMock.mock.calls[0][0]).toBe(
      "/api/backend/projects/project-id/workspace/file?path=src%2Fupdated+file.py",
    );
    expect(api.projectFileDownloadUrl("project-id", "src/updated file.py")).toBe(
      "/api/backend/projects/project-id/workspace/file/download?path=src%2Fupdated+file.py",
    );
    expect(api.projectArchiveDownloadUrl("project-id")).toBe(
      "/api/backend/projects/project-id/workspace/archive",
    );
  });

  it("creates projects from source files and adds files to an owned project", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json({ csrf_token: "csrf-value" }))
      .mockResolvedValueOnce(Response.json({ id: "new-project" }, { status: 201 }))
      .mockResolvedValueOnce(Response.json({ csrf_token: "csrf-value" }))
      .mockResolvedValueOnce(Response.json({ files_imported: 1, bytes_imported: 6 }));
    vi.stubGlobal("fetch", fetchMock);
    const files = [{ path: "main.py", content: "x = 1\n" }];

    const project = await api.createProjectFromFiles({ name: "Source", files });
    const added = await api.addProjectFiles("project-id", files);

    expect(project.id).toBe("new-project");
    expect(added.files_imported).toBe(1);
    expect(fetchMock.mock.calls[1][0]).toBe("/api/backend/projects/from-files");
    expect(fetchMock.mock.calls[3][0]).toBe(
      "/api/backend/projects/project-id/workspace/files",
    );
    expect(JSON.parse(String((fetchMock.mock.calls[3][1] as RequestInit).body))).toEqual({
      files,
    });
  });

  it("retrieves saved project versions without exposing their content in the history list", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json([
        {
          id: "version-id",
          task_id: "task-id",
          change_id: "change-id",
          file_path: "main.py",
          created_at: "2025-01-02T00:00:00Z",
        },
      ]))
      .mockResolvedValueOnce(Response.json({
        id: "version-id",
        task_id: "task-id",
        change_id: "change-id",
        file_path: "main.py",
        content: "value = 2\n",
        created_at: "2025-01-02T00:00:00Z",
      }));
    vi.stubGlobal("fetch", fetchMock);

    const history = await api.projectHistory("project-id");
    const version = await api.projectFileVersion("project-id", "version-id");

    expect(history).toHaveLength(1);
    expect(history[0].content).toBeUndefined();
    expect(version.content).toBe("value = 2\n");
    expect(fetchMock.mock.calls[0][0]).toBe(
      "/api/backend/projects/project-id/history?limit=50",
    );
    expect(fetchMock.mock.calls[1][0]).toBe(
      "/api/backend/projects/project-id/history/version-id",
    );
  });
});
