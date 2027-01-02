"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ChooseOrganization } from "@/components/choose-organization";
import { Centered, ErrorNotice, Field, Notice } from "@/components/blocks";
import { Button } from "@/components/ui/button";
import { ApiError, errorFrom, session } from "@/lib/api";
import { useAction } from "@/lib/hooks";
import { forgetInvite, rememberedInvite } from "@/lib/invite";
import type { Organization } from "@/lib/types";

interface Step {
  next: string;
  organizations?: Organization[];
}

/** Google said who the person is, but the login needs one more step. */
export default function GoogleStepPage() {
  const router = useRouter();
  const { busy, error, run } = useAction();
  const [step, setStep] = useState<Step | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [password, setPassword] = useState("");

  useEffect(() => {
    fetch("/api/session/google-step")
      .then(async (response) => {
        if (!response.ok) throw await errorFrom(response);
        setStep((await response.json()) as Step);
      })
      .catch((caught: Error) => setLoadError(caught.message));
  }, []);

  const finish = (action: string, body: object) =>
    run(async () => {
      try {
        await session(action, body);
      } catch (caught) {
        const next = caught instanceof ApiError ? (caught.detail as Step | null) : null;
        if (!next?.next) throw caught;
        setStep(next); // for example: the password was right, now choose an organization
        return;
      }
      forgetInvite();
      router.replace("/documents");
    });

  return (
    <Centered title="One more step">
      <ErrorNotice text={error ?? loadError} />
      {step?.next === "choose_organization" && (
        <ChooseOrganization
          organizations={step.organizations ?? []}
          busy={busy}
          onChoose={(id) => finish("google-choose-organization", { organization_id: id })}
        />
      )}
      {step?.next === "enter_password" && (
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            void finish("google-link", { password });
          }}
        >
          <p className="text-sm">
            You already have an account. Enter its password once, and Google works from then on.
          </p>
          <Field
            label="Password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          <Button type="submit" disabled={busy}>
            Connect Google
          </Button>
        </form>
      )}
      {step?.next === "accept_invite" && (
        <AcceptInvite
          busy={busy}
          onAccept={(token) => finish("google-accept-invite", { invite_token: token })}
        />
      )}
      <Link href="/login" className="block text-sm text-primary underline underline-offset-4">
        Back to login
      </Link>
    </Centered>
  );
}

function AcceptInvite({ busy, onAccept }: { busy: boolean; onAccept: (token: string) => void }) {
  const token = rememberedInvite();
  if (!token) {
    return (
      <Notice>You need an invite to join an organization. Open the link from it first.</Notice>
    );
  }
  return (
    <Button disabled={busy} onClick={() => onAccept(token)}>
      Accept the invite
    </Button>
  );
}
