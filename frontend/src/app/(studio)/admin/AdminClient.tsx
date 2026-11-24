"use client";

import { useEffect, useState } from "react";
import type { ReactNode } from "react";

import { useSession } from "@/components/StudioShell";
import {
  EmptyPanel,
  ErrorPanel,
  LoadingPanel,
  PageHeader,
  StatusBadge,
  formatDate,
} from "@/components/ui";
import {
  ApiError,
  api,
  type AdminActivity,
  type AdminHealth,
  type AdminPage,
  type AdminProject,
  type AdminSummary,
  type AdminTask,
  type AdminUser,
} from "@/lib/api";

const pageSize = 20;
const sections = [
  "Overview",
  "Users",
  "Projects",
  "Tasks",
  "System health",
  "Audit log",
] as const;
type AdminSection = (typeof sections)[number];

export default function AdminClient() {
  const { user } = useSession();
  const [section, setSection] = useState<AdminSection>("Overview");
  const [summary, setSummary] = useState<AdminSummary | null>(null);
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const [summaryLoading, setSummaryLoading] = useState(true);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    if (user.role !== "admin") return;
    let active = true;
    api.adminSummary()
      .then((result) => {
        if (active) setSummary(result);
      })
      .catch((reason: unknown) => {
        if (active) {
          setSummaryError(
            reason instanceof ApiError
              ? reason.message
              : "Administrator data could not be loaded.",
          );
        }
      })
      .finally(() => {
        if (active) setSummaryLoading(false);
      });
    return () => {
      active = false;
    };
  }, [reload, user.role]);

  if (user.role !== "admin") {
    return (
      <section className="panel detail-panel">
        <p className="eyebrow">RESTRICTED AREA</p>
        <h1>Administrator access required</h1>
        <p className="panel-copy">
          This account is not authorized to view application-wide information.
        </p>
      </section>
    );
  }

  const refreshOverview = () => {
    setSummary(null);
    setSummaryLoading(true);
    setSummaryError(null);
    setReload((value) => value + 1);
  };
  return (
    <div className="page-stack">
      <PageHeader
        eyebrow="ADMINISTRATION"
        title="Application management"
        description="Live operational data from the SIZAS database. Admin views are restricted and recorded."
        actions={
          <button
            className="button button-quiet"
            type="button"
            onClick={refreshOverview}
          >
            Refresh overview
          </button>
        }
      />
      <nav className="admin-tabs" aria-label="Administration sections" role="tablist">
        {sections.map((item) => (
          <button
            aria-selected={section === item}
            className={`admin-tab${section === item ? " admin-tab-active" : ""}`}
            key={item}
            onClick={() => setSection(item)}
            role="tab"
            type="button"
          >
            {item}
          </button>
        ))}
      </nav>

      {section === "Overview" && (
        <Overview
          error={summaryError}
          loading={summaryLoading}
          onOpenHealth={() => setSection("System health")}
          onRetry={refreshOverview}
          refreshKey={reload}
          summary={summary}
        />
      )}
      {section === "Users" && <UsersPanel />}
      {section === "Projects" && <ProjectsPanel />}
      {section === "Tasks" && <TasksPanel />}
      {section === "System health" && <HealthPanel />}
      {section === "Audit log" && <ActivityPanel />}
    </div>
  );
}

