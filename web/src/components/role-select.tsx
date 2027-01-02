"use client";

import type { ChangeEvent } from "react";
import { useMe } from "./shell";
import { Select } from "./blocks";
import { NativeSelect } from "./ui/native-select";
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
  const select = {
    value: props.value,
    disabled: props.disabled,
    onChange: (event: ChangeEvent<HTMLSelectElement>) => props.onChange(event.target.value),
    children: props.roles.map((role) => (
      <option
        key={role.id}
        value={role.name}
        disabled={role.permissions.some((permission) => !mine.has(permission))}
      >
        {role.name}
      </option>
    )),
  };
  return props.inTable ? (
    <NativeSelect aria-label={props.label} {...select} />
  ) : (
    <Select label={props.label} {...select} />
  );
}
