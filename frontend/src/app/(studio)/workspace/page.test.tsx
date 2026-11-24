import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import AgentWorkspacePage from "./page";

const { pushMock } = vi.hoisted(() => ({ pushMock: vi.fn() }));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      projects: vi.fn(),
      agentConfiguration: vi.fn(),
      tasks: vi.fn(),
      createTask: vi.fn(),
    },
  };
});

const task = {
  id: "task-id",
  project_id: "project-id",
  status: "queued",
  objective: "Investigate the startup failure",
  plan: null,
  result_data: null,
  created_at: "2025-01-01T00:00:00Z",
  updated_at: "2025-01-01T00:00:00Z",
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.projects).mockResolvedValue([
    {
      id: "project-id",
      name: "Example project",
      description: null,
      created_at: "2025-01-01T00:00:00Z",
      updated_at: "2025-01-01T00:00:00Z",
    },
  ]);
  vi.mocked(api.agentConfiguration).mockResolvedValue({
    max_iterations: 5,
    max_tool_calls: 10,
    tool_timeout_seconds: 30,
    max_input_chars: 16000,
    max_output_chars: 12000,
    max_file_bytes: 65536,
    max_files: 500,
    workspace_scope: "private-per-user-project",
    embedding_model: "gemini-embedding-001",
    vector_storage: "postgresql-bytea-exact-cosine",
    rag_chunk_chars: 3200,
    rag_top_k: 6,
    rag_max_chunks: 12000,
    approved_checks: ["python_tests", "python_compile"],
  });
  vi.mocked(api.tasks).mockResolvedValue([]);
  vi.mocked(api.createTask).mockResolvedValue(task);
});

describe("agent workspace", () => {
  it("submits a task with only explicitly approved checks", async () => {
    render(<AgentWorkspacePage />);

    fireEvent.change(await screen.findByPlaceholderText(
      "Describe the bug or code outcome. Include expected behavior and any relevant context.",
    ), {
      target: { value: "Investigate the startup failure" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: "Python tests" }));
    fireEvent.click(screen.getByRole("button", { name: "Create agent task" }));

    await waitFor(() => {
      expect(api.createTask).toHaveBeenCalledWith({
        project_id: "project-id",
        objective: "Investigate the startup failure",
        approved_checks: ["python_tests"],
      });
      expect(pushMock).toHaveBeenCalledWith("/tasks/task-id");
    });
  });

  it("does not offer task creation until the user has a project", async () => {
    vi.mocked(api.projects).mockResolvedValue([]);

    render(<AgentWorkspacePage />);

    expect(await screen.findByText("Create a project first")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Create a project" })).toHaveAttribute(
      "href",
      "/projects",
    );
  });

  it("shows persisted Copilot task history from the existing agent API", async () => {
    vi.mocked(api.tasks).mockResolvedValue([task]);
    render(<AgentWorkspacePage />);

    expect(await screen.findByText("Recent investigations")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Investigate the startup failure/ })).toHaveAttribute(
      "href",
      "/tasks/task-id",
    );
  });
});
