"use client";

import { useState } from "react";
import { RoleSelect } from "@/components/role-select";
import { useCan } from "@/components/shell";
import { DataTable, ErrorNotice, Section } from "@/components/blocks";
import { Button } from "@/components/ui/button";
import { TableCell, TableRow } from "@/components/ui/table";
import { api, json } from "@/lib/api";
import { day } from "@/lib/format";
import { useAction, useData } from "@/lib/hooks";
import type { JoinRequest, Role } from "@/lib/types";

export default function RequestsPage() {
  const requests = useData<JoinRequest[]>("/join-requests?limit=200");
  const roles = useData<Role[]>(useCan("members:read") ? "/roles" : null);
  const { busy, error, run } = useAction();
  const [chosen, setChosen] = useState<Record<string, string>>({});

  const answer = (id: string, action: "approve" | "reject", init: RequestInit) =>
    run(async () => {
      await api(`/join-requests/${id}/${action}`, init);
      requests.reload();
    });

  return (
    <Section>
      <ErrorNotice text={error ?? requests.error ?? roles.error} />
      <DataTable
        head={["Name", "Email", "Asked", "Role", ""]}
        rows={requests.data}
        failed={Boolean(requests.error)}
        empty="Nobody is waiting for an answer."
      >
        {(request) => {
          const role = chosen[request.id] ?? "viewer";
          return (
            <TableRow key={request.id}>
              <TableCell>{request.name}</TableCell>
              <TableCell>
                {request.email}
                {!request.email_verified && (
                  <span className="block text-sm text-muted-foreground">Not confirmed yet</span>
                )}
              </TableCell>
              <TableCell>{day(request.created_at)}</TableCell>
              <TableCell>
                <RoleSelect
                  inTable
                  label={`Role for ${request.name}`}
                  roles={roles.data ?? []}
                  value={role}
                  onChange={(name) => setChosen({ ...chosen, [request.id]: name })}
                />
              </TableCell>
              <TableCell>
                <Button
                  disabled={busy || !roles.data || !request.email_verified}
                  onClick={() => answer(request.id, "approve", json("POST", { role }))}
                >
                  Approve
                </Button>{" "}
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() => answer(request.id, "reject", { method: "POST" })}
                >
                  Reject
                </Button>
              </TableCell>
            </TableRow>
          );
        }}
      </DataTable>
    </Section>
  );
}
