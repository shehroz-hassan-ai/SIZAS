"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";

import { EmptyPanel, ErrorPanel, formatDate, LoadingPanel, PageHeader, StatusBadge } from "@/components/ui";
import { ApiError, api, type AgentConfiguration, type AgentTask, type Project } from "@/lib/api";

const checkLabels: Record<string, string> = {
  python_tests: "Python tests",
  python_compile: "Python compilation",
  frontend_tests: "Frontend tests",
  frontend_lint: "Frontend lint",
  frontend_typecheck: "TypeScript checks",
  frontend_build: "Production build",
};

export default function AgentWorkspacePage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const selectedProjectId = searchParams.get("project") ?? "";
  const [projects, setProjects] = useState<Project[]>([]);
  const [recentTasks, setRecentTasks] = useState<AgentTask[]>([]);
  const [configuration, setConfiguration] = useState<AgentConfiguration | null>(null);
  const [projectId, setProjectId] = useState(selectedProjectId);
  const [objective, setObjective] = useState("");
  const [approvedChecks, setApprovedChecks] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    let active = true;
    Promise.all([api.projects(), api.agentConfiguration(), api.tasks(undefined, 8)])
      .then(([nextProjects, nextConfiguration, nextTasks]) => {
        if (!active) return;
        setProjects(nextProjects);
        setConfiguration(nextConfiguration);
        setRecentTasks(nextTasks);
        if (!nextProjects.some((project) => project.id === selectedProjectId)) {
          setProjectId(nextProjects[0]?.id ?? "");
        }
      })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof ApiError ? reason.message : "Agent workspace could not be loaded.");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [selectedProjectId]);

  const submitTask = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const task = await api.createTask({ project_id: projectId, objective, approved_checks: approvedChecks });
      router.push(`/tasks/${task.id}`);
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "The agent task could not be created.");
      setSubmitting(false);
    }
  };

  if (loading) return <LoadingPanel label="Preparing your agent workspace…" />;
  if (error && !configuration) return <ErrorPanel message={error} onRetry={() => window.location.reload()} />;
  if (projects.length === 0) {
    return <EmptyPanel title="Create a project first" description="The agent operates only within a project workspace that belongs to you." action={<Link className="button button-primary" href="/projects">Create a project</Link>} />;
  }

  return (
    <div className="page-stack">
      <PageHeader eyebrow="SIZAS COPILOT" title="Start an investigation" description="Describe the outcome you need. The existing Gemini and LangGraph agent inspects your project, selects tools dynamically, and reports persisted verification results." />
      {error && <p className="alert alert-error" role="alert">{error}</p>}
      <section className="panel task-compose-panel">
        <form className="form-stack" onSubmit={(event) => void submitTask(event)}>
          <label>Project
            <select required value={projectId} onChange={(event) => setProjectId(event.target.value)}>
              {projects.map((project) => <option key={project.id} value={project.id}>{project.name}</option>)}
            </select>
          </label>
          <label>Task objective
            <textarea required minLength={1} maxLength={configuration?.max_input_chars ?? 16000} rows={7} value={objective} onChange={(event) => setObjective(event.target.value)} placeholder="Describe the bug or code outcome. Include expected behavior and any relevant context." />
            <span className="field-hint">Up to {(configuration?.max_input_chars ?? 16000).toLocaleString()} characters. The agent has no shell access and can only use approved project tools.</span>
          </label>
          <fieldset className="check-list">
            <legend>Validation checks <span className="optional-label">Optional; explicitly approved to run</span></legend>
            <div className="check-grid">
              {(configuration?.approved_checks ?? []).map((check) => (
                <label className="checkbox-row" key={check}>
                  <input type="checkbox" checked={approvedChecks.includes(check)} onChange={(event) => setApprovedChecks((current) => event.target.checked ? [...current, check] : current.filter((value) => value !== check))} />
                  {checkLabels[check] ?? check}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="execution-note"><span className="status-dot" /><span>Safety limits: {configuration?.max_iterations} reasoning iterations · {configuration?.max_tool_calls} tool calls · private project workspace</span></div>
          <div className="form-actions">
            <button className="button button-primary" type="submit" disabled={submitting || !projectId || !objective.trim()}>{submitting ? "Creating task…" : "Create agent task"}</button>
          </div>
        </form>
      </section>
      <section className="panel activity-panel">
        <div className="panel-heading">
          <div><p className="eyebrow">COPILOT ACTIVITY</p><h2>Recent investigations</h2></div>
          <span className="muted-count">{recentTasks.length} recent</span>
        </div>
        {recentTasks.length === 0 ? (
          <EmptyPanel title="No investigations yet" description="Your submitted Copilot tasks and their real execution status will appear here." />
        ) : (
          <div className="activity-list">
            {recentTasks.map((task) => (
              <Link className="activity-row" href={`/tasks/${task.id}`} key={task.id}>
                <span className="activity-glyph">C</span>
                <span className="activity-copy">
                  <strong>{task.objective}</strong>
                  <span>{formatDate(task.updated_at)}</span>
                </span>
                <StatusBadge status={task.status} />
              </Link>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
