"use client";

import { DownloadIcon, FileTextIcon, FolderPlusIcon, UploadIcon } from "lucide-react";
import { useState } from "react";
import { DataTable, ErrorNotice, Field, PageTitle, Section, Select } from "@/components/blocks";
import { FormDialog } from "@/components/form-dialog";
import { useCan } from "@/components/shell";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { TableCell, TableRow } from "@/components/ui/table";
import { api, json } from "@/lib/api";
import { day, fileSize } from "@/lib/format";
import { useAction, useData } from "@/lib/hooks";
import { type Document, type Project, READERS } from "@/lib/types";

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

  const show = (id: string) => {
    setProjectId(id);
    setOffset(0);
  };
  const open = (id: string) =>
    download.run(async () => {
      const { url } = await api<{ url: string }>(`/documents/${id}/download`);
      window.location.assign(url); // the answer is an attachment, so this page stays open
    });
  const names = new Map(projects.data?.map((project) => [project.id, project.name]));
  const options = projects.data?.map((project) => (
    <option key={project.id} value={project.id}>
      {project.name}
    </option>
  ));

  return (
    <>
      <PageTitle
        title="Documents"
        actions={
          <>
            {canCreate && (
              <NewProject
                onCancel={projects.reload}
                onCreated={(project) => {
                  projects.reload();
                  show(project.id);
                }}
              />
            )}
            {canWrite && (
              <Upload
                projectId={projectId}
                options={options}
                onCancel={documents.reload}
                onUploaded={(id) => {
                  show(id);
                  documents.reload();
                }}
              />
            )}
          </>
        }
      >
        You see only what you may read. Even admins cannot open other documents.
      </PageTitle>
      <ErrorNotice text={projects.error ?? documents.error ?? download.error} />
      <Section>
        <Label className="flex-wrap">
          <span className="font-normal text-muted-foreground">Show documents of</span>
          <NativeSelect value={projectId} onChange={(event) => show(event.target.value)}>
            <option value="">All projects</option>
            {options}
          </NativeSelect>
        </Label>
        <DataTable
          head={["Name", "Project", "Size", "Uploaded", "Who can read it", ""]}
          rows={documents.data}
          failed={Boolean(documents.error)}
          empty={
            canWrite ? "No documents here yet. Upload the first one." : "No documents here yet."
          }
        >
          {(document) => (
            <TableRow key={document.id}>
              <TableCell className="max-w-xs font-medium" title={document.name}>
                <span className="flex items-center gap-2">
                  <FileTextIcon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                  <span className="truncate">{document.name}</span>
                </span>
              </TableCell>
              <TableCell>{names.get(document.project_id)}</TableCell>
              <TableCell className="tabular-nums">{fileSize(document.size_bytes)}</TableCell>
              <TableCell>{day(document.created_at)}</TableCell>
              <TableCell>{READERS[document.access]}</TableCell>
              <TableCell className="text-right">
                <Button variant="ghost" onClick={() => open(document.id)} disabled={download.busy}>
                  <DownloadIcon aria-hidden />
                  Download
                </Button>
              </TableCell>
            </TableRow>
          )}
        </DataTable>
        {(offset > 0 || documents.data?.length === PAGE) && (
          <div className="flex gap-2">
            {offset > 0 && (
              <Button variant="outline" onClick={() => setOffset(offset - PAGE)}>
                Newer
              </Button>
            )}
            {documents.data?.length === PAGE && (
              <Button variant="outline" onClick={() => setOffset(offset + PAGE)}>
                Older
              </Button>
            )}
          </div>
        )}
      </Section>
    </>
  );
}

function NewProject({
  onCancel,
  onCreated,
}: {
  onCancel: () => void;
  onCreated: (project: Project) => void;
}) {
  return (
    <FormDialog
      trigger={
        <Button variant="outline">
          <FolderPlusIcon aria-hidden />
          New project
        </Button>
      }
      title="New project"
      description="A project groups documents and the people who work with them. You are its first member."
      submit="Create project"
      busyText="Creating…"
      onCancel={onCancel}
      onSubmit={async (values, signal) => {
        const body = json("POST", { name: values.get("name") });
        onCreated(await api<Project>("/projects", { ...body, signal }));
      }}
    >
      <Field label="Name" name="name" required maxLength={100} />
    </FormDialog>
  );
}

function Upload(props: {
  projectId: string;
  options?: React.ReactNode[];
  onCancel: () => void;
  onUploaded: (projectId: string) => void;
}) {
  return (
    <FormDialog
      trigger={
        <Button>
          <UploadIcon aria-hidden />
          Upload
        </Button>
      }
      title="Upload a document"
      description="The people in the project can read it."
      submit="Upload"
      busyText="Uploading…"
      onCancel={props.onCancel}
      onSubmit={async (values, signal) => {
        const project = values.get("project") as string;
        const file = values.get("file") as File;
        // The file itself is the body, so the browser sends it from disk piece by piece.
        await api(`/projects/${project}/documents?name=${encodeURIComponent(file.name)}`, {
          method: "POST",
          headers: { "content-type": file.type || "application/octet-stream" },
          body: file,
          signal,
        });
        props.onUploaded(project);
      }}
    >
      {/* The key applies the default again once the projects have arrived. */}
      <Select
        key={props.options?.length}
        label="Project"
        name="project"
        required
        defaultValue={props.projectId}
      >
        <option value="">Choose a project</option>
        {props.options}
      </Select>
      <Field label="File" name="file" type="file" required hint="Up to 50 MB." />
    </FormDialog>
  );
}
