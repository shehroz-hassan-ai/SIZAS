import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, api } from "@/lib/api";
import TaskDetailsPage from "./page";

vi.mock("next/navigation", () => ({
  useParams: () => ({ taskId: "task-id" }),
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      task: vi.fn(),
      startTask: vi.fn(),
      steps: vi.fn(),
      logs: vi.fn(),
      changes: vi.fn(),
      approveChange: vi.fn(),
      rejectChange: vi.fn(),
      report: vi.fn(),
      projectHistory: vi.fn(),
      projectFileVersion: vi.fn(),
    },
  };
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.task).mockResolvedValue({
    id: "task-id",
    project_id: "project-id",
    status: "failed",
    objective: "Repair and verify the service",
    plan: null,
    result_data: { verified: false },
    created_at: "2025-01-01T00:00:00Z",
    updated_at: "2025-01-02T00:00:00Z",
  });
  vi.mocked(api.steps).mockResolvedValue([
    {
      id: "step-verify",
      sequence: 3,
      step_type: "tool_call",
      status: "failed",
      input_data: { tool_name: "verify_objective" },
      output_data: null,
      started_at: "2025-01-02T00:00:00Z",
      completed_at: "2025-01-02T00:01:00Z",
    },
  ]);
  vi.mocked(api.logs).mockResolvedValue([
    {
      id: "log-resumed",
      level: "info",
      message: "Agent execution resumed after the change was approved.",
      created_at: "2025-01-02T00:00:00Z",
    },
  ]);
  vi.mocked(api.changes).mockResolvedValue([
    {
      id: "change-id",
      file_path: "src/service.py",
      diff: "+return True\n",
      status: "applied",
      created_at: "2025-01-02T00:00:00Z",
    },
  ]);
  vi.mocked(api.report).mockResolvedValue({
    id: "report-id",
    summary: "Verification failed.",
    report_data: { verified: false },
    created_at: "2025-01-02T00:00:00Z",
    updated_at: "2025-01-02T00:00:00Z",
  });
  vi.mocked(api.projectHistory).mockResolvedValue([
    {
      id: "version-id",
      task_id: "task-id",
      change_id: "change-id",
      file_path: "src/service.py",
      created_at: "2025-01-02T00:00:00Z",
    },
  ]);
  vi.mocked(api.projectFileVersion).mockResolvedValue({
    id: "version-id",
    task_id: "task-id",
    change_id: "change-id",
    file_path: "src/service.py",
    content: "return True\n",
    created_at: "2025-01-02T00:00:00Z",
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("task execution details", () => {
  it("shows failed verification, applied files, history, and keeps downloads available", async () => {
    render(<TaskDetailsPage />);

    expect(await screen.findByText("Execution status")).toBeInTheDocument();
    expect(screen.getAllByText("Failed").length).toBeGreaterThan(1);
    expect(screen.getByText("Agent resumed")).toBeInTheDocument();
    expect(screen.getByText("Current execution stage")).toBeInTheDocument();
    expect(screen.getByText("verify objective")).toBeInTheDocument();
    expect(screen.getByText("Changes applied")).toBeInTheDocument();
    expect(screen.getByText("1 file")).toBeInTheDocument();
    expect(screen.getAllByText("src/service.py").length).toBeGreaterThan(1);
    expect(screen.getByRole("link", { name: "Download Project ZIP" })).toHaveAttribute(
      "href",
      "/api/backend/projects/project-id/workspace/archive",
    );
    expect(screen.getByRole("link", { name: "Download File" })).toHaveAttribute(
      "href",
      "/api/backend/projects/project-id/workspace/file/download?path=src%2Fservice.py",
    );
    expect(screen.getByText("View Diff")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "View Code" })).toBeInTheDocument();
    expect(screen.getByText("Change History")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Verification outcome" })).toBeInTheDocument();
    expect(screen.getByText("Verification failed.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "View version" }));
    expect(await screen.findByText("return True")).toBeInTheDocument();
  });

  it("shows pending approval and incomplete verification while paused", async () => {
    vi.mocked(api.task).mockResolvedValue({
      id: "task-id",
      project_id: "project-id",
      status: "awaiting_approval",
      objective: "Repair and verify the service",
      plan: null,
      result_data: null,
      created_at: "2025-01-01T00:00:00Z",
      updated_at: "2025-01-02T00:00:00Z",
    });
    vi.mocked(api.steps).mockResolvedValue([]);
    vi.mocked(api.logs).mockResolvedValue([]);
    vi.mocked(api.changes).mockResolvedValue([
      {
        id: "proposed-change",
        file_path: "src/service.py",
        diff: "+return True\n",
        status: "proposed",
        created_at: "2025-01-02T00:00:00Z",
      },
    ]);
    vi.mocked(api.report).mockRejectedValue(new ApiError("Report not found.", 404));
    vi.mocked(api.projectHistory).mockResolvedValue([]);

    render(<TaskDetailsPage />);

    expect(await screen.findByRole("button", { name: "Approve and apply" })).toBeInTheDocument();
    expect(screen.getAllByText("Approval pending").length).toBeGreaterThan(1);
    expect(screen.getByText("Incomplete")).toBeInTheDocument();
  });

  it("marks objective verification as in progress when its tool call is running", async () => {
    vi.mocked(api.task).mockResolvedValue({
      id: "task-id",
      project_id: "project-id",
      status: "running",
      objective: "Repair and verify the service",
      plan: null,
      result_data: null,
      created_at: "2025-01-01T00:00:00Z",
      updated_at: "2025-01-02T00:00:00Z",
    });
    vi.mocked(api.steps).mockResolvedValue([
      {
        id: "running-verification",
        sequence: 4,
        step_type: "tool_call",
        status: "running",
        input_data: { tool_name: "verify_objective" },
        output_data: null,
        started_at: "2025-01-02T00:00:00Z",
        completed_at: null,
      },
    ]);
    vi.mocked(api.logs).mockResolvedValue([]);
    vi.mocked(api.changes).mockResolvedValue([]);
    vi.mocked(api.report).mockRejectedValue(new ApiError("Report not found.", 404));
    vi.mocked(api.projectHistory).mockResolvedValue([]);

    render(<TaskDetailsPage />);

    expect(await screen.findByText("Verification in progress")).toBeInTheDocument();
    expect(screen.getByText("Incomplete")).toBeInTheDocument();
  });

  it("reports passed verification when the task result is verified", async () => {
    vi.mocked(api.task).mockResolvedValue({
      id: "task-id",
      project_id: "project-id",
      status: "completed",
      objective: "Repair and verify the service",
      plan: null,
      result_data: { verified: true },
      created_at: "2025-01-01T00:00:00Z",
      updated_at: "2025-01-02T00:00:00Z",
    });
    vi.mocked(api.steps).mockResolvedValue([]);
    vi.mocked(api.logs).mockResolvedValue([]);
    vi.mocked(api.changes).mockResolvedValue([]);
    vi.mocked(api.report).mockResolvedValue({
      id: "report-id",
      summary: "Verification passed.",
      report_data: { verified: true },
      created_at: "2025-01-02T00:00:00Z",
      updated_at: "2025-01-02T00:00:00Z",
    });
    vi.mocked(api.projectHistory).mockResolvedValue([]);

    render(<TaskDetailsPage />);

    expect(await screen.findByText("Verification passed.")).toBeInTheDocument();
    expect(screen.getByText("Passed")).toBeInTheDocument();
  });

  it("does not start the task again after approving a change", async () => {
    vi.mocked(api.task).mockResolvedValue({
      id: "task-id",
      project_id: "project-id",
      status: "awaiting_approval",
      objective: "Repair and verify the service",
      plan: null,
      result_data: null,
      created_at: "2025-01-01T00:00:00Z",
      updated_at: "2025-01-02T00:00:00Z",
    });
    vi.mocked(api.steps).mockResolvedValue([]);
    vi.mocked(api.logs).mockResolvedValue([]);
    vi.mocked(api.changes).mockResolvedValue([
      {
        id: "proposed-change",
        file_path: "src/service.py",
        diff: "+return True\n",
        status: "proposed",
        created_at: "2025-01-02T00:00:00Z",
      },
    ]);
    vi.mocked(api.approveChange).mockResolvedValue({
      id: "proposed-change",
      status: "applied",
      backup_path: null,
    });
    vi.mocked(api.report).mockRejectedValue(new ApiError("Report not found.", 404));
    vi.mocked(api.projectHistory).mockResolvedValue([]);
    vi.spyOn(window, "confirm").mockReturnValue(true);

    render(<TaskDetailsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Approve and apply" }));

    await waitFor(() => {
      expect(api.approveChange).toHaveBeenCalledWith("task-id", "proposed-change");
    });
    expect(api.startTask).not.toHaveBeenCalled();
  });
});
