"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";

import type { CurrentUser } from "@/lib/api";
import {
  ApiError,
  api,
  type AssistantConversation,
  type AssistantMessage,
  type AssistantTaskLink,
  type Project,
} from "@/lib/api";

type Props = { user: CurrentUser };
type BotStatus = "idle" | "thinking" | "responding" | "approval";
type RetryDraft = { content: string; clientMessageId: string };

const CODE_TOKEN =
  /(\/\/[^\n]*|#[^\n]*|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b(?:async|await|break|case|catch|class|const|continue|def|else|elif|export|extends|false|for|from|function|if|import|in|interface|let|new|null|return|self|static|throw|true|try|type|var|while|yield)\b|\b\d+(?:\.\d+)?\b)/g;

function firstName(user: CurrentUser): string {
  return user.full_name?.trim().split(/\s+/)[0] || "there";
}

function messageError(reason: unknown, fallback: string): string {
  return reason instanceof ApiError || reason instanceof Error ? reason.message : fallback;
}

function metadataString(message: AssistantMessage, key: string): string | null {
  const value = message.message_metadata?.[key];
  return typeof value === "string" ? value : null;
}

function renderInline(text: string): ReactNode[] {
  const parts: ReactNode[] = [];
  const inlinePattern = /(`[^`]+`|\*\*[^*]+\*\*)/g;
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = inlinePattern.exec(text)) !== null) {
    if (match.index > cursor) parts.push(text.slice(cursor, match.index));
    const token = match[0];
    if (token.startsWith("`")) {
      parts.push(<code className="assistant-inline-code" key={`inline-${match.index}`}>{token.slice(1, -1)}</code>);
    } else {
      parts.push(<strong key={`bold-${match.index}`}>{token.slice(2, -2)}</strong>);
    }
    cursor = match.index + token.length;
  }
  if (cursor < text.length) parts.push(text.slice(cursor));
  return parts;
}

