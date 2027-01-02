"use client";

import { useRef, useState } from "react";
import { useCan } from "@/components/shell";
import { Button, Card, ErrorNotice, Field, Select, Table } from "@/components/ui";
import { api, json } from "@/lib/api";
import { day, fileSize } from "@/lib/format";
import { useAction, useData } from "@/lib/hooks";
import type { Document, Project } from "@/lib/types";

const PAGE = 50;

export default function DocumentsPage() {
  const canWrite = useCan("documents:write");
  const canCreate = useCan("projects:write");
  const projects = useData<Project[]>("/projects?limit=200");
  const [projectId, setProjectId] = useState("");
  const [offset, setOffset] = useState(0);
  const filter = projectId ? `&project_id=${projectId}` : "";
  const documents = useData<Document[]>(`/documents?limit=${PAGE}&offset=${offset}${filter}`);
  const download = useAction();

  const open = (id: string) =>
    download.run(async () => {
      const { url } = await api<{ url: string }>(`/documents/${id}/download`);
      window.location.assign(url); // the answer is an attachment, so this page stays open
    });
  const names = new Map(projects.data?.map((project) => [project.id, project.name]));

  return (
    <>
      <h1 className="text-2xl font-semibold">Documents</h1>
      <ErrorNotice text={projects.error ?? documents.error ?? download.error} />
      <div className="grid gap-6 md:grid-cols-2">
        <Card title="Project">
          <Select
            label="Show documents of"
            value={projectId}
            onChange={(event) => {
              setProjectId(event.target.value);
              setOffset(0);
            }}
          >
            <option value="">All projects</option>
            {projects.data?.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </Select>
          {canCreate && (
            <NewProject
              onCreated={(project) => {
                projects.reload();
                setProjectId(project.id);
                setOffset(0);
              }}
            />
          )}
        </Card>
        {canWrite && (
          <Card title="Upload">
            <Upload key={projectId} projectId={projectId} onUploaded={documents.reload} />
          </Card>
        )}
      </div>
      <Card>
        <Table head={["Name", "Project", "Size", "Uploaded", "Readable by", ""]}>
          {documents.data?.map((document) => (
            <tr key={document.id}>
              <td className="max-w-xs truncate" title={document.name}>
                {document.name}
              </td>
              <td>{names.get(document.project_id)}</td>
              <td>{fileSize(document.size_bytes)}</td>
              <td>{day(document.created_at)}</td>
              <td>{document.access}</td>
              <td>
                <Button look="plain" onClick={() => open(document.id)} disabled={download.busy}>
                  Download
                </Button>
              </td>
            </tr>
          ))}
        </Table>
        {documents.data?.length === 0 && (
          <p className="text-sm text-stone-500">No documents here yet.</p>
        )}
        <div className="flex gap-2">
          {offset > 0 && (
            <Button look="plain" onClick={() => setOffset(offset - PAGE)}>
              Newer
            </Button>
          )}
          {documents.data?.length === PAGE && (
            <Button look="plain" onClick={() => setOffset(offset + PAGE)}>
              Older
            </Button>
          )}
        </div>
      </Card>
    </>
  );
}

function NewProject({ onCreated }: { onCreated: (project: Project) => void }) {
  const { busy, error, run } = useAction();
  const [name, setName] = useState("");
  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        void run(async () => {
          onCreated(await api<Project>("/projects", json("POST", { name })));
          setName("");
        });
      }}
    >
      <ErrorNotice text={error} />
      <Field
        label="New project"
        required
        maxLength={100}
        value={name}
        onChange={(event) => setName(event.target.value)}
      />
      <Button type="submit" look="plain" disabled={busy}>
        Create project
      </Button>
    </form>
  );
}

function Upload({ projectId, onUploaded }: { projectId: string; onUploaded: () => void }) {
  const { busy, error, run } = useAction();
  const input = useRef<HTMLInputElement>(null);
  if (!projectId) return <p className="text-sm text-stone-500">Choose a project first.</p>;
  return (
    <form
      className="space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        const file = input.current?.files?.[0];
        if (!file) return;
        void run(async () => {
          // The file itself is the body, so the browser sends it from disk piece by piece.
          await api(`/projects/${projectId}/documents?name=${encodeURIComponent(file.name)}`, {
            method: "POST",
            headers: { "content-type": file.type || "application/octet-stream" },
            body: file,
          });
          if (input.current) input.current.value = "";
          onUploaded();
        });
      }}
    >
      <ErrorNotice text={error} />
      <Field
        label="File"
        type="file"
        ref={input}
        required
        hint="Up to 50 MB. Everybody in the project can read it."
      />
      <Button type="submit" disabled={busy}>
        {busy ? "Uploading…" : "Upload"}
      </Button>
    </form>
  );
}
