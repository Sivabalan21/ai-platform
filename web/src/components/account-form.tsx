"use client";

import { type ReactNode, useState } from "react";
import { useAction } from "@/lib/hooks";
import { ErrorNotice, Field } from "./blocks";
import { Button } from "./ui/button";

export interface AccountField {
  name: string;
  label: string;
  type?: string;
  hint?: string;
  autoComplete?: string;
  optional?: boolean;
}

/** A form for the pages before login. Empty optional fields are left out. */
export function AccountForm(props: {
  fields: AccountField[];
  submit: string;
  onSubmit: (values: Record<string, string>) => Promise<void>;
  children?: ReactNode;
}) {
  const { busy, error, run } = useAction();
  const [values, setValues] = useState<Record<string, string>>({});
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        void run(() =>
          props.onSubmit(Object.fromEntries(Object.entries(values).filter(([, value]) => value))),
        );
      }}
    >
      <ErrorNotice text={error} />
      {props.fields.map(({ name, optional, ...field }) => (
        <Field
          key={name}
          {...field}
          required={!optional}
          value={values[name] ?? ""}
          onChange={(event) => setValues({ ...values, [name]: event.target.value })}
        />
      ))}
      <Button type="submit" className="w-full" disabled={busy}>
        {props.submit}
      </Button>
      {props.children}
    </form>
  );
}
