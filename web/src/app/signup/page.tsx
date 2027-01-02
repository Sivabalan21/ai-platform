"use client";

import { useRouter } from "next/navigation";
import { AccountForm } from "@/components/account-form";
import { Centered } from "@/components/blocks";
import { api, json } from "@/lib/api";

export default function SignupPage() {
  const router = useRouter();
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
          await api("/auth/signup", json("POST", values));
          router.replace("/login?ready");
        }}
      />
    </Centered>
  );
}