function Overview({
  summary,
  loading,
  error,
  onOpenHealth,
  onRetry,
  refreshKey,
}: {
  summary: AdminSummary | null;
  loading: boolean;
  error: string | null;
  onOpenHealth: () => void;
  onRetry: () => void;
  refreshKey: number;
}) {
  const [recentTasks, setRecentTasks] = useState<AdminPage<AdminTask> | null>(null);
  const [recentTasksError, setRecentTasksError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api.adminTasks({ limit: 8 })
      .then((result) => {
        if (active) setRecentTasks(result);
      })
      .catch((reason: unknown) => {
        if (active) {
          setRecentTasksError(
            reason instanceof ApiError
              ? reason.message
              : "Recent tasks could not be loaded.",
          );
        }
      });
    return () => {
      active = false;
    };
  }, [refreshKey]);

  if (loading && !summary) return <LoadingPanel label="Loading application metrics…" />;
  if (error) return <ErrorPanel message={error} onRetry={onRetry} />;
  if (!summary) return null;

  const taskStatuses = [
    { label: "Running", value: summary.running_tasks, status: "running" },
    { label: "Queued", value: summary.queued_tasks, status: "queued" },
    { label: "Awaiting approval", value: summary.awaiting_approval_tasks, status: "awaiting_approval" },
    { label: "Completed", value: summary.completed_tasks, status: "completed" },
    { label: "Failed", value: summary.failed_tasks, status: "failed" },
  ];
  const maxStatusCount = Math.max(1, ...taskStatuses.map(({ value }) => value));

  return (
    <div className="page-stack">
      <section className="metric-grid" aria-label="Application metrics">
        <Metric label="Registered users" value={summary.total_users} />
        <Metric label="Administrators" value={summary.total_admins} />
        <Metric label="Projects" value={summary.total_projects} />
        <Metric label="Agent tasks" value={summary.total_tasks} />
        <Metric label="Running" value={summary.running_tasks} tone="active" />
        <Metric label="Awaiting approval" value={summary.awaiting_approval_tasks} />
        <Metric label="Completed" value={summary.completed_tasks} tone="success" />
        <Metric label="Failed" value={summary.failed_tasks} tone="danger" />
        <Metric label="Queued" value={summary.queued_tasks} />
      </section>

      <div className="admin-overview-grid">
        <section className="panel admin-chart-panel">
          <div className="panel-heading">
            <div>
              <p className="eyebrow">TASK PIPELINE</p>
              <h2>Task status distribution</h2>
            </div>
            <span className="metric-detail">{summary.total_tasks.toLocaleString()} total</span>
          </div>
          <div className="admin-chart" role="img" aria-label="Current agent task status counts">
            {taskStatuses.map(({ label, value, status }) => (
              <div className="admin-chart-row" key={status}>
                <span>{label}</span>
                <div className="admin-bar-track">
                  <span
                    className={`admin-bar admin-bar-${status}`}
                    style={{ width: `${(value / maxStatusCount) * 100}%` }}
                  />
                </div>
                <strong>{value.toLocaleString()}</strong>
              </div>
            ))}
          </div>
          <p className="admin-note">Distribution reflects current database records; no sample data is used.</p>
        </section>
        <section className="panel admin-health-preview">
          <div className="panel-heading">
            <div>
              <p className="eyebrow">OPERATIONS</p>
              <h2>System status</h2>
            </div>
          </div>
          <p className="panel-copy">
            Check API, PostgreSQL, agent configuration, and database totals.
          </p>
          <button
            className="button button-quiet"
            type="button"
            onClick={onOpenHealth}
          >
            Open system health
          </button>
        </section>
      </div>

      <section className="panel">
        <div className="panel-heading">
          <div>
            <p className="eyebrow">LATEST EXECUTIONS</p>
            <h2>Recent task activity</h2>
          </div>
        </div>
        {recentTasksError && <p className="inline-error" role="alert">{recentTasksError}</p>}
        {!recentTasks && !recentTasksError && <LoadingPanel label="Loading recent tasks…" />}
        {recentTasks && <RecentTaskTable items={recentTasks.items} />}
        {recentTasks?.items.length === 0 && (
          <EmptyPanel
            title="No agent tasks yet"
            description="Task status updates will appear here when the agent workflow is used."
          />
        )}
      </section>
      <section className="panel">
        <p className="eyebrow">PRIVACY & ACCESS</p>
        <h2>Read-only administration</h2>
        <p className="panel-copy">
          This dashboard does not expose credentials, session tokens, project source archives,
          or task execution payloads. Project activity and session state are derived from
          existing records; no user roles or tasks can be changed here.
        </p>
      </section>
    </div>
  );
}

