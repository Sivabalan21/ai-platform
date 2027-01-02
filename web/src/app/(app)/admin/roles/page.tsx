"use client";

import { useState } from "react";
import { ConfirmButton } from "@/components/confirm-button";
import { useCan, useMe } from "@/components/shell";
import { ErrorNotice, Field, Section } from "@/components/blocks";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { api, json } from "@/lib/api";
import { useAction, useData } from "@/lib/hooks";
import type { Permission, Role } from "@/lib/types";

/** What the form starts with. Without an id it creates a role. */
interface Draft {
  id?: string;
  name: string;
  permissions: string[];
}

export default function RolesPage() {
  const canManage = useCan("roles:manage");
  const mine = useMe().permissions;
  const roles = useData<Role[]>("/roles");
  const permissions = useData<Permission[]>("/permissions");
  const { busy, error, run } = useAction();
  const [draft, setDraft] = useState<Draft | null>(null);

  const remove = (role: Role) =>
    run(async () => {
      await api(`/roles/${role.id}`, { method: "DELETE" });
      roles.reload();
    });

  return (
    <>
      <ErrorNotice text={error ?? roles.error ?? permissions.error} />
      {canManage && !draft && (
        <Button onClick={() => setDraft({ name: "", permissions: [] })}>New role</Button>
      )}
      {draft && permissions.data && (
        <RoleForm
          key={draft.id ?? "new"}
          draft={draft}
          all={permissions.data}
          onCancel={() => setDraft(null)}
          onSaved={() => {
            setDraft(null);
            roles.reload();
          }}
        />
      )}
      {roles.data?.map((role) => (
        <Section
          key={role.id}
          title={role.name}
          badge={role.built_in && <Badge variant="secondary">built in</Badge>}
        >
          {role.permissions.length === 0 && (
            <p className="text-sm text-muted-foreground">May do nothing yet.</p>
          )}
          <ul aria-label="Permissions" className="flex flex-wrap gap-1.5">
            {role.permissions.map((permission) => (
              <li key={permission}>
                <Badge variant="outline" className="font-mono font-normal">
                  {permission}
                </Badge>
              </li>
            ))}
          </ul>
          {canManage && !draft && (
            <div className="flex gap-2">
              <Button
                variant="outline"
                onClick={() =>
                  setDraft({
                    name: `${role.name} copy`,
                    // Nobody can give away more than they have.
                    permissions: role.permissions.filter((name) => mine.includes(name)),
                  })
                }
              >
                Copy
              </Button>
              {!role.built_in && (
                <>
                  <Button
                    variant="outline" // The API refuses changes to a role that can do more than the person.
                    disabled={role.permissions.some((name) => !mine.includes(name))}
                    onClick={() => setDraft(role)}
                  >
                    Edit
                  </Button>
                  <ConfirmButton
                    label="Delete"
                    title={`Delete the role ${role.name}?`}
                    disabled={busy}
                    onConfirm={() => remove(role)}
                  >
                    This cannot be undone.
                  </ConfirmButton>
                </>
              )}
            </div>
          )}
        </Section>
      ))}
    </>
  );
}

function RoleForm(props: {
  draft: Draft;
  all: Permission[];
  onCancel: () => void;
  onSaved: () => void;
}) {
  const mine = useMe().permissions;
  const { busy, error, run } = useAction();
  const [name, setName] = useState(props.draft.name);
  const [chosen, setChosen] = useState(new Set(props.draft.permissions));
  const { id } = props.draft;

  const toggle = (permission: string) => {
    const next = new Set(chosen);
    if (!next.delete(permission)) next.add(permission);
    setChosen(next);
  };

  return (
    <Section title={id ? `Edit ${props.draft.name}` : "New role"}>
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          void run(async () => {
            const body = json(id ? "PATCH" : "POST", { name, permissions: [...chosen] });
            await api(id ? `/roles/${id}` : "/roles", body);
            props.onSaved();
          });
        }}
      >
        <ErrorNotice text={error} />
        <Field
          label="Name"
          required
          maxLength={100}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <fieldset className="space-y-2 text-sm">
          <legend className="mb-2 font-medium">May do</legend>
          {props.all.map((permission) => (
            <label key={permission.name} className="flex items-start gap-2">
              <input
                type="checkbox"
                className="mt-0.5 size-4 accent-primary"
                checked={chosen.has(permission.name)}
                disabled={!mine.includes(permission.name)}
                onChange={() => toggle(permission.name)}
              />
              <span>
                <code className="text-xs">{permission.name}</code>{" "}
                <span className="text-muted-foreground">{permission.description}</span>
              </span>
            </label>
          ))}
        </fieldset>
        <div className="flex gap-2">
          <Button type="submit" disabled={busy}>
            Save
          </Button>
          <Button type="button" variant="outline" onClick={props.onCancel}>
            Cancel
          </Button>
        </div>
      </form>
    </Section>
  );
}
