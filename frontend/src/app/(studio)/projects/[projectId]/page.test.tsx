import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import ProjectDetailsPage from "./page";

const navigation = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));

vi.mock("next/navigation", () => ({
  useParams: () => ({ projectId: "project-id" }),
  useRouter: () => navigation,
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      project: vi.fn(),
      projectWorkspace: vi.fn(),
      tasks: vi.fn(),
      createProjectFromFiles: vi.fn(),
      addProjectFiles: vi.fn(),
    },
  };
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.project).mockResolvedValue({
    id: "project-id",
    name: "Current project",
    description: null,
    created_at: "2025-01-01T00:00:00Z",
    updated_at: "2025-01-02T00:00:00Z",
  });
  vi.mocked(api.projectWorkspace).mockResolvedValue({
    file_count: 0,
    sample_files: [],
    truncated: false,
    max_archive_bytes: 25_000_000,
    max_file_bytes: 65_536,
  });
  vi.mocked(api.tasks).mockResolvedValue([]);
  vi.mocked(api.createProjectFromFiles).mockResolvedValue({
    id: "new-project",
    name: "Pasted project",
    description: null,
    created_at: "2025-01-01T00:00:00Z",
    updated_at: "2025-01-02T00:00:00Z",
  });
  vi.mocked(api.addProjectFiles).mockResolvedValue({
    files_imported: 2,
    files_skipped: 0,
    bytes_imported: 14,
  });
});

afterEach(() => cleanup());

describe("project source inputs", () => {
  it("creates a normal project from pasted code with the selected language extension", async () => {
    render(<ProjectDetailsPage />);

    expect(await screen.findByText("Private project workspace")).toBeInTheDocument();
    expect(screen.getByLabelText("Choose ZIP archive")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Save source input to"), {
      target: { value: "new" },
    });
    fireEvent.change(screen.getByLabelText("New project name"), {
      target: { value: "Pasted project" },
    });
    fireEvent.change(screen.getByLabelText("File name"), {
      target: { value: "snippet" },
    });
    fireEvent.change(screen.getByLabelText(/Language/), {
      target: { value: "py" },
    });
    fireEvent.change(screen.getByLabelText("Paste code"), {
      target: { value: "print('hello')\n" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create project from code" }));

    await waitFor(() => {
      expect(api.createProjectFromFiles).toHaveBeenCalledWith({
        name: "Pasted project",
        files: [{ path: "snippet.py", content: "print('hello')\n" }],
      });
      expect(navigation.push).toHaveBeenCalledWith("/projects/new-project");
    });
  });

  it("adds multiple selected source files to the current project", async () => {
    render(<ProjectDetailsPage />);
    expect(await screen.findByText("Private project workspace")).toBeInTheDocument();

    const first = new File(["value = 1\n"], "first.py", { type: "text/plain" });
    const second = new File(["value = 2\n"], "second.py", { type: "text/plain" });
    Object.defineProperty(first, "text", { value: async () => "value = 1\n" });
    Object.defineProperty(second, "text", { value: async () => "value = 2\n" });
    fireEvent.change(screen.getByLabelText("Choose source files"), {
      target: { files: [first, second] },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add files to project" }));

    await waitFor(() => {
      expect(api.addProjectFiles).toHaveBeenCalledWith("project-id", [
        { path: "first.py", content: "value = 1\n" },
        { path: "second.py", content: "value = 2\n" },
      ]);
    });
  });
});
