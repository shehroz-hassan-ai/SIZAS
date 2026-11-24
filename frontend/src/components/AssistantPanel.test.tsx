import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, type AgentTask, type AssistantConversation, type AssistantMessage } from "@/lib/api";
import AssistantPanel from "./AssistantPanel";

vi.mock("next/navigation", () => ({
  usePathname: () => "/dashboard",
}));

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      projects: vi.fn(),
      assistantConversations: vi.fn(),
      createAssistantConversation: vi.fn(),
      assistantMessages: vi.fn(),
      sendAssistantMessage: vi.fn(),
      deleteAssistantConversation: vi.fn(),
      startTask: vi.fn(),
    },
  };
});

const user = {
  id: "user-id",
  email: "shehroz@example.com",
  full_name: "Shehroz Khan",
  profile_image: null,
  role: "user" as const,
};

const conversation: AssistantConversation = {
  id: "conversation-id",
  project_id: null,
  title: "New conversation",
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};
const project = {
  id: "project-id",
  name: "Example project",
  description: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(api.projects).mockResolvedValue([]);
  vi.mocked(api.assistantConversations).mockResolvedValue([]);
  vi.mocked(api.createAssistantConversation).mockResolvedValue(conversation);
  vi.mocked(api.assistantMessages).mockResolvedValue([]);
  vi.mocked(api.sendAssistantMessage).mockResolvedValue({
    user_message: {
      id: "user-message-id",
      role: "user",
      content: "Explain decorators",
      message_metadata: null,
      created_at: "2026-01-01T00:00:00Z",
    },
    assistant_message: {
      id: "assistant-message-id",
      role: "assistant",
      content: "A real Gemini answer.",
      message_metadata: null,
      created_at: "2026-01-01T00:00:01Z",
    },
    agent_task: null,
  });
  vi.mocked(api.deleteAssistantConversation).mockResolvedValue(undefined);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("SIZAS assistant panel", () => {
  it("uses a first-time greeting when the user has not opened the assistant before", async () => {
    localStorage.clear();
    render(<AssistantPanel user={user} />);

    fireEvent.click(screen.getByRole("button", { name: "Open SIZAS AI Assistant" }));

    expect(await screen.findByRole("heading", { name: /Welcome, Shehroz/ })).toBeInTheDocument();
  });

  it("opens with the authenticated user's greeting and sends a real chat request", async () => {
    localStorage.setItem("sizas-assistant-welcomed:user-id", "seen");
    render(<AssistantPanel user={user} />);

    fireEvent.click(screen.getByRole("button", { name: "Open SIZAS AI Assistant" }));
    expect(await screen.findByRole("heading", { name: /Welcome back, Shehroz/ })).toBeInTheDocument();

    fireEvent.change(screen.getByRole("textbox", { name: "Message SIZAS AI Assistant" }), {
      target: { value: "Explain decorators" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(await screen.findByText("A real Gemini answer.")).toBeInTheDocument();
    await waitFor(() => {
      expect(api.sendAssistantMessage).toHaveBeenCalledWith(
        "conversation-id",
        expect.objectContaining({ content: "Explain decorators" }),
      );
    });
  });

  it("renders returned code as a readable, copyable code block", async () => {
    const assistantMessage: AssistantMessage = {
      id: "assistant-code",
      role: "assistant",
      content: "Use this:\n```python\nreturn 42\n```",
      message_metadata: null,
      created_at: "2026-01-01T00:00:01Z",
    };
    vi.mocked(api.sendAssistantMessage).mockResolvedValue({
      user_message: {
        id: "user-code",
        role: "user",
        content: "Show code",
        message_metadata: null,
        created_at: "2026-01-01T00:00:00Z",
      },
      assistant_message: assistantMessage,
      agent_task: null,
    });
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: vi.fn().mockResolvedValue(undefined) },
    });

    render(<AssistantPanel user={user} />);
    fireEvent.click(screen.getByRole("button", { name: "Open SIZAS AI Assistant" }));
    fireEvent.change(await screen.findByRole("textbox", { name: "Message SIZAS AI Assistant" }), {
      target: { value: "Show code" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    const copyButton = await screen.findByRole("button", { name: "Copy code" });
    expect(copyButton.closest(".assistant-code-block")).toHaveTextContent("return 42");
    fireEvent.click(copyButton);
    await waitFor(() => {
      expect(navigator.clipboard.writeText).toHaveBeenCalledWith("return 42\n");
    });
  });

  it("starts coding requests in the existing Copilot task flow and exposes approval", async () => {
    vi.mocked(api.projects).mockResolvedValue([project]);
    vi.mocked(api.sendAssistantMessage).mockResolvedValue({
      user_message: {
        id: "user-task",
        role: "user",
        content: "Fix the bug",
        message_metadata: null,
        created_at: "2026-01-01T00:00:00Z",
      },
      assistant_message: {
        id: "assistant-task",
        role: "assistant",
        content: "I’ve handed this project request to SIZAS Copilot.",
        message_metadata: { agent_task_id: "task-id" },
        created_at: "2026-01-01T00:00:01Z",
      },
      agent_task: {
        id: "task-id",
        project_id: "project-id",
        status: "queued",
        objective: "Fix the bug",
      },
    });
    const startedTask: AgentTask = {
      id: "task-id",
      project_id: "project-id",
      status: "awaiting_approval",
      objective: "Fix the bug",
      plan: null,
      result_data: null,
      created_at: "2026-01-01T00:00:00Z",
      updated_at: "2026-01-01T00:00:01Z",
    };
    vi.mocked(api.startTask).mockResolvedValue(startedTask);

    render(<AssistantPanel user={user} />);
    fireEvent.click(screen.getByRole("button", { name: "Open SIZAS AI Assistant" }));
    fireEvent.change(await screen.findByRole("combobox", { name: "Project context" }), {
      target: { value: "project-id" },
    });
    fireEvent.change(screen.getByRole("textbox", { name: "Message SIZAS AI Assistant" }), {
      target: { value: "Fix the bug" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(await screen.findByRole("link", { name: "Review proposed change" })).toHaveAttribute(
      "href",
      "/tasks/task-id",
    );
    expect(screen.getByText("Waiting for your approval")).toBeInTheDocument();
    expect(api.startTask).toHaveBeenCalledWith("task-id");
  });
});
