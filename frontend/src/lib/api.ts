export type CurrentUser = {
  id: string;
  email: string;
  full_name: string | null;
  profile_image: string | null;
  role: "user" | "admin";
};

export type Project = {
  id: string;
  name: string;
  description: string | null;
  created_at: string;
  updated_at: string;
};

export type ProjectWorkspace = {
  file_count: number;
  sample_files: string[];
  truncated: boolean;
  max_archive_bytes: number;
  max_file_bytes: number;
};

export type ProjectWorkspaceFile = {
  path: string;
  content: string;
};

export type ProjectFileVersion = {
  id: string;
  task_id: string;
  change_id: string;
  file_path: string;
  created_at: string;
  content?: string | null;
};

export type ProjectIndexResult = {
  files_seen: number;
  files_indexed: number;
  files_unchanged: number;
  files_skipped: number;
  chunks_indexed: number;
  chunks_removed: number;
  embedding_model: string;
  vector_storage: string;
};

export type WorkspaceImportResult = {
  files_imported: number;
  files_skipped: number;
  bytes_imported: number;
};

export type ProjectFileInput = {
  path: string;
  content: string;
};

export type AgentTaskStatus =
  | "queued"
  | "running"
  | "awaiting_approval"
  | "completed"
  | "failed"
  | string;

export type AgentTask = {
  id: string;
  project_id: string;
  status: AgentTaskStatus;
  objective: string;
  plan: { title?: string; steps?: string[] } | null;
  result_data: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
};

export type AgentStep = {
  id: string;
  sequence: number;
  step_type: string;
  status: string;
  input_data: Record<string, unknown> | null;
  output_data: Record<string, unknown> | null;
  started_at: string | null;
  completed_at: string | null;
};

export type ExecutionLog = {
  id: string;
  level: string;
  message: string;
  created_at: string;
};

export type CodeChange = {
  id: string;
  file_path: string;
  diff: string;
  status: string;
  created_at: string;
};

export type TaskReport = {
  id: string;
  summary: string;
  report_data: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
};

export type RecentTask = {
  id: string;
  project_id: string;
  project_name: string;
  title: string;
  status: AgentTaskStatus;
  updated_at: string;
};

export type DashboardSummary = {
  total_projects: number;
  total_tasks: number;
  completed_tasks: number;
  failed_tasks: number;
  running_tasks: number;
  awaiting_approval_tasks: number;
  queued_tasks: number;
  recent_tasks: RecentTask[];
};

export type AdminSummary = {
  total_users: number;
  total_admins: number;
  total_projects: number;
  total_tasks: number;
  completed_tasks: number;
  failed_tasks: number;
  running_tasks: number;
  awaiting_approval_tasks: number;
  queued_tasks: number;
};

export type AdminUser = {
  id: string;
  email: string;
  full_name: string | null;
  role: "user" | "admin";
  created_at: string;
  last_login: string;
  session_status: "active" | "inactive";
  project_count: number;
  total_tasks: number;
  completed_tasks: number;
  failed_tasks: number;
  running_tasks: number;
  queued_tasks: number;
  awaiting_approval_tasks: number;
};

export type AdminProject = {
  id: string;
  name: string;
  owner_name: string | null;
  owner_email: string;
  created_at: string;
  task_count: number;
  current_activity: string;
};

export type AdminTask = {
  id: string;
  title: string;
  project_id: string;
  project_name: string;
  owner_name: string | null;
  owner_email: string;
  status: AgentTaskStatus;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  approval_status: string;
};

export type AdminActivity = {
  id: string;
  event_type: string;
  actor_name: string | null;
  actor_email: string | null;
  timestamp: string;
  target_type: string | null;
  target_id: string | null;
  result: string;
};

export type AdminHealth = {
  api: string;
  database: string;
  agent_execution: string;
  total_users: number | null;
  total_projects: number | null;
  total_tasks: number | null;
};

export type AdminPage<T> = {
  items: T[];
  total: number;
  limit: number;
  offset: number;
};

export type AdminUserFilters = {
  search?: string;
  role?: "user" | "admin" | "all";
  sessionStatus?: "active" | "inactive" | "all";
  limit?: number;
  offset?: number;
};

export type AdminTaskFilters = {
  search?: string;
  status?: "queued" | "running" | "completed" | "failed" | "awaiting_approval" | "all";
  limit?: number;
  offset?: number;
};

export type AgentConfiguration = {
  max_iterations: number;
  max_tool_calls: number;
  tool_timeout_seconds: number;
  max_input_chars: number;
  max_output_chars: number;
  max_file_bytes: number;
  max_files: number;
  workspace_scope: string;
  embedding_model: string;
  vector_storage: string;
  rag_chunk_chars: number;
  rag_top_k: number;
  rag_max_chunks: number;
  approved_checks: string[];
};

export type AssistantConversation = {
  id: string;
  project_id: string | null;
  title: string;
  created_at: string;
  updated_at: string;
};

export type AssistantMessage = {
  id: string;
  role: "user" | "assistant";
  content: string;
  message_metadata: Record<string, unknown> | null;
  created_at: string;
};

