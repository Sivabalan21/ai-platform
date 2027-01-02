"use client";

import { useState } from "react";
import { AccountForm } from "@/components/account-form";
import { Centered, Notice } from "@/components/blocks";
import { api, json } from "@/lib/api";

export default function SignupPage() {
  const [sentTo, setSentTo] = useState<string | null>(null);
  if (sentTo !== null) {
    return (
      <Centered title="Check your email">
        <Notice>
          We sent a link to {sentTo}. Open it within 24 hours to create your organization.
        </Notice>
      </Centered>
    );
  }
  return (
    <Centered title="Create an organization">
      <AccountForm
        submit="Create"
        fields={[
          { name: "organization_name", label: "Organization", autoComplete: "organization" },
          { name: "name", label: "Your name", autoComplete: "name" },
          { name: "email", label: "Email", type: "email", autoComplete: "username" },
          {
            name: "password",
            label: "Password",
            type: "password",
            autoComplete: "new-password",
            hint: "At least 12 characters",
          },
        ]}
        onSubmit={async (values) => {
          const answer = await api<{ email: string }>("/auth/signup", json("POST", values));
          setSentTo(answer.email);
        }}
      />
    </Centered>
  );
}
