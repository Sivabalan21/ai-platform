"use client";

import { useState } from "react";
import { AccountForm } from "@/components/account-form";
import { Centered, Notice } from "@/components/blocks";
import { api, json } from "@/lib/api";
import { useHash } from "@/lib/hooks";

/** A join link looks like /join#secret. Somebody in the organization still has to approve. */
export default function JoinPage() {
  const token = useHash();
  const [organization, setOrganization] = useState<string | null>(null);
  return (
    <Centered title="Ask to join">
      {organization !== null ? (
        <Notice>You asked to join {organization}. You can log in once somebody approves.</Notice>
      ) : !token ? (
        <Notice>This link is not complete. Ask for a new one.</Notice>
      ) : (
        <AccountForm
          submit="Ask to join"
          fields={[
            { name: "name", label: "Name", autoComplete: "name" },
            { name: "email", label: "Email", type: "email", autoComplete: "username" },
            {
              name: "password",
              label: "Password",
              type: "password",
              hint: "Your current one if you have an account, or a new one with at least 12 characters",
            },
          ]}
          onSubmit={async (values) => {
            const answer = await api<{ organization: string }>(
              "/auth/join-requests",
              json("POST", { ...values, token }),
            );
            setOrganization(answer.organization);
          }}
        />
      )}
    </Centered>
  );
}
