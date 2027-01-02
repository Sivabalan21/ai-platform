"use client";

import { useState } from "react";
import { RoleSelect } from "@/components/role-select";
import { useCan } from "@/components/shell";
import { Button, Card, ErrorNotice, Field, Notice, Table } from "@/components/ui";
import { api, json } from "@/lib/api";
import { day } from "@/lib/format";
import { useAction, useData } from "@/lib/hooks";
import type { Invite, JoinLink, Role } from "@/lib/types";

export default function InvitesPage() {
  const canManage = useCan("members:manage");
  const canReadRoles = useCan("members:read");
  const invites = useData<Invite[]>("/invites?limit=200");
  const roles = useData<Role[]>(canReadRoles ? "/roles" : null);
  const { busy, error, run } = useAction();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("viewer");
  const [sent, setSent] = useState<string | null>(null);

  const invite = () =>
    run(async () => {
      setSent(null);
      await api("/invites", json("POST", { email, role }));
      setSent(email);
      setEmail("");
      invites.reload();
    });
  const cancel = (id: string) =>
    run(async () => {
      await api(`/invites/${id}`, { method: "DELETE" });
      invites.reload();
    });

  return (
    <>
      <ErrorNotice text={error ?? invites.error ?? roles.error} />
      {sent && (
        <Notice>
          Invited {sent}. Emails are not set up yet: copy the token from the log of the API, and
          open <code>/invite#token</code>.
        </Notice>
      )}
      <Card title="Invite somebody">
        <form
          className="grid items-end gap-4 md:grid-cols-[2fr_1fr_auto]"
          onSubmit={(event) => {
            event.preventDefault();
            void invite();
          }}
        >
          <Field
            label="Email"
            type="email"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
          <RoleSelect
            label="Role"
            roles={roles.data ?? []}
            value={role}
            onChange={(name) => setRole(name)}
          />
          <Button type="submit" disabled={busy || !roles.data}>
            Invite
          </Button>
        </form>
      </Card>
      <Card title="Open invites">
        <Table head={["Email", "Role", "Invited by", "Valid until", ""]}>
          {invites.data?.map((open) => (
            <tr key={open.id}>
              <td>{open.email}</td>
              <td>{open.role}</td>
              <td>{open.invited_by}</td>
              <td>{day(open.expires_at)}</td>
              <td>
                <Button look="danger" disabled={busy} onClick={() => cancel(open.id)}>
                  Cancel
                </Button>
              </td>
            </tr>
          ))}
        </Table>
      </Card>
      {canManage && <JoinLinkCard />}
    </>
  );
}

function JoinLinkCard() {
  const link = useData<JoinLink>("/join-link");
  const { busy, error, run } = useAction();
  const token = link.data?.token;
  const change = (method: "POST" | "DELETE") =>
    run(async () => {
      await api("/join-link", { method });
      link.reload();
    });
  return (
    <Card title="Join link">
      <ErrorNotice text={error ?? link.error} />
      <p className="text-sm text-stone-500">
        Anybody with this link can ask to join. Somebody here still has to approve.
      </p>
      {token && (
        <Field
          label="Link"
          readOnly
          value={`${window.location.origin}/join#${token}`}
          onFocus={(event) => event.target.select()}
        />
      )}
      {link.data && (
        <div className="flex gap-2">
          <Button look="plain" disabled={busy} onClick={() => change("POST")}>
            {token ? "Replace link" : "Create link"}
          </Button>
          {token && (
            <Button look="danger" disabled={busy} onClick={() => change("DELETE")}>
              Switch off
            </Button>
          )}
        </div>
      )}
    </Card>
  );
}