function Metric({
  label,
  value,
  tone,
}: {
  label: string;
  value: number;
  tone?: "active" | "success" | "danger";
}) {
  return (
    <div className={`metric-card${tone ? ` metric-${tone}` : ""}`}>
      <span className="metric-label">{label}</span>
      <strong className="metric-value">{value.toLocaleString()}</strong>
    </div>
  );
}

function RecentTaskTable({ items }: { items: AdminTask[] }) {
  if (!items.length) return null;
  return (
    <div className="admin-table-wrap">
      <table className="admin-table">
        <thead>
          <tr>
            <th>Task</th>
            <th>Project</th>
            <th>Owner</th>
            <th>Status</th>
            <th>Last updated</th>
          </tr>
        </thead>
        <tbody>
          {items.map((task) => (
            <tr key={task.id}>
              <td><span className="admin-table-sub admin-mono">{task.id}</span></td>
              <td>{task.project_name}</td>
              <td>{task.owner_name || task.owner_email}</td>
              <td><StatusBadge status={task.status} /></td>
              <td>{formatDate(task.updated_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function HealthStat({ label, value }: { label: string; value: number | null }) {
  return (
    <div className="admin-health-stat">
      <span className="metric-label">{label}</span>
      <strong className="metric-value">
        {value === null ? "Unavailable" : value.toLocaleString()}
      </strong>
    </div>
  );
}

function UsersPanel() {
  const [search, setSearch] = useState("");
  const [role, setRole] = useState<"all" | "user" | "admin">("all");
  const [sessionStatus, setSessionStatus] = useState<"all" | "active" | "inactive">("all");
  const [page, setPage] = useState(0);
  const [data, setData] = useState<AdminPage<AdminUser> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  const [selected, setSelected] = useState<AdminUser | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const timer = window.setTimeout(() => {
      setLoading(true);
      setError(null);
      api.adminUsers({
        search: search.trim() || undefined,
        role,
        sessionStatus,
        limit: pageSize,
        offset: page * pageSize,
      })
        .then((result) => {
          if (active) setData(result);
        })
        .catch((reason: unknown) => {
          if (active) {
            setError(
              reason instanceof ApiError
                ? reason.message
                : "Users could not be loaded.",
            );
          }
        })
        .finally(() => {
          if (active) setLoading(false);
        });
    }, 200);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [page, retry, role, search, sessionStatus]);

  const openDetails = async (id: string) => {
    setSelected(null);
    setDetailError(null);
    try {
      setSelected(await api.adminUser(id));
    } catch (reason) {
      setDetailError(
        reason instanceof ApiError ? reason.message : "User details could not be loaded.",
      );
    }
  };

  return (
    <section className="panel admin-list-panel">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">DIRECTORY</p>
          <h2>User management</h2>
          <p className="panel-copy">
            Account enable/disable state is not stored by this application; the status filter
            below reflects current valid sessions only.
          </p>
        </div>
        <span className="metric-detail">{data?.total ?? 0} users</span>
      </div>
      <div className="admin-toolbar">
        <label>
          <span>Search name or email</span>
          <input
            aria-label="Search users"
            maxLength={100}
            onChange={(event) => {
              setSearch(event.target.value);
              setPage(0);
            }}
            placeholder="Search users…"
            value={search}
          />
        </label>
        <label>
          <span>Role</span>
          <select
            aria-label="Filter users by role"
            onChange={(event) => {
              setRole(event.target.value as typeof role);
              setPage(0);
            }}
            value={role}
          >
            <option value="all">All roles</option>
            <option value="admin">Administrator</option>
            <option value="user">Normal user</option>
          </select>
        </label>
        <label>
          <span>Session status</span>
          <select
            aria-label="Filter users by session status"
            onChange={(event) => {
              setSessionStatus(event.target.value as typeof sessionStatus);
              setPage(0);
            }}
            value={sessionStatus}
          >
            <option value="all">All sessions</option>
            <option value="active">Active session</option>
            <option value="inactive">No active session</option>
          </select>
        </label>
      </div>
      {error && <ErrorPanel message={error} onRetry={() => setRetry((value) => value + 1)} />}
      {loading && !data && <LoadingPanel label="Loading users…" />}
      {!loading && !error && data?.items.length === 0 && (
        <EmptyPanel title="No users found" description="Try changing the search or filters." />
      )}
      {data && data.items.length > 0 && (
        <>
          <div className="admin-table-wrap">
            <table className="admin-table">
              <thead>
                <tr>
                  <th>User</th>
                  <th>Role</th>
                  <th>Registered</th>
                  <th>Projects</th>
                  <th>Tasks</th>
                  <th>Session</th>
                  <th><span className="sr-only">Details</span></th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((item) => (
                  <tr key={item.id}>
                    <td>
                      <strong>{item.full_name || "SIZAS user"}</strong>
                      <span className="admin-table-sub">{item.email}</span>
                    </td>
                    <td><StatusBadge status={item.role} /></td>
                    <td>{formatDate(item.created_at)}</td>
                    <td>{item.project_count.toLocaleString()}</td>
                    <td>
                      <strong>{item.total_tasks.toLocaleString()}</strong>
                      <span className="admin-table-sub">
                        {item.completed_tasks} complete · {item.failed_tasks} failed
                      </span>
                    </td>
                    <td><StatusBadge status={item.session_status} /></td>
                    <td>
                      <button
                        className="text-link"
                        type="button"
                        onClick={() => void openDetails(item.id)}
                      >
                        View
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination
            limit={data.limit}
            offset={data.offset}
            total={data.total}
            onPage={(next) => setPage(next)}
          />
        </>
      )}
      {detailError && <p className="inline-error" role="alert">{detailError}</p>}
      {selected && <UserDetails user={selected} onClose={() => setSelected(null)} />}
    </section>
  );
}

function UserDetails({ user, onClose }: { user: AdminUser; onClose: () => void }) {
  return (
    <div className="admin-modal-backdrop" onClick={onClose}>
      <section
        aria-labelledby="admin-user-details-title"
        aria-modal="true"
        className="panel admin-modal"
        onClick={(event) => event.stopPropagation()}
        role="dialog"
      >
        <div className="panel-heading">
          <div>
            <p className="eyebrow">USER DETAILS</p>
            <h2 id="admin-user-details-title">{user.full_name || "SIZAS user"}</h2>
          </div>
          <button className="button button-quiet" onClick={onClose} type="button">Close</button>
        </div>
        <p className="panel-copy">{user.email}</p>
        <dl className="admin-detail-grid">
          <Detail label="Role"><StatusBadge status={user.role} /></Detail>
          <Detail label="Current session"><StatusBadge status={user.session_status} /></Detail>
          <Detail label="Registered">{formatDate(user.created_at)}</Detail>
          <Detail label="Last sign-in">{formatDate(user.last_login)}</Detail>
          <Detail label="Projects">{user.project_count.toLocaleString()}</Detail>
          <Detail label="Tasks">{user.total_tasks.toLocaleString()}</Detail>
          <Detail label="Completed tasks">{user.completed_tasks.toLocaleString()}</Detail>
          <Detail label="Failed tasks">{user.failed_tasks.toLocaleString()}</Detail>
          <Detail label="Running tasks">{user.running_tasks.toLocaleString()}</Detail>
          <Detail label="Queued tasks">{user.queued_tasks.toLocaleString()}</Detail>
          <Detail label="Awaiting approval">{user.awaiting_approval_tasks.toLocaleString()}</Detail>
        </dl>
      </section>
    </div>
  );
}

function Detail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function ProjectsPanel() {
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(0);
  const [data, setData] = useState<AdminPage<AdminProject> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    const timer = window.setTimeout(() => {
      setLoading(true);
      setError(null);
      api.adminProjects({
        search: search.trim() || undefined,
        limit: pageSize,
        offset: page * pageSize,
      })
        .then((result) => {
          if (active) setData(result);
        })
        .catch((reason: unknown) => {
          if (active) setError(reason instanceof ApiError ? reason.message : "Projects could not be loaded.");
        })
        .finally(() => {
          if (active) setLoading(false);
        });
    }, 200);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [page, retry, search]);

  return (
    <section className="panel admin-list-panel">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">WORKSPACES</p>
          <h2>Project overview</h2>
          <p className="panel-copy">
            Source archives and project contents are not exposed. Activity is derived from task statuses.
          </p>
        </div>
        <span className="metric-detail">{data?.total ?? 0} projects</span>
      </div>
      <div className="admin-toolbar admin-toolbar-single">
        <label>
          <span>Search project or owner</span>
          <input
            aria-label="Search projects"
            maxLength={100}
            onChange={(event) => {
              setSearch(event.target.value);
              setPage(0);
            }}
            placeholder="Search projects…"
            value={search}
          />
        </label>
      </div>
      {error && <ErrorPanel message={error} onRetry={() => setRetry((value) => value + 1)} />}
      {loading && !data && <LoadingPanel label="Loading projects…" />}
      {!loading && !error && data?.items.length === 0 && (
        <EmptyPanel title="No projects found" description="Try a different search." />
      )}
      {data && data.items.length > 0 && (
        <>
          <div className="admin-table-wrap">
            <table className="admin-table">
              <thead>
                <tr>
                  <th>Project</th>
                  <th>Owner</th>
                  <th>Created</th>
                  <th>Agent tasks</th>
                  <th>Current activity</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((project) => (
                  <tr key={project.id}>
                    <td>
                      <strong>{project.name}</strong>
                      <span className="admin-table-sub admin-mono">{project.id}</span>
                    </td>
                    <td>
                      <strong>{project.owner_name || "SIZAS user"}</strong>
                      <span className="admin-table-sub">{project.owner_email}</span>
                    </td>
                    <td>{formatDate(project.created_at)}</td>
                    <td>{project.task_count.toLocaleString()}</td>
                    <td><StatusBadge status={project.current_activity} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination
            limit={data.limit}
            offset={data.offset}
            total={data.total}
            onPage={setPage}
          />
        </>
      )}
    </section>
  );
}

function TasksPanel() {
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState<
    "all" | "queued" | "running" | "completed" | "failed" | "awaiting_approval"
  >("all");
  const [page, setPage] = useState(0);
  const [data, setData] = useState<AdminPage<AdminTask> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    const timer = window.setTimeout(() => {
      setLoading(true);
      setError(null);
      api.adminTasks({
        search: search.trim() || undefined,
        status,
        limit: pageSize,
        offset: page * pageSize,
      })
        .then((result) => {
          if (active) setData(result);
        })
        .catch((reason: unknown) => {
          if (active) setError(reason instanceof ApiError ? reason.message : "Tasks could not be loaded.");
        })
        .finally(() => {
          if (active) setLoading(false);
        });
    }, 200);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [page, retry, search, status]);

  return (
    <section className="panel admin-list-panel">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">EXECUTION MONITOR</p>
          <h2>Agent tasks</h2>
          <p className="panel-copy">
            Read-only view. Tasks are never started, cancelled, or modified from this dashboard.
          </p>
        </div>
        <span className="metric-detail">{data?.total ?? 0} tasks</span>
      </div>
      <div className="admin-toolbar">
        <label>
          <span>Search title, project, owner, or ID</span>
          <input
            aria-label="Search tasks"
            maxLength={100}
            onChange={(event) => {
              setSearch(event.target.value);
              setPage(0);
            }}
            placeholder="Search tasks…"
            value={search}
          />
        </label>
        <label>
          <span>Task status</span>
          <select
            aria-label="Filter tasks by status"
            onChange={(event) => {
              setStatus(event.target.value as typeof status);
              setPage(0);
            }}
            value={status}
          >
            <option value="all">All statuses</option>
            <option value="running">Running</option>
            <option value="queued">Queued</option>
            <option value="completed">Completed</option>
            <option value="failed">Failed</option>
            <option value="awaiting_approval">Awaiting approval</option>
          </select>
        </label>
      </div>
      {error && <ErrorPanel message={error} onRetry={() => setRetry((value) => value + 1)} />}
      {loading && !data && <LoadingPanel label="Loading tasks…" />}
      {!loading && !error && data?.items.length === 0 && (
        <EmptyPanel title="No tasks found" description="Try another status or search." />
      )}
      {data && data.items.length > 0 && (
        <>
          <div className="admin-table-wrap">
            <table className="admin-table admin-task-table">
              <thead>
                <tr>
                  <th>Task</th>
                  <th>Project / owner</th>
                  <th>Status</th>
                  <th>Approval</th>
                  <th>Created</th>
                  <th>Completed</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((task) => (
                  <tr key={task.id}>
                    <td>
                      <strong className="admin-task-title">{task.title}</strong>
                      <span className="admin-table-sub admin-mono">{task.id}</span>
                    </td>
                    <td>
                      <strong>{task.project_name}</strong>
                      <span className="admin-table-sub">{task.owner_name || task.owner_email}</span>
                    </td>
                    <td><StatusBadge status={task.status} /></td>
                    <td><StatusBadge status={task.approval_status} /></td>
                    <td>{formatDate(task.created_at)}</td>
                    <td>{task.completed_at ? formatDate(task.completed_at) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pagination
            limit={data.limit}
            offset={data.offset}
            total={data.total}
            onPage={setPage}
          />
        </>
      )}
      <p className="admin-note">
        Completion time uses the task record&apos;s terminal update timestamp; this legacy model has no separate completion field.
      </p>
    </section>
  );
}

function HealthPanel() {
  const [health, setHealth] = useState<AdminHealth | null>(null);
  const [backendHealth, setBackendHealth] = useState<string>("checking");
  const [publicDatabaseHealth, setPublicDatabaseHealth] = useState<string>("checking");
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    const checkFrontendHealth = async () => {
      try {
        const response = await fetch("/api/health", { cache: "no-store" });
        const body = await response.json() as { status?: string; database?: string };
        if (active) setBackendHealth(response.ok && body.status === "ok" ? "available" : "unavailable");
        if (active) {
          setPublicDatabaseHealth(
            body.database === "ok" ? "available" : "unavailable",
          );
        }
      } catch {
        if (active) {
          setBackendHealth("unavailable");
          setPublicDatabaseHealth("unavailable");
        }
      }
    };
    void checkFrontendHealth();
    api.adminHealth()
      .then((result) => {
        if (active) setHealth(result);
      })
      .catch((reason: unknown) => {
        if (active) {
          setError(
            reason instanceof ApiError
              ? reason.message
              : "System status could not be loaded.",
          );
        }
      });
    return () => {
      active = false;
    };
  }, [retry]);

  const refresh = () => {
    setError(null);
    setHealth(null);
    setBackendHealth("checking");
    setPublicDatabaseHealth("checking");
    setRetry((value) => value + 1);
  };

  return (
    <section className="panel">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">OPERATIONS</p>
          <h2>System health</h2>
          <p className="panel-copy">
            Connectivity checks and aggregate database counts. Agent status reports configuration,
            not a live Gemini provider test.
          </p>
        </div>
        <button className="button button-quiet" onClick={refresh} type="button">
          Check again
        </button>
      </div>
      {error && <ErrorPanel message={error} onRetry={refresh} />}
      {!health && !error && <LoadingPanel label="Checking system health…" />}
      <div className="admin-health-grid">
        <HealthCard label="Backend / API" value={backendHealth} />
        <HealthCard
          label="PostgreSQL"
          value={health?.database === "available" ? "available" : publicDatabaseHealth}
        />
        <HealthCard label="Agent configuration" value={health?.agent_execution ?? "checking"} />
      </div>
      {health && (
        <div className="admin-db-stats">
          <HealthStat label="Registered users" value={health.total_users} />
          <HealthStat label="Projects" value={health.total_projects} />
          <HealthStat label="Agent tasks" value={health.total_tasks} />
        </div>
      )}
      <p className="admin-note">
        Counts are omitted by the API when PostgreSQL is unavailable. No environment variables or credentials are displayed.
      </p>
    </section>
  );
}

function HealthCard({ label, value }: { label: string; value: string }) {
  return (
    <div className="admin-health-card">
      <span>{label}</span>
      <StatusBadge status={value} />
    </div>
  );
}

function ActivityPanel() {
  const [data, setData] = useState<AdminPage<AdminActivity> | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [page, setPage] = useState(0);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let active = true;
    api.adminActivity({ limit: pageSize, offset: page * pageSize })
      .then((result) => {
        if (active) setData(result);
      })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof ApiError ? reason.message : "Audit log could not be loaded.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [page, retry]);

  const reloadPage = () => {
    setLoading(true);
    setError(null);
    setRetry((value) => value + 1);
  };

  return (
    <section className="panel admin-list-panel">
      <div className="panel-heading">
        <div>
          <p className="eyebrow">PERSISTENT ACTIVITY</p>
          <h2>Audit log</h2>
          <p className="panel-copy">
            Successful admin views and session sign-in/sign-out events. Session tokens and request contents are never stored here.
          </p>
        </div>
        <button className="button button-quiet" onClick={reloadPage} type="button">
          Refresh
        </button>
      </div>
      {error && <ErrorPanel message={error} onRetry={reloadPage} />}
      {loading && !data && <LoadingPanel label="Loading audit events…" />}
      {!loading && !error && data?.items.length === 0 && (
        <EmptyPanel title="No audit events" description="Administrative and authentication activity will appear here." />
      )}
      {data && data.items.length > 0 && (
        <>
          <ActivityTable items={data.items} />
          <Pagination
            limit={data.limit}
            offset={data.offset}
            total={data.total}
            onPage={(next) => {
              setLoading(true);
              setError(null);
              setPage(next);
            }}
          />
        </>
      )}
      <p className="admin-note">
        Existing sessions created before this audit timestamp was introduced do not have a reconstructable sign-in time.
      </p>
    </section>
  );
}

function ActivityTable({
  items,
  compact = false,
}: {
  items: AdminActivity[];
  compact?: boolean;
}) {
  if (!items.length) return null;
  return (
    <div className="admin-table-wrap">
      <table className="admin-table">
        <thead>
          <tr>
            <th>Event</th>
            <th>Actor</th>
            {!compact && <th>Target</th>}
            <th>Result</th>
            <th>Time</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.id}>
              <td><strong>{item.event_type.replaceAll(".", " ")}</strong></td>
              <td>
                <strong>{item.actor_name || "SIZAS user"}</strong>
                <span className="admin-table-sub">{item.actor_email || "Account unavailable"}</span>
              </td>
              {!compact && (
                <td>
                  <span>{item.target_type || "—"}</span>
                  {item.target_id && <span className="admin-table-sub admin-mono">{item.target_id}</span>}
                </td>
              )}
              <td><StatusBadge status={item.result} /></td>
              <td>{formatDate(item.timestamp)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Pagination({
  total,
  limit,
  offset,
  onPage,
}: {
  total: number;
  limit: number;
  offset: number;
  onPage: (page: number) => void;
}) {
  const currentPage = Math.floor(offset / limit);
  const pageCount = Math.ceil(total / limit);
  if (pageCount <= 1) return null;
  return (
    <div className="admin-pagination">
      <span>
        Showing {offset + 1}–{Math.min(offset + limit, total)} of {total}
      </span>
      <div>
        <button
          className="button button-quiet"
          disabled={currentPage === 0}
          onClick={() => onPage(currentPage - 1)}
          type="button"
        >
          Previous
        </button>
        <span>Page {currentPage + 1} of {pageCount}</span>
        <button
          className="button button-quiet"
          disabled={currentPage + 1 >= pageCount}
          onClick={() => onPage(currentPage + 1)}
          type="button"
        >
          Next
        </button>
      </div>
    </div>
  );
}