export type AssistantTaskLink = {
  id: string;
  project_id: string;
  status: AgentTaskStatus;
  objective: string;
};

export type AssistantMessageResult = {
  user_message: AssistantMessage;
  assistant_message: AssistantMessage;
  agent_task: AssistantTaskLink | null;
};

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function responseMessage(payload: unknown, fallback: string): string {
  if (typeof payload === "object" && payload !== null && "detail" in payload) {
    const detail = payload.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      const messages = detail
        .map((item) =>
          typeof item === "object" && item !== null && "msg" in item
            ? String(item.msg)
            : "",
        )
        .filter(Boolean);
      if (messages.length) return messages.join(" ");
    }
  }
  return fallback;
}

async function readJson(response: Response): Promise<unknown> {
  if (response.status === 204) return undefined;
  const text = await response.text();
  if (!text) return undefined;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    throw new ApiError("The server returned an invalid response.", response.status);
  }
}

async function csrfToken(): Promise<string> {
  const response = await fetch("/api/auth/csrf", {
    cache: "no-store",
    credentials: "same-origin",
  });
  const payload = await readJson(response);
  if (!response.ok) {
    throw new ApiError(
      responseMessage(payload, "Unable to prepare a secure request."),
      response.status,
    );
  }
  if (
    typeof payload !== "object" ||
    payload === null ||
    !("csrf_token" in payload) ||
    typeof payload.csrf_token !== "string"
  ) {
    throw new ApiError("The server did not return a CSRF token.", response.status);
  }
  return payload.csrf_token;
}

async function request<T>(
  path: string,
  options: { method?: string; body?: unknown } = {},
): Promise<T> {
  const method = options.method ?? "GET";
  const headers = new Headers({ accept: "application/json" });
  let body: string | undefined;
  if (options.body !== undefined) {
    headers.set("content-type", "application/json");
    body = JSON.stringify(options.body);
  }
  if (!["GET", "HEAD", "OPTIONS"].includes(method)) {
    headers.set("x-csrf-token", await csrfToken());
  }

  let response: Response;
  try {
    response = await fetch(`/api/backend${path}`, {
      method,
      headers,
      body,
      cache: "no-store",
      credentials: "same-origin",
    });
  } catch {
    throw new ApiError("The SIZAS API could not be reached. Retry the request.", 0);
  }

  const payload = await readJson(response);
  if (!response.ok) {
    throw new ApiError(
      responseMessage(payload, `The request failed (${response.status}).`),
      response.status,
    );
  }
  return payload as T;
}

function queryString(values: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const encoded = search.toString();
  return encoded ? `?${encoded}` : "";
}

async function uploadArchive(projectId: string, file: File): Promise<WorkspaceImportResult> {
  const headers = new Headers({
    accept: "application/json",
    "content-type": "application/zip",
    "x-csrf-token": await csrfToken(),
  });
  let response: Response;
  try {
    response = await fetch(
      `/api/backend/projects/${encodeURIComponent(projectId)}/workspace/archive`,
      {
        method: "PUT",
        headers,
        body: file,
        cache: "no-store",
        credentials: "same-origin",
      },
    );
  } catch {
    throw new ApiError("The SIZAS API could not be reached. Retry the upload.", 0);
  }
  const payload = await readJson(response);
  if (!response.ok) {
    throw new ApiError(
      responseMessage(payload, `The upload failed (${response.status}).`),
      response.status,
    );
  }
  return payload as WorkspaceImportResult;
}

