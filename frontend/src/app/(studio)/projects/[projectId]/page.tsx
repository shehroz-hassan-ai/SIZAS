"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type ChangeEvent, type FormEvent } from "react";

import { EmptyPanel, ErrorPanel, formatDate, LoadingPanel, PageHeader, StatusBadge } from "@/components/ui";
import { ApiError, api, type AgentTask, type Project, type ProjectFileInput, type ProjectWorkspace } from "@/lib/api";

export default function ProjectDetailsPage() {
  const { projectId } = useParams<{ projectId: string }>();
  const router = useRouter();
  const [project, setProject] = useState<Project | null>(null);
  const [workspace, setWorkspace] = useState<ProjectWorkspace | null>(null);
  const [tasks, setTasks] = useState<AgentTask[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [inputTarget, setInputTarget] = useState<"current" | "new">("current");
  const [newProjectName, setNewProjectName] = useState("");
  const [sourceFiles, setSourceFiles] = useState<File[]>([]);
  const [pasteFileName, setPasteFileName] = useState("");
  const [pasteLanguage, setPasteLanguage] = useState("");
  const [pastedCode, setPastedCode] = useState("");
  const [indexing, setIndexing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [nextProject, nextWorkspace, nextTasks] = await Promise.all([
        api.project(projectId),
        api.projectWorkspace(projectId),
        api.tasks(projectId),
      ]);
      setProject(nextProject);
      setName(nextProject.name);
      setDescription(nextProject.description ?? "");
      setWorkspace(nextWorkspace);
      setTasks(nextTasks);
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "Project details could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    let active = true;
    Promise.all([
      api.project(projectId),
      api.projectWorkspace(projectId),
      api.tasks(projectId),
    ])
      .then(([nextProject, nextWorkspace, nextTasks]) => {
        if (!active) return;
        setProject(nextProject);
        setName(nextProject.name);
        setDescription(nextProject.description ?? "");
        setWorkspace(nextWorkspace);
        setTasks(nextTasks);
      })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof ApiError ? reason.message : "Project details could not be loaded.");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [projectId]);

  const saveProject = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSaving(true);
    setActionError(null);
    try {
      const updated = await api.updateProject(projectId, { name, description: description || null });
      setProject(updated);
      setEditing(false);
      setNotice("Project details saved.");
    } catch (reason) {
      setActionError(reason instanceof ApiError ? reason.message : "Project could not be updated.");
    } finally {
      setSaving(false);
    }
  };

  const deleteProject = async () => {
    if (!window.confirm("Delete this project and its associated agent tasks? This cannot be undone.")) return;
    setActionError(null);
    try {
      await api.deleteProject(projectId);
      router.replace("/projects");
    } catch (reason) {
      setActionError(reason instanceof ApiError ? reason.message : "Project could not be deleted.");
    }
  };

  const uploadArchive = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setUploading(true);
    setActionError(null);
    setNotice(null);
    try {
      const result = await api.uploadProjectArchive(projectId, file);
      setNotice(`Imported ${result.files_imported} files; skipped ${result.files_skipped}.`);
      const nextWorkspace = await api.projectWorkspace(projectId);
      setWorkspace(nextWorkspace);
    } catch (reason) {
      setActionError(reason instanceof ApiError ? reason.message : "The archive could not be imported.");
    } finally {
      setUploading(false);
    }
  };

  const saveSourceFiles = async (files: ProjectFileInput[]): Promise<boolean> => {
    if (inputTarget === "new" && !newProjectName.trim()) {
      setActionError("Enter a name for the new project.");
      return false;
    }
    setUploading(true);
    setActionError(null);
    setNotice(null);
    try {
      if (inputTarget === "new") {
        const created = await api.createProjectFromFiles({
          name: newProjectName.trim(),
          files,
        });
        router.push(`/projects/${created.id}`);
        return true;
      }
      const result = await api.addProjectFiles(projectId, files);
      setNotice(`Added ${result.files_imported} files to this project.`);
      setWorkspace(await api.projectWorkspace(projectId));
      return true;
    } catch (reason) {
      setActionError(reason instanceof ApiError ? reason.message : "Project files could not be saved.");
      return false;
    } finally {
      setUploading(false);
    }
  };

  const uploadSourceFiles = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    if (!workspace) return;
    if (sourceFiles.length === 0) {
      setActionError("Choose at least one source file.");
      return;
    }
    if (sourceFiles.some((file) => file.size > workspace.max_file_bytes)) {
      setActionError(`Each source file must be at most ${workspace.max_file_bytes} bytes.`);
      return;
    }
    const totalBytes = sourceFiles.reduce((total, file) => total + file.size, 0);
    if (totalBytes > workspace.max_archive_bytes) {
      setActionError(`Selected files must total at most ${workspace.max_archive_bytes} bytes.`);
      return;
    }
    let files: ProjectFileInput[];
    try {
      files = await Promise.all(
        sourceFiles.map(async (file) => ({
          path: file.name,
          content: await file.text(),
        })),
      );
    } catch (reason) {
      setActionError(reason instanceof Error ? `Selected file could not be read: ${reason.message}` : "Selected files could not be read as text.");
      return;
    }
    if (await saveSourceFiles(files)) {
      setSourceFiles([]);
      form.reset();
    }
  };

  const savePastedCode = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const fileName = pasteFileName.trim();
    const extension = pasteLanguage || "txt";
    const path = /\.[A-Za-z0-9]+$/.test(fileName) ? fileName : `${fileName}.${extension}`;
    if (await saveSourceFiles([{ path, content: pastedCode }])) setPastedCode("");
  };

  const indexWorkspace = async () => {
    setIndexing(true);
    setActionError(null);
    setNotice(null);
    try {
      const result = await api.indexProject(projectId);
      setNotice(
        `Indexed ${result.chunks_indexed} chunks from ${result.files_seen} files using ${result.vector_storage}.`,
      );
    } catch (reason) {
      setActionError(reason instanceof ApiError ? reason.message : "Project retrieval indexing failed.");
    } finally {
      setIndexing(false);
    }
  };

  if (loading) return <LoadingPanel label="Loading project workspace…" />;
  if (error || !project || !workspace) {
    return <ErrorPanel message={error ?? "Project could not be loaded."} onRetry={() => void load()} />;
  }

  return (
    <div className="page-stack">
      <PageHeader
        eyebrow="PROJECT WORKSPACE"
        title={project.name}
        description={project.description || "Inspect source files and review project agent tasks."}
        actions={
          <>
            <Link className="button button-secondary" href="/projects">All projects</Link>
            <Link className="button button-primary" href={`/workspace?project=${project.id}`}>New agent task</Link>
          </>
        }
      />
      {notice && <p className="alert alert-success" role="status">{notice}</p>}
      {actionError && <p className="alert alert-error" role="alert">{actionError}</p>}

      <section className="panel detail-panel">
        <div className="panel-heading">
          <div><p className="eyebrow">PROJECT DETAILS</p><h2>Configuration</h2></div>
          <button className="button button-secondary" type="button" onClick={() => setEditing((value) => !value)}>
            {editing ? "Cancel edit" : "Edit project"}
          </button>
        </div>
        {editing ? (
          <form className="form-stack" onSubmit={(event) => void saveProject(event)}>
            <label>Project name<input required maxLength={160} value={name} onChange={(event) => setName(event.target.value)} /></label>
            <label>Description<textarea rows={3} maxLength={4000} value={description} onChange={(event) => setDescription(event.target.value)} /></label>
            <div className="form-actions">
              <button className="button button-primary" type="submit" disabled={saving}>{saving ? "Saving…" : "Save changes"}</button>
            </div>
          </form>
        ) : (
          <div className="project-meta">
            <span>Created {formatDate(project.created_at)}</span>
            <span>Updated {formatDate(project.updated_at)}</span>
          </div>
        )}
      </section>

      <section className="panel detail-panel">
        <div className="panel-heading">
          <div><p className="eyebrow">SOURCE FILES</p><h2>Private project workspace</h2></div>
          <span className="muted-count">{workspace.file_count} files</span>
        </div>
        <p className="panel-copy">Upload a ZIP archive to give the agent source files to inspect. Archives are extracted into this user-owned workspace; sensitive files and unsupported file types are skipped.</p>
        <div className="form-stack">
          <label>
            Save source input to
            <select value={inputTarget} onChange={(event) => setInputTarget(event.target.value === "new" ? "new" : "current")}>
              <option value="current">This project</option>
              <option value="new">Create a new project</option>
            </select>
          </label>
          {inputTarget === "new" && (
            <label>
              New project name
              <input required maxLength={160} value={newProjectName} onChange={(event) => setNewProjectName(event.target.value)} />
            </label>
          )}
        </div>
        <form className="form-stack" onSubmit={(event) => void uploadSourceFiles(event)}>
          <label>
            Upload one or more source files
            <input
              aria-label="Choose source files"
              type="file"
              multiple
              accept=".bat,.c,.cfg,.cpp,.css,.go,.gradle,.h,.html,.hpp,.ini,.java,.js,.jsx,.json,.md,.ps1,.py,.pyi,.rs,.sh,.sql,.toml,.ts,.tsx,.txt,.xml,.yaml,.yml,Dockerfile,LICENSE,Makefile,README"
              disabled={uploading}
              onChange={(event) => setSourceFiles(Array.from(event.target.files ?? []))}
            />
          </label>
          <button className="button button-secondary" type="submit" disabled={uploading || sourceFiles.length === 0}>
            {uploading ? "Saving files…" : inputTarget === "new" ? "Create project from files" : "Add files to project"}
          </button>
        </form>
        <form className="form-stack" onSubmit={(event) => void savePastedCode(event)}>
          <label>
            File name
            <input required maxLength={160} value={pasteFileName} onChange={(event) => setPasteFileName(event.target.value)} placeholder="example.py" />
          </label>
          <label>
            Language <span className="optional-label">Optional</span>
            <select value={pasteLanguage} onChange={(event) => setPasteLanguage(event.target.value)}>
              <option value="">Infer from file name (or use .txt)</option>
              <option value="py">Python</option>
              <option value="js">JavaScript</option>
              <option value="ts">TypeScript</option>
              <option value="html">HTML</option>
              <option value="css">CSS</option>
              <option value="json">JSON</option>
              <option value="md">Markdown</option>
              <option value="txt">Plain text</option>
            </select>
          </label>
          <label>
            Paste code
            <textarea required rows={8} value={pastedCode} onChange={(event) => setPastedCode(event.target.value)} />
          </label>
          <button className="button button-secondary" type="submit" disabled={uploading}>
            {uploading ? "Saving code…" : inputTarget === "new" ? "Create project from code" : "Add code to project"}
          </button>
        </form>
        {workspace.file_count === 0 && (
          <label className="button button-primary upload-button">
            {uploading ? "Importing archive…" : "Choose ZIP archive"}
            <input aria-label="Choose ZIP archive" type="file" accept=".zip,application/zip" disabled={uploading} onChange={(event) => void uploadArchive(event)} />
          </label>
        )}
        {workspace.file_count > 0 && (
          <>
            <div className="file-list">
              {workspace.sample_files.map((path) => <code key={path}>{path}</code>)}
              {workspace.truncated && <span className="muted-count">Additional files are present.</span>}
            </div>
            <div className="form-actions">
              <button className="button button-secondary" type="button" onClick={() => void indexWorkspace()} disabled={indexing}>
                {indexing ? "Indexing source…" : "Index for agent retrieval"}
              </button>
            </div>
            <p className="field-hint">Embeddings are private to this project. The installed PostgreSQL server lacks pgvector, so retrieval uses scoped exact cosine ranking over stored BYTEA vectors.</p>
          </>
        )}
        {workspace.file_count === 0 && (
          <p className="muted-count">Archive size limit: {Math.floor(workspace.max_archive_bytes / 1_000_000)} MB · Per-file limit: {Math.floor(workspace.max_file_bytes / 1024)} KB</p>
        )}
      </section>

      <section className="panel detail-panel">
        <div className="panel-heading">
          <div><p className="eyebrow">PROJECT ACTIVITY</p><h2>Agent tasks</h2></div>
          <span className="muted-count">{tasks.length} tasks</span>
        </div>
        {tasks.length === 0 ? (
          <EmptyPanel title="No tasks for this project" description="Start an investigation from the agent workspace." action={<Link className="button button-primary" href={`/workspace?project=${project.id}`}>Create task</Link>} />
        ) : (
          <div className="activity-list">
            {tasks.map((task) => (
              <Link className="activity-row" href={`/tasks/${task.id}`} key={task.id}>
                <span className="activity-glyph">A</span>
                <span className="activity-copy"><strong>{task.objective}</strong><span>Updated {formatDate(task.updated_at)}</span></span>
                <StatusBadge status={task.status} />
              </Link>
            ))}
          </div>
        )}
      </section>

      <div className="danger-zone">
        <div><strong>Delete project</strong><span>Removes the project and its associated tasks.</span></div>
        <button className="button button-danger" type="button" onClick={() => void deleteProject()}>Delete project</button>
      </div>
    </div>
  );
}
