"use client";

import { useState } from "react";
import { ConfirmButton } from "@/components/confirm-button";
import { RoleSelect } from "@/components/role-select";
import { useCan, useMe } from "@/components/shell";
import { DataTable, ErrorNotice, Section } from "@/components/blocks";
import { Button } from "@/components/ui/button";
import { TableCell, TableRow } from "@/components/ui/table";
import { api, json } from "@/lib/api";
import { day } from "@/lib/format";
import { useAction, useData } from "@/lib/hooks";
import type { Member, Role } from "@/lib/types";

const PAGE = 50;

export default function MembersPage() {
  const me = useMe();
  const canManage = useCan("members:manage");
  const [offset, setOffset] = useState(0);
  const members = useData<Member[]>(`/members?limit=${PAGE}&offset=${offset}`);
  const roles = useData<Role[]>("/roles");
  const { busy, error, run } = useAction();

  const change = (member: Member, role: string) =>
    run(async () => {
      await api(`/members/${member.user_id}`, json("PATCH", { role }));
      members.reload();
    });
  const remove = (member: Member) =>
    run(async () => {
      await api(`/members/${member.user_id}`, { method: "DELETE" });
      members.reload();
    });

  return (
    <Section>
      <ErrorNotice text={error ?? members.error ?? roles.error} />
      <DataTable
        head={["Name", "Email", "Role", "Since", ""]}
        rows={members.data}
        failed={Boolean(members.error)}
        empty="Nobody else here."
      >
        {(member) => (
          <TableRow key={member.user_id}>
            <TableCell>{member.name}</TableCell>
            <TableCell>{member.email}</TableCell>
            <TableCell>
              {/* Changing your own role could lock you out of this page. */}
              {canManage && roles.data && member.user_id !== me.user_id ? (
                <RoleSelect
                  inTable
                  label={`Role of ${member.name}`}
                  roles={roles.data}
                  value={member.role}
                  disabled={busy}
                  onChange={(role) => change(member, role)}
                />
              ) : (
                member.role
              )}
            </TableCell>
            <TableCell>{day(member.joined_at)}</TableCell>
            <TableCell>
              {canManage && member.user_id !== me.user_id && (
                <ConfirmButton
                  label="Remove"
                  title={`Remove ${member.name}?`}
                  disabled={busy}
                  onConfirm={() => remove(member)}
                >
                  They lose access to {me.organization_name} immediately.
                </ConfirmButton>
              )}
            </TableCell>
          </TableRow>
        )}
      </DataTable>
      <div className="flex gap-2">
        {offset > 0 && (
          <Button variant="outline" onClick={() => setOffset(offset - PAGE)}>
            Previous
          </Button>
        )}
        {members.data?.length === PAGE && (
          <Button variant="outline" onClick={() => setOffset(offset + PAGE)}>
            Next
          </Button>
        )}
      </div>
    </Section>
  );
}
