import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { useSession } from "@/components/StudioShell";
import { api } from "@/lib/api";
import AdminDashboardPage from "./page";

vi.mock("@/components/StudioShell", () => ({ useSession: vi.fn() }));
vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      adminSummary: vi.fn(),
      adminUsers: vi.fn(),
      adminUser: vi.fn(),
      adminProjects: vi.fn(),
      adminTasks: vi.fn(),
      adminActivity: vi.fn(),
      adminHealth: vi.fn(),
    },
  };
});

const user = {
  id: "member-id",
  email: "member@example.com",
  full_name: "Member",
  role: "user" as const,
  created_at: "2026-01-01T00:00:00Z",
  last_login: "2026-01-02T00:00:00Z",
  session_status: "active" as const,
  project_count: 2,
  total_tasks: 3,
  completed_tasks: 1,
  failed_tasks: 0,
  running_tasks: 1,
  queued_tasks: 1,
  awaiting_approval_tasks: 0,
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(useSession).mockReturnValue({
    user: {
      id: "admin-id",
      email: "admin@example.com",
      full_name: "Admin",
      profile_image: null,
      role: "admin",
    },
    refreshUser: vi.fn(),
  });
  vi.mocked(api.adminSummary).mockResolvedValue({
    total_users: 3,
    total_admins: 1,
    total_projects: 4,
    total_tasks: 8,
    completed_tasks: 3,
    failed_tasks: 1,
    running_tasks: 2,
    awaiting_approval_tasks: 1,
    queued_tasks: 1,
  });
  vi.mocked(api.adminActivity).mockResolvedValue({
    items: [],
    total: 0,
    limit: 8,
    offset: 0,
  });
  vi.mocked(api.adminUsers).mockResolvedValue({
    items: [user],
    total: 1,
    limit: 20,
    offset: 0,
  });
  vi.mocked(api.adminUser).mockResolvedValue(user);
  vi.mocked(api.adminProjects).mockResolvedValue({
    items: [],
    total: 0,
    limit: 20,
    offset: 0,
  });
  vi.mocked(api.adminTasks).mockResolvedValue({
    items: [{
      id: "task-1",
      title: "Test task",
      project_id: "project-1",
      project_name: "Test project",
      owner_name: "Member",
      owner_email: "member@example.com",
      status: "running",
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-02T00:00:00Z",
      completed_at: null,
      approval_status: "not_required",
    }],
    total: 1,
    limit: 20,
    offset: 0,
  });
  vi.mocked(api.adminHealth).mockResolvedValue({
    api: "available",
    database: "available",
    agent_execution: "configured",
    total_users: 3,
    total_projects: 4,
    total_tasks: 8,
  });
});

afterEach(() => cleanup());

describe("administrator dashboard", () => {
  it("renders real summary metrics and task analytics", async () => {
    render(<AdminDashboardPage />);

    expect(await screen.findByText("Application management")).toBeInTheDocument();
    expect(await screen.findByText("Task status distribution")).toBeInTheDocument();
    expect(await screen.findByText("Recent task activity")).toBeInTheDocument();
    expect(await screen.findByText("task-1")).toBeInTheDocument();
    expect(screen.getByText("Registered users").closest(".metric-card")).toHaveTextContent("3");
    expect(api.adminSummary).toHaveBeenCalledOnce();
    expect(api.adminTasks).toHaveBeenCalledWith({ limit: 8 });
    expect(screen.getByText(/does not expose credentials/)).toBeInTheDocument();
  });

  it("loads and displays users and opens a privacy-safe details view", async () => {
    render(<AdminDashboardPage />);
    fireEvent.click(screen.getByRole("tab", { name: "Users" }));

    expect(await screen.findByText("User management")).toBeInTheDocument();
    expect(await screen.findByText("member@example.com")).toBeInTheDocument();
    expect(api.adminUsers).toHaveBeenCalledWith({
      search: undefined,
      role: "all",
      sessionStatus: "all",
      limit: 20,
      offset: 0,
    });

    fireEvent.click(screen.getByRole("button", { name: "View" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
    expect(await screen.findByText("Last sign-in")).toBeInTheDocument();
    expect(api.adminUser).toHaveBeenCalledWith("member-id");
  });

  it("does not request administrator data for a regular user", async () => {
    vi.mocked(useSession).mockReturnValue({
      user: {
        id: "member-id",
        email: "member@example.com",
        full_name: "Member",
        profile_image: null,
        role: "user",
      },
      refreshUser: vi.fn(),
    });
    render(<AdminDashboardPage />);

    expect(screen.getByText("Administrator access required")).toBeInTheDocument();
    await waitFor(() => {
      expect(api.adminSummary).not.toHaveBeenCalled();
      expect(api.adminUsers).not.toHaveBeenCalled();
      expect(api.adminProjects).not.toHaveBeenCalled();
      expect(api.adminTasks).not.toHaveBeenCalled();
      expect(api.adminActivity).not.toHaveBeenCalled();
      expect(api.adminHealth).not.toHaveBeenCalled();
    });
  });
});