function highlightCode(code: string): ReactNode[] {
  const tokens: ReactNode[] = [];
  let cursor = 0;
  for (const match of code.matchAll(CODE_TOKEN)) {
    const token = match[0];
    const index = match.index ?? 0;
    if (index > cursor) tokens.push(code.slice(cursor, index));
    const className =
      token.startsWith("//") || token.startsWith("#") || token.startsWith("/*")
        ? "assistant-token-comment"
        : /^["'`]/.test(token)
          ? "assistant-token-string"
          : /^\d/.test(token)
            ? "assistant-token-number"
            : "assistant-token-keyword";
    tokens.push(<span className={className} key={`${index}-${token}`}>{token}</span>);
    cursor = index + token.length;
  }
  if (cursor < code.length) tokens.push(code.slice(cursor));
  return tokens;
}

function renderMessageContent(content: string, onCopy: (code: string) => void): ReactNode {
  const blocks: Array<{ type: "text" | "code"; value: string; language?: string }> = [];
  const fence = /```([^\n`]*)\n([\s\S]*?)```/g;
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = fence.exec(content)) !== null) {
    if (match.index > cursor) blocks.push({ type: "text", value: content.slice(cursor, match.index) });
    blocks.push({ type: "code", language: match[1].trim(), value: match[2] });
    cursor = match.index + match[0].length;
  }
  if (cursor < content.length) blocks.push({ type: "text", value: content.slice(cursor) });

  return blocks.map((block, index) => {
    if (block.type === "code") {
      return (
        <div className="assistant-code-block" key={`code-${index}`}>
          <div className="assistant-code-heading">
            <span>{block.language || "code"}</span>
            <button type="button" onClick={() => onCopy(block.value)} aria-label="Copy code">
              Copy
            </button>
          </div>
          <pre><code>{highlightCode(block.value)}</code></pre>
        </div>
      );
    }
    return block.value.split(/\n{2,}/).filter(Boolean).map((paragraph, paragraphIndex) => (
      <p className="assistant-message-paragraph" key={`text-${index}-${paragraphIndex}`}>
        {paragraph.split("\n").map((line, lineIndex) => (
          <span key={lineIndex}>
            {lineIndex > 0 && <br />}
            {renderInline(line)}
          </span>
        ))}
      </p>
    ));
  });
}

function BotAvatar({ status }: { status: BotStatus }) {
  return (
    <span className={`assistant-avatar assistant-avatar-${status}`} aria-hidden="true">
      <span className="assistant-avatar-eye assistant-avatar-eye-left" />
      <span className="assistant-avatar-eye assistant-avatar-eye-right" />
      <span className="assistant-avatar-mouth" />
    </span>
  );
}

export default function AssistantPanel({ user }: Props) {
  const pathname = usePathname();
  const routeProjectId = pathname.match(/^\/projects\/([0-9a-f-]{36})(?:\/|$)/i)?.[1] ?? "";
  const [greetingPrefix, setGreetingPrefix] = useState<"Welcome" | "Welcome back">("Welcome");
  const [open, setOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [conversations, setConversations] = useState<AssistantConversation[]>([]);
  const [activeConversation, setActiveConversation] = useState<AssistantConversation | null>(null);
  const [messages, setMessages] = useState<AssistantMessage[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState(routeProjectId);
  const [draft, setDraft] = useState("");
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [retryDraft, setRetryDraft] = useState<RetryDraft | null>(null);
  const [botStatus, setBotStatus] = useState<BotStatus>("idle");
  const [taskStatuses, setTaskStatuses] = useState<Record<string, string>>({});
  const [taskStartErrors, setTaskStartErrors] = useState<Record<string, string>>({});
  const messageListRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const key = `sizas-assistant-welcomed:${user.id}`;
    setGreetingPrefix(window.localStorage.getItem(key) ? "Welcome back" : "Welcome");
    window.localStorage.setItem(key, "seen");
  }, [user.id]);

  const loadConversations = useCallback(async () => {
    const next = await api.assistantConversations();
    setConversations(next);
  }, []);

  useEffect(() => {
    let active = true;
    Promise.all([api.projects(), api.assistantConversations()])
      .then(([nextProjects, nextConversations]) => {
        if (!active) return;
        setProjects(nextProjects);
        setConversations(nextConversations);
      })
      .catch((reason: unknown) => {
        if (active) setError(messageError(reason, "The assistant could not be initialized."));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (
      routeProjectId &&
      !activeConversation &&
      projects.some((project) => project.id === routeProjectId)
    ) {
      setSelectedProjectId(routeProjectId);
    }
  }, [activeConversation, projects, routeProjectId]);

  useEffect(() => {
    const list = messageListRef.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [messages, sending]);

  const suggestions = useMemo(
    () => selectedProjectId
      ? ["Explain my project", "Analyze my code", "Find bugs", "Improve my code", "Create a development plan"]
      : ["Explain Python decorators", "How does RAG work?", "Explain an error", "Plan an AI feature"],
    [selectedProjectId],
  );

  const selectConversation = async (conversation: AssistantConversation) => {
    setError(null);
    setLoading(true);
    try {
      const nextMessages = await api.assistantMessages(conversation.id);
      setActiveConversation(conversation);
      setSelectedProjectId(conversation.project_id ?? "");
      setMessages(nextMessages);
      setHistoryOpen(false);
      setTaskStatuses((current) => {
        const next = { ...current };
        for (const message of nextMessages) {
          const taskId = metadataString(message, "agent_task_id");
          const status = metadataString(message, "agent_task_status");
          if (taskId && status) next[taskId] = status;
        }
        return next;
      });
    } catch (reason) {
      setError(messageError(reason, "Conversation history could not be loaded."));
    } finally {
      setLoading(false);
    }
  };

  const startTask = async (task: AssistantTaskLink) => {
    setError(null);
    setTaskStartErrors((current) => ({ ...current, [task.id]: "" }));
    setBotStatus("thinking");
    try {
      const started = await api.startTask(task.id);
      setTaskStatuses((current) => ({ ...current, [task.id]: started.status }));
      setMessages((current) => current.map((message) =>
        metadataString(message, "agent_task_id") === task.id
          ? {
              ...message,
              message_metadata: {
                ...message.message_metadata,
                agent_task_status: started.status,
              },
            }
          : message,
      ));
      setBotStatus(started.status === "awaiting_approval" ? "approval" : "responding");
      try {
        await loadConversations();
      } catch (reason) {
        setError(messageError(reason, "The Copilot task started, but conversation history could not be refreshed."));
      }
    } catch (reason) {
      setTaskStartErrors((current) => ({
        ...current,
        [task.id]: messageError(reason, "Copilot could not be started."),
      }));
      setBotStatus("idle");
    }
  };

  const sendMessage = async (contentValue: string, clientMessageId = crypto.randomUUID()) => {
    const content = contentValue.trim();
    if (!content || sending) return;
    setError(null);
    setRetryDraft(null);
    setSending(true);
    setBotStatus("thinking");

    const pendingMessage: AssistantMessage = {
      id: `pending-${clientMessageId}`,
      role: "user",
      content,
      message_metadata: null,
      created_at: new Date().toISOString(),
    };
    setMessages((current) => [...current, pendingMessage]);
    setDraft("");

    try {
      let conversation = activeConversation;
      if (!conversation) {
        conversation = await api.createAssistantConversation(selectedProjectId || null);
        setActiveConversation(conversation);
        setConversations((current) => [conversation as AssistantConversation, ...current]);
      }
      const result = await api.sendAssistantMessage(conversation.id, {
        content,
        client_message_id: clientMessageId,
      });
      setMessages((current) => [
        ...current.filter((message) => message.id !== pendingMessage.id),
        result.user_message,
        result.assistant_message,
      ]);
      if (result.agent_task) {
        setTaskStatuses((current) => ({ ...current, [result.agent_task!.id]: "queued" }));
        await startTask(result.agent_task);
      } else {
        setBotStatus("responding");
        window.setTimeout(() => setBotStatus((current) => current === "responding" ? "idle" : current), 1300);
      }
      setConversations((current) => current.map((item) =>
        item.id === conversation?.id
          ? { ...item, title: item.title === "New conversation" ? content.slice(0, 157) : item.title }
          : item,
      ));
    } catch (reason) {
      setRetryDraft({ content, clientMessageId });
      setError(messageError(reason, "Your message could not be sent."));
      setBotStatus("idle");
    } finally {
      setSending(false);
      try {
        await loadConversations();
      } catch (reason) {
        setError(messageError(reason, "Conversation history could not be refreshed."));
      }
    }
  };

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    void sendMessage(draft);
  };

  const handleComposerKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void sendMessage(draft);
    }
  };

  const clearConversation = async () => {
    if (!activeConversation || !window.confirm("Clear this conversation and its saved messages?")) return;
    setError(null);
    try {
      await api.deleteAssistantConversation(activeConversation.id);
      setConversations((current) => current.filter((item) => item.id !== activeConversation.id));
      setActiveConversation(null);
      setMessages([]);
      setHistoryOpen(false);
    } catch (reason) {
      setError(messageError(reason, "Conversation could not be cleared."));
    }
  };

  const copyCode = async (code: string) => {
    try {
      await navigator.clipboard.writeText(code);
    } catch {
      setError("Code could not be copied from this browser.");
    }
  };

  const taskLinkFor = (message: AssistantMessage): AssistantTaskLink | null => {
    const id = metadataString(message, "agent_task_id");
    if (!id) return null;
    const status = taskStatuses[id] ?? metadataString(message, "agent_task_status") ?? "queued";
    return {
      id,
      project_id: activeConversation?.project_id ?? "",
      status,
      objective: "",
    };
  };

  return (
    <div className={`assistant-dock${open ? " assistant-dock-open" : ""}`}>
      <section
        className="assistant-panel"
        aria-label="SIZAS AI Assistant"
        aria-hidden={!open}
      >
        <header className="assistant-panel-header">
          <div className="assistant-brand">
            <BotAvatar status={botStatus} />
            <div>
              <strong>SIZAS AI</strong>
              <span>{botStatus === "thinking" ? "Thinking…" : botStatus === "responding" ? "Response ready" : botStatus === "approval" ? "Waiting for your approval" : "Your project assistant"}</span>
            </div>
          </div>
          <div className="assistant-header-actions">
            {activeConversation && (
              <button
                type="button"
                className="assistant-icon-action"
                aria-label="Clear conversation"
                title="Clear conversation"
                disabled={sending}
                onClick={() => void clearConversation()}
              >
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3m-9 0 1 13h10l1-13M10 11v5m4-5v5" /></svg>
              </button>
            )}
            <button
              type="button"
              className="assistant-icon-action"
              aria-label="Close assistant"
              onClick={() => setOpen(false)}
            >
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 6 12 12M18 6 6 18" /></svg>
            </button>
          </div>
        </header>

        <div className="assistant-toolbar">
          <label className="assistant-project-select">
            <span className="sr-only">Project context</span>
            <select
              value={selectedProjectId}
              disabled={Boolean(activeConversation)}
              onChange={(event) => setSelectedProjectId(event.target.value)}
              aria-label="Project context"
            >
              <option value="">General questions</option>
              {projects.map((project) => (
                <option key={project.id} value={project.id}>{project.name}</option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="assistant-toolbar-button"
            disabled={sending}
            onClick={() => {
              setActiveConversation(null);
              setMessages([]);
              setRetryDraft(null);
              setError(null);
              setBotStatus("idle");
              setHistoryOpen(false);
            }}
          >
            + New
          </button>
          <button
            type="button"
            className="assistant-toolbar-button"
            aria-expanded={historyOpen}
            disabled={sending}
            onClick={() => setHistoryOpen((value) => !value)}
          >
            History
          </button>
        </div>

        {historyOpen && (
          <div className="assistant-history" aria-label="Conversation history">
            {conversations.length === 0 ? (
              <p className="assistant-muted">Your saved conversations will appear here.</p>
            ) : conversations.map((conversation) => (
              <button
                type="button"
                className={`assistant-history-item${conversation.id === activeConversation?.id ? " is-active" : ""}`}
                key={conversation.id}
                disabled={sending}
                onClick={() => void selectConversation(conversation)}
              >
                <span>{conversation.title}</span>
                <small>{projects.find((project) => project.id === conversation.project_id)?.name ?? "General"}</small>
              </button>
            ))}
          </div>
        )}

        <div className="assistant-message-list" ref={messageListRef} aria-live="polite">
          {messages.length === 0 && !loading && (
            <div className="assistant-welcome">
              <BotAvatar status="idle" />
              <p className="assistant-eyebrow">PERSONAL PROJECT INTELLIGENCE</p>
              <h2>{greetingPrefix}, {firstName(user)}! <span aria-hidden="true">👋</span></h2>
              <p className="assistant-welcome-copy">
                I’m your SIZAS AI Assistant. Ask me a development question, or choose a project so I can use its indexed source context.
              </p>
              <div className="assistant-suggestions">
                {suggestions.map((suggestion) => (
                  <button
                    type="button"
                    key={suggestion}
                    disabled={sending}
                    onClick={() => void sendMessage(suggestion)}
                  >
                    {suggestion}
                  </button>
                ))}
              </div>
            </div>
          )}
          {loading && messages.length === 0 && (
            <div className="assistant-loading" role="status">Loading your assistant…</div>
          )}
          {messages.map((message) => {
            const task = taskLinkFor(message);
            const taskStatus = task ? taskStatuses[task.id] ?? task.status : "";
            return (
              <article className={`assistant-message assistant-message-${message.role}`} key={message.id}>
                {message.role === "assistant" && <BotAvatar status={taskStatus === "awaiting_approval" ? "approval" : "idle"} />}
                <div className="assistant-message-body">
                  <div className="assistant-message-bubble">
                    {renderMessageContent(message.content, (code) => void copyCode(code))}
                  </div>
                  {task && (
                    <div className={`assistant-task-card${taskStatus === "awaiting_approval" ? " is-approval" : ""}`}>
                      <span className="assistant-task-status">
                        {taskStatus === "awaiting_approval" ? "Approval needed" : `Copilot ${taskStatus}`}
                      </span>
                      <Link href={`/tasks/${task.id}`}>
                        {taskStatus === "awaiting_approval" ? "Review proposed change" : "Open Copilot task"}
                      </Link>
                      {taskStartErrors[task.id] && (
                        <>
                          <p role="alert">{taskStartErrors[task.id]}</p>
                          <button type="button" onClick={() => void startTask(task)}>Retry Copilot start</button>
                        </>
                      )}
                    </div>
                  )}
                  {message.role === "assistant" && Array.isArray(message.message_metadata?.project_citations) && (
                    <div className="assistant-citations">
                      {(message.message_metadata.project_citations as Array<Record<string, unknown>>)
                        .filter((citation) => typeof citation.file_path === "string")
                        .map((citation, index) => (
                          <span key={`${String(citation.file_path)}-${index}`}>
                            {String(citation.file_path)}:{String(citation.line_start ?? "")}
                          </span>
                        ))}
                    </div>
                  )}
                </div>
              </article>
            );
          })}
          {sending && (
            <div className="assistant-thinking" role="status">
              <BotAvatar status="thinking" />
              <span><i /><i /><i /></span>
              <small>{botStatus === "thinking" ? "Thinking through your request" : "Responding"}</small>
            </div>
          )}
          {error && (
            <div className="assistant-error" role="alert">
              <span>{error}</span>
              {retryDraft && (
                <button
                  type="button"
                  disabled={sending}
                  onClick={() => void sendMessage(retryDraft.content, retryDraft.clientMessageId)}
                >
                  Retry
                </button>
              )}
            </div>
          )}
        </div>

        <form className="assistant-composer" onSubmit={submit}>
          <textarea
            value={draft}
            maxLength={4000}
            rows={2}
            placeholder={selectedProjectId ? "Ask about this project or request a Copilot task…" : "Ask a development question…"}
            aria-label="Message SIZAS AI Assistant"
            disabled={sending || loading}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={handleComposerKeyDown}
          />
          <div className="assistant-composer-footer">
            <span>Enter to send · Shift + Enter for a new line</span>
            <button className="assistant-send-button" type="submit" disabled={sending || !draft.trim()}>
              <span className="sr-only">Send message</span>
              <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m4 5 16 7-16 7 3-7-3-7Zm3 7h13" /></svg>
            </button>
          </div>
        </form>
      </section>

      <button
        type="button"
        className="assistant-launcher"
        aria-label={open ? "Close SIZAS AI Assistant" : "Open SIZAS AI Assistant"}
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <BotAvatar status={botStatus} />
        {!open && <span className="assistant-launcher-label">Ask SIZAS</span>}
      </button>
    </div>
  );
}
