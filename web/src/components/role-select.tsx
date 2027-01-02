"use client";

import { useMe } from "./shell";
import { FIELD, Select } from "./ui";
import type { Role } from "@/lib/types";

/** Roles that the person may give. Nobody can hand out more than their own role allows. */
export function RoleSelect(props: {
  label: string;
  inTable?: boolean;
  roles: Role[];
  value: string;
  disabled?: boolean;
  onChange: (role: string) => void;
}) {
  const mine = new Set(useMe().permissions);
  // In a table the row says whose role it is, so the label is only for screen readers.
  const look = props.inTable
    ? { "aria-label": props.label, className: `${FIELD} min-w-28` }
    : { label: props.label };
  return (
    <Select
      {...look}
      value={props.value}
      disabled={props.disabled}
      onChange={(event) => props.onChange(event.target.value)}
    >
      {props.roles.map((role) => (
        <option
          key={role.id}
          value={role.name}
          disabled={role.permissions.some((permission) => !mine.has(permission))}
        >
          {role.name}
        </option>
      ))}
    </Select>
  );
}
