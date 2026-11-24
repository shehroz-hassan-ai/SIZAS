import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import TasksPage from "./page";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      projects: vi.fn(),
      tasks: vi.fn(),
    },
  };
});

const project = {
  id: "project-id",
  name: "Payments API",
  description: null,
  created_at: "2025-01-01T00:00:00Z",
  updated_at: "2025-01-01T00:00:00Z",
};

const tasks = [
  {
    id: "task-running",
    project_id: project.id,
    status: "running",
    objective: "Investigate checkout timeout",
    plan: null,
    result_data: null,
    created_at: "2025-01-01T00:00:00Z",
    updated_at: "2025-01-02T00:00:00Z",
  },
  {
    id: "task-completed",
    project_id: project.id,
    status: "completed",
    objective: "Review invoice calculation",
    plan: null,
    result_data: null,
    created_at: "2025-01-01T00:00:00Z",
    updated_at: "2025-01-02T00:00:00Z",
  },
];

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.projects).mockResolvedValue([project]);
  vi.mocked(api.tasks).mockResolvedValue(tasks);
});

afterEach(() => cleanup());

describe("task activity", () => {
  it("loads persisted task history and supports status filtering", async () => {
    render(<TasksPage />);

    expect(await screen.findByText("Investigate checkout timeout")).toBeInTheDocument();
    expect(api.tasks).toHaveBeenCalledWith(undefined, 200);
    fireEvent.change(screen.getByLabelText("Status"), {
      target: { value: "running" },
    });

    expect(screen.getByText("Investigate checkout timeout")).toBeInTheDocument();
    expect(screen.queryByText("Review invoice calculation")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Investigate checkout timeout/ })).toHaveAttribute(
      "href",
      "/tasks/task-running",
    );
  });

  it("shows a real empty state when the API has no task history", async () => {
    vi.mocked(api.tasks).mockResolvedValue([]);

    render(<TasksPage />);

    expect(await screen.findByText("No agent tasks yet")).toBeInTheDocument();
  });
});
