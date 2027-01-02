"use client";

import { useState } from "react";
import { RoleSelect } from "@/components/role-select";
import { useCan, useMe } from "@/components/shell";
import { Button, Card, ErrorNotice, Table } from "@/components/ui";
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
  const remove = (member: Member) => {
    if (!window.confirm(`Remove ${member.name} from ${me.organization_name}?`)) return;
    void run(async () => {
      await api(`/members/${member.user_id}`, { method: "DELETE" });
      members.reload();
    });
  };

  return (
    <Card>
      <ErrorNotice text={error ?? members.error ?? roles.error} />
      <Table head={["Name", "Email", "Role", "Since", ""]}>
        {members.data?.map((member) => (
          <tr key={member.user_id}>
            <td>{member.name}</td>
            <td>{member.email}</td>
            <td>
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
            </td>
            <td>{day(member.joined_at)}</td>
            <td>
              {canManage && member.user_id !== me.user_id && (
                <Button look="danger" disabled={busy} onClick={() => remove(member)}>
                  Remove
                </Button>
              )}
            </td>
          </tr>
        ))}
      </Table>
      <div className="flex gap-2">
        {offset > 0 && (
          <Button look="plain" onClick={() => setOffset(offset - PAGE)}>
            Previous
          </Button>
        )}
        {members.data?.length === PAGE && (
          <Button look="plain" onClick={() => setOffset(offset + PAGE)}>
            Next
          </Button>
        )}
      </div>
    </Card>
  );
}
