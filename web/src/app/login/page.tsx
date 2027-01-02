"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { ChooseOrganization } from "@/components/choose-organization";
import { Button, Centered, ErrorNotice, Field, Notice } from "@/components/ui";
import { ApiError, session } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import type { Organization } from "@/lib/types";

const GOOGLE_ERRORS: Record<string, string> = {
  "403": "Verify your email address at Google first",
  "429": "Too many attempts. Wait a minute and try again",
  "503": "Google login is not available right now",
};

export default function LoginPage() {
  return (
    <Centered title="Log in">
      <Suspense>
        <Messages />
      </Suspense>
      <LoginForm />
      {/* Not a Link: this leaves our app for Google, so it must load a page. */}
      {/* eslint-disable-next-line @next/next/no-html-link-for-pages */}
      <a
        href="/auth/google/login"
        className="block rounded-md border border-stone-300 px-3 py-2 text-center text-sm font-medium hover:bg-stone-100 dark:border-stone-700 dark:hover:bg-stone-800"
      >
        Log in with Google
      </a>
      <p className="text-sm text-stone-500">
        New here?{" "}
        <Link href="/signup" className="text-teal-700 underline dark:text-teal-400">
          Create an organization
        </Link>
      </p>
    </Centered>
  );
}

function Messages() {
  const query = useSearchParams();
  const google = query.get("google");
  if (google) {
    return (
      <ErrorNotice text={GOOGLE_ERRORS[google] ?? "Google login did not work. Please try again"} />
    );
  }
  return query.has("ready") ? <Notice>Your account is ready. Log in to continue.</Notice> : null;
}

function LoginForm() {
  const router = useRouter();
  const { busy, error, run } = useAction();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [organizations, setOrganizations] = useState<Organization[] | null>(null);

  const logIn = (organizationId?: string) =>
    run(async () => {
      try {
        await session("login", { email, password, organization_id: organizationId });
      } catch (caught) {
        const detail = caught instanceof ApiError && caught.status === 409 ? caught.detail : null;
        const choice = (detail as { organizations?: Organization[] } | null)?.organizations;
        if (!choice) throw caught;
        setOrganizations(choice);
        return;
      }
      router.replace("/documents");
    });

  if (organizations) {
    return (
      <>
        <ErrorNotice text={error} />
        <ChooseOrganization organizations={organizations} busy={busy} onChoose={logIn} />
      </>
    );
  }
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        void logIn();
      }}
    >
      <ErrorNotice text={error} />
      <Field
        label="Email"
        type="email"
        autoComplete="username"
        required
        value={email}
        onChange={(event) => setEmail(event.target.value)}
      />
      <Field
        label="Password"
        type="password"
        autoComplete="current-password"
        required
        value={password}
        onChange={(event) => setPassword(event.target.value)}
      />
      <Button type="submit" className="w-full" disabled={busy}>
        {busy ? "Logging in…" : "Log in"}
      </Button>
    </form>
  );
}
