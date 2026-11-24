"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import { EmptyPanel, ErrorPanel, formatDate, LoadingPanel, PageHeader, StatusBadge } from "@/components/ui";
import { ApiError, api, type AgentStep, type AgentTask, type CodeChange, type ExecutionLog, type ProjectFileVersion, type TaskReport } from "@/lib/api";

export default function TaskDetailsPage() {
  const { taskId } = useParams<{ taskId: string }>();
  const [task, setTask] = useState<AgentTask | null>(null);
  const [steps, setSteps] = useState<AgentStep[]>([]);
  const [logs, setLogs] = useState<ExecutionLog[]>([]);
  const [changes, setChanges] = useState<CodeChange[]>([]);
  const [report, setReport] = useState<TaskReport | null>(null);
  const [history, setHistory] = useState<ProjectFileVersion[]>([]);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [viewingVersion, setViewingVersion] = useState<string | null>(null);
  const [versionContents, setVersionContents] = useState<Record<string, string>>({});
  const [loadingVersion, setLoadingVersion] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [actingOnChange, setActingOnChange] = useState<string | null>(null);
  const [viewingCode, setViewingCode] = useState<string | null>(null);
  const [codeFiles, setCodeFiles] = useState<Record<string, string>>({});
  const [loadingCode, setLoadingCode] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [nextTask, nextSteps, nextLogs, nextChanges, nextReport] = await Promise.all([
        api.task(taskId),
        api.steps(taskId),
        api.logs(taskId),
        api.changes(taskId),
        api.report(taskId).catch((reason: unknown) => {
          if (reason instanceof ApiError && reason.status === 404) return null;
          throw reason;
        }),
      ]);
      let nextHistory: ProjectFileVersion[] = [];
      try {
        nextHistory = await api.projectHistory(nextTask.project_id);
        setHistoryError(null);
      } catch (reason) {
        setHistoryError(reason instanceof ApiError ? reason.message : "Change history could not be loaded.");
      }
      setTask(nextTask);
      setSteps(nextSteps);
      setLogs(nextLogs);
      setChanges(nextChanges);
      setReport(nextReport);
      setHistory(nextHistory);
      setError(null);
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "Task details could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [taskId]);

  useEffect(() => {
    let active = true;
    const loadTask = async () => {
      try {
        const [nextTask, nextSteps, nextLogs, nextChanges, nextReport] = await Promise.all([
          api.task(taskId),
          api.steps(taskId),
          api.logs(taskId),
          api.changes(taskId),
          api.report(taskId).catch((reason: unknown) => {
            if (reason instanceof ApiError && reason.status === 404) return null;
            throw reason;
          }),
        ]);
        if (!active) return;
        let nextHistory: ProjectFileVersion[] = [];
        try {
          nextHistory = await api.projectHistory(nextTask.project_id);
          if (active) setHistoryError(null);
        } catch (reason) {
          if (active) {
            setHistoryError(reason instanceof ApiError ? reason.message : "Change history could not be loaded.");
          }
        }
        if (!active) return;
        setTask(nextTask);
        setSteps(nextSteps);
        setLogs(nextLogs);
        setChanges(nextChanges);
        setReport(nextReport);
        setHistory(nextHistory);
        setError(null);
      } catch (reason) {
        if (active) setError(reason instanceof ApiError ? reason.message : "Task details could not be loaded.");
      } finally {
        if (active) setLoading(false);
      }
    };
    void loadTask();
    return () => { active = false; };
  }, [taskId]);

  useEffect(() => {
    if (!starting && task?.status !== "running" && task?.status !== "awaiting_approval") return;
    const interval = window.setInterval(() => { void refresh(); }, 2000);
    return () => window.clearInterval(interval);
  }, [refresh, starting, task?.status]);

  const startTask = async () => {
    setStarting(true);
    setActionError(null);
    try {
      await api.startTask(taskId);
      await refresh();
    } catch (reason) {
      setActionError(reason instanceof ApiError ? reason.message : "The agent could not start this task.");
      await refresh();
    } finally {
      setStarting(false);
    }
  };

  const decideChange = async (change: CodeChange, decision: "approve" | "reject") => {
    const message = decision === "approve"
      ? `Apply the proposed change to ${change.file_path}? The original file will be backed up.`
      : `Reject the proposed change to ${change.file_path}?`;
    if (!window.confirm(message)) return;
    setActingOnChange(change.id);
    setActionError(null);
    try {
      if (decision === "approve") await api.approveChange(taskId, change.id);
      else await api.rejectChange(taskId, change.id);
      await refresh();
    } catch (reason) {
      setActionError(reason instanceof ApiError ? reason.message : `The change could not be ${decision === "approve" ? "approved" : "rejected"}.`);
    } finally {
      setActingOnChange(null);
    }
  };

  const toggleCodeView = async (filePath: string) => {
    if (!task) return;
    const fileKey = `${task.project_id}:${filePath}`;
    if (viewingCode === fileKey) {
      setViewingCode(null);
      return;
    }
    setViewingCode(fileKey);
    if (Object.prototype.hasOwnProperty.call(codeFiles, fileKey)) return;
    setLoadingCode(fileKey);
    setActionError(null);
    try {
      const file = await api.projectFile(task.project_id, filePath);
      setCodeFiles((current) => ({ ...current, [fileKey]: file.content }));
    } catch (reason) {
      setViewingCode((current) => current === fileKey ? null : current);
      setActionError(reason instanceof ApiError ? reason.message : "The project file could not be loaded.");
    } finally {
      setLoadingCode((current) => current === fileKey ? null : current);
    }
  };

  const toggleVersionView = async (version: ProjectFileVersion) => {
    if (!task) return;
    if (viewingVersion === version.id) {
      setViewingVersion(null);
      return;
    }
    setViewingVersion(version.id);
    if (Object.prototype.hasOwnProperty.call(versionContents, version.id)) return;
    setLoadingVersion(version.id);
    setHistoryError(null);
    try {
      const detail = await api.projectFileVersion(task.project_id, version.id);
      if (detail.content === undefined || detail.content === null) {
        throw new ApiError("The saved file version did not include source content.", 500);
      }
      const content = detail.content;
      setVersionContents((current) => ({ ...current, [version.id]: content }));
    } catch (reason) {
      setViewingVersion((current) => current === version.id ? null : current);
      setHistoryError(reason instanceof ApiError ? reason.message : "The saved file version could not be loaded.");
    } finally {
      setLoadingVersion((current) => current === version.id ? null : current);
    }
  };

  if (loading) return <LoadingPanel label="Loading agent execution history…" />;
  if (error || !task) return <ErrorPanel message={error ?? "Task could not be loaded."} onRetry={() => void refresh()} />;

  const currentStep = [...steps].reverse().find((step) => step.status === "running") ?? steps.at(-1);
  const activeTool = currentStep?.input_data?.tool_name;
  const stage = task.status === "awaiting_approval"
    ? "Approval pending"
    : typeof activeTool === "string"
      ? activeTool.replaceAll("_", " ")
      : currentStep?.step_type.replaceAll("_", " ") ?? task.status.replaceAll("_", " ");
  const verificationInProgress =
    task.status === "running" &&
    currentStep?.step_type === "tool_call" &&
    activeTool === "verify_objective";
  const verificationPassed =
    task.result_data?.verified === true || report?.report_data?.verified === true;
  const verificationFailed =
    task.status === "failed" ||
    task.result_data?.verified === false ||
    report?.report_data?.verified === false;
  const verificationResult = verificationPassed
    ? "Passed"
    : verificationFailed
      ? "Failed"
      : "Incomplete";
  const agentResumed = logs.some((log) => /agent execution resumed|agent resumed after/i.test(log.message));
  const approvalPending = task.status === "awaiting_approval" && changes.some((change) => change.status === "proposed");
  const appliedFiles = [...new Set(
    changes.filter((change) => change.status === "applied").map((change) => change.file_path),
  )];

  return (
    <div className="page-stack">
      <PageHeader
        eyebrow="AGENT TASK"
        title={task.objective}
        description={`Created ${formatDate(task.created_at)} · Project ${task.project_id}`}
        actions={<StatusBadge status={task.status} />}
      />
      {actionError && <p className="alert alert-error" role="alert">{actionError}</p>}

      <section className="panel task-control-panel">
        <div><p className="eyebrow">EXECUTION</p><h2>{task.status === "running" || starting ? "Agent is working" : task.status.replaceAll("_", " ")}</h2><p className="panel-copy">Progress below reflects persisted agent steps and tool results—not simulated activity.</p></div>
        {task.status === "queued" && <button className="button button-primary" type="button" onClick={() => void startTask()} disabled={starting}>{starting ? "Starting agent…" : "Run with Gemini"}</button>}
        {task.status === "running" && !starting && <button className="button button-secondary" type="button" onClick={() => void startTask()}>Resume if interrupted</button>}
        {changes.some((change) => change.status === "applied") && <a className="button button-secondary" href={api.projectArchiveDownloadUrl(task.project_id)} download>Download Project ZIP</a>}
        {(task.status === "running" || starting) && <span className="execution-note"><span className="spinner" />Live progress refreshes automatically</span>}
      </section>

      <section className="panel detail-panel" aria-label="Execution status details">
        <div className="panel-heading"><div><p className="eyebrow">LIVE STATUS</p><h2>Execution status</h2></div></div>
        <div className="activity-list">
          <div className="activity-row"><span aria-hidden="true">{task.status === "failed" ? "✕" : "●"}</span><strong>Current execution stage</strong><span>{stage}</span></div>
          <div className="activity-row"><span aria-hidden="true">{approvalPending ? "⌛" : "○"}</span><strong>Approval pending</strong><span>{approvalPending ? "Yes" : "No"}</span></div>
          <div className="activity-row"><span aria-hidden="true">{appliedFiles.length ? "✓" : "○"}</span><strong>Changes applied</strong><span>{appliedFiles.length ? `${appliedFiles.length} file${appliedFiles.length === 1 ? "" : "s"}` : "None"}</span></div>
          <div className="activity-row"><span aria-hidden="true">{agentResumed ? "↻" : "○"}</span><strong>Agent resumed</strong><span>{agentResumed ? "Yes" : "Not yet"}</span></div>
          <div className="activity-row"><span aria-hidden="true">{verificationInProgress ? "◌" : "○"}</span><strong>Verification in progress</strong><span>{verificationInProgress ? "Yes" : "No"}</span></div>
          <div className="activity-row"><span aria-hidden="true">{verificationPassed ? "✓" : verificationFailed ? "✕" : "…"}</span><strong>Verification result</strong><span>{verificationResult}</span></div>
        </div>
        {appliedFiles.length > 0 && <div className="file-list" aria-label="Modified files">
          {appliedFiles.map((filePath) => (
            <span key={filePath}>
              <code>{filePath}</code>{" "}
              <a href={api.projectFileDownloadUrl(task.project_id, filePath)} download>Download file</a>
            </span>
          ))}
        </div>}
      </section>

      <section className="panel detail-panel">
        <div className="panel-heading"><div><p className="eyebrow">EXECUTION PLAN</p><h2>{task.plan?.title ?? "Plan and progress"}</h2></div><span className="muted-count">{steps.length} persisted steps</span></div>
        {task.plan?.steps?.length ? <ol className="plan-list">{task.plan.steps.map((step, index) => <li key={`${index}-${step}`}><span>{index + 1}</span>{step}</li>)}</ol> : <p className="panel-copy">The plan will appear when the agent begins analysis.</p>}
      </section>

      <section className="panel detail-panel">
        <div className="panel-heading"><div><p className="eyebrow">PROJECT HISTORY</p><h2>Change History</h2></div><span className="muted-count">{history.length} saved versions</span></div>
        {historyError && <p className="alert alert-error" role="alert">{historyError}</p>}
        {!historyError && history.length === 0
          ? <p className="panel-copy">Approved file versions will appear here.</p>
          : <div className="activity-list">{history.map((version) => (
            <div className="activity-row" key={version.id}>
              <span aria-hidden="true">▤</span>
              <span className="activity-copy"><strong>{version.file_path}</strong><span>{formatDate(version.created_at)}</span></span>
              <button className="button button-secondary" type="button" onClick={() => void toggleVersionView(version)} disabled={loadingVersion === version.id}>
                {loadingVersion === version.id ? "Loading…" : viewingVersion === version.id ? "Hide version" : "View version"}
              </button>
              {viewingVersion === version.id && (
                <pre className="code-diff"><code>{versionContents[version.id] ?? ""}</code></pre>
              )}
            </div>
          ))}</div>}
      </section>

      <section className="panel detail-panel">
        <div className="panel-heading"><div><p className="eyebrow">PROJECT CONTEXT</p><h2>Retrieved source evidence</h2></div></div>
        {steps.filter((step) => step.step_type === "retrieval").length === 0
          ? <p className="panel-copy">Retrieved source references will appear as the agent indexes and searches this project.</p>
          : steps.filter((step) => step.step_type === "retrieval").map((step) => (
            <RetrievedEvidence key={step.id} step={step} />
          ))}
      </section>

      <section className="panel detail-panel">
        <div className="panel-heading"><div><p className="eyebrow">OBSERVE · PLAN · EXECUTE · VERIFY</p><h2>Execution history</h2></div></div>
        {steps.length === 0 ? <EmptyPanel title="No execution steps yet" description="Start the task to see actual planning, tool selection, results, and verification." /> : (
          <div className="timeline">
            {steps.map((step) => <article className="timeline-item" key={step.id}>
              <div className="timeline-marker">{step.sequence}</div>
              <div className="timeline-content">
                <div className="panel-heading"><h3>{step.step_type.replaceAll("_", " ")}</h3><StatusBadge status={step.status} /></div>
                <p className="muted-count">{step.started_at ? formatDate(step.started_at) : "Not started"}</p>
                {step.input_data && <JsonBlock title="Input" value={step.input_data} />}
                {step.output_data && <JsonBlock title="Result" value={step.output_data} />}
              </div>
            </article>)}
          </div>
        )}
      </section>

      <section className="panel detail-panel">
        <div className="panel-heading"><div><p className="eyebrow">EXPLICIT APPROVAL</p><h2>Proposed code changes</h2></div><span className="muted-count">{changes.length} changes</span></div>
        {changes.length === 0 ? <p className="panel-copy">No proposed code changes.</p> : changes.map((change) => {
          const fileKey = `${task.project_id}:${change.file_path}`;
          return (
            <article className="change-card" key={change.id}>
              <div className="panel-heading"><div><code>{change.file_path}</code><p className="muted-count">Proposed {formatDate(change.created_at)}</p></div><StatusBadge status={change.status} /></div>
              <details className="json-block"><summary>View Diff</summary><pre className="code-diff"><code>{change.diff}</code></pre></details>
              {change.status === "applied" && <div className="form-actions">
                <button className="button button-secondary" type="button" onClick={() => void toggleCodeView(change.file_path)} disabled={loadingCode === fileKey}>
                  {loadingCode === fileKey ? "Loading code…" : viewingCode === fileKey ? "Hide Code" : "View Code"}
                </button>
                <a className="button button-secondary" href={api.projectFileDownloadUrl(task.project_id, change.file_path)} download>Download File</a>
              </div>}
              {viewingCode === fileKey && <div className="retrieved-source">
                <div className="panel-heading"><h3>Updated project file</h3><code>{change.file_path}</code></div>
                {loadingCode === fileKey
                  ? <p className="panel-copy">Loading file content…</p>
                  : codeFiles[fileKey] !== undefined && <pre className="code-diff"><code>{codeFiles[fileKey]}</code></pre>}
              </div>}
              {change.status === "proposed" && task.status === "awaiting_approval" && <div className="form-actions">
                <button className="button button-secondary" type="button" disabled={actingOnChange !== null} onClick={() => void decideChange(change, "reject")}>{actingOnChange === change.id ? "Updating…" : "Reject"}</button>
                <button className="button button-primary" type="button" disabled={actingOnChange !== null} onClick={() => void decideChange(change, "approve")}>{actingOnChange === change.id ? "Updating…" : "Approve and apply"}</button>
              </div>}
            </article>
          );
        })}
      </section>

      <section className="panel detail-panel">
        <div className="panel-heading"><div><p className="eyebrow">FINAL REPORT</p><h2>Verification outcome</h2></div></div>
        {report ? <><p className="report-summary">{report.summary}</p>{report.report_data && <JsonBlock title="Report details" value={report.report_data} />}</> : <p className="panel-copy">The report becomes available when the agent completes verification.</p>}
      </section>

      <section className="panel detail-panel">
        <div className="panel-heading"><div><p className="eyebrow">APPLICATION LOG</p><h2>Execution logs</h2></div><span className="muted-count">{logs.length} entries</span></div>
        {logs.length === 0 ? <p className="panel-copy">No execution logs.</p> : <div className="log-list">{logs.map((log) => <div className="log-row" key={log.id}><StatusBadge status={log.level} /><span>{log.message}</span><time>{formatDate(log.created_at)}</time></div>)}</div>}
      </section>
      <Link className="text-link" href={`/projects/${task.project_id}`}>← Back to project</Link>
    </div>
  );
}

