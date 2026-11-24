import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "@/lib/api";
import ProjectsPage from "./page";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    api: { ...actual.api, projects: vi.fn() },
  };
});

const projects = [
  {
    id: "project-one",
    name: "Payments API",
    description: "Billing and invoices",
    created_at: "2025-01-01T00:00:00Z",
    updated_at: "2025-01-02T00:00:00Z",
  },
  {
    id: "project-two",
    name: "Web Client",
    description: "Customer interface",
    created_at: "2025-01-01T00:00:00Z",
    updated_at: "2025-01-02T00:00:00Z",
  },
];

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.projects).mockResolvedValue(projects);
});

afterEach(() => cleanup());

describe("projects list", () => {
  it("searches live project names and descriptions", async () => {
    render(<ProjectsPage />);

    expect(await screen.findByRole("link", { name: /Payments API/ })).toBeInTheDocument();
    const search = screen.getByRole("searchbox", { name: "Search projects" });
    fireEvent.change(search, { target: { value: "customer" } });

    expect(screen.getByRole("link", { name: /Web Client/ })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Payments API/ })).not.toBeInTheDocument();
  });

  it("offers a clear action when no project matches", async () => {
    render(<ProjectsPage />);

    fireEvent.change(await screen.findByRole("searchbox", { name: "Search projects" }), {
      target: { value: "unmatched" },
    });

    expect(screen.getByText("No matching projects")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear search" }));
    expect(screen.getByRole("link", { name: /Payments API/ })).toBeInTheDocument();
  });
});
