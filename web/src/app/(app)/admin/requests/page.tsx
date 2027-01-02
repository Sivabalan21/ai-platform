"use client";

import { useState } from "react";
import { RoleSelect } from "@/components/role-select";
import { useCan } from "@/components/shell";
import { Button, Card, ErrorNotice, Notice, Table } from "@/components/ui";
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
    <Card>
      <ErrorNotice text={error ?? requests.error ?? roles.error} />
      <Notice look="warning">
        We do not check emails yet. Anybody can type a colleague&apos;s address, so ask the person
        before you approve.
      </Notice>
      <Table head={["Name", "Email", "Asked", "Role", ""]}>
        {requests.data?.map((request) => {
          const role = chosen[request.id] ?? "viewer";
          return (
            <tr key={request.id}>
              <td>{request.name}</td>
              <td>{request.email}</td>
              <td>{day(request.created_at)}</td>
              <td>
                <RoleSelect
                  inTable
                  label={`Role for ${request.name}`}
                  roles={roles.data ?? []}
                  value={role}
                  onChange={(name) => setChosen({ ...chosen, [request.id]: name })}
                />
              </td>
              <td className="whitespace-nowrap">
                <Button
                  disabled={busy || !roles.data}
                  onClick={() => answer(request.id, "approve", json("POST", { role }))}
                >
                  Approve
                </Button>{" "}
                <Button
                  look="danger"
                  disabled={busy}
                  onClick={() => answer(request.id, "reject", { method: "POST" })}
                >
                  Reject
                </Button>
              </td>
            </tr>
          );
        })}
      </Table>
      {requests.data?.length === 0 && (
        <p className="text-sm text-stone-500">Nobody is waiting for an answer.</p>
      )}
    </Card>
  );
}
