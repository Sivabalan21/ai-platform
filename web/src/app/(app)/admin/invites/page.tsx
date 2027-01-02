"use client";

import { useState } from "react";
import { ConfirmButton } from "@/components/confirm-button";
import { RoleSelect } from "@/components/role-select";
import { useCan } from "@/components/shell";
import { DataTable, ErrorNotice, Field, Notice, Section } from "@/components/blocks";
import { Button } from "@/components/ui/button";
import { TableCell, TableRow } from "@/components/ui/table";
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
      <Section title="Invite somebody">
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
      </Section>
      <Section title="Open invites">
        <DataTable
          head={["Email", "Role", "Invited by", "Valid until", ""]}
          rows={invites.data}
          failed={Boolean(invites.error)}
          empty="No open invites."
        >
          {(open) => (
            <TableRow key={open.id}>
              <TableCell>{open.email}</TableCell>
              <TableCell>{open.role}</TableCell>
              <TableCell>{open.invited_by}</TableCell>
              <TableCell>{day(open.expires_at)}</TableCell>
              <TableCell>
                <Button variant="outline" disabled={busy} onClick={() => cancel(open.id)}>
                  Cancel
                </Button>
              </TableCell>
            </TableRow>
          )}
        </DataTable>
      </Section>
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
    <Section title="Join link">
      <ErrorNotice text={error ?? link.error} />
      <p className="text-sm text-muted-foreground">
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
          {token ? (
            <>
              <ConfirmButton
                label="Replace link"
                title="Replace the join link?"
                disabled={busy}
                onConfirm={() => change("POST")}
              >
                The old link stops working for everybody who has it.
              </ConfirmButton>
              <ConfirmButton
                label="Switch off"
                title="Switch off the join link?"
                disabled={busy}
                onConfirm={() => change("DELETE")}
              >
                Nobody can ask to join with it any more. You can create a new link later.
              </ConfirmButton>
            </>
          ) : (
            <Button variant="outline" disabled={busy} onClick={() => change("POST")}>
              Create link
            </Button>
          )}
        </div>
      )}
    </Section>
  );
}
