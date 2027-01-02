"use client";

import { useState } from "react";
import { Centered, Notice } from "@/components/blocks";
import { ConfirmEmail } from "@/components/confirm-email";
import { api, json } from "@/lib/api";

export default function ConfirmJoinPage() {
  const [organization, setOrganization] = useState<string | null>(null);
  if (organization !== null) {
    return (
      <Centered title="Email confirmed">
        <Notice>You can log in once somebody at {organization} approves your request.</Notice>
      </Centered>
    );
  }
  return (
    <ConfirmEmail
      onSubmit={async (body) => {
        const answer = await api<{ organization: string }>(
          "/auth/confirm-join",
          json("POST", body),
        );
        setOrganization(answer.organization);
      }}
    />
  );
}