export const api = {
  dashboard: () => request<DashboardSummary>("/dashboard/summary"),
  adminSummary: () => request<AdminSummary>("/admin/summary"),
  adminUsers: (filters: AdminUserFilters = {}) =>
    request<AdminPage<AdminUser>>(
      `/admin/users${queryString({
        search: filters.search,
        role: filters.role === "all" ? undefined : filters.role,
        session_status:
          filters.sessionStatus === "all" ? undefined : filters.sessionStatus,
        limit: filters.limit,
        offset: filters.offset,
      })}`,
    ),
  adminUser: (userId: string) =>
    request<AdminUser>(`/admin/users/${encodeURIComponent(userId)}`),
  adminProjects: (filters: { search?: string; limit?: number; offset?: number } = {}) =>
    request<AdminPage<AdminProject>>(
      `/admin/projects${queryString(filters)}`,
    ),
  adminTasks: (filters: AdminTaskFilters = {}) =>
    request<AdminPage<AdminTask>>(
      `/admin/tasks${queryString({
        search: filters.search,
        status: filters.status === "all" ? undefined : filters.status,
        limit: filters.limit,
        offset: filters.offset,
      })}`,
    ),
  adminActivity: (filters: { limit?: number; offset?: number } = {}) =>
    request<AdminPage<AdminActivity>>(`/admin/activity${queryString(filters)}`),
  adminHealth: () => request<AdminHealth>("/admin/health"),
  projects: () => request<Project[]>("/projects"),
  project: (projectId: string) =>
    request<Project>(`/projects/${encodeURIComponent(projectId)}`),
  projectWorkspace: (projectId: string) =>
    request<ProjectWorkspace>(
      `/projects/${encodeURIComponent(projectId)}/workspace`,
    ),
  projectFile: (projectId: string, filePath: string) =>
    request<ProjectWorkspaceFile>(
      `/projects/${encodeURIComponent(projectId)}/workspace/file${queryString({
        path: filePath,
      })}`,
    ),
  projectFileDownloadUrl: (projectId: string, filePath: string) =>
    `/api/backend/projects/${encodeURIComponent(projectId)}/workspace/file/download${queryString({
      path: filePath,
    })}`,
  projectHistory: (projectId: string, limit = 50) =>
    request<ProjectFileVersion[]>(
      `/projects/${encodeURIComponent(projectId)}/history${queryString({ limit })}`,
    ),
  projectFileVersion: (projectId: string, versionId: string) =>
    request<ProjectFileVersion>(
      `/projects/${encodeURIComponent(projectId)}/history/${encodeURIComponent(versionId)}`,
    ),
  projectArchiveDownloadUrl: (projectId: string) =>
    `/api/backend/projects/${encodeURIComponent(projectId)}/workspace/archive`,
  indexProject: (projectId: string) =>
    request<ProjectIndexResult>(
      `/projects/${encodeURIComponent(projectId)}/index`,
      { method: "POST" },
    ),
  uploadProjectArchive: uploadArchive,
  createProject: (input: { name: string; description?: string }) =>
    request<Project>("/projects", { method: "POST", body: input }),
  createProjectFromFiles: (input: {
    name: string;
    description?: string;
    files: ProjectFileInput[];
  }) => request<Project>("/projects/from-files", { method: "POST", body: input }),
  addProjectFiles: (projectId: string, files: ProjectFileInput[]) =>
    request<WorkspaceImportResult>(
      `/projects/${encodeURIComponent(projectId)}/workspace/files`,
      { method: "PUT", body: { files } },
    ),
  updateProject: (
    projectId: string,
    input: { name?: string; description?: string | null },
  ) =>
    request<Project>(`/projects/${encodeURIComponent(projectId)}`, {
      method: "PATCH",
      body: input,
    }),
  deleteProject: (projectId: string) =>
    request<void>(`/projects/${encodeURIComponent(projectId)}`, {
      method: "DELETE",
    }),
  tasks: (projectId?: string, limit = 100) => {
    const query = new URLSearchParams({ limit: String(limit) });
    if (projectId) query.set("project_id", projectId);
    return request<AgentTask[]>(`/agent/tasks?${query.toString()}`);
  },
  task: (taskId: string) =>
    request<AgentTask>(`/agent/tasks/${encodeURIComponent(taskId)}`),
  createTask: (input: {
    project_id: string;
    objective: string;
    approved_checks: string[];
  }) => request<AgentTask>("/agent/tasks", { method: "POST", body: input }),
  startTask: (taskId: string) =>
    request<AgentTask>(`/agent/tasks/${encodeURIComponent(taskId)}/start`, {
      method: "POST",
    }),
  steps: (taskId: string) =>
    request<AgentStep[]>(`/agent/tasks/${encodeURIComponent(taskId)}/steps`),
  logs: (taskId: string, limit = 100) =>
    request<ExecutionLog[]>(
      `/agent/tasks/${encodeURIComponent(taskId)}/logs?limit=${limit}`,
    ),
  report: (taskId: string) =>
    request<TaskReport>(`/agent/tasks/${encodeURIComponent(taskId)}/report`),
  changes: (taskId: string) =>
    request<CodeChange[]>(`/agent/tasks/${encodeURIComponent(taskId)}/changes`),
  approveChange: (taskId: string, changeId: string) =>
    request<{ id: string; status: string; backup_path: string | null }>(
      `/agent/tasks/${encodeURIComponent(taskId)}/changes/${encodeURIComponent(changeId)}/approve`,
      { method: "POST" },
    ),
  rejectChange: (taskId: string, changeId: string) =>
    request<{ id: string; status: string; backup_path: string | null }>(
      `/agent/tasks/${encodeURIComponent(taskId)}/changes/${encodeURIComponent(changeId)}/reject`,
      { method: "POST" },
    ),
  agentConfiguration: () =>
    request<AgentConfiguration>("/agent/config"),
  assistantConversations: () =>
    request<AssistantConversation[]>("/assistant/conversations"),
  createAssistantConversation: (projectId?: string | null) =>
    request<AssistantConversation>("/assistant/conversations", {
      method: "POST",
      body: { project_id: projectId || null },
    }),
  assistantMessages: (conversationId: string) =>
    request<AssistantMessage[]>(
      `/assistant/conversations/${encodeURIComponent(conversationId)}/messages`,
    ),
  sendAssistantMessage: (
    conversationId: string,
    input: { content: string; client_message_id: string },
  ) =>
    request<AssistantMessageResult>(
      `/assistant/conversations/${encodeURIComponent(conversationId)}/messages`,
      { method: "POST", body: input },
    ),
  deleteAssistantConversation: (conversationId: string) =>
    request<void>(
      `/assistant/conversations/${encodeURIComponent(conversationId)}`,
      { method: "DELETE" },
    ),
};
