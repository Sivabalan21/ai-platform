"use client";

import { useHash } from "@/lib/hooks";
import { AccountForm } from "./account-form";
import { Centered, Notice } from "./blocks";

/**
 * The page behind a link from our emails, such as /signup/confirm#secret.
 *
 * It asks for the password, because a click alone could confirm what a stranger typed.
 */
export function ConfirmEmail(props: {
  onSubmit: (body: { token: string; password: string }) => Promise<void>;
}) {
  const token = useHash();
  return (
    <Centered title="Confirm your email">
      {token ? (
        <AccountForm
          submit="Confirm"
          fields={[
            {
              name: "password",
              label: "Password",
              type: "password",
              autoComplete: "current-password",
              hint: "The one you chose a moment ago. If you did not, close this page",
            },
          ]}
          onSubmit={(values) => props.onSubmit({ token, password: values.password ?? "" })}
        />
      ) : (
        <Notice>This link is not complete. Copy the whole link from your email.</Notice>
      )}
    </Centered>
  );
}
