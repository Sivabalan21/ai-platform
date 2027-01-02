"use client";

import { useRouter } from "next/navigation";
import { ConfirmEmail } from "@/components/confirm-email";
import { api, json } from "@/lib/api";

export default function ConfirmSignupPage() {
  const router = useRouter();
  return (
    <ConfirmEmail
      onSubmit={async (body) => {
        await api("/auth/confirm-signup", json("POST", body));
        router.replace("/login?ready");
      }}
    />
  );
}
