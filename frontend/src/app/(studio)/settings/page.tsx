"use client";

import Image from "next/image";
import { useEffect, useState } from "react";

import { LoadingPanel, PageHeader } from "@/components/ui";
import { api, type AgentConfiguration } from "@/lib/api";
import { useSession } from "@/components/StudioShell";

export default function SettingsPage() {
  const { user } = useSession();
  const [configuration, setConfiguration] = useState<AgentConfiguration | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api.agentConfiguration()
      .then((value) => { if (active) setConfiguration(value); })
      .catch(() => { if (active) setError("Agent configuration could not be loaded."); });
    return () => { active = false; };
  }, []);

  return (
    <div className="page-stack">
      <PageHeader eyebrow="PREFERENCES" title="Settings" description="Account and execution information for your SIZAS workspace." />
      <section className="panel detail-panel">
        <div className="panel-heading"><div><p className="eyebrow">ACCOUNT</p><h2>User profile</h2></div></div>
        {user.profile_image && <Image className="profile-image" src={user.profile_image} alt="" width={44} height={44} unoptimized referrerPolicy="no-referrer" />}
        <dl className="settings-list"><div><dt>Name</dt><dd>{user.full_name || "Not provided by Google"}</dd></div><div><dt>Email</dt><dd>{user.email}</dd></div><div><dt>Account ID</dt><dd><code>{user.id}</code></dd></div></dl>
        <p className="field-hint">Profile details are managed by your Google account.</p>
      </section>
      <section className="panel detail-panel">
        <div className="panel-heading"><div><p className="eyebrow">AGENT SAFETY</p><h2>Execution configuration</h2></div></div>
        {error && <p className="alert alert-error" role="alert">{error}</p>}
        {!configuration && !error ? <LoadingPanel label="Loading agent limits…" /> : configuration && <dl className="settings-list">
          <div><dt>Workspace isolation</dt><dd>{configuration.workspace_scope}</dd></div>
          <div><dt>Maximum reasoning iterations</dt><dd>{configuration.max_iterations}</dd></div>
          <div><dt>Maximum tool calls per task</dt><dd>{configuration.max_tool_calls}</dd></div>
          <div><dt>Tool timeout</dt><dd>{configuration.tool_timeout_seconds} seconds</dd></div>
          <div><dt>Maximum inspected files</dt><dd>{configuration.max_files}</dd></div>
          <div><dt>Maximum inspected file size</dt><dd>{Math.floor(configuration.max_file_bytes / 1024)} KB</dd></div>
          <div><dt>Embedding model</dt><dd>{configuration.embedding_model}</dd></div>
          <div><dt>Vector retrieval</dt><dd>{configuration.vector_storage}</dd></div>
          <div><dt>Retrieval chunks per project</dt><dd>{configuration.rag_max_chunks}</dd></div>
          <div><dt>Retrieved context per decision</dt><dd>{configuration.rag_top_k} chunks</dd></div>
        </dl>}
        <p className="field-hint">Execution limits are configured by the application operator. API keys and server credentials are never displayed here.</p>
      </section>
      <section className="panel detail-panel">
        <div className="panel-heading"><div><p className="eyebrow">APPLICATION</p><h2>SIZAS Studio</h2></div></div>
        <p className="panel-copy">Authenticated code intelligence for project inspection, tool-driven debugging, explicit code-change approvals, and outcome verification.</p>
      </section>
    </div>
  );
}
