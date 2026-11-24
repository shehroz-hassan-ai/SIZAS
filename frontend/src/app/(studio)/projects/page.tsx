"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";

import { PageHeader, LoadingPanel, EmptyPanel, ErrorPanel, formatDate } from "@/components/ui";
import { ApiError, api, type Project } from "@/lib/api";

export default function ProjectsPage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [formOpen, setFormOpen] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const loadProjects = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setProjects(await api.projects());
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "Projects could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    api.projects()
      .then((data) => { if (active) setProjects(data); })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof ApiError ? reason.message : "Projects could not be loaded.");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, []);

  const createProject = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setFormError(null);
    setSaving(true);
    try {
      await api.createProject({ name, description: description || undefined });
      setName("");
      setDescription("");
      setFormOpen(false);
      await loadProjects();
    } catch (reason) {
      setFormError(reason instanceof ApiError ? reason.message : "Project could not be created.");
    } finally {
      setSaving(false);
    }
  };

  const filteredProjects = projects.filter((project) => {
    const searchText = search.trim().toLocaleLowerCase();
    return (
      !searchText ||
      project.name.toLocaleLowerCase().includes(searchText) ||
      (project.description ?? "").toLocaleLowerCase().includes(searchText)
    );
  });

  return (
    <div className="page-stack">
      <PageHeader
        eyebrow="YOUR WORK"
        title="Projects"
        description="Keep repositories and their agent investigations organized."
        actions={
          <button
            className="button button-primary"
            type="button"
            onClick={() => setFormOpen((open) => !open)}
          >
            {formOpen ? "Close form" : "New project"}
          </button>
        }
      />

      {formOpen && (
        <section className="panel form-panel" aria-labelledby="create-project-heading">
          <div className="panel-heading">
            <div>
              <p className="eyebrow">NEW WORKSPACE</p>
              <h2 id="create-project-heading">Create a project</h2>
            </div>
          </div>
          <form className="project-form-grid" onSubmit={(event) => void createProject(event)}>
            <label>
              Project name
              <input
                autoFocus
                maxLength={160}
                required
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="e.g. Payments API"
              />
            </label>
            <label>
              Description <span className="optional-label">Optional</span>
              <textarea
                maxLength={4000}
                rows={3}
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                placeholder="What does this project do?"
              />
            </label>
            {formError && <p className="field-error" role="alert">{formError}</p>}
            <div className="form-actions">
              <button
                className="button button-secondary"
                type="button"
                onClick={() => setFormOpen(false)}
                disabled={saving}
              >
                Cancel
              </button>
              <button className="button button-primary" type="submit" disabled={saving}>
                {saving ? "Creating…" : "Create project"}
              </button>
            </div>
          </form>
        </section>
      )}

      {loading && <LoadingPanel label="Loading your projects…" />}
      {error && <ErrorPanel message={error} onRetry={() => void loadProjects()} />}
      {!loading && !error && projects.length > 0 && (
        <label className="project-search">
          Search projects
          <input
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search by project name or description"
          />
        </label>
      )}
      {!loading && !error && projects.length === 0 && (
        <EmptyPanel
          title="No projects yet"
          description="Create a project workspace, then add a ZIP archive of its source."
          action={
            <button className="button button-primary" onClick={() => setFormOpen(true)} type="button">
              Create your first project
            </button>
          }
        />
      )}
      {!loading && !error && projects.length > 0 && filteredProjects.length === 0 && (
        <EmptyPanel
          title="No matching projects"
          description="Try a different search term or clear your search."
          action={
            <button className="button button-secondary" type="button" onClick={() => setSearch("")}>
              Clear search
            </button>
          }
        />
      )}
      {!loading && !error && filteredProjects.length > 0 && (
        <section className="project-grid" aria-label="Your projects">
          {filteredProjects.map((project) => (
            <Link className="project-card panel" href={`/projects/${project.id}`} key={project.id}>
              <div className="project-card-top">
                <span className="project-symbol" aria-hidden="true">P</span>
                <span className="project-updated">Updated {formatDate(project.updated_at)}</span>
              </div>
              <h2>{project.name}</h2>
              <p>{project.description || "No description added."}</p>
              <span className="project-card-link">Open project <span aria-hidden="true">→</span></span>
            </Link>
          ))}
        </section>
      )}
    </div>
  );
}
