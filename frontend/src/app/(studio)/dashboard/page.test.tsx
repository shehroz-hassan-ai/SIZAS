import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import DashboardPage from "./page";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

vi.mock("@/components/StudioShell", () => ({
  useSession: () => ({
    user: { id: "user-id", email: "owner@example.com", full_name: "Test Owner" },
  }),
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    api: { ...actual.api, dashboard: vi.fn() },
  };
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.dashboard).mockResolvedValue({
    total_projects: 1,
    total_tasks: 4,
    completed_tasks: 1,
    failed_tasks: 1,
    running_tasks: 1,
    awaiting_approval_tasks: 0,
    queued_tasks: 1,
    recent_tasks: [
      {
        id: "queued-task",
        project_id: "project-id",
        project_name: "Project",
        title: "Queued investigation",
        status: "queued",
        updated_at: "2025-01-02T00:00:00Z",
      },
      {
        id: "running-task",
        project_id: "project-id",
        project_name: "Project",
        title: "Running investigation",
        status: "running",
        updated_at: "2025-01-02T00:00:00Z",
      },
      {
        id: "completed-task",
        project_id: "project-id",
        project_name: "Project",
        title: "Completed investigation",
        status: "completed",
        updated_at: "2025-01-02T00:00:00Z",
      },
      {
        id: "failed-task",
        project_id: "project-id",
        project_name: "Project",
        title: "Failed investigation",
        status: "failed",
        updated_at: "2025-01-02T00:00:00Z",
      },
    ],
  });
});

afterEach(() => cleanup());

describe("dashboard task statuses", () => {
  it("renders the persisted queued, running, completed, and failed states", async () => {
    render(<DashboardPage />);

    expect(await screen.findByText("Queued investigation")).toBeInTheDocument();
    expect(screen.getByText("Queued")).toBeInTheDocument();
    expect(screen.getAllByText("Running")).toHaveLength(2);
    expect(screen.getAllByText("Completed")).toHaveLength(2);
    expect(screen.getAllByText("Failed")).toHaveLength(2);
  });
});
