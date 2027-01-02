"use client";

import { useRouter } from "next/navigation";
import { AccountForm } from "@/components/account-form";
import { Centered, Notice } from "@/components/blocks";
import { Button } from "@/components/ui/button";
import { api, json } from "@/lib/api";
import { useHash } from "@/lib/hooks";
import { rememberInvite } from "@/lib/invite";

/** An invite link looks like /invite#secret. */
export default function InvitePage() {
  const router = useRouter();
  const token = useHash();
  if (!token) {
    return (
      <Centered title="Accept an invite">
        <Notice>This link is not complete. Copy the whole link from your invite.</Notice>
      </Centered>
    );
  }
  return (
    <Centered title="Accept an invite">
      <AccountForm
        submit="Join"
        fields={[
          { name: "name", label: "Name", hint: "Only for a new account", optional: true },
          {
            name: "password",
            label: "Password",
            type: "password",
            hint: "Your current one if you have an account, or a new one with at least 12 characters",
          },
        ]}
        onSubmit={async (values) => {
          await api("/auth/accept-invite", json("POST", { ...values, token }));
          router.replace("/login?ready");
        }}
      />
      <Button
        variant="outline"
        className="w-full"
        onClick={() => {
          rememberInvite(token);
          // Leaves our app for Google, so the router cannot do it.
          // eslint-disable-next-line @next/next/no-location-assign-relative-destination
          window.location.assign("/auth/google/login?for_invite=true");
        }}
      >
        Accept with Google
      </Button>
    </Centered>
  );
}
