"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useRouter } from "next/navigation";

import { api, type DashboardSummary } from "@/lib/api";
import { ApiError } from "@/lib/api";
import { EmptyPanel, ErrorPanel, formatDate, LoadingPanel, PageHeader, StatusBadge } from "@/components/ui";
import { useSession } from "@/components/StudioShell";

export default function DashboardClient() {
  const router = useRouter();
  const { user } = useSession();
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [projectFormOpen, setProjectFormOpen] = useState(false);
  const [projectName, setProjectName] = useState("");
  const [projectDescription, setProjectDescription] = useState("");
  const [savingProject, setSavingProject] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const loadSummary = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setSummary(await api.dashboard());
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "Dashboard data could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    api.dashboard()
      .then((data) => { if (active) setSummary(data); })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof ApiError ? reason.message : "Dashboard data could not be loaded.");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  const createProject = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setFormError(null);
    setSavingProject(true);
    try {
      const project = await api.createProject({
        name: projectName,
        description: projectDescription || undefined,
      });
      router.push(`/projects/${project.id}`);
    } catch (reason) {
      setFormError(reason instanceof ApiError ? reason.message : "Project could not be created.");
    } finally {
      setSavingProject(false);
    }
  };

  return (
    <div className="page-stack">
      <PageHeader
        eyebrow="OVERVIEW"
        title={`Good to see you${user.full_name ? `, ${user.full_name.split(/\s+/)[0]}` : ""}.`}
        description={`A clear view of your projects and agent work. Signed in as ${user.email}.`}
        actions={
          <>
            <Link className="button button-secondary" href="/projects">All projects</Link>
            <Link className="button button-primary" href="/workspace">New agent task</Link>
          </>
        }
      />

      {loading && <LoadingPanel label="Loading live dashboard data…" />}
      {error && <ErrorPanel message={error} onRetry={() => void loadSummary()} />}
      {!loading && summary && (
        <>
          <section className="metric-grid" aria-label="Task statistics">
            <Metric label="Projects" value={summary.total_projects} detail="Your workspaces" />
            <Metric label="Agent tasks" value={summary.total_tasks} detail="All recorded tasks" />
            <Metric label="Completed" value={summary.completed_tasks} detail="Verified outcomes" tone="success" />
            <Metric label="Running" value={summary.running_tasks} detail="Currently executing" tone="active" />
            <Metric label="Failed" value={summary.failed_tasks} detail="Require attention" tone="danger" />
          </section>

          <div className="dashboard-grid">
            <section className="panel activity-panel">
              <div className="panel-heading">
                <div>
                  <p className="eyebrow">RECENT ACTIVITY</p>
                  <h2>Agent tasks</h2>
                </div>
                <span className="muted-count">{summary.recent_tasks.length} recent</span>
              </div>
              {summary.recent_tasks.length === 0 ? (
                <EmptyPanel
                  title="No agent activity yet"
                  description="Create a project and give the agent a focused task to get started."
                  action={<Link className="text-link" href="/workspace">Open agent workspace</Link>}
                />
              ) : (
                <div className="activity-list">
                  {summary.recent_tasks.map((task) => (
                    <Link className="activity-row" href={`/tasks/${task.id}`} key={task.id}>
                      <span className="activity-glyph">A</span>
                      <span className="activity-copy">
                        <strong>{task.title}</strong>
                        <span>{task.project_name} · {formatDate(task.updated_at)}</span>
                      </span>
                      <StatusBadge status={task.status} />
                    </Link>
                  ))}
                </div>
              )}
            </section>

            <section className="panel quick-panel">
              <p className="eyebrow">QUICK START</p>
              <h2>Build a project workspace</h2>
              <p className="panel-copy">
                Create a project, add its source archive, then describe the issue you want investigated.
              </p>
              {!projectFormOpen ? (
                <button
                  className="button button-primary button-wide"
                  type="button"
                  onClick={() => setProjectFormOpen(true)}
                >
                  Create project
                </button>
              ) : (
                <form className="form-stack" onSubmit={(event) => void createProject(event)}>
                  <label>
                    Project name
                    <input
                      autoFocus
                      maxLength={160}
                      required
                      value={projectName}
                      onChange={(event) => setProjectName(event.target.value)}
                    />
                  </label>
                  <label>
                    Description <span className="optional-label">Optional</span>
                    <textarea
                      maxLength={4000}
                      rows={3}
                      value={projectDescription}
                      onChange={(event) => setProjectDescription(event.target.value)}
                    />
                  </label>
                  {formError && <p className="field-error" role="alert">{formError}</p>}
                  <div className="form-actions">
                    <button
                      className="button button-secondary"
                      type="button"
                      onClick={() => setProjectFormOpen(false)}
                      disabled={savingProject}
                    >
                      Cancel
                    </button>
                    <button className="button button-primary" type="submit" disabled={savingProject}>
                      {savingProject ? "Creating…" : "Create project"}
                    </button>
                  </div>
                </form>
              )}
              {summary.awaiting_approval_tasks > 0 && (
                <div className="pending-note">
                  <strong>{summary.awaiting_approval_tasks}</strong>
                  <span>task{summary.awaiting_approval_tasks === 1 ? "" : "s"} waiting for your code approval</span>
                </div>
              )}
              {summary.queued_tasks > 0 && (
                <div className="pending-note">
                  <strong>{summary.queued_tasks}</strong>
                  <span>queued task{summary.queued_tasks === 1 ? "" : "s"}</span>
                </div>
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
}

function Metric({
  label,
  value,
  detail,
  tone = "default",
}: {
  label: string;
  value: number;
  detail: string;
  tone?: "default" | "success" | "active" | "danger";
}) {
  return (
    <div className={`metric-card metric-${tone}`}>
      <span className="metric-label">{label}</span>
      <strong className="metric-value">{value.toLocaleString()}</strong>
      <span className="metric-detail">{detail}</span>
    </div>
  );
}
