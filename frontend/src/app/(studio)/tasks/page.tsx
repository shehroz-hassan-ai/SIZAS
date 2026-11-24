"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import {
  EmptyPanel,
  ErrorPanel,
  formatDate,
  LoadingPanel,
  PageHeader,
  StatusBadge,
} from "@/components/ui";
import { ApiError, api, type AgentTask, type Project } from "@/lib/api";

export default function TasksPage() {
  const [tasks, setTasks] = useState<AgentTask[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [projectFilter, setProjectFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");

  const fetchActivity = useCallback(
    () => Promise.all([api.tasks(undefined, 200), api.projects()]),
    [],
  );

  useEffect(() => {
    let active = true;
    fetchActivity()
      .then(([nextTasks, nextProjects]) => {
        if (!active) return;
        setTasks(nextTasks);
        setProjects(nextProjects);
        setError(null);
      })
      .catch((reason: unknown) => {
        if (active) {
          setError(
            reason instanceof ApiError
              ? reason.message
              : "Task activity could not be loaded.",
          );
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [fetchActivity]);

  const retryTasks = async () => {
    setLoading(true);
    setError(null);
    try {
      const [nextTasks, nextProjects] = await fetchActivity();
      setTasks(nextTasks);
      setProjects(nextProjects);
    } catch (reason) {
      setError(
        reason instanceof ApiError
          ? reason.message
          : "Task activity could not be loaded.",
      );
    } finally {
      setLoading(false);
    }
  };

  const projectNames = useMemo(
    () => new Map(projects.map((project) => [project.id, project.name])),
    [projects],
  );
  const statuses = useMemo(
    () => Array.from(new Set(tasks.map((task) => task.status))).sort(),
    [tasks],
  );
  const filteredTasks = tasks.filter((task) => {
    const normalizedSearch = search.trim().toLocaleLowerCase();
    const projectName = projectNames.get(task.project_id) ?? "";
    return (
      (!normalizedSearch ||
        task.objective.toLocaleLowerCase().includes(normalizedSearch) ||
        projectName.toLocaleLowerCase().includes(normalizedSearch)) &&
      (!projectFilter || task.project_id === projectFilter) &&
      (!statusFilter || task.status === statusFilter)
    );
  });

  return (
    <div className="page-stack">
      <PageHeader
        eyebrow="TASK ACTIVITY"
        title="Agent tasks"
        description="Review persisted investigations and their current execution status."
        actions={<Link className="button button-primary" href="/workspace">New task</Link>}
      />

      <section className="panel task-filters" aria-label="Filter task activity">
        <label>
          Search tasks
          <input
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search objectives or projects"
          />
        </label>
        <label>
          Project
          <select value={projectFilter} onChange={(event) => setProjectFilter(event.target.value)}>
            <option value="">All projects</option>
            {projects.map((project) => (
              <option key={project.id} value={project.id}>{project.name}</option>
            ))}
          </select>
        </label>
        <label>
          Status
          <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
            <option value="">All statuses</option>
            {statuses.map((status) => (
              <option key={status} value={status}>{status.replaceAll("_", " ")}</option>
            ))}
          </select>
        </label>
      </section>

      {loading && <LoadingPanel label="Loading persisted agent activity…" />}
      {error && (
        <ErrorPanel
          message={error}
          onRetry={() => void retryTasks()}
        />
      )}
      {!loading && !error && tasks.length === 0 && (
        <EmptyPanel
          title="No agent tasks yet"
          description="Create an investigation in Copilot and its live status and history will appear here."
          action={<Link className="button button-primary" href="/workspace">Open Copilot</Link>}
        />
      )}
      {!loading && !error && tasks.length > 0 && filteredTasks.length === 0 && (
        <EmptyPanel
          title="No matching tasks"
          description="Adjust or clear your task filters to see more activity."
          action={
            <button
              className="button button-secondary"
              type="button"
              onClick={() => {
                setSearch("");
                setProjectFilter("");
                setStatusFilter("");
              }}
            >
              Clear filters
            </button>
          }
        />
      )}
      {!loading && !error && filteredTasks.length > 0 && (
        <section className="panel activity-panel">
          <div className="panel-heading">
            <div>
              <p className="eyebrow">PERSISTED HISTORY</p>
              <h2>Recent investigations</h2>
            </div>
            <span className="muted-count">{filteredTasks.length} shown · up to 200 latest</span>
          </div>
          <div className="activity-list">
            {filteredTasks.map((task) => (
              <Link className="activity-row" href={`/tasks/${task.id}`} key={task.id}>
                <span className="activity-glyph" aria-hidden="true">A</span>
                <span className="activity-copy">
                  <strong>{task.objective}</strong>
                  <span>
                    {projectNames.get(task.project_id) ?? "Project"} · Updated {formatDate(task.updated_at)}
                  </span>
                </span>
                <StatusBadge status={task.status} />
              </Link>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