function JsonBlock({ title, value }: { title: string; value: Record<string, unknown> }) {
  return <details className="json-block"><summary>{title}</summary><pre>{JSON.stringify(value, null, 2)}</pre></details>;
}

function RetrievedEvidence({ step }: { step: AgentStep }) {
  const contexts = Array.isArray(step.output_data?.contexts)
    ? step.output_data.contexts
    : [];
  return (
    <article className="timeline-content">
      <div className="panel-heading">
        <h3>{step.status === "succeeded" ? "Retrieved project context" : "Retrieval unavailable"}</h3>
        <StatusBadge status={step.status} />
      </div>
      {typeof step.output_data?.error === "string" && <p className="panel-copy">{step.output_data.error}</p>}
      {contexts.map((item, index) => {
        if (typeof item !== "object" || item === null || Array.isArray(item)) return null;
        const context = item as Record<string, unknown>;
        const path = typeof context.file_path === "string" ? context.file_path : "Unknown file";
        const start = typeof context.line_start === "number" ? context.line_start : "?";
        const end = typeof context.line_end === "number" ? context.line_end : "?";
        return (
          <div className="retrieved-source" key={`${step.id}-${index}`}>
            <div className="panel-heading">
              <code>{path}:{start}-{end}</code>
              {typeof context.similarity === "number" && <span className="muted-count">Similarity {context.similarity.toFixed(3)}</span>}
            </div>
            {typeof context.content === "string" && <pre className="code-diff"><code>{context.content}</code></pre>}
          </div>
        );
      })}
    </article>
  );
}
